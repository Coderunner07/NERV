#!/usr/bin/env python3
"""Small terminal coding agent for a local OpenAI-compatible server on 127.0.0.1."""
import threading
import argparse, json, os, re, signal, subprocess, sys, time, urllib.error, urllib.request
from pathlib import Path
from common import LOGS, RUN, config, free_pct, pid_of, pressure_level
from tools import Stop, Tools, apply_edit, checkpoint, clip, needs_confirmation, run_sandboxed, undo

CFG = config()
SYSTEM = """You are a coding agent working in one project directory. Paths are relative to the project root.
- Find things with grep, glob and list_dir, then read only what you need with read_file.
- Always read_file before changing a file. Change existing files with edit_file (exact search-and-replace). Use write_file for new files.
- Do every part of the task. After changing code, run it or its tests with run_shell (Python is python3).
- No network access. Do not install packages.
- When the task is done, reply with a short summary and no tool call."""


def _tool(name, desc, required, **props):
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {
        "type": "object", "required": required, "properties": {k: {"type": v} for k, v in props.items()}}}}


TOOLS = [
    _tool("read_file", "Read a file, optionally only lines start..end (1-based).", ["path"],
          path="string", start="integer", end="integer"),
    _tool("write_file", "Create or overwrite a file.", ["path", "content"], path="string", content="string"),
    _tool("edit_file", "Replace old with new. old must occur exactly once.", ["path", "old", "new"],
          path="string", old="string", new="string"),
    _tool("list_dir", "List a directory.", [], path="string"),
    _tool("glob", "Find files by name pattern, like **/*.py. Newest first.", ["pattern"], pattern="string"),
    _tool("update_plan", "For work with 3 or more steps: write the checklist, one step per line starting with "
          "[ ] or [x], and call again as steps finish.", ["steps"], steps="string"),
    _tool("grep", "Search files for an extended regex. Returns path:line:text.", ["pattern"],
          pattern="string", path="string"),
    _tool("run_shell", "Run a bash command in the project root. macOS: there is no timeout command; commands are stopped for you.", ["command"], command="string"),
]
SPECS = {t["function"]["name"]: t["function"]["parameters"] for t in TOOLS}
# plan mode does not even offer the tools that change things: a small model keeps trying them otherwise
LOOKING = [t for t in TOOLS if t["function"]["name"] in ("read_file", "list_dir", "glob", "grep")]


def project_context(root):
    """System prompt: rules, the file list, and the project's own AGENTS.md or CLAUDE.md."""
    r = subprocess.run(["git", "-C", str(root), "ls-files", "--cached", "--others", "--exclude-standard"],
                       capture_output=True, text=True)
    files = r.stdout.splitlines() if r.returncode == 0 else sorted(
        p.name + ("/" if p.is_dir() else "") for p in root.iterdir() if not p.name.startswith("."))
    text = f"{SYSTEM}\n\nProject files:\n" + "\n".join(files[:60])
    if len(files) > 60:
        text += f"\n...and {len(files) - 60} more"
    for name in ("AGENTS.md", "CLAUDE.md"):
        f = root / name
        if f.is_file() and root in f.resolve().parents:
            return text + f"\n\nProject instructions ({name}):\n" + f.read_text(errors="replace")[:2000]
    return text


# ---------------------------------------------------------------- model

def parse_args_json(name, raw):
    """Validate one tool call. Returns (args, None) or (None, error)."""
    if name not in SPECS:
        return None, f"unknown tool {name!r}; tools are {', '.join(SPECS)}"
    try:
        args = raw if isinstance(raw, dict) else json.loads(raw or "{}")
    except json.JSONDecodeError as e:
        return None, f"arguments are not valid JSON: {e}"
    spec = SPECS[name]
    if not isinstance(args, dict):
        return None, "arguments must be a JSON object"
    missing = [k for k in spec["required"] if k not in args]
    unknown = [k for k in args if k not in spec["properties"]]
    if missing or unknown:
        return None, f"{name}: missing {missing}, unknown {unknown}"
    for k, v in args.items():
        want = spec["properties"][k]["type"]
        if want == "integer" and isinstance(v, str) and v.strip().isdigit():
            args[k] = int(v)
        elif not isinstance(v, int if want == "integer" else str):
            return None, f"{name}: {k} must be a {want}"
    return args, None


def calls_in_text(text, names=tuple(SPECS)):
    """Small models often print the tool call instead of using the API field."""
    found, decoder, i = [], json.JSONDecoder(), 0
    first_only = False
    if not re.match(r"\s*(<tool_call>|<tools>|```(json)?\s*\{|\{)", text) and "<tool_call>" not in text:
        # a call fenced in the middle of an explanation: run just the first, later ones assume its result
        fence = re.search(r"```json\s*(?=\{)", text)
        if not fence:
            return found
        text, first_only = text[fence.end():], True
    while (i := text.find("{", i)) != -1:
        try:
            obj, end = decoder.raw_decode(text, i)
        except json.JSONDecodeError:
            i += 1
            continue
        if isinstance(obj, dict) and obj.get("name") in names and "arguments" in obj:
            found.append((obj["name"], obj["arguments"]))
            if first_only:
                break
        i = end
    return found


def chat(messages, on_text=None, tools=TOOLS, max_tokens=None):
    """One streamed completion, returned in the non-streamed shape."""
    body = {"model": "local", "messages": messages, "stream": True, "cache_prompt": True,
            "max_tokens": max_tokens or CFG["MAX_TOKENS"], "temperature": float(CFG["TEMPERATURE"]),
            "top_p": float(CFG["TOP_P"]), "top_k": CFG["TOP_K"], "min_p": 0,
            "presence_penalty": float(CFG["PRESENCE_PENALTY"])}
    if tools:
        body["tools"] = tools
    req = urllib.request.Request(f"http://127.0.0.1:{CFG['PORT']}/v1/chat/completions",
                                 json.dumps(body).encode(), {"Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never route through a proxy
    deadline = time.monotonic() + CFG["REQUEST_TIMEOUT_S"]
    content, calls, finish = [], [], None
    with opener.open(req, timeout=CFG["REQUEST_TIMEOUT_S"]) as r:
        for line in r:
            if time.monotonic() > deadline:
                raise TimeoutError(f"request exceeded {CFG['REQUEST_TIMEOUT_S']}s")
            if not line.startswith(b"data: ") or line.startswith(b"data: [DONE]"):
                continue
            chunk = json.loads(line[6:])
            if "error" in chunk:
                raise urllib.error.HTTPError(req.full_url, 500, str(chunk["error"])[:300], {}, None)
            if not chunk.get("choices"):
                continue
            choice = chunk["choices"][0]
            finish = choice.get("finish_reason") or finish
            delta = choice.get("delta") or {}
            if delta.get("content"):
                content.append(delta["content"])
                if on_text:
                    on_text(delta["content"])
            for part in delta.get("tool_calls") or []:
                fn = part.get("function") or {}
                if part.get("id") or not calls:
                    calls.append({"function": {"name": "", "arguments": ""}})
                calls[-1]["function"]["name"] += fn.get("name") or ""
                calls[-1]["function"]["arguments"] += fn.get("arguments") or ""
    return {"message": {"content": "".join(content), "tool_calls": calls}, "finish_reason": finish}


# the small model announces a step, or claims one, and then makes no tool call
ANNOUNCED = re.compile(r"(?i)\b(let me|i'll|i will|i'm going to|i am going to)\b[^\n]*:\s*$")
CLAIMED = re.compile(r"(?i)\bI(?:'ve| have)? (?:now |just )?(?:created|saved|written|wrote|updated|fixed|edited|changed|added)\b"
                     r"(?! nothing)[^.\n;?]{0,60}(?:\bfile\b|\bgame\b|\bscript\b|\bbug\b|\.\w{1,5}\b)"
                     r"|\bfile\b[^.\n]{0,40}\bhas been (?:created|saved|updated|written)\b")
NUDGE = {"announced": "(automatic check, not the user) You announced a step but called no tool. Call the tool now, "
                      "or say plainly that you cannot.",
         "claimed": "(automatic check, not the user) No file was changed: you called no tool that writes. Call it now, "
                    "or say plainly that nothing changed."}
NO_CHANGE = "\n\n⚠ No file was changed in this turn, whatever the text above says."


def unfinished(text, changed):
    """'announced', 'claimed' or None for a reply that has no tool call."""
    if ANNOUNCED.search(text.strip()):
        return "announced"
    return "claimed" if not changed and CLAIMED.search(text) else None


def tokens(messages):
    """Rough estimate, deliberately high: 3 chars per token plus the tool schemas."""
    return len(json.dumps(messages)) // 3 + 700


HANDOFF = ("Context is nearly full. Do not call tools. Write a note of at most 150 words for yourself to "
           "continue: facts learned (exact paths, names, errors), changes made and whether verified, next step.")


def compact(messages, task, tools, force=False, note_writer=None):
    """Over 50% of context: shorten old tool outputs. Over 70%: restart from a handoff note."""
    if tokens(messages) > CFG["CTX"] * 0.5:
        for m in [m for m in messages if m["role"] == "tool"][:-2]:
            m["content"] = clip(m["content"], 300)
    if not force and tokens(messages) <= CFG["CTX"] * 0.7:
        return messages
    done = "\n".join(f"- {name} {args[:100]} -> {result}" for (name, args), result in tools.calls[-15:])
    note = ""
    if note_writer and not force and tokens(messages) < CFG["CTX"] * 0.85:
        try:  # handoff-note compaction, after PatchPal's description of it
            reply = note_writer(messages + [{"role": "user", "content": HANDOFF}])["message"]["content"]
            note = f"\nYour note:\n{reply[:1200]}"
        except (urllib.error.URLError, OSError):
            pass
    if tools.plan:
        note = f"\nYour plan:\n{tools.plan}{note}"
    summary = f"{task}\n\n[Earlier history removed to save space. Done so far:]\n{done}{note}\n[Continue the task.]"
    last = next((i for i in range(len(messages) - 1, 1, -1) if messages[i]["role"] == "assistant"), None)
    tail = [dict(m) for m in messages[last:]] if last else []
    for m in tail:
        if m["role"] == "tool":
            m["content"] = clip(m["content"], 600 if force else 3000)
    return [messages[0], {"role": "user", "content": summary}] + tail


class Session:
    """A conversation about one project; follow-up tasks keep the history."""

    def __init__(self, root, confirm):
        self.tools = Tools(root, confirm)
        self.messages = [{"role": "system", "content": project_context(self.tools.root)}]
        self.checkpoint = None


def run_task(task, root, confirm, say=print, session=None, on_text=None, show=None):
    """Returns (ok, message, tool_call_count). ok means the model finished by itself."""
    if pid_of("server", "llama-server") is None:
        return False, "model server is not running (./start.sh)", 0
    free, level = free_pct(), pressure_level()
    if free < CFG["MIN_FREE_PCT_TASK"] or level >= CFG["PRESSURE_TRIP_LEVEL"]:
        return False, f"refusing to start: free memory {free}% (need {CFG['MIN_FREE_PCT_TASK']}%), pressure {level}", 0
    session = session or Session(root, confirm)
    tools = session.tools
    tools.reset()
    messages = session.messages + [{"role": "user", "content": task}]
    nudged, bad, deadline = False, 0, time.monotonic() + CFG["TASK_TIMEOUT_S"]

    def expired(*_):
        raise Stop(f"task exceeded {CFG['TASK_TIMEOUT_S']}s")

    alarmed = threading.current_thread() is threading.main_thread()
    if alarmed:
        signal.signal(signal.SIGALRM, expired)
        signal.alarm(CFG["TASK_TIMEOUT_S"])

    def malformed(why):
        nonlocal bad
        bad += 1
        say(f"  ! {why}")
        if bad > 2:
            raise Stop(f"malformed output {bad} times in a row: {why}")

    try:
        session.checkpoint = checkpoint(tools.root)
        if session.checkpoint:
            say(f"checkpoint: {session.checkpoint}")
        while time.monotonic() < deadline:
            if (RUN / "tripped").exists():
                raise Stop(f"watchdog tripped: {(RUN / 'tripped').read_text()}")
            messages = compact(messages, task, tools,
                               note_writer=lambda m: chat(m, max_tokens=300))
            try:
                choice = chat(messages, on_text, LOOKING if tools.mode == "plan" else TOOLS)
            except urllib.error.HTTPError as e:
                detail = f"{e.reason} {e.read().decode(errors='replace') if e.fp else ''}"[:300]
                if "context" in detail:
                    messages = compact(messages, task, tools, force=True)
                malformed(f"server error {e.code}: {detail}")
                continue
            msg = choice["message"]
            text = msg.get("content") or ""
            calls = [(c["function"]["name"], c["function"]["arguments"]) for c in msg.get("tool_calls") or []]
            if not calls:
                calls = calls_in_text(text)
                text = "" if calls else text
            if not calls:
                if choice.get("finish_reason") == "length" or not text.strip() or "<tool_call>" in text:
                    malformed("reply was empty, cut off, or a broken tool call")
                    if text.strip():
                        messages.append({"role": "user", "content": "Your last reply was cut off or invalid. "
                                         "Make one small tool call, or finish with one line."})
                    continue
                changed = any(name in ("write_file", "edit_file", "run_shell") and not result.startswith("ERROR")
                              for (name, _), result in tools.calls)
                problem = unfinished(text, changed)
                if problem and not nudged:
                    nudged = True
                    say("  ! it said so but did not do it; asking again")
                    messages += [{"role": "assistant", "content": text}, {"role": "user", "content": NUDGE[problem]}]
                    continue
                if problem == "announced":
                    raise Stop("it keeps announcing a step without doing it")
                text += NO_CHANGE if problem else ""
                session.messages = messages + [{"role": "assistant", "content": text}]
                return True, text.strip(), len(tools.calls)

            parsed = [(name, *parse_args_json(name, raw)) for name, raw in calls]
            ids = [f"call_{len(messages)}_{i}" for i in range(len(parsed))]
            messages.append({"role": "assistant", "content": text, "tool_calls": [
                {"id": ids[i], "type": "function", "function": {"name": n, "arguments": json.dumps(a or {})}}
                for i, (n, a, _) in enumerate(parsed)]})
            errors = [err for _, _, err in parsed if err]
            if errors:
                malformed(errors[0])
            else:
                bad = 0
            for call_id, (name, args, err) in zip(ids, parsed):
                if err:
                    result = f"ERROR: {err}. Send the call again, corrected."
                else:
                    show(name, args, None) if show else say(f"  > {name} {json.dumps(args)[:160]}")
                    result = tools.call(name, args)
                    show(name, args, result) if show else say("    " + result.split("\n", 1)[0][:160])
                    if len(tools.calls) == CFG["MAX_TOOL_CALLS"] - 4:  # little-coder's finalize warning
                        result += "\n[4 tool calls left. Finish now.]"
                messages.append({"role": "tool", "tool_call_id": call_id, "content": result})
            session.messages = list(messages)
        expired()
    except Stop as e:
        return False, f"stopped: {e}", len(tools.calls)
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        why = (RUN / "tripped").read_text() if (RUN / "tripped").exists() else repr(e)
        return False, f"stopped: model request failed: {why}", len(tools.calls)
    finally:
        if alarmed:
            signal.alarm(0)


def ask(command, reason):
    if not sys.stdin.isatty():
        return False
    # escape codes in a command could repaint the screen and hide what is being approved
    shown = "".join(c if c.isprintable() or c in "\n\t" else repr(c)[1:-1] for c in command)
    return input(f"\n  {reason}:\n    {shown}\n  allow? [y/N] ").strip().lower() == "y"


def main():
    ap = argparse.ArgumentParser(description="Local coding agent")
    ap.add_argument("task", nargs="*", help="task text; omit for an interactive prompt")
    ap.add_argument("--project", default=".", help="project directory (default: current)")
    ap.add_argument("-c", "--continue", dest="resume", action="store_true", help="resume this project's last chat")
    ap.add_argument("-p", "--print", dest="quiet", action="store_true",
                    help="print only the answer; piped input is added to the task")
    ap.add_argument("--plan", action="store_true", help="look and plan, change nothing")
    ap.add_argument("--ask", action="store_true", help="ask before every file change")
    ap.add_argument("--assistant", action="store_true", help="reminders and notes instead of coding")
    a = ap.parse_args()
    root = Path(a.project).resolve()
    if not a.assistant and (not root.is_dir() or root in (Path("/"), Path.home())):
        sys.exit(f"refusing project directory {root}: pick a specific project folder")
    if pid_of("agent", "agent.py"):
        sys.exit("another agent run is active (one request at a time)")
    RUN.mkdir(exist_ok=True)
    (LOGS / "sessions").mkdir(parents=True, exist_ok=True)
    (RUN / "agent.pid").write_text(str(os.getpid()))

    def terminated(*_):  # watchdog/stop.sh: unwind so a running shell's process group is killed
        raise SystemExit("stopped by watchdog or stop.sh")

    signal.signal(signal.SIGTERM, terminated)
    if a.assistant:
        import assistant
        try:
            return assistant.main(" ".join(a.task))
        except (KeyboardInterrupt, EOFError):
            return 130
        finally:
            (RUN / "agent.pid").unlink(missing_ok=True)
    import cli
    try:
        return cli.repl(a, root)
    finally:
        (RUN / "agent.pid").unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())
