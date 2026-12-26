from __future__ import annotations

import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from archived_review import build_archived_review_session
from audit_engine import audit, parse_with_source_rows, rows_by_column
from content_delta import compare_by_content
from finding_review import default_dispositions
from reference_validation import build_reference_index, canonicalize_export_rows, parse_reference_csv, validate_export_rows
from review_package import build_review_package
from workbook_fixture import LINES, estimate_workbook

HEAD = "Bid Item No,Activity,Resource Code,Description,Quantity,Unit,Rate,Amount"
FIELDS = {
    "bid_item": "Bid Item No", "activity": "Activity", "resource_code": "Resource Code", "description": "Description",
    "quantity": "Quantity", "unit": "Unit", "rate": "Rate", "amount": "Amount",
}
WORKBOOK_FIELDS = {
    "bid_item": "Item", "activity": "Activity", "resource_code": "Res code", "resource_type": "Res type",
    "description": "Description", "quantity": "Quantity", "unit": "UOM code", "rate": "Unit Cost", "amount": "Total cost",
}


def audited(filename: str, data: bytes, mappings: dict[str, dict[str, str]], chosen_rows: dict[str, int] | None = None) -> dict:
    """A session as the audit route leaves it, with header rows chosen by hand if any are given."""
    _, source_rows, header_rows = parse_with_source_rows(filename, data)
    sheets = {sheet: rows for sheet, rows in rows_by_column(source_rows, {**header_rows, **(chosen_rows or {})}).items() if sheet in mappings}
    result = audit(sheets, mappings)
    return {"filename": filename, "result": result, "dispositions": default_dispositions(result), "mappings": mappings, "audit_sheets": sheets}


def estimate(*lines: str, name: str = "estimate.csv", head: str = HEAD, fields: dict[str, str] = FIELDS) -> dict:
    return audited(name, "\n".join((head, *lines)).encode(), {Path(name).stem: fields})


def compare(earlier: dict, later: dict) -> dict:
    """Export both sessions, read the packages back and compare what they hold."""
    return compare_by_content(*(build_archived_review_session(f"{n}.zip", build_review_package(s, with_lines=True)[0])
                                for n, s in (("earlier", earlier), ("later", later))))


def lines_of(result: dict, change_type: str) -> list[tuple]:
    """The rows of the changes of one kind: earlier row, later row, changed fields."""
    return [
        ((item["before"] or {}).get("row"), (item["after"] or {}).get("row"), item["fields_changed"])
        for item in result["line_changes"] if item["change_type"] == change_type
    ]


PIPE = "100,A10,MAT1,Pipe,120,M,100,12000"
CREW = "100,A10,LAB1,Pipe crew,40,HR,300,12000"
ZERO_QUANTITY = "200,B10,MAT3,Concrete,0,M3,250,0"
ZERO_RATE = "200,B10,MAT4,Rebar,500,KG,0,0"


class LineTests(unittest.TestCase):
    def counts(self, result, **expected):
        self.assertEqual(result["line_counts"], {"UNCHANGED": 0, "CHANGED": 0, "ADDED": 0, "REMOVED": 0, **expected})

    def test_a_line_put_in_first_moves_no_finding(self):
        result = compare(estimate(ZERO_QUANTITY, ZERO_RATE), estimate(PIPE, ZERO_QUANTITY, ZERO_RATE))
        self.counts(result, UNCHANGED=2, ADDED=1)
        self.assertEqual(result["moved_lines"], 0)
        self.assertEqual((result["finding_counts"]["ADDED"], result["finding_counts"]["REMOVED"], result["finding_counts"]["UNCHANGED"]), (0, 0, 2))

    def test_quantity_and_price_are_changes_of_the_same_line(self):
        result = compare(estimate(PIPE, CREW), estimate("100,A10,MAT1,Pipe,130,M,100,13000", "100,A10,LAB1,Pipe crew,40,HR,310,12400"))
        self.counts(result, CHANGED=2)
        self.assertEqual(lines_of(result, "CHANGED"), [(2, 2, ["quantity", "amount"]), (3, 3, ["rate", "amount"])])

    def test_the_same_number_written_differently_is_no_change(self):
        result = compare(
            estimate('100,A10,MAT1,Pipe,1000,M,0.3,300'),
            estimate('100,a10,mat1,"  PIPE ","1,000.00",metre,0.30000000000000004,$300.00'))
        self.counts(result, UNCHANGED=1)

    def test_another_unit_or_description_is_another_line(self):
        for other in ("100,A10,MAT1,Pipe,120,EA,100,12000", "100,A10,MAT1,Pipe 300 mm,120,M,100,12000"):
            with self.subTest(other=other):
                result = compare(estimate(PIPE, CREW), estimate(other, CREW))
                self.counts(result, UNCHANGED=1, ADDED=1, REMOVED=1)

    def test_swapped_rows_are_moved_and_not_news(self):
        result = compare(estimate(PIPE, ZERO_QUANTITY, CREW, ZERO_RATE), estimate(PIPE, CREW, ZERO_QUANTITY, ZERO_RATE))
        self.counts(result, UNCHANGED=4)
        self.assertEqual(result["moved_lines"], 1)
        self.assertEqual(result["finding_counts"]["UNCHANGED"], 2)

    def test_of_repeated_equal_lines_only_the_surplus_is_news(self):
        result = compare(estimate(PIPE, PIPE, PIPE, CREW), estimate(CREW, PIPE, PIPE))
        self.counts(result, UNCHANGED=3, REMOVED=1)
        findings = result["finding_counts"]
        # Each of the three repeats had its R008; the text still counts three places, so two changed.
        self.assertEqual((findings["REMOVED"], findings["EVIDENCE_CHANGED"], findings["ADDED"]), (1, 2, 0))

    def test_repeated_equal_lines_that_only_shift_keep_their_findings(self):
        result = compare(estimate(PIPE, PIPE), estimate(CREW, PIPE, PIPE))
        self.assertEqual(result["finding_counts"]["UNCHANGED"], 2)  # R008 names row numbers in its evidence
        self.assertEqual(sum(result["finding_counts"].values()), 2)

    def test_a_repeated_line_follows_the_line_above_it(self):
        def tax(base):
            return f"100,A10,TAX,Tax on the line above,{base},$,0.07,{base * 7 / 100}"

        def material(code, amount):
            return f"100,A10,{code},Material {code},{amount},EA,1,{amount}"

        earlier = estimate(material("M1", 2000), tax(2000), material("M2", 1500), tax(1500))
        later = estimate(material("M1", 2100), tax(2100), material("M3", 900), tax(900), material("M2", 1600), tax(1600))
        result = compare(earlier, later)
        self.counts(result, CHANGED=4, ADDED=2)
        self.assertEqual([(old, new) for old, new, _ in lines_of(result, "CHANGED")], [(2, 2), (3, 3), (4, 6), (5, 7)])
        self.assertEqual([new for _, new, _ in lines_of(result, "ADDED")], [4, 5])
        self.assertEqual(result["uncertain_lines"], 0)

    def test_repeated_lines_that_nothing_tells_apart_are_marked(self):
        def night(quantity):
            return f"100,A10,LAB9,Night work,{quantity},HR,300,{quantity * 300}"

        result = compare(estimate(night(1), night(2)), estimate(night(3), night(4), night(5)))
        self.counts(result, CHANGED=2, ADDED=1)
        changed = [item for item in result["line_changes"] if item["change_type"] == "CHANGED"]
        self.assertTrue(all(item["uncertain"] for item in changed))
        self.assertEqual(result["uncertain_lines"], 2)

    def test_a_field_that_only_one_version_maps_is_named_and_not_compared(self):
        without_code = {field: column for field, column in FIELDS.items() if field not in ("resource_code", "amount")}
        result = compare(estimate(PIPE, CREW), estimate(PIPE, CREW, fields=without_code))
        self.counts(result, UNCHANGED=2)
        self.assertEqual(result["sheet_pairs"], [{"earlier": "estimate", "later": "estimate", "fields_not_compared": ["resource_code", "amount"]}])

    def test_a_renamed_file_or_sheet_is_paired_by_its_lines(self):
        result = compare(estimate(PIPE, CREW, name="rev_a.csv"), estimate(PIPE, CREW, ZERO_RATE, name="rev_b.csv"))
        self.counts(result, UNCHANGED=2, ADDED=1)
        self.assertEqual([(pair["earlier"], pair["later"]) for pair in result["sheet_pairs"]], [("rev_a", "rev_b")])

    def test_sheets_without_a_common_line_are_not_paired(self):
        result = compare(estimate(PIPE, name="roads.csv"), estimate(ZERO_RATE, name="sewer.csv"))
        self.counts(result, ADDED=1, REMOVED=1)
        self.assertEqual(result["sheet_pairs"], [])

    def test_the_made_up_workbook_with_title_rows(self):
        later = [list(line) for line in LINES]
        later.insert(0, ["100", "A05", "SUB1", "Traffic control", "1", "LS", "5000", "5000", "Subcontract"])
        later[2][4:8] = ["130", "M", "100", "13000"]  # more pipe
        later[3][4], later[3][7] = "13000", "910"  # and its tax line
        packages = [audited("estimate.xlsx", estimate_workbook(lines=lines), {"Resource lines": WORKBOOK_FIELDS}, {"Resource lines": 4}) for lines in (LINES, later)]
        result = compare(*packages)
        self.counts(result, UNCHANGED=5, CHANGED=2, ADDED=1)
        self.assertEqual(lines_of(result, "CHANGED"), [(6, 7, ["quantity", "amount"]), (7, 8, ["quantity", "amount"])])
        self.assertEqual(result["finding_counts"]["UNCHANGED"], 1)  # the zero rate, two rows apart
        self.assertEqual(result["finding_counts"]["ADDED"] + result["finding_counts"]["REMOVED"], 0)

    def test_mixed_changes_of_known_lines_are_all_found(self):
        """Random insertions, deletions, value changes and shuffles; the truth is known by the code."""
        chance = random.Random(20261226)
        for _ in range(150):
            base = {f"C{n}": chance.randint(1, 99) for n in range(chance.randint(1, 25))}
            gone = {code for code in base if chance.random() < 0.2}
            after = {code: value for code, value in base.items() if code not in gone}
            changed = {code for code in after if chance.random() < 0.2}
            after.update({code: after[code] + 100 for code in changed})
            new = {f"N{n}": 5 for n in range(chance.randint(0, 5))}
            order = list({**after, **new}.items())
            chance.shuffle(order)
            if not order:
                continue

            def rows(items):
                return [f"1,A,{code},Work {code},{value},M,2,{value * 2}" for code, value in items]

            result = compare(estimate(*rows(base.items())), estimate(*rows(order)))
            self.counts(result, UNCHANGED=len(after) - len(changed), CHANGED=len(changed), ADDED=len(new), REMOVED=len(gone))
            for item in result["line_changes"]:
                if item["change_type"] == "CHANGED":
                    self.assertEqual(item["before"]["resource_code"], item["after"]["resource_code"])

    def test_counts_always_add_up_for_repeated_lines(self):
        chance = random.Random(7)
        for _ in range(150):
            sides = [[f"1,A,,Work {chance.randint(1, 3)},{chance.randint(1, 3)},M,2," for _ in range(chance.randint(1, 14))] for _ in range(2)]
            result = compare(*(estimate(*side) for side in sides))
            counts = result["line_counts"]
            self.assertEqual(counts["UNCHANGED"] + counts["CHANGED"] + counts["REMOVED"], len(sides[0]))
            self.assertEqual(counts["UNCHANGED"] + counts["CHANGED"] + counts["ADDED"], len(sides[1]))
            self.assertEqual(counts["UNCHANGED"], sum(min(sides[0].count(line), sides[1].count(line)) for line in set(sides[0])))
            findings = result["finding_changes"]
            self.assertEqual(sum(item["before"] is not None for item in findings), len(estimate(*sides[0])["result"]["findings"]))
            self.assertEqual(sum(item["after"] is not None for item in findings), len(estimate(*sides[1])["result"]["findings"]))


class FindingTests(unittest.TestCase):
    def test_a_suppressed_finding_stays_with_its_line(self):
        earlier, later = estimate(ZERO_QUANTITY), estimate(PIPE, ZERO_QUANTITY)
        earlier["dispositions"][1] = {"status": "Suppressed", "reason": "Placeholder"}
        change, = [item for item in compare(earlier, later)["finding_changes"]]
        self.assertEqual((change["change_type"], change["rule_id"], change["before"]["row"], change["after"]["row"]), ("REVIEW_CHANGED", "R003", 2, 3))
        self.assertEqual((change["before_review"]["status"], change["after_review"]["status"]), ("Suppressed", "Open"))

    def test_a_new_finding_says_whether_its_line_is_new(self):
        result = compare(estimate(PIPE, CREW), estimate("100,A10,MAT1,Pipe,120,M,0,0", CREW, ZERO_RATE))
        self.assertEqual([(item["change_type"], item["after"]["row"], item["cause"]) for item in result["finding_changes"]],
                         [("ADDED", 2, "same line"), ("ADDED", 4, "line added")])

    def test_a_finding_of_the_whole_file_is_compared_too(self):
        head, fields = HEAD + ",Category", {**FIELDS, "category": "Category"}
        rows = [PIPE + ",Material", "100,A10,LAB1,Pipe crew,1,HR,300,300,Labour"]
        result = compare(estimate(*rows, head=head, fields=fields), estimate(rows[1], rows[0], head=head, fields=fields))
        self.assertEqual([(item["change_type"], item["rule_id"], item["cause"]) for item in result["finding_changes"]], [("UNCHANGED", "R014", "whole file")])

    def test_reference_checks_follow_their_line(self):
        reference = build_reference_index(parse_reference_csv(b"resource_code,unit\nMAT1,M\n", "resource_code"), "resource_code")

        def checked(*lines):
            session = estimate(*lines)
            session["reference_results"] = validate_export_rows(canonicalize_export_rows(session["audit_sheets"], session["mappings"]), None, reference)
            return session

        result = compare(checked(PIPE, CREW), checked(ZERO_RATE, PIPE, CREW))
        self.assertEqual(result["reference_counts"], {"UNCHANGED": 2, "CHANGED": 0, "ADDED": 1, "REMOVED": 0})

    def test_nothing_is_judged(self):
        result = compare(estimate(PIPE), estimate(CREW))
        for flag in ("session_created", "re_audit_performed", "correctness_inferred", "readiness_inferred", "heavybid_import_validated"):
            self.assertIs(result[flag], False)


if __name__ == "__main__":
    unittest.main()
