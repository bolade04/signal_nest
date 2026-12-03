"""C-RET-1: copied source text expires on the SOURCE's clock (SQLite).

An opportunity carries verbatim copies of its cluster members' text in three columns, all
written by ``app.jobs.pipeline``:

* ``observed_evidence`` — ``_evidence()`` copies each member's ``source_type``, ``source_url``
  and ``excerpt``;
* ``claims_warnings`` and ``risk_note`` — the claim-safety check runs over the members' joined
  excerpts and ``app.claims.engine``'s pattern loop writes ``Detected <category>: '<span>'``,
  the span being a verbatim slice of that joined text. ``competitor_attack``'s greedy ``.*``
  can carry a whole line, so a warning can hold far more source text than the excerpt does.

Those copies live on a row of a **different retention class**. ``signal_evidence`` roots on
``raw_signals.created_at`` / ``signal_clusters.created_at``; ``opportunities`` roots on
``opportunities.created_at``. The three rows are written in one pipeline transaction, so the
gap is **not** a lag between their timestamps — it is the gap between the two durations. With
source evidence kept for less time than derived cards, the source purge removed the signals
and every copy on the card outlived them. These tests therefore prove the requirement
directly, at explicit timestamps, for every relative age the pipeline can produce: equal, card
newer by minutes, and card **older** than its evidence (the ``seen_again`` shape, where a
later run's cluster is attached to a card that already exists).

The rule the purge must enforce:

    source text may sit on a card only while a normalized signal in the same workspace still
    holds that same text.

Everything follows. A card that still cites live evidence is **redacted** and lives on (mixed,
as a takedown redacts a mixed card). A card whose every cited entry has expired is **deleted**
with its dependents (source-only, as a takedown deletes a card built only from the taken-down
source). A card written before this rule existed, whose signals are already gone, has no live
match for any entry and is handled identically (**legacy**) — the rule needs no column and no
back-fill, because the signal row *is* the clock. The warning columns go as a set, because a
warning quotes the members' *joined* text and belongs to no single signal; the two warning
forms that quote the operator's own blocked claim and the industry name are kept.

The one deletion the rule may not make is one that reaches an append-only record: briefs and
drafts are ``ON DELETE CASCADE`` from ``opportunities`` and the retention purge is a sanctioned
privacy writer deleting through Core statements, so nothing else refuses that cascade. It is
refused here exactly as the takedown refuses it (``takedown_blocked_by_append_only_records``),
per card; the card is kept and its expired text is cleared anyway.

Durations here are **test inputs only** (90 days of source evidence, 365 of derived cards).
O-5 / P6-D05 is unruled: no duration is decided, defaulted or implied by these tests.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.briefs.models import RecommendationBrief
from app.claims.engine import check_claim_safety
from app.connectors.takedown import TAKEDOWN_BLOCKED_CODE
from app.core.actor_snapshot import actor_snapshot
from app.core.config import Settings, get_settings
from app.db.models import Base
from app.feedback.models import OpportunityFeedback
from app.intelligence.records import SignalIntelligenceRecord
from app.jobs.models import Job
from app.jobs.pipeline import _evidence
from app.jobs.status import JobType
from app.jobs.store import DurableJobStore
from app.jobs.worker import JobRunner
from app.opportunities.models import Opportunity, OpportunityScore
from app.privacy import retention
from app.privacy.inventory import RetentionClass
from app.signals.models import NormalizedSignal, RawSignal, SignalCluster
from app.tests._privacy_support import (
    ALICE,
    ORG_A,
    ORG_B,
    WS_A,
    WS_A2,
    WS_B,
    PrivacyEnv,
    belongs_to,
    privacy_world,
)

NOW = datetime.now(UTC)

#: Test inputs only (O-5 / P6-D05 is unruled; no production default is added anywhere).
SOURCE_DAYS = 90
CARD_DAYS = 365

#: Past a 90-day source cut-off, and far inside a 365-day card cut-off.
EXPIRED_AT = NOW - timedelta(days=100)
#: Inside both.
LIVE_AT = NOW - timedelta(days=5)

#: Every relative age one pipeline run, or a later ``seen_again`` sighting, can produce.
RELATIVE_AGES = [
    pytest.param(timedelta(0), id="same-transaction"),
    pytest.param(timedelta(minutes=5), id="card-newer-by-minutes"),
    pytest.param(timedelta(hours=-2), id="card-older-than-its-evidence"),
]

#: Distinct, searchable source texts: every assertion can look for them in the whole database.
OLD_TEXT = "ret1-old-source-text residents complain about the level crossing"
OLDER_TEXT = "ret1-older-source-text a second old post about the same crossing"
FRESH_TEXT = "ret1-fresh-source-text a new post about the crossing works"

#: Source text that trips two claim patterns, one of them with a long verbatim span.
CLAIM_TEXT = (
    "ret1-claim-source-text shoppers say they will not come back because the big chain "
    "ignore every complaint, and the new tonic will cure a bad week."
)
#: ``competitor_attack``'s greedy ``.*`` carries this whole stretch into a warning string.
CLAIM_SPAN = "they will not come back because the big chain ignore"


@pytest.fixture
def env(tmp_path, monkeypatch) -> Iterator[PrivacyEnv]:
    settings = get_settings()
    for data_class in RetentionClass:
        monkeypatch.setattr(settings, data_class.setting_name, None)
    monkeypatch.setattr(settings, "retention_purge_batch_size", 500)
    monkeypatch.setattr(settings, "retention_purge_max_batches", 100)
    with privacy_world(tmp_path / "source-text.db") as e:
        yield e


def _set(monkeypatch, **days: int) -> None:
    """Configure only the named classes (a class left out stays undecided)."""
    for name, value in days.items():
        monkeypatch.setattr(get_settings(), RetentionClass(name).setting_name, value)


# --------------------------------------------------------------------------- #
# Planting: rows at explicit timestamps, in the seeded world's scouts
# --------------------------------------------------------------------------- #
def _plant_signal(
    env: PrivacyEnv,
    tag: str,
    *,
    at: datetime,
    text: str,
    ws: str = WS_A,
    org: str = ORG_A,
    cluster: str | None = None,
) -> str:
    """One raw + normalized signal pair created at ``at``; returns the normalized id."""
    url = f"https://feed.example/{tag}"
    with env.session() as s:
        s.add(
            RawSignal(
                id=f"{tag}-raw", organization_id=org, workspace_id=ws,
                scout_request_id="a1-scout", source_type="rss", source_url=url, content=text,
                created_at=at, source_key="local-news", is_simulated=False,
            )
        )
        s.flush()
        s.add(
            NormalizedSignal(
                id=f"{tag}-norm", organization_id=org, workspace_id=ws,
                scout_request_id="a1-scout", raw_signal_id=f"{tag}-raw", cluster_id=cluster,
                source_type="rss", source_url=url, excerpt=text,
                content_hash=f"{abs(hash(tag)):064d}"[:64], created_at=at,
                source_key="local-news", is_simulated=False,
                ingest_metadata={"provenance": {"publisher": "Local News", "delivery": "rss"}},
            )
        )
        s.commit()
    return f"{tag}-norm"


def _plant_cluster(env: PrivacyEnv, tag: str, *, at: datetime, ws: str = WS_A) -> str:
    with env.session() as s:
        s.add(
            SignalCluster(
                id=f"{tag}-cluster", workspace_id=ws, scout_request_id="a1-scout",
                label="crossing", created_at=at,
            )
        )
        s.commit()
    return f"{tag}-cluster"


def _entry(text: str, tag: str) -> dict:
    """One ``observed_evidence`` entry in exactly the shape production writes.

    Built by the production copier itself from an unsaved signal, so the fixture cannot agree
    with a wrong shape (lane brief §5 on fixtures).
    """
    return _evidence(
        NormalizedSignal(
            source_type="rss", source_url=f"https://feed.example/{tag}", excerpt=text,
            source_key="local-news",
            ingest_metadata={"provenance": {"publisher": "Local News", "delivery": "rss"}},
        )
    )


def _safety_warnings() -> list[str]:
    """The claim-safety warnings production writes for :data:`CLAIM_TEXT`.

    Produced by the real checker over the real text, as ``pipeline.py`` does, so the fixture
    carries the genuine verbatim span rather than a hand-written imitation.
    """
    warnings = check_claim_safety(CLAIM_TEXT, "healthcare", ["tonic"]).warnings
    assert any(CLAIM_SPAN in w for w in warnings), warnings  # the leak this fixture is about
    assert any(w.startswith("Contains a blocked claim:") for w in warnings), warnings
    assert any("strictly regulated" in w for w in warnings), warnings
    return warnings


def _kept_warnings(warnings: list[str]) -> list[str]:
    """The warnings that quote no source text: the operator's claim, and the industry."""
    return [w for w in warnings if not w.startswith("Detected ")]


def _plant_card(
    env: PrivacyEnv,
    tag: str,
    *,
    at: datetime,
    evidence: list,
    ws: str = WS_A,
    org: str = ORG_A,
    cluster: str | None = None,
    warnings: list[str] | None = None,
    with_feedback: bool = False,
) -> str:
    """One card created at ``at``. ``warnings`` lands on both columns as the pipeline writes it."""
    warnings = warnings or []
    with env.session() as s:
        s.add(
            Opportunity(
                id=f"{tag}-opp", organization_id=org, workspace_id=ws, brand_id="a1-brand",
                scout_request_id="a1-scout", cluster_id=cluster, title="Level crossing",
                classification="demand_signal", decision="act_now",
                observed_evidence=evidence, source_summary=["rss"],
                risk_note="; ".join(warnings), claims_warnings=list(warnings), created_at=at,
            )
        )
        s.flush()
        s.add(
            OpportunityScore(
                id=f"{tag}-score", workspace_id=ws, opportunity_id=f"{tag}-opp", kind="opportunity"
            )
        )
        if with_feedback:
            s.add(
                OpportunityFeedback(
                    id=f"{tag}-fb", organization_id=org, workspace_id=ws,
                    opportunity_id=f"{tag}-opp", intelligence_record_id="a1-intel",
                    submitted_by_user_id=ALICE, is_useful=True, analysis_version="1",
                    scoring_version="1", fingerprint="f" * 64,
                )
            )
        s.commit()
    return f"{tag}-opp"


def _plant_record(env: PrivacyEnv, tag: str, *, normalized_signal_id: str) -> str:
    """An intelligence record of a signal (CASCADE from it), for a brief to be bound to."""
    with env.session() as s:
        s.add(
            SignalIntelligenceRecord(
                id=f"{tag}-intel", organization_id=ORG_A, workspace_id=WS_A,
                scout_request_id="a1-scout", normalized_signal_id=normalized_signal_id,
                location_id="a1-loc", analysis_version="1", scoring_version="1",
                fingerprint="e" * 64, enricher="test", accepted=True,
                classification="demand_signal", facts={},
            )
        )
        s.commit()
    return f"{tag}-intel"


def _plant_brief(env: PrivacyEnv, tag: str, *, opportunity_id: str, record_id: str) -> str:
    """An append-only Phase 5A brief of ``opportunity_id`` (CASCADE from it)."""
    with env.session() as s:
        s.add(
            RecommendationBrief(
                id=f"{tag}-brief", organization_id=ORG_A, workspace_id=WS_A,
                opportunity_id=opportunity_id, intelligence_record_id=record_id,
                brief_version=1, analysis_version="1", scoring_version="1",
                prompt_name="recommendation_brief", prompt_version="1.0.0",
                model_identifier="mock-model", input_hash="0" * 64, is_simulated=True,
                created_by=ALICE,
                created_by_snapshot=actor_snapshot(
                    user_id=ALICE, full_name="Alice", email="alice@privacy.example"
                ),
                summary="A summary.", rationale="A rationale.",
            )
        )
        s.commit()
    return f"{tag}-brief"


# --------------------------------------------------------------------------- #
# Reading: what the database still holds
# --------------------------------------------------------------------------- #
def _card(env: PrivacyEnv, opportunity_id: str) -> dict | None:
    rows = env.rows(Opportunity, Opportunity.id == opportunity_id)
    return rows[0] if rows else None


def _evidence_of(env: PrivacyEnv, opportunity_id: str) -> list | None:
    row = _card(env, opportunity_id)
    return row["observed_evidence"] if row else None


def _texts_anywhere(env: PrivacyEnv, needle: str) -> list[str]:
    """Every ``table.column`` whose stored text contains ``needle``, anywhere in the database."""
    hits: list[str] = []
    with env.witness.connect() as conn:
        for table in Base.metadata.sorted_tables:
            for row in conn.execute(select(*table.c)).all():
                for column, value in row._mapping.items():
                    if needle in str(value):
                        hits.append(f"{table.name}.{column}")
    return sorted(set(hits))


def _purge_source_evidence(env: PrivacyEnv, *, workspace_id: str | None = WS_A, days=SOURCE_DAYS):
    """One ``signal_evidence`` batch, committed, as the durable job runs it."""
    with env.session() as s:
        result = retention.purge_batch(
            s,
            RetentionClass.SIGNAL_EVIDENCE,
            retention.cutoff_for(NOW, days),
            batch_size=get_settings().retention_purge_batch_size,
            workspace_id=workspace_id,
        )
        s.commit()
    return result


# --------------------------------------------------------------------------- #
# The central requirement, at every relative age
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("shift", RELATIVE_AGES)
def test_expired_source_text_leaves_a_card_that_lives_on(env, monkeypatch, shift):
    """Mixed: one member past the source cut-off, one inside it.

    The card is 100 days old against a 365-day card duration, so its own class is nowhere near
    purging it — whatever its timestamp is relative to its evidence. The expired member's text
    must still go.
    """
    _set(monkeypatch, signal_evidence=SOURCE_DAYS, opportunities=CARD_DAYS)
    cluster = _plant_cluster(env, "k1", at=EXPIRED_AT)
    _plant_signal(env, "s1", at=EXPIRED_AT, text=OLD_TEXT, cluster=cluster)
    _plant_signal(env, "s2", at=LIVE_AT, text=FRESH_TEXT, cluster=cluster)
    card = _plant_card(
        env, "mix", at=EXPIRED_AT + shift, cluster=cluster,
        evidence=[_entry(OLD_TEXT, "s1"), _entry(FRESH_TEXT, "s2")],
    )
    assert _texts_anywhere(env, OLD_TEXT) == [
        "normalized_signals.excerpt", "opportunities.observed_evidence", "raw_signals.content",
    ]

    outcome = _purge_source_evidence(env)

    assert env.count(Opportunity, Opportunity.id == card) == 1
    assert _evidence_of(env, card) == [_entry(FRESH_TEXT, "s2")]
    assert _texts_anywhere(env, OLD_TEXT) == []
    assert _texts_anywhere(env, FRESH_TEXT) == [
        "normalized_signals.excerpt", "opportunities.observed_evidence", "raw_signals.content",
    ]
    assert outcome.source_text.as_dict() == {
        "cards_redacted": 1, "cards_deleted": 0, "cards_blocked": 0,
        "entries_dropped": 1, "warnings_dropped": 0,
    }


@pytest.mark.parametrize("shift", RELATIVE_AGES)
def test_a_card_whose_every_source_expired_goes_with_its_dependents(env, monkeypatch, shift):
    """Source-only, at every relative age: the card goes 265 days before its own cut-off."""
    _set(monkeypatch, signal_evidence=SOURCE_DAYS, opportunities=CARD_DAYS)
    cluster = _plant_cluster(env, "k2", at=EXPIRED_AT)
    _plant_signal(env, "s3", at=EXPIRED_AT, text=OLD_TEXT, cluster=cluster)
    _plant_signal(env, "s4", at=EXPIRED_AT, text=OLDER_TEXT, cluster=cluster)
    card = _plant_card(
        env, "only", at=EXPIRED_AT + shift, cluster=cluster, with_feedback=True,
        evidence=[_entry(OLD_TEXT, "s3"), _entry(OLDER_TEXT, "s4")],
    )

    outcome = _purge_source_evidence(env)

    assert env.count(Opportunity, Opportunity.id == card) == 0
    assert env.count(OpportunityFeedback, OpportunityFeedback.opportunity_id == card) == 0
    assert env.count(OpportunityScore, OpportunityScore.opportunity_id == card) == 0
    assert _texts_anywhere(env, OLD_TEXT) == []
    assert _texts_anywhere(env, OLDER_TEXT) == []
    assert (outcome.source_text.cards_deleted, outcome.source_text.entries_dropped) == (1, 2)


def test_a_fresh_card_keeps_every_entry_and_every_warning(env, monkeypatch):
    """The rule drops nothing while the source rows are inside their own duration."""
    _set(monkeypatch, signal_evidence=SOURCE_DAYS, opportunities=CARD_DAYS)
    cluster = _plant_cluster(env, "k3", at=LIVE_AT)
    _plant_signal(env, "s5", at=LIVE_AT, text=CLAIM_TEXT, cluster=cluster)
    warnings = _safety_warnings()
    card = _plant_card(
        env, "new", at=LIVE_AT, cluster=cluster, warnings=warnings,
        evidence=[_entry(CLAIM_TEXT, "s5")],
    )

    outcome = _purge_source_evidence(env)

    row = _card(env, card)
    assert row["observed_evidence"] == [_entry(CLAIM_TEXT, "s5")]
    assert row["claims_warnings"] == warnings
    assert row["risk_note"] == "; ".join(warnings)
    assert outcome.source_text.as_dict() == {
        "cards_redacted": 0, "cards_deleted": 0, "cards_blocked": 0,
        "entries_dropped": 0, "warnings_dropped": 0,
    }


def test_a_card_that_cites_nothing_and_quotes_nothing_is_left_alone(env, monkeypatch):
    """The seeded cards carry an empty ``observed_evidence`` and no warnings.

    They keep living on the ``opportunities`` clock with their cluster reference cleared, which
    is what ``test_privacy_retention`` has always asserted.
    """
    _set(monkeypatch, signal_evidence=SOURCE_DAYS, opportunities=CARD_DAYS)

    _purge_source_evidence(env, workspace_id=None)

    assert env.count(Opportunity) == 4
    assert {r["cluster_id"] for r in env.rows(Opportunity)} == {None}
    assert env.count(RawSignal) == 0 and env.count(NormalizedSignal) == 0


# --------------------------------------------------------------------------- #
# The warning columns
# --------------------------------------------------------------------------- #
def test_a_redacted_card_loses_the_warnings_that_quote_source_text(env, monkeypatch):
    """``claims_warnings`` and ``risk_note`` hold the matched span verbatim — here a 51-character
    stretch of a sentence, where the excerpt copy is bounded at 400. The two warning forms that
    quote the operator's own blocked claim and the industry name are not source text and stay."""
    _set(monkeypatch, signal_evidence=SOURCE_DAYS, opportunities=CARD_DAYS)
    cluster = _plant_cluster(env, "k4", at=EXPIRED_AT)
    _plant_signal(env, "s6", at=EXPIRED_AT, text=CLAIM_TEXT, cluster=cluster)
    _plant_signal(env, "s7", at=LIVE_AT, text=FRESH_TEXT, cluster=cluster)
    warnings = _safety_warnings()
    card = _plant_card(
        env, "warn", at=EXPIRED_AT, cluster=cluster, warnings=warnings,
        evidence=[_entry(CLAIM_TEXT, "s6"), _entry(FRESH_TEXT, "s7")],
    )
    assert "opportunities.claims_warnings" in _texts_anywhere(env, CLAIM_SPAN)
    assert "opportunities.risk_note" in _texts_anywhere(env, CLAIM_SPAN)

    outcome = _purge_source_evidence(env)

    row = _card(env, card)
    assert row["observed_evidence"] == [_entry(FRESH_TEXT, "s7")]
    assert row["claims_warnings"] == _kept_warnings(warnings)
    assert row["risk_note"] == "; ".join(_kept_warnings(warnings))
    assert _texts_anywhere(env, CLAIM_SPAN) == []
    assert _texts_anywhere(env, CLAIM_TEXT) == []
    assert outcome.source_text.warnings_dropped == 2


def test_a_card_that_cites_nothing_live_loses_its_quoting_warnings(env, monkeypatch):
    """A row whose evidence was already stripped still holds the warnings. It cites no live
    entry, so it cannot account for them either, and they go."""
    _set(monkeypatch, signal_evidence=SOURCE_DAYS, opportunities=CARD_DAYS)
    warnings = _safety_warnings()
    card = _plant_card(env, "stale", at=EXPIRED_AT, evidence=[], warnings=warnings)

    outcome = _purge_source_evidence(env)

    row = _card(env, card)
    assert row is not None  # nothing was cited, so nothing makes this a source-only card
    assert row["claims_warnings"] == _kept_warnings(warnings)
    assert row["risk_note"] == "; ".join(_kept_warnings(warnings))
    assert _texts_anywhere(env, CLAIM_SPAN) == []
    assert outcome.source_text.as_dict() == {
        "cards_redacted": 1, "cards_deleted": 0, "cards_blocked": 0,
        "entries_dropped": 0, "warnings_dropped": 2,
    }


def test_a_warning_whose_list_was_lost_is_still_removed_from_the_note(env, monkeypatch):
    """A legacy row may hold the join in ``risk_note`` without the list in ``claims_warnings``."""
    _set(monkeypatch, signal_evidence=SOURCE_DAYS, opportunities=CARD_DAYS)
    warnings = _safety_warnings()
    card = _plant_card(env, "note", at=EXPIRED_AT, evidence=[], warnings=warnings)
    with env.session() as s:
        s.execute(
            Opportunity.__table__.update()
            .where(Opportunity.__table__.c.id == card)
            .values(claims_warnings=[])
        )
        s.commit()

    _purge_source_evidence(env)

    assert _card(env, card)["risk_note"] == "; ".join(_kept_warnings(warnings))
    assert _texts_anywhere(env, CLAIM_SPAN) == []


# --------------------------------------------------------------------------- #
# Legacy rows: written before the rule, their signals already purged
# --------------------------------------------------------------------------- #
def test_a_legacy_card_loses_the_excerpts_whose_signals_are_already_gone(env, monkeypatch):
    """No signal row holds the text any more — the cluster reference was nulled long ago.

    Nothing links the entry back to a signal, so a rule keyed on the purge's own roots would
    never reach it. Keyed on what is still alive, it does.
    """
    _set(monkeypatch, signal_evidence=SOURCE_DAYS, opportunities=CARD_DAYS)
    _plant_signal(env, "s8", at=LIVE_AT, text=FRESH_TEXT)
    legacy = _plant_card(
        env, "leg", at=NOW - timedelta(days=30), cluster=None,
        evidence=[_entry(OLD_TEXT, "s1"), _entry(OLDER_TEXT, "s0"), _entry(FRESH_TEXT, "s8")],
    )
    assert _texts_anywhere(env, OLD_TEXT) == ["opportunities.observed_evidence"]

    outcome = _purge_source_evidence(env)

    assert _evidence_of(env, legacy) == [_entry(FRESH_TEXT, "s8")]
    assert _texts_anywhere(env, OLD_TEXT) == []
    assert _texts_anywhere(env, OLDER_TEXT) == []
    assert outcome.source_text.entries_dropped == 2


def test_a_legacy_card_with_only_orphaned_excerpts_is_deleted(env, monkeypatch):
    _set(monkeypatch, signal_evidence=SOURCE_DAYS, opportunities=CARD_DAYS)
    legacy = _plant_card(
        env, "orph", at=NOW - timedelta(days=30), cluster=None, evidence=[_entry(OLD_TEXT, "s1")]
    )

    outcome = _purge_source_evidence(env)

    assert env.count(Opportunity, Opportunity.id == legacy) == 0
    assert _texts_anywhere(env, OLD_TEXT) == []
    assert outcome.source_text.cards_deleted == 1


def test_an_entry_of_an_unknown_shape_is_never_touched(env, monkeypatch):
    """The rule reads the three keys the copier writes; anything else it leaves alone."""
    _set(monkeypatch, signal_evidence=SOURCE_DAYS, opportunities=CARD_DAYS)
    other = [{"source_type": "rss", "source_url": None}, "not-a-dict", {"note": "no excerpt"}]
    card = _plant_card(env, "odd", at=EXPIRED_AT, cluster=None, evidence=list(other))

    outcome = _purge_source_evidence(env)

    assert _evidence_of(env, card) == other
    assert (outcome.source_text.entries_dropped, outcome.source_text.cards_deleted) == (0, 0)


# --------------------------------------------------------------------------- #
# The append-only refusal (D-N4 item 37)
# --------------------------------------------------------------------------- #
def test_a_deletion_reaching_an_append_only_brief_is_refused_and_the_text_still_goes(
    env, monkeypatch, caplog
):
    """The retention purge marks itself a sanctioned privacy writer and deletes through Core
    statements, so neither the PostgreSQL backstop nor the ORM guard refuses its cascade into an
    append-only brief. The purge must refuse it itself, as the takedown does — and still clear
    the expired text."""
    _set(monkeypatch, signal_evidence=SOURCE_DAYS, opportunities=CARD_DAYS)
    cluster = _plant_cluster(env, "k5", at=EXPIRED_AT)
    _plant_signal(env, "s9", at=EXPIRED_AT, text=CLAIM_TEXT, cluster=cluster)
    live = _plant_signal(env, "s10", at=LIVE_AT, text=FRESH_TEXT)
    record = _plant_record(env, "keep", normalized_signal_id=live)
    warnings = _safety_warnings()
    card = _plant_card(
        env, "brf", at=EXPIRED_AT, cluster=cluster, warnings=warnings,
        evidence=[_entry(CLAIM_TEXT, "s9")],
    )
    brief = _plant_brief(env, "brf", opportunity_id=card, record_id=record)

    with caplog.at_level("ERROR"):
        outcome = _purge_source_evidence(env)

    # The append-only record is untouched and its card is kept with it.
    assert env.count(RecommendationBrief, RecommendationBrief.id == brief) == 1
    row = _card(env, card)
    assert row is not None
    # The source clock is still honoured: every copy of the expired text is gone.
    assert row["observed_evidence"] == []
    assert row["claims_warnings"] == _kept_warnings(warnings)
    assert _texts_anywhere(env, CLAIM_SPAN) == []
    assert _texts_anywhere(env, CLAIM_TEXT) == []
    assert (outcome.source_text.cards_blocked, outcome.source_text.cards_deleted) == (1, 0)
    refusal = next(
        r for r in caplog.records if r.msg == "privacy.retention.source_text_deletion_blocked"
    )
    assert refusal.extra_fields["reason"] == TAKEDOWN_BLOCKED_CODE
    assert refusal.extra_fields["opportunities"] == [card]


# --------------------------------------------------------------------------- #
# Scope, idempotence, and the undecided policy
# --------------------------------------------------------------------------- #
def test_nothing_is_touched_while_the_source_duration_is_undecided(env, monkeypatch):
    _set(monkeypatch, opportunities=CARD_DAYS)
    cluster = _plant_cluster(env, "k6", at=EXPIRED_AT)
    _plant_signal(env, "s11", at=EXPIRED_AT, text=OLD_TEXT, cluster=cluster)
    card = _plant_card(
        env, "uns", at=EXPIRED_AT, cluster=cluster, warnings=_safety_warnings(),
        evidence=[_entry(OLD_TEXT, "s11")],
    )
    before = env.snapshot()

    outcomes = {
        o.data_class: o
        for o in retention.sweep(env.session, classes=(RetentionClass.SIGNAL_EVIDENCE,))
    }

    assert outcomes["signal_evidence"].status == "policy_unset"
    assert env.snapshot() == before
    assert _evidence_of(env, card) == [_entry(OLD_TEXT, "s11")]
    assert _texts_anywhere(env, CLAIM_SPAN) == [
        "opportunities.claims_warnings", "opportunities.risk_note",
    ]


def test_the_expiry_is_idempotent_and_leaves_every_other_tenant_alone(env, monkeypatch):
    _set(monkeypatch, signal_evidence=SOURCE_DAYS, opportunities=CARD_DAYS)
    cluster = _plant_cluster(env, "k7", at=EXPIRED_AT)
    _plant_signal(env, "s12", at=EXPIRED_AT, text=OLD_TEXT, cluster=cluster)
    _plant_signal(env, "s13", at=LIVE_AT, text=FRESH_TEXT, cluster=cluster)
    card = _plant_card(
        env, "idem", at=EXPIRED_AT, cluster=cluster,
        evidence=[_entry(OLD_TEXT, "s12"), _entry(FRESH_TEXT, "s13")],
    )
    # A card of another organization holding the same text is not this job's to touch.
    _plant_card(env, "byst", at=EXPIRED_AT, ws=WS_B, org=ORG_B, evidence=[_entry(OLD_TEXT, "s12")])
    bystander = env.snapshot(belongs_to(ORG_B))

    first = _purge_source_evidence(env)
    after_first = env.snapshot()
    second = _purge_source_evidence(env)

    assert first.source_text.entries_dropped == 1
    assert second.source_text.entries_dropped == 0
    assert env.snapshot() == after_first
    assert _evidence_of(env, card) == [_entry(FRESH_TEXT, "s13")]
    assert env.snapshot(belongs_to(ORG_B)) == bystander
    assert _evidence_of(env, "byst-opp") == [_entry(OLD_TEXT, "s12")]


def test_a_sibling_workspace_of_the_same_organization_is_left_alone(env, monkeypatch):
    """The rule's aliveness test is scoped to the entry's own workspace, and the job's batch to
    its own: a sibling workspace's identical copy is purged by its own job."""
    _set(monkeypatch, signal_evidence=SOURCE_DAYS, opportunities=CARD_DAYS)
    _plant_card(env, "sib", at=EXPIRED_AT, ws=WS_A2, evidence=[_entry(OLD_TEXT, "s1")])
    card = _plant_card(env, "own", at=EXPIRED_AT, evidence=[_entry(OLD_TEXT, "s1")])

    _purge_source_evidence(env, workspace_id=WS_A)

    assert env.count(Opportunity, Opportunity.id == card) == 0
    assert _evidence_of(env, "sib-opp") == [_entry(OLD_TEXT, "s1")]

    _purge_source_evidence(env, workspace_id=WS_A2)

    assert env.count(Opportunity, Opportunity.id == "sib-opp") == 0
    assert _texts_anywhere(env, OLD_TEXT) == []


# --------------------------------------------------------------------------- #
# Through the durable job, as the sweep runs it
# --------------------------------------------------------------------------- #
def test_the_durable_job_expires_the_source_text_and_reports_it(env, monkeypatch):
    _set(monkeypatch, signal_evidence=SOURCE_DAYS, opportunities=CARD_DAYS)
    cluster = _plant_cluster(env, "k8", at=EXPIRED_AT)
    _plant_signal(env, "s14", at=EXPIRED_AT, text=CLAIM_TEXT, cluster=cluster)
    _plant_signal(env, "s15", at=LIVE_AT, text=FRESH_TEXT, cluster=cluster)
    card = _plant_card(
        env, "job", at=EXPIRED_AT, cluster=cluster, warnings=_safety_warnings(),
        evidence=[_entry(CLAIM_TEXT, "s14"), _entry(FRESH_TEXT, "s15")],
    )

    outcome = {
        o.data_class: o
        for o in retention.sweep(env.session, classes=(RetentionClass.SIGNAL_EVIDENCE,))
    }["signal_evidence"]
    assert (outcome.status, outcome.jobs_enqueued) == ("enqueued", 4)
    runner = JobRunner(
        settings=Settings(_env_file=None), session_factory=env.session,
        store=DurableJobStore(), clock=lambda: datetime.now(UTC),
    )
    ran = 0
    for _ in range(50):
        if not runner.poll_once(worker_id="w-ret1"):
            break
        ran += 1
    assert ran == 4

    assert _evidence_of(env, card) == [_entry(FRESH_TEXT, "s15")]
    assert _texts_anywhere(env, CLAIM_SPAN) == []
    summary = next(
        j for j in env.rows(Job, Job.job_type == JobType.RETENTION_PURGE.value)
        if j["workspace_id"] == WS_A
    )["result_summary"]
    assert summary["source_text"] == {
        "cards_redacted": 1, "cards_deleted": 0, "cards_blocked": 0,
        "entries_dropped": 1, "warnings_dropped": 2,
    }
