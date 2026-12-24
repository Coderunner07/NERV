#!/usr/bin/env python3
"""Reminders that work without the model.  remind.py add "call mum" "tomorrow 6pm" [--repeat daily]
| list | done ID | delete ID
| discord < url.txt  (send reminders to a Discord webhook too) | discord off
| enable / disable (the once-a-minute background checker) | check (what the checker runs)."""
import argparse, calendar, contextlib, fcntl, json, os, plistlib, re, subprocess, sys, time
from datetime import datetime, timedelta
from pathlib import Path
from common import ROOT

DATA = ROOT / "data"
NAGS, NAG_EVERY = 3, timedelta(hours=1)  # re-notify until marked done
DAYS = [d.lower() for d in calendar.day_name]
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
MONTH = "|".join(m.lower() + "|" + m[:3].lower() for m in calendar.month_name[1:])


def absolute_date(s, now):
    """'friday 08-01-2027 12:25' (day first), 'january 7th 10am', '7 jan 2027' -> '2027-01-07 ...'."""
    s = re.sub(rf"^(?:{'|'.join(d + '|' + d[:3] for d in DAYS)}) (?=\d{{1,2}}[-/]\d|\d{{4}}-|\d{{1,2}}(?:st|nd|rd|th)? (?:{MONTH})|(?:{MONTH}) \d)", "", s)
    m = re.fullmatch(r"(\d{1,2})[-/](\d{1,2})[-/](\d{4})( .*)?", s)
    if m:
        return f"{m[3]}-{int(m[2]):02}-{int(m[1]):02}{m[4] or ''}"
    m = re.fullmatch(rf"(?:(\d{{1,2}})(?:st|nd|rd|th)? ({MONTH})|({MONTH}) (\d{{1,2}})(?:st|nd|rd|th)?)( \d{{4}})?( .*)?", s)
    if not m:
        return s
    day, month = int(m[1] or m[4]), MONTHS.index((m[2] or m[3])[:3]) + 1
    year = int(m[5]) if m[5] else now.year + ((month, day) < (now.month, now.day))
    return f"{year}-{month:02}-{day:02}{m[6] or ''}"


DUTCH = {"morgen": "tomorrow", "vandaag": "today", "vanavond": "tonight", "om": "at", "op": "on", "over": "in", "een": "a", "half": "half",
         "minuut": "minute", "minuten": "minutes", "dag": "day", "dagen": "days", "week": "week", "weken": "weeks", "volgende": "next",
         "ochtend": "morning", "middag": "afternoon", "avond": "evening",
         **dict(zip("maandag dinsdag woensdag donderdag vrijdag zaterdag zondag".split(), DAYS)),
         "januari": "january", "februari": "february", "maart": "march", "mei": "may", "juni": "june", "juli": "july",
         "augustus": "august", "oktober": "october"}
CLOCK = r"\d{1,2}(?::\d\d)? ?(?:am|pm)|\d{1,2}:\d\d|noon|midnight"


def plain_english(s):
    """Common ways to say a time, Dutch included, in the few forms parse_when reads."""
    s = " ".join(DUTCH.get(w, w) for w in s.split())
    s = re.sub(r"\bin (\d+|an?) uur\b", r"in \1 hours", s)
    s = re.sub(r"\b(\d{1,2})(?::(\d\d))? ?(?:uur|h)\b(?!r)", lambda m: s[max(0, m.start() - 3):m.start()] == "in " and m[0] or f"{m[1]}:{m[2] or '00'}", s)
    s = re.sub(r"\bin (?:half an?|a half) (?:hour|uur)\b", "in 30 minutes", s)
    s = re.sub(rf"^(?:at )?({CLOCK}) (?:on )?(today|tonight|tomorrow|{'|'.join(DAYS)})$", r"\2 \1", s)  # '5pm tomorrow'
    for part, clock in (("morning", "9:00"), ("afternoon", "14:00"), ("evening", "20:00")):
        s = re.sub(rf"^(.+?) (?:in the )?{part}$", rf"\1 {clock}", s) if not re.search(CLOCK, s) else re.sub(rf" (?:in the )?{part}\b", "", s)
    return s


def parse_when(text, now=None):
    """'in 20 min', 'tomorrow 9am', 'fri at 17:30', 'tonight', '2026-12-24 08:00', '5pm'."""
    now = now or datetime.now()
    s = re.sub(r"\b(?:around|about|approximately) ", "", re.sub(r"\s+", " ", text.strip().lower().replace(",", " ")))
    s = plain_english(s.strip()).removeprefix("on ")
    m = re.fullmatch(r"in (\d+|an?) ?(m|mins?|minutes?|h|hrs?|hours?|d|days?|w|weeks?)(?: (.+))?", s)
    if m and (not m[3] or m[2][0] in "dw"):
        n = 1 if m[1].startswith("a") else int(m[1])
        due = now + timedelta(**{{"m": "minutes", "h": "hours", "d": "days", "w": "weeks"}[m[2][0]]: n})
        return parse_when(f"{due:%Y-%m-%d} {m[3]}", now) if m[3] else due  # 'in 2 weeks at 10am'
    s = absolute_date(s, now)
    date, default, explicit = None, (9, 0), False
    word, _, rest = s.partition(" ")
    if word == "next" and rest:
        word, _, rest = rest.partition(" ")
    weekday = next((i for i, d in enumerate(DAYS) if word in (d, d[:3])), None)
    if word in ("today", "tonight"):
        date, default = now.date(), (20, 0) if word == "tonight" else (None, None)
    elif word == "tomorrow":
        date = now.date() + timedelta(days=1)
    elif word == "week" and s == "next week":
        date = now.date() + timedelta(days=7)
    elif weekday is not None:
        date = now.date() + timedelta(days=(weekday - now.weekday()) % 7 or 7)
    elif re.fullmatch(r"\d{4}-\d\d-\d\d(t.*)?", word):
        date = datetime.strptime(word[:10], "%Y-%m-%d").date()
        rest = (word[11:] + " " + rest).strip()
    else:
        rest = s
    explicit = date is not None
    rest = rest.removeprefix("at ").strip()
    if rest:
        m = re.fullmatch(r"(\d{1,2})(?::(\d\d))? ?(am|pm)?", rest)
        if rest in ("noon", "midnight"):
            hour, minute = (12, 0) if rest == "noon" else (0, 0)
        elif m and (m[2] or m[3]):
            hour, minute = int(m[1]), int(m[2] or 0)
            if m[3]:
                if not 1 <= hour <= 12:
                    raise ValueError(f"bad hour in {text!r}")
                hour = hour % 12 + (12 if m[3] == "pm" else 0)
        else:
            raise ValueError(f"cannot read the time in {text!r}; say e.g. 5pm, 17:00, tomorrow 9am, in 20 min")
    else:
        if default[0] is None or not explicit:
            raise ValueError(f"no time in {text!r}; say e.g. 5pm, 17:00, tomorrow 9am, in 20 min")
        hour, minute = default
    due = datetime.combine(date or now.date(), datetime.min.time()).replace(hour=hour, minute=minute)
    if due <= now:
        if explicit:
            raise ValueError(f"{due:%a %d %b %H:%M} is in the past")
        due += timedelta(days=1)
    return due


@contextlib.contextmanager
def store():
    """The reminder list, locked so the checker and the assistant cannot overwrite each other."""
    DATA.mkdir(exist_ok=True)
    with open(DATA / "lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = DATA / "reminders.json"
        items = json.loads(path.read_text()) if path.exists() else []
        yield items
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(items, indent=1))
        tmp.replace(path)


def add(text, when, repeat="", now=None, run=False):
    if not text.strip():
        raise ValueError("what should the reminder say?")
    if repeat:  # 'every weekday at 8:00', 'every monday 9:00': the repeat itself is already given
        when = re.sub(r"(?i)^\s*(?:every|each|elke|iedere) +(?:(?:day|weekday|week|dag|werkdag)\b *)?", "", when)
    due = parse_when(when, now)
    if repeat not in ("", "daily", "weekdays", "weekly"):
        raise ValueError("repeat must be daily, weekdays or weekly")
    while repeat == "weekdays" and due.weekday() > 4:
        due += timedelta(days=1)
    if run:
        text = f"⚙ {text}"  # shows everywhere that this one runs by itself
    with store() as items:
        item = {"run": run, "id": max((i["id"] for i in items), default=0) + 1, "text": text, "due": f"{due:%Y-%m-%d %H:%M}",
                "repeat": repeat, "done": False, "notified": 0, "last": ""}
        items.append(item)
    return f"#{item['id']} {text} - {due:%a %d %b %H:%M}" + (f" ({repeat})" if repeat else "")


PLAIN = re.compile(r"(?is)(?:please |can you |could you )?remind me (?:(.+?) )??to (.+)")
# a second time, a repeat or a condition left in the text means it is more than one plain reminder: the model reads those
PLAIN_NL = re.compile(r"(?is)herinner (?:me|mij) (?:er )?(.+?) aan (?:om )?(.+)")
NOT_PLAIN = re.compile(rf"(?i)\d:\d\d|\d ?(?:[ap]m|uur)\b|\b(?:elke|iedere|dagelijks|als|tenzij|morgen|vandaag|every|each|daily|weekly|weekdays?|today|tonight|tomorrow|if|unless|until|{'|'.join(DAYS)})\b")


def quick(text, now=None):
    """'remind me in 2 weeks to call X at 10 am' is saved directly, without loading the model. None if it is not that simple."""
    said = " ".join(text.split()).rstrip(" .!?")
    m = PLAIN.fullmatch(said) or PLAIN_NL.fullmatch(said)
    if not m:
        return None
    words = m[2].split()
    for i in range(1, len(words) + 1):
        what, when = " ".join(words[:i]), " ".join([m[1] or "", *words[i:]]).strip()
        if NOT_PLAIN.search(what) or not re.search(r"\d|\b(?:noon|midnight|tonight|an? (?:hour|day|week))\b", when.lower()):
            continue
        try:
            parse_when(when, now)
        except ValueError:
            continue
        return add(what, when, now=now)
    return None


def listing():
    with store() as items:
        rows = sorted((i for i in items if not i["done"]), key=lambda i: i["due"])
    return "\n".join(f"#{i['id']} {datetime.fromisoformat(i['due']):%a %d %b %H:%M}  {i['text']}"
                     + (f" ({i['repeat']})" if i["repeat"] else "") for i in rows) or "no reminders"


def _advance(item, now):
    due = datetime.fromisoformat(item["due"])
    step = timedelta(days=7 if item["repeat"] == "weekly" else 1)
    while due <= now or (item["repeat"] == "weekdays" and due.weekday() > 4):
        due += step
    item.update(due=f"{due:%Y-%m-%d %H:%M}", notified=0, last="")


def finish(ident, delete=False, now=None):
    with store() as items:
        for item in items:
            if item["id"] == int(ident) and not item["done"]:
                if delete or not item["repeat"]:
                    item["done"] = True
                    return f"{'deleted' if delete else 'done'} #{ident} {item['text']}"
                _advance(item, max(now or datetime.now(), datetime.fromisoformat(item["due"])))
                return f"done for now #{ident}; next {item['due']}"
    raise ValueError(f"no open reminder #{ident}")


HOOK = "discord-webhook"  # file in data/, readable by you only; the URL is a secret


def save_hook(url):
    path = DATA / HOOK
    if url == "off":
        path.unlink(missing_ok=True)
        return "Discord off"
    if not re.fullmatch(r"https://discord\.com/api/webhooks/\d+/[\w-]+", url):
        raise ValueError("not a https://discord.com/api/webhooks/... URL")
    DATA.mkdir(exist_ok=True)
    path.touch(mode=0o600)
    path.chmod(0o600)
    path.write_text(url)
    return "Discord saved"


def discord(text):
    """Post to the saved webhook: the only traffic that leaves this Mac. False if none is saved."""
    path = DATA / HOOK
    if not path.exists():
        return False
    body = json.dumps({"content": text[:1900], "allowed_mentions": {"parse": []}})  # never pings @everyone
    quoted = lambda v: v.replace("\\", "\\\\").replace('"', '\\"')
    # fed on stdin so the secret URL does not show up in the process list
    config = (f'url = "{quoted(path.read_text().strip())}"\nheader = "Content-Type: application/json"\n'
              f'data = "{quoted(body)}"\n')
    subprocess.run(["/usr/bin/curl", "-sS", "--fail", "--max-time", "15", "--proto", "=https", "-K", "-"],
                   input=config, text=True, capture_output=True, timeout=30, check=True)
    return True


def notify(title, text):
    # passed as arguments, never pasted into the script, so reminder text cannot run anything
    subprocess.run(["/usr/bin/osascript", "-e", "on run a", "-e",
                    'display notification (item 1 of a) with title (item 2 of a) sound name "Glass"',
                    "-e", "end run", text, title], capture_output=True, timeout=20, check=True)


def launch(task):
    """Run a scheduled task on its own, so a slow one does not hold up the other reminders."""
    with open(DATA / "scheduled.log", "a") as log:
        subprocess.Popen([sys.executable, str(ROOT / "remind.py"), "run", task], stdout=log, stderr=log,
                         stdin=subprocess.DEVNULL, start_new_session=True)


def check(now=None, send=notify, start=launch):
    now = now or datetime.now()
    jobs = []
    with store() as items:
        for item in items:
            due = datetime.fromisoformat(item["due"])
            if item["done"] or due > now:
                continue
            if item.get("run"):  # once per due time, no nagging
                jobs.append(item["text"].removeprefix("⚙ "))
                if item["repeat"]:
                    _advance(item, now)
                else:
                    item["done"] = True
                continue
            if item["notified"] and now - datetime.fromisoformat(item["last"]) < NAG_EVERY:
                continue
            if item["notified"] >= NAGS:
                if item["repeat"]:
                    _advance(item, now)
                continue
            title, body = "Reminder" + (" (again)" if item["notified"] else ""), f"{item['text']}  [#{item['id']}]"
            for channel in (send, lambda t, b: discord(f"**{t}:** {b}")):
                try:  # one channel failing must not silence the other or re-send forever
                    channel(title, body)
                except (OSError, subprocess.SubprocessError) as e:
                    print(f"{now:%F %T} notify failed: {type(e).__name__}", file=sys.stderr)
            item.update(notified=item["notified"] + 1, last=f"{now:%Y-%m-%d %H:%M}")
    for task in jobs:  # after the list is unlocked
        start(task)


ROUTE_JOB = re.compile(r"(?i)route: *(.+?) *> *(.+?),? +(?:arrive|arriving|by) +(?:by +)?(.+)")


def route_job(task, lookup=None, wait=20, now=None):
    """'route: A > B, arrive 8:15' needs no model: ask the timetable directly. None if the task is something else."""
    import web
    m = ROUTE_JOB.fullmatch(task.strip())
    for left in (2, 1, 0) if m else ():
        try:
            found, now = (lookup or web.route)(m[1], m[2], m[3]), now or datetime.now()
            leave = re.findall(r"(?m)^- leave (\d\d:\d\d)", found)
            if leave and max(leave) <= f"{now:%H:%M}" and parse_when(m[3], now).date() == now.date():  # e.g. a holiday timetable
                return f"⚠ Too late to arrive by {m[3]}: the last trip left at {max(leave)}. The next ones:\n" + (lookup or web.route)(m[1], m[2], "now", False)
            return found
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as e:  # Wi-Fi is often not back yet right after waking
            if not left:
                return f"The timetable could not be read: {str(e)[:200]}"
            time.sleep(wait)


def run_job(task):
    """What `remind.py run` does: ask the assistant, then deliver the answer."""
    import assistant, docs
    with open(DATA / "job-lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # one at a time
        answer = route_job(task) or assistant.run_scheduled(task)
    page = f"## {datetime.now():%a %d %b %H:%M} - {task}\n\n{answer}"
    if docs.path_for("scheduled results").exists():
        docs.append("scheduled results", page)
    else:
        docs.write("scheduled results", page, "notes")
    for send in (lambda: discord(f"**{task}**\n{answer}"), lambda: notify("Task done", f"{task}: {answer[:150]}")):
        try:
            send()
        except (OSError, subprocess.SubprocessError) as e:
            print(f"delivery failed: {type(e).__name__}", file=sys.stderr)


LABEL = "local-agent.reminders"


def checker(on):
    """A per-user launchd job; no sudo. It runs `remind.py check` once a minute."""
    plist = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
    domain = f"gui/{os.getuid()}"
    subprocess.run(["/bin/launchctl", "bootout", f"{domain}/{LABEL}"], capture_output=True)
    if not on:
        plist.unlink(missing_ok=True)
        return "reminder checker removed"
    DATA.mkdir(exist_ok=True)
    plist.parent.mkdir(parents=True, exist_ok=True)
    plist.write_bytes(plistlib.dumps({
        "Label": LABEL, "ProgramArguments": [sys.executable, str(ROOT / "remind.py"), "check"],
        "StartInterval": 60, "RunAtLoad": True, "ProcessType": "Background",
        "StandardErrorPath": str(DATA / "checker.log")}))
    subprocess.run(["/bin/launchctl", "bootstrap", domain, str(plist)], check=True, capture_output=True)
    return f"reminder checker running every minute ({plist}); remove with: local-agent remind disable"


def main():
    ap = argparse.ArgumentParser(prog="local-agent remind", description=__doc__)
    sub = ap.add_subparsers(dest="cmd")
    a = sub.add_parser("add")
    a.add_argument("text")
    a.add_argument("when", nargs="+")
    a.add_argument("--repeat", default="")
    for name in ("done", "delete"):
        sub.add_parser(name).add_argument("id", type=int)
    for name in ("list", "check", "brief", "enable", "disable"):
        sub.add_parser(name)
    sub.add_parser("run").add_argument("task")
    sub.add_parser("discord").add_argument("setting", nargs="?", help="'off', or omit and pipe the URL in")
    n = ap.parse_args()
    try:
        if n.cmd == "add":
            print(add(n.text, " ".join(n.when), n.repeat))
        elif n.cmd in ("done", "delete"):
            print(finish(n.id, delete=n.cmd == "delete"))
        elif n.cmd in ("enable", "disable"):
            print(checker(n.cmd == "enable"))
        elif n.cmd == "discord":
            print(save_hook((n.setting or sys.stdin.readline()).strip()))
        elif n.cmd == "run":
            run_job(n.task)
        elif n.cmd == "check":
            check()
            import web  # here to avoid a cycle: web reads the reminder store
            web.daily_brief()
        elif n.cmd == "brief":
            import web
            print(web.briefing())
        else:
            print(listing())
    except ValueError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
