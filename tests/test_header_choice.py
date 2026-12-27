"""The header row, the columns and the ticked sheets follow one fixed rule; notices never change them."""
from __future__ import annotations

import csv
import io
import re
import sys
import unittest
import zipfile
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from audit_engine_legacy import OPTIONAL_FIELDS, REQUIRED_FIELDS, InputError, _fitting_columns, distinct_headers
from header_layouts import KNOWN, NAMED, PIPE, random_layouts
from server_legacy import _is_mapped, detected_mapping, estimate_session, mapping_page
from workbook_fixture import workbook

SEED, COUNT = 20261226, 1500


def frozen_header_index(sparse_rows: list[tuple[int, list[str]]]) -> int:
    """A copy of the rule. Two attempts to improve it lost rows in other layouts, so a change needs more than a new copy."""
    scored: list[tuple[int, int, int, int]] = []
    for index, (row_number, values) in enumerate(sparse_rows):
        if row_number > 20:
            break
        headers = [item.strip() for item in values]
        if not any(headers):
            continue
        mapped = _fitting_columns(headers)
        required_matches = sum(field in mapped for field in REQUIRED_FIELDS)
        optional_matches = sum(field in mapped for field in OPTIONAL_FIELDS)
        scored.append((required_matches, optional_matches, -index, index))
    if not scored:
        return 0
    best_required, _, _, best_index = max(scored)
    if best_required >= 3:
        return best_index
    return next((index for index, (_, values) in enumerate(sparse_rows) if any(item.strip() for item in values)), 0)


def frozen_sheet(sparse_rows: list[tuple[int, list[str]]]) -> tuple[int, list[str], list[tuple[str, ...]], bool] | None:
    """Header row, columns, rows with their row number, and the tick; None for a sheet without rows."""
    if not sparse_rows:
        return None
    index = frozen_header_index(sparse_rows)
    headers = distinct_headers(sparse_rows[index][1])
    rows = []
    for source_row, source in sparse_rows[index + 1:]:
        record = [source[i].strip() if i < len(source) else "" for i in range(len(headers)) if headers[i]]
        if any(record):
            rows.append((*record, str(source_row)))
    named = [header for header in headers if header]
    return (sparse_rows[index][0], named, rows, _is_mapped(named, detected_mapping(named)[0])) if rows else None


def shown(name: str, data: bytes) -> dict[str, tuple]:
    """What the mapping page works with and ticks; empty for a refused file."""
    try:
        session = estimate_session(name, data)
    except InputError:
        return {}
    page = mapping_page("t", session).decode()
    ticked = re.findall(r"name='include__([^']*)' value='1' checked>", page)
    return {
        sheet: (session["header_rows"][sheet], [column for column in rows[0] if column != "__source_row"], [tuple(row.values()) for row in rows], quote(sheet, safe="") in ticked)
        for sheet, rows in session["sheets"].items()
    }


def csv_bytes(rows: list[list[str]]) -> bytes:
    text = io.StringIO()
    csv.writer(text).writerows(rows)
    return text.getvalue().encode()


class HeaderChoiceTests(unittest.TestCase):
    def check(self, layout: dict[str, list[list[str]]]) -> None:
        filled = {sheet: [(n, row) for n, row in enumerate(rows, 1) if any(row)] for sheet, rows in layout.items()}
        self.assertEqual(shown("e.xlsx", workbook(layout)), {sheet: answer for sheet, rows in filled.items() if (answer := frozen_sheet(rows))})
        rows = next(iter(layout.values()))
        answer = frozen_sheet(list(enumerate(rows, 1)))
        self.assertEqual(shown("Est.csv", csv_bytes(rows)), {"Est": answer} if answer else {})

    def test_named_layouts(self):
        for name, layout in NAMED.items():
            with self.subTest(name):
                self.check(layout)

    def test_random_layouts(self):
        for number, layout in enumerate(random_layouts(SEED, COUNT)):
            with self.subTest(number=number, layout=layout):
                self.check(layout)

    def test_repeated_row_numbers_in_the_file_do_not_change_the_choice(self):
        # No spreadsheet program writes such a file, but it was read before.
        with zipfile.ZipFile(io.BytesIO(workbook({"e": [["Example"], KNOWN, PIPE]}))) as source:
            parts = {name: source.read(name).replace(b"<row r='2'>", b"<row r='1'>") for name in source.namelist()}
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as book:
            for name, part in parts.items():
                book.writestr(name, part)
        self.assertEqual(shown("e.xlsx", out.getvalue()), {"e": frozen_sheet([(1, ["Example"]), (1, KNOWN), (3, PIPE)])})

    def test_the_random_layouts_reach_every_branch_of_the_rule(self):
        kinds = {"below other rows": 0, "first filled row": 0, "left out": 0, "ticked": 0, "not ticked": 0}
        for layout in random_layouts(SEED, COUNT):
            for rows in layout.values():
                answer = frozen_sheet([(n, row) for n, row in enumerate(rows, 1) if any(row)])
                if answer is None:
                    kinds["left out"] += 1
                    continue
                first = next(n for n, row in enumerate(rows, 1) if any(cell.strip() for cell in row))
                kinds["below other rows" if answer[0] > first else "first filled row"] += 1
                kinds["ticked" if answer[3] else "not ticked"] += 1
        self.assertGreater(min(kinds.values()), 150, kinds)

    def test_a_small_table_above_the_estimate_does_not_untick_it(self):
        found = shown("e.xlsx", workbook(NAMED["rates above the estimate, second sheet"]))
        self.assertEqual({sheet: (row, ticked) for sheet, (row, _, _, ticked) in found.items()}, {"Est": (4, True), "Main": (1, True)})


if __name__ == "__main__":
    unittest.main()
