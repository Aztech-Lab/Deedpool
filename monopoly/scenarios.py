"""Starting positions for experiments.

Two kinds, both applied to a fresh game before turn 1. In both, each player pays the normal
price from their starting cash, so everyone still starts with the same net worth ($1500);
only the mix of cash and property differs.

1. A random opening deal (main.py --deal N, the default for research runs since 2026-12-11):
   every player gets N random properties. Uses the `random` module, so a seeded game deals
   the same hands every time. Why: within 40 dice rolls only about 2/3 of the squares are
   ever landed on, so without a deal most color groups can never be completed and there is
   little to negotiate about. On the 20-property board, dealing 3 each leaves on average
   ~4 of 7 groups fully owned but split between players by roll 40 (that needs ~80 rolls
   without a deal).

2. A named scenario (main.py --scenario NAME), a fixed position with a known surplus.
   Players are taken in turn order (the first player is "Agent A"), so it works with any
   names. Each board layout has its own version.

swap (needs 2+ players; any others start with nothing):
  city20:
    Agent A: Harbor Street, Dockside, Mill Lane    (2 of 3 Teal, 1 of 2 Gray)
    Agent B: Pier Avenue, Quarry Road               (1 of 3 Teal, 1 of 2 Gray)
    Swapping Mill Lane ($60) for Pier Avenue ($130) completes a set for BOTH players. By
    score it is worth +70 + 204 (Teal bonus) = +274 to A and -70 + 84 (Gray bonus) = +14
    to B. So there is a real surplus and room to bargain over a cash premium paid by A:
    the swap helps both for any premium from $0 to $273, and B also stops losing net worth
    once the premium reaches $70.
  classic7 (the original board):
    Agent A: Oriental Avenue, Vermont Avenue, Baltic Avenue   (2 of 3 Light Blue, 1 of 2 Brown)
    Agent B: Connecticut Avenue, Mediterranean Avenue          (1 of 3 Light Blue, 1 of 2 Brown)
    Swapping Baltic for Connecticut: +252 for A and +12 for B by score (premium $0 to $251).
"""
import random

from tile import PropertyTile

SCENARIOS = {
    "swap": {
        "description": "A and B each complete a set by swapping one property",
        "city20": {0: ["Harbor Street", "Dockside", "Mill Lane"], 1: ["Pier Avenue", "Quarry Road"]},
        "classic7": {0: ["Oriental Avenue", "Vermont Avenue", "Baltic Avenue"],
                     1: ["Connecticut Avenue", "Mediterranean Avenue"]},
    },
}


def _tile_by_name(game, name):
    return next(t for t in game.board.tiles if isinstance(t, PropertyTile) and t.name == name)


def _hand_over(game, player, tile):
    """The player buys the tile from the bank at its list price (a fresh game only)."""
    if tile.ownerId is not None:
        raise ValueError(f"{tile.name} is already owned; set up the start on a fresh game.")
    if not player.deductFunds(tile.price):
        raise ValueError(f"{player.playerName} cannot afford {tile.name}.")
    tile.ownerId = player.playerName
    player.addProperty(tile.index)


def apply_scenario(game, name):
    """Set up the named scenario on a fresh game. "none" (or None) does nothing."""
    if name in (None, "none"):
        return
    if name not in SCENARIOS:
        raise ValueError(f"Unknown scenario '{name}'. Choose from: {', '.join(SCENARIOS)}.")
    holdings = SCENARIOS[name].get(game.board.layout)
    if holdings is None:
        raise ValueError(f"Scenario '{name}' is not defined for the '{game.board.layout}' board.")
    if len(game.players) <= max(holdings):
        raise ValueError(f"Scenario '{name}' needs at least {max(holdings) + 1} players.")

    parts = []
    for index, prop_names in holdings.items():
        player = game.players[index]
        for prop_name in prop_names:
            _hand_over(game, player, _tile_by_name(game, prop_name))
        parts.append(f"{player.playerName} starts with {', '.join(prop_names)}")
    game.logEvent(f"Scenario '{name}': {'; '.join(parts)} (paid for from starting cash).")
    game.emit("deal", scenario=name, hands={p.playerName: list(p.ownedProperties) for p in game.players})
    print(f"  -> SCENARIO {name}: {'; '.join(parts)}.")


def default_deal(board, scenario="none"):
    """Properties dealt to each player when no number is given: 3 on city20 without a scenario,
    otherwise 0 (classic7 has too few properties; a scenario sets its own start)."""
    return 3 if board == "city20" and scenario in (None, "none") else 0


def deal_properties(game, per_player):
    """Deal `per_player` random properties to every player, paid at list price. 0 does nothing."""
    if not per_player:
        return
    if per_player < 0:
        raise ValueError("The number of properties to deal must be 0 or more.")
    free = [t for t in game.board.tiles if isinstance(t, PropertyTile) and t.ownerId is None]
    if per_player * len(game.players) > len(free):
        raise ValueError(f"Cannot deal {per_player} properties to each of {len(game.players)} players: "
                         f"only {len(free)} are unowned.")
    drawn = random.sample(free, per_player * len(game.players))
    parts = []
    for i, player in enumerate(game.players):
        hand = sorted(drawn[i * per_player:(i + 1) * per_player], key=lambda t: t.index)
        for tile in hand:
            _hand_over(game, player, tile)
        parts.append(f"{player.playerName} got {', '.join(t.name for t in hand)}")
    game.logEvent(f"Opening deal: {'; '.join(parts)} (each paid the list price from starting cash).")
    game.emit("deal", hands={p.playerName: list(p.ownedProperties) for p in game.players})
    print(f"  -> OPENING DEAL: {'; '.join(parts)}.")
