"""The audited estimate lines that a version 2 review package carries.

A line holds the mapped fields that say what it is and what it costs. The original
file is not included, and columns that were not mapped are not either.
"""
from __future__ import annotations

import csv
import io
from typing import Any

from csv_text import guard_csv_text, unguard_csv_text
from reference_validation import canonicalize_export_rows

IDENTITY_FIELDS = ("bid_item", "activity", "resource_type", "resource_code", "description", "unit")
VALUE_FIELDS = ("quantity", "rate", "amount")
LINE_FIELDS = IDENTITY_FIELDS + VALUE_FIELDS
LINE_COLUMNS = ("sheet", "row") + LINE_FIELDS
_REQUIRED = ("description", "unit", "quantity", "rate")


def has_estimate_lines(session: dict[str, Any]) -> bool:
    """True for an audit with its rows and for an archived review of a version 2 package."""
    return "estimate_lines" in session or "audit_sheets" in session


def session_lines(session: dict[str, Any]) -> list[dict[str, Any]]:
    """The audited lines in the order of the file."""
    if "estimate_lines" in session:
        return [dict(line) for line in session["estimate_lines"]]
    if "audit_sheets" not in session:
        raise ValueError("This review holds no estimate lines. Audit the estimate file again, or export the package without lines.")
    mappings = session.get("mappings", {})
    for sheet in session["audit_sheets"]:
        if any(not mappings.get(sheet, {}).get(field) for field in _REQUIRED):
            raise ValueError(f"The estimate lines of sheet {sheet} cannot be exported: its column mapping is not complete.")
    return [
        {"sheet": row["__sheet"], "row": int(row["__source_row"]), **{field: str(row.get(field, "") or "") for field in LINE_FIELDS}}
        for row in canonicalize_export_rows(session["audit_sheets"], mappings)
    ]


def lines_csv(lines: list[dict[str, Any]]) -> bytes:
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(LINE_COLUMNS)
    writer.writerows([guard_csv_text(line[column]) for column in LINE_COLUMNS] for line in lines)
    return out.getvalue().encode("utf-8")


def checked_lines(rows: list[dict[str, str]], manifest: dict[str, Any], evidence: list[tuple[str, str]]) -> list[dict[str, Any]]:
    """Read the rows of lines.csv and refuse what does not fit the rest of the package.

    ``evidence`` names the sheet and row of every finding and reference check.
    """
    def refuse(reason: str) -> ValueError:
        return ValueError(f"Verified review package lines.csv {reason}")

    mappings, sheets = manifest.get("mappings"), manifest.get("sheets_reviewed")
    if not isinstance(mappings, dict) or not isinstance(sheets, list):
        raise refuse("has no column mapping or sheet list in the manifest.")
    lines: list[dict[str, Any]] = []
    places: set[tuple[str, str]] = set()
    for row in rows:
        line: dict[str, Any] = {column: unguard_csv_text(row[column]) for column in LINE_COLUMNS}
        mapping = mappings.get(line["sheet"])
        if line["sheet"] not in sheets:
            raise refuse("names a sheet that was not reviewed.")
        if not isinstance(mapping, dict) or any(not mapping.get(field) for field in _REQUIRED):
            raise refuse(f"has lines of a sheet without a complete column mapping: {line['sheet']}")
        if any(line[field] and not mapping.get(field) for field in LINE_FIELDS):
            raise refuse("has a value in a field without a mapped column.")
        if not (line["row"].isascii() and line["row"].isdigit() and int(line["row"]) > 0):
            raise refuse("contains an invalid row number.")
        place = (line["sheet"], str(int(line["row"])))
        if place in places:
            raise refuse(f"names a row more than once: sheet {place[0]}, row {place[1]}.")
        places.add(place)
        line["row"] = int(line["row"])
        lines.append(line)
    if manifest.get("rows_reviewed") != len(lines):
        raise refuse("does not hold as many lines as rows_reviewed in the manifest says.")
    if missing := next((place for place in evidence if place not in places), None):
        raise refuse(f"does not fit: a finding or reference check names sheet {missing[0]}, row {missing[1]}, which is not in lines.csv.")
    return lines
