"""Saved conversations, one small JSON file each in data/chats."""
import json
import re
import time

import remind


def _path(ident):
    if not re.fullmatch(r"[0-9-]{10,40}", ident):
        raise ValueError("no such chat")
    return remind.DATA / "chats" / f"{ident}.json"


def new_id():
    return f"{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 10**6}"


def save(ident, messages):
    if not messages:
        return
    path = _path(ident)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".new")
    temp.write_text(json.dumps(messages[-200:]))
    temp.replace(path)


def load(ident):
    return json.loads(_path(ident).read_text())


def delete(ident):
    _path(ident).unlink(missing_ok=True)


def listing():
    """Newest first, titled by the first thing you said."""
    folder = remind.DATA / "chats"
    found = sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:40] if folder.exists() else []
    out = []
    for p in found:
        try:
            messages = json.loads(p.read_text())
        except ValueError:
            continue
        title = next((m["content"] for m in messages if m["role"] == "user"), "(empty)")
        out.append({"id": p.stem, "title": " ".join(title.split())[:60]})
    return out
