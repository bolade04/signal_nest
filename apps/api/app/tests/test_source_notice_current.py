"""The licence notice shown with a source's text is the register's current one, and a source
cannot be approved without settling it (review findings A-1 to A-4 on C-OGL-1).

* **A-1** a notice corrected in the register reaches opportunities that already exist - page,
  intelligence panel and organization export - without rewriting a stored row; a source that
  was taken down or left the register breaks no page;
* **A-2** a record with no notice, or with a licence link the page would drop, is refused at
  approval with the reason; "this licence asks for none" is an explicit, named decision;
* **A-3** the intelligence payload carries the notice of the source it quotes;
* **A-4** the operator list names notice and link over HTTP, and a non-empty link is followed
  from the register through the pipeline to the API and the export.

And four points of the review of that change: exported intelligence records name their source
(N-1), wording whose approval does not stand is not served (N-2), placeholders are no notice and
no decision (N-3), and ``tos_url`` is any https URL, not the licence link's stricter rule (N-4).

Every publisher, notice and link here is invented; ``APPROVED_SOURCES`` stays empty. No test
says which wording satisfies a licence: that is a legal question.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
from sqlalchemy import select

from app.connectors import replay as replay_mod
from app.connectors import takedown as takedown_mod
from app.connectors.content import is_public_https_link, safe_entry_url
from app.connectors.notices import with_current_notices
from app.connectors.replay import CorpusError, capture_source
from app.connectors.sources import LegalStatus, SourceRecord, registry_problems
from app.db import seed as seed_mod
from app.intelligence.read_service import get_opportunity_intelligence
from app.intelligence.records import SignalIntelligenceRecord
from app.jobs.pipeline import _run
from app.opportunities.models import Opportunity
from app.organizations.models import Organization, Workspace
from app.privacy import export as export_mod
from app.scouting_requests.models import ScoutRequest
from app.signals.models import NormalizedSignal, RawSignal
from app.tests._auth2_support import active_rate_limiter
from app.tests.test_live_rss_connector import LIVE, _settings, gate, target
from app.tests.test_real_data_replay import API, REPLAY_MARKET, TAKEN, World, _world
from app.tests.test_source_attribution_reach import LICENCE, NOTICE, synthetic_record

NEW_NOTICE = "Contains corrected synthetic information licensed under the Example Licence 2.0."
NEW_LICENCE = "https://licence.example.test/2.0"
KEY = "examplia-gazette"
LINK_CASES = json.loads(
    (
        Path(__file__).resolve().parents[3] / "web/src/test/fixtures/external-link-cases.json"
    ).read_text()
)["cases"]


# --------------------------------------------------------------------------- #
# A-2: what a record must settle before it can run
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("case", LINK_CASES, ids=lambda c: c["why"])
def test_the_register_accepts_only_links_the_page_shows(case) -> None:
    """The web suite (``links.test.ts``) runs the same table against ``safeExternalHref``."""
    assert is_public_https_link(case["url"]) is case["register"]
    assert case["page"] or not case["register"], "the API must never accept what the page drops"
    record = synthetic_record(licence_url=case["url"])
    assert record.is_activatable() is case["register"]
    assert any(p.startswith("licence_url must") for p in record.problems()) is not case["register"]


def test_a_lookalike_letter_or_a_trailing_newline_is_not_a_public_link() -> None:
    assert not is_public_https_link("https://\u212aelvin.example.test/")  # KELVIN SIGN
    assert not is_public_https_link("https://example.test/licence\n")
    assert not is_public_https_link(None)
    assert not is_public_https_link("https://example.test/" + "a" * 1000)


#: N-3: slips that state nothing, as a notice or as the id of a decision.
NOTHING_SAID = [
    "", "   ", "-", "\u200b", "\u00a0\n", "\u3164\u3164\u3164\u3164", "x", "n/a", "N.A.", "TODO",
    "todo: ask counsel", "TBC", "TBD - 2026", "xxx", "None", "Not applicable", "not required",
    "(placeholder)", "TODO add the notice", "[TBC]", "fixme", "tba.", "na",
]


@pytest.mark.parametrize("notice", NOTHING_SAID)
def test_an_approved_source_without_a_notice_is_refused_with_the_reason(notice) -> None:
    # With and without a link: a link alone says nothing about which notice is owed.
    for licence_url in (None, LICENCE):
        record = synthetic_record(attribution=notice, licence_url=licence_url)
        assert record.is_activatable() is False
        assert gate(_settings(**LIVE), [target(record)], market=record.markets[0]) == []
        [problem] = registry_problems((record,))
        assert problem.startswith(f"{KEY}: attribution is blank")
        assert "notice_not_required" in problem  # the way out is named too


def test_no_notice_needed_is_an_explicit_named_decision() -> None:
    record = synthetic_record(attribution="", licence_url=None, notice_not_required="DEC-TEST-9")
    assert record.problems() == [] and record.is_activatable()
    assert record.terms_record()["notice_not_required"] == "DEC-TEST-9"
    assert gate(_settings(**LIVE), [target(record)], market=record.markets[0])

    [both] = synthetic_record(notice_not_required="DEC-TEST-9").problems()
    assert "contradict" in both


@pytest.mark.parametrize("decision", [*NOTHING_SAID, "not needed", "yes", "7", "TODO 12"])
def test_a_decision_without_an_id_is_refused(decision) -> None:
    record = synthetic_record(attribution="", notice_not_required=decision)
    assert record.is_activatable() is False
    [unnamed] = record.problems()
    assert unnamed.startswith("notice_not_required must name the decision")


def test_the_placeholder_rule_refuses_no_plausible_notice_or_decision_id() -> None:
    """The rule is for slips only: nothing that could be meant as a notice or an id."""
    for notice in (
        "\u00a9 Examplia", "ABC", "Data: Examplia 2026", "None of this text may be changed.",
        "Licence pending renewal, Examplia Ltd", "\u51fa\u5178\uff1a\u4f8b\u65b0\u805e",
        "Todo el contenido, CC BY 4.0", "Todo o conte\u00fado deste site", "TBC News, CC BY 4.0",
        "\u00a9 AP", "\u00a9 \u65b0\u534e", "Xxxample Press",
    ):
        assert synthetic_record(attribution=notice).is_activatable(), notice
    for decision in ("DEC-0001", "D-9", "#1234", "P6-D03", "LEGAL-12: no notice required"):
        record = synthetic_record(attribution="", notice_not_required=decision)
        assert record.is_activatable(), decision


def test_the_terms_link_is_any_https_url() -> None:
    """N-4: no page renders ``tos_url``, so it does not follow the licence link's rule."""
    for tos_url in (
        "https://example.test:443/terms", "https://example.test:8443/terms",
        "https://xn--bcher-kva.example.test/terms", "https://a_b.example.test/terms",
        "https://example.test/conditions-g\u00e9n\u00e9rales",
    ):
        assert synthetic_record(tos_url=tos_url).is_activatable(), tos_url
        assert not synthetic_record(licence_url=tos_url).is_activatable(), tos_url
    for tos_url in ("http://example.test/terms", "example.test/terms", "", "https://[bad"):
        [problem] = synthetic_record(tos_url=tos_url).problems()
        assert problem == "tos_url must be an https URL"


def test_a_record_awaiting_approval_may_still_lack_its_notice() -> None:
    pending = synthetic_record(attribution="", legal_status=LegalStatus.PENDING, enabled=False)
    assert pending.problems() == []
    assert any(p.startswith("attribution is blank") for p in pending.activation_problems())
    # ... but not a link that could never be shown, and not once it is approved or enabled.
    assert replace(pending, licence_url="https://").problems()
    assert replace(pending, legal_status=LegalStatus.APPROVED).problems()
    assert replace(pending, enabled=True).problems()


def test_activation_problems_names_every_reason_and_is_empty_only_when_activatable() -> None:
    assert synthetic_record().activation_problems() == []
    record = synthetic_record(
        enabled=False, legal_status=LegalStatus.REJECTED, approval_reference=None,
        approved_on=None, markets=(), attribution="", licence_url="https://",
    )
    reasons = record.activation_problems()
    assert len(reasons) == len(set(reasons)) == 7
    for word in ("enabled", "legal_status", "approval_reference", "approved_on", "markets",
                 "attribution", "licence_url"):
        assert any(r.startswith(word) for r in reasons), word


@pytest.mark.parametrize("field", ["feed_url", "tos_url", "licence_url"])
def test_a_url_that_does_not_parse_is_reported_not_raised(field) -> None:
    record = synthetic_record(**{field: "https://[bad"})
    assert any(p.startswith(f"{field} must be an") for p in record.problems())
    assert record.is_activatable() is False


def test_one_unparseable_item_link_loses_the_link_not_the_feed() -> None:
    assert safe_entry_url("https://[bad") is None


def test_capture_says_why_it_refuses_a_source(tmp_path) -> None:
    for record, takedowns, reason in (
        (synthetic_record(attribution=""), (), "attribution is blank"),
        (synthetic_record(), (KEY,), "taken down"),
    ):
        with pytest.raises(CorpusError, match=reason):
            capture_source(
                KEY, tmp_path, takedowns=frozenset(takedowns), settings=_settings(**LIVE),
                sources=(record,),
            )


# --------------------------------------------------------------------------- #
# A-1: which notice is served (no database)
# --------------------------------------------------------------------------- #
STORED = {
    "source_type": "rss_news", "source_url": "https://gazette.example.test/a", "excerpt": "Text.",
    "source_key": KEY, "delivery": "live",
    "publisher": "Old name", "attribution": "Old notice.", "licence_url": "https://old.example.test/",
}


def _register(monkeypatch, *records: SourceRecord) -> None:
    monkeypatch.setattr(takedown_mod, "APPROVED_SOURCES", records)


def test_the_registers_notice_replaces_the_stored_one_and_nothing_else(monkeypatch) -> None:
    _register(monkeypatch, synthetic_record())
    fixture = {"source_type": "reddit", "source_url": None, "excerpt": "Other."}
    evidence = [STORED, fixture]
    before = copy.deepcopy(evidence)
    served = with_current_notices(evidence)
    assert served == [
        {**STORED, "publisher": "Examplia Gazette Ltd (synthetic)", "attribution": NOTICE,
         "licence_url": LICENCE},
        fixture,
    ]
    assert evidence == before  # the caller's (possibly ORM-owned) entries are untouched


def test_a_corrected_notice_is_never_paired_with_the_old_link(monkeypatch) -> None:
    _register(monkeypatch, synthetic_record(attribution=NEW_NOTICE, licence_url=None))
    [entry] = with_current_notices([STORED])
    assert entry["attribution"] == NEW_NOTICE and entry["licence_url"] is None


def test_a_decision_that_no_notice_is_needed_also_reaches_stored_entries(monkeypatch) -> None:
    _register(
        monkeypatch,
        synthetic_record(attribution="", licence_url=None, notice_not_required="DEC-TEST-9"),
    )
    [entry] = with_current_notices([STORED])
    assert entry["attribution"] is None and entry["licence_url"] is None


def test_the_stored_notice_stands_when_the_register_settles_none(monkeypatch) -> None:
    for records in (
        (),  # the source left the register
        (synthetic_record(source_key="another"),),
        (synthetic_record(attribution=""),),  # a blank is not a correction
        (synthetic_record(licence_url="https://"),),
    ):
        _register(monkeypatch, *records)
        assert with_current_notices([STORED]) == [STORED]
        [bare] = with_current_notices([{"source_key": KEY}])
        assert bare == {
            "source_key": KEY, "publisher": None, "attribution": None, "licence_url": None
        }


def test_wording_is_served_only_while_its_approval_stands(monkeypatch) -> None:
    """N-2: a draft in a record set back to ``pending`` never replaces the notice in force."""
    for overrides in (
        {"legal_status": LegalStatus.PENDING},
        {"legal_status": LegalStatus.REJECTED},
        {"approval_reference": None},
        {"approved_on": None},
    ):
        for enabled in (True, False):
            draft = synthetic_record(attribution="Draft wording.", enabled=enabled, **overrides)
            _register(monkeypatch, draft)
            assert with_current_notices([STORED]) == [STORED], overrides
    # Stopping a source withdraws no approval: its items keep the register's notice.
    _register(monkeypatch, synthetic_record(enabled=False))
    [entry] = with_current_notices([STORED])
    assert entry["attribution"] == NOTICE


def test_evidence_without_a_live_entry_never_reads_the_register(monkeypatch) -> None:
    def _boom():
        raise AssertionError("the register was read")

    monkeypatch.setattr("app.connectors.notices.known_sources", _boom)
    for evidence in ([], [{"excerpt": "x"}], [{"source_key": None}], ["text"], None, {"a": 1}):
        assert with_current_notices(evidence) == evidence


# --------------------------------------------------------------------------- #
# A-1, A-3, A-4 through the pipeline, the HTTP API and the organization export
# --------------------------------------------------------------------------- #
@dataclass
class Register:
    """The replay register's notice and link, editable as a reviewed change would edit them."""

    attribution: str = NOTICE
    licence_url: str | None = LICENCE
    legal_status: LegalStatus = LegalStatus.APPROVED
    empty: bool = False


@pytest.fixture
def register(monkeypatch) -> Register:
    state = Register()
    original = replay_mod.replay_targets

    def _targets(*args, **kwargs):
        if state.empty:
            return []
        return [
            replace(
                t,
                source=replace(
                    t.source, attribution=state.attribution, licence_url=state.licence_url,
                    legal_status=state.legal_status,
                ),
            )
            for t in original(*args, **kwargs)
        ]

    # The connector and the register's readers both look the function up when they call it.
    monkeypatch.setattr(replay_mod, "replay_targets", _targets)
    return state


@pytest.fixture
def world(register, tmp_path) -> Iterator[World]:
    # Every request here counts against the process's one rate limit. Clearing it on both sides
    # keeps these tests and the modules run next to them from spending each other's share.
    active_rate_limiter()._hits.clear()
    try:
        with _world(tmp_path) as w:
            yield w
    finally:
        active_rate_limiter()._hits.clear()


def _live_details(w: World) -> dict[str, dict]:
    rows = w.get(f"/workspaces/{w.ws}/opportunities")
    details = [w.get(f"/workspaces/{w.ws}/opportunities/{r['id']}") for r in rows]
    return {
        d["id"]: d for d in details if any("source_key" in e for e in d["observed_evidence"])
    }


def _page_notices(w: World) -> set[tuple]:
    entries = [
        e for d in _live_details(w).values() for e in d["observed_evidence"] if "source_key" in e
    ]
    assert entries
    return {(e["attribution"], e["licence_url"]) for e in entries}


def _rows(w: World, table: str) -> list[dict]:
    with w.factory() as db:
        return export_mod.export_organization_page(
            db, organization_id=seed_mod.sid("org"), table=table, cursor=None, limit=500
        )["rows"]


def _exported_notices(rows: list[dict]) -> set[tuple]:
    entries = [e for r in rows for e in r["observed_evidence"] if "source_key" in e]
    assert entries
    return {(e["attribution"], e["licence_url"]) for e in entries}


def _stored_notices(w: World) -> set[tuple]:
    with w.factory() as s:
        entries = [
            e for o in s.scalars(select(Opportunity)) for e in o.observed_evidence
            if "source_key" in e
        ]
    return {(e["attribution"], e["licence_url"]) for e in entries}


def _analysed(w: World) -> tuple[set[tuple], list[dict]]:
    """The notices on the exported intelligence records of live text, and the other records."""
    with w.factory() as s:
        live = set(
            s.scalars(select(NormalizedSignal.id).where(NormalizedSignal.source_key.is_not(None)))
        )
    rows = _rows(w, "signal_intelligence_records")
    quoted = [r for r in rows if r["normalized_signal_id"] in live]
    assert quoted and all(r["facts"]["excerpt"] and r["source"]["publisher"] for r in quoted)
    return (
        {(r["source"]["attribution"], r["source"]["licence_url"]) for r in quoted},
        [r for r in rows if r["normalized_signal_id"] not in live],
    )


def _analyse_a_live_signal(w: World, **overrides) -> str:
    """Give one opportunity built from a live source a persisted analysis to show.

    No replayed item scores high enough to get one, so the panel's path is seeded."""
    with w.factory() as s:
        opp = next(
            o for o in s.scalars(select(Opportunity).order_by(Opportunity.id))
            if any(e.get("source_key") == TAKEN for e in o.observed_evidence)
        )
        signal = s.scalar(
            select(NormalizedSignal).where(
                NormalizedSignal.cluster_id == opp.cluster_id, NormalizedSignal.source_key == TAKEN
            )
        )
        s.add(
            SignalIntelligenceRecord(
                **{
                    "organization_id": opp.organization_id, "workspace_id": opp.workspace_id,
                    "scout_request_id": opp.scout_request_id,
                    "normalized_signal_id": signal.id, "opportunity_id": opp.id,
                    "analysis_version": "t", "scoring_version": "t", "fingerprint": "fp-notice",
                    "enricher": "deterministic", "accepted": True, "classification": "emerging",
                    "cluster_key": "general", "score_total": 100, "evidence_count": 1,
                    "is_simulated": True,
                    "facts": {"source_type": "rss_news", "excerpt": signal.excerpt},
                    "inference": {}, "relevance": {}, "score_components": {}, "provenance": {},
                    **overrides,
                }
            )
        )
        s.commit()
        return opp.id


def test_a_corrected_notice_reaches_every_opportunity_that_already_exists(world, register):
    w = world
    opp_id = _analyse_a_live_signal(w)
    panel = f"/workspaces/{w.ws}/opportunities/{opp_id}/intelligence"
    old, new = (NOTICE, LICENCE), (NEW_NOTICE, NEW_LICENCE)
    cards = set(_live_details(w))
    assert _page_notices(w) == _exported_notices(_rows(w, "opportunities")) == {old}
    source = w.get(panel)["intelligence"]["source"]
    assert (source["attribution"], source["licence_url"]) == old and source["publisher"]
    assert _analysed(w)[0] == {old}

    register.attribution, register.licence_url = new
    # The same scout finds the same items again: the old cards are kept, with their old copy.
    with w.factory() as s:
        req = s.scalar(select(ScoutRequest).where(ScoutRequest.resolved_market == REPLAY_MARKET))
        _run(s, req.id)
        s.commit()
    assert set(_live_details(w)) == cards
    assert _stored_notices(w) == {old}

    assert _page_notices(w) == _exported_notices(_rows(w, "opportunities")) == {new}
    with w.factory() as db:
        index = export_mod.export_organization(db, organization_id=seed_mod.sid("org"))
    assert _exported_notices(index["tables"]["opportunities"]["rows"]) == {new}
    # N-1: the exported analyses quote the same text; simulated text names no source.
    notices, simulated = _analysed(w)
    assert notices == {new}
    assert simulated and all(r["source"] is None for r in simulated)
    source = w.get(panel)["intelligence"]["source"]
    assert (source["attribution"], source["licence_url"]) == new
    assert _stored_notices(w) == {old}  # serving rewrote nothing

    # N-2: the record goes back to counsel with a draft in it. Nothing served shows the draft,
    # only what each item was stored with: the first notice on the old cards, the corrected one
    # on signals the second run collected.
    register.attribution, register.legal_status = "Draft wording.", LegalStatus.PENDING
    assert _page_notices(w) == _exported_notices(_rows(w, "opportunities")) == {old}
    assert _analysed(w)[0] <= {old, new}
    source = w.get(panel)["intelligence"]["source"]
    assert (source["attribution"], source["licence_url"]) in {old, new}


def test_the_notice_and_link_are_followed_from_the_register_to_the_operator_list(world):
    """A-4: a non-empty link on every hop, and the operator list asserted over HTTP."""
    listing = world.get("/internal/system/data-sources")["sources"]
    assert listing
    for source in listing:
        assert (source["attribution"], source["licence_url"]) == (NOTICE, LICENCE)
        assert source["notice_not_required"] is None
        assert source["activatable"] is True and source["activation_problems"] == []
    for table, column in (
        ("raw_signals", "raw_metadata"), ("normalized_signals", "ingest_metadata")
    ):
        provenance = [r[column]["provenance"] for r in _rows(world, table) if r["source_key"]]
        assert provenance
        assert {(p["attribution"], p["licence_url"]) for p in provenance} == {(NOTICE, LICENCE)}
    assert _stored_notices(world) == {(NOTICE, LICENCE)}


def test_the_operator_list_says_why_a_source_cannot_run(world, register):
    register.attribution, register.licence_url = "", "https://"
    for source in world.get("/internal/system/data-sources")["sources"]:
        assert source["activatable"] is False
        assert [p.split(" ")[0] for p in source["activation_problems"]] == [
            "attribution", "licence_url",
        ]


def test_a_source_taken_down_or_gone_from_the_register_breaks_no_page(world, register):
    w = world
    opp_id = _analyse_a_live_signal(w)
    panel = f"/workspaces/{w.ws}/opportunities/{opp_id}/intelligence"

    register.empty = True  # the record was deleted: what was stored with the item stands
    assert w.get("/internal/system/data-sources")["sources"] == []
    assert _page_notices(w) == _exported_notices(_rows(w, "opportunities")) == {(NOTICE, LICENCE)}
    assert w.get(panel)["intelligence"]["source"]["attribution"] == NOTICE

    r = w.client.post(
        f"{API}/internal/system/data-sources/{TAKEN}/takedown",
        headers=w.auth,
        json={"reason": "Synthetic request"},
    )
    assert r.status_code == 200 and r.json()["verified"] is True
    register.empty = False  # taken down, its record still in the register
    for detail in _live_details(w).values():
        assert TAKEN not in {e.get("source_key") for e in detail["observed_evidence"]}
    assert TAKEN not in json.dumps(_rows(w, "opportunities"))


def test_an_analysis_of_simulated_text_names_no_source(world):
    """Fixture items have no source: the payload says so instead of inventing one."""
    w = world
    with w.factory() as s:
        fixture = s.scalar(
            select(SignalIntelligenceRecord)
            .join(
                NormalizedSignal,
                NormalizedSignal.id == SignalIntelligenceRecord.normalized_signal_id,
            )
            .where(
                SignalIntelligenceRecord.opportunity_id.is_not(None),
                SignalIntelligenceRecord.accepted.is_(True),
                NormalizedSignal.source_key.is_(None),
            )
        )
    intel = w.get(f"/workspaces/{w.ws}/opportunities/{fixture.opportunity_id}/intelligence")
    assert intel["intelligence"]["source"] is None


@pytest.mark.parametrize("of", ["another organization", "another workspace"])
def test_neither_panel_nor_export_reads_another_tenants_signal(world, of):
    """The register is global, the signal that names the source is not: a record pointing at
    another tenant's signal (which nothing should write) yields no source. The panel is the
    workspace's, the export the organization's."""
    w = world
    with w.factory() as s:
        org = s.get(Organization, s.get(Workspace, w.ws).organization_id)
        if of == "another organization":
            org = Organization(name="Other", slug="other-notice")
            s.add(org)
            s.flush()
        other = Workspace(organization_id=org.id, name="Other", slug="other-notice")
        s.add(other)
        s.flush()
        mine = s.scalar(select(NormalizedSignal).where(NormalizedSignal.source_key == TAKEN))
        raw = RawSignal(
            organization_id=org.id, workspace_id=other.id,
            scout_request_id=mine.scout_request_id, source_type="rss_news", content="x",
            source_key=TAKEN, raw_metadata={},
        )
        s.add(raw)
        s.flush()
        foreign = NormalizedSignal(
            organization_id=org.id, workspace_id=other.id,
            scout_request_id=mine.scout_request_id, raw_signal_id=raw.id, source_type="rss_news",
            excerpt="x", content_hash="foreign", source_key=TAKEN,
            ingest_metadata={"provenance": {"attribution": "Foreign notice"}},
        )
        s.add(foreign)
        s.commit()
        foreign_id = foreign.id
    opp_id = _analyse_a_live_signal(w, normalized_signal_id=foreign_id)
    with w.factory() as s:
        payload = get_opportunity_intelligence(s, workspace_id=w.ws, opportunity_id=opp_id)
    assert payload is not None and payload.source is None
    [row] = [
        r for r in _rows(w, "signal_intelligence_records")
        if r["normalized_signal_id"] == foreign_id
    ]
    assert (row["source"] is None) is (of == "another organization")
