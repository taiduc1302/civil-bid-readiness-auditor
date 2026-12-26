"""The header row stands above the estimate rows, and nothing is left out without a word."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from audit_engine import InputError, audit, normalize_unit, parse_upload
from server_legacy import estimate_session, mapping_page
from workbook_fixture import workbook

ODD = ["Work", "Est", "Measure", "Each price"]
KNOWN = ["Description", "Quantity", "Unit", "Rate"]
PIPE, CURB, SIGN = ["Pipe", "10", "m", "0"], ["Curb", "0", "m", "20"], ["Sign", "5", "ea", "200"]
TOTAL = ["Total", "see", "summary", "sheet"]
SCOPE = ["Scope", "TBD", "LS", "by owner"]
MAIN = [KNOWN, ["Pipe", "10", "m", "30"]]


def csv_bytes(rows: list[list[str]]) -> bytes:
    return "\n".join(",".join(row) for row in rows).encode()


def header_and_rows(rows: list[list[str]]) -> tuple[list[str], list[int]]:
    """The column names and the source rows that are read, the same from CSV and XLSX."""
    answers = []
    for name, data in (("e.csv", csv_bytes(rows)), ("e.xlsx", workbook({"e": rows}))):
        records = parse_upload(name, data)["e"]
        answers.append(([column for column in records[0] if not column.startswith("__")], [int(record["__source_row"]) for record in records]))
    if answers[0] != answers[1]:
        raise AssertionError(f"CSV and XLSX differ: {answers}")
    return answers[0]


def findings(rows: list[list[str]]) -> list[tuple[str, int]]:
    header = next(row for row in rows if row[0] == "Work")
    mapping = dict(zip(("description", "quantity", "unit", "rate"), header))
    result = audit(parse_upload("e.csv", csv_bytes(rows)), {"e": mapping})
    return [(finding["rule_id"], finding["row"]) for finding in result["findings"]]


class HeaderAboveDataTests(unittest.TestCase):
    def test_a_total_line_of_text_does_not_drop_the_sheet(self):
        sheets = parse_upload("e.xlsx", workbook({"Est": [ODD, PIPE, CURB, TOTAL], "Main": MAIN}))
        self.assertEqual(list(sheets), ["Est", "Main"])
        self.assertEqual(sheets["Est"][0]["Each price"], "0")

    def test_a_total_line_of_text_does_not_refuse_the_csv_file(self):
        self.assertEqual(header_and_rows([ODD, PIPE, CURB, TOTAL]), (ODD, [2, 3, 4]))

    def test_a_line_of_text_between_the_estimate_rows_hides_none_of_them(self):
        rows = [ODD, PIPE, CURB, SCOPE, SIGN]
        self.assertEqual(header_and_rows(rows), (ODD, [2, 3, 4, 5]))
        self.assertEqual(findings(rows), [("R005", 2), ("R003", 3), ("R002", 4), ("R004", 4)])

    def test_a_year_among_the_column_names_hides_no_row(self):
        rows = [["Work", "Est", "Measure", "2026"], PIPE, ["Traffic", "TBD", "LS", "TBD"], SIGN]
        self.assertEqual(header_and_rows(rows), (rows[0], [2, 3, 4]))
        self.assertEqual(findings(rows), [("R005", 2), ("R002", 3), ("R004", 3)])

    def test_the_same_holds_below_title_rows(self):
        rows = [["Example Road Upgrade"], ["Prepared by", "Estimating"], ODD, PIPE, SCOPE, SIGN]
        self.assertEqual(header_and_rows(rows), (ODD, [4, 5, 6]))

    def test_an_estimate_row_with_empty_cells_ends_the_search_too(self):
        for first in (["Pipe", "10", "m", ""], ["Pipe", "10", "", ""], ["100", "Earthworks", "", ""]):
            with self.subTest(first=first):
                self.assertEqual(header_and_rows([ODD, first, SCOPE, SIGN]), (ODD, [2, 3, 4]))

    def test_an_estimate_without_numbers_keeps_its_last_row(self):
        self.assertEqual(header_and_rows([ODD, ["Pipe", "TBD", "m", "TBD"], TOTAL]), (ODD, [2, 3]))

    def test_a_second_table_does_not_hide_a_known_header(self):
        second = ["Description", "Quantity", "Unit", "Rate", "Amount"]
        self.assertEqual(header_and_rows([KNOWN, PIPE, CURB, second, SIGN])[1], [2, 3, 4, 5])

    def test_a_known_header_without_a_row_below_it_hides_no_estimate_row(self):
        self.assertEqual(header_and_rows([ODD, PIPE, CURB, KNOWN]), (ODD, [2, 3, 4]))

    def test_project_data_with_numbers_above_a_known_header_is_still_skipped(self):
        for above in ([["Job No.", "1234", "Rev", "2"]], [["Job No.", "Name", "Town", "Rev"], ["1234", "Example Road", "Sampleton", "0"]]):
            with self.subTest(above=above):
                self.assertEqual(header_and_rows([*above, KNOWN, PIPE])[0], KNOWN)


class NothingLeftOutInSilenceTests(unittest.TestCase):
    def page(self, name: str, data: bytes) -> str:
        return mapping_page("t", estimate_session(name, data)).decode()

    def test_sheets_that_are_left_out_are_named(self):
        page = self.page("e.xlsx", workbook({"Cover": [["Example <Road>"]], "Template": [["Example"], KNOWN], "Main": MAIN, "Empty 1": [], "Empty 2": [[""]]}))
        self.assertIn("<h2>Sheet: Cover</h2>", page)
        self.assertIn("Row 1 was taken for the column names, and no filled row stands below it in these columns: Example &lt;Road&gt;.", page)
        self.assertIn("Row 2 was taken for the column names, and no filled row stands below it in these columns: Description, Quantity, Unit, Rate.", page)
        self.assertIn("No text or number was found in these sheets, so they are left out: Empty 1, Empty 2.", page)
        self.assertEqual(page.count("This sheet is left out."), 2)
        self.assertNotIn("left out", self.page("e.xlsx", workbook({"Main": MAIN})))

    def test_rows_with_numbers_above_the_header_are_named(self):
        table = [ODD, PIPE, CURB, KNOWN, SIGN]  # two tables; the known names of the second one win
        for name, data in (("e.csv", csv_bytes(table)), ("e.xlsx", workbook({"e": table}))):
            with self.subTest(name=name):
                page = self.page(name, data)
                self.assertIn("Rows above the column names are not audited.", page)
                self.assertIn("are no estimate rows: Row 2: Pipe | 10 | m | 0; Row 3: Curb | 0 | m | 20.</div>", page)
        for quiet in ([["Example Road Upgrade"], ["Prepared by", "Estimating", "Status", "Draft"], KNOWN, SIGN], MAIN):
            self.assertNotIn("Rows above the column names", self.page("e.csv", csv_bytes(quiet)))

    def test_many_rows_above_the_header_are_all_named_by_number(self):
        page = self.page("e.csv", csv_bytes([*([f"Note <{n}>", str(n)] for n in range(1, 13)), KNOWN, SIGN]))
        self.assertIn("are no estimate rows: Row 1: Note &lt;1&gt; | 1; Row 2", page)
        self.assertIn("Row 5: Note &lt;5&gt; | 5; also rows 6, 7, 8, 9, 10, 11, 12.</div>", page)

    def test_full_rows_of_text_above_an_uncertain_header_are_named(self):
        rows = [["Work", "Est", "Measure", "Each"], ["Pipe", "TBD", "m", "TBD"], SCOPE, SIGN]
        page = self.page("e.csv", csv_bytes(rows))
        self.assertIn("are no estimate rows: Row 1: Work | Est | Measure | Each; Row 2: Pipe | TBD | m | TBD.</div>", page)
        self.assertIn("was taken: Scope, TBD, LS, by owner.", page)


class LumpSumSpellingTests(unittest.TestCase):
    def test_other_spellings_of_a_lump_sum_are_not_compared(self):
        for unit in ("LS", "L.S.", "LS.", "L/S", "LSUM", "lumpsum", "Lump", "Lump Sum", "lump-sum"):
            with self.subTest(unit=unit):
                self.assertEqual(normalize_unit(unit), "ls")
                rows = [KNOWN, *([f"Work {rate}", "1", unit, rate] for rate in ("1000", "4000", "6000", "8000", "120000"))]
                self.assertEqual(audit(parse_upload("e.csv", csv_bytes(rows)))["findings"], [])

    def test_two_spellings_of_a_lump_sum_are_one_unit(self):
        rows = [KNOWN, ["Survey", "1", "LS", "500"], ["Survey", "1", "L.S.", "500"]]
        self.assertEqual({finding["rule_id"] for finding in audit(parse_upload("e.csv", csv_bytes(rows)))["findings"]}, {"R008"})


if __name__ == "__main__":
    unittest.main()