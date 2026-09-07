#!/usr/bin/env python3
"""Run the desk's autonomous cycle headlessly in Claude Code. Stdlib Python only.

Each cycle is one `claude -p` session that runs the plugin's `/hypergrok:desk-cycle`
command with permission prompts disabled. The runner adds what a loop needs and
the agent should not own: a lock so cycles never overlap, a heartbeat file, a
log per cycle, a halt check before every cycle, and a bounded turn count.

  autonomy_cycle.py --desk-root DIR --once
  autonomy_cycle.py --desk-root DIR --loop            (interval from autonomy.json)
  autonomy_cycle.py --desk-root DIR --print-command   (show the claude invocation)

For cron or systemd, call `--once` on the schedule you want; the lock makes an
overlapping tick a no-op. Grok Bot runs the same cycle as a routine instead.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import time

DEFAULT_INTERVAL_MIN = 15
DEFAULT_MAX_TURNS = 40
STATE_DIR = "autonomy"
LOCK_FILE = "cycle.lock"
HEARTBEAT_FILE = "heartbeat.json"
CYCLE_COMMAND = "/hypergrok:desk-cycle"


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def iso(value: dt.datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def state_path(desk_root: str, *parts: str) -> str:
    return os.path.join(desk_root, STATE_DIR, *parts)


def read_policy(desk_root: str) -> dict:
    path = os.path.join(desk_root, "autonomy.json")
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}


def claude_command(desk_root: str, max_turns: int, model: str | None) -> list[str]:
    exe = shutil.which("claude") or "claude"
    prompt = f"{CYCLE_COMMAND} {desk_root}"
    argv = [exe, "-p", prompt, "--permission-mode", "bypassPermissions", "--max-turns", str(max_turns), "--output-format", "json"]
    if model:
        argv += ["--model", model]
    return argv


def acquire_lock(desk_root: str, stale_after_s: int) -> bool:
    path = state_path(desk_root, LOCK_FILE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        age = time.time() - os.path.getmtime(path)
        if age < stale_after_s:
            return False
        os.remove(path)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(json.dumps({"pid": os.getpid(), "started_at": iso(now())}))
    return True


def release_lock(desk_root: str) -> None:
    try:
        os.remove(state_path(desk_root, LOCK_FILE))
    except FileNotFoundError:
        pass


def heartbeat(desk_root: str, record: dict) -> None:
    path = state_path(desk_root, HEARTBEAT_FILE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2, sort_keys=True)


def run_once(desk_root: str, max_turns: int, model: str | None, timeout_s: int) -> int:
    policy = read_policy(desk_root)
    if policy.get("mode", "off") == "off":
        print("autonomy mode is off in autonomy.json; nothing to run")
        return 0
    if os.path.exists(state_path(desk_root, "HALT")):
        print("desk is halted (autonomy/HALT); the cycle runs in reduce-only mode")
    if not acquire_lock(desk_root, stale_after_s=timeout_s + 60):
        print("another cycle holds the lock; skipping this tick")
        return 0
    started = now()
    log_dir = state_path(desk_root, "cycles")
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, f"{started:%Y%m%dT%H%M%SZ}.log")
    argv = claude_command(desk_root, max_turns, model)
    heartbeat(desk_root, {"status": "running", "started_at": iso(started), "log": log_path, "pid": os.getpid()})
    print(f"cycle {iso(started)} -> {log_path}")
    code = 1
    try:
        with open(log_path, "w", encoding="utf-8") as log:
            proc = subprocess.run(argv, stdout=log, stderr=subprocess.STDOUT, timeout=timeout_s, check=False, cwd=desk_root)
            code = proc.returncode
    except FileNotFoundError:
        print("claude is not on PATH; install Claude Code first", file=sys.stderr)
        code = 127
    except subprocess.TimeoutExpired:
        print(f"cycle exceeded {timeout_s}s and was stopped; a send in flight is reconciled by cloid next cycle", file=sys.stderr)
        code = 124
    finally:
        finished = now()
        heartbeat(desk_root, {"status": "idle", "started_at": iso(started), "finished_at": iso(finished), "exit_code": code, "log": log_path})
        release_lock(desk_root)
    print(f"cycle finished {iso(finished)} exit {code}")
    return code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--desk-root", required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--once", action="store_true")
    mode.add_argument("--loop", action="store_true")
    mode.add_argument("--print-command", action="store_true")
    parser.add_argument("--max-turns", type=int, default=DEFAULT_MAX_TURNS)
    parser.add_argument("--model", default=None)
    parser.add_argument("--timeout", type=int, default=900, help="seconds per cycle before it is stopped")
    args = parser.parse_args(argv)
    desk_root = os.path.abspath(args.desk_root)

    if args.print_command:
        print(" ".join(claude_command(desk_root, args.max_turns, args.model)))
        return 0
    if args.once:
        return run_once(desk_root, args.max_turns, args.model, args.timeout)
    interval = int(read_policy(desk_root).get("cycle_interval_minutes") or DEFAULT_INTERVAL_MIN)
    print(f"looping every {interval} min; halt with kill_switch.py, stop with Ctrl-C")
    while True:
        run_once(desk_root, args.max_turns, args.model, args.timeout)
        time.sleep(interval * 60)


if __name__ == "__main__":
    sys.exit(main())
