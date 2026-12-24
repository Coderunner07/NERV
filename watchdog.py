#!/usr/bin/env python3
"""Polls memory; stops the model server and agent (only those, by pidfile) when a rule trips."""
import os, signal, subprocess, sys, time
from common import LOGS, RUN, config, free_pct, game_running, pid_of, pressure_level, proc_mb, swap_used_mb

PROCS = (("agent", "agent.py"), ("server", "llama-server"))


def verdict(cfg, level, swap_samples, rss_mb):
    """swap_samples: [(seconds, used_mb)], newest last. Returns a reason string or None."""
    if level >= cfg["PRESSURE_TRIP_LEVEL"]:
        return f"memory pressure level {level} >= {cfg['PRESSURE_TRIP_LEVEL']}"
    now, used = swap_samples[-1]
    low = min(mb for t, mb in swap_samples if now - t <= cfg["SWAP_WINDOW_S"])
    if used - low > cfg["SWAP_GROWTH_MB"]:
        return f"swap grew {used - low:.0f} MB within {cfg['SWAP_WINDOW_S']}s (limit {cfg['SWAP_GROWTH_MB']})"
    if rss_mb > cfg["MEM_BUDGET_MB"]:
        return f"model process uses {rss_mb:.0f} MB > budget {cfg['MEM_BUDGET_MB']} MB"
    return None


def log(msg):
    line = f"{time.strftime('%F %T')} {msg}"
    print(line, flush=True)
    with open(LOGS / "watchdog.log", "a") as f:
        f.write(line + "\n")


def stop_all(reason):
    log(f"TRIPPED: {reason}")
    (RUN / "tripped").write_text(reason)
    targets = [(n, m, pid_of(n, m)) for n, m in PROCS]
    for name, _, pid in targets:
        if pid:
            os.kill(pid, signal.SIGTERM)
            log(f"SIGTERM {name} pid {pid}")
    time.sleep(5)
    for name, marker, pid in targets:
        if pid and pid_of(name, marker) == pid and proc_mb(pid):
            os.kill(pid, signal.SIGKILL)
            log(f"SIGKILL {name} pid {pid}")
    text = reason.replace('"', "'")
    subprocess.run(["/usr/bin/osascript", "-e", f'display notification "{text}" with title "local-agent stopped"'],
                   capture_output=True, timeout=15)


def main():
    cfg, samples, last_note = config(), [], 0
    log(f"watching: budget {cfg['MEM_BUDGET_MB']} MB, swap +{cfg['SWAP_GROWTH_MB']} MB, pressure {cfg['PRESSURE_TRIP_LEVEL']}")
    while True:
        server = pid_of("server", "llama-server")
        if not server:
            log("server not running; watchdog exits")
            return
        try:
            now, level, swap, rss = time.monotonic(), pressure_level(), swap_used_mb(), proc_mb(server)
            free, game = free_pct(), game_running(cfg["GAME_MATCH"])
        except Exception as e:  # blind watchdog = unsafe: fail closed
            stop_all(f"could not read memory: {e!r}")
            return
        samples = [s for s in samples if now - s[0] <= cfg["SWAP_WINDOW_S"]] + [(now, swap)]
        if now - last_note >= 60:
            log(f"ok pressure={level} free={free}% swap={swap:.0f}MB model={rss:.0f}MB")
            last_note = now
        reason = "a game is running, so it gets the memory" if game else verdict(cfg, level, samples, rss)
        if reason:
            stop_all(reason)
            return
        time.sleep(cfg["WATCH_INTERVAL_S"])


if __name__ == "__main__":
    sys.exit(main())
