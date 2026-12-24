"""The terminal front end of the coding agent, worked like Claude Code: slash commands, @files, !shell, #notes,
permission modes, diffs on screen, resumable sessions."""
import hashlib, json, os, re, subprocess, sys, threading, time
from pathlib import Path

import agent
from common import LOGS, free_pct
from tools import READ_LIMIT, ToolError, clip, undo, undo_plan

CFG = agent.CFG
COLOUR = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
MODES = {"auto": "edits apply at once", "ask": "every file change needs your yes", "plan": "looks only, changes nothing"}
COMMANDS = {
    "/help": "this list", "/init": "write AGENTS.md, the project notes read at every start",
    "/plan": "plan first, change nothing (again to leave)", "/mode": "auto | ask | plan", "/diff": "changes since the last task began",
    "/undo": "put the files back as they were (also /rewind)", "/compact": "shrink the conversation to a summary",
    "/context": "how full the model's memory is", "/memory": "show the project notes",
    "/resume": "go back to an earlier conversation", "/clear": "forget the conversation",
    "/status": "model, mode, folder, free memory", "/exit": "quit"}
TIPS = "@file puts a file in your message   !command runs it yourself   #note saves a project note   \\ at the end: more lines"
SHOWN = {"read_file": ("Read", "path"), "write_file": ("Write", "path"), "edit_file": ("Update", "path"),
         "list_dir": ("List", "path"), "glob": ("Glob", "pattern"), "grep": ("Search", "pattern"),
         "run_shell": ("Bash", "command"), "update_plan": ("Plan", None)}
INIT = ("Look at this project (list the files, read the main ones) and write AGENTS.md in the root, at most 30 lines: "
        "what it is, how to run and test it, and the conventions to follow. State only what you saw.")


def paint(code, text):
    return f"\033[{code}m{text}\033[0m" if COLOUR else text


def printable(text):
    """File and command output must not be able to repaint the terminal."""
    return "".join(c if c.isprintable() or c in "\n\t" else repr(c)[1:-1] for c in text)


class Spinner:
    def __init__(self):
        self.on = None

    def start(self):
        if not COLOUR or self.on:
            return
        self.on = done = threading.Event()
        began = time.monotonic()

        def turn():
            for i in range(10**9):
                if done.wait(0.2):
                    return
                print(f"\r{paint(33, '·✢✳✻✽'[i % 5])} working… {paint(2, f'({time.monotonic() - began:.0f}s, Ctrl-C to stop)')}",
                      end="", flush=True)
        self.thread = threading.Thread(target=turn, daemon=True)
        self.thread.start()

    def stop(self):
        if self.on:
            self.on.set()
            self.thread.join()
            self.on = None
            print("\r\033[K", end="", flush=True)


def tool_lines(name, args, result, diff=()):
    """What one finished tool call looks like on screen."""
    label, key = SHOWN.get(name, (name, None))
    what = " ".join(str(args.get(key, "") if key else "").split())[:100]
    out = [f"{paint(32 if not result.startswith('ERROR') else 31, '⏺')} {paint(1, label)}" + (f"({printable(what)})" if what else "")]
    if result.startswith("ERROR"):
        return out + [f"  ⎿  {paint(31, printable(result[:200]))}"]
    if name == "update_plan":
        steps = [s.strip() for s in str(args.get("steps", "")).splitlines() if s.strip()]
        return out + ["     " + printable(re.sub(r"^[-*]?\s*\[[xX]\]", "☒", re.sub(r"^[-*]?\s*\[ \]", "☐", s))) for s in steps]
    if diff:
        added, gone = (sum(l.startswith(c) for l in diff) for c in "+-")
        out.append(f"  ⎿  {added} added, {gone} removed")
        out += ["     " + paint({"+": 32, "-": 31}.get(l[:1], 2), printable(l[:160])) for l in diff[:30]]
        return out + ([f"     … {len(diff) - 30} more lines"] if len(diff) > 30 else [])
    lines = result.splitlines() or [""]
    if name == "run_shell":
        shown = lines[:6] + ([f"… {len(lines) - 6} more lines"] if len(lines) > 6 else [])
        return out + [("  ⎿  " if i == 0 else "     ") + paint(2, printable(l[:160])) for i, l in enumerate(shown)]
    count = f"{len(lines) - 1} lines" if name == "read_file" else f"{len(lines)} results" if name in ("glob", "grep", "list_dir") else lines[0][:120]
    return out + [f"  ⎿  {paint(2, printable(count))}"]


def mentions(text, tools):
    """@path in a message brings the file (or a folder listing) with it."""
    added = []
    for word in re.findall(r"(?<!\S)@([\w./-]+)", text):
        try:
            path = tools.path(word.rstrip("."))
            if path.is_dir():
                added.append(f"[Folder {word}]\n{tools.list_dir(word)}")
            elif path.is_file():
                added.append(clip(tools.read_file(word.rstrip(".")), READ_LIMIT))
        except (ToolError, OSError, ValueError):
            continue
    return "\n\n".join([text, *added])


def custom(root):
    """Your own commands: .claude/commands/NAME.md becomes /NAME, and $ARGUMENTS is what follows it."""
    found = {}
    for p in sorted((root / ".claude" / "commands").glob("*.md")):
        if root in p.resolve().parents:
            found["/" + p.stem] = p
    return found


def notes_file(root):
    return next((root / n for n in ("AGENTS.md", "CLAUDE.md") if (root / n).is_file()), root / "AGENTS.md")


def remember(root, session, note):
    path = notes_file(root)
    if root not in path.resolve().parents:
        raise ValueError(f"{path.name} points outside the project")
    old = path.read_text(errors="replace") if path.exists() else ""
    path.write_text(old + ("" if not old or old.endswith("\n") else "\n") + f"- {note}\n")
    session.messages[0] = {"role": "system", "content": agent.project_context(root)}
    return path.name


class History:
    """One file per conversation, the newest ten kept for each project."""

    def __init__(self, root):
        self.folder = LOGS / "sessions"
        self.folder.mkdir(parents=True, exist_ok=True)
        self.prefix = hashlib.sha1(str(root).encode()).hexdigest()[:12]
        self.new()

    def new(self):
        self.path = self.folder / f"{self.prefix}-{time.time_ns()}.json"

    def saved(self):
        return sorted(self.folder.glob(f"{self.prefix}*.json"), key=lambda p: p.stat().st_mtime, reverse=True)

    def save(self, session):
        if len(session.messages) > 1:
            self.path.write_text(json.dumps(session.messages[1:]))
            for old in self.saved()[10:]:
                old.unlink()

    def load(self, session, path):
        session.messages = session.messages[:1] + json.loads(path.read_text())
        self.path = path


class Terminal:
    def __init__(self, root, quiet=False):
        self.root, self.quiet, self.spinner = root, quiet, Spinner()
        self.session = agent.Session(root, self.confirm)
        self.history = History(root)
        self.streamed = False

    def confirm(self, command, reason):
        self.spinner.stop()
        if reason.startswith("change ") and sys.stdin.isatty():
            print("\n" + "\n".join(paint({"+": 32, "-": 31}.get(l[:1], 2), "    " + printable(l)) for l in command.split("\n")))
            answer = input(f"  {reason}? [y/N, a = yes to all edits] ").strip().lower()
            if answer == "a":
                self.session.tools.mode = "auto"
            return answer in ("y", "a")
        return agent.ask(command, reason)  # destructive commands are asked every single time

    def say(self, line):
        self.spinner.stop()
        if not self.quiet:
            print(paint(2, printable(line)))
        self.spinner.start()

    def show(self, name, args, result):
        self.spinner.stop()
        if self.streamed:
            print()  # the model's words end before the tool line starts
            self.streamed = False
        if result is not None and not self.quiet:
            print("\n".join(tool_lines(name, args, result, self.session.tools.diff)))
        if result is None and name == "run_shell":
            return  # it may stop to ask
        self.spinner.start()

    def on_text(self, piece):
        self.spinner.stop()
        if not self.quiet:
            print(("" if self.streamed else "\n") + printable(piece), end="", flush=True)
            self.streamed = True

    def run(self, task):
        mode = self.session.tools.mode
        full = mentions(task, self.session.tools)
        if mode == "plan":
            full += "\n[Plan mode: do not do the task yet. Read what you need, then reply with a short numbered plan and stop.]"
        self.streamed = False
        self.spinner.start()
        try:
            ok, message, n = agent.run_task(full, self.root, self.confirm, self.say, self.session, self.on_text, self.show)
        except KeyboardInterrupt:
            self.spinner.stop()
            print("\n  ⎿  interrupted. Say what to do instead.")
            return False
        finally:
            self.spinner.stop()
            self.history.save(self.session)
        if self.quiet:
            print(printable(message))
        else:
            left = max(0, 100 - 100 * agent.tokens(self.session.messages) // CFG["CTX"])
            print(("" if ok else f"\n{printable(message)}") + "\n" + paint(2, f"{n} tool calls · {left}% context left · {self.session.tools.mode}"))
        return ok

    def command(self, line):
        """Handle one slash command. Returns a task to run, or None."""
        name, _, rest = line.partition(" ")
        tools, rest = self.session.tools, rest.strip()
        if name == "/clear":
            self.session = agent.Session(self.root, self.confirm)
            self.session.tools.mode = tools.mode
            self.history.new()
            print("cleared")
        elif name == "/init":
            return INIT
        elif name == "/plan" or (name == "/mode" and rest in MODES):
            tools.mode = rest if name == "/mode" else "auto" if tools.mode == "plan" else "plan"
            print(f"{tools.mode} mode: {MODES[tools.mode]}")
            if name == "/plan" and rest:
                return rest
        elif name == "/mode":
            print(f"now {tools.mode}. " + "; ".join(f"/mode {m} ({what})" for m, what in MODES.items()))
        elif name in ("/diff", "/undo", "/rewind"):
            self.undo(name)
        elif name == "/compact":
            self.compact()
        elif name == "/context":
            used = agent.tokens(self.session.messages)
            print(f"about {used} of {CFG['CTX']} tokens ({100 * used // CFG['CTX']}%), {len(self.session.messages) - 1} messages")
        elif name == "/memory":
            path = notes_file(self.root)
            print(f"{path.name}:\n{printable(path.read_text(errors='replace')[:2000])}" if path.is_file() else "no notes yet: /init, or start a line with #")
        elif name == "/resume":
            self.resume()
        elif name == "/status":
            print(f"model {CFG['MODEL_FILE']}\nmode {tools.mode}: {MODES[tools.mode]}\nfolder {self.root}\nfree memory {free_pct()}%")
        elif name in custom(self.root):
            return custom(self.root)[name].read_text(errors="replace")[:3000].replace("$ARGUMENTS", rest)
        else:
            own = "".join(f"\n{n:10} (yours)" for n in custom(self.root))
            print("\n".join(f"{n:10} {what}" for n, what in COMMANDS.items()) + own + f"\n{TIPS}")
        return None

    def undo(self, name):
        ref = self.session.checkpoint
        if not ref:
            return print("no checkpoint (needs a git repository and a finished task)")
        restore, created = undo_plan(self.root, ref)
        if name == "/diff":
            subprocess.run(["git", "-C", str(self.root), "--no-pager", "diff", ref, "--", "."])
            print("new files:", ", ".join(created) or "none")
        elif not restore and not created:
            print("nothing to undo")
        elif agent.ask(f"restore {restore}\n    delete {created}", "undo the last task"):
            undo(self.root, ref)
            self.session.messages.append({"role": "user", "content": "[I undid your last changes.]"})
            print("undone")

    def compact(self):
        if len(self.session.messages) < 3:
            return print("nothing to compact yet")
        try:
            reply = agent.chat(self.session.messages + [{"role": "user", "content": agent.HANDOFF}], tools=None, max_tokens=300)
        except OSError as e:
            return print(f"the model did not answer: {type(e).__name__}")
        self.session.messages = self.session.messages[:1] + [
            {"role": "user", "content": f"[Summary of our work so far]\n{reply['message']['content'][:1200]}"},
            {"role": "assistant", "content": "Understood."}]
        self.history.save(self.session)
        print("compacted")

    def resume(self):
        rows = []
        for path in self.history.saved():
            try:
                first = next(m["content"] for m in json.loads(path.read_text()) if m["role"] == "user")
            except (ValueError, StopIteration, OSError):
                continue
            rows.append((path, " ".join(first.split())[:70]))
        if not rows:
            return print("no earlier conversations here")
        for i, (path, title) in enumerate(rows, 1):
            print(f"{i:2}  {time.strftime('%d %b %H:%M', time.localtime(path.stat().st_mtime))}  {printable(title)}")
        pick = input("number> ").strip()
        if pick.isdigit() and 0 < int(pick) <= len(rows):
            self.history.load(self.session, rows[int(pick) - 1][0])
            print("resumed")

    def shell(self, command):
        """Your own command, typed by you: it runs as you, and the model gets to see the result."""
        try:
            r = subprocess.run(command, shell=True, cwd=self.root, capture_output=True, text=True, errors="replace", timeout=600)
        except subprocess.TimeoutExpired:
            return print("timed out")
        out = (r.stdout + r.stderr).strip()
        print(printable(out))
        self.session.messages.append({"role": "user", "content": f"[I ran `{command}` myself: exit {r.returncode}]\n{clip(out, 2000)}"})

    def line(self, text):
        """One thing typed at the prompt. False means quit."""
        if text in ("/exit", "/quit", "exit", "quit"):
            return False
        if text.startswith("!"):
            self.shell(text[1:].strip())
        elif text.startswith("#"):
            print(f"noted in {remember(self.root, self.session, text[1:].strip())}")
        elif text:
            task = self.command(text) if text.startswith("/") else text
            if task and self.run(task) and self.session.tools.mode == "plan" \
                    and input("carry out this plan? [y/N] ").strip().lower() == "y":
                self.session.tools.mode = "auto"
                self.run("Carry out the plan above.")
        return True


def completer(root):
    """Tab completes /commands and @paths."""
    def complete(text, state):
        if text.startswith("/"):
            options = [c for c in [*COMMANDS, *custom(root)] if c.startswith(text)]
        elif text.startswith("@") and ".." not in text and not text.startswith("@/"):
            part = text[1:]
            folder, _, stem = part.rpartition("/")
            base = root / folder
            options = ["@" + (f"{folder}/" if folder else "") + p.name + ("/" if p.is_dir() else "")
                       for p in (base.iterdir() if base.is_dir() else ()) if p.name.startswith(stem) and p.name != ".git"]
        else:
            options = []
        return sorted(options)[state] if state < len(options) else None
    return complete


def read_input(prompt):
    text = input(prompt)
    while text.endswith("\\"):
        text = text[:-1] + "\n" + input("  ")
    return text.strip()


def repl(a, root):
    term = Terminal(root, a.quiet)
    term.session.tools.mode = "plan" if a.plan else "ask" if a.ask else "auto"
    if a.resume and term.history.saved():
        term.history.load(term.session, term.history.saved()[0])
    task = " ".join(a.task)
    if a.quiet and not sys.stdin.isatty():
        task = f"{task}\n\n[Piped input]\n{clip(sys.stdin.read(200_000), READ_LIMIT)}".strip()
    if task:
        return 0 if term.run(task) else 1
    import readline
    readline.set_completer(completer(root))
    readline.set_completer_delims(" \t\n")
    readline.parse_and_bind("bind ^I rl_complete" if "libedit" in (readline.__doc__ or "") else "tab: complete")
    print(f"{paint(33, '✻')} {paint(1, 'local-agent')}  {CFG['MODEL_FILE']}\n  {root}\n  {paint(2, '/help for commands · ' + TIPS)}")
    quitting = False
    while True:
        mode = term.session.tools.mode
        try:
            text = read_input(f"\n{'' if mode == 'auto' else f'[{mode}] '}> ")
            quitting = False
            if not term.line(text):
                return 0
        except EOFError:
            return 0
        except KeyboardInterrupt:  # once clears the line, twice quits
            if quitting:
                return 130
            quitting = True
            print("\n(Ctrl-C again to quit)")
        except (OSError, ValueError) as e:
            print(f"error: {e}")
