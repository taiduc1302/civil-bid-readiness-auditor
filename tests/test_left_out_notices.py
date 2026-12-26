"""The mapping page names what is not audited: sheets that are left out and rows with numbers above the header."""
from __future__ import annotations

import io
import sys
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from header_layouts import CURB, KNOWN, MAIN, ODD, PIPE, SIGN
from server_legacy import estimate_session, mapping_page
from test_header_choice import csv_bytes
from workbook_fixture import workbook

STYLES = """<styleSheet xmlns='http://schemas.openxmlformats.org/spreadsheetml/2006/main'>
<numFmts><numFmt numFmtId='164' formatCode='dd\\ mmm\\ yyyy'/><numFmt numFmtId='165' formatCode='[Red]0.00" days"'/><numFmt numFmtId='166' formatCode='[h]:mm'/></numFmts>
<cellXfs><xf numFmtId='0'/><xf numFmtId='14'/><xf numFmtId='164'/><xf numFmtId='165'/><xf numFmtId='166'/><xf numFmtId='4'/></cellXfs></styleSheet>"""


def styled(data: bytes, style: int, styles: str | None = STYLES) -> bytes:
    """The workbook with 46382 as a number cell of the given style wherever it stood as text."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(out, "w") as book:
        for name in source.namelist():
            text = source.read(name).decode()
            book.writestr(name, text.replace(" t='inlineStr'><is><t>46382</t></is>", f" s='{style}'><v>46382</v>"))
        if styles is not None:
            book.writestr("xl/styles.xml", styles)
    return out.getvalue()


class LeftOutNoticeTests(unittest.TestCase):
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

    def test_an_estimate_above_an_empty_table_is_named(self):
        page = self.page("e.xlsx", workbook({"Est": [ODD, PIPE, CURB, KNOWN], "Main": MAIN}))
        self.assertIn("Row 4 was taken for the column names, and no filled row stands below it", page)
        self.assertIn("are no estimate rows: Row 2: Pipe | 10 | m | 0; Row 3: Curb | 0 | m | 20.</div>", page)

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

    def test_a_date_above_the_header_is_no_number(self):
        noted = "Rows above the column names are not audited."
        issued = workbook({"e": [["Issued", "46382"], KNOWN, SIGN]})
        for style, is_date in ((0, False), (1, True), (2, True), (3, False), (4, True), (5, False)):
            with self.subTest(style=style):
                self.assertEqual(noted in self.page("e.xlsx", styled(issued, style)), not is_date)
        for label in ("Date", "Bid date:", "DATE"):  # without a date format, a day number after this word
            with self.subTest(label=label):
                self.assertNotIn(noted, self.page("e.csv", csv_bytes([[label, "", "46382"], KNOWN, SIGN])))
        for row in (["Date", "5"], ["Update", "46382"], ["Date", "46382", "7"]):
            with self.subTest(row=row):
                self.assertIn(noted, self.page("e.csv", csv_bytes([row, KNOWN, SIGN])))

    def test_unreadable_styles_and_date_formats_change_no_value(self):
        data = workbook({"e": [["Issued", "46382"], KNOWN, ["Pipe", "46382", "m", "3"]]})
        plain = estimate_session("e.xlsx", data)
        for styles in (STYLES, None, "", "<broken"):
            with self.subTest(styles=styles):
                session = estimate_session("e.xlsx", styled(data, 1, styles))
                self.assertEqual((session["sheets"], session["header_rows"]), (plain["sheets"], plain["header_rows"]))

    def test_an_unknown_header_is_named_with_its_row(self):
        page = self.page("e.csv", csv_bytes([[], ["Example Road Upgrade"], ODD, PIPE]))
        self.assertIn("so the first filled row, row 2, was taken for the column names: Example Road Upgrade.", page)
        self.assertNotIn("Check the column names", self.page("e.csv", csv_bytes([ODD[:1] + KNOWN[1:], PIPE])))


if __name__ == "__main__":
    unittest.main()
