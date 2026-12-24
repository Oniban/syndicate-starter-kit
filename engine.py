"""Syndicate game engine: rules, scoring and the round state machine.

Stdlib only. starter-bot/engine.py is a byte-identical copy so the kit can be
zipped on its own; after editing, run `cp server/{engine,bots_dummy}.py starter-bot/`
(test_engine.py fails if the copies drift).
"""
import asyncio
import json
import os
import random
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

PLAYERS_PER_MATCH = 5
TOTAL_ROUNDS = 8
STARTING_CREDITS = 100
RESOURCES = ["Chips", "Fuel", "Alloys", "Data"]
COPIES_PER_RESOURCE = 4
TURN_TIMEOUT_SEC = float(os.getenv("TURN_TIMEOUT_SEC", "3.0"))
PENALTY_CREDITS = 5
MAX_CHAT_CHARS = 200
ITEM_POINTS = {0: 0, 1: 5, 2: 15, 3: 35, 4: 60}
CONTRACT_BONUS = 30


@dataclass
class Player:
    id: str
    contract: str
    credits: int = STARTING_CREDITS
    inventory: dict = field(default_factory=lambda: dict.fromkeys(RESOURCES, 0))

    def fine(self):
        self.credits = max(0, self.credits - PENALTY_CREDITS)

    def can_pay(self, credits, resource):
        return self.credits >= credits and (resource is None or self.inventory[resource] >= 1)


# name -> evaluate(player, all_players)
CONTRACTS = {
    "HOLD_3_CHIPS": lambda p, _: p.inventory["Chips"] >= 3,
    "HOLD_3_FUEL": lambda p, _: p.inventory["Fuel"] >= 3,
    "HOLD_3_ALLOYS": lambda p, _: p.inventory["Alloys"] >= 3,
    "HOLD_3_DATA": lambda p, _: p.inventory["Data"] >= 3,
    "COMPLETE_SET": lambda p, _: all(p.inventory[r] >= 1 for r in RESOURCES),
    "HIGHEST_CASH": lambda p, everyone: p.credits == max(q.credits for q in everyone),
}


# ---------- pure rules ----------

def make_lots(rng):
    pool = RESOURCES * COPIES_PER_RESOURCE
    rng.shuffle(pool)
    return [pool[i:i + 2] for i in range(0, len(pool), 2)]


def item_points(count):
    return ITEM_POINTS[count] if count <= 4 else ITEM_POINTS[4] + 25 * (count - 4)


def score(player, everyone):
    parts = {
        "items": sum(item_points(n) for n in player.inventory.values()),
        "set_bonus": min(player.inventory.values()) * 25,
        "contract_bonus": CONTRACT_BONUS if CONTRACTS[player.contract](player, everyone) else 0,
        "credits_bonus": max(0, player.credits) // 5,
    }
    return {**parts, "total": sum(parts.values())}


def _is_amount(x):
    return type(x) is int and x >= 0  # type() rejects bools


def clean_offer(offer, proposer, players):
    """Return a normalised trade offer, or None if it is invalid."""
    if not isinstance(offer, dict):
        return None
    target = offer.get("target_bot")
    give_c, want_c = offer.get("give_credits", 0), offer.get("want_credits", 0)
    give_r, want_r = offer.get("give_resource"), offer.get("want_resource")
    if not isinstance(target, str) or target not in players or target == proposer.id:
        return None
    if not (_is_amount(give_c) and _is_amount(want_c)):
        return None
    if any(r is not None and r not in RESOURCES for r in (give_r, want_r)):
        return None
    if not (give_c or want_c or give_r or want_r) or not proposer.can_pay(give_c, give_r):
        return None
    return {"target_bot": target, "give_credits": give_c, "give_resource": give_r,
            "want_credits": want_c, "want_resource": want_r}


def resolve_trades(players, order, offers, responses):
    """Settle acceptances in speaking order. At most one trade per bot per round.

    A malformed bid voids the whole response, including its acceptance. An overbid does not.
    """
    traded, executed = set(), []
    for pid in order:
        response = responses.get(pid) or {}
        source = response.get("accept_trade_from") if _is_amount(response.get("bid")) else None
        offer = offers.get(source) if isinstance(source, str) else None
        if not offer or offer["target_bot"] != pid or traded & {pid, source}:
            continue
        giver, taker = players[source], players[pid]
        if not (giver.can_pay(offer["give_credits"], offer["give_resource"])
                and taker.can_pay(offer["want_credits"], offer["want_resource"])):
            continue
        net = offer["want_credits"] - offer["give_credits"]
        giver.credits += net
        taker.credits -= net
        for resource, src, dst in ((offer["give_resource"], giver, taker),
                                   (offer["want_resource"], taker, giver)):
            if resource:
                src.inventory[resource] -= 1
                dst.inventory[resource] += 1
        traded |= {pid, source}
        executed.append({"from": source, "to": pid,
                         **{k: v for k, v in offer.items() if k != "target_bot"}})
    return executed


def resolve_auction(players, lot, responses):
    """Validate bids against post-trade wallets, then sell or burn the lot."""
    bids, fined = {}, {}
    for pid, player in players.items():
        response = responses.get(pid)
        bid = response.get("bid") if response else None
        if response is None:
            fined[pid] = "no valid response"
        elif not _is_amount(bid):
            fined[pid] = "invalid bid"
        elif bid > player.credits:
            fined[pid] = "bid more than wallet"
        bids[pid] = 0 if pid in fined else bid
    for pid in fined:
        players[pid].fine()

    top = max(bids.values())
    leaders = [pid for pid, bid in bids.items() if bid == top]
    winner, tied = None, []
    if top > 0 and len(leaders) > 1:
        tied = leaders
        for pid in tied:
            players[pid].fine()
    elif top > 0:
        winner = leaders[0]
        players[winner].credits -= top
        for resource in lot:
            players[winner].inventory[resource] += 1
    return {"winner": winner, "winning_bid": top if winner else None,
            "burned_on_tie": bool(tied), "tied": tied, "bids": bids, "fined": fined}


# ---------- match runner ----------

class LocalBot:
    """In-process bot: any object with on_talk(state) and on_bid(state)."""

    def __init__(self, brain):
        self.brain = brain

    async def ask(self, payload):
        fn = self.brain.on_talk if payload["type"] == "PHASE_1_TALK" else self.brain.on_bid
        # JSON copy: same view as a remote bot, and it cannot mutate game state.
        return await asyncio.to_thread(fn, json.loads(json.dumps(payload)))

    async def notify(self, payload):
        pass


class Match:
    """Runs one match.

    bots: {id: bot} in seat order; bot has `async ask(payload) -> dict` and `async notify(payload)`.
    on_event: async callback receiving full-information spectator events.
    """

    def __init__(self, bots, *, seed=None, match_id="local", pace=0.0,
                 timeout=TURN_TIMEOUT_SEC, on_event=None, log_dir=None):
        if len(bots) != PLAYERS_PER_MATCH:
            raise ValueError(f"need exactly {PLAYERS_PER_MATCH} bots, got {len(bots)}")
        self.bots, self.id = bots, match_id
        self.seed = random.randrange(2**32) if seed is None else seed
        self.pace, self.timeout = pace, timeout
        self.on_event, self.log_dir = on_event, log_dir
        rng = random.Random(self.seed)
        self.lots = make_lots(rng)
        contracts = rng.sample(list(CONTRACTS), len(bots))
        self.players = {pid: Player(pid, c) for pid, c in zip(bots, contracts)}
        self.history, self.events = [], []
        self.scores = None

    # ----- views -----

    def public_inventories(self):
        return {pid: dict(p.inventory) for pid, p in self.players.items()}

    def full_state(self):
        everyone = list(self.players.values())
        return {p.id: {"credits": p.credits, "inventory": dict(p.inventory), "contract": p.contract,
                       "contract_met": CONTRACTS[p.contract](p, everyone)} for p in everyone}

    def bot_view(self, pid, kind, round_num, lot, chat):
        """Everything one bot may know. Never add other bots' credits or contracts."""
        me = self.players[pid]
        return {"type": kind, "match_id": self.id, "round_num": round_num,
                "total_rounds": TOTAL_ROUNDS, "timeout_sec": self.timeout,
                "your_id": pid, "players": list(self.players), "lot": lot,
                "your_credits": me.credits, "your_contract": me.contract,
                "public_inventories": self.public_inventories(),
                "round_chat_so_far": list(chat), "history_summary": list(self.history)}

    # ----- plumbing -----

    def _record(self, kind, **data):
        # No timestamps: the same seed and decisions must give a byte-identical log.
        event = {"type": kind, "match_id": self.id, **data, "state": self.full_state()}
        self.events.append(event)
        return event

    async def _emit(self, kind, **data):
        event = self._record(kind, **data)
        if self.on_event:
            await self.on_event(event)

    async def _ask(self, pid, payload):
        """One bot turn. Timeout, disconnect or junk all come back as None."""
        try:
            response = await asyncio.wait_for(self.bots[pid].ask(payload), self.timeout)
        except Exception:
            return None
        return response if isinstance(response, dict) else None

    async def _notify_all(self, make_payload):
        async def one(pid):
            try:
                await asyncio.wait_for(self.bots[pid].notify(make_payload(pid)), 1.0)
            except Exception:
                pass  # a dead socket must not stall the match
        await asyncio.gather(*map(one, self.bots))

    # ----- state machine -----

    async def run(self):
        await self._notify_all(lambda pid: {
            "type": "MATCH_START", "match_id": self.id, "your_id": pid, "players": list(self.players)})
        await self._emit("MATCH_START", seed=self.seed, players=list(self.players))
        for round_num in range(1, TOTAL_ROUNDS + 1):
            await self._round(round_num)
        return await self._finish()

    async def _round(self, n):
        lot, ids = self.lots[n - 1], list(self.players)
        order = [ids[(n - 1 + i) % len(ids)] for i in range(len(ids))]
        await self._emit("ROUND_START", round_num=n, lot=lot, speaking_order=order)
        chat, offers = await self._talk_phase(n, lot, order)
        await self._bid_phase(n, lot, order, chat, offers)

    async def _talk_phase(self, n, lot, order):
        chat, offers = [], {}
        for pid in order:
            await self._emit("TURN", round_num=n, bot=pid, timeout_sec=self.timeout)
            response = await self._ask(pid, self.bot_view(pid, "PHASE_1_TALK", n, lot, chat))
            message = response.get("message") if response else None
            timed_out = not isinstance(message, str)
            if timed_out:
                self.players[pid].fine()
                message, offer = "(timed out)", None
            else:
                # Lone surrogates are legal JSON but cannot be re-sent as UTF-8.
                message = message.encode("utf-8", "replace").decode()[:MAX_CHAT_CHARS]
                offer = clean_offer(response.get("trade_offer"), self.players[pid], self.players)
            if offer:
                offers[pid] = offer
            entry = {"bot": pid, "message": message, "trade_offer": offer}
            chat.append(entry)
            await self._emit("TALK", round_num=n, timed_out=timed_out, **entry)
            await asyncio.sleep(self.pace)
        return chat, offers

    async def _bid_phase(self, n, lot, order, chat, offers):
        await self._emit("BIDDING", round_num=n, timeout_sec=self.timeout)

        def payload(pid):
            incoming = [{"from": src, **o} for src, o in offers.items() if o["target_bot"] == pid]
            return {**self.bot_view(pid, "PHASE_2_BID", n, lot, chat), "incoming_trade_offers": incoming}

        answers = await asyncio.gather(*(self._ask(pid, payload(pid)) for pid in order))
        responses = dict(zip(order, answers))
        trades = resolve_trades(self.players, order, offers, responses)
        result = resolve_auction(self.players, lot, responses)

        public = {"round_num": n, "lot": lot, "winner": result["winner"],
                  "winning_bid": result["winning_bid"], "executed_trades": trades,
                  "burned_on_tie": result["burned_on_tie"]}
        self.history.append(public)
        inventories = self.public_inventories()
        await self._notify_all(lambda pid: {
            "type": "ROUND_RESULT", "match_id": self.id, **public,
            "updated_public_inventories": inventories, "your_credits": self.players[pid].credits})
        await self._emit("ROUND_RESULT", round_num=n, lot=lot, executed_trades=trades, **result)
        await asyncio.sleep(self.pace * 1.5)

    async def _finish(self):
        everyone = list(self.players.values())
        self.scores = {p.id: score(p, everyone) for p in everyone}
        best = max(s["total"] for s in self.scores.values())
        winners = [pid for pid, s in self.scores.items() if s["total"] == best]
        event = self._record("GAME_OVER", scores=self.scores, winners=winners)
        if self.log_dir:
            path = Path(self.log_dir) / f"match_{self.id}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"match_id": self.id, "seed": self.seed,
                                        "players": list(self.players), "scores": self.scores,
                                        "winners": winners, "events": self.events}))
        totals = {pid: s["total"] for pid, s in self.scores.items()}
        await self._notify_all(lambda pid: {
            "type": "GAME_OVER", "match_id": self.id, "winners": winners,
            "final_scores": totals, "your_breakdown": self.scores[pid]})
        if self.on_event:
            await self.on_event(event)
        return self.scores


def tally(lots):
    """Total copies of each resource across a deck."""
    return Counter(r for lot in lots for r in lot)
