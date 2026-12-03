"""Retention purge per data class (``P6-PRIV-1``) — durations are NOT decided here.

How long each class is kept is ``O-5`` / ``P6-D05``, reserved to the operator and legal
and undecided. Every duration is therefore a setting with no default
(``retention_<class>_days`` on :class:`~app.core.config.Settings`): an unset duration
means *undecided*, and the purge **refuses** that class — it deletes nothing and says so
(``policy_unset``). Production refuses to start until all of them are set; see the
privacy block of ``app/core/config.py``.

Mechanics, identical for every class:

* the **cut-off** is the start of the current UTC day on the database clock minus the
  duration, so a row is never removed earlier than the policy allows, and every sweep on
  one day computes the same cut-off;
* a **batch** selects at most ``retention_purge_batch_size`` root rows older than the
  cut-off and deletes them with their dependents through the foreign-key walk
  (:func:`app.privacy.erasure.delete_rows`) — re-running a batch deletes nothing more, so
  every step is idempotent;
* **platform classes** (sessions, account tokens, invitations, audit records, approvals
  and exports, none of which has a workspace; and in-app notifications, which do but are
  kept out of the job path by operator ruling D-N4 item 30 — never enqueued, no ``JobType``)
  are purged by the sweep itself, each batch in its own committed transaction, up to
  ``retention_purge_max_batches`` batches per class per sweep;
* **workspace classes** (signals, opportunities, job history) are purged by the
  ``retention.purge`` durable job, enqueued once per workspace per class per day (the
  idempotency key carries the cut-off), purging only inside its own tenant scope; a full
  batch enqueues its successor, up to ``retention_purge_max_batches`` links. The job
  store is tenant-scoped by design — a job row needs an organization and a workspace —
  which is why the platform classes do not use it. Workspace members can see these jobs,
  but no customer role can cancel one (the job route refuses ``retention.purge``). A sweep
  counts only the jobs it created; a link the day already has is reported by its status,
  so a cancelled or failed one shows instead of being counted as enqueued.

**Media (Phase 7A M0-B; media plan v3 §2.6, MD-6; CF-7A-0 contract §5).** ``media_uploads``
purges ``media_assets`` and ``media_objects`` **with their stored objects**: every object version,
every delete marker and every in-progress multipart upload of the root's keys
(:mod:`app.privacy.object_erasure`). Both media classes are platform classes (the sweep purges
them; no job does). Their rules:

* **Roots.** An asset is a root once its ``created_at`` is past the cut-off, whatever its state;
  an upload record (a ``media_objects`` row that is not ``stored``) likewise. A ``stored`` object
  is never a root of its own: it goes with its asset, so a purge never strips a live asset of its
  bytes. ``media_provenance`` and ``media_rights`` are ``CASCADE`` dependents and go with their
  object and asset; ``media_records`` has no root in M0, so a ``media_records`` duration never
  removes the provenance of an existing object or the rights record of an existing asset.
* **Objects first, rows second.** For each root the object erasure runs first; only roots whose
  object erasure is complete (no failed call, nothing left in a fresh listing) lose their rows.
  Every other root is **kept**, its rows being the handle the next sweep retries from, and the
  sweep reports the class incomplete (``complete: false``, ``kept``, ``objects``) and stops that
  class for this run. A store that cannot list versions (the adapter before M0-A0) erases nothing
  and keeps every root. Never is a row deleted over an object that may remain.
* **Both durations, or nothing.** While **any** media duration is unset, both media classes report
  ``policy_unset`` and nothing of them runs (AE-M0-5: "With any ``retention_media_*_days`` unset
  … the purge refuses to run").

**Source text copied onto a derived row (C-RET-1).** An opportunity carries verbatim copies of
the text its cluster members hold, in three columns written by ``app.jobs.pipeline``:

* ``observed_evidence`` — ``_evidence()`` copies each member's ``source_type``, ``source_url``
  and ``excerpt``;
* ``claims_warnings`` and ``risk_note`` — the claim-safety check runs over
  ``" ".join(member.excerpt …)`` and ``app.claims.engine``'s pattern loop writes
  ``Detected <category>: '<matched span>'``, the span being a verbatim slice of that joined
  text. The ``competitor_attack`` pattern's greedy ``.*`` can carry a whole line, so a warning
  can hold far more source text than the 400-character excerpt does.

Those copies sit on a row of **another retention class**, and the two durations are
independent: ``signal_evidence`` roots on ``raw_signals.created_at`` /
``signal_clusters.created_at``, ``opportunities`` on ``opportunities.created_at``. The three
rows are written in one pipeline transaction, so their timestamps differ by a run's wall clock
rather than by days (and on a ``seen_again`` sighting the card is the *older* row) — the gap is
not a lag between them but the gap between the two **durations**. With source evidence kept for
less time than derived cards, the source purge removed the signals and every copy on the card
outlived them, until the card's own class purged it. One rule, enforced by the
``signal_evidence`` purge (:func:`_expire_source_text`), closes that from the source's side:

    source text may sit on a card only while a normalized signal in the same workspace still
    holds that same text.

The signal row **is** the clock, so the rule needs no new column and no back-fill: a copy
written before the rule existed, whose signals were purged long ago, has no live match either
and is handled identically. The purge then does what a source takedown does with the same two
cases (:mod:`app.connectors.takedown`): a card that still cites live evidence is **redacted**
(the expired entries are dropped, the card lives on to its own class's cut-off), and a card
whose every cited entry has expired is **deleted** with its dependents. An entry of a shape the
copier does not write (no string ``excerpt``) is never touched. A card that cites no evidence at
all has no entry to expire.

*The warning columns are all-or-nothing per card.* A warning quotes a span of the members'
**joined** text, so it cannot be attributed to one member and cannot be matched against one
signal. The source-quoting warnings are therefore dropped from ``claims_warnings`` and
``risk_note`` as a set, as soon as the card has lost any cited entry — or cites no live entry at
all, which is how a row whose evidence was already stripped is reached. The module's two other
warning forms quote the operator's own blocked claim and the industry name, never source text,
and are kept. ``app.connectors.takedown`` rewrites ``observed_evidence`` only and has the same
gap on these two columns today; that is reported, not fixed here.

*The one deletion it may not do.* ``recommendation_briefs`` and ``creative_drafts`` are
``ON DELETE CASCADE`` from ``opportunities`` and append-only, and :func:`purge_batch` marks
itself a sanctioned privacy writer, so the PostgreSQL backstop of D-N4 item 37 does **not**
refuse its cascade. Destroying an append-only record on the *source's* clock, years before its
own class's cut-off, is not a deletion the source clock may make: it is refused by exactly the
takedown's rule and error code (``takedown_blocked_by_append_only_records``), per card rather
than per batch, so one brief cannot freeze the expiry of every other card's source text. The
blocked card is kept and its expired entries are cleared anyway, and the refusal is logged at
``ERROR`` and counted in the batch result.

The sweep is started by an operator or a scheduled task (``python -m app.privacy.cli
sweep``); no scheduler for it exists in the infrastructure yet.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from logging import ERROR
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.approvals.models import Approval
from app.audit.models import AuditLog
from app.auth.models import AuthSession, EmailVerificationToken, PasswordResetToken

# C-RET-1: the pattern list that writes the source-quoting warnings, read from the generator
# itself so the prefixes this module recognises can never drift away from the ones it writes.
from app.claims.engine import _FLAGS as _CLAIM_FLAGS

# C-RET-1: the takedown's own append-only refusal is reused unchanged, so "which references
# forbid deleting an opportunity" has exactly one definition in the codebase.
from app.connectors.takedown import TAKEDOWN_BLOCKED_CODE, _refuse_append_only_references
from app.core.config import Settings, get_settings
from app.core.enums import MediaObjectState
from app.core.errors import ConflictError
from app.core.logging import get_logger, log_event
from app.db.clock import as_utc, database_now
from app.exports.models import Export
from app.jobs.context import ExecutionContext
from app.jobs.models import Job
from app.jobs.status import TERMINAL_STATUSES, JobErrorCode, JobExecutionError, JobType
from app.media.models import MEDIA_ASSET_AREA, MEDIA_KEY_ROOT, MediaAsset, MediaObject
from app.notifications.models import Notification
from app.opportunities.models import Opportunity
from app.organizations.models import OrganizationInvitation, Workspace
from app.privacy.erasure import CHUNK, ErasureCounts, delete_rows
from app.privacy.inventory import PLATFORM_CLASSES, WORKSPACE_CLASSES, RetentionClass
from app.privacy.object_erasure import (
    InvalidObjectScope,
    ObjectErasureReport,
    ObjectScope,
    erase_scopes,
    require_segment,
    resolve_object_store,
    supports_object_erasure,
    tenant_scope,
    unavailable_report,
)
from app.privacy.writer import mark_privacy_writer
from app.signals.models import NormalizedSignal, RawSignal, SignalCluster

logger = get_logger("signalnest.privacy.retention")


def retention_days(settings: Settings, data_class: RetentionClass) -> int | None:
    """The configured duration for ``data_class``; ``None`` means undecided."""
    return getattr(settings, data_class.setting_name)


def cutoff_for(now: datetime, days: int) -> datetime:
    """Start of ``now``'s UTC day minus ``days`` days."""
    day = as_utc(now).replace(hour=0, minute=0, second=0, microsecond=0)
    return day - timedelta(days=days)


# --------------------------------------------------------------------------- #
# Root selection per class
# --------------------------------------------------------------------------- #
#: (model, predicate builder) pairs per class. A predicate takes the cut-off. Workspace
#: classes are additionally restricted to one workspace by the caller.
_ROOTS: dict[RetentionClass, tuple[tuple[Any, Callable[[datetime], Any]], ...]] = {
    RetentionClass.AUTH_SESSIONS: ((AuthSession, lambda c: AuthSession.expires_at < c),),
    RetentionClass.ACCOUNT_TOKENS: (
        (PasswordResetToken, lambda c: PasswordResetToken.expires_at < c),
        (EmailVerificationToken, lambda c: EmailVerificationToken.expires_at < c),
    ),
    RetentionClass.INVITATIONS: (
        (
            OrganizationInvitation,
            lambda c: or_(
                OrganizationInvitation.accepted_at < c,
                OrganizationInvitation.revoked_at < c,
                OrganizationInvitation.expires_at < c,
            ),
        ),
    ),
    RetentionClass.SIGNAL_EVIDENCE: (
        (RawSignal, lambda c: RawSignal.created_at < c),
        (SignalCluster, lambda c: SignalCluster.created_at < c),
    ),
    RetentionClass.OPPORTUNITIES: ((Opportunity, lambda c: Opportunity.created_at < c),),
    RetentionClass.JOB_HISTORY: (
        (
            Job,
            lambda c: (Job.updated_at < c) & Job.status.in_([s.value for s in TERMINAL_STATUSES]),
        ),
    ),
    # Approvals (W21 CF-1) and exports (CF-3) are compliance records of the same class (O-6
    # rider: not indefinite by default).
    RetentionClass.AUDIT_LOGS: (
        (AuditLog, lambda c: AuditLog.created_at < c),
        (Approval, lambda c: Approval.created_at < c),
        (Export, lambda c: Export.created_at < c),
    ),
    # In-app notifications (Project Phase 5E; operator ruling D-N4 item 30): by age, once the
    # duration is set. Not a workspace class, so the sweep alone purges it (see above).
    RetentionClass.NOTIFICATIONS: ((Notification, lambda c: Notification.created_at < c),),
    # Phase 7A media (M0-B; contract §5): assets and upload records by age, with their stored
    # objects (every version, delete marker and in-progress upload; ``_purge_media_uploads``). A
    # ``stored`` object is never a root: it goes with its asset (CASCADE), as do the asset's
    # provenance and rights records.
    RetentionClass.MEDIA_UPLOADS: (
        (MediaAsset, lambda c: MediaAsset.created_at < c),
        (
            MediaObject,
            lambda c: (MediaObject.created_at < c)
            & (MediaObject.state != MediaObjectState.STORED.value),
        ),
    ),
    # No root in M0: every provenance and rights record cascades with an existing object or
    # asset, and a ``media_records`` purge must never select one (ruling CF7A0-3, DATA C2).
    # Records that do not cascade get roots here with CF-7A-1/2.
    RetentionClass.MEDIA_RECORDS: (),
}

#: The media classes (M0-B): none of them runs while any of their durations is unset.
MEDIA_CLASSES: frozenset[RetentionClass] = frozenset(
    {RetentionClass.MEDIA_UPLOADS, RetentionClass.MEDIA_RECORDS}
)


def _candidates(
    db: Session,
    data_class: RetentionClass,
    cutoff: datetime,
    *,
    limit: int,
    workspace_id: str | None,
) -> list[tuple[Any, list[str]]]:
    """Up to ``limit`` root ids per model of ``data_class`` that are past the cut-off."""
    out = []
    for model, predicate in _ROOTS[data_class]:
        stmt = select(model.id).where(predicate(cutoff))
        if workspace_id is not None:
            stmt = stmt.where(model.workspace_id == workspace_id)
        ids = db.execute(stmt.order_by(model.id).limit(limit)).scalars().all()
        out.append((model, list(ids)))
    return out


@dataclass(frozen=True)
class SourceTextOutcome:
    """What one ``signal_evidence`` batch did to the source text copied onto cards (C-RET-1).

    Counts only: an excerpt never reaches a job summary, a log line or a metric.
    """

    #: Cards that kept their row and lost source text: the mixed case, and every card whose
    #: deletion was refused (so a blocked card is counted here **and** in ``cards_blocked``).
    cards_redacted: int = 0
    #: Cards deleted because no cited entry survived (the source-only case).
    cards_deleted: int = 0
    #: Cards whose deletion was refused because it would reach an append-only brief or draft.
    #: Their expired text is cleared; the row stays until its own class's cut-off.
    cards_blocked: int = 0
    #: ``observed_evidence`` entries dropped, over every card above.
    entries_dropped: int = 0
    #: Source-quoting ``claims_warnings`` entries dropped, over every card above (each also
    #: removed from that card's ``risk_note``).
    warnings_dropped: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "cards_redacted": self.cards_redacted,
            "cards_deleted": self.cards_deleted,
            "cards_blocked": self.cards_blocked,
            "entries_dropped": self.entries_dropped,
            "warnings_dropped": self.warnings_dropped,
        }


@dataclass
class BatchResult:
    counts: ErasureCounts
    #: True when no model of the class returned a full batch and no root was kept: nothing
    #: is left to purge.
    complete: bool
    #: Media (M0-B): what this batch's object erasure removed, merged over its roots; None for
    #: every class without stored objects.
    objects: ObjectErasureReport | None = None
    #: Media (M0-B): root rows kept, per table, because their objects could not all be erased
    #: (or no store could erase them). The next run retries them.
    kept: dict[str, int] = field(default_factory=dict)
    #: ``signal_evidence`` (C-RET-1): what the batch did to the source text copied onto
    #: ``opportunities.observed_evidence``; None for every other class.
    source_text: SourceTextOutcome | None = None


def purge_batch(
    db: Session,
    data_class: RetentionClass,
    cutoff: datetime,
    *,
    batch_size: int,
    workspace_id: str | None = None,
    object_store: object | None = None,
) -> BatchResult:
    """Delete one bounded batch of ``data_class`` rows older than ``cutoff``. Flushes only.

    Marks the transaction as a sanctioned privacy-writer transaction first
    (:func:`app.privacy.writer.mark_privacy_writer`): on PostgreSQL the append-only backstop
    refuses the walk's deletes of guarded rows otherwise (D-N4 item 37).

    ``media_uploads`` erases each root's stored objects first and deletes only the rows whose
    objects are gone (``_purge_media_uploads``); ``object_store`` is the store to erase from
    (``None``: the application's, :func:`app.privacy.object_erasure.resolve_object_store`). It is
    ignored for every other class.

    ``signal_evidence`` runs :func:`_expire_source_text` after its roots are gone, so the source
    text copied onto ``opportunities.observed_evidence``, ``claims_warnings`` and ``risk_note``
    expires on the source's clock (C-RET-1). It runs on every batch of the class, including one
    that purges no root: a card whose signals were purged before the rule existed is reached by
    nothing else."""
    mark_privacy_writer(db)
    candidates = _candidates(db, data_class, cutoff, limit=batch_size, workspace_id=workspace_id)
    full = any(len(ids) >= batch_size for _model, ids in candidates)
    if data_class is RetentionClass.MEDIA_UPLOADS:
        result = _purge_media_uploads(db, candidates, object_store=object_store)
        result.complete = result.complete and not full
        db.flush()
        return result
    counts = ErasureCounts()
    for model, ids in candidates:
        if ids:
            counts.merge(delete_rows(db, model.__table__, ids))
    source_text: SourceTextOutcome | None = None
    if data_class is RetentionClass.SIGNAL_EVIDENCE:
        source_text, source_counts = _expire_source_text(db, workspace_id=workspace_id)
        counts.merge(source_counts)
    db.flush()
    return BatchResult(counts, not full, source_text=source_text)


# --------------------------------------------------------------------------- #
# Source text copied onto a derived row (C-RET-1)
# --------------------------------------------------------------------------- #
#: The identity of the source text one ``observed_evidence`` entry holds: the three keys
#: ``app.jobs.pipeline._evidence`` copies from the normalized signal. ``source_key``,
#: ``publisher`` and ``delivery`` come from the same signal and add nothing to the identity.
_Identity = tuple[str, str | None, str]

#: Most blocked card ids one log line names (the count is always exact).
_BLOCKED_MAX_IDS = 50

#: The prefixes of the one warning form that embeds VERBATIM source text:
#: ``app.claims.engine``'s pattern loop writes ``Detected <category>: '<matched span>'`` over the
#: members' joined text. Read from that loop's own pattern list, so the set can never drift. The
#: module's other two forms name the operator's blocked claim and the industry, never source text.
_SOURCE_QUOTING_WARNINGS: tuple[str, ...] = tuple(
    f"Detected {category.replace('_', ' ')}: '" for _pattern, category, _risk in _CLAIM_FLAGS
)


def _entry_identity(entry: object) -> _Identity | None:
    """The source identity of one ``observed_evidence`` entry, or ``None``.

    ``None`` means "not source text this rule knows": anything that is not a mapping with a
    non-empty string ``excerpt`` and a string ``source_type`` (``source_url`` may be absent or
    null, as it is on the signal). Such an entry is never dropped — the rule only removes what
    it can positively identify as a copy of a signal's text.
    """
    if not isinstance(entry, dict):
        return None
    excerpt = entry.get("excerpt")
    source_type = entry.get("source_type")
    source_url = entry.get("source_url")
    if not isinstance(excerpt, str) or not excerpt or not isinstance(source_type, str):
        return None
    if source_url is not None and not isinstance(source_url, str):
        return None
    return (source_type, source_url, excerpt)


def _source_alive(
    db: Session, workspace_id: str, identity: _Identity, seen: dict[tuple, bool]
) -> bool:
    """Whether a normalized signal of ``workspace_id`` still holds exactly this source text.

    The test is an equality match on the three stored columns — not a text search over encoded
    JSON — so it reads the same on SQLite and on PostgreSQL. Answers are memoised per call:
    one card's entries usually repeat across the batch's cards.
    """
    key = (workspace_id, identity)
    if key not in seen:
        source_type, source_url, excerpt = identity
        found = db.scalar(
            select(NormalizedSignal.id)
            .where(
                NormalizedSignal.workspace_id == workspace_id,
                NormalizedSignal.source_type == source_type,
                NormalizedSignal.source_url == source_url,
                NormalizedSignal.excerpt == excerpt,
            )
            .limit(1)
        )
        seen[key] = found is not None
    return seen[key]


def _blocked_by_append_only(db: Session, opportunity_id: str) -> bool:
    """Whether deleting ``opportunity_id`` would reach an append-only brief or draft.

    The takedown's refusal is the single definition of that question
    (:func:`app.connectors.takedown._refuse_append_only_references`), asked here for one card
    and with no signal ids: the source purge's own deletion of ``signal_intelligence_records``
    is a ``signal_evidence`` dependent that the data inventory already declares, while the
    cascade from ``opportunities`` is a deletion this clock is making.
    """
    try:
        _refuse_append_only_references(db, [opportunity_id], [])
    except ConflictError as exc:
        if exc.code != TAKEDOWN_BLOCKED_CODE:  # pragma: no cover - the helper raises only this
            raise
        return True
    return False


def _quotes_source_text(warning: object) -> bool:
    """Whether one ``claims_warnings`` entry embeds a verbatim span of the source text."""
    return (
        isinstance(warning, str)
        and warning.endswith("'")
        and warning.startswith(_SOURCE_QUOTING_WARNINGS)
    )


def _without_quoted_warnings(risk_note: str | None, removed: list[str]) -> str | None:
    """``risk_note`` with every source-quoting warning gone.

    The column is ``"; ".join(safety.warnings)`` when the check produced warnings and derived
    prose otherwise. Removing the exact warning strings and then dropping any remaining
    ``"; "``-separated part that is itself a source-quoting warning (a row whose warning list was
    cleared earlier, or written by older code) rebuilds the join of what is kept, and leaves
    prose that quotes nothing untouched.
    """
    if not risk_note:
        return risk_note
    note = risk_note
    for warning in removed:
        note = note.replace(warning, "")
    parts = [part for part in note.split("; ") if part and not _quotes_source_text(part)]
    return "; ".join(parts).strip().strip(";").strip()


def _cards_in_scope(db: Session, *, workspace_id: str | None) -> Iterator[Any]:
    """Every card in scope that holds something this rule could expire, in id order.

    Keyset pagination by id, so a card deleted by this very walk cannot shift the window.
    """
    after = ""
    while True:
        stmt = (
            select(
                Opportunity.id,
                Opportunity.workspace_id,
                Opportunity.observed_evidence,
                Opportunity.risk_note,
                Opportunity.claims_warnings,
            )
            .where(Opportunity.id > after)
            .order_by(Opportunity.id)
            .limit(CHUNK)
        )
        if workspace_id is not None:
            stmt = stmt.where(Opportunity.workspace_id == workspace_id)
        rows = db.execute(stmt).all()
        if not rows:
            return
        after = rows[-1].id
        for row in rows:
            if row.observed_evidence or row.risk_note or row.claims_warnings:
                yield row


def _plan_card(db: Session, row: Any, seen: dict[tuple, bool]) -> tuple[dict[str, Any], int, int]:
    """What one card must lose: the columns to rewrite, entries dropped, warnings dropped.

    An empty rewrite means the card holds no expired source text.
    """
    evidence = row.observed_evidence if isinstance(row.observed_evidence, list) else []
    identities = [_entry_identity(entry) for entry in evidence]
    alive = [
        identity is None or _source_alive(db, row.workspace_id, identity, seen)
        for identity in identities
    ]
    kept = [entry for entry, ok in zip(evidence, alive, strict=True) if ok]
    live = sum(1 for identity, ok in zip(identities, alive, strict=True) if identity and ok)
    lost = len(evidence) - len(kept)

    warnings = row.claims_warnings if isinstance(row.claims_warnings, list) else []
    quoted = [warning for warning in warnings if _quotes_source_text(warning)]
    # The note is read as well as the list: a row may hold the join without the list (older
    # code, or a list cleared earlier). Splitting it cannot see a span that itself contains
    # "; ", but such a span is still removed by name whenever the list has it.
    note_quoted = [p for p in (row.risk_note or "").split("; ") if _quotes_source_text(p)]
    # A warning quotes the members' JOINED text, so it belongs to no single signal: the set may
    # be held only while every cited entry is still alive. A card that cites no live entry at
    # all cannot account for them either — that is how an already-stripped row is reached.
    drop_warnings = bool(quoted or note_quoted) and (lost > 0 or live == 0)

    changes: dict[str, Any] = {}
    if lost:
        changes["observed_evidence"] = kept
    if drop_warnings:
        changes["claims_warnings"] = [w for w in warnings if not _quotes_source_text(w)]
        changes["risk_note"] = _without_quoted_warnings(row.risk_note, quoted)
    return changes, lost, max(len(quoted), len(note_quoted)) if drop_warnings else 0


def _expire_source_text(
    db: Session, *, workspace_id: str | None
) -> tuple[SourceTextOutcome, ErasureCounts]:
    """Remove from every card in scope the source text no normalized signal holds any more.

    Called by :func:`purge_batch` for ``signal_evidence``, after the batch's roots are gone, so
    "holds any more" already accounts for what this batch removed. A card that keeps at least one
    cited entry is redacted; a card that loses every cited entry is deleted with its dependents,
    unless :func:`_blocked_by_append_only` refuses that deletion — then its expired text is
    cleared and the row is kept. Flushes nothing: the caller's transaction covers all of it.
    """
    seen: dict[tuple, bool] = {}
    redact: list[tuple[str, dict[str, Any], int, int]] = []
    doomed: list[tuple[str, dict[str, Any], int, int]] = []
    for row in list(_cards_in_scope(db, workspace_id=workspace_id)):
        changes, lost, warnings_lost = _plan_card(db, row, seen)
        if not changes:
            continue
        plan = (row.id, changes, lost, warnings_lost)
        # Source-only: the card cited evidence and none of it survived ("observed_evidence" is
        # in the rewrite and is now empty). Anything else keeps its row.
        every_entry_lost = lost > 0 and not changes["observed_evidence"]
        (doomed if every_entry_lost else redact).append(plan)

    counts = ErasureCounts()
    entries_dropped = warnings_dropped = 0
    for card_id, changes, lost, warnings_lost in redact:
        _rewrite_card(db, card_id, changes)
        entries_dropped += lost
        warnings_dropped += warnings_lost

    blocked: list[str] = []
    deletable: list[str] = []
    for card_id, changes, lost, warnings_lost in doomed:
        entries_dropped += lost
        warnings_dropped += warnings_lost
        if _blocked_by_append_only(db, card_id):
            blocked.append(card_id)
            _rewrite_card(db, card_id, changes)  # the row stays; its expired text does not
        else:
            deletable.append(card_id)
    if deletable:
        counts.merge(delete_rows(db, Opportunity.__table__, deletable))

    outcome = SourceTextOutcome(
        cards_redacted=len(redact) + len(blocked),
        cards_deleted=len(deletable),
        cards_blocked=len(blocked),
        entries_dropped=entries_dropped,
        warnings_dropped=warnings_dropped,
    )
    if blocked:
        log_event(
            logger,
            "privacy.retention.source_text_deletion_blocked",
            level=ERROR,
            outcome="failure",
            data_class=RetentionClass.SIGNAL_EVIDENCE.value,
            reason=TAKEDOWN_BLOCKED_CODE,
            opportunities=sorted(blocked)[:_BLOCKED_MAX_IDS],
            blocked=len(blocked),
        )
    if entries_dropped or warnings_dropped or deletable:
        log_event(
            logger,
            "privacy.retention.source_text_expired",
            outcome="success",
            data_class=RetentionClass.SIGNAL_EVIDENCE.value,
            **outcome.as_dict(),
        )
    return outcome, counts


def _rewrite_card(db: Session, opportunity_id: str, values: dict[str, Any]) -> None:
    """Rewrite the named columns of one card. A Core UPDATE on the table, as the foreign-key
    walk's own statements are: the caller's transaction covers it."""
    db.execute(
        update(Opportunity.__table__)
        .where(Opportunity.__table__.c.id == opportunity_id)
        .values(**values)
        .execution_options(synchronize_session=False)
    )


def _purge_media_uploads(
    db: Session, candidates: list[tuple[Any, list[str]]], *, object_store: object | None
) -> BatchResult:
    """One ``media_uploads`` batch: erase each root's objects, then delete the rows of the roots
    whose objects are gone. Never deletes a row while an object of its root may remain."""
    ids = {model.__tablename__: list(found) for model, found in candidates}
    asset_ids = ids.get(MediaAsset.__tablename__, [])
    object_ids = ids.get(MediaObject.__tablename__, [])
    if not asset_ids and not object_ids:
        return BatchResult(ErasureCounts(), True, ObjectErasureReport(), {})

    # Each root's scope in the store, inside its own tenant's media prefix.
    assets = db.execute(
        select(MediaAsset.id, MediaAsset.organization_id, MediaAsset.workspace_id).where(
            MediaAsset.id.in_(asset_ids)
        )
    ).all()
    asset_keys: dict[str, list[str]] = {a: [] for a in asset_ids}
    for asset_id, storage_key in db.execute(
        select(MediaObject.asset_id, MediaObject.storage_key).where(
            MediaObject.asset_id.in_(asset_ids)
        )
    ).all():
        asset_keys[asset_id].append(storage_key)
    # An upload record whose asset is also a root goes with that asset (no overlapping scopes).
    taken = set(asset_ids)
    object_rows = db.execute(
        select(
            MediaObject.id,
            MediaObject.asset_id,
            MediaObject.organization_id,
            MediaObject.workspace_id,
            MediaObject.storage_key,
        ).where(MediaObject.id.in_(object_ids))
    ).all()
    objects = [row for row in object_rows if row.asset_id not in taken]
    with_asset = [row.asset_id for row in object_rows if row.asset_id in taken]

    scopes: dict[str, ObjectScope] = {}
    refused: set[str] = set()
    for row in assets:
        name = f"media_assets:{row.id}"
        try:
            tenant = _tenant_prefix(row.organization_id, row.workspace_id)
            area = f"{tenant}/{MEDIA_ASSET_AREA}/{require_segment(row.id, label='asset id')}"
            scopes[name] = tenant_scope(tenant, prefixes=(area,), keys=asset_keys[row.id])
        except InvalidObjectScope:
            refused.add(name)
    for row in objects:
        name = f"media_objects:{row.id}"
        try:
            tenant = _tenant_prefix(row.organization_id, row.workspace_id)
            scopes[name] = tenant_scope(tenant, keys=(row.storage_key,))
        except InvalidObjectScope:
            refused.add(name)

    store = resolve_object_store() if object_store is None else object_store
    if supports_object_erasure(store):
        reports = erase_scopes(store, scopes)
    else:
        reports = {name: unavailable_report() for name in scopes}
    for name in refused:
        reports[name] = ObjectErasureReport(refused_keys=1).settle()

    total = ObjectErasureReport()
    done: dict[str, list[str]] = {MediaAsset.__tablename__: [], MediaObject.__tablename__: []}
    kept: Counter = Counter()
    for name, report in sorted(reports.items()):
        table, _, root_id = name.partition(":")
        total.merge(report)
        if report.complete:
            done[table].append(root_id)
        else:
            kept[table] += 1
    # The upload records that went with an asset root are kept with it.
    kept_assets = set(asset_ids) - set(done[MediaAsset.__tablename__])
    kept[MediaObject.__tablename__] += sum(1 for a in with_asset if a in kept_assets)

    counts = ErasureCounts()
    if done[MediaAsset.__tablename__]:
        counts.merge(delete_rows(db, MediaAsset.__table__, done[MediaAsset.__tablename__]))
    if done[MediaObject.__tablename__]:
        counts.merge(delete_rows(db, MediaObject.__table__, done[MediaObject.__tablename__]))
    kept_now = {table: n for table, n in sorted(kept.items()) if n}
    if kept_now:
        log_event(
            logger,
            "privacy.retention.objects_incomplete",
            level=ERROR,
            outcome="failure",
            data_class=RetentionClass.MEDIA_UPLOADS.value,
            kept=kept_now,
            **{k: v for k, v in total.as_dict().items() if k != "store"},
        )
    return BatchResult(counts, not kept_now, total, kept_now)


def _tenant_prefix(organization_id: str, workspace_id: str) -> str:
    """``{organization_id}/{workspace_id}/media``: every key of the tenant's media is under it."""
    return "/".join(
        (
            require_segment(organization_id, label="organization id"),
            require_segment(workspace_id, label="workspace id"),
            MEDIA_KEY_ROOT,
        )
    )


def count_candidates(
    db: Session, data_class: RetentionClass, cutoff: datetime, *, workspace_id: str | None = None
) -> int:
    """How many root rows a purge would select (dry run). Read-only."""
    total = 0
    for model, predicate in _ROOTS[data_class]:
        stmt = select(func.count()).select_from(model).where(predicate(cutoff))
        if workspace_id is not None:
            stmt = stmt.where(model.workspace_id == workspace_id)
        total += db.execute(stmt).scalar_one()
    return total


# --------------------------------------------------------------------------- #
# The durable job (workspace classes)
# --------------------------------------------------------------------------- #
def purge_idempotency_key(data_class: RetentionClass, cutoff: datetime, sequence: int) -> str:
    return f"retention:{data_class.value}:{cutoff.date().isoformat()}:{sequence}"


def enqueue_purge(
    db: Session,
    *,
    organization_id: str,
    workspace_id: str,
    data_class: RetentionClass,
    cutoff: datetime,
    sequence: int = 0,
    now: datetime | None = None,
) -> Job:
    """Enqueue one ``retention.purge`` link for one workspace (idempotent per key)."""
    from app.jobs.service import enqueue_job

    if data_class not in WORKSPACE_CLASSES:
        raise ValueError(f"{data_class.value} is not a workspace retention class")
    return enqueue_job(
        db,
        job_type=JobType.RETENTION_PURGE,
        context=ExecutionContext(organization_id=organization_id, workspace_id=workspace_id),
        payload={
            "data_class": data_class.value,
            "cutoff": cutoff.isoformat(),
            "sequence": sequence,
        },
        idempotency_key=purge_idempotency_key(data_class, cutoff, sequence),
        now=now,
    )


def run_purge_job(
    db: Session,
    *,
    context: ExecutionContext,
    payload: dict[str, Any],
    now: datetime,
    is_cancelled: Callable[[], bool] = lambda: False,
) -> dict[str, Any]:
    """Execute one ``retention.purge`` link: one bounded batch inside the job's workspace.

    Refuses (non-retryable ``policy``) when the class's duration is no longer set, or when
    the cut-off it was enqueued with is later than the current policy allows (the duration
    was lengthened since): a stale job must never delete what the policy now keeps.
    Returns a safe summary: class, counts per table, completeness, link number.
    """
    raw_class = payload.get("data_class")
    raw_cutoff = payload.get("cutoff")
    sequence = payload.get("sequence")
    try:
        data_class = RetentionClass(raw_class)
    except ValueError as exc:
        raise JobExecutionError(JobErrorCode.VALIDATION, "unknown retention class") from exc
    if data_class not in WORKSPACE_CLASSES:
        raise JobExecutionError(JobErrorCode.VALIDATION, "not a workspace retention class")
    if type(sequence) is not int or sequence < 0:
        raise JobExecutionError(JobErrorCode.VALIDATION, "sequence must be a non-negative int")
    if not isinstance(raw_cutoff, str):
        raise JobExecutionError(JobErrorCode.VALIDATION, "cutoff must be an ISO datetime")
    try:
        cutoff = as_utc(datetime.fromisoformat(raw_cutoff))
    except ValueError as exc:
        raise JobExecutionError(JobErrorCode.VALIDATION, "cutoff must be an ISO datetime") from exc

    settings = get_settings()
    days = retention_days(settings, data_class)
    if days is None:
        raise JobExecutionError(
            JobErrorCode.POLICY, f"retention duration for {data_class.value} is not set"
        )
    if cutoff > cutoff_for(now, days):
        raise JobExecutionError(
            JobErrorCode.POLICY, f"cutoff is later than the {data_class.value} policy allows"
        )
    if is_cancelled():
        raise JobExecutionError(JobErrorCode.CANCELLED, "cancelled before execution")

    batch = purge_batch(
        db,
        data_class,
        cutoff,
        batch_size=settings.retention_purge_batch_size,
        workspace_id=context.workspace_id,
    )
    chained = False
    if not batch.complete and sequence + 1 < settings.retention_purge_max_batches:
        enqueue_purge(
            db,
            organization_id=context.organization_id,
            workspace_id=context.workspace_id,
            data_class=data_class,
            cutoff=cutoff,
            sequence=sequence + 1,
            now=now,
        )
        chained = True
    log_event(
        logger,
        "privacy.retention.purged",
        outcome="success",
        data_class=data_class.value,
        rows_deleted=sum(batch.counts.deleted.values()),
        sequence=sequence,
        complete=batch.complete,
    )
    summary = {
        "data_class": data_class.value,
        "sequence": sequence,
        "complete": batch.complete,
        "successor_enqueued": chained,
        **batch.counts.as_dict(),
    }
    if batch.source_text is not None:
        # C-RET-1: counts only; no excerpt, no card id (workspace members read this summary).
        summary["source_text"] = batch.source_text.as_dict()
    return summary


# --------------------------------------------------------------------------- #
# The sweep (entry point for an operator or a scheduled task)
# --------------------------------------------------------------------------- #
@dataclass
class ClassOutcome:
    data_class: str
    #: purged | enqueued | dry_run | policy_unset
    status: str
    retention_days: int | None = None
    cutoff: str | None = None
    batches: int = 0
    complete: bool | None = None
    #: Jobs this sweep created (workspace classes).
    jobs_enqueued: int = 0
    #: The day's jobs that already existed, by status; they are not enqueued again.
    jobs_existing: dict[str, int] = field(default_factory=dict)
    candidates: int | None = None
    deleted: dict[str, int] = field(default_factory=dict)
    #: Media (M0-B): the object erasure's counts and status for the class (None for a class
    #: without stored objects, or before anything ran).
    objects: dict[str, Any] | None = None
    #: Media (M0-B): root rows kept per table because their objects could not all be erased;
    #: the next sweep retries them, and ``complete`` is false.
    kept: dict[str, int] = field(default_factory=dict)


def _policy_unset(settings: Settings, data_class: RetentionClass) -> bool:
    """Undecided: the class's own duration is unset, or, for a media class, any media class's."""
    if retention_days(settings, data_class) is None:
        return True
    return data_class in MEDIA_CLASSES and any(
        retention_days(settings, c) is None for c in MEDIA_CLASSES
    )


def sweep(
    session_factory: Callable[[], Session],
    *,
    classes: tuple[RetentionClass, ...] | None = None,
    dry_run: bool = False,
    settings: Settings | None = None,
    object_store: object | None = None,
) -> list[ClassOutcome]:
    """Run the retention purge for every (or the named) class. Commits per batch.

    A class whose duration is unset is reported ``policy_unset`` and left untouched; a media
    class is also ``policy_unset`` while any other media duration is unset (AE-M0-5).
    ``dry_run`` only counts the rows each class would select (and the workspaces a job
    would be enqueued for); it deletes and enqueues nothing, and lists no store.
    ``object_store`` is the store the media purge erases from (``None``: the application's).
    """
    settings = settings or get_settings()
    outcomes: list[ClassOutcome] = []
    for data_class in classes or tuple(RetentionClass):
        days = retention_days(settings, data_class)
        if _policy_unset(settings, data_class):
            outcomes.append(ClassOutcome(data_class.value, "policy_unset"))
            continue
        with session_factory() as db:
            cutoff = cutoff_for(database_now(db), days)
        outcome = ClassOutcome(data_class.value, "dry_run", days, cutoff.isoformat())
        if data_class in PLATFORM_CLASSES:
            _sweep_platform(
                session_factory, data_class, cutoff, outcome, settings, dry_run, object_store
            )
        else:
            _sweep_workspaces(session_factory, data_class, cutoff, outcome, dry_run)
        outcomes.append(outcome)
    return outcomes


def _sweep_platform(
    session_factory, data_class, cutoff, outcome, settings, dry_run, object_store=None
) -> None:
    if dry_run:
        with session_factory() as db:
            outcome.candidates = count_candidates(db, data_class, cutoff)
        return
    totals = ErasureCounts()
    objects: ObjectErasureReport | None = None
    kept: Counter = Counter()
    complete = False
    for _ in range(settings.retention_purge_max_batches):
        with session_factory() as db:
            batch = purge_batch(
                db,
                data_class,
                cutoff,
                batch_size=settings.retention_purge_batch_size,
                object_store=object_store,
            )
            db.commit()
        outcome.batches += 1
        totals.merge(batch.counts)
        if batch.objects is not None:
            objects = objects or ObjectErasureReport()
            objects.merge(batch.objects)
        kept.update(batch.kept)
        if batch.kept:
            # Roots kept for a retry: report the class incomplete and stop it for this run, so
            # a failing store is not asked again for the same roots batch after batch.
            break
        if batch.complete:
            complete = True
            break
    outcome.status = "purged"
    outcome.complete = complete
    outcome.deleted = totals.as_dict()["deleted"]
    if objects is not None:
        outcome.objects = objects.as_dict()
    outcome.kept = {table: n for table, n in sorted(kept.items()) if n}
    log_event(
        logger,
        "privacy.retention.purged",
        outcome="success",
        data_class=data_class.value,
        rows_deleted=sum(totals.deleted.values()),
        batches=outcome.batches,
        complete=complete,
    )


def _sweep_workspaces(session_factory, data_class, cutoff, outcome, dry_run) -> None:
    with session_factory() as db:
        workspaces = db.execute(
            select(Workspace.id, Workspace.organization_id).order_by(Workspace.id)
        ).all()
        if dry_run:
            outcome.candidates = count_candidates(db, data_class, cutoff)
            return
        now = database_now(db)
        key = purge_idempotency_key(data_class, cutoff, 0)
        for workspace_id, organization_id in workspaces:
            existing = db.scalar(
                select(Job.status).where(
                    Job.organization_id == organization_id,
                    Job.workspace_id == workspace_id,
                    Job.idempotency_key == key,
                )
            )
            if existing is not None:
                outcome.jobs_existing[existing] = outcome.jobs_existing.get(existing, 0) + 1
                continue
            enqueue_purge(
                db,
                organization_id=organization_id,
                workspace_id=workspace_id,
                data_class=data_class,
                cutoff=cutoff,
                now=now,
            )
            outcome.jobs_enqueued += 1
        db.commit()
    outcome.status = "enqueued"


__all__ = [
    "MEDIA_CLASSES",
    "BatchResult",
    "ClassOutcome",
    "SourceTextOutcome",
    "count_candidates",
    "cutoff_for",
    "enqueue_purge",
    "purge_batch",
    "purge_idempotency_key",
    "retention_days",
    "run_purge_job",
    "sweep",
]
