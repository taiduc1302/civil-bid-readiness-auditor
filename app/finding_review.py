"""Human review/disposition controls for deterministic audit findings."""
from __future__ import annotations

import csv
import io
from typing import Any

REVIEW_STATUSES = (
    "Open",
    "Reviewed",
    "Accepted",
    "Needs correction",
    "Suppressed",
)

# Longest reason that still fits one CSV field in review.csv: Python's CSV reader
# accepts 131,072 characters and the spreadsheet guard may add one apostrophe.
MAX_REVIEW_REASON_CHARS = 131_071


def default_dispositions(result: dict[str, Any]) -> dict[int, dict[str, str]]:
    return {int(f["id"]): {"status": "Open", "reason": ""} for f in result.get("findings", [])}


def validate_disposition(status: str, reason: str = "") -> tuple[str, str]:
    status = str(status or "").strip()
    reason = str(reason or "").strip()
    if status not in REVIEW_STATUSES:
        raise ValueError(f"Unsupported review status: {status}")
    if status == "Suppressed" and not reason:
        raise ValueError("Suppressed findings require a review reason.")
    return status, reason


def require_storable_reason(reason: str) -> None:
    """Refuse a newly entered reason that the review package could not hold."""
    if len(reason) > MAX_REVIEW_REASON_CHARS:
        raise ValueError(
            f"A review reason can hold at most {MAX_REVIEW_REASON_CHARS:,} characters; this one has {len(reason):,}."
        )


def set_disposition(dispositions: dict[int, dict[str, str]], finding_id: int, status: str, reason: str = "") -> None:
    finding_id = int(finding_id)
    if finding_id not in dispositions:
        raise ValueError(f"Unknown finding id: {finding_id}")
    status, reason = validate_disposition(status, reason)
    require_storable_reason(reason)
    dispositions[finding_id] = {"status": status, "reason": reason}


def _checked_states(result: dict[str, Any], dispositions: dict[int, dict[str, str]]) -> dict[int, dict[str, str]]:
    """Validate every supplied review record before it becomes a count or an export."""
    states = default_dispositions(result)
    for finding_id, state in dispositions.items():
        if finding_id not in states:
            raise ValueError(f"Unknown finding id: {finding_id}")
        status, reason = validate_disposition(state.get("status", ""), state.get("reason", ""))
        states[finding_id] = {"status": status, "reason": reason}
    return states


def review_metrics(result: dict[str, Any], dispositions: dict[int, dict[str, str]]) -> dict[str, int]:
    counts = {status: 0 for status in REVIEW_STATUSES}
    states = _checked_states(result, dispositions)
    for finding in result.get("findings", []):
        state = states[int(finding["id"])]
        counts[state["status"]] += 1
    return counts


def findings_review_csv(result: dict[str, Any], dispositions: dict[int, dict[str, str]]) -> bytes:
    def safe(value: Any) -> str:
        text = str(value)
        return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text

    fields = [
        "id", "severity", "rule_id", "sheet", "row", "field", "message",
        "evidence", "recommended_action", "review_status", "review_reason",
    ]
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=fields)
    writer.writeheader()
    states = _checked_states(result, dispositions)
    for finding in result.get("findings", []):
        state = states[int(finding["id"])]
        row = {key: finding.get(key, "") for key in fields if key in finding}
        row["review_status"] = state["status"]
        row["review_reason"] = state["reason"]
        writer.writerow({field: safe(row.get(field, "")) for field in fields})
    return out.getvalue().encode("utf-8")
