"""Is my bot ready?  Run: python check.py          (or: python check.py example_bot.py)

Plays three practice matches and tells you, in plain words, what to fix before you submit.
"""
import sys

if sys.version_info < (3, 11):
    sys.exit(f"You have Python {sys.version.split()[0]}. Install Python 3.11 or newer from https://www.python.org/downloads/")

import ast
import asyncio
import importlib
import os
import re
import time
import traceback
from pathlib import Path
from types import SimpleNamespace

from bots_dummy import dummy_seats
from engine import TURN_TIMEOUT_SEC, LocalBot, Match

HERE = Path(__file__).parent
MATCHES = 3
SECRET = re.compile(r"AIza[\w-]{20,}|AQ\.[\w-]{20,}|gsk_\w{20,}|sk-[\w-]{20,}")


def check_file(path, fix, warn):
    source = path.read_text("utf-8-sig")
    if SECRET.search(source):
        fix.append(f"There is an API key written in {path.name}. Delete it, make a new key, and run python ai_helper.py.")
    wanted = (HERE / "requirements.txt").read_text("utf-8-sig").lower()
    for node in ast.walk(ast.parse(source)):
        names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                 else [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
        for name in {n.split(".")[0] for n in names}:
            if name in sys.stdlib_module_names or (HERE / f"{name}.py").exists():
                if name not in sys.stdlib_module_names and name not in ("arena_sdk", "ai_helper"):
                    warn.append(f"{path.name} uses your own file {name}.py. Upload that file too.")
            elif name.lower().replace("_", "-") not in wanted.replace("_", "-"):
                warn.append(f"{path.name} uses '{name}'. Make sure its package is listed in requirements.txt.")


def play(bot, seed, problems):
    slowest = 0.0

    def watched(fn, name):
        def wrapped(state):
            nonlocal slowest
            start = time.perf_counter()
            try:
                return fn(state)
            except Exception as error:
                line = traceback.extract_tb(error.__traceback__)[-1]
                problems.add(f"{name}() crashed: {error!r} ({Path(line.filename).name}, line {line.lineno}).")
            finally:
                slowest = max(slowest, time.perf_counter() - start)
        return wrapped

    brain = SimpleNamespace(on_talk=watched(bot.on_talk, "on_talk"), on_bid=watched(bot.on_bid, "on_bid"))
    seats = {"YOU": LocalBot(brain), **{n: LocalBot(b) for n, b in dummy_seats(4, seed).items()}}
    match = Match(seats, seed=seed)
    scores = asyncio.run(match.run())
    for event in match.events:
        if event["type"] == "TALK" and event["bot"] == "YOU" and event["timed_out"]:
            problems.add("on_talk() lost 5 credits at least once: too slow, crashed, or 'message' was not text.")
        if event["type"] == "ROUND_RESULT" and "YOU" in event["fined"]:
            problems.add(f"on_bid() lost 5 credits at least once: {event['fined']['YOU']}.")
    return scores, slowest


def main():
    path = HERE / (sys.argv[1] if len(sys.argv) > 1 else "bot.py")
    if not path.exists():
        sys.exit(f"Cannot find {path.name} in this folder.")
    fix, warn = [], []
    try:
        check_file(path, fix, warn)
        bot = importlib.import_module(path.stem)
        bot.on_talk, bot.on_bid
    except (Exception, SystemExit) as error:
        sys.exit(f"{path.name} could not be loaded: {error or repr(error)}\n"
                 "It needs on_talk and on_bid, and must end with:\n"
                 'if __name__ == "__main__":\n    run(on_talk, on_bid)')

    print(f"Playing {MATCHES} practice matches with {path.name}...")
    problems, mine, best, slowest = set(), [], [], 0.0
    for number in range(1, MATCHES + 1):
        if number == MATCHES:
            os.environ["AI_OFF"] = "1"  # ask_ai now returns None: does the bot cope?
        scores, slow = play(bot, number, problems)
        slowest = max(slowest, slow)
        mine.append(scores["YOU"]["total"])
        best.append(max(s["total"] for name, s in scores.items() if name != "YOU"))
        print(f"  Match {number}: you {mine[-1]} points, best dummy bot {best[-1]} points"
              + ("  (played with the AI switched off)" if number == MATCHES else ""))
    fix += sorted(problems)
    if slowest > TURN_TIMEOUT_SEC * 0.8 and not problems:
        warn.append(f"Your slowest answer took {slowest:.1f} seconds. The limit is {TURN_TIMEOUT_SEC:g}, so leave more room.")
    try:
        import websockets  # noqa: F401
    except ImportError:
        warn.append("You cannot join the real server yet. Run: python -m pip install -r requirements.txt")

    for title, items in (("FIX THESE", fix), ("GOOD TO KNOW", warn)):
        if items:
            print(f"\n{title}")
            for item in dict.fromkeys(items):
                print(f"  - {item}")
    if fix:
        sys.exit("\nNot ready yet.")
    print("\nREADY. Your bot plays without crashes or fines."
          + ("" if sum(mine) >= sum(best) else " Now try to beat the dummy bots."))


if __name__ == "__main__":
    main()
