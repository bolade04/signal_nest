"""Finding A-1 on PostgreSQL: a corrected licence notice reaches stored opportunities.

The SQLite suite (``test_source_notice_current``) proves the behaviour over HTTP; this module
repeats the core of it on the migrated schema of the production engine, for two tenants that
share one global register: the opportunity page, the organization export (opportunities and
intelligence records) and a takedown.

Gate: ``require_postgres`` - FAILS in CI when ``TEST_POSTGRES_URL`` is unset and skips only on
a developer machine.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from sqlalchemy import select

from app.connectors import replay as replay_mod
from app.connectors.takedown import takedown_source
from app.core.errors import NotFoundError
from app.opportunities.models import Opportunity
from app.opportunities.routes import get_opportunity
from app.privacy.export import export_organization_page
from app.tests._auth2_support import require_postgres
from app.tests.test_source_takedown_postgres import (  # noqa: F401 - fixtures
    TAKEN,
    _tenant_run,
    pg_factory,
    replay_settings,
)

OLD = ("Old synthetic notice.", "https://licence.example.test/1.0")
NEW = ("Corrected synthetic notice.", "https://licence.example.test/2.0")


@pytest.fixture(autouse=True)
def _postgres_required() -> None:
    require_postgres()


def _pairs(evidence) -> set[tuple]:
    return {(e["attribution"], e["licence_url"]) for e in evidence if "source_key" in e}


def test_a_corrected_notice_reaches_both_tenants_stored_opportunities(
    pg_factory, replay_settings, monkeypatch  # noqa: F811
):
    current = [OLD]
    original = replay_mod.replay_targets
    monkeypatch.setattr(
        replay_mod,
        "replay_targets",
        lambda *a, **k: [
            replace(t, source=replace(t.source, attribution=current[0][0],
                                      licence_url=current[0][1]))
            for t in original(*a, **k)
        ],
    )
    orgs = [_tenant_run(pg_factory, "notice-a"), _tenant_run(pg_factory, "notice-b")]

    def served(org: str) -> tuple[set[tuple], set[tuple], set[str]]:
        """What the page and the export show for ``org``, and the opportunity ids exported."""
        with pg_factory() as s:
            cards = s.scalars(select(Opportunity).where(Opportunity.organization_id == org)).all()
            assert cards
            page: set[tuple] = set()
            for card in cards:
                detail = get_opportunity(card.workspace_id, card.id, db=s, ctx=None)
                page |= _pairs(detail.observed_evidence)
            rows = export_organization_page(
                s, organization_id=org, table="opportunities", cursor=None, limit=500
            )["rows"]
            exported = {p for r in rows for p in _pairs(r["observed_evidence"])}
            analyses = export_organization_page(
                s, organization_id=org, table="signal_intelligence_records", cursor=None, limit=500
            )["rows"]
            assert analyses  # every signal here comes from a live source
            exported |= {
                (r["source"]["attribution"], r["source"]["licence_url"]) for r in analyses
            }
            assert not s.dirty  # reading corrected nothing in the database
            return page, exported, {r["id"] for r in rows}

    before = {org: served(org) for org in orgs}
    current[0] = NEW
    for org in orgs:
        assert before[org][:2] == ({OLD}, {OLD})
        assert served(org) == ({NEW}, {NEW}, before[org][2])
    with pg_factory() as s:
        cards = s.scalars(select(Opportunity)).all()
        assert {p for o in cards for p in _pairs(o.observed_evidence)} == {OLD}
        # The register is shared; the opportunities stay each tenant's own.
        mine, theirs = (next(o for o in cards if o.organization_id == org) for org in orgs)
        with pytest.raises(NotFoundError):
            get_opportunity(mine.workspace_id, theirs.id, db=s, ctx=None)

    with pg_factory() as s:
        takedown_source(
            s, source_key=TAKEN, reason="Synthetic", external_reference=None, actor_user_id=None
        )
        s.commit()
    with pg_factory() as s:
        for card in s.scalars(select(Opportunity)).all():
            detail = get_opportunity(card.workspace_id, card.id, db=s, ctx=None)
            assert TAKEN not in {e.get("source_key") for e in detail.observed_evidence}
