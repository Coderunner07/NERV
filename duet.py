"""Tasks: a preview of how Claude Duet works, on the local model. Hand over a job, it runs in the background,
shows a card when a step needs your yes, and keeps the result. No step is ever approved for you."""
import json, secrets, threading, time

import assistant, remind
from common import RUN
from tools import Stop

WAIT_S = 24 * 3600  # an unanswered card then counts as Deny
KEEP = 40
lock, wake, cards = threading.RLock(), threading.Event(), {}  # cards: id -> [event, answer]


def visible(command):
    """Hidden or right-to-left characters must not disguise what you are allowing."""
    return "".join(c if c.isprintable() or c == "\n" else repr(c)[1:-1] for c in command)


def listing():
    """Newest first."""
    with lock:
        path = remind.DATA / "tasks.json"
        return json.loads(path.read_text()) if path.exists() else []


def _save(tasks):
    remind.DATA.mkdir(exist_ok=True)
    temp = remind.DATA / "tasks.json.new"
    temp.write_text(json.dumps(tasks[:KEEP]))
    temp.replace(remind.DATA / "tasks.json")


def update(ident, **fields):
    """Change one task. False if you deleted it meanwhile."""
    with lock:
        tasks = listing()
        found = next((t for t in tasks if t["id"] == ident), None)
        if found:
            found.update(fields)
            _save(tasks)
        return bool(found)


def add(text):
    text = text.strip()[:2000]
    if not text:
        raise ValueError("say what the task is")
    with lock:
        _save([{"id": secrets.token_urlsafe(8), "text": text, "status": "queued", "result": "", "steps": [],
                "card": None, "files": [], "created": time.strftime("%d %b %H:%M")}] + listing())
    wake.set()


def delete(ident):
    with lock:
        tasks = listing()
        for t in tasks:
            if t["id"] == ident and t["card"] and t["card"]["id"] in cards:
                cards[t["card"]["id"]][0].set()  # deleting a waiting task is a Deny
        _save([t for t in tasks if t["id"] != ident])


def needs():
    return sum(t["status"] == "needs you" for t in listing())


def busy():
    return any(t["status"] in ("working", "needs you") for t in listing())


def _tell(title, text):
    try:
        remind.notify(title, " ".join(text.split())[:180])
    except Exception:  # a missing notification must not fail the task
        pass


def run(task, model_lock, produced):
    """One task, with model_lock held; it is let go while a card waits so you can keep chatting."""
    ident, steps, started = task["id"], [], time.time() - 1

    def say(line):
        steps.append(line.strip(" >")[:200])
        if not update(ident, steps=steps[-20:]):
            raise Stop("deleted")

    def ask(command, reason):
        card, waiting = secrets.token_urlsafe(8), [threading.Event(), False]
        cards[card] = waiting
        if not update(ident, status="needs you", card={"id": card, "reason": reason, "code": visible(command)}):
            raise Stop("deleted")
        _tell("NERV needs you", reason)
        model_lock.release()
        try:
            waiting[0].wait(WAIT_S)
        finally:
            model_lock.acquire()
            cards.pop(card, None)
        if not update(ident, status="working", card=None):
            raise Stop("deleted")
        assistant.use_model(False, say)  # it may have been unloaded while waiting
        return waiting[1]

    try:
        if not assistant.use_model(False, say):
            raise ValueError("model did not start")
        seen = assistant.Web()
        seen.approve = ask
        result = assistant.turn([], task["text"], say=say, seen=seen)
        update(ident, status="done", card=None, result=result, files=produced(started))
        _tell("NERV finished a task", result)
    except Stop:
        pass
    except Exception as e:  # whatever broke, the queue goes on and you see why
        tripped = RUN / "tripped"  # written by the memory watchdog when it stops the model
        why = (f"the memory watchdog stopped the model: {tripped.read_text()}. Close some apps and add it again."
               if tripped.exists() else f"{type(e).__name__}: {e}")
        update(ident, status="failed", card=None, result=why[:500])


def work(model_lock, produced):
    while True:
        wake.clear()
        task = next((t for t in reversed(listing()) if t["status"] == "queued"), None)
        if not task:
            wake.wait(30)
            continue
        with model_lock:
            if update(task["id"], status="working"):
                run(task, model_lock, produced)


def start(model_lock, produced):
    for t in listing():
        if t["status"] in ("working", "needs you"):
            update(t["id"], status="failed", card=None, result="Interrupted by a restart. Add it again.")
    threading.Thread(target=work, args=(model_lock, produced), daemon=True).start()
