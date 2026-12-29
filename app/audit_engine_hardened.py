"""Compatibility layer that hardens CSV ingestion and rule-specific hierarchy context.

The consolidated audit implementation remains preserved in ``audit_engine_legacy``.
This module re-exports its public API, overrides CSV parsing with the same controlled
header-scan policy used by XLSX, and narrows duplicate/conflict grouping according
to each rule's semantic level.
"""
from __future__ import annotations

import csv
import io
import re
from collections import Counter, defaultdict
from decimal import Context, Decimal
from pathlib import Path
from typing import Any

import audit_engine_legacy as _legacy
from audit_engine_legacy import *  # noqa: F401,F403 - compatibility re-export


def read_csv_rows(data: bytes, name: str = "upload.csv") -> dict[str, SheetRows]:
    """Read the cell texts of a UTF-8 CSV file under the name that its sheet gets."""
    if not data.strip():
        raise InputError("The CSV file is blank. Export at least a header row and one estimate row.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise InputError("CSV exceeds the 25 MB local processing limit.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InputError("CSV must be UTF-8 encoded.") from exc

    try:
        sparse_rows = [(row_number, [str(value or "") for value in values]) for row_number, values in enumerate(csv.reader(io.StringIO(text)), start=1)]
    except csv.Error as exc:
        raise InputError(f"CSV could not be read: {exc}") from exc
    if not sparse_rows or not any(any(value.strip() for value in values) for _, values in sparse_rows):
        raise InputError("CSV has no header row.")
    return {Path(name).stem or "CSV": sparse_rows}


def parse_csv_bytes(data: bytes, name: str = "upload.csv") -> dict[str, list[dict[str, str]]]:
    """Parse UTF-8 CSV with the controlled early-row header detection of XLSX.

    Original physical row numbers are retained in ``__source_row``.
    """
    source_rows = read_csv_rows(data, name)
    return _with_estimate_rows(name, _legacy.rows_by_column(source_rows, _legacy.detect_header_rows(source_rows)))


def _with_estimate_rows(filename: str, sheets: dict[str, list[dict[str, str]]]) -> dict[str, list[dict[str, str]]]:
    if sheets:
        return sheets
    if Path(filename).suffix.casefold() == ".xlsx":
        raise InputError("XLSX has no readable sheet with a header and estimate rows.")
    raise InputError("CSV has a header but no estimate rows.")


def parse_with_source_rows(filename: str, data: bytes) -> tuple[dict[str, list[dict[str, str]]], dict[str, SheetRows], dict[str, int]]:
    """Parse an upload; also return its raw rows and header rows, so that another header row can be chosen."""
    source_rows = read_upload(filename, data)
    header_rows = _legacy.detect_header_rows(source_rows)
    return _with_estimate_rows(filename, _legacy.rows_by_column(source_rows, header_rows)), source_rows, header_rows


def parse_upload(filename: str, data: bytes) -> dict[str, list[dict[str, str]]]:
    return parse_with_source_rows(filename, data)[0]


def read_upload(filename: str, data: bytes) -> dict[str, SheetRows]:
    suffix = Path(filename).suffix.casefold()
    if suffix == ".csv":
        return read_csv_rows(data, filename)
    if suffix == ".xlsx":
        return _legacy.read_xlsx_rows(data)
    raise InputError("Supported file types are .csv and .xlsx. Legacy .xls, PDFs, images, and macros are unsupported.")


def _duplicate_context(values: dict[str, str]) -> tuple[str, str, str, str]:
    """Resource-level identity used by exact duplicate detection (R008)."""
    return tuple(_legacy.normalize_name(values.get(field)) for field in ("bid_item", "activity", "resource_type", "resource_code"))


# One row that was read: sheet, row number, all its columns, its mapped fields.
Row = tuple[str, int, dict[str, str], dict[str, str]]
_TWELVE_DIGITS = Context(prec=12)  # a spreadsheet stores 0.1 + 0.2 as 0.30000000000000004
MOST_TOTALS = 5  # from this many item totals on, a difference in most of them has one cause
# What a spreadsheet could calculate after a "+": a function, a cell, a program call or another sheet.
_CALCULATES = re.compile(r"\w\(|[-+*/^&(,<>=]\s*\$?[a-z]{1,3}\$?\d+\b|\||\S!\$?[a-z]", re.IGNORECASE)


def _looks_like_formula(text: str, mapped: bool) -> bool:
    """A note in a column that is not mapped may begin with a plus sign and mean "and"."""
    if not _legacy._safe_formula_text(text):
        return False
    return mapped or not text.lstrip().startswith("+") or _CALCULATES.search(text) is not None


def _items_with_lines(rows: list[Row]) -> list[tuple[str, Row, list[Row]]]:
    """Items with one row for the whole item and rows with an activity or a resource below it.

    Two rows without an activity leave open which one is the total. In a sheet where most
    items have no such row, it is a line whose activity is missing, and no total.
    """
    heads: dict[str, list[Row]] = defaultdict(list)
    lines: dict[str, list[Row]] = defaultdict(list)
    for row in rows:
        item, *rest = _duplicate_context(row[3])
        if item:
            (lines if any(rest) else heads)[item].append(row)
    single = {item: own[0] for item, own in heads.items() if len(own) == 1 and item in lines}
    items_of_sheet: dict[str, set[str]] = defaultdict(set)
    for item, own in lines.items():
        for row in own:
            items_of_sheet[row[0]].add(item)
    with_total = {
        sheet: sum(item in single and single[item][0] == sheet for item in items) * 2 > len(items)
        for sheet, items in items_of_sheet.items()
    }
    return [(item, head, lines[item]) for item, head in single.items() if with_total.get(head[0], True)]


def _line_amount(values: dict[str, str]) -> Decimal | None:
    """The amount of a line, or quantity times rate where the amount is blank."""
    if values.get("amount", "").strip():
        return _legacy.number(values["amount"])
    qty, rate = _legacy.number(values.get("quantity")), _legacy.number(values.get("rate"))
    return None if qty is None or rate is None else qty * rate


def _difference_from_lines(total: Decimal, lines: list[Row]) -> tuple[int, Decimal] | None:
    """Number and sum of the lines if the total is not their sum; a line without a price leaves it open.

    A row with an activity and no resource can be the total of its activity or one more
    line, so the item total may be the sum with or without such rows.
    """
    amounts = [(values, _line_amount(values)) for _, _, _, values in lines]
    if any(amount is None for _, amount in amounts):
        return None
    contexts = [_duplicate_context(values) for values, _ in amounts]
    with_resources = {activity for _, activity, *resource in contexts if any(resource)}
    below = [amount for (_, amount), (_, activity, *resource) in zip(amounts, contexts) if any(resource) or activity not in with_resources]
    sums = [(len(part), sum(part, Decimal("0"))) for part in ([amount for _, amount in amounts], below)]
    # Every line and the total may be rounded to a cent.
    if any(abs(total - value) <= Decimal("0.005") * (count + 1) for count, value in sums):
        return None
    return min(sums, key=lambda entry: abs(total - entry[1]))


def _conflict_context(values: dict[str, str]) -> tuple[str, str, str]:
    """Scope context used by R009/R010 without hiding conflicts behind Resource Code."""
    return tuple(_legacy.normalize_name(values.get(field)) for field in ("bid_item", "activity", "resource_type"))


def audit(sheets: dict[str, list[dict[str, str]]], mappings: dict[str, dict[str, str]] | None = None) -> dict[str, Any]:
    """Audit parsed records with rule-specific hierarchy grouping."""
    findings: list[Finding] = []
    finding_id = 0

    def add(severity: str, rule_id: str, sheet: str, row: int, field: str, message: str, evidence: Any, action: str) -> None:
        nonlocal finding_id
        finding_id += 1
        findings.append(Finding(finding_id, severity, rule_id, sheet, row, field, message, str(evidence), action))

    all_rows: list[tuple[str, int, dict[str, str], dict[str, str]]] = []
    missing_mappings: list[str] = []
    columns_of_sheet: dict[str, set[str]] = {}
    for sheet, rows in sheets.items():
        headers = [header for header in list(rows[0]) if not header.startswith("__")] if rows else []
        detected = column_map(headers)
        supplied = (mappings or {}).get(sheet, {})
        # An explicit blank means "not mapped" and must win over detection; only
        # fields that the caller left out altogether fall back to it.
        map_for_sheet = {field: column for field, column in {**detected, **supplied}.items() if column}
        missing = [field for field in REQUIRED_FIELDS if not map_for_sheet.get(field)]
        if missing:
            missing_mappings.append(f"{sheet}: {', '.join(missing)}")
            continue
        columns_of_sheet[sheet] = set(map_for_sheet.values())
        for index, original in enumerate(rows, start=2):
            source_row = int(original.get("__source_row", index))
            canonical = {field: original.get(column, "") for field, column in map_for_sheet.items()}
            all_rows.append((sheet, source_row, original, canonical))
    if missing_mappings:
        raise InputError("Required columns could not be mapped: " + "; ".join(missing_mappings))
    if not all_rows:
        raise InputError("No auditable rows were found after mapping columns.")

    description_groups: dict[tuple[str, tuple[str, str, str]], list[tuple[str, int, dict[str, str]]]] = defaultdict(list)
    duplicate_keys: dict[tuple[Any, ...], list[tuple[str, int]]] = defaultdict(list)
    category_amounts: Counter[str] = Counter()
    total_amount = Decimal("0")
    items = _items_with_lines(all_rows)
    zero_lines: dict[tuple[str, int], list[tuple[str, int]]] = {}
    for _, (sheet, row, _, values), lines in items:
        if _legacy.number(values.get("quantity")) == 0:
            zero_lines[(sheet, row)] = [line[:2] for line in lines if _legacy.number(line[3].get("quantity")) == 0]
    named_at_item = {place for places in zero_lines.values() for place in places}
    sheets_with_amounts = {sheet for sheet, _, _, values in all_rows if values.get("amount", "").strip()}
    item_totals = {(head[0], head[1]) for _, head, _ in items}
    sheets_with_totals = {head[0] for _, head, _ in items if head[3].get("amount", "").strip()}
    without_amount: Counter[str] = Counter()
    for sheet, row, original, values in all_rows:
        mapped_columns = columns_of_sheet[sheet]
        desc = values.get("description", "").strip()
        qty = _legacy.number(values.get("quantity"))
        rate = _legacy.number(values.get("rate"))
        amount = _legacy.number(values.get("amount"))
        unit = values.get("unit", "").strip()
        normalized_unit = _legacy.normalize_unit(unit)
        if not desc:
            add("Critical", "R001", sheet, row, "description", "Description is blank.", "", "Supply an item description and confirm scope with a reviewer.")
        if qty is None:
            add("High", "R002", sheet, row, "quantity", "Quantity is blank or nonnumeric.", values.get("quantity", ""), "Enter or verify the quantity.")
        elif qty == 0 and (sheet, row) not in named_at_item:
            below = zero_lines.get((sheet, row))
            evidence = f"{qty}; so have the lines of this item at {below}" if below else qty
            add("High", "R003", sheet, row, "quantity", "Quantity is zero.", evidence, "Confirm zero is intentional or correct it.")
        elif qty < 0:
            add("High", "R006", sheet, row, "quantity", "Quantity is negative.", qty, "Confirm credit/return treatment with a reviewer.")
        if not unit:
            add("Medium", "R007", sheet, row, "unit", "Unit is blank.", "", "Enter or verify the unit.")
        if rate is None:
            add("High", "R004", sheet, row, "rate", "Rate is blank or nonnumeric.", values.get("rate", ""), "Enter or verify the rate.")
        elif rate == 0:
            add("High", "R005", sheet, row, "rate", "Rate is zero.", rate, "Confirm zero rate is intentional or correct it.")
        elif rate < 0:
            add("High", "R006", sheet, row, "rate", "Rate is negative.", rate, "Confirm credit/return treatment with a reviewer.")
        if amount is not None:
            total_amount += amount
            if amount < 0:
                add("High", "R006", sheet, row, "amount", "Amount is negative.", amount, "Confirm credit/return treatment with a reviewer.")
            if qty is not None and rate is not None and abs((qty * rate) - amount) > Decimal("0.01"):
                add("High", "R011", sheet, row, "amount", "Amount does not equal quantity × rate within $0.01.", f"{qty} × {rate} = {qty * rate}; amount = {amount}", "Reconcile the extension or rounding policy.")
            category = _legacy.normalize_name(values.get("category"))
            if category and amount > 0:
                category_amounts[category] += amount
        elif "amount" in values and not values["amount"].strip():
            if qty and rate and sheet not in sheets_with_amounts:
                without_amount[sheet] += 1
            elif qty and rate:
                add("High", "R018", sheet, row, "amount", "Amount is blank.", f"{qty} × {rate} = {qty * rate}; amount blank", "Enter the amount; the sum of this column is too low without it.")
            elif (sheet, row) in item_totals and sheet in sheets_with_totals:
                add("High", "R018", sheet, row, "amount", "Amount is blank.", "item total blank; other items of this sheet have one", "Enter the amount; the sum of this column is too low without it.")
        for field, value in original.items():
            if field.startswith("__"):
                continue
            if _looks_like_formula(value, field in mapped_columns):
                add("Low", "R013", sheet, row, field, "Text starts with a formula-like character.", value, "Preserve as text and review before spreadsheet export.")
        if desc:
            duplicate_context = _duplicate_context(values)
            conflict_context = _conflict_context(values)
            description_groups[(_legacy.normalize_name(desc), conflict_context)].append((sheet, row, values))
            duplicate_keys[(_legacy.normalize_name(desc), duplicate_context, normalized_unit, str(qty), str(rate))].append((sheet, row))
        markup = _legacy.number(values.get("markup_pct"), percent=True)
        margin = _legacy.number(values.get("margin_pct"), percent=True)
        for optional_field, parsed in (("amount", amount), ("markup_pct", markup), ("margin_pct", margin)):
            raw = values.get(optional_field, "").strip()
            if raw and parsed is None:
                add("High", "R017", sheet, row, optional_field, "Optional numeric field is not a finite decimal.", raw, "Use a finite decimal value or leave the optional field blank.")
        if markup is not None and margin is not None:
            denominator = Decimal("1") + markup
            if denominator == 0:
                add("High", "R016", sheet, row, "markup_pct", "Markup of -100% has no defined margin conversion.", f"markup {markup}; margin {margin}", "Correct or clear the markup/margin values before review.")
            elif abs((markup / denominator) - margin) > Decimal("0.001"):
                add("High", "R012", sheet, row, "markup_pct/margin_pct", "Markup and margin values do not match the standard conversion.", f"markup {markup}; margin {margin}", "Verify labels and calculation with a reviewer.")

    for sheet, count in without_amount.items():
        add("High", "R018", sheet, 0, "amount", "The mapped Amount column has no amount at all.", f"{count} row{'s' if count > 1 else ''} with a quantity and a rate, none with an amount", "Map the column that holds the amounts, or save the workbook with its calculated values.")

    compared: Counter[str] = Counter()
    differing: dict[str, list[tuple[str, int, Decimal, int, Decimal]]] = defaultdict(list)
    for item, (sheet, row, _, values), lines in items:
        total = _legacy.number(values.get("amount"))
        if total is None:
            continue
        compared[sheet] += 1
        if difference := _difference_from_lines(total, lines):
            differing[sheet].append((item, row, total, *difference))
    for sheet, totals in differing.items():
        if compared[sheet] >= MOST_TOTALS and len(totals) * 2 > compared[sheet]:
            add("High", "R019", sheet, 0, "amount", "Most item totals of this sheet are not the sum of their lines.", f"{len(totals)} of {compared[sheet]} item totals differ: {', '.join(item for item, *_ in totals)}", "Check that both columns hold the same kind of price, for example cost and not cost with markup, and that no sheet of lines is missing or chosen twice.")
            continue
        for item, row, total, count, value in totals:
            total, value = _TWELVE_DIGITS.plus(total), _TWELVE_DIGITS.plus(value)
            add("High", "R019", sheet, row, "amount", "Item total is not the sum of its lines.", f"item {item}: total {total}; sum of its {count} line{'s' if count > 1 else ''} {value}; difference {_TWELVE_DIGITS.subtract(total, value)}", "Look for a line that is missing, doubled or changed after the total was made.")

    for key, locations in duplicate_keys.items():
        if len(locations) > 1:
            for sheet, row in locations:
                add("Medium", "R008", sheet, row, "description", "Exact duplicate item key detected within the same estimate context.", f"{key[0]} at {locations}", "Confirm the repeat is intended or remove the duplicate.")
    for (desc, hierarchy), group in description_groups.items():
        # Another quantity alone is ordinary: a tax or haul line repeats within one activity.
        signatures = {(_legacy.normalize_unit(v.get("unit")), str(_legacy.number(v.get("rate")))) for _, _, v in group}
        units = {_legacy.normalize_unit(v.get("unit")) for _, _, v in group if v.get("unit", "").strip()}
        context_label = ", ".join(value for value in hierarchy if value) or "no hierarchy supplied"
        if len(group) > 1 and len(signatures) > 1:
            for sheet, row, _ in group:
                add("High", "R009", sheet, row, "description", "Same description has conflicting values within the same estimate context.", f"{desc}; context: {context_label}", "Confirm the lines represent distinct scope and values.")
        if len(units) > 1:
            for sheet, row, _ in group:
                add("High", "R010", sheet, row, "unit", "Same description uses inconsistent units within the same estimate context.", ", ".join(sorted(units)), "Confirm scope segmentation and units.")
    if total_amount > 0:
        for category, value in category_amounts.items():
            if value / total_amount > Decimal("0.80"):
                add("Medium", "R014", "Summary", 0, "category", "One category exceeds 80% of supplied amount.", f"{category}: {value / total_amount:.1%}", "Check concentration and category classification.")

    rate_peers: dict[tuple[str, str], list[tuple[str, int, Decimal]]] = defaultdict(list)
    # EA stands for a bar, a night or a whole structure; only the prices of one thing say that one is wrong.
    lowest: dict[tuple[str, str], Decimal] = {}
    highest: dict[tuple[str, str], Decimal] = {}
    things_of_row: dict[tuple[str, int], list[tuple[str, str]]] = {}
    for sheet, row, _, values in all_rows:
        rate = _legacy.number(values.get("rate"))
        peer = _legacy._peer_key(values)
        # A lump sum prices one whole scope, so two of them say nothing about each other.
        if rate is not None and rate > 0 and peer[0] not in ("", "ls"):
            rate_peers[peer].append((sheet, row, rate))
            if peer[0] == "ea":
                things_of_row[(sheet, row)] = [(field, name) for field in ("resource_code", "description") if (name := _legacy.normalize_name(values.get(field)))]
                for thing in things_of_row[(sheet, row)]:
                    lowest[thing], highest[thing] = min(rate, lowest.get(thing, rate)), max(rate, highest.get(thing, rate))
    for (unit, resource_class), peers in rate_peers.items():
        if len(peers) < 4:
            continue
        positive_rates = sorted(rate for _, _, rate in peers)
        midpoint = len(positive_rates) // 2
        median = (positive_rates[midpoint - 1] + positive_rates[midpoint]) / 2 if len(positive_rates) % 2 == 0 else positive_rates[midpoint]
        if median <= 0:
            continue
        peer_label = f"unit {unit}" + (f", class {resource_class}" if resource_class else "")
        outliers = [(sheet, row, rate) for sheet, row, rate in peers if rate > median * 10 or rate < median / 10]
        unlike = [
            (sheet, row, rate) for sheet, row, rate in outliers if unit == "ea" and not any(
                rate > lowest[thing] * 10 or rate < highest[thing] / 10 for thing in things_of_row[(sheet, row)])
        ]
        together = {entry[:2] for entry in unlike} if len(unlike) > 1 else set()
        for sheet, row, rate in outliers:
            if (sheet, row) in together:
                if (sheet, row) == unlike[0][:2]:
                    add("Medium", "R015", sheet, row, "rate", "Several EA rates are order-of-magnitude outliers versus comparable rows in this file.", f"rates {', '.join(str(entry[2]) for entry in unlike)}; peer median {median}; {peer_label} at {[entry[:2] for entry in unlike]}", "EA can stand for unlike things. Read the rows once for decimal placement and source rate. This is not a correctness judgement.")
            else:
                add("Medium", "R015", sheet, row, "rate", "Rate is an order-of-magnitude outlier versus comparable rows in this file.", f"rate {rate}; peer median {median}; {peer_label}", "Check units, decimal placement, resource/category class, and source rate. This is not a correctness judgement.")

    counts = Counter(finding.severity for finding in findings)
    score = max(0, 100 - sum(SEVERITY_WEIGHT[finding.severity] for finding in findings))
    affected_locations = {(finding.sheet, finding.row) for finding in findings if finding.row > 0}
    priority_locations = {(finding.sheet, finding.row) for finding in findings if finding.row > 0 and finding.severity in ("Critical", "High")}
    rows_reviewed = len(all_rows)
    affected_rows = len(affected_locations)
    affected_percent = round((affected_rows / rows_reviewed * 100), 2) if rows_reviewed else 0.0
    if counts.get("Critical", 0):
        review_status = "Critical review required"
    elif counts.get("High", 0):
        review_status = "High-priority review required"
    elif counts.get("Medium", 0):
        review_status = "Review recommended"
    elif counts.get("Low", 0):
        review_status = "Minor review prompts"
    else:
        review_status = "No deterministic findings"
    review_metrics = {
        "status": review_status,
        "finding_count": len(findings),
        "affected_rows": affected_rows,
        "affected_row_percent": affected_percent,
        "priority_rows": len(priority_locations),
        "summary_findings": sum(1 for finding in findings if finding.row == 0),
    }
    return {
        "findings": [finding.to_dict() for finding in findings],
        "counts": {severity: counts.get(severity, 0) for severity in ("Critical", "High", "Medium", "Low")},
        "score": score,
        "rows_reviewed": rows_reviewed,
        "sheets_reviewed": sorted(sheets),
        "review_metrics": review_metrics,
        "score_explanation": "Legacy review-status score: 100 minus 20 per Critical, 10 per High, 5 per Medium, and 2 per Low finding; never below 0. Use affected-row and severity metrics as the primary review indicators. Neither measure validates bid correctness or readiness.",
    }
