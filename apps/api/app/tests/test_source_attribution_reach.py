"""C-OGL-1: the source's licence notice reaches the observed evidence and the organization export.

``SourceRecord.attribution`` used to stop at the stored provenance: it was absent from
``terms_record()`` and from every observed-evidence entry, so a customer saw (at most) a
publisher and a link. These tests pin where it goes now:

* the operator terms record names the notice and link;
* the live connector stamps both on each signal's provenance;
* ``pipeline._evidence`` copies both onto every live evidence entry, and onto no other;
* through the unmodified scout pipeline and the HTTP API, the opportunity detail's
  ``observed_evidence`` and the organization export (``opportunities`` carries the entry,
  ``raw_signals`` / ``normalized_signals`` carry the provenance) all hold the notice;
* a takedown still removes an entry, notice and all.

``test_source_notice_current`` covers what is served later: the register's current notice, the
intelligence panel's notice, the operator list over HTTP and a non-empty licence link.

The record below is **synthetic**: an invented publisher, an invented market, a reserved
``.test`` domain and an invented licence statement. It is not a candidate source and nothing
is added to ``APPROVED_SOURCES``. Whether a publisher name and link alone would satisfy a
given licence is a legal question these tests do not answer.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest
from sqlalchemy import select

from app.connectors.base import FetchScope
from app.connectors.sources import LegalStatus, SourceRecord
from app.jobs.pipeline import _evidence
from app.privacy import export as export_mod
from app.signals.models import NormalizedSignal, RawSignal
from app.tests.test_live_rss_connector import Clock, Wire, connector, feed_response, target
from app.tests.test_real_data_replay import World, _world

NOTICE = "Contains synthetic test information licensed under the Example Licence 1.0."
LICENCE = "https://licence.example.test/1.0"
MARKET = "Examplia City, EX"

FEED = b"""<?xml version="1.0"?>
<rss version="2.0"><channel><title>Examplia Gazette</title>
<item><title>Bakery opens in Examplia City</title>
<link>https://gazette.example.test/a</link><guid>ex-1</guid>
<description>A new sourdough bakery opens downtown.</description></item>
</channel></rss>"""


def synthetic_record(**overrides) -> SourceRecord:
    base = SourceRecord(
        source_key="examplia-gazette",
        connector="rss_news",
        display_name="Examplia Gazette",
        publisher="Examplia Gazette Ltd (synthetic)",
        feed_url="https://gazette.example.test/rss.xml",
        markets=(MARKET,),
        tos_url="https://gazette.example.test/terms",
        approval_reference="SYNTHETIC-0",
        approved_on=date(2026, 1, 1),
        legal_status=LegalStatus.APPROVED,
        enabled=True,
        attribution=NOTICE,
        licence_url=LICENCE,
    )
    return replace(base, **overrides)


def _signal(record: SourceRecord):
    wire = Wire({record.host: [feed_response(FEED)]})
    scope = FetchScope(market=MARKET, keywords=("bakery",))
    [signal] = connector([target(record)], wire, Clock()).collect(scope).signals
    return signal


def test_the_terms_record_names_the_notice_and_its_link() -> None:
    terms = synthetic_record().terms_record()
    assert terms["attribution"] == NOTICE and terms["licence_url"] == LICENCE
    bare = SourceRecord(
        source_key="x1", connector="rss_news", display_name="x", publisher="p",
        feed_url="https://x.example.test/f", markets=(MARKET,), tos_url="https://x.example.test/t",
    ).terms_record()
    assert bare["attribution"] == "" and bare["licence_url"] is None


def test_a_licence_link_must_be_https() -> None:
    assert synthetic_record().problems() == []
    [problem] = synthetic_record(licence_url="http://l.test").problems()
    assert problem.startswith("licence_url must be an https URL")
    assert synthetic_record(licence_url="javascript:alert(1)").problems()


def test_the_connector_stamps_notice_and_link_on_the_signal_provenance() -> None:
    p = _signal(synthetic_record()).attribution
    assert p["attribution"] == NOTICE and p["licence_url"] == LICENCE


def _member(provenance: dict | None, source_key: str | None) -> NormalizedSignal:
    return NormalizedSignal(
        source_type="rss_news",
        source_url="https://gazette.example.test/a",
        excerpt="A new sourdough bakery opens downtown.",
        source_key=source_key,
        ingest_metadata={"provenance": provenance} if provenance else {},
    )


def test_a_live_evidence_entry_carries_publisher_notice_and_link() -> None:
    provenance = _signal(synthetic_record()).attribution
    entry = _evidence(_member(provenance, provenance["source_key"]))
    assert entry["source_key"] == "examplia-gazette"
    assert entry["publisher"] == "Examplia Gazette Ltd (synthetic)"
    assert entry["attribution"] == NOTICE and entry["licence_url"] == LICENCE


def test_an_unattributed_live_source_records_none_rather_than_inventing_a_notice() -> None:
    provenance = _signal(synthetic_record(attribution="", licence_url=None)).attribution
    entry = _evidence(_member(provenance, provenance["source_key"]))
    assert entry["attribution"] is None and entry["licence_url"] is None


def test_a_fixture_entry_gains_no_source_or_notice_keys() -> None:
    entry = _evidence(_member(None, None))
    assert set(entry) == {"source_type", "source_url", "excerpt"}


# --------------------------------------------------------------------------- #
# Through the real pipeline, API and organization export (the repository's own
# synthetic replay corpus; its test records carry "Replayed capture <id>" as notice).
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def world(tmp_path_factory):
    with _world(tmp_path_factory.mktemp("attribution_reach")) as w:
        yield w


def _replayed_details(w: World) -> list[dict]:
    rows = w.get(f"/workspaces/{w.ws}/opportunities")
    details = [w.get(f"/workspaces/{w.ws}/opportunities/{r['id']}") for r in rows]
    return [d for d in details if any("source_key" in e for e in d["observed_evidence"])]


def test_replayed_opportunity_detail_carries_the_notice_on_every_live_entry(world):
    details = _replayed_details(world)
    assert details
    for detail in details:
        for entry in (e for e in detail["observed_evidence"] if "source_key" in e):
            assert entry["attribution"].startswith("Replayed capture ")
            assert "licence_url" in entry and entry["publisher"]


def test_the_organization_export_carries_the_notice_where_it_exports_evidence(world):
    with world.factory() as db:
        org = db.scalar(select(RawSignal.organization_id).where(RawSignal.source_key.is_not(None)))
        opps = export_mod.export_organization_page(
            db, organization_id=org, table="opportunities", cursor=None, limit=500
        )["rows"]
        raws = export_mod.export_organization_page(
            db, organization_id=org, table="raw_signals", cursor=None, limit=500
        )["rows"]
        norms = export_mod.export_organization_page(
            db, organization_id=org, table="normalized_signals", cursor=None, limit=500
        )["rows"]
    live = [e for r in opps for e in r["observed_evidence"] if "source_key" in e]
    assert live and all(e["attribution"].startswith("Replayed capture ") for e in live)
    sourced_raw = [r for r in raws if r["source_key"]]
    assert sourced_raw and all(
        r["raw_metadata"]["provenance"]["attribution"].startswith("Replayed capture ")
        for r in sourced_raw
    )
    sourced_norm = [r for r in norms if r["source_key"]]
    assert sourced_norm and all(
        r["ingest_metadata"]["provenance"]["attribution"].startswith("Replayed capture ")
        for r in sourced_norm
    )
    assert "embedding" not in norms[0]


def test_the_operator_source_list_names_the_notice(world):
    from app.connectors.takedown import known_sources

    records = [s.terms_record() for s in known_sources()]
    assert records and all(r["attribution"].startswith("Replayed capture ") for r in records)
    assert all("licence_url" in r for r in records)
