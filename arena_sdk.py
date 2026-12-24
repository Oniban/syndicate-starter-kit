"""Networking and local mock runner. You should not need to edit this file; edit bot.py."""
import argparse
import asyncio
import json
import random
import sys
import traceback
from types import SimpleNamespace

from bots_dummy import dummy_seats
from engine import LocalBot, Match

FALLBACK = {"on_talk": {"message": "...", "trade_offer": None},
            "on_bid": {"bid": 0, "accept_trade_from": None}}
REJECTED = 4001  # bad registration; retrying cannot help


def _safe(fn, name):
    """A crash in your code prints a traceback and plays a do-nothing move instead of being fined."""
    def wrapped(state):
        try:
            return fn(state)
        except Exception:
            print(f"\n[!] {name}() crashed, playing a safe default:", file=sys.stderr)
            traceback.print_exc()
            return dict(FALLBACK[name])
    return wrapped


# ---------- --mock ----------

def _describe(o):
    def side(credits, resource):
        return " + ".join(filter(None, [f"{credits} credits" if credits else "", resource])) or "nothing"
    return f"{side(o['give_credits'], o['give_resource'])} for {side(o['want_credits'], o['want_resource'])}"


async def _print_event(e):
    kind = e["type"]
    if kind == "MATCH_START":
        print(f"Match seed {e['seed']} (repeat it with --seed {e['seed']})")
        print(f"Your secret contract: {e['state']['YOU']['contract']}")
    elif kind == "ROUND_START":
        print(f"\n--- Round {e['round_num']}/8 | Lot: {' + '.join(e['lot'])} ---")
    elif kind == "TALK":
        print(f"  {e['bot']:<12} {e['message']}")
        if e["trade_offer"]:
            print(f"  {'':<12} offers {e['trade_offer']['target_bot']}: {_describe(e['trade_offer'])}")
    elif kind == "ROUND_RESULT":
        for t in e["executed_trades"]:
            print(f"  Trade: {t['from']} gave {t['to']} {_describe(t)}")
        print("  Bids:  " + ", ".join(f"{b}={n}" for b, n in e["bids"].items()))
        for bot, reason in e["fined"].items():
            print(f"  Fined: {bot} loses 5 credits ({reason})")
        if e["winner"]:
            print(f"  Sold to {e['winner']} for {e['winning_bid']}")
        else:
            print("  TIE, lot burned" if e["burned_on_tie"] else "  Unsold")
        print(f"  You have {e['state']['YOU']['credits']} credits")
    elif kind == "GAME_OVER":
        print(f"\n=== Final scores ===\n{'bot':<12}{'items':>7}{'set':>6}{'contract':>10}{'credits':>9}{'TOTAL':>7}")
        for bot, s in sorted(e["scores"].items(), key=lambda kv: -kv[1]["total"]):
            print(f"{bot:<12}{s['items']:>7}{s['set_bonus']:>6}{s['contract_bonus']:>10}"
                  f"{s['credits_bonus']:>9}{s['total']:>7}   {e['state'][bot]['contract']}")


async def _mock(brain, seed):
    seed = random.randrange(10**6) if seed is None else seed
    bots = {"YOU": LocalBot(brain)}
    bots |= {name: LocalBot(bot) for name, bot in dummy_seats(4, seed).items()}
    await Match(bots, seed=seed, on_event=_print_event).run()


# ---------- --server ----------

async def _online(brain, url, team, token):
    try:
        import websockets
    except ImportError:
        sys.exit("Run this first: pip install -r requirements.txt")

    async def answer(ws, msg):
        talking = msg["type"] == "PHASE_1_TALK"
        # Threaded, so a slow LLM call cannot freeze the connection.
        reply = await asyncio.to_thread(brain.on_talk if talking else brain.on_bid, msg)
        if isinstance(reply, dict):
            # Echoing round_num lets the server discard answers that arrive too late.
            reply = {**reply, "type": "TALK_RESPONSE" if talking else "BID_RESPONSE",
                     "round_num": msg["round_num"]}
        try:
            await ws.send(json.dumps(reply))
        except TypeError as e:
            print(f"[!] Your bot returned something that is not JSON: {e}", file=sys.stderr)
        except websockets.ConnectionClosed:
            pass

    delay, tasks = 1, set()
    while True:
        ws = None
        try:
            async with websockets.connect(url) as ws:
                await ws.send(json.dumps({"type": "REGISTER", "team_id": team, "token": token}))
                async for raw in ws:
                    msg = json.loads(raw)
                    kind = msg["type"]
                    if kind in ("PHASE_1_TALK", "PHASE_2_BID"):
                        task = asyncio.create_task(answer(ws, msg))
                        tasks.add(task)
                        task.add_done_callback(tasks.discard)
                    elif kind == "REGISTERED":
                        delay = 1
                        print(f"Connected as {team}. Waiting for a match.")
                    elif kind == "ERROR":
                        print(f"[!] Server: {msg['message']}", file=sys.stderr)
                    elif kind == "MATCH_START":
                        print(f"Match {msg['match_id']} started: {', '.join(msg['players'])}")
                    elif kind == "ROUND_RESULT":
                        outcome = (f"{msg['winner']} won for {msg['winning_bid']}" if msg["winner"]
                                   else "tie, burned" if msg["burned_on_tie"] else "unsold")
                        print(f"Round {msg['round_num']}: {' + '.join(msg['lot'])}: {outcome}. "
                              f"You have {msg['your_credits']} credits.")
                    elif kind == "GAME_OVER":
                        print(f"Game over. Scores: {msg['final_scores']}")
        except websockets.InvalidURI as e:
            sys.exit(str(e))
        except (OSError, asyncio.TimeoutError, websockets.WebSocketException) as e:
            print(f"Connection problem: {e}", file=sys.stderr)
        if ws is not None and ws.close_code == REJECTED:
            sys.exit("Stopped: the server closed this connection for good (see message above).")
        print(f"Reconnecting in {delay}s...", file=sys.stderr)
        await asyncio.sleep(delay)
        delay = min(delay * 2, 10)


def run(on_talk, on_bid):
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace")  # some Windows consoles cannot print emoji
    parser = argparse.ArgumentParser(description="Syndicate bot")
    parser.add_argument("--mock", action="store_true", help="play a local match against 4 dummy bots")
    parser.add_argument("--seed", type=int, help="repeat a specific mock match")
    parser.add_argument("--server", help="ws://<ip>:8000/ws/bot")
    parser.add_argument("--team")
    parser.add_argument("--token")
    args = parser.parse_args()
    brain = SimpleNamespace(on_talk=_safe(on_talk, "on_talk"), on_bid=_safe(on_bid, "on_bid"))
    try:
        if args.mock:
            asyncio.run(_mock(brain, args.seed))
        elif args.server and args.team and args.token:
            asyncio.run(_online(brain, args.server, args.team, args.token))
        else:
            parser.error("use --mock, or give --server, --team and --token")
    except KeyboardInterrupt:
        pass
