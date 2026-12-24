from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from audit_engine import parse_upload
from heavybid_adapter import PROFILE_HEAVYBID_STYLE_RESOURCE_EXPORT
from server import detected_mapping, mapping_page


class ServerProfileDetectionTests(unittest.TestCase):
    def fixture_session(self):
        path = ROOT / "samples" / "synthetic_heavybid_style_resource_export.csv"
        return {
            "filename": path.name,
            "sheets": parse_upload(path.name, path.read_bytes()),
            "created": time.monotonic(),
        }

    def test_detected_mapping_prefers_supported_profile(self):
        session = self.fixture_session()
        rows = next(iter(session["sheets"].values()))
        headers = [header for header in rows[0] if not header.startswith("__")]
        mapping, profile = detected_mapping(headers)
        self.assertEqual(profile, PROFILE_HEAVYBID_STYLE_RESOURCE_EXPORT)
        self.assertEqual(mapping["bid_item"], "Bid Item")
        self.assertEqual(mapping["activity"], "Activity Code")
        self.assertEqual(mapping["resource_type"], "Resource Type")
        self.assertEqual(mapping["resource_code"], "Resource Code")
        self.assertEqual(mapping["description"], "Resource Description")

    def test_generic_headers_do_not_claim_heavybid_style_profile(self):
        mapping, profile = detected_mapping(["Description", "Quantity", "Unit", "Rate"])
        self.assertIsNone(profile)
        self.assertEqual(mapping["description"], "Description")
        self.assertEqual(mapping["quantity"], "Quantity")
        self.assertEqual(mapping["unit"], "Unit")
        self.assertEqual(mapping["rate"], "Rate")

    def test_two_headers_for_one_field_leave_that_choice_to_the_reviewer(self):
        for header, field, names in (
            ("Bid Item,Activity,Resource Type,Description,Resource Description,Quantity,Unit,Rate", "description",
             "Description, Resource Description"),
            ("Bid Item,Bid Item No,Activity,Resource Type,Description,Quantity,Unit,Rate", "bid_item", "Bid Item, Bid Item No"),
            ("Bid Item,Activity,Resource Type,Description,Quantity,Quantity,Unit,Rate", "quantity",
             "Quantity (column 5), Quantity (column 6)"),
        ):
            with self.subTest(field=field):
                values = ",".join("1" for _ in header.split(","))
                sheets = parse_upload("e.csv", f"{header}\n{values}\n".encode())
                mapping, profile = detected_mapping([name for name in sheets["e"][0] if not name.startswith("__")])
                self.assertIsNone(profile)
                self.assertNotIn(field, mapping)
                others = {"bid_item", "activity", "resource_type", "description", "quantity", "unit", "rate"} - {field}
                self.assertLessEqual(others, set(mapping))
                body = mapping_page("t", {"sheets": sheets}).decode()
                self.assertIn(f"{field}: {names}", body)
                self.assertNotIn("profile recognized", body)
                self.assertIn("name='include__e' value='1'>", body)

    def test_repeated_columns_are_named_on_a_generic_sheet(self):
        sheets = parse_upload("e.csv", b"Description,Quantity,Unit,Rate,Amount,Amount\nDig,1,HR,10,10,12\n")
        body = mapping_page("t", {"sheets": sheets}).decode()
        self.assertIn("not preselected: Amount (column 5), Amount (column 6)", body)

    def test_mapping_page_discloses_preselection_and_manual_override(self):
        body = mapping_page("fixture-token", self.fixture_session())
        self.assertIn(b"Structured resource-export profile recognized", body)
        self.assertIn(b"Review or override every mapping before audit", body)
        self.assertIn(b"name='map__synthetic_heavybid_style_resource_export__bid_item'", body)
        self.assertIn(b"value='Bid Item' selected", body)
        self.assertIn(b"value='Activity Code' selected", body)
        self.assertIn(b"value='Resource Type' selected", body)
        self.assertIn(b"value='Resource Code' selected", body)


if __name__ == "__main__":
    unittest.main()
