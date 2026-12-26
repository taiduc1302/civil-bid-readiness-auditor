from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from audit_engine import parse_upload
from heavybid_adapter import PROFILE_HEAVYBID_STYLE_RESOURCE_EXPORT
from server import detected_mapping, estimate_session, mapping_page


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

    def generic_sheet(self, header):
        sheets = parse_upload("e.csv", f"{header}\n{','.join('1' for _ in header.split(','))}\n".encode())
        mapping, _ = detected_mapping([name for name in sheets["e"][0] if not name.startswith("__")])
        return mapping, mapping_page("t", {"sheets": sheets}).decode()

    def test_a_field_that_several_columns_fit_is_not_filled_from_a_weaker_name(self):
        for header, field, names in (
            ("Item,Description,Description,Quantity,Unit,Rate", "description", "Description (column 2), Description (column 3)"),
            ("Bid Item,Description,Description,Quantity,Unit,Rate", "description", "Description (column 2), Description (column 3)"),
            ("Activity,Description,Resource Description,Quantity,Unit,Rate", "description", "Description, Resource Description"),
            ("Description,Rate,Rate,Price,Quantity,Unit", "rate", "Rate (column 2), Rate (column 3), Price"),
            ("Description,Quantity,Quantity,Qty,Unit,Rate", "quantity", "Quantity (column 2), Quantity (column 3), Qty"),
            ("Description,Quantity,Qty,Unit,Rate", "quantity", "Quantity, Qty"),
            ("Bid Item,Activity,Resource Type,Description,Quantity,Unit,Rate,Price", "rate", "Rate, Price"),
        ):
            with self.subTest(header=header):
                mapping, body = self.generic_sheet(header)
                self.assertNotIn(field, mapping)
                self.assertEqual({"description", "quantity", "unit", "rate"} - {field} - set(mapping), set())
                self.assertIn(f"{field}: {names}", body)
                self.assertIn("name='include__e' value='1'>", body)
                self.assertNotIn("profile recognized", body)

    def test_a_repeated_optional_column_is_not_replaced_by_a_weaker_name(self):
        mapping, body = self.generic_sheet("Description,Quantity,Unit,Rate,Amount,Amount,Total")
        self.assertNotIn("amount", mapping)
        self.assertIn("not preselected: Amount (column 5), Amount (column 6)", body)
        self.assertIn("name='include__e' value='1' checked>", body)

    def test_repeated_optional_columns_are_named_next_to_an_unclear_required_field(self):
        for repeated in ("Amount", "Resource Code"):
            with self.subTest(repeated=repeated):
                _, body = self.generic_sheet(
                    f"Bid Item,Activity,Resource Type,Description,Resource Description,Quantity,Unit,Rate,{repeated},{repeated}")
                self.assertIn("description: Description, Resource Description", body)
                self.assertIn(f"not preselected: {repeated} (column 9), {repeated} (column 10)", body)
        _, body = self.generic_sheet("Description,Quantity,Quantity,Unit,Rate")
        self.assertEqual(body.count("Your choice is needed"), 1)  # no column is named twice

    def test_an_item_number_is_not_taken_for_the_description(self):
        for name in ("Description", "Item Description", "Resource Description"):
            with self.subTest(name=name):
                mapping, body = self.generic_sheet(f"Item,{name},Quantity,Unit,Rate")
                self.assertEqual(mapping["description"], name)
                self.assertIn("name='include__e' value='1' checked>", body)

    def test_a_stand_in_for_the_description_is_pointed_out(self):
        remark = "No column is named Description"
        for name in ("Item", "Bid Item", "Scope"):
            with self.subTest(name=name):
                mapping, body = self.generic_sheet(f"{name},Work Description,Quantity,Unit,Rate")
                self.assertEqual(mapping["description"], name)
                self.assertIn(f"{remark}, so {name} was preselected for it.", body)
                self.assertIn("name='include__e' value='1' checked>", body)
        for header in ("Item,Description,Quantity,Unit,Rate", "Item,Description,Description,Quantity,Unit,Rate", "Work Description,Quantity,Unit,Rate"):
            with self.subTest(header=header):
                self.assertNotIn(remark, self.generic_sheet(header)[1])

    def test_an_uncertain_header_is_pointed_out_with_a_way_out(self):
        data = b"Example Road Upgrade\nDirect cost\n\nDescription,Qty,UOM code,Unit Cost\nCurb,10,M,20\n"
        body = mapping_page("t", estimate_session("e.csv", data)).decode()
        self.assertIn("name that this tool knows, so row 4, which looks most like a header, was taken: Description, Qty, UOM code, Unit Cost.", body)
        self.assertIn("choose the right one under", body)
        self.assertIn("A sheet without an estimate, such as a cover page, can stay out.", body)
        self.assertIn("<option value='UOM code'>", body)
        self.assertNotIn("Check the column names", mapping_page("t", {"sheets": parse_upload("e.csv", b"Work,Qty,Unit,Rate\nCurb,10,M,20\n")}).decode())

    def test_repeated_columns_are_named_on_a_generic_sheet(self):
        sheets = parse_upload("e.csv", b"Description,Quantity,Unit,Rate,Amount,Amount\nDig,1,HR,10,10,12\n")
        body = mapping_page("t", {"sheets": sheets}).decode()
        self.assertIn("not preselected: Amount (column 5), Amount (column 6)", body)

    def test_repeated_columns_that_no_open_field_needs_ask_for_nothing(self):
        for header in ("Description,Quantity,Unit,Rate,Notes,Notes", "Item,Item,Description,Quantity,Unit,Rate"):
            with self.subTest(header=header):
                _, body = self.generic_sheet(header)
                self.assertNotIn("Your choice is needed", body)
                self.assertIn("name='include__e' value='1' checked>", body)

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
