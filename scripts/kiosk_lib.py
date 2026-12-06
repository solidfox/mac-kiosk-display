#!/usr/bin/env python3
"""Shared helpers for mac-kiosk-display (no AppKit)."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from urllib.parse import unquote, urlparse

STATE_DIR = Path.home() / ".local" / "state" / "mac-kiosk-display"
CMD_FILE = STATE_DIR / "cmd.json"
STATE_FILE = STATE_DIR / "state.json"
UI_PID_FILE = STATE_DIR / "ui.pid"
CAFF_PID_FILE = STATE_DIR / "caffeinate.pid"
SOCK_PATH = STATE_DIR / "kiosk.sock"
DISPLAY_FILE = STATE_DIR / "display.json"
# Optional settings, e.g. {"front_idle_s": 60}.
CONFIG_FILE = STATE_DIR / "config.json"
# Another app in front and no keyboard or mouse input for this long: the page comes back.
FRONT_IDLE_S = 20


def front_idle_s() -> float:
    return float(read_json(CONFIG_FILE, {}).get("front_idle_s") or FRONT_IDLE_S)


def log(msg: str) -> None:
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


def write_json(path: Path, data: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)


def read_json(path: Path, default: dict | None = None) -> dict:
    if not path.exists():
        return {} if default is None else default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {} if default is None else default


def parse_until(value: str | None) -> int | None:
    if not value:
        return None
    value = value.strip().lower()
    now = time.localtime()
    if value in {"tonight", "end-of-day", "eod"}:
        return int(time.mktime((now.tm_year, now.tm_mon, now.tm_mday, 23, 59, 0, 0, 0, -1)))
    if value.isdigit():
        n = int(value)
        if n > 1_000_000_000:
            return n
        return int(time.time()) + n
    if ":" in value and len(value) <= 5:
        hh, mm = value.split(":", 1)
        end = time.mktime((now.tm_year, now.tm_mon, now.tm_mday, int(hh), int(mm), 0, 0, 0, -1))
        if end <= time.time():
            end += 86400
        return int(end)
    return None


def to_url(raw: str) -> tuple[str, str | None]:
    raw = raw.strip()
    parsed = urlparse(raw)
    if parsed.scheme in {"http", "https", "file"}:
        return raw, None
    path = str(Path(raw).expanduser().resolve())
    if not Path(path).exists():
        raise FileNotFoundError(path)
    return Path(path).as_uri(), path


def restore_target(state: dict, now: float) -> tuple[str, str | None] | None:
    """What to put back on screen after a restart (login after a power cut, a crashed UI):
    the last shown page, unless it was cleared or its --until has passed."""
    url = state.get("url")
    if not state.get("showing") or not url:
        return None
    until = state.get("until")
    if until and now >= float(until):
        return None
    local = state.get("local")
    if not local and urlparse(url).scheme == "file":
        local = unquote(urlparse(url).path)
    return url, local


def hid_idle_seconds() -> float | None:
    """Seconds since the last keyboard or mouse input (IOHIDSystem HIDIdleTime). None if unreadable."""
    import re
    import subprocess

    out = subprocess.run(
        ["/usr/sbin/ioreg", "-c", "IOHIDSystem", "-d", "4"],
        capture_output=True, text=True, check=False,
    ).stdout
    m = re.search(r'"HIDIdleTime" = (\d+)', out)
    return int(m.group(1)) / 1e9 if m else None


def display_held_by_others(assertions: str, own_pids: set[int]) -> bool:
    """True if a process outside `own_pids` holds PreventUserIdleDisplaySleep in
    `pmset -g assertions` output, e.g. a video playing: someone is watching, not idle."""
    import re

    for line in assertions.splitlines():
        m = re.match(r"\s*pid (\d+)\(([^)]*)\): \[[^\]]*\] [\d:]+ PreventUserIdleDisplaySleep ", line)
        if m and int(m.group(1)) not in own_pids:
            return True
    return False


def other_display_assertion(own_pids: set[int]) -> bool:
    import subprocess

    out = subprocess.run(
        ["/usr/bin/pmset", "-g", "assertions"], capture_output=True, text=True, check=False
    ).stdout
    return display_held_by_others(out, own_pids)


def pid_runs(path: Path, needle: str) -> bool:
    """True if the pid in `path` is alive and its command line contains `needle`. A bare
    kill(pid, 0) is not enough: after a reboot the stale pid can belong to anything."""
    import subprocess

    try:
        pid = int(path.read_text().strip())
    except (OSError, ValueError):
        return False
    out = subprocess.run(
        ["/bin/ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True, check=False
    ).stdout
    return needle in out


def stop_pidfile(path: Path) -> None:
    if not path.exists():
        return
    try:
        pid = int(path.read_text().strip())
    except ValueError:
        path.unlink(missing_ok=True)
        return
    try:
        os.kill(pid, 15)
    except OSError:
        pass
    path.unlink(missing_ok=True)


def start_caffeinate(seconds: int | None) -> None:
    stop_pidfile(CAFF_PID_FILE)
    # -d: no idle display sleep while a page is shown (the page may still ask for display_sleep)
    # -i: no idle system sleep either, so the page keeps running while the panel is dark
    cmd = ["/usr/bin/caffeinate", "-d", "-i", "-u"]
    if seconds and seconds > 0:
        cmd.extend(["-t", str(int(seconds))])
    import subprocess

    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    write_json(STATE_DIR / "caff.json", {"pid": proc.pid})
    CAFF_PID_FILE.write_text(str(proc.pid), encoding="utf-8")


def wake_display() -> None:
    import subprocess

    subprocess.run(["/usr/bin/caffeinate", "-u", "-t", "3"], check=False)


def sleep_display() -> None:
    """Put the panel to sleep now. caffeinate -d only prevents *idle* sleep, so this sticks
    until wake_display() or real user input."""
    import subprocess

    subprocess.run(["/usr/bin/pmset", "displaysleepnow"], check=False)


def display_power_state() -> int | None:
    """IODisplayWrangler power state: 4 = on, 1 = asleep. None when unreadable."""
    import re
    import subprocess

    out = subprocess.run(
        ["/usr/sbin/ioreg", "-n", "IODisplayWrangler", "-r", "-d1"],
        capture_output=True, text=True, check=False,
    ).stdout
    m = re.search(r'"CurrentPowerState"=(\d)', out)
    return int(m.group(1)) if m else None
