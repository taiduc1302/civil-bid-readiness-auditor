from __future__ import annotations

import html
import secrets
import socket
import time
from collections import Counter
from email import policy
from email.parser import BytesParser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Iterable
from urllib.parse import parse_qs, quote, urlparse

from audit_engine import FALLBACK_DESCRIPTION_NAMES, HEADER_CHOICE_ROWS, HEADER_SCAN_ROWS, InputError, OPTIONAL_FIELDS, REQUIRED_FIELDS, audit, column_map, findings_csv, header_is_recognized, header_row_choices, management_summary_html, normalize_name, parse_upload, parse_with_source_rows, rows_by_column, rows_not_audited, unclear_columns
from finding_review import REVIEW_STATUSES, default_dispositions, findings_review_csv, review_metrics, set_disposition
from heavybid_adapter import PROFILE_HEAVYBID_STYLE_RESOURCE_EXPORT, ambiguous_required_fields, detect_heavybid_style_export, map_heavybid_style_headers, signature_columns
from reference_validation import REFERENCE_STATUSES, build_reference_index, canonicalize_export_rows, parse_reference_csv, reference_results_csv, validate_export_rows
from session_state import expire_sessions as _expire_session_registry, register_session as _register_session, session_scope as _session_scope

HOST = "127.0.0.1"
PORT = 8765
ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples" / "synthetic_civil_estimate.csv"
SESSION_TTL_SECONDS = 30 * 60
UNREAD_UPLOAD_SECONDS = 5
SESSIONS: dict[str, dict] = {}

STYLE = """
body{font-family:Arial,sans-serif;margin:0;background:#f4f7f9;color:#17212b}main{max-width:1180px;margin:0 auto;padding:28px}.card{background:white;border:1px solid #d7e0e7;border-radius:8px;padding:18px;margin:16px 0}h1{margin-top:0}.notice{background:#fff7e1;border-left:4px solid #b7791f;padding:12px}.error{background:#ffe9e7;border-left:4px solid #c53030;padding:12px}table{border-collapse:collapse;width:100%;font-size:13px}th,td{border:1px solid #d7e0e7;padding:7px;text-align:left;vertical-align:top}th{background:#e8f0f5}input,select,button{font:inherit;padding:7px}button,.button{background:#145a7a;color:white;border:0;border-radius:4px;padding:9px 14px;text-decoration:none;display:inline-block}.Critical{background:#ffd7d2}.High{background:#ffe8cf}.Medium{background:#fff5bf}.Low{background:#eaf4ff}.metrics{display:flex;gap:12px;flex-wrap:wrap}.metric{border:1px solid #d7e0e7;border-radius:6px;padding:10px 14px;min-width:145px}.metric strong{font-size:18px}.review-control{min-width:140px}.reason{min-width:220px}.MATCH{background:#e7f6ea}.UNIT_MISMATCH,.NO_MATCH{background:#fff0d8}.NOT_CHECKED{background:#f0f2f4}
"""


def expire_sessions() -> None:
    """Expire sessions by idle time without interrupting an active request."""
    _expire_session_registry(SESSIONS, SESSION_TTL_SECONDS)


def store_session(token: str, session: dict) -> dict:
    """Register a new local session with created + last-access timestamps.

    Idle sessions are removed here too, so that a client that only ever opens new
    sessions cannot make process memory grow without limit.
    """
    expire_sessions()
    return _register_session(SESSIONS, token, session)


def session_scope(token: str, *, touch: bool = True):
    """Return the per-session atomic access context used by all stateful routes."""
    return _session_scope(SESSIONS, token, SESSION_TTL_SECONDS, touch=touch)


def page(title: str, body: str) -> bytes:
    return f"<!doctype html><html><head><meta charset='utf-8'><title>{html.escape(title)}</title><style>{STYLE}</style></head><body><main><h1>{html.escape(title)}</h1>{body}</main></body></html>".encode("utf-8")


def home(message: str = "") -> bytes:
    alert = f"<div class='error'>{html.escape(message)}</div>" if message else ""
    return page("Civil Bid Readiness Auditor", f"""{alert}<div class='notice'><strong>Required human review.</strong> This tool flags deterministic data-quality prompts only. It does not validate price, quantity, scope, profitability, contract compliance, or a bid decision.</div><section class='card'><h2>Audit an estimate export</h2><p><strong>Local, deterministic review.</strong> Upload a local CSV or XLSX file. Data is held temporarily in this local process memory and is not written to disk or transmitted externally by this app.</p><form action='/prepare' method='post' enctype='multipart/form-data'><input type='file' name='estimate' accept='.csv,.xlsx' required> <button type='submit'>Prepare audit</button></form><p>Or <form action='/sample' method='post' style='display:inline'><button type='submit'>Run synthetic sample</button></form></p></section>""")


def _multipart_message(handler: BaseHTTPRequestHandler):
    content_type = handler.headers.get("Content-Type", "")
    if not content_type.startswith("multipart/form-data"):
        raise InputError("Upload request must use multipart form data.")
    length = int(handler.headers.get("Content-Length", "0") or "0")
    if length <= 0 or length > 26 * 1024 * 1024:
        raise InputError("Upload request is empty or exceeds the local 26 MB request limit.")
    raw = handler.rfile.read(length)
    try:
        message = BytesParser(policy=policy.default).parsebytes(
            f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode() + raw
        )
    except Exception as exc:
        raise InputError("Upload request contains malformed multipart form data.") from exc
    if not message.is_multipart():
        raise InputError("Upload request contains malformed multipart form data.")
    return message


def read_named_uploads(handler: BaseHTTPRequestHandler, allowed_names: set[str]) -> dict[str, tuple[str, bytes]]:
    uploads: dict[str, tuple[str, bytes]] = {}
    for part in _multipart_message(handler).iter_parts():
        if part.get_content_disposition() != "form-data":
            continue
        field_name = part.get_param("name", header="content-disposition")
        filename = part.get_filename()
        if field_name not in allowed_names or not filename:
            continue
        payload = part.get_payload(decode=True)
        if payload is None:
            content = part.get_content()
            payload = content.encode(part.get_content_charset() or "utf-8") if isinstance(content, str) else bytes(content)
        uploads[field_name] = (Path(filename).name, payload)
    return uploads


def read_uploaded_file(handler: BaseHTTPRequestHandler) -> tuple[str, bytes]:
    uploads = read_named_uploads(handler, {"estimate"})
    if "estimate" not in uploads:
        raise InputError("Choose a CSV or XLSX file before continuing.")
    return uploads["estimate"]


def _fields_to_choose(headers: list[str]) -> dict[str, list[str]]:
    """Fields that several columns fit and that keep the sheet out until the reviewer has chosen."""
    required = {field: names for field, names in unclear_columns(headers).items() if field in REQUIRED_FIELDS}
    return {**ambiguous_required_fields(headers), **required}


def detected_mapping(headers: list[str]) -> tuple[dict[str, str], str | None]:
    merged = column_map(headers)
    if signature_columns(headers):
        merged.update(map_heavybid_style_headers(headers))
    to_choose = _fields_to_choose(headers)
    # Everything else is preselected; choosing one of these would be a guess.
    left_open = {**unclear_columns(headers), **to_choose}
    recognized = detect_heavybid_style_export(headers) and not to_choose
    return (
        {field: header for field, header in merged.items() if field not in left_open},
        PROFILE_HEAVYBID_STYLE_RESOURCE_EXPORT if recognized else None,
    )


def _headers(rows: list[dict[str, str]]) -> list[str]:
    return [header for header in rows[0] if not header.startswith("__")]


def _left_to_choose(headers: list[str], mapping: dict[str, str]) -> dict[str, list[str]]:
    """The fields of ``_fields_to_choose`` that the mapping leaves open."""
    return {field: names for field, names in _fields_to_choose(headers).items() if not mapping.get(field)}


def _is_mapped(headers: list[str], mapping: dict[str, str]) -> bool:
    """Every required field has a column, and nothing is left for the reviewer to choose."""
    return all(mapping.get(field) for field in REQUIRED_FIELDS) and not _left_to_choose(headers, mapping)


def _unclear_columns_note(headers: list[str], mapping: dict[str, str]) -> str:
    """Name the columns that are left for the reviewer to choose."""
    note = ""
    unclear = _left_to_choose(headers, mapping)
    if unclear:
        fields = "; ".join(f"{field}: {', '.join(names)}" for field, names in unclear.items())
        note = f"<div class='notice'><strong>Your choice is needed.</strong> More than one column fits a field, so none was preselected and the sheet is not included yet. {html.escape(fields)}. Map the one that applies, then include the sheet.</div>"
    named = {header for names in unclear.values() for header in names}
    left_open = {header for field, names in unclear_columns(headers).items() if not mapping.get(field) for header in names}
    repeated = [header for header in headers if header in left_open - named]
    if repeated:
        note += f"<div class='notice'><strong>Your choice is needed.</strong> These column names occur more than once and were not preselected: {html.escape(', '.join(repeated))}. Map the one that applies.</div>"
    return note


def estimate_session(filename: str, data: bytes) -> dict:
    """A new session for the mapping page, with the raw rows for another choice of the header row and to name what is not audited."""
    sheets, source_rows, header_rows = parse_with_source_rows(filename, data)
    return {"filename": filename, "sheets": sheets, "source_rows": source_rows, "header_rows": header_rows, "chosen_header_rows": set()}


def _row_text(cells: list[str]) -> str:
    text = " | ".join(cells)
    return text if len(text) <= 120 else text[:119] + "…"


def _rows_not_audited_note(session: dict, sheet: str) -> str:
    """Name the rows above the header that may belong to the estimate."""
    rows = session.get("source_rows", {}).get(sheet)
    found = rows_not_audited(rows, session["header_rows"][sheet]) if rows else []
    if not found:
        return ""
    shown = "; ".join(f"Row {row}: {_row_text(cells)}" for row, cells in found[:5])
    more = f"; also row{'s' if len(found) > 6 else ''} {', '.join(str(row) for row, _ in found[5:])}" if len(found) > 5 else ""
    return f"<div class='notice'><strong>Rows above the column names are not audited.</strong> The column names come from row {session['header_rows'][sheet]}. Check that these rows above it are no estimate rows: {html.escape(shown + more)}.</div>"


_ANOTHER_ROW = f"choose the right one under 'Row with the column names'. The list holds the filled rows up to row {HEADER_CHOICE_ROWS}; for a header further down, delete the rows above it in a copy of the file and upload the copy. A sheet without an estimate, such as a cover page, can stay out."


def _header_note(session: dict, sheet: str, headers: list[str]) -> str:
    """Say that the column names may come from a wrong row, and what helps then."""
    row = session.get("header_rows", {}).get(sheet, 1)
    names = [header for header in headers if header]
    if sheet in session.get("chosen_header_rows", ()):
        if len(names) >= len(REQUIRED_FIELDS):
            return ""
        title, text = "Too few columns.", f"Row {row} names {len(names)} column{'s' if len(names) != 1 else ''}, and an estimate needs at least four: {', '.join(REQUIRED_FIELDS)}. If another row holds the column names, {_ANOTHER_ROW}"
    elif header_is_recognized(headers):
        return ""
    elif len(names) >= len(REQUIRED_FIELDS):
        title, text = "Check the column names.", f"Fewer than three of the required columns have a name that this tool knows, so row {row}, which looks most like a header, was taken: {', '.join(names)}. If these are not the column names, {_ANOTHER_ROW}"
    else:
        title, text = "No header row was found.", f"None of the first {HEADER_SCAN_ROWS} rows holds at least four column names (four filled cells without a number) above the first full row with a number, so the columns below come from row {row}: {', '.join(names)}. If another row holds the column names, {_ANOTHER_ROW}"
    return f"<div class='notice'><strong>{title}</strong> {html.escape(text)}</div>"


def _header_row_choice(session: dict, sheet: str) -> str:
    """Let the reviewer choose the row that holds the column names, with the text of each row."""
    choices = header_row_choices(session.get("source_rows", {}).get(sheet, []))
    if not choices:
        return ""
    current = session["header_rows"][sheet]
    options = "" if any(row == current for row, _ in choices) else "<option value='' selected>— choose a row —</option>"
    for row, cells in choices:
        options += f"<option value='{row}'{' selected' if row == current else ''}>Row {row}: {html.escape(_row_text(cells))}</option>"
    return f"<p><label>Row with the column names<br><select name='header_row__{quote(sheet, safe='')}'>{options}</select></label> <button type='submit' formaction='/header-row'>Show the columns of this row</button></p>"


def _take_header_rows(session: dict, form: dict[str, list[str]]) -> list[str]:
    """Read the sheets again whose submitted header row differs; return their names."""
    header_rows = dict(session.get("header_rows", {}))
    changed: list[str] = []
    for sheet, rows in session.get("source_rows", {}).items():
        value = form.get(f"header_row__{quote(sheet, safe='')}", [""])[0]
        if value in ("", str(header_rows.get(sheet))):
            continue
        if value not in {str(row) for row, _ in header_row_choices(rows)}:
            raise InputError(f"Choose a row from the list for sheet {sheet}. A row can hold the column names only if a filled row stands below it.")
        header_rows[sheet] = int(value)
        changed.append(sheet)
    if changed:
        sheets = rows_by_column(session["source_rows"], header_rows)
        if empty := next((sheet for sheet in changed if sheet not in sheets), None):
            raise InputError(f"Row {header_rows[empty]} of sheet {empty} names no column with a value below it. Choose another row.")
        session["sheets"] = sheets
        session["header_rows"] = header_rows
        session["chosen_header_rows"] = session["chosen_header_rows"] | set(changed)
    return changed


def _page_after_new_header_rows(token: str, session: dict, changed: list[str], mappings: dict[str, dict[str, str]], ticked: Iterable[str], message: str = "") -> bytes:
    """The mapping page with the new columns; the other sheets keep their columns and ticks."""
    kept = {sheet: mapping for sheet, mapping in mappings.items() if sheet not in changed}
    boxes = {sheet for sheet in ticked if sheet not in changed}
    boxes |= {sheet for sheet in changed if _is_mapped(headers := _headers(session["sheets"][sheet]), detected_mapping(headers)[0])}
    return mapping_page(token, session, message, kept, boxes)


def _sheet_without_a_tick(sheets: dict[str, list[dict[str, str]]], mappings: dict[str, dict[str, str]]) -> dict[str, list[dict[str, str]]]:
    """Select the only sheet of a workbook although its include box is not ticked.

    With several sheets the boxes decide. A field that several columns fit needs the
    reviewer as well: the mapping page says that such a sheet is not included yet.
    """
    mapped = [sheet for sheet, rows in sheets.items() if _is_mapped(_headers(rows), mappings[sheet])]
    if len(sheets) == 1 and mapped:
        return dict(sheets)
    if mapped:
        # The mapping page that shows this message ticks these sheets.
        raise InputError(f"Select at least one sheet: none was ticked. Ticked now, because all required fields are mapped: {', '.join(mapped)}. Check the boxes, then run the audit again.")
    still_open = "; ".join(
        f"sheet {sheet}, {field}: {', '.join(names)}"
        for sheet, rows in sheets.items() for field, names in _left_to_choose(_headers(rows), mappings[sheet]).items()
    )
    todo = f"More than one column fits a field, and none was chosen: {still_open}. Map the one that applies" if still_open else "Map its fields marked *"
    raise InputError(f"Select at least one sheet with all required mappings. {todo}, then tick 'Include this sheet in the audit'.")


def _left_out_sheet(session: dict, sheet: str) -> str:
    """Name a sheet without estimate rows; it can come back with another header row."""
    row = session["header_rows"][sheet]
    names = next([cell for value in values if (cell := " ".join(value.split()))] for number, values in session["source_rows"][sheet] if number == row)
    choice = _header_row_choice(session, sheet)
    way_out = " If another row holds the column names, choose it here." if choice else ""
    return f"<section class='card'><h2>Sheet: {html.escape(sheet)}</h2><div class='notice'><strong>This sheet is left out.</strong> Row {row} was taken for the column names, and no filled row stands below it in these columns: {html.escape(', '.join(names))}.{way_out}</div>{_rows_not_audited_note(session, sheet)}{choice}</section>"


def mapping_page(token: str, session: dict, message: str = "", submitted: dict[str, dict[str, str]] | None = None, ticked: Iterable[str] | None = None) -> bytes:
    """Ask for the column mapping; after a refused audit with its message, mappings and ticks.

    A sheet that is missing in ``submitted`` gets the detected mapping, and without
    ``ticked`` every sheet is ticked whose required fields are all mapped.
    """
    alert = f"<div class='error'>{html.escape(message)}</div>" if message else ""
    blocks: list[str] = []
    empty: list[str] = []
    for sheet in session.get("source_rows") or session["sheets"]:
        rows = session["sheets"].get(sheet)
        if rows is None and not any(value.strip() for _, values in session["source_rows"][sheet] for value in values):
            empty.append(sheet)
            continue
        if rows is None:
            blocks.append(_left_out_sheet(session, sheet))
            continue
        headers = _headers(rows)
        detected, profile = detected_mapping(headers)
        mapping = (submitted or {}).get(sheet, detected)
        selects: list[str] = []
        for field in (*REQUIRED_FIELDS, *OPTIONAL_FIELDS):
            options = ["<option value=''>— not mapped —</option>"]
            options += [f"<option value='{html.escape(header, quote=True)}'{' selected' if mapping.get(field) == header else ''}>{html.escape(header)}</option>" for header in headers]
            selects.append(f"<label>{html.escape(field)}{' *' if field in REQUIRED_FIELDS else ''}<br><select name='map__{quote(sheet, safe='')}__{field}'>{''.join(options)}</select></label>")
        sample_rows = rows[:3]
        preview_head = "".join(f"<th>{html.escape(header)}</th>" for header in headers)
        preview_rows = "".join("<tr>" + "".join(f"<td>{html.escape(row.get(header, ''))}</td>" for header in headers) + "</tr>" for row in sample_rows)
        include = " checked" if (_is_mapped(headers, mapping) if ticked is None else sheet in ticked) else ""
        profile_note = "<div class='notice'><strong>Structured resource-export profile recognized.</strong> HeavyBid-style header mapping was preselected using exact supported aliases only. Review or override every mapping before audit.</div>" if profile else ""
        stand_in = detected.get("description", "")
        description_note = f"<div class='notice'><strong>Check the description.</strong> No column is named Description, so {html.escape(stand_in)} was preselected for it. If it holds item numbers, map the column that describes the work.</div>" if normalize_name(stand_in) in FALLBACK_DESCRIPTION_NAMES and mapping.get("description") == stand_in else ""
        blocks.append(f"<section class='card'><h2>Sheet: {html.escape(sheet)}</h2>{_header_note(session, sheet, headers)}{_rows_not_audited_note(session, sheet)}{_header_row_choice(session, sheet)}{profile_note}{description_note}{_unclear_columns_note(headers, mapping)}<p><label><input type='checkbox' name='include__{quote(sheet, safe='')}' value='1'{include}> Include this sheet in the audit</label></p><p>Map fields marked * for each included sheet. Sheets such as cover pages can remain excluded. Detected columns are preselected and remain editable.</p><div style='display:flex;gap:1rem;flex-wrap:wrap'>{''.join(selects)}</div><h3>Preview (first {len(sample_rows)} rows)</h3><div style='overflow:auto'><table><thead><tr>{preview_head}</tr></thead><tbody>{preview_rows}</tbody></table></div></section>")
    if empty:
        blocks.append(f"<section class='card'><p>No text or number was found in these sheets, so they are left out: {html.escape(', '.join(empty))}.</p></section>")
    return page("Map columns", f"{alert}<form action='/audit' method='post'><input type='hidden' name='token' value='{token}'>{''.join(blocks)}<p><button type='submit'>Run deterministic audit</button> <a href='/'>Cancel</a></p></form>")


def _review_row(finding: dict, state: dict[str, str]) -> str:
    finding_id = int(finding["id"])
    status_options = "".join(f"<option value='{html.escape(status, quote=True)}'{' selected' if state['status'] == status else ''}>{html.escape(status)}</option>" for status in REVIEW_STATUSES)
    cells = "".join(f"<td>{html.escape(str(finding[key]))}</td>" if key != "severity" else f"<td class='{html.escape(str(finding[key]))}'>{html.escape(str(finding[key]))}</td>" for key in ("severity", "rule_id", "sheet", "row", "field", "message", "evidence", "recommended_action"))
    return "<tr>" + cells + f"<td><select class='review-control' name='status__{finding_id}'>{status_options}</select></td><td><input class='reason' type='text' name='reason__{finding_id}' value='{html.escape(state['reason'], quote=True)}' placeholder='Reason / review note'></td></tr>"


def _reference_panel(token: str, session: dict) -> str:
    action = f"/references?token={quote(token, safe='')}"
    upload_form = f"""<form action='{action}' method='post' enctype='multipart/form-data'><p><label>Activity reference CSV <input type='file' name='activity_reference' accept='.csv'></label></p><p><label>Resource reference CSV <input type='file' name='resource_reference' accept='.csv'></label></p><p><button type='submit'>Validate against supplied references</button></p></form>"""
    results = session.get("reference_results")
    if not results:
        return f"<section class='card'><h2>Governed reference validation</h2><p>Optional. Upload an explicitly approved Activity and/or Resource reference CSV. Required columns are <code>activity_code,unit</code> or <code>resource_code,unit</code>. This check never guesses replacement codes or converts units.</p>{upload_form}</section>"
    counts = Counter(item["status"] for item in results)
    summary = " | ".join(f"{status}: {counts.get(status, 0)}" for status in REFERENCE_STATUSES)
    exceptions = [item for item in results if item["status"] != "MATCH"]
    rows = "".join(f"<tr><td class='{html.escape(item['status'])}'>{html.escape(item['status'])}</td><td>{html.escape(item['reference_type'])}</td><td>{html.escape(str(item.get('sheet', '')))}</td><td>{html.escape(str(item['source_row']))}</td><td>{html.escape(item['code'])}</td><td>{html.escape(item['reference_code'])}</td><td>{html.escape(item['reference_unit'])}</td><td>{html.escape(item['message'])}</td></tr>" for item in exceptions) or "<tr><td colspan='8'>No reference exceptions. All checked codes matched the supplied references.</td></tr>"
    sources = ", ".join(html.escape(name) for name in session.get("reference_sources", [])) or "not recorded"
    return f"""<section class='card'><h2>Governed reference validation</h2><p><strong>Supplied references:</strong> {sources}<br><strong>Results:</strong> {html.escape(summary)}</p><p>These checks use only the explicitly uploaded reference files for this temporary session. A match is not HeavyBid import approval.</p><p><a class='button' href='/export/references?token={html.escape(token, quote=True)}'>Download reference checks CSV</a></p><div style='overflow:auto'><table><thead><tr><th>Status</th><th>Type</th><th>Sheet</th><th>Row</th><th>Source code</th><th>Reference code</th><th>Reference unit</th><th>Message</th></tr></thead><tbody>{rows}</tbody></table></div><h3>Replace / rerun references</h3>{upload_form}</section>"""


def findings_page(token: str, session: dict, message: str = "") -> bytes:
    result = session["result"]
    counts = result["counts"]
    metrics = result["review_metrics"]
    dispositions = session.setdefault("dispositions", default_dispositions(result))
    disposition_counts = review_metrics(result, dispositions)
    rows = "".join(_review_row(finding, dispositions.get(int(finding["id"]), {"status": "Open", "reason": ""})) for finding in result["findings"]) or "<tr><td colspan='10'>No deterministic findings.</td></tr>"
    alert = f"<div class='notice'>{html.escape(message)}</div>" if message else ""
    review_summary = " | ".join(f"{html.escape(status)}: {disposition_counts[status]}" for status in REVIEW_STATUSES)
    return page("Audit results", f"""{alert}<div class='notice'><strong>{html.escape(metrics['status'])}.</strong> Deterministic review prompts only; this is not a bid certification.</div><section class='card'><div class='metrics'><div class='metric'><strong>{metrics['affected_rows']} / {result['rows_reviewed']}</strong><br>Affected rows ({metrics['affected_row_percent']}%)</div><div class='metric'><strong>{metrics['priority_rows']}</strong><br>Critical/high-priority rows</div><div class='metric'><strong>{metrics['finding_count']}</strong><br>Total findings</div><div class='metric'><strong>{result['score']}/100</strong><br>Legacy score</div></div><p><strong>Rows reviewed:</strong> {result['rows_reviewed']} &nbsp; <strong>Review-status score:</strong> {result['score']}/100 (legacy) &nbsp; <strong>Sheets:</strong> {html.escape(', '.join(result['sheets_reviewed']))}</p><p>Critical: {counts['Critical']} | High: {counts['High']} | Medium: {counts['Medium']} | Low: {counts['Low']}</p><p><strong>Human review:</strong> {review_summary}</p><p>{html.escape(result['score_explanation'])}</p><p><a class='button' href='/export/findings?token={token}'>Download findings CSV</a> <a class='button' href='/export/review?token={token}'>Download review CSV</a> <a class='button' href='/export/summary?token={token}'>Download management summary HTML</a> <a href='/'>Start another audit</a></p></section><section class='card'><h2>Findings review</h2><p>Review state is temporary and local to this session. It does not alter the original estimate, deterministic findings, severity, or score. Suppressed findings require a reason.</p><form action='/review' method='post'><input type='hidden' name='token' value='{html.escape(token, quote=True)}'><div style='overflow:auto'><table><thead><tr><th>Severity</th><th>Rule</th><th>Sheet</th><th>Row</th><th>Field</th><th>Finding</th><th>Evidence</th><th>Recommended action</th><th>Review status</th><th>Reason / note</th></tr></thead><tbody>{rows}</tbody></table></div><p><button type='submit'>Save review states</button></p></form></section>{_reference_panel(token, session)}""")


def _take_in_unread_upload(connection: socket.socket) -> None:
    """Read and drop what is left of an upload until the browser closes its side.

    An upload can be refused before it is read. Closing the socket then resets the
    connection, and the browser shows its own error page instead of our message.
    """
    deadline = time.monotonic() + UNREAD_UPLOAD_SECONDS
    try:
        connection.shutdown(socket.SHUT_WR)  # the answer is complete
        while (left := deadline - time.monotonic()) > 0:
            connection.settimeout(left)  # a slow upload may pause
            if not connection.recv(65_536):
                break
    except OSError:
        pass  # the browser is gone, or the time is over


class Handler(BaseHTTPRequestHandler):
    server_version = "CivilBidAuditor/0.1"

    def finish(self) -> None:
        super().finish()
        if getattr(self, "command", None) == "POST":
            _take_in_unread_upload(self.connection)

    def log_message(self, fmt: str, *args: object) -> None:
        print("[audit] " + fmt % args)

    def send_html(self, content: bytes, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _form(self) -> dict[str, list[str]]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        return parse_qs(self.rfile.read(length).decode("utf-8"), keep_blank_values=True)

    def do_GET(self) -> None:
        expire_sessions()
        parsed = urlparse(self.path)
        if parsed.path == "/":
            self.send_html(home())
            return
        if parsed.path.startswith("/export/"):
            token = parse_qs(parsed.query).get("token", [""])[0]
            with session_scope(token) as session:
                if not session or "result" not in session:
                    self.send_html(home("This temporary audit session is no longer available. Upload the file again."), HTTPStatus.NOT_FOUND)
                    return
                if parsed.path.endswith("findings"):
                    content, filename, ctype = findings_csv(session["result"]), "bid_audit_findings.csv", "text/csv; charset=utf-8"
                elif parsed.path.endswith("review"):
                    content, filename, ctype = findings_review_csv(session["result"], session.setdefault("dispositions", default_dispositions(session["result"]))), "bid_audit_review.csv", "text/csv; charset=utf-8"
                elif parsed.path.endswith("references"):
                    content, filename, ctype = reference_results_csv(session.get("reference_results", [])), "bid_audit_reference_checks.csv", "text/csv; charset=utf-8"
                elif parsed.path.endswith("summary"):
                    content, filename, ctype = management_summary_html(session["result"], session["filename"]), "bid_audit_management_summary.html", "text/html; charset=utf-8"
                else:
                    self.send_html(home("Unknown export."), HTTPStatus.NOT_FOUND)
                    return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
            return
        self.send_html(home("Page not found."), HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        expire_sessions()
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/prepare":
                name, data = read_uploaded_file(self)
                session = estimate_session(Path(name).name, data)
                token = secrets.token_urlsafe(18)
                store_session(token, session)
                self.send_html(mapping_page(token, session))
                return
            if parsed.path == "/sample":
                session = estimate_session(SAMPLE.name, SAMPLE.read_bytes())
                token = secrets.token_urlsafe(18)
                store_session(token, session)
                self.send_html(mapping_page(token, session))
                return
            if parsed.path in ("/audit", "/header-row"):
                form = self._form()
                token = form.get("token", [""])[0]
                with session_scope(token) as session:
                    if not session:
                        raise InputError("This temporary audit session expired. Upload the file again.")
                    selected: dict[str, list[dict[str, str]]] = {}
                    mappings: dict[str, dict[str, str]] = {}
                    choices: dict[str, dict[str, str]] = {}
                    for sheet, rows in session["sheets"].items():
                        encoded = quote(sheet, safe="")
                        # A submitted blank is the reviewer's "not mapped" choice and is
                        # passed to the audit; the session keeps mapped fields only.
                        submitted = {field: form.get(f"map__{encoded}__{field}") for field in (*REQUIRED_FIELDS, *OPTIONAL_FIELDS)}
                        choices[sheet] = {field: values[0] for field, values in submitted.items() if values}
                        mappings[sheet] = {field: value for field, value in choices[sheet].items() if value}
                        if form.get(f"include__{encoded}", [""])[0] == "1":
                            selected[sheet] = rows
                    try:
                        changed = _take_header_rows(session, form)
                        if changed:
                            # Nothing is audited with columns that the reviewer has not seen.
                            note = "" if parsed.path == "/header-row" else "Nothing was audited yet. The column names now come from another row: " + "; ".join(f"sheet {sheet}, row {session['header_rows'][sheet]}" for sheet in changed) + ". Check the columns, then run the audit again."
                            self.send_html(_page_after_new_header_rows(token, session, changed, mappings, selected, note), HTTPStatus.BAD_REQUEST if note else HTTPStatus.OK)
                            return
                        if parsed.path == "/header-row":
                            if not session["sheets"]:
                                raise InputError("An archived review holds no estimate rows, so no header row can be chosen.")
                            self.send_html(mapping_page(token, session, "", mappings, selected))
                            return
                        if not selected:
                            selected = _sheet_without_a_tick(session["sheets"], mappings)
                        result = audit(selected, choices)
                    except InputError as exc:
                        if not session["sheets"]:
                            raise  # an archived review has no columns to map
                        self.send_html(mapping_page(token, session, str(exc), mappings, selected or None), HTTPStatus.BAD_REQUEST)
                        return
                    session["result"] = result
                    session["audit_sheets"] = selected
                    session["mappings"] = mappings
                    session["dispositions"] = default_dispositions(session["result"])
                    session.pop("reference_results", None)
                    session.pop("reference_sources", None)
                    self.send_html(findings_page(token, session))
                return
            if parsed.path == "/review":
                form = self._form()
                token = form.get("token", [""])[0]
                with session_scope(token) as session:
                    if not session or "result" not in session:
                        raise InputError("This temporary audit session expired. Upload the file again.")
                    current = session.setdefault("dispositions", default_dispositions(session["result"]))
                    pending = {finding_id: dict(state) for finding_id, state in current.items()}
                    for finding in session["result"]["findings"]:
                        finding_id = int(finding["id"])
                        set_disposition(pending, finding_id, form.get(f"status__{finding_id}", [pending[finding_id]["status"]])[0], form.get(f"reason__{finding_id}", [pending[finding_id]["reason"]])[0])
                    session["dispositions"] = pending
                    self.send_html(findings_page(token, session, "Review states saved for this temporary local session."))
                return
            if parsed.path == "/references":
                token = parse_qs(parsed.query).get("token", [""])[0]
                uploads = read_named_uploads(self, {"activity_reference", "resource_reference"})
                if not uploads:
                    raise InputError("Choose at least one Activity or Resource reference CSV.")
                with session_scope(token) as session:
                    if not session or "result" not in session or "audit_sheets" not in session:
                        raise InputError("This temporary audit session expired. Upload the estimate again.")
                    mappings = session.get("mappings", {})
                    activity_index = resource_index = None
                    sources: list[str] = []
                    if "activity_reference" in uploads:
                        if not any(mapping.get("activity") for mapping in mappings.values()):
                            raise InputError("Activity reference was supplied, but no Activity field is mapped in the audited estimate.")
                        name, data = uploads["activity_reference"]
                        if Path(name).suffix.casefold() != ".csv":
                            raise InputError("Activity reference must be a CSV file.")
                        activity_index = build_reference_index(parse_reference_csv(data, "activity_code"), "activity_code")
                        sources.append(name)
                    if "resource_reference" in uploads:
                        if not any(mapping.get("resource_code") for mapping in mappings.values()):
                            raise InputError("Resource reference was supplied, but no Resource Code field is mapped in the audited estimate.")
                        name, data = uploads["resource_reference"]
                        if Path(name).suffix.casefold() != ".csv":
                            raise InputError("Resource reference must be a CSV file.")
                        resource_index = build_reference_index(parse_reference_csv(data, "resource_code"), "resource_code")
                        sources.append(name)
                    canonical_rows = canonicalize_export_rows(session["audit_sheets"], mappings)
                    pending_results = validate_export_rows(canonical_rows, activity_index, resource_index)
                    session["reference_results"] = pending_results
                    session["reference_sources"] = sources
                    self.send_html(findings_page(token, session, "Governed reference validation completed using the explicitly supplied CSV file(s)."))
                return
        except (InputError, ValueError) as exc:
            self.send_html(home(str(exc)), HTTPStatus.BAD_REQUEST)
            return
        self.send_html(home("Page not found."), HTTPStatus.NOT_FOUND)


def run() -> None:
    print(f"Civil Bid Readiness Auditor running at http://{HOST}:{PORT}")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()


if __name__ == "__main__":
    run()
