"""C-TAKEDOWN-1: a sanctioned takedown must not leave the source's verbatim text behind in
``opportunities.risk_note`` / ``claims_warnings`` (work order ``WORKORDER-C-TAKEDOWN-1-01.md``).

**The gap this module reproduces.** ``connectors/takedown.py::_purge`` has two dispositions for
an opportunity: every cluster member purged -> delete the card; some members surviving ("mixed")
-> rewrite ``observed_evidence`` only, dropping the entries whose ``source_key`` matches. Those
entries carry ``source_key`` and so filter exactly. **``claims_warnings`` and ``risk_note`` carry
no provenance of any kind**: they hold ``Detected <category>: '<span>'`` where the span is a
verbatim slice of the cluster members' *joined* text, produced before any per-member attribution
exists. Before this change the mixed branch never touched them, so a takedown left the
taken-down publisher's words on every mixed card it redacted.

**The policy is operator ruling D3, option A (2026-12-03).** No exact redaction is available
today, so when a redacted card holds any source-quoting warning, *all* of them go. That
over-redacts, and :func:`test_a_mixed_card_also_loses_a_surviving_sources_warning` pins the
loss the ruling accepts. The switch is one module constant
(``takedown.CLEAR_ALL_SOURCE_QUOTING_WARNINGS``).

**Fixtures are synthetic throughout** and the warning strings are produced by the real
:func:`app.claims.engine.check_claim_safety` over the real joined text, as ``jobs/pipeline.py``
does, so no assertion can agree with a hand-written imitation of a warning. ``APPROVED_SOURCES``
is untouched; no live source is named, fetched or activated.

**One discovery gap is recorded, not fixed** — see
:func:`test_a_member_reached_only_through_its_raw_signal_is_missed`, an ``xfail(strict=True)``.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from app.claims.engine import check_claim_safety
from app.connectors import takedown as takedown_module
from app.connectors.takedown import source_signal_counts, takedown_source
from app.db.models import Base
from app.feedback.models import OpportunityFeedback
from app.jobs.pipeline import _evidence
from app.opportunities.models import Opportunity, OpportunityScore
from app.signals.models import NormalizedSignal, RawSignal, SignalCluster
from app.tests._privacy_support import (
    ALICE,
    ORG_A,
    WS_A,
    PrivacyEnv,
    privacy_world,
)

NOW = datetime.now(UTC)

#: The source under takedown, and one that survives it. Synthetic keys: neither is registered
#: in ``APPROVED_SOURCES`` (which is empty), and the takedown accepts them because raw signals
#: with these keys exist.
TAKEN = "tkd1-taken-business"
KEPT = "tkd1-kept-food"

#: Distinctive markers, placed *inside* the verbatim span the claim checker will quote, so that
#: a database-wide text sweep proves which copy of which source's words is left behind.
TAKEN_MARK = "tkd1takenmarker"
KEPT_MARK = "tkd1keptmarker"
ORPHAN_MARK = "tkd1orphanmarker"

#: ``competitor_attack``'s greedy ``.*`` carries everything between the trigger words into
#: ``m.group(0)``, which is what makes the leak long and identifiable. Only the source whose
#: warning a test is about carries the trigger words.
TAKEN_TEXT = (
    f"Residents say they {TAKEN_MARK} will not return to the parade because the big chain "
    "ignore every complaint about the level crossing."
)
KEPT_TEXT = "A second post about the crossing works and the weekend parade, with no claim in it."
KEPT_ATTACK_TEXT = (
    f"Shoppers say they {KEPT_MARK} stopped going to the market because the rival traders "
    "ignore the queue at the till."
)
NEUTRAL_TEXT = "A neutral post about the crossing works, carrying no claim pattern at all."
ORPHAN_TEXT = (
    f"Commuters say they {ORPHAN_MARK} gave up on the early service because the operators "
    "ignore the timetable."
)

REASON = "Publisher letter TKD1 (confidential)"


@pytest.fixture
def env(tmp_path) -> Iterator[PrivacyEnv]:
    with privacy_world(tmp_path / "takedown-warnings.db") as e:
        yield e


# --------------------------------------------------------------------------- #
# Planting
# --------------------------------------------------------------------------- #
def _plant_cluster(env: PrivacyEnv, tag: str, *, ws: str = WS_A) -> str:
    with env.session() as s:
        s.add(
            SignalCluster(
                id=f"{tag}-cl", workspace_id=ws, scout_request_id="a1-scout",
                label="crossing", created_at=NOW,
            )
        )
        s.commit()
    return f"{tag}-cl"


def _plant_signal(
    env: PrivacyEnv,
    tag: str,
    *,
    text: str,
    cluster: str,
    source_key: str | None,
    raw_source_key: str | None = None,
    ws: str = WS_A,
    org: str = ORG_A,
) -> NormalizedSignal:
    """One raw + normalized pair in ``cluster``; returns an unsaved copy for ``_evidence``.

    ``raw_source_key`` defaults to ``source_key``. Passing them differently plants the shape
    the purge's second collection path exists for: a normalized signal reached only through
    its raw signal. The returned object carries the same fields the saved row does, so the
    production evidence copier builds the fixture's entry.
    """
    if raw_source_key is None:
        raw_source_key = source_key
    url = f"https://feed.example/{tag}"
    meta = {"provenance": {"publisher": "Example Press", "delivery": "rss"}}
    with env.session() as s:
        s.add(
            RawSignal(
                id=f"{tag}-raw", organization_id=org, workspace_id=ws,
                scout_request_id="a1-scout", source_type="rss", source_url=url, content=text,
                created_at=NOW, source_key=raw_source_key, is_simulated=False,
                raw_metadata=meta,
            )
        )
        s.flush()
        s.add(
            NormalizedSignal(
                id=f"{tag}-norm", organization_id=org, workspace_id=ws,
                scout_request_id="a1-scout", raw_signal_id=f"{tag}-raw", cluster_id=cluster,
                source_type="rss", source_url=url, excerpt=text,
                content_hash=f"{abs(hash(tag)):064d}"[:64], created_at=NOW,
                source_key=source_key, is_simulated=False, ingest_metadata=meta,
            )
        )
        s.commit()
    return NormalizedSignal(
        source_type="rss", source_url=url, excerpt=text, source_key=source_key,
        ingest_metadata=meta,
    )


def _warnings_over(*texts: str) -> list[str]:
    """The warnings production writes for these cluster members, from the real checker.

    ``jobs/pipeline.py`` passes the members' joined text, so a span belongs to no single
    member -- the fact that makes exact redaction unavailable (work order §2).
    """
    result = check_claim_safety(" ".join(texts), "healthcare", ["miracle tonic"])
    assert result.warnings, "the fixture must trip at least one claim pattern"
    return list(result.warnings)


def _plant_card(
    env: PrivacyEnv,
    tag: str,
    *,
    cluster: str | None,
    evidence: list[dict],
    warnings: list[str],
    ws: str = WS_A,
    org: str = ORG_A,
    with_feedback: bool = False,
) -> str:
    """One card, with ``warnings`` on both columns exactly as the pipeline writes them."""
    with env.session() as s:
        s.add(
            Opportunity(
                id=f"{tag}-opp", organization_id=org, workspace_id=ws, brand_id="a1-brand",
                scout_request_id="a1-scout", cluster_id=cluster, title="Level crossing",
                classification="demand_signal", decision="act_now",
                observed_evidence=evidence, source_summary=["rss"],
                risk_level="high", risk_note="; ".join(warnings),
                claims_warnings=list(warnings), created_at=NOW,
            )
        )
        s.flush()
        s.add(
            OpportunityScore(
                id=f"{tag}-sc", workspace_id=ws, opportunity_id=f"{tag}-opp", kind="opportunity"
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


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #
def _card(env: PrivacyEnv, opportunity_id: str) -> dict | None:
    rows = env.rows(Opportunity, Opportunity.id == opportunity_id)
    return rows[0] if rows else None


def _texts_anywhere(env: PrivacyEnv, needle: str) -> list[str]:
    """Every ``table.column`` whose stored value contains ``needle``, anywhere in the database."""
    hits: list[str] = []
    with env.witness.connect() as conn:
        for table in Base.metadata.sorted_tables:
            for row in conn.execute(select(*table.c)).all():
                for column, value in row._mapping.items():
                    if needle in str(value):
                        hits.append(f"{table.name}.{column}")
    return sorted(set(hits))


def _take_down(env: PrivacyEnv, key: str = TAKEN):
    with env.session() as s:
        result = takedown_source(
            s, source_key=key, reason=REASON, external_reference="TKD1-1", actor_user_id=ALICE
        )
        payload = {
            "purged": dict(result.purged),
            "remaining": dict(result.remaining),
            "verified": result.verified,
        }
        s.commit()
    return payload


def _mixed_world(env: PrivacyEnv, *, attack_from_kept: bool = False) -> tuple[str, list[str]]:
    """A mixed card: one member from the taken-down source, one that survives it.

    ``attack_from_kept`` moves the claim trigger into the surviving member's text, so the only
    source-quoting warning on the card quotes a source the takedown does not touch.
    """
    cluster = _plant_cluster(env, "mix")
    taken_text = NEUTRAL_TEXT if attack_from_kept else TAKEN_TEXT
    kept_text = KEPT_ATTACK_TEXT if attack_from_kept else KEPT_TEXT
    taken = _plant_signal(env, "mixtaken", text=taken_text, cluster=cluster, source_key=TAKEN)
    kept = _plant_signal(env, "mixkept", text=kept_text, cluster=cluster, source_key=KEPT)
    warnings = _warnings_over(taken_text, kept_text)
    card = _plant_card(
        env, "mix", cluster=cluster,
        evidence=[_evidence(taken), _evidence(kept)], warnings=warnings,
    )
    return card, warnings


# --------------------------------------------------------------------------- #
# The gap, and the fix
# --------------------------------------------------------------------------- #
def test_the_fixture_really_does_plant_the_leak(env):
    """The premise, measured: before the takedown the card quotes the source verbatim.

    Without this the fix could pass against a fixture that never carried the text.
    """
    _mixed_world(env)
    card = _card(env, "mix-opp")
    assert any(TAKEN_MARK in w for w in card["claims_warnings"]), card["claims_warnings"]
    assert TAKEN_MARK in card["risk_note"]
    # And the span is long, not a four-character word: this is the measured exposure.
    quoted = next(w for w in card["claims_warnings"] if TAKEN_MARK in w)
    assert len(quoted) > 60, quoted


def test_a_mixed_card_loses_the_taken_down_sources_text_everywhere(env):
    """The redaction: after the takedown the planted text is in no column of any table."""
    _mixed_world(env)
    assert _texts_anywhere(env, TAKEN_MARK), "precondition: the text is present before"

    result = _take_down(env)

    assert _texts_anywhere(env, TAKEN_MARK) == []
    card = _card(env, "mix-opp")
    assert card is not None, "a mixed card is redacted, never deleted"
    assert result["purged"]["opportunities_redacted"] == 1
    assert result["purged"]["opportunities_deleted"] == 0
    assert result["purged"]["warnings_dropped"] >= 1


def test_the_surviving_sources_evidence_entry_and_risk_level_are_kept(env):
    """The redaction is bounded: it takes warnings and the purged entries, nothing else."""
    _mixed_world(env)
    _take_down(env)

    card = _card(env, "mix-opp")
    entries = card["observed_evidence"]
    assert [e["source_key"] for e in entries] == [KEPT]
    assert KEPT_TEXT in entries[0]["excerpt"]
    # ``risk_level`` is a column, not text, and survives the loss of the warnings that
    # explain it -- a consequence the operator should see stated (work order §2, D3).
    assert card["risk_level"] == "high"
    assert card["title"] == "Level crossing"


def test_the_warnings_that_quote_no_source_text_are_kept(env):
    """Only the source-quoting forms go: the operator's own blocked claim and the industry
    warning are not source text and stay."""
    _, warnings = _mixed_world(env)
    kept_forms = [w for w in warnings if not w.startswith("Detected ")]
    assert kept_forms, "the fixture must carry at least one non-source warning"

    _take_down(env)

    card = _card(env, "mix-opp")
    assert card["claims_warnings"] == kept_forms
    assert card["risk_note"] == "; ".join(kept_forms)
    assert not any(w.startswith("Detected ") for w in card["claims_warnings"])


@pytest.mark.parametrize("column", ["claims_warnings", "risk_note"])
def test_each_warning_column_is_cleared_independently(env, column):
    """A row that holds the quoting warning in only one of the two columns is still cleaned
    -- the shape a card written by older code, or half-cleared earlier, can be in."""
    cluster = _plant_cluster(env, "one")
    taken = _plant_signal(env, "onetaken", text=TAKEN_TEXT, cluster=cluster, source_key=TAKEN)
    kept = _plant_signal(env, "onekept", text=KEPT_TEXT, cluster=cluster, source_key=KEPT)
    warnings = _warnings_over(TAKEN_TEXT, KEPT_TEXT)
    card = _plant_card(
        env, "one", cluster=cluster, evidence=[_evidence(taken), _evidence(kept)],
        warnings=warnings,
    )
    # Blank the other column, leaving the quoting text in ``column`` alone.
    with env.session() as s:
        row = s.get(Opportunity, card)
        if column == "claims_warnings":
            row.risk_note = None
        else:
            row.claims_warnings = []
        s.commit()
    assert _texts_anywhere(env, TAKEN_MARK)

    _take_down(env)

    assert _texts_anywhere(env, TAKEN_MARK) == []


# --------------------------------------------------------------------------- #
# The known loss under option (a), accepted by operator ruling D3 (2026-12-03)
# --------------------------------------------------------------------------- #
def test_a_mixed_card_also_loses_a_surviving_sources_warning(env):
    """**This over-redaction is deliberate: operator ruling D3, option A, accepts it.**

    The only source-quoting warning on this card quotes ``KEPT``, a source the takedown does
    not touch. Option (a) clears it anyway, because nothing in the row records which cluster
    member a warning quoted. A safety signal therefore disappears for a reason unrelated to
    the taken-down source. The test exists so the cost stays pinned rather than being
    discovered in a workspace.
    """
    _, warnings = _mixed_world(env, attack_from_kept=True)
    card_before = _card(env, "mix-opp")
    assert any(KEPT_MARK in w for w in card_before["claims_warnings"])
    assert not any(TAKEN_MARK in w for w in card_before["claims_warnings"])

    result = _take_down(env)

    card = _card(env, "mix-opp")
    # The surviving source's *evidence* is kept and its *warning* is lost: exactly the
    # asymmetry option (a) accepts, and the reason D3 is an operator ruling and not a detail.
    assert _texts_anywhere(env, KEPT_MARK) == [
        "normalized_signals.excerpt",
        "opportunities.observed_evidence",
        "raw_signals.content",
    ]
    assert not any(KEPT_MARK in w for w in card["claims_warnings"])
    assert KEPT_MARK not in (card["risk_note"] or "")
    assert result["purged"]["warnings_dropped"] >= 1
    # The surviving source's own rows are untouched: only the derived warning was lost.
    assert env.count(NormalizedSignal, NormalizedSignal.source_key == KEPT) == 1


def test_the_policy_switch_turns_the_clearing_off_whole(env, monkeypatch):
    """The policy is one constant. With it off, the warnings stay as they were before it."""
    monkeypatch.setattr(takedown_module, "CLEAR_ALL_SOURCE_QUOTING_WARNINGS", False)
    _mixed_world(env)

    result = _take_down(env)

    card = _card(env, "mix-opp")
    assert result["purged"]["warnings_dropped"] == 0
    assert any(TAKEN_MARK in w for w in card["claims_warnings"]), "the shipped leak, unchanged"
    assert result["purged"]["opportunities_redacted"] == 1


# --------------------------------------------------------------------------- #
# What must not change
# --------------------------------------------------------------------------- #
def test_a_source_only_card_is_still_deleted_with_its_feedback(env):
    """The delete disposition is untouched (work order §4.4)."""
    cluster = _plant_cluster(env, "only")
    taken = _plant_signal(env, "onlytaken", text=TAKEN_TEXT, cluster=cluster, source_key=TAKEN)
    warnings = _warnings_over(TAKEN_TEXT)
    _plant_card(
        env, "only", cluster=cluster, evidence=[_evidence(taken)], warnings=warnings,
        with_feedback=True,
    )
    assert env.count(OpportunityFeedback, OpportunityFeedback.opportunity_id == "only-opp") == 1

    result = _take_down(env)

    assert _card(env, "only-opp") is None
    assert env.count(OpportunityFeedback, OpportunityFeedback.opportunity_id == "only-opp") == 0
    assert result["purged"]["opportunities_deleted"] == 1
    assert result["purged"]["feedback_removed"] == 1
    # A deleted card is never also counted as redacted, and its warnings are not "dropped":
    # the row went whole.
    assert result["purged"]["opportunities_redacted"] == 0
    assert result["purged"]["warnings_dropped"] == 0
    assert _texts_anywhere(env, TAKEN_MARK) == []


def test_an_unrelated_card_in_the_same_workspace_is_untouched(env):
    """A card of another source keeps every column, including its warnings."""
    _mixed_world(env)
    other_cluster = _plant_cluster(env, "oth")
    other = _plant_signal(
        env, "othkept", text=KEPT_ATTACK_TEXT, cluster=other_cluster, source_key=KEPT
    )
    other_warnings = _warnings_over(KEPT_ATTACK_TEXT)
    _plant_card(
        env, "oth", cluster=other_cluster, evidence=[_evidence(other)], warnings=other_warnings
    )
    before = _card(env, "oth-opp")

    _take_down(env)

    assert _card(env, "oth-opp") == before


def test_a_card_citing_nothing_is_left_alone(env):
    """A card the discovery predicate cannot reach, and should not: it cites no evidence and
    its warnings quote no source this takedown purges."""
    _mixed_world(env)
    _plant_card(env, "bare", cluster=None, evidence=[], warnings=_warnings_over(KEPT_ATTACK_TEXT))
    before = _card(env, "bare-opp")

    _take_down(env)

    assert _card(env, "bare-opp") == before


def test_the_redaction_is_idempotent(env):
    """A second takedown of the same source changes nothing (work order §5)."""
    _mixed_world(env)
    _take_down(env)
    after_first = env.snapshot()

    repeat = _take_down(env)

    assert repeat["purged"]["warnings_dropped"] == 0
    assert repeat["purged"]["opportunities_redacted"] == 0
    changed = [t for t, rows in env.snapshot().items() if rows != after_first.get(t)]
    # Only the suppression record's own history and the new audit/case rows may differ.
    assert set(changed) <= {"source_takedowns", "source_takedown_cases", "audit_logs"}, changed


def test_verified_stays_true_after_the_redaction(env):
    """``TakedownResult.verified`` is a compliance claim: it must still hold once the warning
    columns are rewritten."""
    _mixed_world(env)

    result = _take_down(env)

    assert result["verified"] is True
    assert result["remaining"] == {
        "raw_signals": 0, "normalized_signals": 0, "opportunities_citing": 0
    }
    with env.session() as s:
        assert source_signal_counts(s, TAKEN)["opportunities_citing"] == 0


def test_the_audit_entry_carries_the_count_and_no_excerpt(env):
    """Counts only, never an excerpt or an id in the audit row (work order §4.3)."""
    from app.audit.models import AuditLog

    _mixed_world(env)

    _take_down(env)

    rows = env.rows(AuditLog, AuditLog.workspace_id == WS_A)
    entries = [r for r in rows if r["action"] == takedown_module.AUDIT_ACTION.value]
    assert len(entries) == 1, entries
    state = entries[0]["new_state"]
    assert state["warnings_dropped"] >= 1
    assert state["opportunities_redacted"] == 1
    assert all(isinstance(v, int) and not isinstance(v, bool) for v in state.values())
    assert TAKEN_MARK not in str(entries[0]), "no excerpt anywhere in the audit row"
    assert REASON not in str(entries[0]), "the private reason never reaches an audit entry"


def test_a_protected_brief_still_refuses_the_whole_takedown_and_changes_nothing(env):
    """The append-only refusal runs before the first write and is unaffected by the new one.

    ``_refuse_append_only_references`` is called before the redaction loop, so a refusal must
    leave the warnings exactly as they were -- including the text this change would otherwise
    have removed.
    """
    from app.briefs.models import RecommendationBrief
    from app.core.errors import ConflictError
    from app.intelligence.records import SignalIntelligenceRecord

    cluster = _plant_cluster(env, "prot")
    taken = _plant_signal(env, "prottaken", text=TAKEN_TEXT, cluster=cluster, source_key=TAKEN)
    _plant_card(
        env, "prot", cluster=cluster, evidence=[_evidence(taken)],
        warnings=_warnings_over(TAKEN_TEXT),
    )
    scoped = {"organization_id": ORG_A, "workspace_id": WS_A, "scout_request_id": "a1-scout"}
    with env.session() as s:
        s.add(
            SignalIntelligenceRecord(
                id="prot-intel", normalized_signal_id="prottaken-norm",
                opportunity_id="prot-opp", analysis_version="1", scoring_version="1",
                fingerprint="p" * 64, enricher="test", accepted=True, classification="x",
                facts={}, **scoped,
            )
        )
        s.flush()
        s.add(
            RecommendationBrief(
                id="prot-brief", organization_id=ORG_A, workspace_id=WS_A,
                opportunity_id="prot-opp", intelligence_record_id="prot-intel",
                brief_version=1, analysis_version="1", scoring_version="1",
                prompt_name="explain_opportunity", prompt_version="1.2.0",
                model_identifier="mock-1", input_hash="0" * 64, is_simulated=True,
                created_by=ALICE, created_by_snapshot="Name prv-alice",
                summary="A brief bound to the card the purge would delete.",
                rationale="Inference: the crossing matters.",
                recommended_actions=[], suggested_angles=[], risk_notes=[],
                evidence_refs=["prot-intel"],
            )
        )
        s.commit()
    before = env.snapshot()

    with pytest.raises(ConflictError) as raised:
        _take_down(env)

    assert raised.value.code == takedown_module.TAKEDOWN_BLOCKED_CODE
    assert env.snapshot() == before, "a refused takedown writes nothing at all"
    # The refusal is the whole takedown, per-batch -- this path is NOT the per-card refusal
    # that C-RET-1's retention clock uses (operator decision D2 covers that one only).
    assert _texts_anywhere(env, TAKEN_MARK)


# --------------------------------------------------------------------------- #
# RECORDED, NOT FIXED: a card the discovery predicate can miss
# --------------------------------------------------------------------------- #
@pytest.mark.xfail(
    strict=True,
    reason=(
        "RECORDED GAP, verification left open (C-TAKEDOWN-1 handoff §Discovery). The purge "
        "collects normalized signals two ways -- by their own source_key, and through their raw "
        "signal -- but discovers CARDS one way only: _opportunities_citing matches source_key "
        "inside observed_evidence. jobs/pipeline.py::_evidence omits source_key when the "
        "normalized signal has none, so a member reached only through its raw signal leaves an "
        "entry the filter cannot match and a card the walk never visits. Its evidence excerpt, "
        "its risk_note and its claims_warnings all keep the taken-down source's text, and "
        "source_signal_counts under-counts, so verified reports true. NOT reachable through "
        "today's pipeline, which writes the same key to both rows; reachable the moment any "
        "re-normalisation or backfill writes them differently. Fixing it means changing the "
        "discovery predicate to cluster membership, which is outside this work order."
    ),
)
def test_a_member_reached_only_through_its_raw_signal_is_missed(env):
    cluster = _plant_cluster(env, "orph")
    # Raw signal carries the taken-down key; its normalized signal carries none. The purge
    # deletes the normalized row (second collection path) but the card is never discovered.
    orphan = _plant_signal(
        env, "orphtaken", text=ORPHAN_TEXT, cluster=cluster,
        source_key=None, raw_source_key=TAKEN,
    )
    kept = _plant_signal(env, "orphkept", text=KEPT_TEXT, cluster=cluster, source_key=KEPT)
    _plant_card(
        env, "orph", cluster=cluster, evidence=[_evidence(orphan), _evidence(kept)],
        warnings=_warnings_over(ORPHAN_TEXT, KEPT_TEXT),
    )
    # The entry really does lack the key the filter looks for: that is the whole mechanism.
    assert "source_key" not in _card(env, "orph-opp")["observed_evidence"][0]

    result = _take_down(env)

    # What the gap costs, asserted so the xfail names a measured failure and not a guess.
    assert env.count(NormalizedSignal, NormalizedSignal.id == "orphtaken-norm") == 0
    assert _texts_anywhere(env, ORPHAN_MARK) == []  # <- fails: the copies survive
    assert result["verified"] is True


def _plant_inverse_shape(env: PrivacyEnv) -> None:
    """The mirror of the orphan shape: the normalized row carries the taken-down key, its raw
    row carries another. Used by the two tests below, which split what it proves."""
    cluster = _plant_cluster(env, "both")
    # A plain pair elsewhere, so the key is one the takedown recognises at all; it carries no
    # marker and no card, so it cannot satisfy any assertion below.
    _plant_signal(
        env, "bothknown", text=NEUTRAL_TEXT, cluster=_plant_cluster(env, "known"),
        source_key=TAKEN,
    )
    taken = _plant_signal(
        env, "bothtaken", text=TAKEN_TEXT, cluster=cluster, source_key=TAKEN, raw_source_key=KEPT
    )
    kept = _plant_signal(env, "bothkept", text=KEPT_TEXT, cluster=cluster, source_key=KEPT)
    _plant_card(
        env, "both", cluster=cluster, evidence=[_evidence(taken), _evidence(kept)],
        warnings=_warnings_over(TAKEN_TEXT, KEPT_TEXT),
    )


def test_the_card_is_found_whenever_its_own_member_carries_the_key(env):
    """The companion of the xfail above, and it passes: card discovery needs the normalized
    row's own ``source_key`` to be *absent*, not merely different from its raw row's.

    This is what keeps the recorded discovery gap narrow, and it is the part of the inverse
    shape that falls inside this work order -- the card's own columns.
    """
    _plant_inverse_shape(env)

    _take_down(env)

    card = _card(env, "both-opp")
    assert not any(TAKEN_MARK in w for w in card["claims_warnings"])
    assert TAKEN_MARK not in (card["risk_note"] or "")
    assert [e["source_key"] for e in card["observed_evidence"]] == [KEPT]
    assert _texts_anywhere(env, TAKEN_MARK) == ["raw_signals.content"]  # see the xfail below


@pytest.mark.xfail(
    strict=True,
    reason=(
        "SECOND RECORDED GAP, verification left open (C-TAKEDOWN-1 handoff §Discovery, the "
        "inverse shape). Raw signals are collected one way only -- RawSignal.source_key == key "
        "-- and there is no path from a normalized signal back to its raw row. So a normalized "
        "signal carrying the taken-down key whose raw row carries another leaves the full "
        "taken-down CONTENT in raw_signals.content, while the card above is correctly redacted. "
        "source_signal_counts() counts raw signals by the same predicate, so it reports 0 and "
        "verified reports true. Outside this work order: the fix is in the purge's collection, "
        "not in the warning columns. NOT reachable through today's pipeline, which writes one "
        "provenance source_key to both rows."
    ),
)
def test_the_inverse_shape_leaves_the_raw_content_behind(env):
    _plant_inverse_shape(env)

    result = _take_down(env)

    assert result["verified"] is True  # the compliance claim, while the content is still there
    assert _texts_anywhere(env, TAKEN_MARK) == []  # <- fails: raw_signals.content survives
