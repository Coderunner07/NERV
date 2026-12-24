#!/usr/bin/env python3
"""2000-token generation + five-file edit task, repeated for --minutes. Records speed and memory."""
import argparse, json, subprocess, sys, time, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "tests"))
import run as tasks
from common import LOGS, RUN, config, pid_of, swap_used_mb

CFG = config()


def generate():
    body = {"prompt": "# A long Python module of small, documented utility functions.\n", "n_predict": 2000,
            "ignore_eos": True, "temperature": 0.7, "cache_prompt": False}
    req = urllib.request.Request(f"http://127.0.0.1:{CFG['PORT']}/completion", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=900) as r:
        t = json.load(r)["timings"]
    return {"gen_tokens": t["predicted_n"], "gen_tok_s": round(t["predicted_per_second"], 2),
            "prompt_tok_s": round(t["prompt_per_second"], 1)}


def firefox_state():
    ps = subprocess.run(["/bin/ps", "-axo", "command="], capture_output=True, text=True).stdout
    assertions = subprocess.run(["/usr/bin/pmset", "-g", "assertions"], capture_output=True, text=True).stdout
    return {"firefox_running": "/firefox" in ps.lower(),
            "firefox_content_processes": ps.count("plugin-container.app"),
            "firefox_holds_media_assertion": any("firefox" in line.lower() for line in assertions.splitlines())}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=0, help="keep cycling this long (0 = one cycle)")
    a = ap.parse_args()
    if not pid_of("server", "llama-server"):
        sys.exit("start the server first (./start.sh)")
    LOGS.mkdir(exist_ok=True)
    path = LOGS / f"bench-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
    task = ROOT / "tests" / "tasks" / "06-five-file-edit"
    swap_start, start, rows, tripped = swap_used_mb(), time.monotonic(), [], None
    print("firefox:", firefox_state())
    with open(path, "w") as out:
        while True:
            if (RUN / "tripped").exists():
                tripped = (RUN / "tripped").read_text()
                break
            row = {"cycle": len(rows) + 1, "at_min": round((time.monotonic() - start) / 60, 1), **firefox_state()}
            try:
                with tasks.Peaks() as peaks:
                    row.update(generate())
                row.update({f"gen_{k}": v for k, v in peaks.dict().items()})
                edit = tasks.run_one(task)
                row.update({f"edit_{k}": v for k, v in edit.items() if k != "task"})
            except OSError as e:
                tripped = (RUN / "tripped").read_text() if (RUN / "tripped").exists() else repr(e)
                break
            rows.append(row)
            out.write(json.dumps(row) + "\n")
            out.flush()
            print(f"cycle {row['cycle']} at {row['at_min']}min: {row['gen_tok_s']} tok/s ({row['gen_tokens']} tok), "
                  f"edit {'pass' if row['edit_pass'] else 'FAIL'} {row['edit_seconds']}s, "
                  f"model {max(row['gen_peak_model_mb'], row['edit_peak_model_mb'])} MB, "
                  f"swap {row['edit_swap_end_mb']} MB, free_min {min(row['gen_min_free_pct'], row['edit_min_free_pct'])}%",
                  flush=True)
            if time.monotonic() - start >= a.minutes * 60:
                break
    if not rows:
        sys.exit(f"no complete cycle: {tripped}")
    both = lambda f, k: f(f(r[f"gen_{k}"], r[f"edit_{k}"]) for r in rows)
    speeds = [r["gen_tok_s"] for r in rows]
    summary = {"model": CFG["MODEL_FILE"], "priority": CFG["PRIORITY"], "ctx": CFG["CTX"],
               "minutes": round((time.monotonic() - start) / 60, 1), "cycles": len(rows),
               "tok_s_first": speeds[0], "tok_s_min": min(speeds), "tok_s_max": max(speeds),
               "tok_s_mean": round(sum(speeds) / len(speeds), 2), "peak_model_mb": both(max, "peak_model_mb"),
               "max_pressure_level": both(max, "max_pressure_level"), "min_free_pct": both(min, "min_free_pct"),
               "swap_start_mb": round(swap_start), "swap_end_mb": round(swap_used_mb()),
               "edit_passes": sum(r["edit_pass"] for r in rows), "watchdog_or_error": tripped, **firefox_state()}
    path.with_suffix(".summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))
    return 1 if tripped else 0


if __name__ == "__main__":
    sys.exit(main())
