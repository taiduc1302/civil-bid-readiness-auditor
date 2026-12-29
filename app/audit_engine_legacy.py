"""Deterministic, local-only checks for civil estimate exports.

This module deliberately identifies review prompts, not correct bid values or scope.
"""
from __future__ import annotations

import csv
import html
import io
import re
import zipfile
import zlib
from collections import Counter, defaultdict
from dataclasses import dataclass, asdict
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from csv_text import guard_csv_text


REQUIRED_FIELDS = ("description", "quantity", "unit", "rate")
OPTIONAL_FIELDS = (
    "amount",
    "category",
    "markup_pct",
    "margin_pct",
    "bid_item",
    "activity",
    "resource_type",
    "resource_code",
)
ALIASES = {
    "description": ("description", "item", "item description", "resource description", "bid item", "scope"),
    "quantity": ("quantity", "qty", "quantity total"),
    "unit": ("unit", "uom", "unit of measure"),
    "rate": ("rate", "unit rate", "price", "unit price"),
    "amount": ("amount", "total", "extended amount", "cost"),
    "category": ("category", "cost category", "type"),
    "markup_pct": ("markup", "markup %", "markup pct"),
    "margin_pct": ("margin", "margin %", "margin pct"),
    "bid_item": ("bid item no", "bid item number", "biditem", "biditem code", "bid item code"),
    "activity": ("activity", "activity code", "activity id"),
    "resource_type": ("resource type", "resource class", "cost type"),
    "resource_code": ("resource code", "resource id", "resource no", "resource number"),
}
# These often name an item number, so they stand for a description only without a better name.
FALLBACK_DESCRIPTION_NAMES = ("item", "bid item", "scope")
# The parser numbers the columns of a name that occurs more than once.
REPEATED_COLUMN = re.compile(r" \(column \d+\)$")
UOM_ALIASES = {
    "hr": "hr",
    "hrs": "hr",
    "hour": "hr",
    "hours": "hr",
    "ea": "ea",
    "each": "ea",
    "ls": "ls",
    "lump sum": "ls",
    "lump-sum": "ls",
    "lumpsum": "ls",
    "lump": "ls",
    "lsum": "ls",
    "l.s.": "ls",
    "ls.": "ls",
    "ton": "ton",
    "tons": "ton",
    "tonne": "tonne",
    "tonnes": "tonne",
    "t": "tonne",
    "kg": "kg",
    "kilogram": "kg",
    "kilograms": "kg",
    "m": "m",
    "meter": "m",
    "meters": "m",
    "metre": "m",
    "metres": "m",
    "lf": "lf",
    "lin ft": "lf",
    "lineal ft": "lf",
    "linear ft": "lf",
    "sf": "sf",
    "sq ft": "sf",
    "square ft": "sf",
    "m2": "m2",
    "m^2": "m2",
    "sq m": "m2",
    "square metre": "m2",
    "square metres": "m2",
    "m3": "m3",
    "m^3": "m3",
    "cu m": "m3",
    "cubic metre": "m3",
    "cubic metres": "m3",
    "cy": "cy",
    "cubic yard": "cy",
    "cubic yards": "cy",
    "bcy": "bcy",
    "bank cy": "bcy",
    "bank cubic yard": "bcy",
    "bank cubic yards": "bcy",
    "lcy": "lcy",
    "loose cy": "lcy",
    "loose cubic yard": "lcy",
    "loose cubic yards": "lcy",
    "ccy": "ccy",
    "compacted cy": "ccy",
    "compacted cubic yard": "ccy",
    "compacted cubic yards": "ccy",
}
# The Review Delta verifier relies on these severities for older packages as well, so a rule
# keeps its severity; a different one needs a new rule ID.
RULE_SEVERITY = {
    "R001": "Critical", "R002": "High", "R003": "High", "R004": "High", "R005": "High", "R006": "High",
    "R007": "Medium", "R008": "Medium", "R009": "High", "R010": "High", "R011": "High", "R012": "High",
    "R013": "Low", "R014": "Medium", "R015": "Medium", "R016": "High", "R017": "High",
    "R018": "High", "R019": "High",
}
SEVERITY_WEIGHT = {"Critical": 20, "High": 10, "Medium": 5, "Low": 2}
NS_MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
NS_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
NS_PKG = "{http://schemas.openxmlformats.org/package/2006/relationships}"
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_XLSX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
MAX_XLSX_ENTRIES = 200
HEADER_SCAN_ROWS = 20
HEADER_CHOICE_ROWS = 50
MIN_AUTO_HEADER_REQUIRED_MATCHES = 3
DATE_LABEL = re.compile(r"\bdate\b", re.IGNORECASE)
# The number formats of XLSX that show a date or a time without a format text in the file.
DATE_FORMAT_IDS = {str(number) for number in (*range(14, 23), *range(27, 37), *range(45, 48), *range(50, 59))}
# The rows of one sheet: worksheet row number and cell texts.
SheetRows = list[tuple[int, list[str]]]


class DateText(str):
    """The number of a cell that Excel shows as a date or a time. Only a notice asks for it."""


class InputError(ValueError):
    """A safe, actionable input error for the local interface."""


@dataclass(frozen=True)
class Finding:
    id: int
    severity: str
    rule_id: str
    sheet: str
    row: int
    field: str
    message: str
    evidence: str
    recommended_action: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def normalize_name(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().casefold())


def normalize_unit(value: Any) -> str:
    """Normalize conservative UOM spelling variants without converting measurement bases."""
    if str(value or "").strip() == "L/S":  # only in capitals: L/s is litres per second
        return "ls"
    unit = normalize_name(value)
    return UOM_ALIASES.get(unit, unit)


def number(value: Any, percent: bool = False) -> Decimal | None:
    """Parse only finite decimals; NaN and infinity are deliberately unsupported."""
    text = "" if value is None else str(value).strip()
    if not text:
        return None
    text = text.replace(",", "").replace("$", "").replace("£", "").replace("€", "")
    has_percent = text.endswith("%")
    if has_percent:
        text = text[:-1]
    try:
        result = Decimal(text)
    except InvalidOperation:
        return None
    if not result.is_finite():
        return None
    if percent and (has_percent or abs(result) > 1):
        return result / Decimal("100")
    return result


def _fitting_columns(headers: list[str]) -> dict[str, list[str]]:
    """The columns that fit each field; several mean that only a person can choose.

    For a required field every accepted name counts. For an optional field the first
    accepted name that is present counts, so it is unclear only if that name repeats.
    """
    names = [(header, normalize_name(REPEATED_COLUMN.sub("", str(header)))) for header in headers]
    fitting: dict[str, list[str]] = {}
    for field, aliases in ALIASES.items():
        accepted = [alias for alias in aliases if any(name == alias for _, name in names)]
        if field == "description":
            accepted = [alias for alias in accepted if alias not in FALLBACK_DESCRIPTION_NAMES] or accepted
        elif field not in REQUIRED_FIELDS:
            accepted = accepted[:1]
        if accepted:
            fitting[field] = [header for header, name in names if name in accepted]
    return fitting


def column_map(headers: list[str]) -> dict[str, str]:
    """Fields that exactly one column fits; an unclear field is never filled by a weaker name."""
    return {field: columns[0] for field, columns in _fitting_columns(headers).items() if len(columns) == 1}


def unclear_columns(headers: list[str]) -> dict[str, list[str]]:
    """Fields that several columns fit, with those columns."""
    return {field: columns for field, columns in _fitting_columns(headers).items() if len(columns) > 1}


def distinct_headers(values: list[str]) -> list[str]:
    """Header names on one line; a name that occurs more than once carries its column number.

    Rows are read by header name, so a second column of the same name would replace
    the first without a word. ``column_map`` leaves such a field to the reviewer. A
    browser returns a line break as CR LF, and the column would not be found again.
    """
    headers = [" ".join(value.split()) for value in values]
    counts = Counter(normalize_name(header) for header in headers)
    return [
        f"{header} (column {position})" if header and counts[normalize_name(header)] > 1 else header
        for position, header in enumerate(headers, start=1)
    ]


def header_is_recognized(headers: list[str]) -> bool:
    """Enough of the required columns have a known name to take the row for the header."""
    mapped = _fitting_columns(headers)
    return sum(field in mapped for field in REQUIRED_FIELDS) >= MIN_AUTO_HEADER_REQUIRED_MATCHES


def _detect_header_index(sparse_rows: list[tuple[int, list[str]]]) -> int:
    """Choose a likely table header while retaining first-row fallback for manual mapping."""
    scored: list[tuple[int, int, int, int]] = []
    for index, (row_number, values) in enumerate(sparse_rows):
        # XLSX omits blank rows, so limit by worksheet row number, not by list position.
        if row_number > HEADER_SCAN_ROWS:
            break
        headers = [item.strip() for item in values]
        if not any(headers):
            continue
        mapped = _fitting_columns(headers)
        required_matches = sum(field in mapped for field in REQUIRED_FIELDS)
        optional_matches = sum(field in mapped for field in OPTIONAL_FIELDS)
        scored.append((required_matches, optional_matches, -index, index))
    if not scored:
        return 0
    best_required, _, _, best_index = max(scored)
    if best_required >= MIN_AUTO_HEADER_REQUIRED_MATCHES:
        return best_index
    return next((index for index, (_, values) in enumerate(sparse_rows) if any(item.strip() for item in values)), 0)


def _records_below(sparse_rows: SheetRows, header_index: int) -> list[dict[str, str]]:
    """The filled rows below the header, by column name; columns without a name are left out."""
    headers = distinct_headers(sparse_rows[header_index][1])
    rows: list[dict[str, str]] = []
    for source_row, source in sparse_rows[header_index + 1:]:
        record = {headers[i]: source[i].strip() if i < len(source) else "" for i in range(len(headers)) if headers[i]}
        if any(record.values()):
            record["__source_row"] = str(source_row)
            rows.append(record)
    return rows


def detect_header_rows(source_rows: dict[str, SheetRows]) -> dict[str, int]:
    """The worksheet row that is taken for the column names of each sheet."""
    return {sheet: rows[_detect_header_index(rows)][0] for sheet, rows in source_rows.items() if rows}


def rows_by_column(source_rows: dict[str, SheetRows], header_rows: dict[str, int]) -> dict[str, list[dict[str, str]]]:
    """Read every sheet with the given header row; a sheet without a row below it is left out."""
    sheets: dict[str, list[dict[str, str]]] = {}
    for sheet, header_row in header_rows.items():
        rows = source_rows[sheet]
        index = _detect_header_index(rows)
        if rows[index][0] != header_row:  # chosen by hand; a malformed file can repeat row numbers
            index = next(index for index, (row_number, _) in enumerate(rows) if row_number == header_row)
        if records := _records_below(rows, index):
            sheets[sheet] = records
    return sheets


def header_row_choices(rows: SheetRows) -> list[tuple[int, list[str]]]:
    """Early filled rows with a filled row below them: those that a person can choose as header."""
    choices: list[tuple[int, list[str]]] = []
    for row_number, values in rows:
        cells = [cell for value in values if (cell := " ".join(value.split()))]
        if cells and row_number > HEADER_CHOICE_ROWS:
            return choices
        if cells:
            choices.append((row_number, cells))
    return choices[:-1]


def _holds_number(values: list[str]) -> bool:
    """A cell is a plain number, but neither shown as a date nor a day number after the word date."""
    label = ""
    for value in values:
        amount = number(value)
        if amount is not None and not isinstance(value, DateText) and not (DATE_LABEL.search(label) and 36526 <= amount <= 73050):
            return True
        label = value if value.strip() else label
    return False


def rows_not_audited(rows: SheetRows, header_row: int) -> list[tuple[int, list[str]]]:
    """Rows with a number above the header, for a notice: worksheet row number and filled cells."""
    return [
        (row_number, [cell for value in values if (cell := " ".join(value.split()))])
        for row_number, values in rows if row_number < header_row and _holds_number(values)
    ]


def parse_csv_bytes(data: bytes, name: str = "upload.csv") -> dict[str, list[dict[str, str]]]:
    if not data.strip():
        raise InputError("The CSV file is blank. Export at least a header row and one estimate row.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise InputError("CSV exceeds the 25 MB local processing limit.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InputError("CSV must be UTF-8 encoded.") from exc
    try:
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames:
            raise InputError("CSV has no header row.")
        rows = []
        for row_number, row in enumerate(reader, start=2):
            record = {str(k or "").strip(): str(v or "").strip() for k, v in row.items()}
            record["__source_row"] = str(row_number)
            rows.append(record)
    except csv.Error as exc:
        raise InputError(f"CSV could not be read: {exc}") from exc
    if not rows:
        raise InputError("CSV has a header but no estimate rows.")
    return {Path(name).stem or "CSV": rows}


def _column_index(ref: str) -> int:
    letters = re.match(r"[A-Z]+", ref)
    if not letters:
        return 0
    value = 0
    for char in letters.group(0):
        value = value * 26 + ord(char) - 64
    return value - 1


def _cell_text(cell: ET.Element, shared: list[str]) -> str:
    cell_type = cell.attrib.get("t")
    if cell_type == "inlineStr":
        return "".join(cell.itertext()).strip()
    value = cell.find(f"{NS_MAIN}v")
    text = "" if value is None or value.text is None else value.text
    if cell_type == "s":
        try:
            return shared[int(text)]
        except (ValueError, IndexError):
            return ""
    return text


def _date_styles(book: zipfile.ZipFile) -> set[str]:
    """The cell styles that show a date or a time; none if the file has no readable styles."""
    try:
        root = ET.fromstring(book.read("xl/styles.xml"))
    except (KeyError, ET.ParseError, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError):
        return set()
    formats = {item.get("numFmtId"): item.get("formatCode", "") for item in root.findall(f"{NS_MAIN}numFmts/{NS_MAIN}numFmt")}

    def shows_date(format_id: str) -> bool:
        if format_id not in formats:
            return format_id in DATE_FORMAT_IDS
        # Quoted, escaped and bracketed text is no date part, except elapsed time such as [h].
        code = re.sub(r'"[^"]*"|\\.|[_*].|\[(?!(?:h+|m+|s+)\])[^\]]*\]', "", formats[format_id].casefold())
        return re.search("[dmyhs]", code) is not None

    return {str(index) for index, style in enumerate(root.findall(f"{NS_MAIN}cellXfs/{NS_MAIN}xf")) if shows_date(style.get("numFmtId", "0"))}


def read_xlsx_rows(data: bytes) -> dict[str, SheetRows]:
    """Read the cell texts of every sheet; one without cells has an empty list."""
    if not data.strip():
        raise InputError("The XLSX file is blank.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise InputError("XLSX exceeds the 25 MB local processing limit.")
    try:
        book = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise InputError("File is not a readable XLSX workbook.") from exc
    try:
        names = set(book.namelist())
        infos = book.infolist()
        if len(infos) > MAX_XLSX_ENTRIES or sum(info.file_size for info in infos) > MAX_XLSX_UNCOMPRESSED_BYTES:
            raise InputError("XLSX exceeds safe local workbook limits.")
        if "xl/workbook.xml" not in names:
            raise InputError("Workbook is missing XLSX workbook metadata.")
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(book.read("xl/sharedStrings.xml"))
            shared = ["".join(node.itertext()) for node in root.findall(f"{NS_MAIN}si")]
        rel_root = ET.fromstring(book.read("xl/_rels/workbook.xml.rels"))
        rels = {r.attrib.get("Id"): r.attrib.get("Target", "") for r in rel_root.findall(f"{NS_PKG}Relationship")}
        wb_root = ET.fromstring(book.read("xl/workbook.xml"))
        dates = _date_styles(book)
        source_rows: dict[str, SheetRows] = {}
        for sheet in wb_root.findall(f".//{NS_MAIN}sheet"):
            sheet_name = sheet.attrib.get("name", "Sheet")
            rid = sheet.attrib.get(f"{NS_REL}id")
            target = rels.get(rid, "")
            target = target.lstrip("/")
            if not target.startswith("xl/"):
                target = "xl/" + target
            source_rows[sheet_name] = []
            if target not in names:
                continue
            root = ET.fromstring(book.read(target))
            sparse_rows: SheetRows = []
            for row in root.findall(f".//{NS_MAIN}sheetData/{NS_MAIN}row"):
                values: list[str] = []
                for cell in row.findall(f"{NS_MAIN}c"):
                    index = _column_index(cell.attrib.get("r", "A1"))
                    while len(values) <= index:
                        values.append("")
                    text = _cell_text(cell, shared)
                    values[index] = DateText(text) if cell.get("s") in dates and cell.get("t", "n") == "n" else text
                sparse_rows.append((int(row.attrib.get("r", "0")) or len(sparse_rows) + 1, values))
            source_rows[sheet_name] = sparse_rows
    except (KeyError, ET.ParseError, zipfile.BadZipFile) as exc:
        raise InputError("XLSX has unsupported or malformed workbook XML.") from exc
    finally:
        book.close()
    return source_rows


def parse_xlsx_bytes(data: bytes) -> dict[str, list[dict[str, str]]]:
    source_rows = read_xlsx_rows(data)
    sheets = rows_by_column(source_rows, detect_header_rows(source_rows))
    if not sheets:
        raise InputError("XLSX has no readable sheet with a header and estimate rows.")
    return sheets


def parse_upload(filename: str, data: bytes) -> dict[str, list[dict[str, str]]]:
    suffix = Path(filename).suffix.casefold()
    if suffix == ".csv":
        return parse_csv_bytes(data, filename)
    if suffix == ".xlsx":
        return parse_xlsx_bytes(data)
    raise InputError("Supported file types are .csv and .xlsx. Legacy .xls, PDFs, images, and macros are unsupported.")


def _safe_formula_text(value: str) -> bool:
    trimmed = value.lstrip()
    return bool(trimmed) and trimmed[0] in ("=", "+", "@")


def _hierarchy_key(values: dict[str, str]) -> tuple[str, str, str, str]:
    """Return optional estimating context without requiring any vendor-specific export."""
    return tuple(normalize_name(values.get(field)) for field in ("bid_item", "activity", "resource_type", "resource_code"))


def _peer_key(values: dict[str, str]) -> tuple[str, str]:
    """Group comparable rates by conservative normalized UOM plus resource/category class."""
    unit = normalize_unit(values.get("unit"))
    resource_class = normalize_name(values.get("resource_type")) or normalize_name(values.get("category"))
    return unit, resource_class


def audit(sheets: dict[str, list[dict[str, str]]], mappings: dict[str, dict[str, str]] | None = None) -> dict[str, Any]:
    """Audit already-parsed records. The output is deterministic and JSON-ready."""
    findings: list[Finding] = []
    finding_id = 0

    def add(severity: str, rule_id: str, sheet: str, row: int, field: str, message: str, evidence: Any, action: str) -> None:
        nonlocal finding_id
        finding_id += 1
        findings.append(Finding(finding_id, severity, rule_id, sheet, row, field, message, str(evidence), action))

    all_rows: list[tuple[str, int, dict[str, str], dict[str, str]]] = []
    missing_mappings: list[str] = []
    for sheet, rows in sheets.items():
        headers = [header for header in list(rows[0]) if not header.startswith("__")] if rows else []
        detected = column_map(headers)
        supplied = (mappings or {}).get(sheet, {})
        map_for_sheet = {**detected, **{field: column for field, column in supplied.items() if column}}
        missing = [field for field in REQUIRED_FIELDS if not map_for_sheet.get(field)]
        if missing:
            missing_mappings.append(f"{sheet}: {', '.join(missing)}")
            continue
        for index, original in enumerate(rows, start=2):
            source_row = int(original.get("__source_row", index))
            canonical = {field: original.get(column, "") for field, column in map_for_sheet.items()}
            all_rows.append((sheet, source_row, original, canonical))
    if missing_mappings:
        raise InputError("Required columns could not be mapped: " + "; ".join(missing_mappings))
    if not all_rows:
        raise InputError("No auditable rows were found after mapping columns.")

    description_groups: dict[tuple[str, tuple[str, str, str, str]], list[tuple[str, int, dict[str, str]]]] = defaultdict(list)
    duplicate_keys: dict[tuple[Any, ...], list[tuple[str, int]]] = defaultdict(list)
    category_amounts: Counter[str] = Counter()
    total_amount = Decimal("0")
    for sheet, row, original, values in all_rows:
        desc = values.get("description", "").strip()
        qty = number(values.get("quantity"))
        rate = number(values.get("rate"))
        amount = number(values.get("amount"))
        unit = values.get("unit", "").strip()
        normalized_unit = normalize_unit(unit)
        if not desc:
            add("Critical", "R001", sheet, row, "description", "Description is blank.", "", "Supply an item description and confirm scope with a reviewer.")
        if qty is None:
            add("High", "R002", sheet, row, "quantity", "Quantity is blank or nonnumeric.", values.get("quantity", ""), "Enter or verify the quantity.")
        elif qty == 0:
            add("High", "R003", sheet, row, "quantity", "Quantity is zero.", qty, "Confirm zero is intentional or correct it.")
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
            category = normalize_name(values.get("category"))
            if category and amount > 0:
                category_amounts[category] += amount
        for field, value in original.items():
            if field.startswith("__"):
                continue
            if _safe_formula_text(value):
                add("Low", "R013", sheet, row, field, "Text starts with a formula-like character.", value, "Preserve as text and review before spreadsheet export.")
        if desc:
            hierarchy = _hierarchy_key(values)
            description_groups[(normalize_name(desc), hierarchy)].append((sheet, row, values))
            duplicate_keys[(normalize_name(desc), hierarchy, normalized_unit, str(qty), str(rate))].append((sheet, row))
        markup, margin = number(values.get("markup_pct"), percent=True), number(values.get("margin_pct"), percent=True)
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

    for key, locations in duplicate_keys.items():
        if len(locations) > 1:
            for sheet, row in locations:
                add("Medium", "R008", sheet, row, "description", "Exact duplicate item key detected within the same estimate context.", f"{key[0]} at {locations}", "Confirm the repeat is intended or remove the duplicate.")
    for (desc, hierarchy), group in description_groups.items():
        signatures = {(normalize_unit(v.get("unit")), str(number(v.get("quantity"))), str(number(v.get("rate")))) for _, _, v in group}
        units = {normalize_unit(v.get("unit")) for _, _, v in group if v.get("unit", "").strip()}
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
    for sheet, row, _, values in all_rows:
        rate = number(values.get("rate"))
        peer = _peer_key(values)
        if rate is not None and rate > 0 and peer[0]:
            rate_peers[peer].append((sheet, row, rate))
    for (unit, resource_class), peers in rate_peers.items():
        if len(peers) < 4:
            continue
        positive_rates = sorted(rate for _, _, rate in peers)
        midpoint = len(positive_rates) // 2
        median = (positive_rates[midpoint - 1] + positive_rates[midpoint]) / 2 if len(positive_rates) % 2 == 0 else positive_rates[midpoint]
        if median <= 0:
            continue
        for sheet, row, rate in peers:
            if rate > median * 10 or rate < median / 10:
                peer_label = f"unit {unit}" + (f", class {resource_class}" if resource_class else "")
                add("Medium", "R015", sheet, row, "rate", "Rate is an order-of-magnitude outlier versus comparable rows in this file.", f"rate {rate}; peer median {median}; {peer_label}", "Check units, decimal placement, resource/category class, and source rate. This is not a correctness judgement.")

    counts = Counter(finding.severity for finding in findings)
    score = max(0, 100 - sum(SEVERITY_WEIGHT[f.severity] for f in findings))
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


def findings_csv(result: dict[str, Any]) -> bytes:
    out = io.StringIO(newline="")
    fields = ["id", "severity", "rule_id", "sheet", "row", "field", "message", "evidence", "recommended_action"]
    writer = csv.DictWriter(out, fieldnames=fields)
    writer.writeheader()
    writer.writerows([{field: guard_csv_text(finding[field]) for field in fields} for finding in result["findings"]])
    return out.getvalue().encode("utf-8")


def management_summary_html(result: dict[str, Any], filename: str) -> bytes:
    counts = result["counts"]
    metrics = result["review_metrics"]
    rows = "".join(
        "<tr>" + "".join(f"<td>{html.escape(str(finding[key]))}</td>" for key in ("severity", "rule_id", "sheet", "row", "message", "evidence", "recommended_action")) + "</tr>"
        for finding in result["findings"]
    ) or "<tr><td colspan='7'>No deterministic findings.</td></tr>"
    page = f"""<!doctype html><html><head><meta charset='utf-8'><title>Bid review summary</title><style>body{{font-family:Arial,sans-serif;margin:2rem;color:#17212b}}table{{border-collapse:collapse;width:100%;font-size:12px}}td,th{{border:1px solid #b8c2cc;padding:6px;text-align:left}}th{{background:#e8f0f5}}.warn{{background:#fff7e1;padding:12px;border-left:4px solid #b7791f}}.metrics{{display:flex;gap:18px;flex-wrap:wrap;margin:16px 0}}.metric{{border:1px solid #b8c2cc;padding:10px 14px;border-radius:6px}}</style></head><body><h1>Civil Bid Readiness Auditor — Management Summary</h1><p>Input: {html.escape(filename)} | Rows reviewed: {result['rows_reviewed']}</p><div class='warn'><strong>Required human review:</strong> this report flags deterministic data-quality prompts only. It does not validate price, quantity, scope, profitability, contract compliance, or a bid decision.</div><h2>Review status</h2><p><strong>{html.escape(metrics['status'])}</strong></p><div class='metrics'><div class='metric'><strong>{metrics['affected_rows']} / {result['rows_reviewed']}</strong><br>Affected rows ({metrics['affected_row_percent']}%)</div><div class='metric'><strong>{metrics['priority_rows']}</strong><br>Critical/high-priority rows</div><div class='metric'><strong>{metrics['finding_count']}</strong><br>Total findings</div><div class='metric'><strong>{result['score']}/100</strong><br>Legacy score</div></div><h2>Finding counts</h2><p>Critical: {counts['Critical']} | High: {counts['High']} | Medium: {counts['Medium']} | Low: {counts['Low']}</p><p>{html.escape(result['score_explanation'])}</p><h2>Findings</h2><table><thead><tr><th>Severity</th><th>Rule</th><th>Sheet</th><th>Row</th><th>Finding</th><th>Evidence</th><th>Recommended action</th></tr></thead><tbody>{rows}</tbody></table></body></html>"""
    return page.encode("utf-8")
