"""The K2 pre-check reader document (`gen_readonly_verifier_policy.py --emit k2-pre-reader`).

Repository delivery only: nothing here creates a permission set, provisions, or calls AWS.

One named person, independent of the key-apply holder, compares the one staging distribution and
reads three settings of the application bucket before and after one apply. The document was
rendered and reviewed outside the repository first; `k2_pre_reader_policy()` must emit exactly that
document, and it is measured against its OWN authored ceiling,
tests/fixtures/k2-pre-reader-ceiling.json, not against the verifiers' ceiling. That file's _purpose
says who wrote it and when: not independently of the mode, which is why this file does not call it
independent.

What this file proves:

  * the generator emits the reviewed document: its canonical hash at the synthetic tier is pinned,
    and its statements, actions and resources equal an expectation AUTHORED HERE;
  * the reader's ceiling permits exactly the six actions and a wildcard resource for one of them,
    and every one of its keys decides something: a seventh action, an explicitly forbidden action,
    a risky category, a service wildcard, an Allow without its expiry, each of the five scoped
    reads on "*", and either unsafe setting are all refused;
  * the generator consumes THAT ceiling, and not the verifiers';
  * the verifiers' ceiling was not widened: it still refuses each of the five reads in each of the
    two verifier documents, and those two documents are byte-for-byte what they were;
  * for this document the issuance is required and never defaulted (policy discovery, which
    renders the reviewed active pair as a whole, is the one caller that may omit it), and both
    instants must be the 20-character form.
"""
from __future__ import annotations

import copy
import datetime
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import action_classifier as ac  # noqa: E402
import expiry_authorization as ea  # noqa: E402
import gen_readonly_verifier_policy as rv  # noqa: E402
import iam_eval  # noqa: E402
import signalnest_identity as identity  # noqa: E402
import verifier_ceiling as vc  # noqa: E402

READER_CEILING_PATH = REPO_ROOT / "tests" / "fixtures" / "k2-pre-reader-ceiling.json"
VERIFIER_CEILING_PATH = REPO_ROOT / "tests" / "fixtures" / "readonly-verifier-ceiling.json"
GENERATOR = REPO_ROOT / "scripts" / "gen_readonly_verifier_policy.py"

# The window of the reviewed render. Not the active pair: this document has no default issuance.
ISSUANCE = "2026-12-01T08:00:00Z"
EXPIRY = "2026-12-01T20:00:00Z"
# Canonical sha256 at the synthetic tier, for the window above: the reviewed render, and the two
# verifier documents as measured on main d2637bdd before this document was added beside them.
REVIEWED_CANONICAL_SHA256 = "867b78abecd2d0dd121097a7ce55639140203efc6137f4f9f975b19cb5cc0a91"
ROLE_BOOTSTRAP_CANONICAL_SHA256 = "0b1c9f005597b3f5df435ec7bffbe0ad6a64369c7456127ed0c479d4346066be"
D9_READBACK_CANONICAL_SHA256 = "1f585a972ef667e4e71336ef52e6d46f14df6fbdae1bca524de6f0cf9945fe0e"

# --- THE EXPECTATION, AUTHORED HERE -----------------------------------------------------------
# Written from what the reader is FOR. Nothing below is read from the generator. The partition is
# spelled `aws` here on purpose, where the generator reads identity.PARTITION: an expectation that
# borrowed the generator's constant would not be an independent expectation. In a non-`aws`
# partition this test fails while the document is right — a false alarm, not a missed defect
# (review r15, A-11).
DISTRIBUTION = f"arn:aws:cloudfront::{identity.ACCOUNT}:distribution/{identity.CLOUDFRONT_DISTRIBUTION_ID}"
APP_BUCKET = f"arn:aws:s3:::{identity.APP_BUCKET_NAME}"
DISTRIBUTION_READS = ["cloudfront:GetDistribution", "cloudfront:ListTagsForResource"]
BUCKET_READS = ["s3:GetBucketObjectLockConfiguration", "s3:GetBucketPolicy", "s3:GetBucketVersioning"]
FIVE_SCOPED_READS = DISTRIBUTION_READS + BUCKET_READS
SIX_ACTIONS = sorted(FIVE_SCOPED_READS + ["sts:GetCallerIdentity"])
ALLOW_SID_OF = {**{a: "K2PreReaderSpaDistributionExact" for a in DISTRIBUTION_READS},
                **{a: "K2PreReaderAppBucketConfigurationExact" for a in BUCKET_READS}}
EXPECTED_STATEMENTS = [                 # Sid, Effect, actions key, actions, resource key, resource
    ("K2PreReaderCallerIdentity", "Allow", "Action", ["sts:GetCallerIdentity"], "Resource", "*"),
    ("K2PreReaderSpaDistributionExact", "Allow", "Action", DISTRIBUTION_READS, "Resource", DISTRIBUTION),
    ("K2PreReaderAppBucketConfigurationExact", "Allow", "Action", BUCKET_READS, "Resource", APP_BUCKET),
    ("K2PreReaderDenyDistributionReadsElsewhere", "Deny", "Action", DISTRIBUTION_READS, "NotResource",
     DISTRIBUTION),
    ("K2PreReaderDenyBucketReadsElsewhere", "Deny", "Action", BUCKET_READS, "NotResource", APP_BUCKET),
    ("K2PreReaderDenyEverythingElse", "Deny", "NotAction", SIX_ACTIONS, "Resource", "*"),
]
NOT_IN_CEILING = ("{sid}: {action} is not in the authored ceiling's permitted set. The ceiling is an "
                  "allowlist; absence is refusal.")


def policy() -> dict:
    return rv.k2_pre_reader_policy(EXPIRY, issuance=ISSUANCE)


def _by_sid(doc: dict) -> dict:
    return {s["Sid"]: s for s in doc["Statement"]}


def _reader_findings(doc: dict) -> list:
    return vc.check(doc, ceiling_path=READER_CEILING_PATH)["findings"]


# =====================================================================================
# The generator emits the reviewed document
# =====================================================================================


def test_the_document_is_the_reviewed_render():
    doc = policy()
    assert rv.policy_hash(doc) == REVIEWED_CANONICAL_SHA256
    assert iam_eval.validate_policy(doc) == []
    assert len(doc["Statement"]) == len(EXPECTED_STATEMENTS)
    for statement, (sid, effect, actions_key, actions, resource_key, resource) in zip(
            doc["Statement"], EXPECTED_STATEMENTS):
        expected = {"Sid": sid, "Effect": effect, actions_key: actions, resource_key: resource}
        if effect == "Allow":       # reads start and expire; a Deny that expires is not a Deny
            expected["Condition"] = {"DateGreaterThan": {"aws:CurrentTime": ISSUANCE},
                                     "DateLessThan": {"aws:CurrentTime": EXPIRY}}
        assert statement == expected, sid


def test_the_proposed_permission_set_name_can_be_created():
    name = rv.K2_PRE_READER_PERMISSION_SET_NAME
    assert name == "SignalNestK2PreCheckReader"
    assert name not in (rv.PERMISSION_SET_NAME, rv.D9_PERMISSION_SET_NAME)
    assert len(name) <= identity.PERMISSION_SET_NAME_MAX
    assert len(f"AWSReservedSSO_{name}_0123456789abcdef") <= 64   # IAM's role-name cap


# =====================================================================================
# The reader's own ceiling
# =====================================================================================


def test_the_reader_ceiling_permits_exactly_the_six_actions_and_one_star():
    ceiling = json.loads(READER_CEILING_PATH.read_text(encoding="utf-8"))
    assert sorted(ceiling["permitted_actions"]) == SIX_ACTIONS
    assert ceiling["resource_rules"]["actions_that_may_use_star"] == ["sts:GetCallerIdentity"]
    assert ceiling["resource_rules"]["wildcard_service_actions_forbidden"] is True
    assert ceiling["unknown_action_behaviour"] == "FAIL"
    assert ceiling["expiry_required_on_every_allow"] is True
    # The same keys as the verifiers' ceiling, so the one checker reads both the same way.
    assert set(ceiling) == set(json.loads(VERIFIER_CEILING_PATH.read_text(encoding="utf-8")))
    permitted, forbidden = set(ceiling["permitted_categories"]), set(ceiling["forbidden_categories"])
    assert permitted == set(ac.PERMITTED_READ_CATEGORIES)
    assert not permitted & forbidden and permitted | forbidden == set(ac.CATEGORIES)
    assert not set(ceiling["explicitly_forbidden_actions"]) & set(ceiling["permitted_actions"])


def test_the_document_is_inside_the_reader_ceiling_and_fills_it():
    result = vc.check(policy(), ceiling_path=READER_CEILING_PATH)
    assert result["clean"], result["findings"]
    assert result["allowed_actions"] == result["permitted_actions"] == SIX_ACTIONS
    assert "k2-pre-reader-ceiling.json" in result["decisive_source"]


@pytest.mark.parametrize("seventh", ["s3:GetBucketAcl", "cloudfront:GetOriginAccessControl", "iam:GetRole"])
def test_the_reader_ceiling_refuses_a_seventh_action(seventh):
    """Each is a read by exact classification, so only the allowlist stands in its way; and
    iam:GetRole is one the VERIFIERS' ceiling permits, which shows the two ceilings are separate."""
    assert ac.classify(seventh)["is_read_only"]
    doc = policy()
    doc["Statement"][2]["Action"].append(seventh)
    doc["Statement"][-1]["NotAction"].append(seventh)      # keep the generated Deny consistent
    assert _reader_findings(doc) == [
        NOT_IN_CEILING.format(sid="K2PreReaderAppBucketConfigurationExact", action=seventh)]
    with pytest.raises(vc.CeilingViolation, match=seventh):
        vc.require_within_ceiling(doc, ceiling_path=READER_CEILING_PATH)


def test_the_reader_ceiling_refuses_an_explicitly_forbidden_action():
    doc = policy()
    doc["Statement"][2]["Action"].append("s3:GetObject")
    assert any("s3:GetObject is EXPLICITLY FORBIDDEN" in f for f in _reader_findings(doc))


def test_the_reader_ceiling_refuses_a_permitted_action_that_classifies_as_risky(monkeypatch):
    """The category rule alone: a name the ceiling permits is refused once it stops being a read."""
    doc = policy()                  # generated first: the generator's own pre-check would refuse
    real = ac.classify
    monkeypatch.setattr(ac, "classify", lambda name: (
        {**real(name), "categories": [ac.SENSITIVE_DATA_RETURNING], "is_read_only": False}
        if name == "s3:GetBucketPolicy" else real(name)))
    assert any("s3:GetBucketPolicy" in f and "SENSITIVE_DATA_RETURNING" in f for f in _reader_findings(doc))


@pytest.mark.parametrize("wildcard", ["s3:*", "cloudfront:*", "*"])
def test_the_reader_ceiling_refuses_a_wildcard_action(wildcard):
    doc = policy()
    doc["Statement"][1]["Action"].append(wildcard)
    assert any("wildcard action" in f and repr(wildcard) in f for f in _reader_findings(doc))


@pytest.mark.parametrize("sid", [row[0] for row in EXPECTED_STATEMENTS[:3]])
def test_the_reader_ceiling_refuses_an_allow_without_its_expiry(sid):
    doc = policy()
    del _by_sid(doc)[sid]["Condition"]["DateLessThan"]      # the start instant alone is not an expiry
    assert _reader_findings(doc) == [f"{sid}: an Allow carries no expiry condition"]


@pytest.mark.parametrize("action", FIVE_SCOPED_READS)
def test_the_reader_ceiling_refuses_each_of_the_five_reads_on_star(action):
    """sts:GetCallerIdentity is the only action that may use "*": the untouched document is clean."""
    doc = policy()
    _by_sid(doc)[ALLOW_SID_OF[action]]["Resource"] = "*"
    findings = _reader_findings(doc)
    assert any(f.startswith(f"{ALLOW_SID_OF[action]}: {action} is granted on Resource '*'")
               for f in findings), findings


@pytest.mark.parametrize("key,unsafe", [("expiry_required_on_every_allow", False),
                                        ("unknown_action_behaviour", "ALLOW")])
def test_an_unsafe_setting_in_a_named_ceiling_is_refused_on_that_ceiling(tmp_path, key, unsafe):
    """The two fail-closed settings are read from the ceiling that was NAMED, not from the default."""
    ceiling = json.loads(READER_CEILING_PATH.read_text(encoding="utf-8"))
    ceiling[key] = unsafe
    named = tmp_path / "k2-pre-reader-ceiling.json"
    named.write_text(json.dumps(ceiling), encoding="utf-8")
    with pytest.raises(vc.CeilingViolation, match=key):
        vc.check(policy(), ceiling_path=named)
    with pytest.raises(vc.CeilingViolation, match=key):
        vc.require_within_ceiling(policy(), ceiling_path=named)


def _caller_reads_with(action: str):
    """`gen_readonly_verifier_policy.CALLER_READS` plus one action, whatever TYPE it holds now.

    The source defines it as a dict (action -> why). `tests/test_verifier_ceiling.py` saves it as
    `set(rv.CALLER_READS)` and "restores" that set onto the module, so in any pytest session that
    runs that file before this one the module attribute is a set and `monkeypatch.setitem` raises
    AttributeError. (Collection order hides it: "k2_pre" sorts before "verifier_ceiling", so a
    whole-suite run reaches this file first. Naming the two files on one command line in the other
    order does not.) The generator only ever reads the KEYS, so replacing the attribute is faithful
    either way, and monkeypatch puts the original object back afterwards.

    This helper exists only because of that leak, recorded as FU-K2D9-CALLER-READS-LEAK: when the
    existing file is repaired, delete it and use monkeypatch.setitem again. One consequence worth
    knowing: the two tests that call it exercise a dict in one file order and a set in the other.
    The verdict asserted is the same either way, and the generator reads the keys only, so the
    proof holds -- but "the same test" is then not quite measuring the same object.
    """
    current = rv.CALLER_READS
    if isinstance(current, dict):
        return {**current, action: "probe"}
    return set(current) | {action}


def test_the_generator_consumes_the_reader_ceiling_and_not_the_verifiers(monkeypatch):
    """iam:GetRole is a read the verifiers' ceiling PERMITS. Added to this document's caller
    statement it passes the classifier, so the only thing left to refuse it is the reader's ceiling."""
    permitted_by_verifiers = json.loads(VERIFIER_CEILING_PATH.read_text(encoding="utf-8"))["permitted_actions"]
    assert "iam:GetRole" in permitted_by_verifiers and ac.is_read_only("iam:GetRole")
    monkeypatch.setattr(rv, "CALLER_READS", _caller_reads_with("iam:GetRole"))
    with pytest.raises(vc.CeilingViolation,
                       match="iam:GetRole is not in the authored ceiling") as refusal:
        rv.k2_pre_reader_policy(EXPIRY, issuance=ISSUANCE)
    # The message the operator of a future failure actually reads: it NAMES this document, and it
    # does not call this ceiling independently authored, because it is not (see its _purpose).
    assert str(refusal.value).splitlines()[0] == (
        "the generated SignalNestK2PreCheckReader document exceeds the authored ceiling:")


def test_the_generator_refuses_a_non_read_action_and_an_inexact_resource(monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(rv, "CALLER_READS", _caller_reads_with("iam:PassRole"))
        with pytest.raises(ValueError, match="non-read actions: iam:PassRole"):
            rv.k2_pre_reader_policy(EXPIRY, issuance=ISSUANCE)
    monkeypatch.setattr(identity, "APP_BUCKET_ARN", APP_BUCKET + "*")
    with pytest.raises(ValueError, match="one exact bucket ARN"):
        rv.k2_pre_reader_policy(EXPIRY, issuance=ISSUANCE)


# =====================================================================================
# The verifiers' ceiling was not widened, and the two verifier documents are unchanged
# =====================================================================================


def test_the_verifier_ceiling_refuses_the_reader_document():
    ceiling = json.loads(VERIFIER_CEILING_PATH.read_text(encoding="utf-8"))
    assert not set(FIVE_SCOPED_READS) & set(ceiling["permitted_actions"])
    assert not set(FIVE_SCOPED_READS) & set(ceiling["resource_rules"]["actions_that_may_use_star"])
    findings = vc.check(policy())["findings"]              # the reader's document, the DEFAULT ceiling
    assert findings == [NOT_IN_CEILING.format(sid=ALLOW_SID_OF[a], action=a) for a in FIVE_SCOPED_READS]
    with pytest.raises(vc.CeilingViolation):
        vc.require_within_ceiling(policy())


@pytest.mark.parametrize("builder", ["readonly_verifier_policy", "d9_readback_verifier_policy"])
@pytest.mark.parametrize("action", FIVE_SCOPED_READS)
def test_the_verifier_ceiling_still_refuses_each_of_the_five_reads_in_each_verifier_document(builder, action):
    doc = getattr(rv, builder)(EXPIRY, issuance=ISSUANCE)
    assert vc.check(doc)["clean"]
    widened = copy.deepcopy(doc)
    widened["Statement"][0]["Action"].append(action)
    widened["Statement"][-1]["NotAction"].append(action)   # keep the generated Deny consistent
    sid = widened["Statement"][0]["Sid"]
    assert NOT_IN_CEILING.format(sid=sid, action=action) in vc.check(widened)["findings"]
    with pytest.raises(vc.CeilingViolation, match=action):
        vc.require_within_ceiling(widened)


def test_the_two_verifier_documents_are_unchanged_by_this_document():
    """As tests/test_key_apply_policy.py pins the reviewed W0 document: a builder may be added
    beside the two verifier documents, but must not move a byte of either."""
    assert rv.policy_hash(rv.readonly_verifier_policy(EXPIRY, issuance=ISSUANCE)) == ROLE_BOOTSTRAP_CANONICAL_SHA256
    assert rv.policy_hash(rv.d9_readback_verifier_policy(EXPIRY, issuance=ISSUANCE)) == D9_READBACK_CANONICAL_SHA256


# =====================================================================================
# The window: the issuance is required, and both instants are the 20-character form
# =====================================================================================


@pytest.mark.parametrize("instant", ["2026-12-01T08:00:00.000Z", "2026-12-01T08:00Z", "2026-12-01 08:00:00Z",
                                     "20261201T080000Z", "2026-12-01T08:00:00+00:00", "2026-12-01T08:00:00Z\n",
                                     "<ISSUANCE-ISO8601>", ""])
def test_the_generator_refuses_an_instant_that_is_not_the_canonical_form(instant):
    """The first four name an instant the authorization alone reads; the refusal is the generator's."""
    with pytest.raises(ValueError, match="YYYY-MM-DDTHH:MM:SSZ"):
        rv.k2_pre_reader_policy(EXPIRY, issuance=instant)
    with pytest.raises(ValueError, match="YYYY-MM-DDTHH:MM:SSZ"):
        rv.k2_pre_reader_policy(instant, issuance=ISSUANCE)


def test_the_generator_has_no_default_issuance():
    """An expiry is never completed with the active pair's issuance: that would stamp a stale
    start. Not for the render window, and not for an expiry the active issuance could authorize."""
    inside_the_active_pair = (datetime.datetime.strptime(ea.ACTIVE_EXPIRY_UTC, "%Y-%m-%dT%H:%M:%SZ")
                              - datetime.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert ea.authorize(issuance=ea.ACTIVE_ISSUANCE_UTC, expiry=inside_the_active_pair,
                        purpose="readonly_verifier")["authorized"]
    for expiry in (EXPIRY, inside_the_active_pair, None):
        with pytest.raises(ValueError, match="no default issuance"):
            rv.k2_pre_reader_policy(expiry)


def test_the_document_is_discovered_and_validated_by_the_policy_inventory():
    """The one exception, and why it exists: discovery calls every temporary builder with the
    reviewed active pair's expiry alone, and a builder it cannot call is validated by nothing."""
    import policy_inventory

    assert rv.k2_pre_reader_policy(ea.ACTIVE_EXPIRY_UTC) == rv.k2_pre_reader_policy(
        ea.ACTIVE_EXPIRY_UTC, issuance=ea.ACTIVE_ISSUANCE_UTC)
    report = policy_inventory.validate_all()
    row = {r["policy"]: r for r in report["rows"]}.get("gen_readonly_verifier_policy.k2_pre_reader_policy")
    assert row is not None, "the reader document is not discovered: an undiscovered policy is an unvalidated one"
    assert row["result"] == "VALID" and row["temporary"] is True and row["statements"] == 6, row


@pytest.mark.parametrize("expiry", ["2026-12-02T08:00:01Z", "2026-12-01T08:00:00Z", "2026-12-01T08:14:00Z",
                                    "2099-12-31T23:59:59Z"])
def test_the_generator_refuses_an_unauthorized_window(expiry):
    with pytest.raises(ea.ExpiryAuthorizationError):
        rv.k2_pre_reader_policy(expiry, issuance=ISSUANCE)


# =====================================================================================
# The command line
# =====================================================================================


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(GENERATOR), *args], capture_output=True, text=True,
                          cwd=str(REPO_ROOT), check=False)


def test_the_reader_document_is_emitted_only_when_asked_for():
    summary = _run("--emit", "k2-pre-reader", "--issuance", ISSUANCE, "--expiry", EXPIRY)
    assert summary.returncode == 0, summary.stderr
    assert summary.stdout == ("  permission set : SignalNestK2PreCheckReader\n"
                              "  actions        : 6 (all reads)\n"
                              f"  canonical hash : {REVIEWED_CANONICAL_SHA256}\n"
                              "READONLY VERIFIER POLICY: generated\n")
    emitted = _run("--emit", "k2-pre-reader", "--issuance", ISSUANCE, "--expiry", EXPIRY, "--json")
    assert json.loads(emitted.stdout) == policy()
    for other in ((), ("--emit", "role-bootstrap"), ("--emit", "d9-readback")):
        printed = _run(*other, "--issuance", ISSUANCE, "--expiry", EXPIRY, "--json").stdout
        assert "Statement" in printed and "K2PreReader" not in printed
        assert "cloudfront:" not in printed and "s3:" not in printed


def test_the_command_line_requires_the_issuance_for_this_document_only():
    refused = _run("--emit", "k2-pre-reader", "--expiry", EXPIRY)
    assert refused.returncode == 2 and "requires --issuance" in refused.stderr
    assert refused.stdout == ""
    # The two documents that existed before still default to the reviewed active pair's issuance.
    for other in ((), ("--emit", "d9-readback")):
        assert _run(*other, "--expiry", ea.ACTIVE_EXPIRY_UTC).returncode == 0


def test_the_command_line_refuses_a_non_canonical_instant_and_an_unauthorized_window():
    for issuance, expiry in (("2026-12-01T08:00Z", EXPIRY), (ISSUANCE, "2026-12-01T20:00:00.000Z"),
                             (ISSUANCE, "2026-12-03T20:00:00Z")):
        refused = _run("--emit", "k2-pre-reader", "--issuance", issuance, "--expiry", expiry, "--json")
        assert refused.returncode != 0 and "Statement" not in refused.stdout
