"""A simple example bot. Read it, run it, then build something better in bot.py.

    python example_bot.py --mock

It shows every move a bot can make: valuing a lot, talking (with or without AI), offering a
trade, accepting a trade and bidding. It is easy to beat on purpose. See the ideas at the bottom.
"""
from ai_helper import ask_ai
from arena_sdk import run

POINTS = {0: 0, 1: 5, 2: 15, 3: 35, 4: 60}  # points for holding this many of one item


def points_gained(my_items, new_items):
    """How many points would these new items add to what I already hold?"""
    after = dict(my_items)
    for item in new_items:
        after[item] += 1
    return sum(POINTS[after[item]] - POINTS[my_items[item]] for item in after)


def on_talk(state):
    me = state["your_id"]
    my_items = state["public_inventories"][me]

    # 1. Python decides the trade: buy an item I already collect from a bot that has one.
    offer = None
    for rival in state["players"]:
        for item, count in state["public_inventories"][rival].items():
            if rival != me and count > 0 and my_items[item] > 0 and state["your_credits"] >= 8:
                offer = {"target_bot": rival, "give_credits": 8, "give_resource": None,
                         "want_credits": 0, "want_resource": item}

    # 2. The AI only writes the words. If it gives no answer, use a normal sentence.
    lot = " and ".join(state["lot"])
    message = ask_ai(f"You are a bidder in an auction for {lot}. In one short sentence, "
                     "try to convince the others not to bid. Reply with only the sentence.")
    if message is None:
        message = f"{lot}? Not worth much. Save your credits."

    return {"message": message, "trade_offer": offer}


def on_bid(state):
    my_items = state["public_inventories"][state["your_id"]]
    credits = state["your_credits"]

    # 1. Accept a trade if someone is giving credits away for nothing.
    accept = None
    for offer in state["incoming_trade_offers"]:
        if offer["give_credits"] > 0 and not offer["want_credits"] and not offer["want_resource"]:
            accept = offer["from"]

    # 2. My own offer may be accepted before bids are checked, so keep those credits aside.
    for line in state["round_chat_so_far"]:
        if line["bot"] == state["your_id"] and line["trade_offer"]:
            credits -= line["trade_offer"]["give_credits"]

    # 3. Bid the points the lot gives me, plus 8 to stay competitive, but never more than I have.
    bid = min(points_gained(my_items, state["lot"]) + 8, credits)
    return {"bid": bid, "accept_trade_from": accept}


# Ideas to beat this bot:
#   - It ignores its secret contract (worth 30 points) and the full set bonus (25 points).
#   - It bids the same way in round 1 and round 8, even if it has credits to spare at the end.
#   - It never looks at history_summary, so it cannot guess what rivals can still afford.
#   - It never uses the AI to work out what the other bots are planning from their messages.

if __name__ == "__main__":
    run(on_talk, on_bid)
