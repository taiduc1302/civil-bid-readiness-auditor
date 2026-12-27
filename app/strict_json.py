"""Strict JSON reading for evidence members whose content is certified afterwards."""
from __future__ import annotations

import json
from typing import Any


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"it repeats the key {key[:80]}")
        result[key] = value
    return result


def load_json_object(data: bytes, label: str) -> dict[str, Any]:
    """Return one JSON object or raise ValueError starting with ``label``.

    ``json.loads`` keeps the last of two equal keys and raises RecursionError on
    extreme nesting; both would let contradictory or hostile evidence through.
    """
    try:
        value = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object)
    except RecursionError as exc:
        raise ValueError(f"{label} is nested too deeply.") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"{label} is not valid JSON.") from exc
    except UnicodeDecodeError as exc:
        raise ValueError(f"{label} is not UTF-8 text.") from exc
    except ValueError as exc:
        raise ValueError(f"{label} is not usable: {exc}.") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} must contain a JSON object.")
    return value
