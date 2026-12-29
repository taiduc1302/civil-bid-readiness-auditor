"""Compare two reviews by what their estimate lines say, not by row number.

Both sides come from verified version 2 review packages. A line is recognised by item,
activity, resource, description and unit; quantity, rate and amount are its values.
A line that finds no partner is the same with another unit if nothing else fits it.
Findings and reference checks follow their line. Nothing is audited again or judged.
"""
from __future__ import annotations

import re
from bisect import bisect_left
from collections import Counter, defaultdict
from collections.abc import Callable, Hashable, Iterable
from decimal import Context
from typing import Any

from audit_engine import normalize_name, normalize_unit, number
from estimate_lines import IDENTITY_FIELDS, LINE_FIELDS, VALUE_FIELDS
from review_delta import (
    FINDING_CHANGE_TYPES,
    REFERENCE_CHANGE_TYPES,
    _finding_state,
    _lineage,
    _metadata_deltas,
    classify_finding_change,
    classify_reference_change,
)

LINE_CHANGE_TYPES = ("UNCHANGED", "CHANGED", "ADDED", "REMOVED")
# A spreadsheet stores 0.1 + 0.2 as 0.30000000000000004; 12 digits are more than an estimate has.
_TWELVE_DIGITS = Context(prec=12)
_DUPLICATE_PLACES = re.compile(r"(?s)(.*) at (\[\(.*\)\])$")
_ONE_PLACE = re.compile(r"['\"], \d+\)")

Line = dict[str, Any]
Match = tuple[int, int, bool]


def _identity_key(field: str, line: Line) -> str:
    return normalize_unit(line[field]) if field == "unit" else normalize_name(line[field])


def _value_key(text: str) -> Hashable:
    value = number(text)
    return normalize_name(text) if value is None else _TWELVE_DIGITS.plus(value)


def _by_sheet(lines: list[Line]) -> dict[str, list[Line]]:
    sheets: dict[str, list[Line]] = defaultdict(list)
    for line in lines:
        sheets[line["sheet"]].append(line)
    return dict(sheets)


def _common_fields(earlier: dict[str, str], later: dict[str, str]) -> tuple[str, ...]:
    return tuple(field for field in LINE_FIELDS if earlier.get(field) and later.get(field))


def _identities(lines: list[Line], fields: Iterable[str]) -> list[tuple[str, ...]]:
    used = [field for field in IDENTITY_FIELDS if field in fields]
    return [tuple(_identity_key(field, line) for field in used) for line in lines]


def _pair_sheets(earlier: dict[str, list[Line]], later: dict[str, list[Line]], old_maps: dict, new_maps: dict) -> list[tuple[str, str]]:
    """Sheets of one name belong together; a renamed one goes to the sheet with the most common lines.

    The sheet of a CSV export has the name of its file, so two versions seldom agree.
    """
    pairs = [(name, name) for name in earlier if name in later]
    scored = []
    for a, old in enumerate(earlier):
        for b, new in enumerate(later):
            if old in later or new in earlier:
                continue
            fields = _common_fields(old_maps[old], new_maps[new])
            common = Counter(_identities(earlier[old], fields)) & Counter(_identities(later[new], fields))
            if common:
                scored.append((-common.total(), a, b, old, new))
    taken_old, taken_new = set(), set()
    for _, _, _, old, new in sorted(scored):
        if old not in taken_old and new not in taken_new:
            pairs.append((old, new))
            taken_old.add(old)
            taken_new.add(new)
    order = list(earlier)
    return sorted(pairs, key=lambda pair: order.index(pair[0]))


def _match_lines(earlier: list[Line], later: list[Line], fields: tuple[str, ...]) -> list[Match]:
    """Pair the lines of two sheets: earlier index, later index, and whether the pair is uncertain.

    Only lines of one identity are paired. If it repeats, a line with the same values
    comes first, then one with the same neighbours (a tax line follows the line above
    it), then the order in the sheet, which is a guess and marked as such. A neighbour
    tells nothing if it is the edge of the sheet or one more of the same line.
    """
    values = [field for field in VALUE_FIELDS if field in fields]
    sides = []
    for lines in (earlier, later):
        identities = _identities(lines, fields)
        framed = [None, *identities, None]
        sides.append([
            (identities[i], tuple(_value_key(line[field]) for field in values), framed[i], framed[i + 2])
            for i, line in enumerate(lines)
        ])
    groups: dict[tuple[str, ...], tuple[list[int], list[int]]] = defaultdict(lambda: ([], []))
    for side, keys in enumerate(sides):
        for index, key in enumerate(keys):
            groups[key[0]][side].append(index)

    def neighbours(*positions: int) -> Callable[[tuple], Hashable]:
        def part(key: tuple) -> Hashable:
            found = tuple(key[position] for position in positions)
            return found if any(name not in (None, key[0]) for name in found) else None
        return part

    # Each stage names what must agree besides the identity; None leaves the line to a later stage.
    stages: tuple[tuple[str, Callable[[tuple], Hashable]], ...] = (
        ("values", lambda key: key[1:]), ("values", lambda key: key[1:3]), ("values", lambda key: key[1]),
        ("neighbours", neighbours(2, 3)), ("neighbours", neighbours(2)), ("neighbours", neighbours(3)),
        ("order", lambda key: True),
    )
    matches: list[Match] = []
    for old, new in groups.values():
        only_one = len(old) == len(new) == 1
        for kind, part in stages:
            if not old or not new:
                break
            buckets: dict[Hashable, tuple[list[int], list[int]]] = defaultdict(lambda: ([], []))
            for side, indexes in enumerate((old, new)):
                for index in indexes:
                    name = part(sides[side][index])
                    if name is not None:
                        buckets[name][side].append(index)
            found = [
                (i, j, not only_one and (kind == "order" or (kind == "neighbours" and len(a) + len(b) > 2)))
                for a, b in buckets.values() for i, j in zip(a, b)
            ]
            matches += found
            done_old, done_new = {i for i, _, _ in found}, {j for _, j, _ in found}
            old, new = [i for i in old if i not in done_old], [j for j in new if j not in done_new]
    return sorted(matches)


def _match_other_units(earlier: list[Line], later: list[Line], fields: tuple[str, ...], matches: list[Match]) -> list[Match]:
    """Pair lines that are left over and differ in their unit, if there is one such line on each side."""
    names = [field for field in fields if field != "unit"]
    left: dict[tuple[str, ...], tuple[list[int], list[int]]] = defaultdict(lambda: ([], []))
    for side, lines in enumerate((earlier, later)):
        taken = {match[side] for match in matches}
        for index, name in enumerate(_identities(lines, names)):
            if index not in taken and normalize_name(lines[index]["description"]):
                left[name][side].append(index)
    return [(old[0], new[0], False) for old, new in left.values() if len(old) == len(new) == 1]


def _moved(matches: list[Match]) -> set[int]:
    """Earlier indexes of the lines outside the longest run that kept its order."""
    ends: list[int] = []  # the smallest later index that ends a run of each length
    at: list[int] = []
    before: list[int] = []
    for position, (_, new, _) in enumerate(matches):
        length = bisect_left(ends, new)
        before.append(at[length - 1] if length else -1)
        if length == len(ends):
            ends.append(new)
            at.append(position)
        else:
            ends[length], at[length] = new, position
    kept, position = set(), at[-1] if at else -1
    while position >= 0:
        kept.add(position)
        position = before[position]
    return {old for position, (old, _, _) in enumerate(matches) if position not in kept}


def _comparable(finding: dict[str, Any] | None) -> dict[str, Any] | None:
    """Some rules list several rows; when lines shift, only their number says something."""
    if finding is None or finding["rule_id"] not in ("R003", "R008", "R015"):
        return finding
    places = _DUPLICATE_PLACES.fullmatch(finding["evidence"])
    if not places:
        return finding
    return {**finding, "evidence": f"{places[1]} at {len(_ONE_PLACE.findall(places[2]))} places"}


def _paired(earlier: list[dict], later: list[dict], key: Callable[[int, dict], Hashable]) -> list[tuple[Any, dict | None, dict | None]]:
    """Join two lists by key; several rows of one key are joined in their order."""
    joined: dict[Hashable, tuple[list[dict], list[dict]]] = defaultdict(lambda: ([], []))
    for side, rows in enumerate((earlier, later)):
        for row in rows:
            joined[key(side, row)][side].append(row)
    result = []
    for name, (old, new) in joined.items():
        for index in range(max(len(old), len(new))):
            result.append((name, old[index] if index < len(old) else None, new[index] if index < len(new) else None))
    return result


def _counts(rows: list[dict[str, Any]], names: tuple[str, ...]) -> dict[str, int]:
    found = Counter(row["change_type"] for row in rows)
    return {name: found[name] for name in names}


def compare_by_content(earlier: dict[str, Any], later: dict[str, Any]) -> dict[str, Any]:
    """Compare two archived sessions that hold estimate lines."""
    sheets = [_by_sheet(session["estimate_lines"]) for session in (earlier, later)]
    maps = [session["mappings"] for session in (earlier, later)]
    # The line that a sheet and row belong to; both sides of a pair share one number.
    place: list[dict[tuple[str, int], int]] = [{}, {}]
    line_rows: list[dict[str, Any]] = []
    sheet_pairs: list[dict[str, Any]] = []

    def add(change_type: str, old: Line | None, new: Line | None, changed: list[str], moved: bool = False, uncertain: bool = False) -> None:
        for side, line in enumerate((old, new)):
            if line is not None:
                place[side][(line["sheet"], line["row"])] = len(line_rows)
        line_rows.append({
            "change_type": change_type, "fields_changed": changed, "moved": moved, "uncertain": uncertain, "before": old, "after": new,
        })

    pairs = _pair_sheets(*sheets, *maps)
    for old_name, new_name in pairs:
        old_map, new_map = maps[0][old_name], maps[1][new_name]
        fields = _common_fields(old_map, new_map)
        sheet_pairs.append({
            "earlier": old_name, "later": new_name,
            "fields_not_compared": [field for field in LINE_FIELDS if bool(old_map.get(field)) != bool(new_map.get(field))],
        })
        old_lines, new_lines = sheets[0].pop(old_name), sheets[1].pop(new_name)
        matches = _match_lines(old_lines, new_lines, fields)
        matches = sorted(matches + _match_other_units(old_lines, new_lines, fields, matches))
        moved = _moved(matches)
        partner = {new: (old, uncertain) for old, new, uncertain in matches}
        for index, line in enumerate(new_lines):
            if index not in partner:
                add("ADDED", None, line, [])
                continue
            old, uncertain = partner[index]
            changed = ["unit"] if _identity_key("unit", old_lines[old]) != _identity_key("unit", line) else []
            changed += [field for field in VALUE_FIELDS if field in fields and _value_key(old_lines[old][field]) != _value_key(line[field])]
            add("CHANGED" if changed else "UNCHANGED", old_lines[old], line, changed, old in moved, uncertain)
        kept = {old for old, _, _ in matches}
        for index, line in enumerate(old_lines):
            if index not in kept:
                add("REMOVED", line, None, [])
    for lines in sheets[1].values():
        for line in lines:
            add("ADDED", None, line, [])
    for lines in sheets[0].values():
        for line in lines:
            add("REMOVED", line, None, [])

    later_name = {pair["earlier"]: pair["later"] for pair in sheet_pairs}

    def finding_key(side: int, finding: dict[str, Any]) -> Hashable:
        sheet, row = finding["sheet"], finding["row"]
        if row:
            return (place[side][(sheet, row)], "", finding["rule_id"], finding["field"])
        # A finding of a whole sheet stays with that sheet, also if the sheet was renamed.
        return (-1, sheet if side else later_name.get(sheet, sheet), finding["rule_id"], finding["field"])

    finding_rows = []
    for (line, _, rule_id, field), old, new in _paired(earlier["result"]["findings"], later["result"]["findings"], finding_key):
        old_review = None if old is None else _finding_state(earlier, old)
        new_review = None if new is None else _finding_state(later, new)
        change_type, evidence, review = classify_finding_change(_comparable(old), _comparable(new), old_review, new_review)
        line_change = "" if line < 0 else line_rows[line]["change_type"]
        finding_rows.append({
            "change_type": change_type, "rule_id": rule_id, "field": field,
            "cause": "whole file" if line < 0 else {"ADDED": "line added", "REMOVED": "line removed"}.get(line_change, "same line"),
            "evidence_fields_changed": evidence, "review_fields_changed": review,
            "before": old, "after": new, "before_review": old_review, "after_review": new_review,
        })

    def reference_key(side: int, check: dict[str, Any]) -> Hashable:
        return (place[side][(check["sheet"], int(check["source_row"]))], check["reference_type"])

    reference_rows = []
    for (_, reference_type), old, new in _paired(earlier["reference_results"], later["reference_results"], reference_key):
        change_type, changed = classify_reference_change(old, new)
        reference_rows.append({
            "change_type": change_type, "reference_type": reference_type, "fields_changed": changed, "before": old, "after": new,
        })

    metadata_rows, metadata_counts = _metadata_deltas(earlier, later)
    old_lineage, new_lineage = _lineage(earlier), _lineage(later)
    return {
        "comparison_format": "civil-estimate-content-comparison",
        "comparison_version": 1,
        "earlier": old_lineage,
        "later": new_lineage,
        "same_source_filename": old_lineage["source_filename"] == new_lineage["source_filename"],
        "same_package_sha256": old_lineage["package_sha256"] == new_lineage["package_sha256"],
        "sheet_pairs": sheet_pairs,
        "line_counts": _counts(line_rows, LINE_CHANGE_TYPES),
        "moved_lines": sum(row["moved"] for row in line_rows),
        "uncertain_lines": sum(row["uncertain"] for row in line_rows),
        "line_changes": line_rows,
        "finding_counts": _counts(finding_rows, FINDING_CHANGE_TYPES),
        "finding_changes": finding_rows,
        "reference_counts": _counts(reference_rows, REFERENCE_CHANGE_TYPES),
        "reference_changes": reference_rows,
        "reference_metadata_counts": metadata_counts,
        "reference_metadata_changes": metadata_rows,
        "session_created": False,
        "re_audit_performed": False,
        "correctness_inferred": False,
        "readiness_inferred": False,
        "heavybid_import_validated": False,
    }
