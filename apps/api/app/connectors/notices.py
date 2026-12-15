"""The licence notice shown with a live source's text: the source register's, when served.

Every evidence entry and every signal's provenance keeps the publisher, notice and licence
link as they stood when the item was collected. That copy cannot be relied on to show the
right notice: a finding seen again keeps its old card, so a notice corrected in the register
would never reach it. The register (:class:`~app.connectors.sources.SourceRecord`) is
therefore read each time the text is served, and the stored copy is only the fallback, for a
source the register no longer names (or names without a settled notice).

Why not rewrite the stored copies instead: that would be a write across every tenant for each
correction, racing scout runs, takedowns and retention, and one missed run would leave a wrong
notice standing. Here nothing is written. A takedown and retention act on the stored entries
as before, and whatever they removed has no entry left to carry a notice.

The register is global, public and the same for every tenant. Callers pass in only entries and
provenance they have already scoped to the tenant.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.connectors.sources import SourceRecord
from app.connectors.takedown import known_sources


def source_notice(source_key: str, stored: Mapping[str, Any]) -> dict[str, str | None]:
    """``publisher``, ``attribution`` and ``licence_url`` to show for ``source_key`` now."""
    return _notice(_register().get(source_key), stored)


def with_current_notices(evidence: Any) -> Any:
    """Observed evidence with each live entry's notice as :func:`source_notice` gives it.

    New entries, never the stored ones changed in place. Evidence without a live entry
    (fixture and simulated data) is returned as it is, and the register is not read."""
    if not isinstance(evidence, list) or not any(_live(e) for e in evidence):
        return evidence
    register = _register()
    return [
        {**e, **_notice(register.get(e["source_key"]), e)} if _live(e) else e for e in evidence
    ]


def _live(entry: Any) -> bool:
    key = entry.get("source_key") if isinstance(entry, dict) else None
    return isinstance(key, str) and bool(key)


def _register() -> dict[str, SourceRecord]:
    return {s.source_key: s for s in known_sources()}


def _notice(record: SourceRecord | None, stored: Mapping[str, Any]) -> dict[str, str | None]:
    # The three values always come from one place: a corrected notice is never paired with
    # the old link. A record that does not settle its notice is no correction.
    if record is not None and not record.notice_problems():
        return {
            "publisher": record.publisher,
            "attribution": None if record.notice_not_required else record.attribution,
            "licence_url": record.licence_url,
        }
    return {k: stored.get(k) or None for k in ("publisher", "attribution", "licence_url")}
