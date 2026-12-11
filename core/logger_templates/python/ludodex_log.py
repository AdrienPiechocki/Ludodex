"""ludodex_log.py — LudodexLog template for Python (Ren'Py, scripts, launch wrappers).

    import ludodex_log
    ludodex_log.event("BOSS DEFEATED", name="Dragon")

In Ren'Py put the file in game/ and call `$ ludodex_log.event("CHAPTER END", n=3)` from the script.
The log is ludodex.log in the current directory, or $LUDODEX_LOG.
"""
import datetime
import os
import threading

VERSION = "1.0"
PATH = os.environ.get("LUDODEX_LOG", "ludodex.log")
_lock = threading.Lock()


def format_line(key, now=None, **details):
    """'[2026-03-04 21:05:09] KEY | a=1 | b=two' (details in the order given)."""
    stamp = (now or datetime.datetime.now()).strftime("%Y-%m-%d %H:%M:%S")
    return f"[{stamp}] {key}" + "".join(f" | {k}={v}" for k, v in details.items())


def event(key, **details):
    try:
        with _lock, open(PATH, "a", encoding="utf-8") as f:     # closing flushes
            f.write(format_line(key, **details) + "\n")
    except OSError:
        pass                                                       # a missing log must never crash the game


event("SESSION START", logger=VERSION)

# LUDODEX-EVENTS
