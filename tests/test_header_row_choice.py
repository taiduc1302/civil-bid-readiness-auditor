from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from browser_form import SESSIONS, ServerTestCase, form_fields
from workbook_fixture import estimate_workbook, workbook

# No row names three required columns, so the first filled row is taken.
MISLEADING = [
    ["Item", "Revision", "Date", "Status"],
    ["Example Road Upgrade", "", "", "Draft"],
    ["Work", "How many", "Measure", "Each"],
    ["Curb", "10", "M", "20"],
    ["Sign", "0", "EA", "50"],
]
COLUMNS = {"description": "Work", "quantity": "How many", "unit": "Measure", "rate": "Each"}


class HeaderRowChoiceTests(ServerTestCase):
    def prepare(self, data: bytes, name: str = "estimate.xlsx"):
        status, page = self.upload("/prepare", {"estimate": (name, data)})
        self.assertEqual(status, 200)
        fields, options = form_fields(page)
        return page, fields, options

    def session(self, fields):
        return SESSIONS[fields["token"]]

    def test_headers_below_title_rows_are_chosen_by_hand(self):
        page, fields, options = self.prepare(estimate_workbook())
        self.assertEqual({value for name, value in fields.items() if name.startswith("header_row__")}, {"1"})
        self.assertIn("so the first filled row, row 1, was taken for the column names: Bid items.", page)
        self.assertEqual(options["header_row__Items"]["4"], "Row 4: Item No. | Work | Qty | UOM code | Unit Cost | Extended")
        _, page = self.submit("/header-row", {**fields, "header_row__Items": "4", "header_row__Resource%20lines": "4"})
        fields, options = form_fields(page)
        self.assertIn("Unit Cost", options["map__Items__rate"])
        fields = {name: value for name, value in fields.items() if not name.startswith("include__")}
        columns = {"description": "Description", "quantity": "Quantity", "unit": "UOM code", "rate": "Unit Cost"}
        fields["include__Resource%20lines"] = "1"
        for field, column in columns.items():
            fields[f"map__Resource%20lines__{field}"] = column
        self.assertEqual(self.submit("/audit", fields)[0], 200)
        self.assertIn(("R005", 11), [(f["rule_id"], f["row"]) for f in self.session(fields)["result"]["findings"]])

    def test_rows_with_numbers_above_a_chosen_header_are_named(self):
        rows = [["Job", "1234", "Rev", "2"], *MISLEADING[2:]]
        page, fields, _ = self.prepare(workbook({"Estimate": rows}))
        self.assertNotIn("Rows above the column names are not audited.", page)
        _, page = self.submit("/header-row", {**fields, "header_row__Estimate": "2"})
        self.assertIn("are no estimate rows: Row 1: Job | 1234 | Rev | 2.</div>", page)

    def test_a_person_chooses_the_header_row_and_audits(self):
        _, fields, options = self.prepare(workbook({"Estimate": MISLEADING}))
        self.assertEqual(fields["header_row__Estimate"], "1")
        self.assertNotIn("Work", options["map__Estimate__description"])

        status, page = self.submit("/header-row", {**fields, "header_row__Estimate": "3"})
        self.assertEqual(status, 200)
        fields, options = form_fields(page)
        self.assertEqual(fields["header_row__Estimate"], "3")
        self.assertIn("Work", options["map__Estimate__description"])
        self.assertIn("<td>Curb</td>", page)
        self.assertNotIn("Check the column names", page)  # a person has just chosen them

        fields.update({f"map__Estimate__{field}": column for field, column in COLUMNS.items()}, include__Estimate="1")
        status, page = self.submit("/audit", fields)
        self.assertEqual(status, 200)
        self.assertEqual([(f["rule_id"], f["row"]) for f in self.session(fields)["result"]["findings"]], [("R003", 5)])

    def test_the_other_sheets_keep_their_columns_and_ticks(self):
        known = [["Description", "Quantity", "Unit", "Rate", "Extra"], ["Pipe", "1", "M", "5", "7"]]
        _, fields, _ = self.prepare(workbook({"First": known, "Second": known, "Estimate": MISLEADING}))
        del fields["include__Second"]
        fields.update({"map__First__amount": "Extra", "header_row__Estimate": "3"})
        _, page = self.submit("/header-row", fields)
        after, _ = form_fields(page)
        self.assertEqual(after["map__First__amount"], "Extra")
        self.assertIn("include__First", after)
        self.assertNotIn("include__Second", after)
        self.assertNotIn("include__Estimate", after)  # its columns still have to be mapped

    def test_a_sheet_is_ticked_when_the_chosen_row_names_every_required_column(self):
        rows = [["Description", "Quantity", "Unit", "Rate"], ["Old table"], ["Work", "Qty", "UOM", "Price"], ["Curb", "10", "M", "20"]]
        _, fields, _ = self.prepare(workbook({"Estimate": rows, "Notes": [["Text"], ["More text"]]}))
        rows_before = self.session(fields)["sheets"]["Estimate"]
        self.assertEqual(len(rows_before), 3)
        fields.pop("include__Estimate")
        _, page = self.submit("/header-row", {**fields, "header_row__Estimate": "3"})
        after, _ = form_fields(page)
        self.assertNotIn("include__Estimate", after)  # "Work" is no known name for the description
        rows[2][0] = "Scope"
        _, fields, _ = self.prepare(workbook({"Estimate": rows, "Notes": [["Text"], ["More text"]]}))
        fields.pop("include__Estimate")
        _, page = self.submit("/header-row", {**fields, "header_row__Estimate": "3"})
        self.assertIn("include__Estimate", form_fields(page)[0])

    def test_an_audit_with_another_row_shows_the_new_columns_first(self):
        _, fields, _ = self.prepare(workbook({"Estimate": MISLEADING}))
        fields.update({"header_row__Estimate": "3", "include__Estimate": "1"})
        status, page = self.submit("/audit", fields)
        self.assertEqual(status, 400)
        self.assertIn("Nothing was audited yet. The column names now come from another row: sheet Estimate, row 3.", page)
        after, options = form_fields(page)
        self.assertEqual(after["header_row__Estimate"], "3")
        self.assertIn("How many", options["map__Estimate__quantity"])
        self.assertNotIn("result", self.session(fields))

    def test_a_page_from_before_the_change_is_not_audited_with_the_wrong_columns(self):
        _, old, _ = self.prepare(workbook({"Estimate": MISLEADING}))
        old.update({f"map__Estimate__{field}": "Item" for field in COLUMNS}, include__Estimate="1")
        self.submit("/header-row", {**old, "header_row__Estimate": "3"})
        status, page = self.submit("/audit", old)  # the browser's Back button
        self.assertEqual(status, 400)
        self.assertIn("sheet Estimate, row 1.", page)
        self.assertNotIn("result", self.session(old))

    def test_a_row_that_cannot_hold_column_names_is_refused_and_nothing_changes(self):
        _, fields, options = self.prepare(workbook({"Estimate": MISLEADING, "Other": MISLEADING}))
        self.assertEqual(list(options["header_row__Estimate"]), ["1", "2", "3", "4"])  # nothing stands below row 5
        for value in ("5", "99", "0", "-1", "x", "1.5"):
            with self.subTest(value=value):
                status, page = self.submit("/header-row", {**fields, "header_row__Other": "3", "header_row__Estimate": value})
                self.assertEqual(status, 400)
                self.assertIn("Choose a row from the list for sheet Estimate", page)
                self.assertEqual(self.session(fields)["header_rows"], {"Estimate": 1, "Other": 1})

    def test_a_row_whose_columns_are_empty_below_is_refused(self):
        rows = [MISLEADING[0], ["", "", "", "", "Printed"], *MISLEADING[1:]]
        _, fields, _ = self.prepare(workbook({"Estimate": rows}))
        self.assertEqual(fields["header_row__Estimate"], "1")
        status, page = self.submit("/header-row", {**fields, "header_row__Estimate": "2"})
        self.assertEqual(status, 400)
        self.assertIn("Row 2 of sheet Estimate names no column with a value below it. Choose another row.", page)
        self.assertEqual(self.session(fields)["header_rows"], {"Estimate": 1})
        self.assertIn("Estimate", self.session(fields)["sheets"])

    def test_the_page_says_so_when_no_row_has_known_names(self):
        page, fields, _ = self.prepare(workbook({"Estimate": [[], ["Example Road Upgrade"], ["Curb", "10", "M", "20"], ["Sign", "2", "EA", "50"]]}))
        self.assertEqual(fields["header_row__Estimate"], "2")
        self.assertIn("so the first filled row, row 2, was taken for the column names: Example Road Upgrade.", page)
        self.assertIn("choose the right one under &#x27;Row with the column names&#x27;", page)

    def test_a_chosen_row_with_too_few_names_is_pointed_out(self):
        _, fields, _ = self.prepare(workbook({"Estimate": MISLEADING}))
        _, page = self.submit("/header-row", {**fields, "header_row__Estimate": "2"})
        self.assertIn("Row 2 names 2 columns", page)
        self.assertIn("needs at least four", page)

    def test_a_row_below_the_automatic_search_can_be_chosen(self):
        rows = [[f"Note {n}"] for n in range(1, 30)] + [["Description", "Quantity", "Unit", "Rate"], ["Curb", "10", "M", "20"]]
        page, fields, options = self.prepare(workbook({"Estimate": rows}))
        self.assertIn("Check the column names.", page)
        self.assertEqual(options["header_row__Estimate"]["30"], "Row 30: Description | Quantity | Unit | Rate")
        _, page = self.submit("/header-row", {**fields, "header_row__Estimate": "30"})
        status, _ = self.submit("/audit", form_fields(page)[0])
        self.assertEqual(status, 200)
        self.assertEqual(self.session(fields)["result"]["rows_reviewed"], 1)

    def test_a_sheet_that_was_left_out_is_listed_with_a_choice(self):
        template = [["Example"], ["Description", "Quantity", "Unit", "Rate"]]
        known = [["Description", "Quantity", "Unit", "Rate"], ["Pipe", "1", "M", "5"]]
        page, fields, options = self.prepare(workbook({"Estimate": template, "Known": known, "Cover": [["Example"]], "Empty": []}))
        self.assertIn("Row 2 was taken for the column names, and no filled row stands below it in these columns: Description, Quantity, Unit, Rate. If another row holds the column names, choose it here.", page)
        self.assertEqual(list(options["header_row__Estimate"]), ["", "1"])
        self.assertNotIn("header_row__Cover", options)  # one single row: nothing to choose
        self.assertIn("in these columns: Example.</div>", page)
        self.assertIn("so they are left out: Empty.", page)
        _, page = self.submit("/header-row", {**fields, "header_row__Estimate": "1"})
        self.assertIn("Example", form_fields(page)[1]["map__Estimate__quantity"])

    def test_a_csv_file_has_the_same_choice(self):
        data = "\n".join(",".join(row) for row in MISLEADING).encode()
        _, fields, _ = self.prepare(data, "export.csv")
        _, page = self.submit("/header-row", {**fields, "header_row__export": "3"})
        fields, _ = form_fields(page)
        fields.update({f"map__export__{field}": column for field, column in COLUMNS.items()}, include__export="1")
        self.assertEqual(self.submit("/audit", fields)[0], 200)
        self.assertEqual([f["row"] for f in self.session(fields)["result"]["findings"]], [5])

    def test_samples_offer_the_choice_too(self):
        for path in ("/sample", "/sample-structured"):
            with self.subTest(path=path):
                _, page = self.submit(path, {})
                self.assertEqual({v for k, v in form_fields(page)[0].items() if k.startswith("header_row__")}, {"1"})

    def test_cell_text_in_the_list_is_escaped_and_cut(self):
        rows = [["<b>x</b>", "y" * 300], ["Description", "Quantity", "Unit", "Rate"], ["Curb", "1", "M", "2"]]
        page, _, options = self.prepare(workbook({"Estimate": rows}))
        self.assertNotIn("<b>x</b>", page)
        text = options["header_row__Estimate"]["1"]
        self.assertTrue(text.startswith("Row 1: <b>x</b> | yyy") and text.endswith("…"))
        self.assertLess(len(text), 140)

    def test_an_expired_session_and_an_archived_review_are_refused(self):
        self.assertEqual(self.submit("/header-row", {"token": "missing"})[0], 400)
        SESSIONS["archived"] = {"filename": "a.zip", "sheets": {}, "last_access": time.monotonic()}
        self.assertEqual(self.submit("/header-row", {"token": "archived"})[0], 400)


if __name__ == "__main__":
    unittest.main()
