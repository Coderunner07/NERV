#!/usr/bin/env python3
"""Runs tests/tasks serially. --validate checks every task without a model (seed fails, solution passes)."""
import argparse, json, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import agent
from common import LOGS, RUN, free_pct, pid_of, pressure_level, proc_mb, swap_used_mb

TASKS = sorted((HERE / "tasks").iterdir())


class Peaks:
    """Samples model memory, swap and pressure every 2 s while a block runs."""
    def __enter__(self):
        self.rss = self.level = 0
        self.swap0 = self.swap_max = swap_used_mb()
        self.free_min, self._stop, self.t0 = free_pct(), threading.Event(), time.monotonic()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return self

    def _loop(self):
        while True:
            pid = pid_of("server", "llama-server")
            self.rss = max(self.rss, proc_mb(pid) if pid else 0)
            self.level = max(self.level, pressure_level())
            self.swap_max = max(self.swap_max, swap_used_mb())
            self.free_min = min(self.free_min, free_pct())
            if self._stop.wait(2):
                return

    def __exit__(self, *_):
        self._stop.set()
        self._thread.join()
        self.seconds = time.monotonic() - self.t0

    def dict(self):
        return {"seconds": round(self.seconds, 1), "peak_model_mb": round(self.rss),
                "max_pressure_level": self.level, "min_free_pct": self.free_min,
                "swap_growth_mb": round(self.swap_max - self.swap0), "swap_end_mb": round(swap_used_mb())}


def prepare(task, tmp):
    root = Path(tmp).resolve() / "project"
    shutil.copytree(task / "files", root)
    for args in (["init", "-q"], ["add", "-A"],
                 ["-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-qm", "seed"]):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)
    return root


def check(task, root):
    # model-written code runs here, so the check is sandboxed too
    code, out = agent.run_sandboxed((task / "check.sh").read_text(), root, 60)
    return code == 0, out


def run_one(task, verbose=False, log=None):
    with tempfile.TemporaryDirectory() as tmp:
        root = prepare(task, tmp)
        lines = []
        say = (lambda s: (lines.append(s), print(s, flush=True))) if verbose else lines.append
        with Peaks() as peaks:
            finished, message, calls = agent.run_task((task / "prompt.txt").read_text().strip(), root,
                                                      lambda *_: False, say)
        passed, out = check(task, root)
    if log:
        log.write(f"\n===== {task.name}: {'PASS' if passed else 'FAIL'}\n" + "\n".join(lines) +
                  f"\n{message}\ncheck output: {out[:600]}\n")
        log.flush()
    return {"task": task.name, "pass": passed, "finished": finished, "tool_calls": calls,
            "note": message.split("\n")[0][:120], **peaks.dict()}


def validate():
    bad = 0
    for task in TASKS:
        with tempfile.TemporaryDirectory() as tmp:
            root = prepare(task, tmp)
            seed = check(task, root)[0]
            code, out = agent.run_sandboxed((task / "solution.sh").read_text(), root, 60)
            solved, out2 = check(task, root)
        ok = not seed and solved
        bad += not ok
        print(f"{task.name}: {'ok' if ok else f'BROKEN seed_passes={seed} solution={code} {out} {out2}'}")
    return bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("only", nargs="*", help="task name substrings")
    ap.add_argument("--validate", action="store_true")
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--label", default="run")
    a = ap.parse_args()
    if a.validate:
        return validate()
    if pid_of("agent", "agent.py"):
        sys.exit("an agent run is already active")
    LOGS.mkdir(exist_ok=True)
    stamp = f"{a.label}-{time.strftime('%Y%m%d-%H%M%S')}"
    results = []
    with open(LOGS / f"tasks-{stamp}.log", "w") as log:
        for task in TASKS:
            if a.only and not any(s in task.name for s in a.only):
                continue
            if (RUN / "tripped").exists():
                print("watchdog tripped; stopping")
                break
            r = run_one(task, a.verbose, log)
            results.append(r)
            print(f"{'PASS' if r['pass'] else 'FAIL'} {r['task']:28} {r['seconds']:6.1f}s calls={r['tool_calls']:2} "
                  f"model={r['peak_model_mb']}MB free_min={r['min_free_pct']}% swap+{r['swap_growth_mb']}MB "
                  f"pressure={r['max_pressure_level']}  {'' if r['pass'] else r['note']}", flush=True)
    (LOGS / f"tasks-{stamp}.json").write_text(json.dumps(results, indent=1))
    print(f"\n{sum(r['pass'] for r in results)}/{len(results)} passed  (log: logs/tasks-{stamp}.log)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
