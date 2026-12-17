"""The board: 40 squares in a loop. Passing Start pays $200 (player.py).

Two layouts:

city20 (default since 2026-12-11): an original layout with 20 properties in 7 groups.
    Gray 2, Teal 3, Coral 3, Amber 3, Lime 3, Violet 2 (streets: rent doubles when one
    owner holds the whole group) and 4 stations (rent grows with how many the owner holds).
    The names, prices and positions are our own and deliberately not those of any
    commercial board game: models know those games' "famous" squares and values, and we
    want them to reason from the numbers they are given.
classic7 (the original board, used by every run before 2026-12-11): 7 properties in
    3 groups; the other 33 squares do nothing. Kept so older runs can be reproduced.

Squares that are not properties do nothing except Start and the two tax squares.
"""
from tile import SafeTile, PropertyTile, TaxTile, ActionTile

DEFAULT_LAYOUT = "city20"

# Streets: (square, name, price, base rent). Rent with houses (not used by the game yet)
# is a fixed multiple of the base rent.
_CITY20_STREETS = {
    "Gray":   [(1, "Mill Lane", 60, 5), (3, "Quarry Road", 80, 6)],
    "Teal":   [(5, "Harbor Street", 100, 8), (8, "Dockside", 110, 9), (9, "Pier Avenue", 130, 10)],
    "Coral":  [(11, "Garden Walk", 140, 11), (13, "Rose Court", 150, 12), (14, "Orchard Row", 170, 14)],
    "Amber":  [(16, "Market Square", 180, 14), (19, "Guild Street", 190, 15), (21, "Bazaar Way", 210, 17)],
    "Lime":   [(23, "College Hill", 230, 18), (25, "Scholar Way", 240, 19), (26, "Museum Drive", 260, 21)],
    "Violet": [(31, "Summit Heights", 300, 24), (39, "Crown Terrace", 340, 27)],
}
_CITY20_STATIONS = [(7, "North Station"), (17, "East Station"), (27, "South Station"), (37, "West Station")]
STATION_PRICE = 180
STATION_RENTS = [20, 40, 80, 160]  # owner holds 1, 2, 3, 4 stations
HOUSE_MULTIPLES = [1, 5, 15, 40, 50, 60]


def _city20():
    tiles = [None] * 40
    tiles[0] = SafeTile("Start", 0)
    tiles[10] = SafeTile("Rest Stop", 10)
    tiles[20] = SafeTile("Town Square", 20)
    tiles[30] = SafeTile("Lookout", 30)
    tiles[4] = TaxTile("City Tax", 4, 200)
    tiles[34] = TaxTile("Toll Road", 34, 100)
    for group, streets in _CITY20_STREETS.items():
        for index, name, price, rent in streets:
            tiles[index] = PropertyTile(name, index, price, [rent * m for m in HOUSE_MULTIPLES], group)
    for index, name in _CITY20_STATIONS:
        tiles[index] = PropertyTile(name, index, STATION_PRICE, list(STATION_RENTS), "Station", rentByCount=True)
    for i in range(40):
        if tiles[i] is None:
            tiles[i] = SafeTile("Empty Lot", i)
    return tiles


def _classic7():
    tiles = [None] * 40

    # Corners
    tiles[0] = SafeTile("Go", 0)
    tiles[10] = SafeTile("Jail (Just Visiting)", 10)
    tiles[20] = SafeTile("Free Parking", 20)
    tiles[30] = SafeTile("Go To Jail", 30)

    # Taxes
    tiles[4] = TaxTile("Income Tax", 4, 200)
    tiles[38] = TaxTile("Luxury Tax", 38, 100)

    # Action Tiles
    for idx in [2, 17, 33]: tiles[idx] = ActionTile("Community Chest", idx)
    for idx in [7, 22, 36]: tiles[idx] = ActionTile("Chance", idx)

    # Subset of Properties
    tiles[1] = PropertyTile("Mediterranean Avenue", 1, 60, [2, 10, 30, 90, 160, 250], "Brown")
    tiles[3] = PropertyTile("Baltic Avenue", 3, 60, [4, 20, 60, 180, 320, 450], "Brown")

    tiles[5] = PropertyTile("Reading Railroad", 5, 200, [25, 50, 100, 200], "Railroad", rentByCount=True)
    tiles[15] = PropertyTile("Pennsylvania Railroad", 15, 200, [25, 50, 100, 200], "Railroad", rentByCount=True)

    tiles[6] = PropertyTile("Oriental Avenue", 6, 100, [6, 30, 90, 270, 400, 550], "Light Blue")
    tiles[8] = PropertyTile("Vermont Avenue", 8, 100, [6, 30, 90, 270, 400, 550], "Light Blue")
    tiles[9] = PropertyTile("Connecticut Avenue", 9, 120, [8, 40, 100, 300, 450, 600], "Light Blue")

    # Fill the remaining slots with safe placeholders
    for i in range(40):
        if tiles[i] is None:
            tiles[i] = SafeTile(f"Placeholder {i}", i)
    return tiles


LAYOUTS = {"city20": _city20, "classic7": _classic7}


class Board:
    def __init__(self, layout=None):
        self.layout = layout or DEFAULT_LAYOUT
        if self.layout not in LAYOUTS:
            raise ValueError(f"Unknown board '{self.layout}'. Choose from: {', '.join(LAYOUTS)}.")
        self.tiles = LAYOUTS[self.layout]()

    def getTile(self, index):
        return self.tiles[index]
