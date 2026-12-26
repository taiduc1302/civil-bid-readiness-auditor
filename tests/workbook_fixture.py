"""Made-up XLSX workbooks for the tests; every name, code and number in them is invented."""
from __future__ import annotations

import io
import zipfile
from xml.sax.saxutils import escape, quoteattr

_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG = "http://schemas.openxmlformats.org/package/2006/relationships"


def _column(index: int) -> str:
    name = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        name = chr(65 + remainder) + name
    return name


def workbook(sheets: dict[str, list[list[str]]]) -> bytes:
    """Build an XLSX file with inline strings; empty rows are left out, as Excel does."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as book:
        listed = "".join(f"<sheet name={quoteattr(name)} sheetId='{n}' r:id='rId{n}'/>" for n, name in enumerate(sheets, 1))
        links = "".join(f"<Relationship Id='rId{n}' Type='{_REL}/worksheet' Target='worksheets/sheet{n}.xml'/>" for n in range(1, len(sheets) + 1))
        book.writestr("xl/workbook.xml", f"<workbook xmlns='{_MAIN}' xmlns:r='{_REL}'><sheets>{listed}</sheets></workbook>")
        book.writestr("xl/_rels/workbook.xml.rels", f"<Relationships xmlns='{_PKG}'>{links}</Relationships>")
        for n, rows in enumerate(sheets.values(), 1):
            body = "".join(
                f"<row r='{r}'>" + "".join(
                    f"<c r='{_column(c)}{r}' t='inlineStr'><is><t>{escape(value)}</t></is></c>" for c, value in enumerate(row) if value
                ) + "</row>"
                for r, row in enumerate(rows, 1) if any(row)
            )
            book.writestr(f"xl/worksheets/sheet{n}.xml", f"<worksheet xmlns='{_MAIN}'><sheetData>{body}</sheetData></worksheet>")
    return out.getvalue()


def _titled(title: str, *table: list[str]) -> list[list[str]]:
    """Three rows above the column names, which then stand in row 4."""
    return [[title], ["Example Road Upgrade", "Draft"], [], *table]


ITEM_COLUMNS = ["Item No.", "Work", "Qty", "UOM code", "Unit Cost", "Extended"]
LINE_COLUMNS = ["Item", "Activity", "Res code", "Description", "Quantity", "UOM code", "Unit Cost", "Total cost", "Res type"]
ITEMS = [
    ["100", "Storm pipe 300 mm", "120", "M", "250", "30000"],
    ["200", "Curb and gutter", "400", "M", "95", "38000"],
]
LINES = [
    ["100", "A10", "LAB1", "Pipe crew", "40", "HR", "300", "12000", "Labour"],
    ["100", "A10", "MAT1", "Pipe 300 mm", "120", "M", "100", "12000", "Material"],
    ["100", "A10", "TAX", "Tax 7 % on the line above", "12000", "$", "0.07", "840", "Material"],
    ["100", "A20", "MAT2", "Bedding gravel", "60", "TON", "30", "1800", "Material"],
    ["100", "A20", "TAX", "Tax 7 % on the line above", "1800", "$", "0.07", "126", "Material"],
    ["200", "B10", "LAB2", "Curb crew", "80", "HR", "280", "22400", "Labour"],
    ["200", "B10", "MAT3", "Concrete", "50", "M3", "0", "0", "Material"],
]


def estimate_workbook(items: list[list[str]] = ITEMS, lines: list[list[str]] = LINES) -> bytes:
    """Eight sheets with titles on six of them and the column names in row 4 on five."""
    return workbook({
        "Readme": [["How to use this example workbook"], ["All values are invented."]],
        "Items": _titled("Bid items", ITEM_COLUMNS, *items),
        "Resource lines": _titled("Resource lines", LINE_COLUMNS, *lines),
        "Activities": [["Item", "Activity", "Description", "Quantity", "Unit", "Total cost"], ["100", "A10", "Lay pipe", "120", "M", "24840"]],
        "Crews": _titled("Crews", ["Crew", "Members", "Foreman", "Remark"], ["C1", "four", "one", "day shift"]),
        "Rates setup": _titled("Rates", ["Code", "Name", "Base", "UOM code"], ["LAB1", "Pipe crew", "300", "HR"]),
        "Check": _titled("Check", ["Test", "Left", "Right", "Result"], ["Items against lines", "68000", "68000", "equal"]),
        "Sources": [["Sources"], ["File", "Date", "Used for", "Checked by"], ["drawing list", "none", "quantities", "nobody"]],
    })
