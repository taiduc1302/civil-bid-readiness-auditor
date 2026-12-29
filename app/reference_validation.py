"""Deterministic validation against explicitly supplied reference/codebook rows.

This module never invents codes or repairs estimate values. It reports whether
exported Activity/Resource codes are found in a governed reference snapshot and
whether explicitly supplied units agree after conservative UOM normalization. The
unit of a row with a Resource Code belongs to that resource, so it is compared with
the Resource reference only; the unit of a row without one is the Activity's.
"""
from __future__ import annotations

import csv
import io
import re
from typing import Any, Iterable

from audit_engine import normalize_name, normalize_unit


REFERENCE_STATUSES = ("MATCH", "UNIT_MISMATCH", "NO_MATCH", "NOT_CHECKED")
MAX_REFERENCE_BYTES = 5 * 1024 * 1024
# Every MATCH for the code alone says so in these words; the results page counts them.
UNIT_NOT_COMPARED = "the unit was not compared because"
RESOURCE_ROW_MESSAGE = (
    f"Exact governed Activity code match; {UNIT_NOT_COMPARED} it belongs to the resource that this row names."
)
ACTIVITY_MISMATCH_MESSAGE = (
    "Source unit differs from the supplied Activity unit; no conversion was attempted. "
    "The audit has no Resource Code for this row, so its unit was taken as the Activity's."
)
# What people, databases and spreadsheets write where there is no code or unit (#REF!, Err:502).
_PLACEHOLDER = re.compile(r"\W*(n[/.]a|null)\W*|#\S+[!?]|err:\d+")


def refuse_repeated_columns(headers: Iterable[str], used: Iterable[str]) -> None:
    """Refuse a column that is read and occurs twice; the last one would win without a word."""
    names = [normalize_name(header) for header in headers]
    for column in used:
        if names.count(normalize_name(column)) > 1:
            raise ValueError(f"Reference CSV has more than one column named {column}. Keep the one that applies.")


def parse_reference_csv(data: bytes, code_field: str) -> list[dict[str, str]]:
    """Parse a small UTF-8 governed reference CSV with explicit code/unit columns."""
    if not data.strip():
        raise ValueError("Reference CSV is blank.")
    if len(data) > MAX_REFERENCE_BYTES:
        raise ValueError("Reference CSV exceeds the 5 MB local processing limit.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("Reference CSV must be UTF-8 encoded.") from exc
    try:
        reader = csv.DictReader(io.StringIO(text), strict=True)
        headers = [str(header or "").strip() for header in (reader.fieldnames or [])]
        # Rows must be read under the same trimmed names that are matched below.
        reader.fieldnames = headers
        normalized = {normalize_name(header): header for header in headers if header}
        code_key = normalize_name(code_field)
        required = {code_key, "unit"}
        missing = [name for name in required if name not in normalized]
        if missing:
            raise ValueError(f"Reference CSV is missing required columns: {', '.join(sorted(missing))}")
        refuse_repeated_columns(headers, (code_field, "unit", "description"))
        code_header = normalized[code_key]
        unit_header = normalized["unit"]
        description_header = normalized.get("description")
        rows = []
        for row in reader:
            rows.append({
                code_field: str(row.get(code_header, "") or "").strip(),
                "description": str(row.get(description_header, "") or "").strip() if description_header else "",
                "unit": str(row.get(unit_header, "") or "").strip(),
            })
    except csv.Error as exc:
        raise ValueError(f"Reference CSV could not be read: {exc}") from exc
    if not rows:
        raise ValueError("Reference CSV has a header but no reference rows.")
    return rows


def _text(value: Any) -> str:
    """Text of a cell; only None is missing, so the code 0 stays a code."""
    return "" if value is None else str(value).strip()


def _is_code(value: Any, reference_index: dict[str, dict[str, str]] | None = None) -> bool:
    """False for a blank, a placeholder, and signs without a letter or digit.

    Excel writes 0 for a link to an empty cell, so 0 is a code only if the supplied
    reference lists it.
    """
    text = normalize_name(_text(value))
    if re.fullmatch(r"0([.,]0+)?", text):
        return text in (reference_index or {})
    return any(char.isalnum() for char in text) and not _PLACEHOLDER.fullmatch(text.replace(" ", ""))


def build_reference_index(rows: Iterable[dict[str, Any]], code_field: str, unit_field: str = "unit") -> dict[str, dict[str, str]]:
    """Build a normalized exact-code index from an explicit reference snapshot."""
    index: dict[str, dict[str, str]] = {}
    for row in rows:
        raw_code = _text(row.get(code_field))
        if not raw_code:
            continue
        key = normalize_name(raw_code)
        if key in index:
            unit = normalize_unit(_text(row.get(unit_field)))
            # An activity stands under several items; only the unit is read from the list, so equal rows say the same.
            if code_field == "activity_code" and unit and unit == normalize_unit(index[key]["unit"]):
                continue
            rule = "Rows of one activity code need the same unit" if code_field == "activity_code" else "Keep one row for each code"
            raise ValueError(f"Duplicate reference code: {raw_code}. {rule}.")
        index[key] = {
            "code": raw_code,
            "description": str(row.get("description", "") or "").strip(),
            "unit": str(row.get(unit_field, "") or "").strip(),
        }
    if not index:
        raise ValueError(f"Reference contains no nonblank {code_field} values.")
    return index


def validate_code(code: Any, unit: Any, reference_index: dict[str, dict[str, str]]) -> dict[str, str]:
    """Validate one exported code against a governed exact-code reference."""
    raw_code = _text(code)
    raw_unit = _text(unit)
    if not _is_code(raw_code, reference_index):
        message = "No source code supplied; the entry is a placeholder or a spreadsheet error, not a code." if raw_code else "No source code supplied."
        return {"status": "NOT_CHECKED", "code": raw_code, "reference_code": "", "reference_unit": "", "message": message}

    reference = reference_index.get(normalize_name(raw_code))
    if reference is None:
        return {"status": "NO_MATCH", "code": raw_code, "reference_code": "", "reference_unit": "", "message": "Code is not present in the supplied governed reference."}

    ref_unit = reference.get("unit", "")
    if raw_unit and ref_unit and normalize_unit(raw_unit) != normalize_unit(ref_unit):
        return {
            "status": "UNIT_MISMATCH",
            "code": raw_code,
            "reference_code": reference["code"],
            "reference_unit": ref_unit,
            "message": "Source unit differs from the supplied reference unit; no conversion was attempted.",
        }

    message = "Exact governed reference match."
    if not ref_unit or not raw_unit:
        missing = "the reference" if not ref_unit else "the export row"
        message = f"Exact governed reference code match; {UNIT_NOT_COMPARED} {missing} has no unit."
    elif _PLACEHOLDER.fullmatch(normalize_unit(raw_unit).replace(" ", "")):
        message = f"Exact governed reference code match; {UNIT_NOT_COMPARED} both sides hold a placeholder."
    return {
        "status": "MATCH",
        "code": raw_code,
        "reference_code": reference["code"],
        "reference_unit": ref_unit,
        "message": message,
    }


def canonicalize_export_rows(
    sheets: dict[str, list[dict[str, str]]], mappings: dict[str, dict[str, str]]
) -> list[dict[str, str]]:
    """Create non-mutating canonical rows from the same explicit mappings used by the audit."""
    rows: list[dict[str, str]] = []
    for sheet, source_rows in sheets.items():
        mapping = mappings.get(sheet, {})
        for position, source in enumerate(source_rows, start=2):
            canonical = {field: source.get(column, "") for field, column in mapping.items() if column}
            canonical["__source_row"] = source.get("__source_row", str(position))
            canonical["__sheet"] = sheet
            rows.append(canonical)
    return rows


def validate_export_rows(
    rows: Iterable[dict[str, Any]],
    activity_reference: dict[str, dict[str, str]] | None = None,
    resource_reference: dict[str, dict[str, str]] | None = None,
) -> list[dict[str, Any]]:
    """Return row-linked validation records without mutating source rows."""
    results: list[dict[str, Any]] = []
    for position, row in enumerate(rows, start=1):
        source_row = int(row.get("__source_row", position))
        sheet = str(row.get("__sheet", ""))
        unit = row.get("unit", row.get("Unit", ""))
        if activity_reference is not None:
            activity_code = row.get("activity", row.get("Activity Code", ""))
            # In a resource row the unit (HR, EA, ...) is the resource's, not its
            # parent Activity's (BCY, M, ...): only the code is checked, and the
            # message says so. A type alone does not make a resource row: exports of
            # Activities have a Cost Type too, and their units must be compared.
            names_resource = any(_is_code(row.get(key), resource_reference) for key in ("resource_code", "Resource Code"))
            check = validate_code(activity_code, "" if names_resource else unit, activity_reference)
            if names_resource and check["status"] == "MATCH":
                check["message"] = RESOURCE_ROW_MESSAGE
            elif check["status"] == "UNIT_MISMATCH":
                check["message"] = ACTIVITY_MISMATCH_MESSAGE
            results.append({"sheet": sheet, "source_row": source_row, "reference_type": "activity", **check})
        if resource_reference is not None:
            resource_code = row.get("resource_code", row.get("Resource Code", ""))
            check = validate_code(resource_code, unit, resource_reference)
            results.append({"sheet": sheet, "source_row": source_row, "reference_type": "resource", **check})
    return results


def reference_results_csv(results: Iterable[dict[str, Any]]) -> bytes:
    """Export reference checks safely for spreadsheet review."""
    fields = ["sheet", "source_row", "reference_type", "status", "code", "reference_code", "reference_unit", "message"]

    def safe(value: Any) -> str:
        text = str(value)
        return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text

    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=fields)
    writer.writeheader()
    for item in results:
        writer.writerow({field: safe(item.get(field, "")) for field in fields})
    return out.getvalue().encode("utf-8")
