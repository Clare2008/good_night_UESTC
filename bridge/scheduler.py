#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
每晚 21:10 自动打卡的常驻调度器（由 keeper 守护、无窗口运行）。

- 每天 21:10 调用一次 bridge.py run --mode api
- 若 21:10 时电脑未开机/休眠，拉起后只要还在当天打卡时段内（默认到 23:30）且当天未成功，就补跑
- 单日最多尝试 3 次，每次失败后间隔 10 分钟重试；成功或超过 23:30 后等待次日
- 状态写入 logs/scheduler_state.json，日志追加到 logs/scheduler.log
"""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
import time
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parent
ROOT = BRIDGE_DIR.parent
LOG_DIR = ROOT / "logs"
LOG_PATH = LOG_DIR / "scheduler.log"
STATE_PATH = LOG_DIR / "scheduler_state.json"

SCHEDULE_HOUR = 21
SCHEDULE_MINUTE = 10
DEADLINE_HOUR = 23
DEADLINE_MINUTE = 30
RETRY_INTERVAL = 600  # 失败后 10 分钟再试
MAX_ATTEMPTS = 3
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def python_executable() -> str:
    """优先使用包内原始 python.exe（scheduler 自身可能以 checkin-scheduler.exe 运行）。"""
    bundled = ROOT / "runtime" / "python" / "python.exe"
    if bundled.is_file():
        return str(bundled)
    return sys.executable


def log(msg: str) -> None:
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        line = f"[{dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n"
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass


def load_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(state: dict) -> None:
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        tmp = STATE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, STATE_PATH)
    except Exception:
        pass


def run_bridge() -> bool:
    bridge_py = BRIDGE_DIR / "bridge.py"
    if not bridge_py.is_file():
        log(f"bridge.py not found: {bridge_py}")
        return False
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    cmd = [python_executable(), str(bridge_py), "run", "--mode", "api"]
    log("starting bridge check-in...")
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as lf:
            proc = subprocess.run(
                cmd,
                cwd=str(BRIDGE_DIR),
                env=env,
                stdout=lf,
                stderr=subprocess.STDOUT,
                creationflags=CREATE_NO_WINDOW,
                timeout=900,
            )
        log(f"bridge finished, exit code {proc.returncode}")
        return proc.returncode == 0
    except Exception as e:
        log(f"bridge run error: {e}")
        return False


def seconds_until(target: dt.datetime, now: dt.datetime) -> float:
    return max(0.0, (target - now).total_seconds())


def main() -> None:
    log(
        f"scheduler started (target {SCHEDULE_HOUR:02d}:{SCHEDULE_MINUTE:02d} daily, "
        f"latest {DEADLINE_HOUR:02d}:{DEADLINE_MINUTE:02d}, max attempts {MAX_ATTEMPTS})"
    )
    while True:
        try:
            now = dt.datetime.now()
            today = now.strftime("%Y-%m-%d")
            state = load_state()
            if state.get("date") != today:
                state = {"date": today, "attempts": 0, "last_attempt": 0.0, "success": False}
                save_state(state)

            target = now.replace(hour=SCHEDULE_HOUR, minute=SCHEDULE_MINUTE, second=0, microsecond=0)
            deadline = now.replace(hour=DEADLINE_HOUR, minute=DEADLINE_MINUTE, second=0, microsecond=0)
            next_target = target + dt.timedelta(days=1) if now >= target else target

            if now < target:
                time.sleep(min(30.0, max(1.0, seconds_until(target, now))))
                continue

            if state.get("success"):
                time.sleep(min(60.0, max(1.0, seconds_until(next_target, now))))
                continue

            if now > deadline or int(state.get("attempts", 0)) >= MAX_ATTEMPTS:
                # 等次日 21:10（期间会按日期自动重置状态）
                time.sleep(min(60.0, max(1.0, seconds_until(next_target, now))))
                continue

            last = float(state.get("last_attempt", 0.0))
            if last and (time.time() - last) < RETRY_INTERVAL:
                wait = RETRY_INTERVAL - (time.time() - last)
                time.sleep(min(30.0, max(1.0, wait)))
                continue

            attempt_no = int(state.get("attempts", 0)) + 1
            log(f"attempt {attempt_no}/{MAX_ATTEMPTS} for {today}")
            ok = run_bridge()
            state = {
                "date": today,
                "attempts": attempt_no,
                "last_attempt": time.time(),
                "success": ok,
            }
            save_state(state)
            if ok:
                log(f"check-in succeeded for {today}; waiting for next day")
                time.sleep(min(60.0, max(1.0, seconds_until(next_target, dt.datetime.now()))))
            else:
                log(f"check-in failed for {today}; retry in {RETRY_INTERVAL // 60} min if still in window")
                time.sleep(5)
        except KeyboardInterrupt:
            log("scheduler interrupted")
            return
        except Exception as e:
            log(f"scheduler loop error: {e}")
            time.sleep(30)


if __name__ == "__main__":
    main()
