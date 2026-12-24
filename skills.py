"""Self-development: the assistant can install a tool or write itself a skill, and you approve each one.
Installed things live in ./toolbox (pip) or Homebrew; skills in ./skills. Neither is writable by auto commands."""
import json, os, re, shlex, subprocess, sys
from pathlib import Path
from common import ROOT, config
from tools import run_sandboxed

SKILLS = ROOT / "skills"
DRAFTS = SKILLS / "drafts"  # written by the model without asking; run only offline, seeing only workspace/
TOOLBOX = ROOT / "toolbox"  # a private Python environment, so nothing touches the system's
BREW = "/opt/homebrew/bin/brew"
QUIET_BREW = {"HOMEBREW_NO_AUTO_UPDATE": "1", "HOMEBREW_NO_INSTALL_UPGRADE": "1",
              "HOMEBREW_NO_INSTALLED_DEPENDENTS_CHECK": "1"}  # installing one tool must not upgrade the others
PACKAGE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,60}")  # a plain name: no flags, URLs, paths or taps
NAME = re.compile(r"[a-z][a-z0-9_]{0,40}")


def about(manager, name):
    """What the package index says about it, so the approval shows more than a name."""
    if manager == "brew":
        r = subprocess.run([BREW, "info", "--json=v2", "--formula", name], capture_output=True, text=True,
                           timeout=60, env={**os.environ, **QUIET_BREW})
        if r.returncode:
            raise ValueError(f"brew has no formula {name!r}")
        f = json.loads(r.stdout)["formulae"][0]
        return f"{f['desc']} | {f['homepage']} | version {f['versions']['stable']} | needs: {', '.join(f['dependencies']) or 'nothing'}"
    r = subprocess.run(["/usr/bin/curl", "-sf", "-m", "30", f"https://pypi.org/pypi/{name}/json"],
                       capture_output=True, text=True, timeout=40)
    if r.returncode:
        raise ValueError(f"PyPI has no package {name!r}")
    info = json.loads(r.stdout)
    i = info["info"]
    return (f"{i['summary']} | {i.get('project_url') or i.get('package_url')} | version {i['version']} | "
            f"{len(info.get('releases', {}))} releases")


def install(manager, name, confirm, note=""):
    if manager not in ("brew", "pip") or not PACKAGE.fullmatch(name):
        raise ValueError("give manager 'brew' or 'pip' and a plain package name")
    # ready-made wheels only: building from source would run the package's code during the install
    command = ([BREW, "install", "--formula", name] if manager == "brew" else
               [str(TOOLBOX / "bin" / "python"), "-m", "pip", "install", "--only-binary", ":all:", name])
    facts = "".join(c for c in about(manager, name) if c.isprintable())[:400]
    if not confirm(shlex.join(command), f"INSTALL {name}: {facts}{note}\n  Check the name is the one you meant"):
        return "ERROR: the user did not approve installing it. Do not retry."
    if manager == "pip" and not (TOOLBOX / "bin" / "python").exists():
        subprocess.run([sys.executable, "-m", "venv", str(TOOLBOX)], check=True, timeout=120)
    # shortcut: no download speed cap here; add throttle.py as a proxy if installs ever saturate the line
    r = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=600,
                       env={**os.environ, **QUIET_BREW, "PIP_NO_INPUT": "1"}, stdin=subprocess.DEVNULL)
    return f"exit {r.returncode}\n{(r.stdout + r.stderr).strip()[-1200:]}"


ONLINE = re.compile(r"(?m)^# internet: yes\s*$")  # a line in the code, so you see it in what you approve
RISK = " - WITH INTERNET: it can send out whatever it is given (it cannot read your files)"


def online(name):
    path = _path(name)
    return path.parent != DRAFTS and bool(ONLINE.search(path.read_text()))


def listing():
    # a script without a description must not break every chat, which lists the skills
    return "\n".join(f"- {p.stem}{' (draft)' if p.parent == DRAFTS else ''}: {''.join(p.read_text().split(chr(34) * 3)[1:2])}"
                     for p in sorted(SKILLS.glob("*.py")) + sorted(DRAFTS.glob("*.py")))


def _path(name):
    if not NAME.fullmatch(name):
        raise ValueError("skill name: lower case letters, digits and _")
    for folder in (SKILLS, DRAFTS):  # a real skill wins over a draft of the same name
        if (folder / f"{name}.py").exists():
            return folder / f"{name}.py"
    raise ValueError(f"no skill {name!r}")


def read(name):
    _, description, code = _path(name).read_text().split('"' * 3, 2)
    return {"description": description, "code": code.lstrip("\n")}


def delete(name):
    _path(name).unlink()


def save(name, description, code, confirm, note=""):
    if not NAME.fullmatch(name):
        raise ValueError("skill name: lower case letters, digits and _")
    if any(not (c.isprintable() or c in "\n\t") for c in code):
        raise ValueError("the code contains hidden control characters")  # they could disguise what you approve
    description = " ".join(description.replace('"', "'").replace("\\", "/").split())[:120]
    text = f'"""{description}"""\n{code.strip()}\n'
    compile(text, name, "exec")  # SyntaxError goes back to the model before you are bothered
    verb = "REPLACE" if (SKILLS / f"{name}.py").exists() else "ADD"
    risk = RISK if ONLINE.search(text) else ""
    if not confirm(text, f"{verb} skill {name!r} (read the code){risk}{note}"):
        return "ERROR: the user did not approve this skill. Do not retry."
    SKILLS.mkdir(exist_ok=True)
    (SKILLS / f"{name}.py").write_text(text)
    return f"saved skill {name}; call run_skill to use it"


def draft(name, description, code):
    """No approval, so no powers: no internet line, at most 10 drafts, and run() keeps them offline and away from your files."""
    if not NAME.fullmatch(name):
        raise ValueError("skill name: lower case letters, digits and _")
    if any(not (c.isprintable() or c in "\n\t") for c in code) or ONLINE.search(code) or len(code) > 8000:
        raise ValueError("a draft must be plain text, under 8000 characters, and cannot ask for the internet")
    description = " ".join(description.replace('"', "'").replace("\\", "/").split())[:120]
    text = f'"""{description}"""\n{code.strip()}\n'
    try:
        compile(text, name, "exec")
    except SyntaxError as e:
        raise ValueError(f"SyntaxError line {e.lineno}: {e.msg}. Send the code again, fixed.") from None
    DRAFTS.mkdir(parents=True, exist_ok=True)
    if len(list(DRAFTS.glob("*.py"))) >= 10 and not (DRAFTS / f"{name}.py").exists():
        raise ValueError("10 drafts already; ask the user to clear some")
    (DRAFTS / f"{name}.py").write_text(text)
    return text


def run(name, args, workspace, confirm, tainted=False):
    path = _path(name)
    python = TOOLBOX / "bin" / "python"
    command = shlex.join([str(python if python.exists() else sys.executable), str(path), *shlex.split(args)])
    if tainted and not confirm(command, "web text or private data was just read"):
        return "ERROR: the user did not approve this."
    workspace.mkdir(exist_ok=True)
    # Internet or your files, never both: a skill with the line gets the network and sees only workspace/
    net = online(name)
    draft_run = path.parent == DRAFTS  # unapproved code: it cannot read your files either
    code, out = run_sandboxed(command, workspace, config()["SHELL_TIMEOUT_S"],
                              home=None if net or draft_run else str(Path.home()),
                              read_home=not (net or draft_run), cwd=workspace, network=net, readable=(SKILLS, TOOLBOX))
    return f"exit {code}\n{out[:4000]}"
