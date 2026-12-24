"""Your Syndicate bot. Edit the two functions, then test with: python bot.py --mock

Useful keys in `state` (both functions):
  your_id, your_credits, your_contract, round_num, total_rounds, timeout_sec, players
  lot                 e.g. ["Chips", "Fuel"]
  public_inventories  {"team_03": {"Chips": 1, "Fuel": 0, "Alloys": 0, "Data": 2}, ...}
  round_chat_so_far   [{"bot": ..., "message": ..., "trade_offer": ...}, ...]
  history_summary     past rounds: lot, winner, winning_bid, executed_trades, burned_on_tie
on_bid also gets incoming_trade_offers: offers made to you this round, each with a "from".
"""
from arena_sdk import run


def on_talk(state: dict) -> dict:
    """Say something (max 200 chars) and optionally offer one trade."""
    lot = " + ".join(state["lot"])
    return {
        "message": f"I'm watching {lot}. Bid high if you dare.",
        "trade_offer": None,
        # "trade_offer": {"target_bot": "team_03", "give_credits": 10, "give_resource": None,
        #                 "want_credits": 0, "want_resource": "Chips"},
    }


def on_bid(state: dict) -> dict:
    """Return a whole-number bid. Bidding over your credits costs 5; so does tying for first."""
    mine = state["public_inventories"][state["your_id"]]
    rounds_left = state["total_rounds"] - state["round_num"] + 1

    # Spend evenly, and go higher for resources we already hold (3 or 4 of a kind pays best).
    bid = state["your_credits"] // rounds_left
    bid += sum(4 * mine[resource] for resource in state["lot"])

    # Take the first offer that is free money.
    accept = None
    for offer in state["incoming_trade_offers"]:
        if offer["give_credits"] > 0 and not offer["want_credits"] and not offer["want_resource"]:
            accept = offer["from"]
            break

    return {"bid": min(bid, state["your_credits"]), "accept_trade_from": accept}


if __name__ == "__main__":
    run(on_talk, on_bid)
