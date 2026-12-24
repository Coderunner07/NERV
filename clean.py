"""/clean: list the 25 biggest things over 100 MB with a letter and a risk, move the chosen letters to the Trash.

Plain code, no model: the model never decides what gets removed.
"""
import json
import os
import re
import stat
import subprocess
from pathlib import Path

import remind

HOME = Path.home()
HERE = Path(__file__).resolve().parent
ROOTS = [HOME, Path("/Applications")]
BIG = 100 * 1000 * 1000  # decimal, like Finder
BUNDLES = {".app", ".photoslibrary", ".musiclibrary", ".tvlibrary", ".fcpbundle", ".logicx", ".utm", ".pvm", ".vmwarevm"}
REBUILT = {"node_modules", "DerivedData", "__pycache__", ".gradle", ".npm"}  # tools recreate these
CACHES = {"Caches", ".cache", "Logs"}
YOURS = {"Downloads", "Desktop", "Documents", "Movies", "Music", "Pictures"}


def risk(path):
    """(level, why). HIGH is listed but never removed from here."""
    path = Path(path)
    parts = path.relative_to(HOME).parts if path.is_relative_to(HOME) else path.parts
    if path == HERE or path.is_relative_to(HERE):
        return "HIGH", "this assistant"
    if any("firefox" in p.lower() for p in parts):
        return "HIGH", "Firefox"
    if path.suffix in BUNDLES - {".app"}:
        return "HIGH", "a whole library or virtual machine"
    if REBUILT & set(parts) or CACHES & set(parts):
        return "LOW", "cache, rebuilt when needed"
    if parts[0] == "Library" or parts[0].startswith("."):
        return "HIGH", "app data or settings"
    if path.suffix.lower() in (".dmg", ".pkg", ".iso", ".xip"):
        return "LOW", "installer"
    if path.suffix == ".app":
        return "MED", "app, reinstall to get it back"
    if parts[0] in YOURS:
        return "MED", "your own file, check it first"
    return "MED", "check it first"


def whole(path):
    """Folders listed as one thing instead of file by file."""
    return (path.suffix in BUNDLES or path.name in REBUILT or path.parent.name in ("Caches", ".cache")
            or path.parent in (HOME / "Library/Application Support", HOME / "Library/Containers",
                               HOME / "Library/Group Containers", HOME / "Library/Developer"))


def size_of(path, found, device, inside=False):
    """Disk use of a tree (not file length: iCloud placeholders take no space). Collects big things into found."""
    total = 0
    try:
        entries = list(os.scandir(path))
    except OSError:
        return 0
    for e in entries:
        try:
            s = e.stat(follow_symlinks=False)
        except OSError:
            continue
        child = Path(e.path)
        if stat.S_ISDIR(s.st_mode):
            if s.st_dev != device or child == HOME / ".Trash":
                continue
            one = not inside and whole(child)
            size = size_of(child, found, device, inside or one)
        else:
            one = False
            size = s.st_blocks * 512
        total += size
        if size >= BIG and not inside and (one or not stat.S_ISDIR(s.st_mode)):
            found.append((size, str(child)))
    return total


def scan(roots=ROOTS):
    found = []
    for root in roots:
        size_of(root, found, os.stat(root).st_dev)
    top = sorted(found, reverse=True)[:25]
    items = {chr(ord("A") + i): {"path": p, "size": n} for i, (n, p) in enumerate(top)}
    remind.DATA.mkdir(exist_ok=True)
    (remind.DATA / "clean.json").write_text(json.dumps(items))
    return items


def listing(items):
    if not items:
        return "Nothing over 100 MB found."
    rows = []
    for letter, item in items.items():
        level, why = risk(item["path"])
        shown = item["path"].replace(str(HOME), "~", 1)
        rows.append(f"{letter}  {item['size'] / 1e9:.1f} GB  {level}  ({why})\n    {shown}")
    return "\n".join(rows) + ("\n\nType /clean and the letters to move to the Trash, e.g. /clean B D. "
                              "HIGH ones stay. Space is freed only when you empty the Trash.")


def move(path):
    """macOS's own trash tool: never overwrites a same-named file, never deletes. Returns an error or None."""
    r = subprocess.run(["/usr/bin/trash", str(path)], capture_output=True, text=True, timeout=120)
    return None if r.returncode == 0 else (r.stderr.strip()[-200:] or f"exit {r.returncode}")


def trash(letters):
    saved = remind.DATA / "clean.json"
    items = json.loads(saved.read_text()) if saved.exists() else {}
    out = []
    for letter in letters:
        item = items.get(letter)
        if not item:
            out.append(f"{letter}: not in the last list, run /clean again")
            continue
        path = Path(item["path"])
        level, why = risk(path)
        if level == "HIGH":
            out.append(f"{letter}: kept, HIGH ({why}). Remove it yourself if you are sure: {path}")
            continue
        error = move(path)
        if error:
            out.append(f"{letter}: not moved ({error}): {path}")
            continue
        del items[letter]
        out.append(f"{letter}: in the Trash, {item['size'] / 1e9:.1f} GB: {path.name}")
    saved.write_text(json.dumps(items))
    return "\n".join(out)


BREW = Path("/opt/homebrew")
# never removable by name: Firefox, this assistant and what it runs on, keys, and shared folders
KEEP = {"firefox", "mozilla", "local-agent", "llama.cpp", "llama", "python", "homebrew", "brew", "apple", "ssh", "gnupg",
        "config", "cache", "local", "library", "trash", "applications"}


def parts_of(name):
    """Everything on this Mac that is called exactly like the program: (paths, brew kind or None)."""
    want = name.strip().lower().removesuffix(".app")
    if not re.fullmatch(r"[a-z0-9][a-z0-9 ._+-]{2,40}", want) or want in KEEP or want.startswith("com.apple"):
        raise ValueError(f"{name!r} is not something I will uninstall")
    library = HOME / "Library"
    places = [(Path("/Applications"), {want + ".app"}), (HOME / "Applications", {want + ".app"}),
              (HOME, {"." + want}), (HOME / ".local/bin", {want}), (HOME / ".local/share", {want}),
              (HOME / ".config", {want}), (HOME / ".cache", {want}), (library / "Application Support", {want}),
              (library / "Caches", {want}), (library / "Logs", {want})]
    found = [p for folder, names in places if folder.is_dir() for p in folder.iterdir() if p.name.lower() in names]
    for folder in (library / "LaunchAgents", library / "Preferences"):  # ai.hermes.gateway.plist
        if folder.is_dir():
            found += [p for p in folder.glob("*.plist")
                      if want in p.stem.lower().split(".") and not p.stem.lower().startswith("com.apple.")]
    brew = next((kind for kind, sub in (("--formula", "Cellar"), ("--cask", "Caskroom")) if (BREW / sub / want).is_dir()), None)
    return sorted(found), brew


def disk_use(path):
    if path.is_symlink() or not path.is_dir():
        return path.lstat().st_blocks * 512
    return size_of(path, [], path.stat().st_dev, inside=True)


def uninstall(name, confirm):
    """Show every part on one Allow card, then move them to the Trash (brew removes its own)."""
    found, brew = parts_of(name)
    want = name.strip().lower().removesuffix(".app")
    if not found and not brew:
        return f"ERROR: nothing called {name!r} is installed"
    rows = [f"{disk_use(p) / 1e6:,.0f} MB  {str(p).replace(str(HOME), '~', 1)}" for p in found]
    if brew:
        rows.append(f"brew uninstall {brew} {want}")
    if not confirm or not confirm("\n".join(rows), f"uninstall {name}: these go to the Trash, settings and data included"):
        return "ERROR: the user did not approve the uninstall. Do not retry it."
    done, failed = 0, []
    for p in found:
        if p.parent.name == "LaunchAgents":  # stop its background service before the file goes
            subprocess.run(["/bin/launchctl", "bootout", f"gui/{os.getuid()}", str(p)], capture_output=True, timeout=30)
        error = move(p)
        done += not error
        failed += [f"{p}: {error}"] if error else []
    if brew:
        r = subprocess.run([str(BREW / "bin/brew"), "uninstall", brew, want], capture_output=True, text=True, timeout=300)
        done += r.returncode == 0
        failed += [r.stderr.strip()[-200:]] if r.returncode else []
    return (f"uninstalled {name}: {done} of {done + len(failed)} parts removed (in the Trash until it is emptied)"
            + ("\nNOT removed:\n" + "\n".join(failed) if failed else ""))


def command(text):
    """The letters after /clean ([] means scan), or None if this is not the command."""
    words = text.replace(",", " ").split()
    if not words or words[0].lower() not in ("/clean", "∕clean"):
        return None
    return [c for w in words[1:] for c in w.upper() if c.isalpha()]


def run(letters, may_remove=True):
    if not letters:
        return listing(scan())
    if not may_remove:
        return "Removing only works on this Mac or over Tailscale."
    return trash(dict.fromkeys(letters))
