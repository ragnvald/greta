"""The log: one line, with the time, for what the user does and for what GRETA does.

    2026.11.20 15:11  -  Application opened
    2026.11.20 15:12  -  Folders scanned: 2 added
    2026.11.20 15:29  -  STARTED: Analysis of 1 ESIA report against 5 laws
    2026.11.20 16:00  -  COMPLETED: Analysis

Every line is kept in `data/log.txt` in the working folder, and whoever listens is told of it as
it is written: the Analysis tab shows the log as it grows. A line that opens or ends a piece of
work, or tells of something that went wrong, begins with a word in capitals (`STARTED` and the
others below); the rest are plain. A line that belongs to the one before it begins with two
spaces after the dash.

The log must never stop the work: a folder that cannot be written to, or a listener that fails,
costs the line and nothing more.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

from . import config

STARTED, COMPLETED, CANCELLED, ERROR, WARNING = "STARTED", "COMPLETED", "CANCELLED", "ERROR", "WARNING"
KINDS = (STARTED, COMPLETED, CANCELLED, ERROR, WARNING)
STAMP = "%Y.%m.%d %H:%M"

_lock = threading.Lock()
_listeners: list = []


def path() -> Path:
    return config.DATA_DIR / "log.txt"


def line(message: str, kind: str = "", at: float | None = None) -> str:
    """One line of the log. A message that begins with spaces belongs to the line before it and
    keeps them; a message of several lines becomes one."""
    text = str(message).rstrip()
    lead = text[:len(text) - len(text.lstrip(" "))]
    text = lead + " ".join(text.split())
    return f"{time.strftime(STAMP, time.localtime(at))}  -  {kind + ': ' if kind else ''}{text}"


def note(message: str, kind: str = "") -> str:
    """Write one line to the log and tell whoever listens. → the line. A message that already
    begins with one of the words in capitals (as the lines of a run do) is taken as it is."""
    text = line(message, kind)
    with _lock:
        try:
            p = path()
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(p, "a", encoding="utf-8", errors="backslashreplace") as f:
                f.write(text + "\n")
        except OSError:
            pass
    for tell in list(_listeners):
        try:
            tell(text)
        except Exception:                  # a window that is gone must not stop a run
            pass
    return text


def listen(tell) -> None:
    """`tell(line)` is called for every line from now on, from whichever thread writes it."""
    _listeners.append(tell)


def tail(lines: int = 300) -> list[str]:
    """The last lines of the log, oldest first: what a window shows when it opens."""
    try:
        with open(path(), encoding="utf-8", errors="replace") as f:
            return [x.rstrip("\n") for x in f.readlines()[-lines:]]
    except OSError:
        return []
