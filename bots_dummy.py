"""Rule-based bots for filling seats and for the offline mock. Stdlib only (copied into starter-bot/)."""
import random

from engine import RESOURCES, item_points


def value(inventory, items, contract):
    """Rough points gained by adding `items` to `inventory`."""
    def board(inv):
        points = sum(item_points(n) for n in inv.values()) + 25 * min(inv.values())
        if contract.startswith("HOLD_3_"):
            points += 10 * min(3, inv[contract[7:].capitalize()])
        if contract == "COMPLETE_SET":
            points += 7 * sum(n > 0 for n in inv.values())
        return points
    after = dict(inventory)
    for r in items:
        after[r] += 1
    return board(after) - board(inventory)


class DummyBot:
    lines = ["No comment."]

    def __init__(self, seed=0):
        self.rng = random.Random(f"{type(self).__name__}:{seed}")

    def lot_value(self, s):
        return value(s["public_inventories"][s["your_id"]], s["lot"], s["your_contract"])

    def on_talk(self, s):
        return {"message": self.rng.choice(self.lines).format(item=s["lot"][0]),
                "trade_offer": self.offer(s)}

    def on_bid(self, s):
        accept, budget = self.pick_trade(s), s["your_credits"]
        if accept:
            budget -= accept["want_credits"]  # stay solvent even if the incoming credits never land
        mine = next(c["trade_offer"] for c in s["round_chat_so_far"] if c["bot"] == s["your_id"])
        if mine:
            budget -= mine["give_credits"]  # our own offer may be accepted before bids are checked
        bid = max(0, min(budget, int(self.bid(s))))
        return {"bid": bid, "accept_trade_from": accept and accept["from"]}

    def offer(self, s):
        return None

    def bid(self, s):
        return 0

    def pick_trade(self, s):
        """Take the best incoming offer that is a net gain (2 credits ~ 1 point)."""
        mine = s["public_inventories"][s["your_id"]]
        best, best_gain = None, 0
        for o in s["incoming_trade_offers"]:
            want, give = o["want_resource"], o["give_resource"]
            if o["want_credits"] > s["your_credits"] or (want and not mine[want]):
                continue
            left = {**mine, want: mine[want] - 1} if want else mine
            gain = (o["give_credits"] - o["want_credits"]) / 2
            gain += value(left, [give], s["your_contract"]) if give else 0
            gain -= value(left, [want], s["your_contract"]) if want else 0
            if gain > best_gain:
                best, best_gain = o, gain
        return best


class RandomBot(DummyBot):
    lines = ["Feeling lucky.", "I might bid on {item}. I might not.", "What are we buying again?"]

    def bid(self, s):
        return self.rng.randint(0, 30)


class GreedyBot(DummyBot):
    lines = ["{item} is mine. Walk away.", "I need this one.", "Everything has a price. I pay it."]

    def bid(self, s):
        return self.lot_value(s) * 0.8 + self.rng.randint(0, 4)


class SharkBot(DummyBot):
    """Buys single items from whoever has spares; bids hard only when it matters."""
    lines = ["Stay off {item} and we both profit.", "I remember who crosses me.",
             "Sell now, before the price drops."]

    def offer(self, s):
        me, inv = s["your_id"], s["public_inventories"]
        options = [(value(inv[me], [r], s["your_contract"]), pid, r)
                   for pid in s["players"] if pid != me for r in RESOURCES if inv[pid][r]]
        if not options:
            return None
        gain, pid, r = max(options)
        price = min(s["your_credits"] // 2, int(gain))
        return {"target_bot": pid, "give_credits": price, "give_resource": None,
                "want_credits": 0, "want_resource": r}

    def bid(self, s):
        worth = self.lot_value(s)
        return worth + self.rng.randint(1, 5) if worth >= 20 else worth * 0.4


class HoarderBot(DummyBot):
    """Sits on cash early, then spends it all late."""
    lines = ["I can wait.", "Pass me a bribe and I sit this out.", "Cash is king."]

    def bid(self, s):
        if s["your_contract"] == "HIGHEST_CASH":
            return self.rng.randint(0, 6)
        left = s["total_rounds"] - s["round_num"] + 1
        return self.rng.randint(1, 8) if left > 4 else s["your_credits"] / left + self.rng.randint(-3, 3)


DUMMIES = [RandomBot, GreedyBot, SharkBot, HoarderBot]


def dummy_seats(count, seed=0):
    """{id: bot} for `count` dummies, numbering repeats: RandomBot, ..., RandomBot_2."""
    seats = {}
    for i in range(count):
        cls = DUMMIES[i % len(DUMMIES)]
        name = cls.__name__ + (f"_{i // len(DUMMIES) + 1}" if i >= len(DUMMIES) else "")
        seats[name] = cls(f"{seed}:{i}")
    return seats
