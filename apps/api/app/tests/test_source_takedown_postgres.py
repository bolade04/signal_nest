"""P6-PRIV-4 on PostgreSQL: replayed live runs and a source takedown on the migrated schema.

The SQLite suite (``test_real_data_replay``) proves the behaviour through the HTTP API;
this module proves the same purge on PostgreSQL — the production database — where the
foreign keys, the ``CAST(json AS TEXT) LIKE`` evidence prefilter and the multi-table
deletes run on the real engine. The schema comes from Alembic (``upgrade head``) on a
database of this module's own; the runs go through the real pipeline with the live RSS
connector reading the replay corpus from a loopback server.

Gate: :func:`require_postgres` — FAILS in CI when ``TEST_POSTGRES_URL`` is unset and
skips only on a developer machine.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from app.audit.models import AuditLog
from app.brands.models import Brand
from app.connectors.feedcache import feed_cache
from app.connectors.models import SourceTakedown, SourceTakedownCase
from app.connectors.replay import ReplayServer
from app.connectors.takedown import (
    AUDIT_ACTION,
    lock_sources,
    source_signal_counts,
    takedown_source,
)
from app.core.config import get_settings
from app.core.enums import ScoutRequestStatus
from app.db.models import Base
from app.jobs.pipeline import _run
from app.locations.models import BusinessLocation
from app.opportunities.models import Opportunity
from app.organizations.models import Organization, User, Workspace
from app.scouting_requests.models import ScoutRequest
from app.signals.models import NormalizedSignal, RawSignal
from app.tests._auth2_support import pg_database, require_postgres

API_DIR = Path(__file__).resolve().parents[2]
MARKET = "Toronto, ON"
TAKEN = "replay-toronto-business"
KEPT = "replay-toronto-food"


@pytest.fixture(autouse=True)
def _postgres_required() -> None:
    require_postgres()


@pytest.fixture
def pg_factory() -> Iterator[sessionmaker]:
    with pg_database("sn_tkd") as url:
        env = {**os.environ, "DATABASE_URL": url}
        env.pop("SN_MIGRATION_MODE", None)
        done = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=API_DIR, env=env, capture_output=True, text=True,
        )
        assert done.returncode == 0, done.stdout + done.stderr
        engine = create_engine(url)
        try:
            yield sessionmaker(bind=engine, expire_on_commit=False)
        finally:
            engine.dispose()


@pytest.fixture
def replay_settings() -> Iterator[ReplayServer]:
    feed_cache.clear()
    with pytest.MonkeyPatch.context() as mp, ReplayServer() as server:
        mp.setenv("CONNECTOR_RSS_REPLAY_ORIGIN", server.origin)
        mp.setenv("CONNECTOR_RSS_LIVE_ENABLED", "true")
        # P6-CAP-1: live feeds also need the capability resolver's RSS decision, i.e. the
        # global flag (and no workspace disable override), as the SQLite replay world sets.
        mp.setenv("CONNECTOR_RSS_ENABLED", "true")
        get_settings.cache_clear()
        try:
            yield server
        finally:
            get_settings.cache_clear()
            feed_cache.clear()


def _tenant_run(factory, slug: str) -> str:
    with factory() as s:
        org = Organization(name=slug, slug=slug)
        s.add(org)
        s.flush()
        ws = Workspace(organization_id=org.id, name="Main", slug="main")
        s.add(ws)
        s.flush()
        brand = Brand(organization_id=org.id, workspace_id=ws.id, name=slug, industry="coffee")
        s.add(brand)
        s.flush()
        loc = BusinessLocation(
            organization_id=org.id, workspace_id=ws.id, brand_id=brand.id,
            name=f"{slug} Toronto", city="Toronto", state_province="ON", is_active=True,
        )
        s.add(loc)
        s.flush()
        req = ScoutRequest(
            organization_id=org.id, workspace_id=ws.id, brand_id=brand.id, location_id=loc.id,
            name="Toronto", status=ScoutRequestStatus.QUEUED.value, source_types=[],
            keywords=["coffee", "cafe", "café", "loyalty", "cold brew"], resolved_market=MARKET,
        )
        s.add(req)
        s.flush()
        stats = _run(s, req.id)
        s.commit()
        assert stats["coverage"]["reason"] == "live_sources", stats
        return org.id


def test_replayed_runs_and_a_takedown_purge_on_postgresql(pg_factory, replay_settings):
    orgs = {_tenant_run(pg_factory, "tenant-a"), _tenant_run(pg_factory, "tenant-b")}
    with pg_factory() as s:
        assert set(
            s.scalars(select(RawSignal.organization_id).where(RawSignal.source_key == TAKEN))
        ) == orgs
        kept_before = s.scalar(
            select(func.count()).select_from(RawSignal).where(RawSignal.source_key == KEPT)
        )
        evidence = {
            o.id: {e.get("source_key") for e in o.observed_evidence}
            for o in s.scalars(select(Opportunity))
        }
    only_taken = {o for o, keys in evidence.items() if keys == {TAKEN}}
    mixed = {o for o, keys in evidence.items() if TAKEN in keys and len(keys) > 1}
    assert only_taken and mixed

    with pg_factory() as s:
        result = takedown_source(
            s, source_key=TAKEN, reason="PG proof", external_reference="TKD-PG", actor_user_id=None
        )
        s.commit()
    assert result.verified
    zero = {"raw_signals": 0, "normalized_signals": 0, "opportunities_citing": 0}
    assert result.remaining == zero
    assert result.purged["opportunities_deleted"] == len(only_taken)
    assert result.purged["opportunities_redacted"] == len(mixed)

    with pg_factory() as s:  # an independent recount in a new session
        assert source_signal_counts(s, TAKEN) == result.remaining
        assert s.scalar(
            select(func.count()).select_from(NormalizedSignal)
            .where(NormalizedSignal.source_key == TAKEN)
        ) == 0
        assert s.scalar(
            select(func.count()).select_from(RawSignal).where(RawSignal.source_key == KEPT)
        ) == kept_before
        remaining = {o.id: o for o in s.scalars(select(Opportunity))}
        assert not (only_taken & set(remaining))
        for oid in mixed:
            assert all(e.get("source_key") != TAKEN for e in remaining[oid].observed_evidence)
        # D-9d: the row holds key, time and counts only; the opaque case id is in the
        # affected workspaces' audit entries and the private text in the case record.
        [row] = s.scalars(select(SourceTakedown)).all()
        assert row.purge_summary == result.purged and row.repeat_purges == []
        assert {c.name for c in SourceTakedown.__table__.columns} == {
            "id", "source_key", "taken_down_at", "purge_summary", "repeat_purges",
            "created_at", "updated_at",
        }
        entries = s.scalars(select(AuditLog).where(AuditLog.action == AUDIT_ACTION)).all()
        assert {e.organization_id for e in entries} == orgs
        [case] = s.scalars(select(SourceTakedownCase)).all()
        assert (case.reason, case.external_reference) == ("PG proof", "TKD-PG")
        assert {e.context["case_id"] for e in entries} == {case.id}
        assert all("TKD-PG" not in json.dumps(e.context) for e in entries)
        assert {c.name for c in SourceTakedownCase.__table__.columns} == {
            "id", "takedown_id", "source_key", "reason", "external_reference",
            "actor_user_id", "created_at",
        }

    with pg_factory() as s:  # idempotent repeat
        again = takedown_source(
            s, source_key=TAKEN, reason="PG proof again", external_reference="TKD-PG-2",
            actor_user_id=None,
        )
        s.commit()
    assert again.already_taken_down and again.verified
    assert all(v == 0 for v in again.purged.values())
    with pg_factory() as s:
        [row] = s.scalars(select(SourceTakedown)).all()
        assert [set(r) for r in row.repeat_purges] == [{"at", "purged"}]
        assert row.repeat_purges[0]["purged"] == again.purged
        assert s.scalar(select(func.count()).select_from(SourceTakedownCase)) == 2


def test_the_case_record_keeps_its_foreign_key_rules_on_postgresql(pg_factory):
    """D-9e on the production engine: erasing the actor sets the link NULL and keeps the
    case; the case cascades only from its suppression row; nothing else is touched."""
    with pg_factory() as s:
        user = User(email="op@example.test", full_name="Op", hashed_password="x", is_active=True)
        s.add(user)
        s.flush()
        row = SourceTakedown(source_key="fk-proof-key")
        s.add(row)
        s.flush()
        case = SourceTakedownCase(
            takedown_id=row.id, source_key=row.source_key, reason="private", actor_user_id=user.id
        )
        s.add(case)
        s.commit()
        case_id, user_id, row_id = case.id, user.id, row.id
    with pg_factory() as s:
        s.execute(text("DELETE FROM users WHERE id = :i"), {"i": user_id})
        s.commit()
    with pg_factory() as s:
        kept = s.get(SourceTakedownCase, case_id)
        assert kept is not None and kept.actor_user_id is None and kept.reason == "private"
        s.execute(text("DELETE FROM source_takedowns WHERE id = :i"), {"i": row_id})
        s.commit()
    with pg_factory() as s:
        assert s.get(SourceTakedownCase, case_id) is None


def _lock_timeout(session) -> None:
    session.execute(text("SET LOCAL lock_timeout = '300ms'"))


def test_a_takedown_waits_for_a_run_that_is_writing_the_source(pg_factory):
    """The shared per-source lock a scout run takes before writing a live source's
    signals (``without_taken_down``) holds a takedown of that source until the run
    commits, so the purge always sees the run's rows; other sources and other runs are
    not held up."""
    run, other_run, take = pg_factory(), pg_factory(), pg_factory()
    try:
        lock_sources(run, [TAKEN], exclusive=False)  # a run mid-write, transaction open
        lock_sources(other_run, [TAKEN], exclusive=False)  # runs share the lock
        other_run.rollback()

        _lock_timeout(take)
        with pytest.raises(DBAPIError) as held:
            lock_sources(take, [TAKEN], exclusive=True)
        assert getattr(held.value.orig, "sqlstate", None) == "55P03"  # lock_not_available
        take.rollback()

        _lock_timeout(take)
        lock_sources(take, [KEPT], exclusive=True)  # another source: not held
        take.rollback()

        run.commit()  # the run's write is durable; its lock is released with it
        _lock_timeout(take)
        lock_sources(take, [TAKEN], exclusive=True)
        take.rollback()
    finally:
        for session in (run, other_run, take):
            session.close()


# --------------------------------------------------------------------------- #
# C-TAKEDOWN-1: the rewritten warning columns on the production engine
# --------------------------------------------------------------------------- #
#: A marker placed inside the verbatim span ``competitor_attack`` quotes, so a database-wide
#: sweep can prove which copy of the taken-down source's words is left behind.
WARN_MARK = "tkd1pgmarker"
WARN_TEXT = (
    f"Regulars say they {WARN_MARK} stopped coming to the cafe because the big chain "
    "ignore every complaint about the queue."
)


def _mixed_card_id(factory) -> str:
    """One opportunity that cites the taken-down source *and* another: the redacted shape."""
    with factory() as s:
        for opp in s.scalars(select(Opportunity)):
            keys = {e.get("source_key") for e in opp.observed_evidence}
            if TAKEN in keys and len(keys) > 1:
                return opp.id
    raise AssertionError("the replay corpus produced no mixed card")


def test_the_rewritten_warning_columns_read_back_as_written_on_postgresql(
    pg_factory, replay_settings
):
    """P6-PRIV-4 / C-TAKEDOWN-1 on PostgreSQL.

    The SQLite module (``test_source_takedown_warnings``) proves the policy; this proves the
    **write** on the production engine: ``claims_warnings`` (``json`` array) and ``risk_note``
    (``text``) are rewritten inside the purge's transaction and must read back in a new session
    exactly as written, through psycopg's adapter -- a list that is still a list, not a string,
    with the taken-down source's span gone from both columns and from every other column of
    every table.

    The warnings are planted by the real :func:`check_claim_safety` over text that carries a
    marker, because the replay corpus is not guaranteed to trip a claim pattern; everything
    else in the world is the real pipeline's output.
    """
    from app.claims.engine import check_claim_safety

    _tenant_run(pg_factory, "tenant-warn")
    card_id = _mixed_card_id(pg_factory)
    planted = list(check_claim_safety(WARN_TEXT, "healthcare", ["miracle tonic"]).warnings)
    assert any(WARN_MARK in w for w in planted), planted
    kept_forms = [w for w in planted if not w.startswith("Detected ")]

    with pg_factory() as s:
        card = s.get(Opportunity, card_id)
        card.claims_warnings = planted
        card.risk_note = "; ".join(planted)
        s.commit()
    with pg_factory() as s:  # the plant itself round-tripped, so the premise is measured
        card = s.get(Opportunity, card_id)
        assert isinstance(card.claims_warnings, list)
        assert any(WARN_MARK in w for w in card.claims_warnings)

    with pg_factory() as s:
        result = takedown_source(
            s, source_key=TAKEN, reason="PG warning proof", external_reference="TKD-PG-W",
            actor_user_id=None,
        )
        s.commit()
    assert result.verified
    assert result.purged["warnings_dropped"] >= 1

    with pg_factory() as s:  # an independent read-back in a new session
        card = s.get(Opportunity, card_id)
        assert card is not None, "a mixed card is redacted, never deleted"
        assert isinstance(card.claims_warnings, list), type(card.claims_warnings)
        assert card.claims_warnings == kept_forms
        assert card.risk_note == "; ".join(kept_forms)
        assert all(e.get("source_key") != TAKEN for e in card.observed_evidence)
        # The count round-tripped through the suppression row's own ``json`` column.
        [row] = s.scalars(select(SourceTakedown)).all()
        assert row.purge_summary["warnings_dropped"] == result.purged["warnings_dropped"]

    # The span is in no column of any table, on the real engine.
    with pg_factory() as s:
        hits = []
        for table in Base.metadata.sorted_tables:
            for found in s.execute(select(*table.c)).all():
                for column, value in found._mapping.items():
                    if WARN_MARK in str(value):
                        hits.append(f"{table.name}.{column}")
        assert sorted(set(hits)) == []
