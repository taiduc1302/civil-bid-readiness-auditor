"""Made-up sheet layouts for the choice of the header row: named ones and random ones from a fixed seed."""
from __future__ import annotations

import random

Layout = dict[str, list[list[str]]]

KNOWN = ["Description", "Quantity", "Unit", "Rate"]
FULL = [*KNOWN, "Amount"]
ODD = ["Work", "Est", "Measure", "Each price"]
YEAR = ["Work", "Est", "Measure", "2026"]
PIPE, CURB, SIGN = ["Pipe", "10", "m", "0"], ["Curb", "0", "m", "20"], ["Sign", "5", "ea", "200"]
TOTAL, SCOPE = ["Total", "see", "summary", "sheet"], ["Scope", "TBD", "LS", "by owner"]
RATES = [["Item", "Unit", "Rate"], ["Labour", "HR", "85"]]
MAIN = [KNOWN, ["Pipe", "10", "m", "30"]]

# Layouts in which one of the earlier attempts at a better choice lost rows, sheets or findings, and their neighbours.
NAMED: dict[str, Layout] = {
    "text total, second sheet": {"Est": [ODD, PIPE, CURB, TOTAL], "Main": MAIN},
    "text total": {"e": [ODD, PIPE, CURB, TOTAL]},
    "text line between": {"e": [ODD, PIPE, CURB, SCOPE, SIGN]},
    "year in the header": {"e": [YEAR, PIPE, ["Traffic", "TBD", "LS", "TBD"], SIGN]},
    "blank price": {"e": [ODD, ["Pipe", "10", "m", ""], ["Curb", "", "m", ""], SCOPE, SIGN]},
    "currency": {"e": [ODD, ["Pipe", "10", "m", "$1,200.00"], ["Curb", "5", "m", "€ 20"], SCOPE, SIGN]},
    "quantity with unit, four cells": {"e": [ODD, ["Pipe", "10 m", "m", "$30/m"], ["Curb", "5 m", "m", "CA$20"], SCOPE, SIGN]},
    "quantity with unit, three cells": {"e": [ODD, ["Pipe", "10 m", "", "$30/m"], ["Curb", "5 m", "", "CA$20"], SCOPE, SIGN]},
    "quantity with unit, text total": {"e": [ODD, ["Pipe", "10 m", "", "$30/m"], TOTAL]},
    "no price, no number": {"e": [ODD, ["Pipe", "TBD", "m", ""], ["Curb", "TBD", "m", ""], SCOPE, SIGN]},
    "negative in brackets": {"e": [ODD, ["Credit", "(10)", "m", "(30)"], SCOPE, SIGN]},
    "job number in the header": {"e": [["Work 1234", "Est", "Measure", "1234"], PIPE, SCOPE, SIGN]},
    "title, year in the header": {"e": [["Estimate"], YEAR, PIPE, SCOPE, SIGN]},
    "title and project data, odd header": {"e": [["Estimate"], ["Prepared by", "Me", "Status", "Draft"], ["Date", "2026-01-01"], ODD, PIPE, SCOPE, SIGN]},
    "job number, odd header": {"e": [["Estimate"], ["Prepared by", "Me", "Status", "Draft"], ["Job", "1234"], ODD, PIPE, SCOPE, SIGN]},
    "full row with a number, odd header": {"e": [["Job", "1234", "Rev", "2"], ODD, PIPE, SIGN]},
    "known header below an odd table": {"e": [ODD, PIPE, CURB, [], KNOWN, ["Sign", "5", "ea", "0"]]},
    "rates above the estimate": {"e": [*RATES, ["Truck", "HR", "120"], [], FULL, ["Pipe", "10", "m", "0", "0"], ["Curb", "5", "m", "20", "100"]]},
    "rates above the estimate, second sheet": {"Est": [*RATES, [], FULL, ["Pipe", "10", "m", "0", "0"]], "Main": MAIN},
    "summary above, columns shifted": {"e": [KNOWN, ["Summary", "1", "LS", "5000"], [], ["Item", *FULL], ["1", "Pipe", "10", "m", "30", "300"], ["2", "Curb", "5", "m", "20", "100"]]},
    "two known names, text between": {"e": [["Description", "Quantity", "Unit", "Price each"], ["Pipe", "TBD", "m", "TBD"], KNOWN, SIGN]},
    "job row, known header": {"e": [["Job No.", "1234", "Rev", "2"], KNOWN, SIGN]},
    "titles, known header": {"e": [["Example"], ["By", "Me", "Status", "Draft"], KNOWN, SIGN]},
    "date above, known header": {"e": [["Example"], ["Date", "46382"], KNOWN, SIGN]},
    "litres per second beside a lump sum": {"e": [KNOWN, ["Pump", "50", "L/s", "20"], ["Pump", "1", "LS", "20"]]},
    "litres per second, one outlier": {"e": [KNOWN, *([f"Pump {rate}", "1", "L/s", rate] for rate in ("10", "11", "12", "13", "900"))]},
    "lower header has the amount": {"e": [KNOWN, ["Allowance", "1", "LS", "5000"], FULL, ["Pipe", "10", "m", "30", "999"], ["Curb", "5", "m", "20", "100"]]},
    "titled rates above the estimate": {"Est": [["Rates used"], ["Item", "Unit", "Price"], ["Labour", "HR", "85"], ["Bid items"], FULL, ["Pipe", "10", "m", "30", "999"]], "Main": MAIN},
    "known header is the last row": {"e": [ODD, PIPE, CURB, KNOWN], "Main": MAIN},
}

TITLES = [
    ["Example Road Upgrade"], ["Prepared by", "Estimating", "Status", "Draft"], ["Job No.", "1234", "Rev", "2"], ["Date", "46382"],
    ["Date", "2026-01-01"], ["Estimate 2026", "Draft"], [], ["", "", "Example Town"], ["Description", "Status", "Unit", "Draft"], ["Total", "1200000"],
]
HEADERS = [
    KNOWN, FULL, FULL, ["Item", "Description", "Qty", "UOM", "Unit Price", "Total"], ["Item", "Unit", "Rate"], ["Item", "Unit", "Price"],
    ["Bid Item", "Activity", "Description", "Quantity", "Unit", "Rate", "Amount", "Category"], ["Scope", "Quantity", "Quantity", "Unit", "Rate"],
    ["Description", "Resource Description", "Quantity", "Unit", "Rate"], ["", "Qty", "Unit", "Price"], [" description ", "QUANTITY", "Unit", "Unit\nPrice"],
    ODD, YEAR, ["Work 1234", "Est", "Measure", "1234"], ["Description", "Qty", "UOM code", "Unit Cost", "Total"], ["Description", "Quantity", "Measure", "Each"],
]
VALUES = ["10", "0", "", "", "TBD", "10 m", "$30/m", "CA$20", "$1,200.00", "€ 20", "(10)", "12%", "-5", "0.07", "2026", "1 000", " ", "by owner"]
UNITS = ["m", "EA", "LS", "L/S", "HR", "", "$"]
WORK = ["Pipe", "Curb", "Sign", "Scope", "Total", "Labour", "", "100"]


def _table(rng: random.Random) -> list[list[str]]:
    header = rng.choice(HEADERS)
    rows = [header]
    for _ in range(rng.choice((0, 1, 1, 2, 3, 5))):
        if rng.random() < 0.7:
            rows.append([rng.choice(WORK), *(rng.choice(UNITS if "nit" in name else VALUES) for name in header[1:])])
        else:
            rows.append(rng.choice([TOTAL, SCOPE, ["100", "Earthworks"], [], header, KNOWN, ["", "", "", "", "", "", "", "", "Note"]]))
    return rows


def _sheet(rng: random.Random) -> list[list[str]]:
    rows = [rng.choice(TITLES) for _ in range(rng.choice((0, 0, 1, 2, 3)))]
    if rng.random() < 0.1:
        rows += [[f"Note {n}"] for n in range(rng.randrange(14, 24))]  # the header stands near the end of the search or below it
    for number in range(rng.choice((1, 1, 2))):
        rows += [[]] * (number * rng.randrange(3)) + _table(rng)
    return rows


def random_layouts(seed: int, count: int) -> list[Layout]:
    rng = random.Random(seed)
    layouts: list[Layout] = []
    for _ in range(count):
        layout = {"Est": _sheet(rng)}
        if rng.random() < 0.4:
            layout["Main"] = rng.choice((MAIN, [], [["Example"]], _sheet(rng)))
        layouts.append(layout)
    return layouts
