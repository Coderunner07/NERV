#!/usr/bin/env python3
"""Web UI for the assistant (chat, reminders, and Cowork on a folder you name).

ui.py            this Mac only (127.0.0.1)
ui.py --phone    also on your Tailscale address (encrypted, your devices only)
ui.py --lan      also on your Wi-Fi address (NOT encrypted: trusted home network only)
"""
import clean
import argparse, hmac, ipaddress, json, os, re, secrets, signal, struct, subprocess, sys, threading, time, traceback, urllib.error, zlib
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

import assistant, chats, cowork, docs, duet, files, office, remind, skills
from tools import Stop
from common import ROOT, RUN, config, free_pct, pid_of

CFG = config()
model_lock = threading.Lock()  # one model request at a time
history = []  # what the model sees
current = {"id": "", "messages": []}  # what you see, saved to data/chats
stop = threading.Event()
PENDING = "(still working…)"


def access_key():
    path = remind.DATA / "ui-key"
    if not path.exists():
        remind.DATA.mkdir(exist_ok=True)
        path.touch(mode=0o600)
        path.write_text(secrets.token_urlsafe(18))
    return path.read_text().strip()


def icon(size=180):
    """Home-screen icon drawn in code: an orange hexagon ring on black."""
    def pixel(x, y):
        dx, dy = abs(x - size / 2) / size, abs(y - size / 2) / size
        d = max(dx * 0.866 + dy * 0.5, dy)  # distance in a hexagon
        return b"\xff\x7a\x1a" if 0.24 < d < 0.36 or d < 0.09 else b"\x05\x04\x03"

    raw = b"".join(b"\0" + b"".join(pixel(x, y) for x in range(size)) for y in range(size))
    chunk = lambda tag, data: struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def state():
    with remind.store() as items:
        open_items = sorted((dict(i) for i in items if not i["done"]), key=lambda i: i["due"])
    return {"reminders": open_items, "now": f"{datetime.now():%Y-%m-%d %H:%M}",
            "model": "ready" if pid_of("server", "llama-server") else "off", "free": free_pct(),
            "personality": assistant.read("personality.md", assistant.START),
            "facts": assistant.read(assistant.MEMORY, ""),
            "history": current["messages"], "chat": current["id"], "chats": chats.listing(), "needs": duet.needs()}


approvals = {}  # id -> [event, answer], while a chat turn waits for your Allow / Deny
APPROVAL_WAIT_S = 300


def approver(emit):
    """The web UI's y/N: show the card in the chat and wait. No answer means no."""
    def ask(command, reason):
        ident = secrets.token_urlsafe(8)
        waiting = approvals[ident] = [threading.Event(), False]
        command = duet.visible(command)
        try:
            if not emit(approve={"id": ident, "reason": reason, "code": command}):
                return False
            # a line each second pushes the card through if the browser is holding it, and notices a closed page
            end = time.time() + APPROVAL_WAIT_S
            while not waiting[0].wait(1) and time.time() < end and emit(ping=True):
                pass
            return waiting[1]
        finally:
            del approvals[ident]
    return ask


def draft_skill(task, code):
    """The model writes (or changes) the script into the editor. Saving it is your approval."""
    if len(code) > 3500:
        raise ValueError("too long for the model to change; edit it by hand")
    new = ask_model(
        "Write one self-contained Python 3 script, standard library only unless told otherwise. It reads sys.argv, prints "
        "its result and may write only in the current folder. Only if it needs the internet, make the first line exactly "
        "'# internet: yes'. Reply with the code only.",
        f"Task: {task}" + (f"\n\nCurrent code to change:\n{code}" if code.strip() else ""))
    if new["finish_reason"] == "length":
        raise ValueError("the script did not fit; ask for something smaller")
    text = new["message"]["content"].strip()
    fenced = re.search(r"```(?:python)?\n(.*?)```", text, re.S)
    return {"code": (fenced[1] if fenced else text).strip() + "\n"}


OFFERED = {".py", ".pptx", ".xlsx", ".docx", ".csv", ".txt", ".pdf", ".png", ".jpg", ".zip", ".mp3", ".mp4"}


def made_since(when):
    """Files a turn produced (documents or a skill's output), to offer for download."""
    found = [p for folder in (docs.DOCS, assistant.WORKSPACE) if folder.exists() for p in folder.iterdir()
             if p.is_file() and not p.name.startswith(".") and p.stat().st_mtime >= when
             # nothing that could run as a page; .svg only the charts drawn by this program
             and (p.suffix.lower() in OFFERED or (p.suffix == ".svg" and folder == docs.DOCS))]
    return sorted(found)[:6]


def made_file(name):
    """The file behind 'documents/x.xlsx' or 'workspace/y', and nothing outside those two folders."""
    for folder in (docs.DOCS, assistant.WORKSPACE):
        path = (folder / Path(name).name).resolve()  # resolving first means a symlink cannot lead elsewhere
        if name == f"{folder.name}/{path.name}" and path.parent == folder.resolve() and path.is_file():
            return path
    raise ValueError("no such file")


def code_stamp():
    return max(p.stat().st_mtime for p in ROOT.glob("*.py"))


def restart_if_updated(stamp):
    """The page is read from disk each time, so an old server behind a new page misleads: restart it."""
    if code_stamp() == stamp or model_lock.locked() or duet.busy():
        return
    try:
        for p in ROOT.glob("*.py"):
            compile(p.read_text(), p.name, "exec")  # not while a file is half written
    except SyntaxError:
        return
    print("the code changed: restarting the web UI", flush=True)
    os.execv(sys.executable, [sys.executable, *sys.argv])


def switch_chat(ident=None):
    """Start a new chat, or open a saved one. The model gets only its last few messages."""
    if not model_lock.acquire(blocking=False):
        raise ValueError("still working on the previous message")
    try:
        messages = chats.load(ident) if ident else []
        current["id"], current["messages"] = ident or chats.new_id(), messages
        history[:] = [dict(m) for m in messages[-6:]]
        while history and history[0]["role"] != "user":
            history.pop(0)
        assistant.write("recent.json", json.dumps(history))
        cowork.sessions.clear()
    finally:
        model_lock.release()


def chat(text, emit, attached=(), folder=""):
    if not model_lock.acquire(blocking=False):
        return emit(error="still working on the previous message")
    stop.clear()
    answer, send = [], emit

    def emit(**event):
        if "token" in event:
            if stop.is_set():
                raise Stop("by you")
            answer.append(event["token"])
        elif "tool" in event and answer and answer[-1] != "\n\n":
            answer.append("\n\n")  # keep the saved text readable across tool steps
        return send(**event)

    emit.may_approve = send.may_approve
    # saved before the work starts: leaving the page, or a crash, must not look like a lost chat
    exchange = [{"role": "user", "content": text}, {"role": "assistant", "content": PENDING}]
    current["messages"] += exchange
    chats.save(current["id"], current["messages"])
    try:
        if folder:
            if not emit.may_approve:
                return emit(error="Cowork works on this Mac or over Tailscale only")
            if not assistant.use_model(False, lambda s: emit(status=s)):
                return emit(error="model did not start")
            try:
                cowork.run(folder, text, approver(emit), emit, stop.is_set)
            except ValueError as e:
                return emit(error=str(e))
            return emit(done=True)
        if assistant.bare_magi(text):
            emit(token="Put your question after /magi, for example: /magi should I buy it?")
            return emit(done=True)
        letters = clean.command(text)
        if letters is not None:
            emit(status="looking through the disk…")
            emit(token=clean.run(letters, emit.may_approve))
            return emit(done=True)
        status = lambda s: emit(status=s)
        started = time.time() - 1
        question = assistant.magi_question(text)
        if question:
            if not assistant.use_model(False, status):
                return emit(error="model did not start")
            verdict = assistant.council(question, lambda u, s, r: emit(magi={"unit": u, "state": s}))
            emit(token=verdict)
            return emit(done=True)
        def say(line):  # "  > tool: result" lines become notes, the rest is progress
            if stop.is_set():
                raise Stop("by you")
            emit(tool=line.strip(" >")) if line.startswith("  >") else emit(status=line)

        seen = assistant.Web()
        if emit.may_approve:
            seen.approve = approver(emit)
        reply = assistant.converse(history, text, attached, lambda s: emit(token=s), say, seen=seen)
        assistant.record(history, text, reply)
        for path in made_since(started):
            emit(file=f"{path.parent.name}/{path.name}")
        emit(done=True)
        assistant.reflect()
    except Stop:
        if history and history[-1]["role"] != "assistant":
            history.append({"role": "assistant", "content": "(stopped by the user)"})
        send(token="\n(stopped)")
        answer.append("\n(stopped)")
        send(done=True)
    except (urllib.error.URLError, TimeoutError, ConnectionError, subprocess.SubprocessError) as e:
        why = (RUN / "tripped").read_text() if (RUN / "tripped").exists() else type(e).__name__
        emit(error=f"model unavailable: {why}")
    except Exception as e:  # anything else must still reach the screen, not just end the stream
        traceback.print_exc()
        emit(error=f"something broke: {type(e).__name__}")
    finally:
        exchange[1]["content"] = "".join(answer)
        chats.save(current["id"], current["messages"])
        model_lock.release()


def ask_model(system, user):
    """One tool-less request, for the Docs and Skills pages."""
    if not model_lock.acquire(blocking=False):
        raise ValueError("still working on the previous message")
    try:
        if not assistant.use_model(False, lambda s: None):
            raise ValueError("model did not start")
        return assistant.chat([{"role": "system", "content": system}, {"role": "user", "content": user}], tools=None)
    except (urllib.error.URLError, TimeoutError, ConnectionError, subprocess.SubprocessError) as e:
        raise ValueError(f"model unavailable: {type(e).__name__}")
    finally:
        model_lock.release()


def revise(instruction, text):
    """Rewrite the selected passage (or draft into an empty page). Nothing is saved here."""
    if len(text) > 3500:
        raise ValueError("too long for the model at once: select one section")
    reply = ask_model(
        "You edit a student's document written in Markdown. Reply with only the new text, no preamble. Keep their "
        "language. Never invent sources, quotes or numbers: write [check] instead.",
        f"Instruction: {instruction}\n\nText:\n{text or '(empty: write it)'}")
    new, cut = reply["message"]["content"].strip(), reply["finish_reason"] == "length"
    if not new or (cut and text):
        raise ValueError("the answer did not fit; select a shorter passage")
    return {"text": new + ("\n" if text.endswith("\n") else ""), "cut": cut}


def office_api(action, body):
    """(response,) or (bytes, content type) for the Sheets and Slides pages."""
    if action == "import":
        source = files.UPLOADS / Path(str(body["file"])).name  # only something uploaded here
        if not source.is_file():
            raise ValueError("upload not found")
        return (office.import_file(source),)
    if action == "pdf":  # a real PDF of the saved .docx, .xlsx or .pptx
        kind = str(body["kind"])
        path = (docs.path_for(body["name"]).with_suffix(".docx") if kind == "doc" else office.need(str(body["name"]), kind).with_suffix(
            ".xlsx" if kind == "sheet" else ".pptx"))
        return (office.convert(path, ".pdf"), "application/pdf")
    if action == "image":
        source = files.UPLOADS / Path(str(body["file"])).name
        if not source.is_file():
            raise ValueError("upload not found")
        return ({"path": office.add_image(source)},)
    if action == "ask":
        return (ask_sheet(str(body["instruction"])[:600], body["rows"]),)
    kind = str(body["kind"])
    if kind not in ("sheet", "deck"):
        raise ValueError("unknown kind")
    if action == "list":
        return ({"names": office.listing(kind)},)
    name = str(body["name"])
    if action == "open":
        if kind == "sheet":
            index = int(body.get("sheet") or 0)
            return ({"rows": office.read_sheet(name, index), "formats": office.read_formats(name, index),
                     "sheets": office.sheet_names(name)},)
        return ({"text": office.read_deck(name)},)
    if action == "save":
        if kind == "sheet":
            path = office.write_sheet(name, body["rows"], int(body.get("sheet") or 0), body.get("formats"))
        else:
            path = office.write_deck(name, str(body["text"]), body.get("theme"))
        return ({"name": path.stem},)
    if action == "addsheet" and kind == "sheet":
        return ({"sheets": office.add_worksheet(name, body["title"])},)
    if action == "file":
        path = office.need(name, kind)
        return (path.with_suffix(".xlsx" if kind == "sheet" else ".pptx").read_bytes(), "application/octet-stream")
    raise ValueError("unknown action")


def ask_sheet(instruction, rows):
    """The model proposes cell changes; the page applies them unsaved, so you can undo."""
    shown = "\n".join(f"{chr(65 + c % 26)}{r}={v}" for r, row in enumerate(rows[:60], 1) for c, v in enumerate(row[:26]) if v)
    if len(shown) > 5000:
        raise ValueError("the sheet is too big for the model to read at once")
    reply = ask_model(
        "You edit a spreadsheet. Reply with only the cells to change, one per line, like B2=900 or B9==SUM(B2:B8). "
        "Formulas may use + - * / SUM AVERAGE MIN MAX COUNT ROUND ABS IF.",
        f"Cells now:\n{shown or '(empty sheet)'}\n\nInstruction: {instruction}")
    cells = office.parse_cells(reply["message"]["content"])
    if not cells:
        raise ValueError("it did not answer with cell changes; try saying it differently")
    return {"cells": cells}


def idle_seconds():
    """Time since anyone used the model: llama-server logs every request, whoever sent it."""
    try:
        return time.time() - (ROOT / "logs" / "server.log").stat().st_mtime
    except OSError:
        return 0


def unload_when_idle():
    """Give the memory back: stop the model after IDLE_UNLOAD_MIN quiet minutes."""
    stamp = code_stamp()
    while True:
        time.sleep(30)
        restart_if_updated(stamp)
        idle = idle_seconds() > CFG["IDLE_UNLOAD_MIN"] * 60
        if idle and pid_of("server", "llama-server") and not pid_of("agent", "agent.py") and not model_lock.locked():
            subprocess.run([str(ROOT / "stop.sh")], capture_output=True, timeout=60)


class Handler(BaseHTTPRequestHandler):
    allowed_hosts = set()
    key = ""

    def log_message(self, *_):
        pass

    def send(self, code, body, kind="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        # no other site may frame these pages, and they may load or send nothing anywhere else
        self.send_header("Content-Security-Policy", "default-src 'self' 'unsafe-inline' data: blob:; frame-ancestors 'self'")
        self.end_headers()
        self.wfile.write(data)

    def encrypted(self):
        """This Mac or Tailscale. Over plain Wi-Fi the key can be overheard, so no code may be approved there."""
        # both ends: some public networks hand out 100.64 addresses too
        ends = (ipaddress.ip_address(a) for a in (self.client_address[0], self.connection.getsockname()[0]))
        return all(ip.is_loopback or ip in ipaddress.ip_network("100.64.0.0/10") for ip in ends)

    def trusted(self, need_key=True):
        # Host check stops DNS rebinding; a custom header cannot be sent cross-site without a preflight we never grant
        if self.headers.get("Host") not in self.allowed_hosts:
            return False
        return not need_key or hmac.compare_digest(self.headers.get("X-Key", ""), self.key)

    def do_GET(self):
        if not self.trusted(need_key=False):
            return self.send(403, {"error": "forbidden"})
        if self.path == "/":
            self.send(200, (ROOT / "ui.html").read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/docs":
            self.send(200, (ROOT / "docs.html").read_bytes(), "text/html; charset=utf-8")
        elif self.path in ("/sheets", "/slides"):
            self.send(200, (ROOT / f"{self.path[1:]}.html").read_bytes(), "text/html; charset=utf-8")
        elif self.path in ("/office.css", "/office.js", "/formula.js", "/editor.js"):
            self.send(200, (ROOT / self.path[1:]).read_bytes(), "text/css" if self.path.endswith("css") else "text/javascript")
        elif re.fullmatch(r"/media/[0-9a-f]{8,}\.png", self.path):
            picture = docs.DOCS / self.path[1:]
            self.send(200, picture.read_bytes(), "image/png") if picture.is_file() else self.send(404, {"error": "no such picture"})
        elif self.path == "/tasks":
            self.send(200, (ROOT / "tasks.html").read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/api/tasks" and self.trusted():
            self.send(200, {"tasks": duet.listing()})
        elif self.path == "/skills":
            self.send(200, (ROOT / "skills.html").read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/api/skills" and self.trusted():
            self.send(200, {"skills": [p.stem for p in sorted(skills.SKILLS.glob("*.py"))]})
        elif self.path == "/api/docs" and self.trusted():
            self.send(200, {"docs": docs.listing()})
        elif self.path == "/icon.png":
            self.send(200, icon(), "image/png")
        elif self.path == "/api/state" and self.trusted():
            self.send(200, state())
        else:
            self.send(403 if self.path.startswith("/api/") else 404, {"error": "forbidden"})

    def do_POST(self):
        if not self.trusted():
            return self.send(403, {"error": "forbidden"})
        try:
            length = int(self.headers.get("Content-Length", 0))
            if self.path == "/api/upload":
                if not 0 < length <= files.MAX_BYTES:
                    return self.send(413, {"error": "file too large"})
                saved = files.save_upload(unquote(self.headers.get("X-Name", "upload")), self.rfile.read(length))
                return self.send(200, {"file": saved.name})
            if not 0 < length <= (400_000 if self.path.startswith(("/api/docs", "/api/office")) else 60_000 if self.path.startswith("/api/skills") else 8000):
                return self.send(413, {"error": "too long"})
            body = json.loads(self.rfile.read(length))
            if self.path == "/api/stop":
                stop.set()
                for waiting in list(approvals.values()):  # a card nobody will answer counts as Deny
                    waiting[0].set()
                return self.send(200, {})
            if self.path in ("/api/chats/new", "/api/chats/open", "/api/chats/delete"):
                if self.path == "/api/chats/new":
                    switch_chat()
                elif self.path == "/api/chats/open":
                    switch_chat(str(body["id"]))
                else:
                    chats.delete(str(body["id"]))
                    if body["id"] == current["id"]:
                        switch_chat()
                return self.send(200, state())
            if self.path == "/api/approve" or self.path.startswith(("/api/skills", "/api/tasks")):
                if not self.encrypted():
                    return self.send(403, {"error": "not over plain Wi-Fi: use this Mac or --phone"})
                if self.path == "/api/approve":
                    ident = str(body["id"])
                    waiting = approvals[ident] if ident in approvals else duet.cards[ident]
                    waiting[1] = body.get("ok") is True
                    waiting[0].set()
                    return self.send(200, {})
                if self.path in ("/api/tasks/add", "/api/tasks/delete"):
                    duet.add(str(body["text"])) if self.path.endswith("add") else duet.delete(str(body["id"]))
                    return self.send(200, {})
                if self.path == "/api/skills":
                    return self.send(200, skills.read(str(body["name"])))
                if self.path == "/api/skills/draft":
                    return self.send(200, draft_skill(str(body["task"])[:600], str(body["code"])))
                if self.path == "/api/skills/save":  # pressing the button is the approval
                    skills.save(str(body["name"]), str(body["description"]), str(body["code"]), lambda *_: True)
                elif self.path == "/api/skills/delete":
                    skills.delete(str(body["name"]))
                elif self.path == "/api/skills/run":
                    out = skills.run(str(body["name"]), str(body["args"])[:500], assistant.WORKSPACE, lambda *_: False)
                    return self.send(200, {"output": out})
                else:
                    return self.send(404, {"error": "not found"})
                return self.send(200, {})
            if self.path.startswith("/api/office/"):
                return self.send(200, *office_api(self.path.removeprefix("/api/office/"), body))
            if self.path == "/api/file":
                return self.send(200, made_file(str(body["name"])).read_bytes(), "application/octet-stream")
            if self.path == "/api/docs":
                return self.send(200, {"text": docs.read(body["name"])})
            if self.path == "/api/docs/comments":
                items = docs.comment(body["name"], body["action"], body.get("text", ""), body.get("quote", ""), int(body.get("id") or 0)) \
                    if body.get("action") else docs.comments(body["name"])
                return self.send(200, {"comments": items})
            if self.path == "/api/docs/versions":
                return self.send(200, {"versions": docs.versions(body["name"])})
            if self.path == "/api/docs/version":
                return self.send(200, {"text": docs.version_text(body["name"], body["stamp"])})
            if self.path == "/api/docs/save":
                return self.send(200, {"name": docs.write(body["name"], str(body["text"]), body.get("style")).stem})
            if self.path == "/api/docs/word":
                return self.send(200, docs.path_for(body["name"]).with_suffix(".docx").read_bytes(),
                                 "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
            if self.path == "/api/docs/revise":
                return self.send(200, revise(str(body["instruction"])[:600], str(body["text"])))
            if self.path == "/api/chat":
                attached = []
                if body.get("file"):  # only ever a file previously uploaded here, never an arbitrary path
                    attached = [files.UPLOADS / Path(str(body["file"])).name]
                    if not attached[0].is_file():
                        raise ValueError("upload not found")
                return self.stream(str(body["text"])[:4000], attached, str(body.get("folder") or "")[:500])
            if self.path == "/api/remind":
                remind.add(str(body["text"])[:300], str(body["when"]), str(body.get("repeat", "")))
            elif self.path in ("/api/done", "/api/delete"):
                remind.finish(int(body["id"]), delete=self.path == "/api/delete")
            else:
                return self.send(404, {"error": "not found"})
            self.send(200, state())
        except (KeyError, ValueError, TypeError, FileNotFoundError, SyntaxError, subprocess.SubprocessError) as e:
            self.send(400, {"error": str(e)})

    def stream(self, text, attached=(), folder=""):
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()

        def emit(**event):
            try:
                self.wfile.write(json.dumps(event).encode() + b"\n")
                self.wfile.flush()
                return True
            except OSError:  # phone went to sleep; finish the turn anyway so the reminder still gets set
                return False

        emit.may_approve = self.encrypted()

        # typed paths are honoured only from this Mac; a phone can only send what it uploads
        if not attached and self.client_address[0] != "127.0.0.1":
            text = text.replace("/", "\u2215") if files.paths_in(text) else text
        chat(text, emit, attached, folder)


def tailscale_ip():
    try:
        r = subprocess.run(["tailscale", "ip", "-4"], capture_output=True, text=True, timeout=10)
        return r.stdout.split()[0] if r.returncode == 0 and r.stdout.strip() else None
    except (OSError, subprocess.SubprocessError):
        return None


def lan_ip():
    for iface in ("en0", "en1"):
        r = subprocess.run(["/usr/sbin/ipconfig", "getifaddr", iface], capture_output=True, text=True)
        if r.stdout.strip():
            return r.stdout.strip()
    return None


def serve(hosts, port):
    Handler.key = access_key()
    Handler.allowed_hosts = {f"{h}:{port}" for h in hosts} | {f"localhost:{port}"}
    servers = [ThreadingHTTPServer((h, port), Handler) for h in hosts]  # named addresses only, never 0.0.0.0
    for s in servers[1:]:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    return servers[0]


def replace_old(port):
    """Starting the UI again takes over from an earlier copy of this UI, and from nothing else."""
    lsof = lambda: subprocess.run(["/usr/sbin/lsof", "-nP", "-t", f"-iTCP:{port}", "-sTCP:LISTEN"],
                                  capture_output=True, text=True).stdout.split()
    for pid in lsof():
        command = subprocess.run(["/bin/ps", "-o", "command=", "-p", pid], capture_output=True, text=True).stdout
        if str(ROOT / "ui.py") not in command:
            sys.exit(f"port {port} is used by another program (pid {pid}); change UI_PORT in config.env")
        print(f"replacing the web UI that was already running (pid {pid})")
        os.kill(int(pid), signal.SIGTERM)
    for _ in range(50):
        if not lsof():
            return
        time.sleep(0.1)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--phone", action="store_true")
    ap.add_argument("--lan", action="store_true")
    ap.add_argument("--no-open", action="store_true")
    a = ap.parse_args()
    hosts = ["127.0.0.1"]
    for wanted, find, name in ((a.phone, tailscale_ip, "Tailscale"), (a.lan, lan_ip, "Wi-Fi")):
        if wanted:
            ip = find()
            if not ip:
                sys.exit(f"no {name} address found" + (" (open Tailscale and sign in)" if a.phone else ""))
            hosts.append(ip)
    port = CFG["UI_PORT"]
    saved = chats.listing()
    current["id"] = saved[0]["id"] if saved else chats.new_id()
    current["messages"] = chats.load(current["id"]) if saved else json.loads(assistant.read("recent.json", "[]"))
    history.extend(json.loads(assistant.read("recent.json", "[]")))
    replace_old(port)
    server = serve(hosts, port)
    shown = Handler.key if sys.stdout.isatty() else "<key in data/ui-key>"  # a log file must not hold the key
    for h in hosts:
        print(f"{'this Mac' if h == '127.0.0.1' else 'iPhone  '}: http://{h}:{port}/#{shown}", flush=True)
    duet.start(model_lock, lambda since: [f"{p.parent.name}/{p.name}" for p in made_since(since)])
    threading.Thread(target=unload_when_idle, daemon=True).start()
    if not a.no_open:
        subprocess.run(["/usr/bin/open", f"http://127.0.0.1:{port}/#{Handler.key}"])
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
