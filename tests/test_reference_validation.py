from __future__ import annotations

import csv
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from reference_validation import (
    build_reference_index,
    canonicalize_export_rows,
    parse_reference_csv,
    validate_code,
    validate_export_rows,
)


class GovernedReferenceValidationTests(unittest.TestCase):
    def read_csv(self, name: str):
        with (ROOT / "samples" / name).open("r", encoding="utf-8", newline="") as handle:
            return list(csv.DictReader(handle))

    def test_exact_resource_match_accepts_safe_uom_alias(self):
        rows = self.read_csv("synthetic_resource_reference.csv")
        index = build_reference_index(rows, "resource_code")
        result = validate_code("EQ-EXC20", "Hours", index)
        self.assertEqual(result["status"], "MATCH")
        self.assertEqual(result["reference_unit"], "HR")

    def test_unit_mismatch_is_reported_without_conversion(self):
        rows = self.read_csv("synthetic_resource_reference.csv")
        index = build_reference_index(rows, "resource_code")
        result = validate_code("M-COMMON", "LCY", index)
        self.assertEqual(result["status"], "UNIT_MISMATCH")
        self.assertIn("no conversion", result["message"])

    def test_unknown_code_fails_closed(self):
        rows = self.read_csv("synthetic_activity_reference.csv")
        index = build_reference_index(rows, "activity_code")
        result = validate_code("NOT-IN-REFERENCE", "M", index)
        self.assertEqual(result["status"], "NO_MATCH")

    def test_blank_code_is_not_checked(self):
        rows = self.read_csv("synthetic_resource_reference.csv")
        index = build_reference_index(rows, "resource_code")
        result = validate_code("", "HR", index)
        self.assertEqual(result["status"], "NOT_CHECKED")

    def test_duplicate_reference_codes_are_rejected(self):
        rows = [
            {"resource_code": "EQ-1", "description": "One", "unit": "HR"},
            {"resource_code": "eq-1", "description": "Duplicate", "unit": "HR"},
        ]
        with self.assertRaisesRegex(ValueError, "Duplicate reference code: eq-1. Keep one row for each code"):
            build_reference_index(rows, "resource_code")

    def test_a_repeated_activity_code_is_accepted_if_its_unit_is_the_same(self):
        data = b"item,activity_code,description,unit\n100,EXC,Excavate trench,M3\n200,exc,Excavate pond,cu m\n200,CURB,Curb,M\n"
        index = build_reference_index(parse_reference_csv(data, "activity_code"), "activity_code")
        self.assertEqual({code: entry["unit"] for code, entry in index.items()}, {"exc": "M3", "curb": "M"})
        self.assertEqual([validate_code("EXC", unit, index)["status"] for unit in ("m3", "BCY")], ["MATCH", "UNIT_MISMATCH"])

    def test_a_repeated_activity_code_with_another_or_no_unit_is_rejected(self):
        for first, second in (("MH", "HR"), ("BCY", "LCY"), ("M", ""), ("", "M"), ("", "")):
            with self.subTest(first=first, second=second), self.assertRaisesRegex(ValueError, "Duplicate reference code: lay. Rows of one activity code need the same unit"):
                build_reference_index([{"activity_code": "LAY", "unit": first}, {"activity_code": "lay", "unit": second}], "activity_code")

    def test_man_hours_and_hours_stay_different(self):
        index = build_reference_index([{"resource_code": "LAB", "unit": "MH"}], "resource_code")
        self.assertEqual([validate_code("LAB", unit, index)["status"] for unit in ("MH", "HR", "hours")], ["MATCH", "UNIT_MISMATCH", "UNIT_MISMATCH"])

    def test_empty_reference_index_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "no nonblank resource_code"):
            build_reference_index([{"resource_code": "", "unit": "HR"}], "resource_code")

    def test_row_linked_validation_does_not_mutate_source(self):
        rows = [{"__source_row": "42", "Activity Code": "STM300", "Resource Code": "M-PVC300", "Unit": "M"}]
        original = dict(rows[0])
        activity = build_reference_index(self.read_csv("synthetic_activity_reference.csv"), "activity_code")
        resource = build_reference_index(self.read_csv("synthetic_resource_reference.csv"), "resource_code")
        results = validate_export_rows(rows, activity_reference=activity, resource_reference=resource)
        self.assertEqual(rows[0], original)
        self.assertEqual({item["reference_type"] for item in results}, {"activity", "resource"})
        self.assertTrue(all(item["source_row"] == 42 for item in results))
        self.assertTrue(all(item["status"] == "MATCH" for item in results))

    def test_bcy_lcy_and_ton_tonne_remain_distinct(self):
        rows = [
            {"resource_code": "EARTH", "description": "Earth", "unit": "BCY"},
            {"resource_code": "MASS", "description": "Mass", "unit": "TON"},
        ]
        index = build_reference_index(rows, "resource_code")
        self.assertEqual(validate_code("EARTH", "LCY", index)["status"], "UNIT_MISMATCH")
        self.assertEqual(validate_code("MASS", "tonne", index)["status"], "UNIT_MISMATCH")

    def test_reference_csv_requires_explicit_code_and_unit_headers(self):
        good = b"resource_code,description,unit\nEQ-1,Excavator,HR\n"
        rows = parse_reference_csv(good, "resource_code")
        self.assertEqual(rows[0]["resource_code"], "EQ-1")
        with self.assertRaisesRegex(ValueError, "missing required columns"):
            parse_reference_csv(b"description,unit\nExcavator,HR\n", "resource_code")

    def test_reference_csv_accepts_spaces_around_header_names(self):
        rows = parse_reference_csv(b" activity_code , unit , description\nEXC,BCY,Common excavation\n", "activity_code")
        self.assertEqual(rows, [{"activity_code": "EXC", "description": "Common excavation", "unit": "BCY"}])
        self.assertIn("exc", build_reference_index(rows, "activity_code"))

    def test_reference_csv_with_two_columns_of_one_name_is_rejected(self):
        for header in ("resource_code,unit,unit ", "resource_code,unit,Unit", "resource_code, resource_code,unit",
                       "resource_code,description,unit,description "):
            with self.subTest(header=header):
                with self.assertRaisesRegex(ValueError, "more than one"):
                    parse_reference_csv((header + "\n" + "EQ-1,HR,EA,x\n").encode(), "resource_code")
        rows = parse_reference_csv(b"resource_code,unit,notes,notes \nEQ-1,HR,a,b\n", "resource_code")
        self.assertEqual(rows[0]["unit"], "HR")  # a column that is not read may repeat

    def test_reference_csv_with_an_open_quote_is_rejected(self):
        data = b'resource_code,unit\n"EQ-1,HR\nEQ-2,EA\n'
        with self.assertRaisesRegex(ValueError, "could not be read"):
            parse_reference_csv(data, "resource_code")

    def test_match_says_when_the_unit_could_not_be_compared(self):
        index = build_reference_index([{"resource_code": "EQ-1", "unit": ""}, {"resource_code": "EQ-2", "unit": "HR"}], "resource_code")
        self.assertIn("unit was not compared because the reference has no unit", validate_code("EQ-1", "HR", index)["message"])
        self.assertIn("unit was not compared because the export row has no unit", validate_code("EQ-2", "", index)["message"])
        self.assertNotIn("not compared", validate_code("EQ-2", "HR", index)["message"])

    def test_the_same_placeholder_as_unit_on_both_sides_is_no_comparison(self):
        index = build_reference_index([{"resource_code": "EQ-1", "unit": "N/A"}, {"resource_code": "EQ-2", "unit": "%"}], "resource_code")
        check = validate_code("EQ-1", "n/a", index)
        self.assertEqual(check["status"], "MATCH")
        self.assertIn("unit was not compared because both sides hold a placeholder", check["message"])
        self.assertEqual(validate_code("EQ-1", "HR", index)["status"], "UNIT_MISMATCH")  # one side only stays loud
        self.assertEqual(validate_code("EQ-2", "%", index)["message"], "Exact governed reference match.")

    def test_numeric_zero_is_a_code_not_a_blank(self):
        index = build_reference_index([{"resource_code": 0, "unit": "EA"}], "resource_code")
        self.assertEqual(validate_code(0, "EA", index)["status"], "MATCH")
        self.assertEqual(validate_code(None, "EA", index)["status"], "NOT_CHECKED")

    def test_reference_csv_rejects_blank_and_header_only_files(self):
        with self.assertRaisesRegex(ValueError, "blank"):
            parse_reference_csv(b"", "activity_code")
        with self.assertRaisesRegex(ValueError, "no reference rows"):
            parse_reference_csv(b"activity_code,unit\n", "activity_code")

    def test_canonicalize_export_rows_uses_explicit_audit_mapping(self):
        sheets = {"Estimate": [{
            "Activity Code": "STM300", "Resource Code": "M-PVC300", "UOM": "M", "__source_row": "17"
        }]}
        mappings = {"Estimate": {"activity": "Activity Code", "resource_code": "Resource Code", "unit": "UOM"}}
        canonical = canonicalize_export_rows(sheets, mappings)
        self.assertEqual(canonical[0]["activity"], "STM300")
        self.assertEqual(canonical[0]["resource_code"], "M-PVC300")
        self.assertEqual(canonical[0]["unit"], "M")
        self.assertEqual(canonical[0]["__source_row"], "17")
        self.assertEqual(canonical[0]["__sheet"], "Estimate")

    def test_resource_row_unit_is_not_compared_with_the_activity_unit(self):
        activity = build_reference_index([{"activity_code": "EXC", "unit": "BCY"}], "activity_code")
        resource = build_reference_index([{"resource_code": "EQ-EXC20", "unit": "HR"}], "resource_code")
        row = {"activity": "EXC", "resource_code": "EQ-EXC20", "unit": "HR"}
        by_type = {item["reference_type"]: item for item in validate_export_rows([row], activity, resource)}
        self.assertEqual(by_type["activity"]["status"], "MATCH")
        self.assertEqual(by_type["activity"]["reference_unit"], "BCY")
        self.assertIn("unit was not compared", by_type["activity"]["message"])
        self.assertEqual(by_type["resource"]["status"], "MATCH")

        wrong_resource_unit = validate_export_rows([{**row, "unit": "EA"}], activity, resource)
        self.assertEqual([item["status"] for item in wrong_resource_unit], ["MATCH", "UNIT_MISMATCH"])
        unknown = validate_export_rows([{**row, "activity": "NOPE"}], activity, None)
        self.assertEqual(unknown[0]["status"], "NO_MATCH")

    def test_unit_of_a_row_without_a_resource_is_compared_with_the_activity_unit(self):
        activity = build_reference_index([{"activity_code": "EXC", "unit": "BCY"}], "activity_code")
        rows = {
            "no resource column in the export": {"activity": "EXC", "unit": "HR"},
            "resource columns, both blank in this row": {"activity": "EXC", "unit": "HR", "resource_code": "", "resource_type": " "},
            "a type alone names no resource": {"activity": "EXC", "unit": "HR", "resource_type": "Subcontract"},
            "source header names": {"Activity Code": "EXC", "Unit": "HR"},
        }
        for case, row in rows.items():
            with self.subTest(case=case):
                check = validate_export_rows([row], activity, None)[0]
                self.assertEqual((check["status"], check["reference_unit"]), ("UNIT_MISMATCH", "BCY"))
                # True as well when the row has a code in a column that was not mapped.
                self.assertIn("The audit has no Resource Code for this row", check["message"])
        same = validate_export_rows([{"activity": "EXC", "unit": "BCY"}], activity, None)[0]
        self.assertEqual((same["status"], same["message"]), ("MATCH", "Exact governed reference match."))
        blank = validate_export_rows([{"activity": "EXC", "unit": ""}], activity, None)[0]
        self.assertIn("not compared because the export row has no unit", blank["message"])

    def test_a_resource_code_marks_a_resource_row(self):
        activity = build_reference_index([{"activity_code": "EXC", "unit": "BCY"}], "activity_code")
        for field in ("resource_code", "Resource Code"):
            with self.subTest(field=field):
                check = validate_export_rows([{"activity": "EXC", "unit": "HR", field: "EQ-1"}], activity, None)[0]
                self.assertEqual(check["status"], "MATCH")
                self.assertIn("unit was not compared because it belongs to the resource", check["message"])

    def checks_of_a_resource_entry(self, entry):
        activity = build_reference_index([{"activity_code": "EXC", "unit": "BCY"}], "activity_code")
        resource = build_reference_index([{"resource_code": "EQ-1", "unit": "HR"}], "resource_code")
        return validate_export_rows([{"activity": "EXC", "unit": "HR", "resource_code": entry}], activity, resource)

    def test_a_placeholder_is_no_code_in_both_checks(self):
        for entry in (
            "N/A", "n / a", "#N/A", "-", "--", "?", "N.A.", "n.a", "(N/A)", "[N/A]", "NULL", "(null)",
            "#REF!", "#NAME?", "#VALUE!", "#DIV/0!", "#NULL!", "#NUM!", "Err:502",
            "0", "0.0", "0.00", "0,00", 0,  # Excel writes 0 for a link to an empty cell
        ):
            with self.subTest(entry=entry):
                of_activity, of_resource = self.checks_of_a_resource_entry(entry)
                self.assertEqual(of_activity["status"], "UNIT_MISMATCH")
                self.assertEqual((of_resource["status"], of_resource["code"]), ("NOT_CHECKED", str(entry)))
                self.assertIn("placeholder", of_resource["message"])
                as_activity = validate_code(entry, "HR", build_reference_index([{"activity_code": "EXC", "unit": "BCY"}], "activity_code"))
                self.assertEqual(as_activity["status"], "NOT_CHECKED")

    def test_an_entry_that_can_be_a_real_code_is_one(self):
        for entry in ("NA", "NONE", "TBD", "10", "000", "0-1", "#10", "N/A-1", "NULL-1", "ERR"):
            with self.subTest(entry=entry):
                self.assertEqual([item["status"] for item in self.checks_of_a_resource_entry(entry)], ["MATCH", "NO_MATCH"])

    def test_zero_is_a_code_where_the_supplied_reference_lists_it(self):
        activity = build_reference_index([{"activity_code": "EXC", "unit": "BCY"}], "activity_code")
        resource = build_reference_index([{"resource_code": "0", "unit": "HR"}], "resource_code")
        checks = validate_export_rows([{"activity": "EXC", "unit": "HR", "resource_code": "0"}], activity, resource)
        self.assertEqual([item["status"] for item in checks], ["MATCH", "MATCH"])
        self.assertIn("belongs to the resource", checks[0]["message"])

    def test_bundled_demo_has_no_activity_unit_mismatch(self):
        activity = build_reference_index(self.read_csv("synthetic_activity_reference.csv"), "activity_code")
        resource = build_reference_index(self.read_csv("synthetic_resource_reference.csv"), "resource_code")
        for sample in ("synthetic_heavybid_style_resource_export.csv", "synthetic_hierarchical_civil_estimate.csv"):
            with self.subTest(sample=sample):
                results = validate_export_rows(self.read_csv(sample), activity, resource)
                mismatched = [item["code"] for item in results if item["reference_type"] == "activity" and item["status"] == "UNIT_MISMATCH"]
                self.assertEqual(mismatched, [])


if __name__ == "__main__":
    unittest.main()
