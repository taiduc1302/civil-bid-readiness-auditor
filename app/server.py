"""Public server entrypoint with Civil Estimate Review Auditor review UX.

The tested runtime remains in ``server_legacy``. Public feature installers are
assembled explicitly by ``runtime_composition``; onboarding/content imports do
not decide runtime behavior. Review-only renderer augmentation uses stable
internal page identity rather than user-visible page titles.
"""
from __future__ import annotations

import html
from http import HTTPStatus
from urllib.parse import parse_qs, quote, urlencode, urlparse

import server_legacy as _server
from server_legacy import *  # noqa: F401,F403 - compatibility re-export
from archived_review import ARCHIVED_REVIEW_SESSION_MODE, archived_session_context
from demo_kit import reference_fixture, structured_estimate
from estimate_lines import has_estimate_lines
from runtime_composition import compose_public_runtime
from runtime_context import PAGE_KIND_REVIEW_FINDINGS, page_context

# One explicit startup/composition boundary replaces onboarding import side
# effects. Installers remain idempotent so tests/import reloads stay safe.
compose_public_runtime()
# The star import above bound ``page`` before the features wrapped it.
page = _server.page

from onboarding import guide_body
from package_verification import read_package_upload, verification_page_body
from reference_metadata import reference_review_csv
from reference_session import parse_reference_multipart, reference_panel, validate_reference_submission
from review_filters import (
    GROUP_OPTIONS,
    SEVERITY_FILTERS,
    SORT_OPTIONS,
    filter_findings,
    filter_options,
    group_findings,
    sort_findings,
)
from review_guidance import review_attention_summary
from review_package import build_review_package, verify_review_package
from review_view_context import view_filters

_LEGACY_TITLE = b"Civil Bid Readiness Auditor"
_PUBLIC_TITLE = b"Civil Estimate Review Auditor"
_original_home = _server.home
_FINDING_VIEW_KEYS = ("severity", "review_status", "rule_id", "sheet", "q", "sort_by", "group_by")
_REFERENCE_VIEW_KEYS = ("ref_status", "ref_type", "ref_q", "ref_sort", "ref_group")
_ACCESSIBILITY_STYLE = """
<style>
.skip-links{margin:0 0 12px}.skip-links a{margin-right:12px}
a:focus-visible,button:focus-visible,input:focus-visible,select:focus-visible{outline:3px solid currentColor;outline-offset:2px}
.group-row th{background:#dfe8ee;font-size:14px;padding:9px}.visually-helpful{font-size:12px;color:#4a5560}
caption{text-align:left;font-weight:bold;padding:8px 0}
</style>
"""


def home(message: str = "") -> bytes:
    content = _original_home(message).replace(_LEGACY_TITLE, _PUBLIC_TITLE)
    extra = b"""
<section class='card'><h2>New here?</h2><p>Use a fictional walkthrough to learn mapping, review views, dispositions, governed reference evidence, and review-package export without using live project data.</p><p><a class='button' href='/guide'>Open fictional onboarding walkthrough</a></p></section>
<section class='card'><h2>Verify a review package</h2><p>Check a previously exported review-package ZIP for recorded structure and SHA-256 integrity. Verification is read-only and does not restore a session.</p><p><a class='button' href='/verify-package'>Verify review package ZIP</a></p></section>
"""
    return content.replace(b"</main>", extra + b"</main>", 1)


def guide_page() -> bytes:
    return _server.page("Fictional onboarding walkthrough", guide_body())


def package_verification_page(result: dict | None = None, filename: str = "", error: str = "") -> bytes:
    return _server.page("Review package verification", verification_page_body(result, filename, error))


def _render_review_page(title: str, body: str, view_query: str = "") -> bytes:
    """Render one findings/review page under stable internal page identity."""
    with page_context(PAGE_KIND_REVIEW_FINDINGS, view_query):
        return _server.page(title, body)


_server.home = home
_server._reference_panel = reference_panel


def _selected(value: str, current: str) -> str:
    return " selected" if value == current else ""


def _hidden_view_inputs(values: dict[str, str], keys: tuple[str, ...]) -> str:
    return "".join(
        f"<input type='hidden' name='{html.escape(key, quote=True)}' value='{html.escape(str(values.get(key, '')), quote=True)}'>"
        for key in keys
        if values.get(key, "") != ""
    )


def _result_url(token: str, current: dict[str, str] | None = None, **overrides: str) -> str:
    query = {"token": token}
    if current:
        query.update({key: value for key, value in current.items() if value})
    for key, value in overrides.items():
        if value:
            query[key] = value
        else:
            query.pop(key, None)
    return "/results?" + urlencode(query)


def _archived_review_panel(session: dict) -> tuple[str, str, str]:
    if session.get("session_mode") != ARCHIVED_REVIEW_SESSION_MODE:
        return "", "Audit results", "Start another audit"
    context = archived_session_context(session)
    if context is None:
        return "", "Archived review snapshot", "Start a new source-backed audit"
    package_name = html.escape(str(context.get("source_package_filename", "") or "review-package.zip"))
    package_sha = html.escape(str(context.get("source_package_sha256", "") or ""))
    source_mode = html.escape(str(context.get("source_package_session_mode", "") or "legacy_package_v1_unspecified"))
    panel = f"""
<section class='card' id='archived-provenance' aria-labelledby='archived-provenance-heading'>
<h2 id='archived-provenance-heading'>Archived review snapshot — continuation only</h2>
<div class='notice'><strong>This is not a restored or re-audited estimate.</strong> The temporary session contains archived findings, human dispositions, and recorded reference evidence only. Original estimate/reference bytes are absent.</div>
<p><strong>Source package:</strong> {package_name}<br><strong>Source package SHA-256:</strong> <code>{package_sha}</code><br><strong>Source package session mode:</strong> <code>{source_mode}</code></p>
<p><strong>Editable scope:</strong> human finding dispositions and notes only. Filters, sorting, grouping, and snapshot re-export remain available.</p>
<p><strong>Unavailable from this snapshot:</strong> column remapping, deterministic estimate re-audit, governed-reference rerun/replacement, editable audit restoration, or proof that current project files still match the archived source.</p>
<p>A true re-audit requires the original estimate bytes to be uploaded again through the normal audit flow, with any required governed reference bytes supplied again. That creates a new source-backed audit rather than restoring this archived session.</p>
</section>"""
    return panel, "Archived review snapshot", "Start a new source-backed audit"


def _filter_controls(token: str, result: dict, filters: dict[str, str], visible: int) -> str:
    options = filter_options(result)
    severity_options = "".join(
        f"<option value='{html.escape(value, quote=True)}'{_selected(value, filters['severity'])}>{html.escape(value or 'All severities')}</option>"
        for value in SEVERITY_FILTERS
    )
    review_options = "<option value=''>All review states</option>" + "".join(
        f"<option value='{html.escape(value, quote=True)}'{_selected(value, filters['review_status'])}>{html.escape(value)}</option>"
        for value in REVIEW_STATUSES
    )
    rule_options = "<option value=''>All rules</option>" + "".join(
        f"<option value='{html.escape(value, quote=True)}'{_selected(value, filters['rule_id'])}>{html.escape(value)}</option>"
        for value in options["rules"]
    )
    sheet_options = "<option value=''>All sheets</option>" + "".join(
        f"<option value='{html.escape(value, quote=True)}'{_selected(value, filters['sheet'])}>{html.escape(value)}</option>"
        for value in options["sheets"]
    )
    sort_labels = {
        "priority": "Priority / severity",
        "source": "Source sheet / row",
        "rule": "Rule",
        "sheet": "Sheet",
        "review_status": "Review status",
    }
    group_labels = {"": "No grouping", "sheet": "Sheet", "rule": "Rule", "review_status": "Review status"}
    sort_options = "".join(
        f"<option value='{value}'{_selected(value, filters['sort_by'])}>{html.escape(sort_labels[value])}</option>"
        for value in SORT_OPTIONS
    )
    group_options = "".join(
        f"<option value='{value}'{_selected(value, filters['group_by'])}>{html.escape(group_labels[value])}</option>"
        for value in GROUP_OPTIONS
    )
    quick = " ".join(
        [
            f"<a href='{_result_url(token, filters, severity='', review_status='', rule_id='', sheet='', q='')}'>All</a>",
            f"<a href='{_result_url(token, filters, severity='Priority', review_status='', rule_id='', sheet='', q='')}'>Priority</a>",
            f"<a href='{_result_url(token, filters, severity='', review_status='Open', rule_id='', sheet='', q='')}'>Open</a>",
            f"<a href='{_result_url(token, filters, severity='', review_status='Needs correction', rule_id='', sheet='', q='')}'>Needs correction</a>",
            f"<a href='{_result_url(token, filters, severity='', review_status='Suppressed', rule_id='', sheet='', q='')}'>Suppressed</a>",
        ]
    )
    total = len(result.get("findings", []))
    reference_hidden = _hidden_view_inputs(filters, _REFERENCE_VIEW_KEYS)
    reset_url = _result_url(
        token,
        filters,
        severity="",
        review_status="",
        rule_id="",
        sheet="",
        q="",
        sort_by="priority",
        group_by="",
    )
    return f"""<section class='card' id='filters' tabindex='-1' aria-labelledby='filters-heading'><h2 id='filters-heading'>Review filters and view</h2><p><strong>Visible:</strong> {visible} of {total} findings. Filtering, sorting, and grouping change only this view; findings and saved review state are unchanged.</p><p><strong>Quick views:</strong> {quick}</p><form action='/results' method='get'><input type='hidden' name='token' value='{html.escape(token, quote=True)}'>{reference_hidden}<div style='display:flex;gap:1rem;flex-wrap:wrap'><label>Severity<br><select name='severity'>{severity_options}</select></label><label>Review status<br><select name='review_status'>{review_options}</select></label><label>Rule<br><select name='rule_id'>{rule_options}</select></label><label>Sheet<br><select name='sheet'>{sheet_options}</select></label><label>Search<br><input type='search' name='q' value='{html.escape(filters['q'], quote=True)}' placeholder='message, evidence, row, note'></label><label>Sort by<br><select name='sort_by'>{sort_options}</select></label><label>Group by<br><select name='group_by'>{group_options}</select></label></div><p><button type='submit'>Apply view</button> <a href='{reset_url}'>Reset findings view</a></p></form></section>"""


def _attention_panel(token: str, summary: dict, filters: dict[str, str]) -> str:
    open_url = _result_url(token, filters, severity="", review_status="Open", rule_id="", sheet="", q="")
    correction_url = _result_url(token, filters, severity="", review_status="Needs correction", rule_id="", sheet="", q="")
    reference_url = _result_url(token, filters, ref_status="Exceptions", ref_type="", ref_q="") + "#references"
    return f"""<section class='card' id='attention' tabindex='-1' aria-labelledby='attention-heading'>
<h2 id='attention-heading'>Review attention summary</h2>
<div class='metrics'>
<div class='metric'><strong>{summary['open_count']}</strong><br>Open findings</div>
<div class='metric'><strong>{summary['needs_correction_count']}</strong><br>Needs correction</div>
<div class='metric'><strong>{summary['reference_exception_count']}</strong><br>Reference exceptions</div>
</div>
<p>{html.escape(summary['finding_message'])}</p>
<p>{html.escape(summary['reference_message'])}</p>
<p><a href='{open_url}'>View Open findings</a> &nbsp; <a href='{correction_url}'>View Needs correction</a> &nbsp; <a href='{reference_url}'>View reference exceptions</a></p>
<p class='visually-helpful'>These counts describe the current review state only. They do not establish estimator approval, reference authority, or bid readiness.</p>
</section>"""


def _lines_package_panel(token: str) -> str:
    return f"""<section class='card' id='lines-package'><h2>To compare with another version of the estimate</h2><p>This package also holds every audited line with its quantity, rate and amount. Two such packages can be compared line by line on the Review Delta page, also after rows were inserted or moved. Share it only with people who may see the prices; the ordinary review package holds the findings only.</p><p><a class='button' href='/export/package?token={html.escape(quote(token, safe=''), quote=True)}&amp;lines=1'>Download package with estimate lines</a></p></section>"""


def _render_review_rows(groups, dispositions: dict[int, dict[str, str]]) -> str:
    parts: list[str] = []
    has_grouping = len(groups) > 1 or (groups and groups[0][0])
    for label, findings in groups:
        if has_grouping and label:
            parts.append(
                f"<tr class='group-row'><th colspan='10' scope='rowgroup'>"
                f"{html.escape(label)} <span class='visually-helpful'>({len(findings)} finding{'s' if len(findings) != 1 else ''})</span></th></tr>"
            )
        for finding in findings:
            finding_id = int(finding["id"])
            row = _server._review_row(
                finding,
                dispositions.get(finding_id, {"status": "Open", "reason": ""}),
            ).replace("<tr>", f"<tr id='finding-{finding_id}'>", 1)
            parts.append(row)
    return "".join(parts) or "<tr><td colspan='10'>No findings match the current filters. The underlying audit result is unchanged.</td></tr>"


def findings_page(token: str, session: dict, message: str = "", filters: dict[str, str] | None = None) -> bytes:
    result = session["result"]
    dispositions = session.setdefault("dispositions", _server.default_dispositions(result))
    incoming = filters or {}
    filters = {
        "severity": str(incoming.get("severity", "") or ""),
        "review_status": str(incoming.get("review_status", "") or ""),
        "rule_id": str(incoming.get("rule_id", "") or ""),
        "sheet": str(incoming.get("sheet", "") or ""),
        "q": str(incoming.get("q", "") or ""),
        "sort_by": str(incoming.get("sort_by", "priority") or "priority"),
        "group_by": str(incoming.get("group_by", "") or ""),
        "ref_status": str(incoming.get("ref_status", "Exceptions") or "Exceptions"),
        "ref_type": str(incoming.get("ref_type", "") or ""),
        "ref_q": str(incoming.get("ref_q", "") or ""),
        "ref_sort": str(incoming.get("ref_sort", "status") or "status"),
        "ref_group": str(incoming.get("ref_group", "") or ""),
    }
    visible_findings = filter_findings(
        result,
        dispositions,
        severity=filters["severity"],
        review_status=filters["review_status"],
        rule_id=filters["rule_id"],
        sheet=filters["sheet"],
        text=filters["q"],
    )
    ordered_findings = sort_findings(visible_findings, dispositions, filters["sort_by"])
    grouped_findings = group_findings(ordered_findings, dispositions, filters["group_by"])

    counts = result["counts"]
    metrics = result["review_metrics"]
    disposition_counts = _server.review_metrics(result, dispositions)
    attention = review_attention_summary(result, dispositions, session.get("reference_results", []))
    attention_html = _attention_panel(token, attention, filters)
    rows = _render_review_rows(grouped_findings, dispositions)
    alert = f"<div class='notice'>{html.escape(message)}</div>" if message else ""
    archived_panel, page_title, start_audit_label = _archived_review_panel(session)
    review_summary = " | ".join(f"{html.escape(status)}: {disposition_counts[status]}" for status in REVIEW_STATUSES)
    controls = _filter_controls(token, result, filters, len(visible_findings))
    finding_view = {key: filters[key] for key in _FINDING_VIEW_KEYS}
    reference_view = {key: filters[key] for key in _REFERENCE_VIEW_KEYS}
    reference_html = reference_panel(token, session, view=reference_view, preserve=finding_view).replace(
        "<section class='card'>",
        "<section class='card' id='references' tabindex='-1' aria-labelledby='references-heading'>",
        1,
    ).replace("<h2>Governed reference validation</h2>", "<h2 id='references-heading'>Governed reference validation</h2>", 1)
    navigation = "<nav class='skip-links' aria-label='Review page navigation'><a href='#attention'>Skip to attention summary</a><a href='#filters'>Skip to filters</a><a href='#findings'>Skip to findings</a><a href='#references'>Skip to references</a></nav>"
    body = f"""{_ACCESSIBILITY_STYLE}{navigation}{alert}{archived_panel}<div class='notice'><strong>{html.escape(metrics['status'])}.</strong> Deterministic review prompts only; this is not a bid certification.</div><section class='card'><div class='metrics'><div class='metric'><strong>{metrics['affected_rows']} / {result['rows_reviewed']}</strong><br>Affected rows ({metrics['affected_row_percent']}%)</div><div class='metric'><strong>{metrics['priority_rows']}</strong><br>Critical/high-priority rows</div><div class='metric'><strong>{metrics['finding_count']}</strong><br>Total findings</div><div class='metric'><strong>{result['score']}/100</strong><br>Legacy score</div></div><p><strong>Rows reviewed:</strong> {result['rows_reviewed']} &nbsp; <strong>Review-status score:</strong> {result['score']}/100 (legacy) &nbsp; <strong>Sheets:</strong> {html.escape(', '.join(result['sheets_reviewed']))}</p><p>Critical: {counts['Critical']} | High: {counts['High']} | Medium: {counts['Medium']} | Low: {counts['Low']}</p><p><strong>Human review:</strong> {review_summary}</p><p>{html.escape(result['score_explanation'])}</p><p><a class='button' href='/export/package?token={token}'>Download review package ZIP</a> <a class='button' href='/export/findings?token={token}'>Download findings CSV</a> <a class='button' href='/export/review?token={token}'>Download review CSV</a> <a class='button' href='/export/summary?token={token}'>Download management summary HTML</a> <a href='/'>{html.escape(start_audit_label)}</a></p></section>{attention_html}{controls}<section class='card' id='findings' tabindex='-1' aria-labelledby='findings-heading'><h2 id='findings-heading'>Findings review</h2><p>Review state is temporary and local to this session. It does not alter the original estimate, deterministic findings, severity, or score. Suppressed findings require a reason.</p><form action='/review' method='post'><input type='hidden' name='token' value='{html.escape(token, quote=True)}'><div style='overflow:auto'><table aria-describedby='findings-caption'><caption id='findings-caption'>Visible deterministic findings and human review controls</caption><thead><tr><th>Severity</th><th>Rule</th><th>Sheet</th><th>Row</th><th>Field</th><th>Finding</th><th>Evidence</th><th>Recommended action</th><th>Review status</th><th>Reason / note</th></tr></thead><tbody>{rows}</tbody></table></div><p><button type='submit'>Save visible review states</button> <a href='#filters'>Back to filters</a></p></form></section>{reference_html}"""
    totals = result.get("item_totals")
    if totals and totals["items_with_lines"]:
        left_out = "" if totals["compared"] == totals["items_with_lines"] else " An item is left out if it has no total, if a line has no price or if two rows could be its total."
        body = body.replace("<p><strong>Human review:</strong>", f"<p><strong>Item totals compared with their lines:</strong> {totals['compared']} of {totals['items_with_lines']}.{left_out}</p><p><strong>Human review:</strong>", 1)
    if has_estimate_lines(session):
        body = body.replace("<section class='card' id='attention'", _lines_package_panel(token) + "<section class='card' id='attention'", 1)
    view_query = urlencode({key: value for key, value in filters.items() if value})
    return _render_review_page(page_title, body, view_query)


_server.findings_page = findings_page


_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _loopback_authority(value: str) -> bool:
    """Return True only for a syntactically valid loopback HTTP authority."""
    value = (value or "").strip()
    if not value or any(character.isspace() for character in value):
        return False
    try:
        parsed = urlparse(f"//{value}")
        _ = parsed.port
    except ValueError:
        return False
    if parsed.username is not None or parsed.password is not None or not parsed.hostname:
        return False
    return parsed.hostname.casefold().rstrip(".") in _LOOPBACK_HOSTS


def _loopback_origin(value: str) -> bool:
    """Accept only explicit HTTP(S) origins whose host is loopback."""
    value = (value or "").strip()
    if not value:
        return True
    try:
        parsed = urlparse(value)
        _ = parsed.port
    except ValueError:
        return False
    if parsed.scheme.casefold() not in {"http", "https"}:
        return False
    if parsed.username is not None or parsed.password is not None or not parsed.hostname:
        return False
    return parsed.hostname.casefold().rstrip(".") in _LOOPBACK_HOSTS


def _request_metadata_is_local(headers) -> bool:
    """Reject DNS-rebinding/cross-site browser requests before route handling."""
    if not _loopback_authority(headers.get("Host", "")):
        return False
    fetch_site = (headers.get("Sec-Fetch-Site", "") or "").strip().casefold()
    if fetch_site == "cross-site":
        return False
    origin = headers.get("Origin")
    if origin is not None and not _loopback_origin(origin):
        return False
    return True


class Handler(_server.Handler):
    def _reject_nonlocal_request(self) -> bool:
        if _request_metadata_is_local(self.headers):
            return False
        self.send_html(
            _server.page(
                "Local request rejected",
                "<div class='error'>This local-only auditor accepts requests only from loopback browser origins.</div>",
            ),
            HTTPStatus.FORBIDDEN,
        )
        return True

    def do_GET(self) -> None:
        if self._reject_nonlocal_request():
            return
        parsed = urlparse(self.path)
        if parsed.path == "/guide":
            self.send_html(guide_page())
            return
        if parsed.path == "/verify-package":
            self.send_html(package_verification_page())
            return
        if parsed.path in ("/demo/reference/activity", "/demo/reference/resource"):
            role = parsed.path.rsplit("/", 1)[-1]
            try:
                filename, content = reference_fixture(role)
            except ValueError:
                self.send_html(home("Unknown fictional reference fixture."), HTTPStatus.NOT_FOUND)
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
            return
        if parsed.path == "/export/references":
            _server.expire_sessions()
            token = parse_qs(parsed.query).get("token", [""])[0]
            with _server.session_scope(token) as session:
                if not session or "result" not in session:
                    self.send_html(home("This temporary audit session is no longer available. Upload the file again."), HTTPStatus.NOT_FOUND)
                    return
                content = reference_review_csv(session.get("reference_results", []), session.get("reference_metadata", []))
                filename = "bid_audit_reference_checks.csv"
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
            return
        if parsed.path == "/export/package":
            _server.expire_sessions()
            token = parse_qs(parsed.query).get("token", [""])[0]
            with _server.session_scope(token) as session:
                if not session or "result" not in session:
                    self.send_html(home("This temporary audit session is no longer available. Upload the file again."), HTTPStatus.NOT_FOUND)
                    return
                try:
                    content, filename = build_review_package(session, with_lines=parse_qs(parsed.query).get("lines", [""])[0] == "1")
                except ValueError as exc:
                    back = html.escape(f"/results?token={quote(token, safe='')}", quote=True)
                    self.send_html(
                        _server.page(
                            "Review package not exported",
                            f"<div class='error'>{html.escape(str(exc))}</div><p><a href='{back}'>Return to review</a></p>",
                        ),
                        HTTPStatus.BAD_REQUEST,
                    )
                    return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
            return
        if parsed.path == "/results":
            _server.expire_sessions()
            query = parse_qs(parsed.query, keep_blank_values=True)
            token = query.get("token", [""])[0]
            with _server.session_scope(token) as session:
                if not session or "result" not in session:
                    self.send_html(home("This temporary audit session is no longer available. Upload the file again."), HTTPStatus.NOT_FOUND)
                    return
                filters = {
                    "severity": query.get("severity", [""])[0],
                    "review_status": query.get("review_status", [""])[0],
                    "rule_id": query.get("rule_id", [""])[0],
                    "sheet": query.get("sheet", [""])[0],
                    "q": query.get("q", [""])[0],
                    "sort_by": query.get("sort_by", ["priority"])[0],
                    "group_by": query.get("group_by", [""])[0],
                    "ref_status": query.get("ref_status", ["Exceptions"])[0],
                    "ref_type": query.get("ref_type", [""])[0],
                    "ref_q": query.get("ref_q", [""])[0],
                    "ref_sort": query.get("ref_sort", ["status"])[0],
                    "ref_group": query.get("ref_group", [""])[0],
                }
                rendered = findings_page(token, session, filters=filters)
            self.send_html(rendered)
            return
        super().do_GET()

    def do_POST(self) -> None:
        if self._reject_nonlocal_request():
            return
        parsed = urlparse(self.path)
        if parsed.path == "/sample-structured":
            filename, data = structured_estimate()
            session = _server.estimate_session(filename, data)
            token = _server.secrets.token_urlsafe(18)
            _server.store_session(token, session)
            self.send_html(_server.mapping_page(token, session))
            return
        if parsed.path == "/verify-package":
            try:
                message = _server._multipart_message(self)
                filename, payload = read_package_upload(message)
                verified = verify_review_package(payload)
                self.send_html(package_verification_page(verified, filename))
            except (InputError, ValueError) as exc:
                self.send_html(package_verification_page(error=str(exc)), HTTPStatus.BAD_REQUEST)
            return
        if parsed.path == "/references":
            _server.expire_sessions()
            try:
                token = parse_qs(parsed.query).get("token", [""])[0]
                message = _server._multipart_message(self)
                uploads, revisions = parse_reference_multipart(message)
                with _server.session_scope(token) as session:
                    if not session or "result" not in session or "audit_sheets" not in session:
                        raise InputError("This temporary audit session expired. Upload the estimate again.")
                    pending = validate_reference_submission(session, uploads, revisions)
                    session.update(pending)
                    rendered = findings_page(
                        token,
                        session,
                        "Governed reference validation completed using the explicitly supplied CSV file(s). Evidence metadata was recorded for this temporary session.",
                        filters=view_filters(parsed.query),
                    )
                self.send_html(rendered)
            except (InputError, ValueError) as exc:
                self.send_html(home(str(exc)), HTTPStatus.BAD_REQUEST)
            return
        super().do_POST()


def run() -> None:
    print(f"Civil Estimate Review Auditor running at http://{HOST}:{PORT}")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()


_server.run = run


if __name__ == "__main__":
    run()
