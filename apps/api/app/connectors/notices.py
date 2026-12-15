"""The licence notice shown with a live source's text: the source register's, when served.

Every evidence entry and every signal's provenance keeps the publisher, notice and licence
link as they stood when the item was collected. That copy cannot be relied on to show the
right notice: a finding seen again keeps its old card, so a notice corrected in the register
would never reach it. The register (:class:`~app.connectors.sources.SourceRecord`) is
therefore read each time the text is served, and the stored copy is only the fallback, for a
source the register no longer names, or names without a settled notice or a standing approval.
A source that is merely disabled or taken down keeps its register notice: its approval stands.

Why not rewrite the stored copies instead: that would be a write across every tenant for each
correction, racing scout runs, takedowns and retention, and one missed run would leave a wrong
notice standing. Here nothing is written. A takedown and retention act on the stored entries
as before, and whatever they removed has no entry left to carry a notice.

The register is global, public and the same for every tenant. Callers pass in only entries and
provenance they have already scoped to the tenant.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from sqlalchemy import ColumnElement, select
from sqlalchemy.orm import Session

from app.connectors.sources import SourceRecord
from app.connectors.takedown import known_sources
from app.signals.models import NormalizedSignal


def signal_sources(
    db: Session, signal_ids: Iterable[str], *, scope: ColumnElement[bool]
) -> dict[str, dict[str, str | None]]:
    """``normalized signal id -> {publisher, attribution, licence_url}`` to show now, for text
    that names its signal but not its source (intelligence records).

    ``scope`` is the caller's tenant condition on ``NormalizedSignal``, so an id alone never
    reaches another tenant's signal. A signal from no live source is absent from the result."""
    rows = db.execute(
        select(
            NormalizedSignal.id, NormalizedSignal.source_key, NormalizedSignal.ingest_metadata
        ).where(
            scope,
            NormalizedSignal.id.in_(set(signal_ids)),
            NormalizedSignal.source_key.is_not(None),
        )
    ).all()
    register = _register() if rows else {}
    return {r.id: _notice(register.get(r.source_key), _provenance(r)) for r in rows}


def with_current_notices(evidence: Any) -> Any:
    """Observed evidence with each live entry's publisher, notice and link as they stand now.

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


def _provenance(signal: Any) -> Mapping[str, Any]:
    metadata = signal.ingest_metadata if isinstance(signal.ingest_metadata, dict) else {}
    provenance = metadata.get("provenance")
    return provenance if isinstance(provenance, dict) else {}


def _register() -> dict[str, SourceRecord]:
    return {s.source_key: s for s in known_sources()}


def _notice(record: SourceRecord | None, stored: Mapping[str, Any]) -> dict[str, str | None]:
    # The three values always come from one place: a corrected notice is never paired with
    # the old link. Wording nobody has approved is a draft, and a record that does not settle
    # its notice is no correction: neither may replace the notice the item came with.
    if record is not None and record.approval_stands and not record.notice_problems():
        return {
            "publisher": record.publisher,
            "attribution": None if record.notice_not_required else record.attribution,
            "licence_url": record.licence_url,
        }
    return {k: stored.get(k) or None for k in ("publisher", "attribution", "licence_url")}
