"""Explicit render context for public runtime feature composition.

User-visible page titles are presentation text and must never decide whether
review-only controls are installed.  A small ContextVar carries stable internal
page identity through the shared page-renderer wrapper chain instead.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator

PAGE_KIND_GENERIC = "generic"
PAGE_KIND_REVIEW_FINDINGS = "review_findings"

_PAGE_KIND: ContextVar[str] = ContextVar("civil_estimate_review_page_kind", default=PAGE_KIND_GENERIC)


_VIEW_QUERY: ContextVar[str] = ContextVar("civil_estimate_review_view_query", default="")


def current_view_query() -> str:
    """Return the findings/reference view of the review page currently being rendered."""
    return _VIEW_QUERY.get()


def current_page_kind() -> str:
    """Return the stable internal identity of the page currently being rendered."""
    return _PAGE_KIND.get()


@contextmanager
def page_context(kind: str, view_query: str = "") -> Iterator[None]:
    """Temporarily set explicit page identity and view for nested renderer wrappers."""
    value = str(kind or PAGE_KIND_GENERIC)
    token = _PAGE_KIND.set(value)
    view_token = _VIEW_QUERY.set(str(view_query or ""))
    try:
        yield
    finally:
        _VIEW_QUERY.reset(view_token)
        _PAGE_KIND.reset(token)
