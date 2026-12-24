"""Config and memory readings shared by the watchdog, agent, bench and test runner."""
import ctypes, os, re, subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RUN, LOGS = ROOT / "run", ROOT / "logs"

for _name in ("data", "logs", "documents", "workspace"):  # chats, files and logs: only your account may open them
    try:
        (ROOT / _name).mkdir(mode=0o700, exist_ok=True)
        if (ROOT / _name).stat().st_mode & 0o077:
            (ROOT / _name).chmod(0o700)
    except OSError:  # imported inside the sandbox
        pass


def config():
    out = subprocess.run(["/bin/bash", "-c", 'set -a; source "$1"; env -0', "_", str(ROOT / "config.env")],
                         capture_output=True, text=True, check=True).stdout
    env = dict(kv.split("=", 1) for kv in out.split("\0") if "=" in kv)
    return {k: int(v) if v.isdigit() else v for k, v in env.items()}


def _out(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout


def pressure_level():
    return int(_out("/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level"))


def free_pct():
    return int(re.search(r"free percentage:\s*(\d+)%", _out("/usr/bin/memory_pressure", "-Q")).group(1))


def game_running(match):
    """True while a program matching GAME_MATCH runs: a game and the model do not fit in memory together."""
    return bool(match) and subprocess.run(["/usr/bin/pgrep", "-f", str(match)], capture_output=True, timeout=10).returncode == 0


def swap_used_mb():
    return float(re.search(r"used = ([\d.]+)M", _out("/usr/sbin/sysctl", "-n", "vm.swapusage")).group(1))


_libproc = ctypes.CDLL("/usr/lib/libproc.dylib")


def proc_mb(pid):
    """Larger of resident size and physical footprint (footprint includes Metal buffers). 0 if gone."""
    buf = (ctypes.c_uint64 * 40)()  # rusage_info_v2: 16-byte uuid, then uint64 fields
    if _libproc.proc_pid_rusage(int(pid), 2, ctypes.byref(buf)) != 0:
        return 0.0
    return max(buf[8], buf[9]) / 2**20


def pid_of(name, marker):
    """PID from run/<name>.pid, only if that process is still the one we started."""
    try:
        pid = int((RUN / f"{name}.pid").read_text())
    except (OSError, ValueError):
        return None
    return pid if marker in _out("/bin/ps", "-o", "command=", "-p", str(pid)) else None
