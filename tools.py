"""Project tools and the safety rules around them."""
import difflib, json, os, re, shlex, signal, subprocess, tempfile, time
from pathlib import Path
from common import config, free_pct, pressure_level

CFG = config()
OUTPUT_LIMIT = 8000
DOCUMENTS = {".pdf", ".docx", ".xlsx", ".pptx", ".png", ".jpg", ".jpeg", ".heic"}
# one file read may use about a fifth of the context window (3 chars per token)
READ_LIMIT = max(2000, CFG["CTX"] * 3 // 5)


class Stop(Exception):
    pass


class ToolError(Exception):
    pass


# ---------------------------------------------------------------- edit matching
# Fallback tiers adapted from OpenCode (MIT, packages/core/src/tool/plugin/edit.ts: typographic and
# trailing-space tolerance) and Aider (Apache-2.0, aider/coders/editblock_coder.py: uniform indentation).

TYPOGRAPHY = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
                            "\u2013": "-", "\u2014": "-", "\u00a0": " "})


def apply_edit(text, old, new):
    """Replace old with new exactly once, tolerating the mistakes small models make."""
    if not old:
        raise ToolError("old is empty")
    n = text.count(old)
    if n == 1:
        return text.replace(old, new, 1)
    if n > 1:
        raise ToolError(f"old text occurs {n} times; include more surrounding lines so it is unique")
    lines, want = text.splitlines(keepends=True), old.splitlines()
    while want and not want[-1].strip():
        want.pop()
    if not want:
        raise ToolError("old text not found")
    plain = lambda s: s.translate(TYPOGRAPHY).rstrip()
    for ignore_indent in (False, True):
        hits = []
        for i in range(len(lines) - len(want) + 1):
            window = lines[i:i + len(want)]
            if not ignore_indent:
                if all(plain(a) == plain(b) for a, b in zip(window, want)):
                    hits.append((i, None))
                continue
            if all(plain(a).lstrip() == plain(b).lstrip() for a, b in zip(window, want)):
                shifts = {(_indent(a), _indent(b)) for a, b in zip(window, want) if a.strip()}
                deltas = {len(a) - len(b) for a, b in shifts}
                if len(deltas) == 1:
                    hits.append((i, (deltas.pop(), next(iter(shifts))[0][:1] or " ")))
        if len(hits) > 1:
            raise ToolError("old text matches several places; include more surrounding lines")
        if hits:
            i, shift = hits[0]
            repl = new.splitlines()
            if shift:
                delta, char = shift
                repl = [(char * delta + r if delta >= 0 else r[min(-delta, len(_indent(r))):]) if r.strip() else r
                        for r in repl]
            end = "\n" if lines[i + len(want) - 1].endswith("\n") and repl else ""
            return "".join(lines[:i]) + "\n".join(repl) + end + "".join(lines[i + len(want):])
    raise ToolError("old text not found." + _closest(lines, want))


def _indent(line):
    return line[:len(line) - len(line.lstrip())]


def _closest(lines, want):
    """Show the most similar region so the next attempt can copy it exactly."""
    size, target = len(want), "\n".join(want)
    scored = [(difflib.SequenceMatcher(None, "".join(lines[i:i + size]), target).ratio(), i)
              for i in range(max(1, len(lines) - size + 1))][:2000]
    score, i = max(scored, default=(0, 0))
    if score < 0.5:
        return " Read the file and copy the exact text."
    return f" Closest text starts at line {i + 1}:\n{''.join(lines[i:i + size])[:600]}"


def syntax_warning(path, text):
    try:
        if path.endswith(".py"):
            compile(text, path, "exec")  # parses only, runs nothing
        elif path.endswith(".json"):
            json.loads(text)
    except (SyntaxError, ValueError) as e:
        return f"\nWARNING: {path} now has a syntax error: {e}. Fix it."
    return ""


def clip(text, limit=OUTPUT_LIMIT):
    if len(text) <= limit:
        return text
    return f"{text[:limit // 2]}\n...[{len(text) - limit} chars cut]...\n{text[-limit // 2:]}"


# ---------------------------------------------------------------- safety

DESTRUCTIVE = [
    (r"\b(rm|rmdir|unlink|shred|truncate|dd|sudo|kill|pkill|killall)\b", "destructive command"),
    (r"\bgit\b[^;&|]*\s(reset|clean|restore|checkout|rebase|stash)\b", "git command that can discard work"),
    (r"\bgit\b[^;&|]*\spush\b[^;&|]*\s(-f\b|--force)", "force push"),
    (r"\bgit\b[^;&|]*\sbranch\b[^;&|]*\s-D\b", "branch deletion"),
    (r"\s-delete\b|rmtree|os\.remove|\.unlink\(", "file deletion"),
    (r"\b(pip3?|npm|pnpm|yarn|brew|gem|cargo|uv|apt)\b[^;&|]*\s(install|add)\b", "package install"),
    (r"\buninstall\b", "uninstalls something"),
]


def needs_confirmation(command, root):
    """Returns (reason, outside_project) - reason None means run without asking."""
    for pattern, reason in DESTRUCTIVE:
        if re.search(pattern, command):
            return reason, bool(_outside(command, root))
    out = _outside(command, root)
    return (f"touches {out}, outside the project" if out else None), bool(out)


def _outside(command, root):
    try:
        words = shlex.split(command, comments=True)
    except ValueError:
        words = command.split()
    for word in words:
        word = re.sub(r"^(\d*>>?|<|--?[\w-]+=)", "", word)
        if not re.match(r"(/|~|\$HOME|\.\.(/|$))|.*/\.\./", word):
            continue
        if word.startswith(("~", "$HOME")):
            return word
        real = os.path.realpath(os.path.join(root, word))
        allowed = (str(root), "/dev/null", "/bin/", "/usr/bin/", "/opt/homebrew/bin/", "/Library/Frameworks/")
        if not (real == str(root) or real.startswith(tuple(a.rstrip("/") + "/" for a in allowed))
                or word.startswith(allowed[1:])):
            return word
    return None


def sandbox_profile(root, tmp, outside_ok=False, read_home=False, network=False, readable=()):
    """macOS sandbox: localhost-only network, no signalling other processes, project-only files."""
    here = Path(__file__).resolve().parent
    q = lambda p: json.dumps(str(p))
    rules = [
        "(version 1)(allow default)",
        *([] if network else [
            "(deny network*)",
            '(allow network-bind (local ip "localhost:*"))(allow network-inbound (local ip "localhost:*"))',
            '(allow network-outbound (remote ip "localhost:*"))']),
        # never our own web UI (it can approve and save code) or SearXNG (it sends queries out to the internet)
        *(f'(deny network-outbound (remote tcp "localhost:{CFG[p]}"))' for p in ("UI_PORT", "SEARX_PORT")),
        "(deny signal)(allow signal (target same-sandbox))",
        "(deny appleevent-send)(deny lsopen)",
        # these hand work to unsandboxed system services
        "(deny process-exec " + " ".join(f"(literal {q(p)})" for p in (
            "/usr/bin/open", "/usr/bin/osascript", "/bin/launchctl", "/usr/bin/security", "/usr/bin/crontab",
            "/usr/bin/shortcuts", "/usr/bin/automator")) + ")",
    ]
    if not outside_ok:
        rules += [
            "(deny file-write*)",
            f'(allow file-write* (subpath {q(root)}) (subpath {q(tmp)}) (literal "/dev/null") (literal "/dev/tty"))',
            # git runs outside the sandbox for checkpoints, so nothing here may tell it what to execute
            f"(deny file-write* (subpath {q(root / '.git' / 'hooks')}) " + " ".join(
                f"(literal {q(root / p)})" for p in (".git", ".git/config", ".git/config.worktree", ".git/commondir")) + ")",
        ]
        if read_home:  # look anywhere, except where secrets live: dotfiles, ~/Library, our own data and logs
            home = re.escape(str(Path.home()))
            rules += [f'(deny file-read-data (regex #"^{home}/(.*/)?\\.[^/]+") (subpath {q(Path.home() / "Library")})'
                      f" (subpath {q(here / 'data')}) (subpath {q(here / 'logs')}))"]
        else:
            rules += ['(deny file-read-data (subpath "/Users"))']
        rules += [f"(allow file-read-data (subpath {q(root)}) (subpath {q(tmp)}))"]
        rules += [f"(allow file-read-data (subpath {q(p)}))" for p in readable]
    return "".join(rules)


def run_sandboxed(command, root, timeout, outside_ok=False, home=None, read_home=False, cwd=None,
                  network=False, readable=()):
    """Returns (exit_code or None on timeout, output). Kills the whole process group when done."""
    with tempfile.TemporaryDirectory(prefix="agent-") as tmp, tempfile.TemporaryFile() as out:
        tmp = os.path.realpath(tmp)
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": home or tmp, "TMPDIR": tmp, "LANG": "en_US.UTF-8",
               "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_PAGER": "cat", "PAGER": "cat", "MAKEFLAGS": "-j1",
               "PYTHONDONTWRITEBYTECODE": "1", "PIP_NO_INPUT": "1"}
        if network:
            env["SSL_CERT_FILE"] = "/etc/ssl/cert.pem"  # python.org's Python ships without certificates
        profile = sandbox_profile(Path(root), tmp, outside_ok, read_home, network, readable)
        proc = subprocess.Popen(
            ["/usr/bin/sandbox-exec", "-p", profile, "/bin/bash", "-c", command],
            cwd=cwd or root, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            code = None
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            proc.wait()
        size = out.seek(0, os.SEEK_END)
        out.seek(0)
        data = out.read(OUTPUT_LIMIT)
        if size > OUTPUT_LIMIT:
            out.seek(-OUTPUT_LIMIT // 2, os.SEEK_END)
            data = data[:OUTPUT_LIMIT // 2] + f"\n...[{size - OUTPUT_LIMIT} bytes cut]...\n".encode() + out.read()
        return code, data.decode(errors="replace")


def checkpoint(root):
    """Commit the working tree (untracked files too) to a side ref; index and worktree stay untouched."""
    def git(*args, **env):
        r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                           env={**os.environ, **env})
        return r.stdout.strip() if r.returncode == 0 else None

    if git("rev-parse", "--show-toplevel") is None:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        env = {"GIT_INDEX_FILE": f"{tmp}/index", "GIT_AUTHOR_NAME": "agent", "GIT_AUTHOR_EMAIL": "agent@localhost",
               "GIT_COMMITTER_NAME": "agent", "GIT_COMMITTER_EMAIL": "agent@localhost"}
        head = git("rev-parse", "--verify", "-q", "HEAD")
        if head:
            git("read-tree", head, **env)
        git("add", "-A", ".", **env)
        tree = git("write-tree", **env)
        commit = tree and git("commit-tree", tree, *(["-p", head] if head else []), "-m", "agent checkpoint", **env)
    ref = f"refs/agent-checkpoints/{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}"
    if not commit or git("update-ref", ref, commit) is None:
        raise Stop("could not create a git checkpoint; not running without one")
    return ref


# ---------------------------------------------------------------- tools

class Tools:
    def __init__(self, root, confirm):
        self.root, self.confirm = Path(root).resolve(), confirm
        self.seen, self.plan = set(), ""
        self.mode, self.diff = "auto", []  # auto: edits apply at once; ask: each needs a yes; plan: change nothing
        self.reset()

    def reset(self):
        """Loop guards count per task; which files were read carries over between turns."""
        self.edits, self.failures, self.calls, self.plan = set(), set(), [], ""

    def path(self, p, write=False):
        full = (self.root / (p or ".")).resolve()
        if full != self.root and self.root not in full.parents:
            raise ToolError(f"{p} is outside the project directory")
        if write and ".git" in full.relative_to(self.root).parts:
            raise ToolError("writing inside .git is not allowed")
        return full

    def update_plan(self, steps):
        self.plan = clip(str(steps), 1500)
        return "plan noted:\n" + self.plan

    def read_file(self, path, start=1, end=None):
        f = self.path(path)
        if f.suffix.lower() in DOCUMENTS:
            import files  # text out of PDF, Word and pictures; never editable as text
            return files.describe(f)[:READ_LIMIT]
        lines = f.read_text(errors="replace").splitlines(keepends=True)
        start, end = max(1, int(start)), min(len(lines), int(end or len(lines)))
        self.seen.add(f)
        shown, size = start - 1, 0
        while shown < end and (size + len(lines[shown]) <= READ_LIMIT or shown == start - 1):
            size += len(lines[shown])
            shown += 1
        more = f"\n[cut. To continue: read_file path={path} start={shown + 1}]" if shown < end else ""
        return f"[{path} lines {start}-{shown} of {len(lines)}]\n" + clip("".join(lines[start - 1:shown]),
                                                                       READ_LIMIT) + more

    def write_file(self, path, content):
        self._once("write", path, content)
        f = self.path(path, write=True)
        if f.exists():
            if f not in self.seen:
                raise ToolError(f"{path} exists. read_file it first, then use edit_file")
            if len(f.read_text(errors="replace").splitlines()) > 100:
                raise ToolError(f"{path} is long; change it with edit_file instead of rewriting it")
        self._change(path, f.read_text(errors="replace") if f.exists() else "", content)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(content)
        self._done("write", path, content)
        self.seen.add(f)
        return f"wrote {path} ({len(content)} chars)" + syntax_warning(path, content)

    def edit_file(self, path, old, new):
        self._once("edit", path, old, new)
        f = self.path(path, write=True)
        if f not in self.seen:
            raise ToolError(f"read_file {path} before editing it")
        if old == new:
            raise ToolError("old and new are identical")
        before = f.read_text()
        text = apply_edit(before, old, new)
        self._change(path, before, text)
        f.write_text(text)
        self._done("edit", path, old, new)
        return f"edited {path}" + syntax_warning(path, text)

    def _change(self, path, before, after):
        """Keep the diff for the screen; in ask mode nothing is written without a yes."""
        diff = list(difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=2))[2:]
        if self.mode == "ask" and not self.confirm("\n".join(diff[:60]), f"change {path}"):
            raise ToolError("DENIED by user. Do not retry; ask what they want instead.")
        self.diff = diff

    def _once(self, *key):
        if key in self.edits:
            raise Stop(f"repeated identical {key[0]} on {key[1]}")

    def _done(self, *key):
        """Only a change that worked counts as repeated; after one, a failing command may fail the same way again."""
        self.edits.add(key)
        self.failures.clear()

    def list_dir(self, path="."):
        d = self.path(path)
        names = sorted(p.name + ("/" if p.is_dir() else "") for p in d.iterdir() if p.name != ".git")
        return clip("\n".join(names) or "(empty)")

    def glob(self, pattern):
        if pattern.startswith(("/", "~")) or ".." in Path(pattern).parts:
            raise ToolError("the pattern must stay inside the project")
        found = [p for p in self.root.glob(pattern) if self.root in p.resolve().parents
                 and not {".git", "node_modules"} & set(p.relative_to(self.root).parts)]
        found.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return clip("\n".join(str(p.relative_to(self.root)) + ("/" if p.is_dir() else "") for p in found[:100])
                    or "no files match")

    def grep(self, pattern, path="."):
        target = os.path.relpath(self.path(path), self.root)
        r = subprocess.run(["/usr/bin/grep", "-rnIE", "--exclude-dir=.git", "--exclude-dir=node_modules",
                            "-e", pattern, "--", target], cwd=self.root, capture_output=True, text=True, timeout=30)
        if r.returncode > 1:
            raise ToolError(r.stderr.strip())
        return clip(r.stdout or "no matches")

    def run_shell(self, command):
        if re.search(r"firefox", command, re.I) and re.search(r"\b(kill|pkill|killall|quit|renice|taskpolicy)\b", command):
            raise ToolError("commands that act on Firefox are never allowed")
        reason, outside = needs_confirmation(command, self.root)
        if reason and not self.confirm(command, reason):
            raise ToolError(f"DENIED by user ({reason}). Do not retry; do it another way or report it.")
        if free_pct() < CFG["MIN_FREE_PCT_TASK"] or pressure_level() >= CFG["PRESSURE_TRIP_LEVEL"]:
            raise Stop("memory too low to run a command")
        code, out = run_sandboxed(command, self.root, CFG["SHELL_TIMEOUT_S"], outside_ok=bool(reason and outside))
        status = f"exit {code}" if code is not None else f"TIMEOUT after {CFG['SHELL_TIMEOUT_S']}s, process group killed"
        result = f"{status}\n{out}"
        if code != 0 and not (code == 1 and not out.strip()):
            # same command, same failing output = no progress
            key = (command, re.sub(r"\d+\.\d+s", "", out))
            if key in self.failures:
                raise Stop(f"the same command failed twice with the same output: {command}")
            self.failures.add(key)
        return result

    def call(self, name, args):
        """Run one validated call. Returns the text given back to the model."""
        if len(self.calls) >= CFG["MAX_TOOL_CALLS"]:
            raise Stop(f"reached {CFG['MAX_TOOL_CALLS']} tool calls")
        signature = (name, json.dumps(args, sort_keys=True))
        last = [c[0] for c in self.calls[-2:]]
        if len(last) == 2 and last == [signature, signature]:
            raise Stop(f"same {name} call three times in a row")
        self.diff = []
        try:
            if self.mode == "plan" and name in ("write_file", "edit_file", "run_shell"):
                raise ToolError("NOT RUN, plan mode is on, so there is no result to report. Look around, then reply with a numbered plan.")
            result = getattr(self, name)(**args)
        except (ToolError, OSError, ValueError, subprocess.TimeoutExpired) as e:
            result = f"ERROR: {e}"
        self.calls.append((signature, result.split("\n", 1)[0][:100]))
        return result


def undo_plan(root, ref):
    """(files to restore, files created since the checkpoint)."""
    git = lambda *a: subprocess.run(["git", "-C", str(root), *a], capture_output=True, text=True,
                                    check=True).stdout.split("\0")[:-1]
    before = set(git("ls-tree", "-r", "-z", "--name-only", ref))
    now = set(git("ls-files", "-z", "--cached", "--others", "--exclude-standard"))
    changed = {f for f in before if f not in now} | set(git("diff", "-z", "--name-only", "--relative", ref, "--", "."))
    return sorted(changed & before), sorted(now - before)


def undo(root, ref):
    restore, created = undo_plan(root, ref)
    if restore:
        subprocess.run(["git", "-C", str(root), "restore", f"--source={ref}", "--worktree", "--", *restore], check=True)
    for name in created:
        (Path(root) / name).unlink(missing_ok=True)
