from __future__ import annotations

import io
import json
import sys
import unittest
import warnings
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from audit_engine import audit, parse_upload
from finding_review import default_dispositions
from review_package import build_review_package, integrity_manifest, verify_review_package


class ReviewPackageIntegrityTests(unittest.TestCase):
    def package(self) -> bytes:
        sample = ROOT / "samples" / "synthetic_civil_estimate.csv"
        result = audit(parse_upload(sample.name, sample.read_bytes()))
        data, _ = build_review_package({
            "filename": sample.name,
            "result": result,
            "dispositions": default_dispositions(result),
            "mappings": {},
        })
        return data

    def members(self, data: bytes) -> dict[str, bytes]:
        with zipfile.ZipFile(io.BytesIO(data)) as book:
            return {name: book.read(name) for name in book.namelist()}

    def make_zip(
        self,
        members: dict[str, bytes],
        duplicate: tuple[str, bytes] | None = None,
        directory: str | None = None,
    ) -> bytes:
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as book:
            for name, payload in members.items():
                book.writestr(name, payload)
            if directory:
                info = zipfile.ZipInfo(directory.rstrip("/") + "/")
                info.external_attr = (0o40755 << 16) | 0x10
                book.writestr(info, b"")
            if duplicate:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", UserWarning)
                    book.writestr(duplicate[0], duplicate[1])
        return output.getvalue()

    def test_changed_member_fails_sha_verification(self):
        members = self.members(self.package())
        original = members["findings.csv"]
        self.assertGreater(len(original), 1)
        replacement = b"X" if original[:1] != b"X" else b"Y"
        members["findings.csv"] = replacement + original[1:]
        self.assertEqual(len(members["findings.csv"]), len(original))
        with self.assertRaisesRegex(ValueError, "SHA-256 does not match"):
            verify_review_package(self.make_zip(members))

    def test_missing_integrity_member_fails_closed(self):
        members = self.members(self.package())
        members.pop("integrity.json")
        with self.assertRaisesRegex(ValueError, "missing required members"):
            verify_review_package(self.make_zip(members))

    def test_unexpected_and_unsafe_members_fail_closed(self):
        members = self.members(self.package())
        members["extra.txt"] = b"not allowed"
        with self.assertRaisesRegex(ValueError, "unexpected members"):
            verify_review_package(self.make_zip(members))

        members = self.members(self.package())
        members["../outside.txt"] = b"unsafe"
        with self.assertRaisesRegex(ValueError, "unsafe member path"):
            verify_review_package(self.make_zip(members))

    def test_directory_entries_fail_closed_even_when_other_members_are_valid(self):
        members = self.members(self.package())
        with self.assertRaisesRegex(ValueError, "unsupported directory entries"):
            verify_review_package(self.make_zip(members, directory="ignored-folder"))

    def test_directory_marked_only_by_attributes_fails_closed(self):
        members = self.members(self.package())
        for attributes in (0o40755 << 16, 0x10):
            with self.subTest(attributes=attributes):
                output = io.BytesIO()
                with zipfile.ZipFile(output, "w") as book:
                    for name, data in members.items():
                        info = zipfile.ZipInfo(name)
                        info.external_attr = attributes if name == "manifest.json" else 0o644 << 16
                        book.writestr(info, data)
                with self.assertRaisesRegex(ValueError, "directory entries"):
                    verify_review_package(output.getvalue())

    def test_damaged_compressed_data_is_a_validation_error(self):
        package = bytearray(self.package())
        with zipfile.ZipFile(io.BytesIO(bytes(package))) as book:
            info = book.getinfo("findings.csv")
        start = info.header_offset + 30 + len(info.filename)
        package[start:start + 40] = b"\xff" * 40
        with self.assertRaisesRegex(ValueError, "could not be read safely"):
            verify_review_package(bytes(package))

    def test_versions_must_be_integers(self):
        for member, field in (("integrity.json", "integrity_version"), ("integrity.json", "package_version"), ("manifest.json", "package_version")):
            with self.subTest(member=member, field=field):
                members = self.members(self.package())
                changed = json.loads(members[member])
                changed[field] = True
                members[member] = json.dumps(changed).encode()
                if member != "integrity.json":
                    members.pop("integrity.json")
                    members["integrity.json"] = json.dumps(integrity_manifest(members)).encode()
                with self.assertRaisesRegex(ValueError, "unsupported|does not match the supported"):
                    verify_review_package(self.make_zip(members))

    def test_duplicate_member_names_fail_closed(self):
        members = self.members(self.package())
        with self.assertRaisesRegex(ValueError, "duplicate member names"):
            verify_review_package(
                self.make_zip(members, duplicate=("manifest.json", members["manifest.json"]))
            )

    def test_rehashed_unsupported_manifest_identity_still_fails(self):
        members = self.members(self.package())
        members.pop("integrity.json")
        manifest = json.loads(members["manifest.json"])
        manifest["package_format"] = "not-this-product"
        members["manifest.json"] = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
        members["integrity.json"] = (
            json.dumps(integrity_manifest(members), indent=2, sort_keys=True) + "\n"
        ).encode()
        with self.assertRaisesRegex(ValueError, "manifest identity is unsupported"):
            verify_review_package(self.make_zip(members))

    def test_invalid_integrity_hash_contract_fails_closed(self):
        members = self.members(self.package())
        integrity = json.loads(members["integrity.json"])
        integrity["members"]["findings.csv"]["sha256"] = "not-a-sha"
        members["integrity.json"] = (json.dumps(integrity, indent=2, sort_keys=True) + "\n").encode()
        with self.assertRaisesRegex(ValueError, "integrity SHA-256 is invalid"):
            verify_review_package(self.make_zip(members))

    def test_blank_and_non_zip_payloads_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "blank"):
            verify_review_package(b"")
        with self.assertRaisesRegex(ValueError, "readable ZIP"):
            verify_review_package(b"not-a-zip")


if __name__ == "__main__":
    unittest.main()