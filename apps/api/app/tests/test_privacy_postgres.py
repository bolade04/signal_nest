"""P6-PRIV-1 on PostgreSQL: deletion, verification and purge against the production dialect.

The SQLite modules prove the contracts; this module proves the parts that depend on the
dialect, each in a PostgreSQL database of its own (``TEST_POSTGRES_URL``; unset FAILS in CI and
skips elsewhere):

* the foreign-key walk and the ``SELECT … FOR UPDATE`` locks of account and organization
  deletion run, the receipts' reference checks are clear, and the full verification of the
  account is ``verified``;
* the verifier's case-insensitive text search over ``json`` columns (``lower(CAST(… AS
  TEXT)) LIKE … ESCAPE``) finds a planted copy — the positive control — and the SQL ``NULL``
  written into an anonymised audit record's ``json`` columns reads as cleared;
* the retention purge deletes past-cut-off rows through both paths (sweep batch, durable job).
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import insert, update

from app.audit.models import AuditLog
from app.core.config import Settings, get_settings
from app.jobs.models import Job
from app.jobs.store import DurableJobStore
from app.jobs.worker import JobRunner
from app.opportunities.models import Opportunity
from app.organizations.models import User
from app.privacy import retention
from app.privacy.erasure import delete_account
from app.privacy.inventory import RetentionClass
from app.privacy.verification import verify_organization_erased, verify_subject_erased
from app.signals.models import NormalizedSignal, RawSignal
from app.tests._auth2_support import require_postgres
from app.tests._privacy_support import (
    ALICE,
    API,
    CAROL,
    EMAIL,
    NAME,
    ORG_A,
    ORG_B,
    PASSWORD,
    WORKSPACES,
    PrivacyEnv,
    belongs_to,
    privacy_world,
)


@pytest.fixture
def env() -> Iterator[PrivacyEnv]:
    require_postgres()
    with privacy_world(None) as e:
        yield e


def test_account_deletion_on_postgres(env: PrivacyEnv):
    b_rows = env.snapshot(belongs_to(ORG_B))
    headers = env.auth(CAROL)
    with env.session() as s:
        assert not verify_subject_erased(s, user_id=CAROL, email=EMAIL[CAROL]).verified
    r = env.client.post(
        f"{API}/account/delete", headers=headers,
        json={"current_password": PASSWORD, "confirmation": "DELETE"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["verification"]["references_cleared"] is True
    assert r.json()["counts"]["anonymised"] == {"audit_logs": 5}
    with env.session() as s:
        assert verify_subject_erased(s, user_id=CAROL, email=EMAIL[CAROL]).verified
    # B's only change: its invitation addressed to CAROL (other letter case) is gone and its
    # audit record of that invitation is anonymised.
    after = env.snapshot(belongs_to(ORG_B))
    changed = {name for name in b_rows if b_rows[name] != after[name]}
    assert changed == {"organization_invitations", "audit_logs"}


def test_organization_deletion_on_postgres(env: PrivacyEnv):
    r = env.client.post(
        f"{API}/organizations/{ORG_A}/delete", headers=env.auth(ALICE),
        json={"current_password": PASSWORD, "confirm_organization_name": NAME[ORG_A]},
    )
    assert r.status_code == 200, r.text
    report = r.json()["verification"]
    assert report["references_cleared"] is True
    assert report["retained_anonymised"] == [
        {"table": "audit_logs", "column": "organization_id", "rows": 6}
    ]
    remaining = env.snapshot(belongs_to(ORG_A))
    assert {name for name, rows in remaining.items() if rows} == {"audit_logs"}
    with env.session() as s:  # the full verification, content scan included, on PostgreSQL
        assert verify_organization_erased(
            s, organization_id=ORG_A, workspace_ids=WORKSPACES[ORG_A]
        ).verified


def test_the_verifier_searches_json_case_insensitively_on_postgres(env: PrivacyEnv):
    with env.session() as s:
        delete_account(s, user=s.get(User, CAROL), current_password=PASSWORD)
        s.commit()
    with env.engine.begin() as conn:
        conn.execute(
            update(Job.__table__).where(Job.id == "b1-job")
            .values(result_summary={"note": f"for {EMAIL[CAROL].upper()}"})
        )
    with env.session() as s:
        report = verify_subject_erased(s, user_id=CAROL, email=EMAIL[CAROL])
    assert not report.verified
    assert [(f.table, f.column) for f in report.content_findings] == [("jobs", "result_summary")]


def test_retention_purge_on_postgres(env: PrivacyEnv, monkeypatch):
    settings = get_settings()
    for data_class in RetentionClass:
        monkeypatch.setattr(settings, data_class.setting_name, None)
    monkeypatch.setattr(settings, RetentionClass.AUDIT_LOGS.setting_name, 30)
    monkeypatch.setattr(settings, RetentionClass.OPPORTUNITIES.setting_name, 30)
    old = datetime.now(UTC) - timedelta(days=90)
    with env.engine.begin() as conn:
        conn.execute(
            insert(AuditLog.__table__).values(
                id="old-audit", organization_id=ORG_B, action="x", context={},
                created_at=old, updated_at=old,
            )
        )
    outcomes = {
        o.data_class: o
        for o in retention.sweep(
            env.session, classes=(RetentionClass.AUDIT_LOGS, RetentionClass.OPPORTUNITIES)
        )
    }
    assert outcomes["audit_logs"].deleted == {"audit_logs": 1}
    assert outcomes["opportunities"].jobs_enqueued == 4
    runner = JobRunner(
        settings=Settings(_env_file=None), session_factory=env.session,
        store=DurableJobStore(), clock=lambda: datetime.now(UTC),
    )
    ran = 0
    while runner.poll_once(worker_id="w-prv-pg"):
        ran += 1
        assert ran <= 10
    assert ran == 4
    assert env.count(Opportunity) == 0


def test_source_text_expiry_on_postgres(env: PrivacyEnv, monkeypatch):
    """C-RET-1 on the production dialect: the rule reads and rewrites ``json`` columns.

    ``app/tests/test_retention_source_text_expiry.py`` fixes the contract on SQLite. What
    depends on the dialect is here: whether the three equality predicates
    (``source_type``/``source_url``/``excerpt``) select the same signal, and whether the list
    written back into ``opportunities.observed_evidence`` — and the rewritten ``claims_warnings``
    and ``risk_note`` — read back as the same values through psycopg's ``json`` adapter. The
    expired member's text must be gone and the live member's kept, with the card's own class
    still 275 days from its cut-off.
    """
    settings = get_settings()
    for data_class in RetentionClass:
        monkeypatch.setattr(settings, data_class.setting_name, None)
    monkeypatch.setattr(settings, RetentionClass.SIGNAL_EVIDENCE.setting_name, 90)
    monkeypatch.setattr(settings, RetentionClass.OPPORTUNITIES.setting_name, 365)
    now = datetime.now(UTC)
    expired_at, live_at = now - timedelta(days=100), now - timedelta(days=5)
    expired_text, live_text = "pg-expired-source-text", "pg-live-source-text"
    warnings = ["Detected health claim: 'cure'", "Contains a blocked claim: 'tonic'"]

    def entry(tag: str, text: str) -> dict:
        """One ``observed_evidence`` entry in the shape ``pipeline._evidence`` writes."""
        return {
            "source_type": "rss", "source_url": f"https://feed.example/{tag}", "excerpt": text,
        }

    with env.session() as s:
        for tag, at, text in (("pg1", expired_at, expired_text), ("pg2", live_at, live_text)):
            s.add(
                RawSignal(
                    id=f"{tag}-raw", organization_id=ORG_A, workspace_id=WORKSPACES[ORG_A][0],
                    scout_request_id="a1-scout", source_type="rss",
                    source_url=f"https://feed.example/{tag}", content=text, created_at=at,
                )
            )
            s.flush()
            s.add(
                NormalizedSignal(
                    id=f"{tag}-norm", organization_id=ORG_A, workspace_id=WORKSPACES[ORG_A][0],
                    scout_request_id="a1-scout", raw_signal_id=f"{tag}-raw", source_type="rss",
                    source_url=f"https://feed.example/{tag}", excerpt=text,
                    content_hash=tag.ljust(64, "0"), created_at=at,
                )
            )
        s.add(
            Opportunity(
                id="pg-card", organization_id=ORG_A, workspace_id=WORKSPACES[ORG_A][0],
                brand_id="a1-brand", scout_request_id="a1-scout", title="Card",
                classification="demand_signal", decision="act_now", created_at=expired_at,
                observed_evidence=[entry("pg1", expired_text), entry("pg2", live_text)],
                claims_warnings=list(warnings), risk_note="; ".join(warnings),
            )
        )
        s.commit()

    with env.session() as s:
        batch = retention.purge_batch(
            s, RetentionClass.SIGNAL_EVIDENCE, retention.cutoff_for(now, 90),
            batch_size=500, workspace_id=WORKSPACES[ORG_A][0],
        )
        s.commit()

    row = env.rows(Opportunity, Opportunity.id == "pg-card")[0]
    assert row["observed_evidence"] == [entry("pg2", live_text)]
    assert row["claims_warnings"] == ["Contains a blocked claim: 'tonic'"]
    assert row["risk_note"] == "Contains a blocked claim: 'tonic'"
    assert batch.source_text.as_dict() == {
        "cards_redacted": 1, "cards_deleted": 0, "cards_blocked": 0,
        "entries_dropped": 1, "warnings_dropped": 1,
    }
