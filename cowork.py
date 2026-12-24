"""Cowork: the coding agent pointed at one of your folders from the web UI, with a backup taken first."""
import os
import shutil
import subprocess
import time
from pathlib import Path

import agent
import remind
from common import ROOT, pid_of
from tools import Stop

HOME = Path.home()
MAX_FILES, KEEP = 5000, 3
NOTE = ("\n\nThis is a folder of the user's everyday files, not necessarily code. Do what they ask with the tools: read_file "
        "also reads PDF, Word and pictures. Move or rename with run_shell mv -n (never overwrite). For 3 or more steps "
        "call update_plan first. Finish with a short plain summary of what you changed.")
sessions = {}  # folder -> Session, so a follow-up remembers the last task


def folder(text):
    """The folder to work in: inside your home, not hidden, not app data, not this assistant."""
    path = Path(text.strip()).expanduser()
    path = (path if path.is_absolute() else HOME / path).resolve()
    if not path.is_dir():
        raise ValueError(f"no folder at {text!r}")
    if HOME not in path.parents:
        raise ValueError("pick a folder inside your home folder, not the home folder itself")
    parts = path.relative_to(HOME).parts
    if parts[0] == "Library" or any(p.startswith(".") for p in parts):
        raise ValueError("app data and hidden folders are off limits")
    if path == ROOT or ROOT in path.parents or path in ROOT.parents:
        raise ValueError("that folder contains the assistant itself")
    return path


def backup(path):
    """A copy before the agent touches anything. APFS clones, so it takes almost no space or time."""
    count = 0
    for _, _, names in os.walk(path):
        count += len(names)
        if count > MAX_FILES:
            raise ValueError(f"more than {MAX_FILES} files: pick a smaller folder")
    store = remind.DATA / "cowork-backups"
    store.mkdir(parents=True, exist_ok=True)
    target = store / f"{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 10**6}-{path.name}"
    r = subprocess.run(["/bin/cp", "-cRp", str(path), str(target)], capture_output=True, text=True, timeout=300)
    if r.returncode:
        raise ValueError(f"could not back the folder up, so nothing was started: {r.stderr.strip()[-200:]}")
    for old in sorted(store.iterdir())[:-KEEP]:
        shutil.rmtree(old, ignore_errors=True)
    return target


def run(where, task, confirm, emit, stopped):
    """One cowork task. emit gets token/tool/status/plan events; stopped() is the Stop button."""
    if pid_of("agent", "agent.py"):
        raise ValueError("a terminal agent run is active")
    root = folder(where)
    copy = backup(root)
    emit(tool=f"backup kept at {copy}")
    session = sessions.get(str(root))
    if not session:
        session = sessions[str(root)] = agent.Session(root, confirm)
        session.messages[0]["content"] += NOTE
    session.tools.confirm = confirm
    plan = [""]

    def check():
        if stopped():
            raise Stop("by you")

    def say(line):
        check()
        if line.startswith("  >"):
            emit(tool=line.strip(" >"))
        else:
            emit(status=line.strip())
        if session.tools.plan != plan[0]:
            plan[0] = session.tools.plan
            emit(plan=plan[0])

    def on_text(piece):
        check()
        emit(token=piece)

    ok, message, count = agent.run_task(task, root, confirm, say, session=session, on_text=on_text)
    if session.tools.plan != plan[0]:
        emit(plan=session.tools.plan)
    if not ok:
        emit(token=f"\n{message}")
    emit(tool=f"{count} tool calls in {root}")
