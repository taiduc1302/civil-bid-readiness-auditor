"""Item totals, blank amounts and fewer findings for one cause; all data is invented."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from archived_review import build_archived_review_session
from audit_engine import audit, rows_to_read
from finding_review import default_dispositions
from review_delta import compare_review_packages
from review_delta_export import build_review_delta_export, verify_review_delta_export
from review_package import build_review_package
from test_content_delta import WORKBOOK_FIELDS, audited, compare, estimate, lines_of
from workbook_fixture import ITEMS as BOOK_ITEMS, LINES as BOOK_LINES, estimate_workbook

ITEM = ("Item", "Work", "Qty", "Unit", "Rate", "Amount")
LINE = ("Item", "Activity", "Code", "Description", "Qty", "Unit", "Rate", "Amount")
ITEM_MAP = {"bid_item": "Item", "description": "Work", "quantity": "Qty", "unit": "Unit", "rate": "Rate", "amount": "Amount"}
LINE_MAP = {**ITEM_MAP, "description": "Description", "activity": "Activity", "resource_code": "Code"}
ITEMS = ["100|Storm pipe|120|M|207|24840", "200|Curb|400|M|95|38000"]
LINES = [
    "100|A10|LAB1|Pipe crew|40|HR|300|12000", "100|A10|MAT1|Pipe|120|M|100|12000", "100|A10|TAX|Tax 7%|12000|$|0.07|840",
    "200|B10|LAB2|Curb crew|100|HR|280|28000", "200|B10|MAT2|Concrete|50|M3|200|10000",
]


def rows(columns, texts):
    return [dict(zip(columns, text.split("|"))) for text in texts]


def found(items=ITEMS, lines=LINES, *rules):
    """The findings of an item sheet audited together with its resource lines."""
    result = audit({"Items": rows(ITEM, items), "Lines": rows(LINE, lines)}, {"Items": ITEM_MAP, "Lines": LINE_MAP})
    return [item for item in result["findings"] if not rules or item["rule_id"] in rules]


def places(findings):
    return [(item["rule_id"], item["sheet"], item["row"]) for item in findings]


def one_sheet(*texts):
    return [item for item in audit({"Rows": rows(LINE, texts)}, {"Rows": LINE_MAP})["findings"] if item["rule_id"] in ("R018", "R019")]


class ItemTotalTests(unittest.TestCase):
    def test_a_total_that_equals_its_lines_gives_nothing(self):
        self.assertEqual(found(), [])

    def test_a_total_that_differs_from_its_lines_is_found(self):
        finding, = found([ITEMS[0], "200|Curb|400|M|96|38400"])
        self.assertEqual((finding["rule_id"], finding["severity"], finding["sheet"], finding["row"], finding["field"]), ("R019", "High", "Items", 3, "amount"))
        self.assertEqual(finding["evidence"], "item 200: total 38400; sum of its 2 lines 38000; difference 400")

    def test_a_deleted_line_is_found(self):
        self.assertEqual(places(found(ITEMS, LINES[:-1])), [("R019", "Items", 3)])

    def test_cents_lost_by_rounding_each_line_are_no_difference(self):
        lines = [f"100|A10|M{n}|Part {n}|1|M|1.004|1.00" for n in range(9)]
        self.assertEqual(found(["100|Parts|1|M|9.04|9.04"], lines, "R019"), [])
        self.assertEqual(len(found(["100|Parts|1|M|9.10|9.10"], lines, "R019")), 1)

    def test_a_blank_line_amount_counts_as_quantity_times_rate(self):
        lines = [*LINES[:-1], "200|B10|MAT2|Concrete|50|M3|200|"]
        self.assertEqual(places(found(ITEMS, lines)), [("R018", "Lines", 6)])

    def test_an_item_with_a_line_without_a_price_is_not_compared(self):
        lines = [*LINES[:-1], "200|B10|MAT2|Concrete|50|M3||"]
        self.assertEqual(places(found(ITEMS, lines)), [("R004", "Lines", 6)])

    def test_totals_above_their_lines_in_one_sheet(self):
        head = "100|||Storm pipe|120|M|207|24840"
        self.assertEqual(one_sheet(head, *LINES[:3]), [])
        self.assertEqual(places(one_sheet(head, *LINES[:2])), [("R019", "Rows", 2)])

    def test_activity_totals_are_not_counted_twice(self):
        rows_with_subtotals = ["100|||Storm pipe|120|M|207|24840", "100|A10||Lay pipe|120|M|207|24840", *LINES[:3]]
        self.assertEqual(one_sheet(*rows_with_subtotals), [])
        rows_with_subtotals[0] = "100|||Storm pipe|120|M|208|24960"
        self.assertEqual(places(one_sheet(*rows_with_subtotals)), [("R019", "Rows", 2)])

    def test_a_total_that_adds_activity_totals_to_their_own_lines_is_found(self):
        activity = "200|B10||Place curb|400|M|95|38000"
        doubled = "200|Curb|400|M|190|76000"
        finding, = found([ITEMS[0], doubled], [*LINES, activity])
        self.assertEqual((finding["rule_id"], finding["sheet"], finding["row"]), ("R019", "Items", 3))
        self.assertEqual(finding["evidence"], "item 200: total 76000; sum of its 2 lines 38000; difference 38000")
        self.assertEqual(places(one_sheet("200|||Curb|400|M|190|76000", activity, *LINES[3:])), [("R019", "Rows", 2)])
        self.assertEqual(found(ITEMS, [*LINES, activity]), [])
        # One activity may be split into rows that make up its total together.
        parts = ["200|B10||Curb labour|100|HR|280|28000", "200|B10||Curb material|50|M3|200|10000"]
        self.assertEqual(places(found([ITEMS[0], doubled], [*LINES, *parts], "R019")), [("R019", "Items", 3)])

    def test_a_row_of_an_activity_that_is_no_total_of_it_stays_a_line(self):
        permit = "200|B10||Permit|1|LS|500|500"
        self.assertEqual(found([ITEMS[0], "200|Curb|400|M|96.25|38500"], [*LINES, permit]), [])
        subtotal = "200|B20||Seeding|10|M2|50|500"
        self.assertEqual(found([ITEMS[0], "200|Curb|400|M|97.5|39000"], [*LINES, permit, subtotal, "200|B20|S1|Seed|10|M2|50|500"], "R019"), [])

    def test_one_line_without_an_activity_is_no_total(self):
        self.assertEqual(one_sheet(*LINES, "200|||Traffic control|1|LS|5000|5000", "300|C10|X|Seed|10|M2|5|50"), [])

    def test_two_rows_that_could_be_the_total_are_not_judged(self):
        self.assertEqual(found([*ITEMS, "200|Curb, extra|10|M|95|950"], LINES, "R019"), [])

    def test_an_item_that_heads_its_lines_as_well_is_compared(self):
        lines = ["100|||Storm pipe|120|M|300|36000", *LINES[:3], "200|||Curb||||", *LINES[3:]]
        self.assertEqual(places(found(["100|Storm pipe|120|M|300|36000", ITEMS[1]], lines, "R019")), [("R019", "Items", 2)])
        self.assertEqual(found(ITEMS, [lines[0].replace("300|36000", "207|24840"), *lines[1:]], "R019"), [])
        same_sheet = [*LINES[:3], "100|||Traffic control|1|LS|24840|24840"]
        self.assertEqual(one_sheet("100|||Storm pipe|120|M|207|24840", *same_sheet), [])

    def test_the_result_says_how_many_totals_were_compared(self):
        def checked(items, lines):
            totals = audit({"Items": rows(ITEM, items), "Lines": rows(LINE, lines)}, {"Items": ITEM_MAP, "Lines": LINE_MAP})["item_totals"]
            return totals["compared"], totals["items_with_lines"]

        self.assertEqual(checked(ITEMS, LINES), (2, 2))
        self.assertEqual(checked(ITEMS[:1], LINES), (1, 2))
        self.assertEqual(checked([*ITEMS, "200|Curb, extra|10|M|95|950"], LINES), (1, 2))
        self.assertEqual(checked(ITEMS, [*LINES[:-1], "200|B10|MAT2|Concrete|50|M3||"]), (1, 2))

    def test_totals_on_another_cost_basis_give_one_finding_that_names_them(self):
        items = [f"{n}|Work {n}|1|M|110|110" for n in range(1, 7)]
        lines = [f"{n}|A|C{n}|Part {n}|1|M|100|100" for n in range(1, 7)]
        finding, = found(items, lines)
        self.assertEqual((finding["rule_id"], finding["sheet"], finding["row"]), ("R019", "Items", 0))
        self.assertEqual(finding["evidence"], "6 of 6 item totals differ: 1, 2, 3, 4, 5, 6")
        items[3:] = [f"{n}|Work {n}|1|M|100|100" for n in range(4, 7)]
        self.assertEqual(places(found(items, lines)), [("R019", "Items", 2), ("R019", "Items", 3), ("R019", "Items", 4)])


class BlankAmountTests(unittest.TestCase):
    def test_a_blank_amount_is_found(self):
        finding, = found([ITEMS[0], "200|Curb|400|M|95|"])
        self.assertEqual((finding["rule_id"], finding["severity"], finding["sheet"], finding["row"]), ("R018", "High", "Items", 3))
        self.assertEqual(finding["evidence"], "400 × 95 = 38000; amount blank")

    def test_a_blank_total_without_a_rate_is_found_too(self):
        self.assertEqual(places(found([ITEMS[0], "200|Curb|400|M||"])), [("R004", "Items", 3), ("R018", "Items", 3)])

    def test_headings_without_any_total_are_no_blank_totals(self):
        self.assertEqual(found(["100|Storm pipe||||", "200|Curb||||"], LINES, "R018"), [])

    def test_a_column_that_is_blank_from_top_to_bottom_gives_one_finding(self):
        finding, = one_sheet(*(line.rpartition("|")[0] + "|" for line in LINES))
        self.assertEqual((finding["rule_id"], finding["row"], finding["evidence"]), ("R018", 0, "5 rows with a quantity and a rate, none with an amount"))

    def test_no_amount_column_and_no_price_give_no_blank_amount(self):
        self.assertEqual(audit({"Rows": rows(LINE[:-1], LINES)}, {"Rows": {**LINE_MAP, "amount": ""}})["findings"], [])
        self.assertEqual(one_sheet(*LINES, "300|C10|X|Seed|0|M2|5|", "300|C10|Y|Sod|10|M2||"), [])


class NoiseTests(unittest.TestCase):
    def outliers(self, *lines):
        return [item for item in audit({"Rows": rows(LINE, lines)}, {"Rows": LINE_MAP})["findings"] if item["rule_id"] == "R015"]

    EACH = [f"1|A|C{n}|Thing {n}|1|EA|{rate}|{rate}" for n, rate in enumerate((90, 100, 110, 120, 5000, 9000, 2))]

    def test_unlike_things_counted_as_each_give_one_finding_that_names_every_row(self):
        finding, = self.outliers(*self.EACH)
        self.assertEqual((finding["severity"], finding["row"]), ("Medium", 6))
        self.assertEqual(finding["evidence"], "rates 5000, 9000, 2; peer median 110; unit ea at [('Rows', 6), ('Rows', 7), ('Rows', 8)]")

    def test_a_wrong_price_of_a_thing_that_is_priced_elsewhere_stands_alone(self):
        slip = self.outliers(*self.EACH, "2|B|C1|Thing 1|1|EA|10000|10000")
        self.assertEqual([item["row"] for item in slip], [6, 9])
        self.assertIn("rate 10000", slip[1]["evidence"])
        by_name = self.outliers(*self.EACH, "2|B||Thing 1|1|EA|10000|10000")
        self.assertEqual([item["row"] for item in by_name], [6, 9])

    def test_other_units_keep_a_finding_for_each_row(self):
        self.assertEqual([item["row"] for item in self.outliers(*(line.replace("|EA|", "|M|") for line in self.EACH))], [6, 7, 8])

    def test_lines_of_an_item_with_quantity_zero_are_named_at_the_item(self):
        items = [ITEMS[0], "200|Curb|0|M|95|0"]
        lines = [*LINES[:3], "200|B10|LAB2|Curb crew|0|HR|280|0", "200|B10|MAT2|Concrete|0|M3|200|0"]
        finding, = found(items, lines)
        self.assertEqual((finding["rule_id"], finding["sheet"], finding["row"]), ("R003", "Items", 3))
        self.assertEqual(finding["evidence"], "0; so have the lines of this item at [('Lines', 5), ('Lines', 6)]")

    def test_a_zero_line_of_an_item_with_a_quantity_keeps_its_finding(self):
        lines = [*LINES[:4], "200|B10|MAT2|Concrete|0|M3|200|0"]
        self.assertEqual(places(found(ITEMS, lines)), [("R019", "Items", 3), ("R003", "Lines", 6)][::-1])

    def test_a_plus_sign_in_a_column_that_is_not_mapped(self):
        def notes(text, column="Notes"):
            row = {**rows(LINE, LINES[:1])[0], "Notes": "", column: text}
            return [item["field"] for item in audit({"Rows": [row]}, {"Rows": LINE_MAP})["findings"] if item["rule_id"] == "R013"]

        for text in ("+ night work", "+10% for rock", "+ 2 days", "+ rock (night) and 3 m", "+ M3 only", "+ haul, tipping", '+ 2 "large" valves'):
            self.assertEqual(notes(text), [], text)
            self.assertEqual(notes(text, "Description"), ["Description"], text)
        for text in ("+A1*2", "+SUM(A1:A2)", "+cmd|' /C calc'!A0", "=1+1", "@SUM(A1)", "+Sheet2!B4", "+5*B2", "+'Other sheet'!B4",
                     "+Table1[Amount]", "+Table1[Unit Cost] * 2", "+TaxRate*2", "+10*25", "+A:A", "+ 10 % * (3 + 4)", '+A1 & " per metre"'):
            self.assertEqual(notes(text), ["Notes"], text)


class ReviewMetricsTests(unittest.TestCase):
    def test_rows_that_one_finding_names_count_as_affected(self):
        lines = [*LINES[:3], *(f"200|B10|Z{n}|Idle crew {n}|0|HR|250|0" for n in range(13))]
        sheets = {"Bob's items": rows(ITEM, [ITEMS[0], "200|Curb|0|M|95|0"]), "Lines": rows(LINE, lines)}
        maps = {"Bob's items": ITEM_MAP, "Lines": LINE_MAP}
        result = audit(sheets, maps)
        metrics = result["review_metrics"]
        self.assertEqual((metrics["finding_count"], metrics["affected_rows"], metrics["priority_rows"]), (1, 14, 14))
        session = {"filename": "e.csv", "result": result, "dispositions": default_dispositions(result), "mappings": maps, "audit_sheets": sheets}
        archived = build_archived_review_session("e.zip", build_review_package(session)[0])["result"]["review_metrics"]
        self.assertEqual({name: archived[name] for name in ("affected_rows", "affected_row_percent", "priority_rows")},
                         {name: metrics[name] for name in ("affected_rows", "affected_row_percent", "priority_rows")})

    def test_rows_of_unlike_things_count_but_are_no_priority(self):
        metrics = audit({"Rows": rows(LINE, NoiseTests.EACH)}, {"Rows": LINE_MAP})["review_metrics"]
        self.assertEqual((metrics["finding_count"], metrics["affected_rows"], metrics["priority_rows"]), (1, 3, 0))

    def test_an_evidence_text_that_only_looks_like_a_list_of_rows_is_no_row(self):
        for text in ("x at [(1, 2)]", "x at [('A', 'b')]", "x at [(')]", "x at [('A', 2, 3), 5, (6)]", "x at [(__import__('os'), 2)]"):
            self.assertEqual(rows_to_read([{"sheet": "S", "row": 3, "rule_id": "R015", "evidence": text}]), {("S", 3)}, text)


class ComparisonTests(unittest.TestCase):
    PIPE = "100,A10,MAT1,Pipe,120,M,100,12000"
    CREW = "100,A10,LAB1,Pipe crew,40,HR,300,12000"

    def test_a_corrected_unit_is_a_change_of_the_same_line(self):
        result = compare(estimate(self.PIPE, self.CREW), estimate(self.CREW, "100,A10,MAT1,Pipe,120,EA,100,12000"))
        self.assertEqual(lines_of(result, "CHANGED"), [(2, 3, ["unit"])])
        self.assertEqual((result["line_counts"]["ADDED"], result["line_counts"]["REMOVED"]), (0, 0))

    def test_lines_that_only_the_unit_tells_apart_are_not_guessed(self):
        result = compare(estimate(self.PIPE), estimate(self.PIPE.replace(",M,", ",EA,"), self.PIPE.replace(",M,", ",LF,")))
        self.assertEqual((result["line_counts"]["ADDED"], result["line_counts"]["REMOVED"]), (2, 1))

    def test_rows_named_in_the_evidence_may_shift(self):
        lines = ["900,,,Bridge,0,LS,1,0", "900,Z,X,Deck,0,M3,1,0", *(f"1,A,C{n},Thing {n},1,EA,{rate},{rate}" for n, rate in enumerate((90, 100, 110, 120, 5000, 9000)))]
        result = compare(estimate(*lines), estimate(self.PIPE, *lines))
        self.assertEqual({item["rule_id"] for item in result["finding_changes"]}, {"R003", "R015"})
        self.assertEqual({item["change_type"] for item in result["finding_changes"]}, {"UNCHANGED"})


class WorkbookTests(unittest.TestCase):
    """The column names stand in row 4 below a title and are chosen by hand."""
    MAPS = {
        "Items": {"bid_item": "Item No.", "description": "Work", "quantity": "Qty", "unit": "UOM code", "rate": "Unit Cost", "amount": "Extended"},
        "Resource lines": WORKBOOK_FIELDS,
    }

    def book(self, items, lines=BOOK_LINES):
        return audited("estimate.xlsx", estimate_workbook(items, lines), self.MAPS, {"Items": 4, "Resource lines": 4})

    def test_totals_are_checked_with_chosen_header_rows_and_an_inserted_line_is_the_only_news(self):
        items = [[*BOOK_ITEMS[0][:4], "223.05", "26766"], [*BOOK_ITEMS[1][:4], "56", ""]]
        earlier = self.book(items)
        self.assertEqual(places(earlier["result"]["findings"]), [("R018", "Items", 6), ("R005", "Resource lines", 11)])
        later = self.book(items, [["100", "A05", "SUB1", "Traffic control", "1", "LS", "5000", "5000", "Subcontract"], *BOOK_LINES])
        result = compare(earlier, later)
        self.assertEqual(result["line_counts"], {"UNCHANGED": 9, "CHANGED": 0, "ADDED": 1, "REMOVED": 0})
        self.assertEqual([(item["change_type"], item["rule_id"]) for item in result["finding_changes"]],
                         [("UNCHANGED", "R018"), ("UNCHANGED", "R005"), ("ADDED", "R019")])

    def test_a_finding_of_a_whole_sheet_stays_with_its_sheet(self):
        blank_items = [[*item[:5], ""] for item in BOOK_ITEMS]
        blank_lines = [[*line[:7], "", line[8]] for line in BOOK_LINES]
        earlier, later = self.book(blank_items, blank_lines), self.book(BOOK_ITEMS, blank_lines)
        changes = [
            (item["change_type"], (item["before"] or item["after"])["sheet"]) for item in compare(earlier, later)["finding_changes"]
            if item["rule_id"] == "R018"
        ]
        self.assertEqual(sorted(changes), [("REMOVED", "Items"), ("UNCHANGED", "Resource lines")])

    def test_a_finding_of_a_whole_sheet_follows_a_renamed_sheet(self):
        blank = [line.rpartition(",")[0] + "," for line in (ComparisonTests.PIPE, ComparisonTests.CREW)]
        change, = compare(estimate(*blank), estimate(*blank, name="estimate_v2.csv"))["finding_changes"]
        self.assertEqual((change["change_type"], change["rule_id"], change["cause"]), ("UNCHANGED", "R018", "whole file"))

    def test_findings_of_a_whole_sheet_pass_the_evidence_bundle(self):
        blank = [[*item[:5], ""] for item in BOOK_ITEMS]
        packages = [build_review_package(self.book(items))[0] for items in (blank, BOOK_ITEMS)]
        self.assertIn(("R018", "Items", 0), places(self.book(blank)["result"]["findings"]))
        comparison = compare_review_packages("a.zip", packages[0], "b.zip", packages[1])
        self.assertTrue(verify_review_delta_export(build_review_delta_export(comparison)[0])["valid"])


if __name__ == "__main__":
    unittest.main()
