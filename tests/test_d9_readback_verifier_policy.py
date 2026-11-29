"""P7A D-9 readback (2026-11-29): the SEPARATE, EXPIRING D-9 readback verifier document.

REV-2026-11-29-P7A-D9-READBACK-VERIFIER: independent review r1 and carry r2 (offline, synthetic tier).
Repository delivery only: nothing here creates a
permission set, provisions, or calls AWS.

The combined KMS + D-9 apply is read back by a verifier and never by the apply principal. The
readback takes the inline policy names and documents, the attached policies and the boundary of
the API and worker task roles; the boundary policy's live default version; the D-9 permission
checks by principal simulation on those two roles; and the CloudTrail record. The reviewed
role-bootstrap verifier document holds neither iam:SimulatePrincipalPolicy nor iam:GetPolicy /
iam:GetPolicyVersion, so `gen_readonly_verifier_policy.d9_readback_verifier_policy()` emits a
second document that carries only what that readback needs.

What this file proves, positively AND negatively, with real request contexts through the
repository's evaluator (`iam_eval.decide`, never `effect`):

  * the simulation is allowed on each of the two task roles and EXPLICITLY denied on the other
    six module roles, on reserved Identity Center roles, on "*", on look-alike names and on
    non-role principals; it lapses at the expiry while the fence does not;
  * the two policy reads are allowed on the reviewed boundary policy ARN and on no other policy;
  * the four role reads are allowed on the two task roles and on no other role;
  * no mutating, credential-returning or otherwise non-read action evaluates to an allow, on any
    resource, and none of the reads this document does not hold does either;
  * the document's actions and resources equal an expectation AUTHORED HERE from the readback's
    purpose, not derived from the generator's lists;
  * the generator refuses a widened resource scope, a non-read action, an action outside the
    independently authored ceiling, an unauthorized window and a placeholder expiry;
  * the three added actions are read-only by EXACT curated classification, not by their spelling;
  * the reviewed role-bootstrap verifier document is untouched and gains none of this.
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
from iam_eval import Decision  # noqa: E402

CEILING_PATH = REPO_ROOT / "tests" / "fixtures" / "readonly-verifier-ceiling.json"
GENERATOR = REPO_ROOT / "scripts" / "gen_readonly_verifier_policy.py"

EXPIRY = ea.ACTIVE_EXPIRY_UTC
ISSUANCE = ea.ACTIVE_ISSUANCE_UTC


def _shift(stamp: str, **delta) -> str:
    moment = datetime.datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ") + datetime.timedelta(**delta)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


IN_WINDOW = _shift(EXPIRY, hours=-4)
LAST_SECOND = _shift(EXPIRY, seconds=-1)
AFTER_EXPIRY = _shift(EXPIRY, seconds=1)
CTX = {"aws:CurrentTime": IN_WINDOW, "aws:RequestedRegion": identity.REGION}

# --- THE EXPECTATION, AUTHORED HERE -----------------------------------------------------------
# Written from what the readback is FOR. Nothing below is read from the generator's collections,
# so a generator that widens its own lists disagrees with this file instead of with itself.
_ROLE = f"arn:aws:iam::{identity.ACCOUNT}:role/"
API_TASK = _ROLE + "signalnest-staging-api-task"
WORKER_TASK = _ROLE + "signalnest-staging-worker-task"
TASK_ROLES = [API_TASK, WORKER_TASK]
OTHER_MODULE_ROLES = [_ROLE + name for name in (
    "signalnest-staging-ecs-execution",
    "signalnest-staging-migration-task",
    "signalnest-staging-ci-publisher",
    "signalnest-staging-revision-reader-publisher",
    "signalnest-staging-revision-reader-execution",
    "signalnest-staging-revision-reader-runner",
)]
BOUNDARY = f"arn:aws:iam::{identity.ACCOUNT}:policy/signalnest-staging-role-boundary"

RESERVED_SSO_ROLES = [
    _ROLE + "aws-reserved/sso.amazonaws.com/AWSReservedSSO_SignalNestD9ReadbackROVerify_0123456789abcdef",
    _ROLE + "aws-reserved/sso.amazonaws.com/us-east-1/AWSReservedSSO_SignalNestD9ReadbackROVerify_0123456789abcdef",
    _ROLE + "aws-reserved/sso.amazonaws.com/AWSReservedSSO_AdministratorAccess_0123456789abcdef",
]
LOOKALIKE_PRINCIPALS = [
    API_TASK + "-2",
    API_TASK + "x",
    WORKER_TASK + "s",
    _ROLE + "signalnest-staging-api-tas",
    _ROLE + "evil-signalnest-staging-api-task",
    _ROLE + "service/signalnest-staging-api-task",              # the same name under a path
    _ROLE + "signalnest-staging-api-task/extra",
    _ROLE + "signalnest-staging-API-task",                       # IAM ARNs are compared case-sensitively
    _ROLE + "signalnest-production-api-task",
    "arn:aws:iam::999988887777:role/signalnest-staging-api-task",      # another account
    f"arn:aws:iam::{identity.ACCOUNT}:user/signalnest-staging-api-task",  # a user, not a role
    f"arn:aws:iam::{identity.ACCOUNT}:group/signalnest-staging-api-task",
    f"arn:aws:iam::{identity.ACCOUNT}:role/*",
    f"arn:aws:iam::{identity.ACCOUNT}:role/signalnest-staging-*",
]
OTHER_POLICIES = [
    BOUNDARY + "-2",
    BOUNDARY + "/v1",
    f"arn:aws:iam::{identity.ACCOUNT}:policy/signalnest-staging-role-boundar",
    f"arn:aws:iam::{identity.ACCOUNT}:policy/service/signalnest-staging-role-boundary",
    f"arn:aws:iam::{identity.ACCOUNT}:policy/SomeOtherCustomerManagedPolicy",
    "arn:aws:iam::aws:policy/AdministratorAccess",
    "arn:aws:iam::999988887777:policy/signalnest-staging-role-boundary",
    f"arn:aws:iam::{identity.ACCOUNT}:policy/*",
    "*",
]

SIMULATE = "iam:SimulatePrincipalPolicy"
EXPECTED_ROLE_READS = {"iam:ListRolePolicies", "iam:GetRolePolicy",
                       "iam:ListAttachedRolePolicies", "iam:GetRole"}
EXPECTED_BOUNDARY_READS = {"iam:GetPolicy", "iam:GetPolicyVersion"}
EXPECTED_ACTIONS = (EXPECTED_ROLE_READS | EXPECTED_BOUNDARY_READS
                    | {SIMULATE, "cloudtrail:LookupEvents", "sts:GetCallerIdentity"})
EXPECTED_SIDS = [
    "D9VerifierCallerIdentity",
    "D9VerifierTaskRoleReadsExact",
    "D9VerifierBoundaryPolicyReadsExact",
    "D9VerifierSimulateTaskRolesExact",
    "D9VerifierAuditLookupStar",
    "D9VerifierDenySimulationOutsideTaskRoles",
    "D9VerifierDenyEveryMutation",
]
# The role-bootstrap verifier document as reviewed: fifteen reads, six statements.
EXPECTED_ROLE_BOOTSTRAP_ACTIONS = {
    "cloudtrail:LookupEvents", "iam:GetRole", "iam:GetRolePolicy", "iam:ListAttachedRolePolicies",
    "iam:ListRolePolicies", "iam:ListRoleTags", "iam:ListRoles",
    "sso:DescribeAccountAssignmentCreationStatus", "sso:DescribeAccountAssignmentDeletionStatus",
    "sso:DescribePermissionSet", "sso:DescribePermissionSetProvisioningStatus",
    "sso:GetInlinePolicyForPermissionSet", "sso:ListAccountAssignments",
    "sso:ListManagedPoliciesInPermissionSet", "sts:GetCallerIdentity",
}
EXPECTED_ROLE_BOOTSTRAP_SIDS = [
    "VerifierCallerIdentity", "VerifierIdentityCentreReadsUnscopedResidual",
    "VerifierRoleReadsExact", "VerifierRoleInventoryStar", "VerifierAuditLookupStar",
    "VerifierDenyEveryMutation",
]


def policy() -> dict:
    return rv.d9_readback_verifier_policy(EXPIRY, issuance=ISSUANCE)


def decision(action: str, resource: str, context: dict | None = None, *, doc: dict | None = None):
    return iam_eval.decide(doc or policy(), action, resource, CTX if context is None else context).decision


def _by_sid(doc: dict) -> dict:
    return {s["Sid"]: s for s in doc["Statement"]}


def _allow_actions(doc: dict) -> set:
    out = set()
    for statement in doc["Statement"]:
        if statement["Effect"] == "Allow":
            out.update(statement["Action"])
    return out


# =====================================================================================
# The document is what the readback needs, and nothing else
# =====================================================================================


def test_the_expectation_in_this_file_names_the_roles_the_identity_module_manages():
    """The literals above are authored, so check they are real: two task roles plus six others
    are exactly the eight module roles, and the boundary is the reviewed boundary."""
    managed = {identity.iam_role_arn(n) for n in identity.ALL_ROLE_NAMES}
    assert set(TASK_ROLES) | set(OTHER_MODULE_ROLES) == managed
    assert len(TASK_ROLES) == 2 and len(OTHER_MODULE_ROLES) == 6
    assert not set(TASK_ROLES) & set(OTHER_MODULE_ROLES)
    assert BOUNDARY == identity.BOUNDARY_POLICY_ARN


def test_the_document_is_valid_and_deterministic():
    doc = policy()
    assert iam_eval.validate_policy(doc) == []
    assert rv.canonical(doc) == rv.canonical(policy())
    assert [s["Sid"] for s in doc["Statement"]] == EXPECTED_SIDS


def test_the_granted_actions_are_exactly_the_readback_reads():
    doc = policy()
    assert _allow_actions(doc) == EXPECTED_ACTIONS
    assert set(rv.D9_ALL_ACTIONS) == EXPECTED_ACTIONS
    by_sid = _by_sid(doc)
    assert set(by_sid["D9VerifierTaskRoleReadsExact"]["Action"]) == EXPECTED_ROLE_READS
    assert set(by_sid["D9VerifierBoundaryPolicyReadsExact"]["Action"]) == EXPECTED_BOUNDARY_READS
    assert by_sid["D9VerifierSimulateTaskRolesExact"]["Action"] == [SIMULATE]
    assert by_sid["D9VerifierAuditLookupStar"]["Action"] == ["cloudtrail:LookupEvents"]
    assert by_sid["D9VerifierCallerIdentity"]["Action"] == ["sts:GetCallerIdentity"]


def test_the_document_holds_neither_custom_simulation_nor_context_key_discovery():
    """The verifier passes the read-back boundary document to the principal simulation itself."""
    granted = _allow_actions(policy())
    assert "iam:SimulateCustomPolicy" not in granted
    assert "iam:GetContextKeysForPrincipalPolicy" not in granted
    assert "iam:GetContextKeysForCustomPolicy" not in granted
    assert "iam:ListRoleTags" not in granted and "iam:ListRoles" not in granted
    assert not any(a.startswith("sso:") for a in granted)


def test_the_resources_are_exact():
    by_sid = _by_sid(policy())
    assert by_sid["D9VerifierSimulateTaskRolesExact"]["Resource"] == TASK_ROLES
    assert by_sid["D9VerifierTaskRoleReadsExact"]["Resource"] == TASK_ROLES
    assert by_sid["D9VerifierBoundaryPolicyReadsExact"]["Resource"] == BOUNDARY
    assert by_sid["D9VerifierDenySimulationOutsideTaskRoles"]["NotResource"] == TASK_ROLES
    assert "Resource" not in by_sid["D9VerifierDenySimulationOutsideTaskRoles"]
    # Only the two reads that take no resource scope carry "*".
    star = {s["Sid"] for s in policy()["Statement"]
            if s["Effect"] == "Allow" and s.get("Resource") == "*"}
    assert star == {"D9VerifierCallerIdentity", "D9VerifierAuditLookupStar"}
    for statement in policy()["Statement"]:
        if statement["Effect"] != "Allow" or statement.get("Resource") == "*":
            continue
        resources = statement["Resource"]
        for arn in [resources] if isinstance(resources, str) else resources:
            assert "*" not in arn and "?" not in arn, f"{statement['Sid']}: {arn} is not exact"


def test_every_allow_expires_and_no_deny_does():
    for statement in policy()["Statement"]:
        if statement["Effect"] == "Allow":
            assert statement["Condition"]["DateLessThan"] == {"aws:CurrentTime": EXPIRY}, statement["Sid"]
        else:
            assert "Condition" not in statement, f"{statement['Sid']}: a Deny that expires is not a Deny"


def test_the_document_fits_the_inline_policy_quota():
    import gen_operator_policies as gen

    size = len(rv.canonical(policy()))
    assert size <= gen.IAM_ROLE_INLINE_POLICY_MAX_CHARS, size


def test_the_proposed_permission_set_name_can_be_created():
    name = rv.D9_PERMISSION_SET_NAME
    assert name != rv.PERMISSION_SET_NAME
    assert len(name) <= identity.PERMISSION_SET_NAME_MAX
    assert len(f"AWSReservedSSO_{name}_0123456789abcdef") <= 64   # IAM's role-name cap


# =====================================================================================
# iam:SimulatePrincipalPolicy — exactly the two task roles
# =====================================================================================


@pytest.mark.parametrize("role", TASK_ROLES)
def test_simulation_is_allowed_on_each_task_role(role):
    result = iam_eval.decide(policy(), SIMULATE, role, CTX)
    assert result.decision is Decision.EXPLICIT_ALLOW, result
    assert result.matching_allow_sids == ("D9VerifierSimulateTaskRolesExact",)
    assert result.matching_deny_sids == ()


@pytest.mark.parametrize("role", OTHER_MODULE_ROLES)
def test_simulation_is_explicitly_denied_on_each_of_the_other_six_module_roles(role):
    result = iam_eval.decide(policy(), SIMULATE, role, CTX)
    assert result.decision is Decision.EXPLICIT_DENY, result
    assert "D9VerifierDenySimulationOutsideTaskRoles" in result.matching_deny_sids


@pytest.mark.parametrize("role", RESERVED_SSO_ROLES)
def test_simulation_is_explicitly_denied_on_a_reserved_identity_centre_role(role):
    result = iam_eval.decide(policy(), SIMULATE, role, CTX)
    assert result.decision is Decision.EXPLICIT_DENY, result
    assert "D9VerifierDenySimulationOutsideTaskRoles" in result.matching_deny_sids


def test_simulation_is_explicitly_denied_on_star():
    result = iam_eval.decide(policy(), SIMULATE, "*", CTX)
    assert result.decision is Decision.EXPLICIT_DENY, result
    assert "D9VerifierDenySimulationOutsideTaskRoles" in result.matching_deny_sids


@pytest.mark.parametrize("principal", LOOKALIKE_PRINCIPALS)
def test_simulation_is_explicitly_denied_on_a_lookalike(principal):
    result = iam_eval.decide(policy(), SIMULATE, principal, CTX)
    assert result.decision is Decision.EXPLICIT_DENY, result
    assert "D9VerifierDenySimulationOutsideTaskRoles" in result.matching_deny_sids


@pytest.mark.parametrize("role", TASK_ROLES)
def test_simulation_lapses_at_the_expiry(role):
    def at(moment):
        return decision(SIMULATE, role, {**CTX, "aws:CurrentTime": moment})

    assert at(LAST_SECOND) is Decision.EXPLICIT_ALLOW
    assert at(EXPIRY) is Decision.IMPLICIT_DENY          # DateLessThan is strict
    assert at(AFTER_EXPIRY) is Decision.IMPLICIT_DENY
    assert at(_shift(EXPIRY, days=365)) is Decision.IMPLICIT_DENY


@pytest.mark.parametrize("role", OTHER_MODULE_ROLES[:2] + RESERVED_SSO_ROLES[:1] + ["*"])
def test_the_simulation_fence_does_not_lapse(role):
    assert decision(SIMULATE, role, {**CTX, "aws:CurrentTime": AFTER_EXPIRY}) is Decision.EXPLICIT_DENY
    assert decision(SIMULATE, role, {**CTX, "aws:CurrentTime": _shift(EXPIRY, days=3650)}) is (
        Decision.EXPLICIT_DENY)


@pytest.mark.parametrize("role", TASK_ROLES)
def test_simulation_is_never_allowed_without_a_clock(role):
    """A request with no aws:CurrentTime must not be read as inside the window."""
    assert decision(SIMULATE, role, {"aws:RequestedRegion": identity.REGION}) is not Decision.EXPLICIT_ALLOW


def test_simulation_does_not_depend_on_the_region_key():
    """IAM is a global service; the simulation carries no region condition, as the role reads do not."""
    assert decision(SIMULATE, API_TASK, {"aws:CurrentTime": IN_WINDOW}) is Decision.EXPLICIT_ALLOW


@pytest.mark.parametrize("action", ["iam:SimulateCustomPolicy", "iam:GetContextKeysForPrincipalPolicy",
                                    "iam:GetContextKeysForCustomPolicy"])
@pytest.mark.parametrize("resource", ["*"] + TASK_ROLES)
def test_the_other_simulator_actions_are_explicitly_denied(action, resource):
    assert decision(action, resource) is Decision.EXPLICIT_DENY


def test_removing_the_fence_turns_the_off_scope_denial_implicit():
    """The fence is what makes the off-scope refusal survive another attachment. Shown, not assumed."""
    doc = policy()
    doc["Statement"] = [s for s in doc["Statement"]
                        if s["Sid"] != "D9VerifierDenySimulationOutsideTaskRoles"]
    assert decision(SIMULATE, OTHER_MODULE_ROLES[0], doc=doc) is Decision.IMPLICIT_DENY
    assert decision(SIMULATE, OTHER_MODULE_ROLES[0]) is Decision.EXPLICIT_DENY


# =====================================================================================
# iam:GetPolicy / iam:GetPolicyVersion — exactly the reviewed boundary
# =====================================================================================


@pytest.mark.parametrize("action", sorted(EXPECTED_BOUNDARY_READS))
def test_the_policy_reads_are_allowed_on_the_boundary(action):
    result = iam_eval.decide(policy(), action, BOUNDARY, CTX)
    assert result.decision is Decision.EXPLICIT_ALLOW, result
    assert result.matching_allow_sids == ("D9VerifierBoundaryPolicyReadsExact",)


@pytest.mark.parametrize("action", sorted(EXPECTED_BOUNDARY_READS))
@pytest.mark.parametrize("resource", OTHER_POLICIES + TASK_ROLES)
def test_the_policy_reads_are_refused_on_anything_else(action, resource):
    assert decision(action, resource) is Decision.IMPLICIT_DENY


@pytest.mark.parametrize("action", sorted(EXPECTED_BOUNDARY_READS))
def test_the_policy_reads_lapse_at_the_expiry(action):
    assert decision(action, BOUNDARY, {**CTX, "aws:CurrentTime": LAST_SECOND}) is Decision.EXPLICIT_ALLOW
    assert decision(action, BOUNDARY, {**CTX, "aws:CurrentTime": EXPIRY}) is Decision.IMPLICIT_DENY
    assert decision(action, BOUNDARY, {**CTX, "aws:CurrentTime": AFTER_EXPIRY}) is Decision.IMPLICIT_DENY


@pytest.mark.parametrize("action", ["iam:ListPolicyVersions", "iam:ListEntitiesForPolicy",
                                    "iam:CreatePolicyVersion", "iam:SetDefaultPolicyVersion",
                                    "iam:DeletePolicy", "iam:DeletePolicyVersion"])
def test_no_other_action_is_allowed_on_the_boundary(action):
    assert decision(action, BOUNDARY) is Decision.EXPLICIT_DENY


# =====================================================================================
# The four role reads — exactly the two task roles
# =====================================================================================


@pytest.mark.parametrize("action", sorted(EXPECTED_ROLE_READS))
@pytest.mark.parametrize("role", TASK_ROLES)
def test_the_role_reads_are_allowed_on_each_task_role(action, role):
    result = iam_eval.decide(policy(), action, role, CTX)
    assert result.decision is Decision.EXPLICIT_ALLOW, result
    assert result.matching_allow_sids == ("D9VerifierTaskRoleReadsExact",)


@pytest.mark.parametrize("action", sorted(EXPECTED_ROLE_READS))
@pytest.mark.parametrize("role", OTHER_MODULE_ROLES + RESERVED_SSO_ROLES + LOOKALIKE_PRINCIPALS + ["*"])
def test_the_role_reads_are_refused_on_every_other_role(action, role):
    assert decision(action, role) is Decision.IMPLICIT_DENY


@pytest.mark.parametrize("action", sorted(EXPECTED_ROLE_READS))
def test_the_role_reads_lapse_at_the_expiry(action):
    assert decision(action, API_TASK, {**CTX, "aws:CurrentTime": AFTER_EXPIRY}) is Decision.IMPLICIT_DENY


@pytest.mark.parametrize("role", TASK_ROLES)
def test_role_tags_and_the_role_inventory_are_not_readable(role):
    assert decision("iam:ListRoleTags", role) is Decision.EXPLICIT_DENY
    assert decision("iam:ListRoles", "*") is Decision.EXPLICIT_DENY


# =====================================================================================
# The audit lookup and the caller identity
# =====================================================================================


def test_the_audit_lookup_is_allowed_in_the_region_and_window_only():
    assert decision("cloudtrail:LookupEvents", "*") is Decision.EXPLICIT_ALLOW
    assert decision("cloudtrail:LookupEvents", "*",
                    {**CTX, "aws:RequestedRegion": "eu-west-1"}) is Decision.IMPLICIT_DENY
    assert decision("cloudtrail:LookupEvents", "*",
                    {**CTX, "aws:CurrentTime": AFTER_EXPIRY}) is Decision.IMPLICIT_DENY


def test_the_caller_identity_read_is_allowed_in_the_window_only():
    assert decision("sts:GetCallerIdentity", "*") is Decision.EXPLICIT_ALLOW
    assert decision("sts:GetCallerIdentity", "*",
                    {**CTX, "aws:CurrentTime": AFTER_EXPIRY}) is Decision.IMPLICIT_DENY


# =====================================================================================
# Nothing that is not a read, and no read it does not hold
# =====================================================================================

NON_READ_ACTIONS = sorted(a for a in ac.ACTION_METADATA if not ac.classify(a)["is_read_only"])
UNHELD_READS = sorted(a for a in ac.ACTION_METADATA
                      if ac.classify(a)["is_read_only"] and a not in EXPECTED_ACTIONS)
PROBE_RESOURCES = ["*", API_TASK, WORKER_TASK, BOUNDARY, OTHER_MODULE_ROLES[0]]


def test_the_non_read_universe_is_not_vacuous():
    assert len(NON_READ_ACTIONS) >= 100
    for must in ("iam:PutRolePolicy", "iam:DeleteRolePolicy", "iam:AttachRolePolicy",
                 "iam:PutRolePermissionsBoundary", "iam:DeleteRolePermissionsBoundary",
                 "iam:UpdateAssumeRolePolicy", "iam:CreatePolicyVersion", "iam:PassRole",
                 "sts:AssumeRole", "sso:GetRoleCredentials", "cloudtrail:StopLogging"):
        assert must in NON_READ_ACTIONS, must
    assert "iam:ListRoles" in UNHELD_READS and "iam:SimulateCustomPolicy" in UNHELD_READS


@pytest.mark.parametrize("action", NON_READ_ACTIONS)
def test_no_non_read_action_is_allowed_anywhere(action):
    for resource in PROBE_RESOURCES:
        result = iam_eval.decide(policy(), action, resource, CTX)
        assert result.decision is Decision.EXPLICIT_DENY, (action, resource, result)
        assert "D9VerifierDenyEveryMutation" in result.matching_deny_sids


@pytest.mark.parametrize("action", UNHELD_READS)
def test_no_read_the_document_does_not_hold_is_allowed(action):
    for resource in PROBE_RESOURCES:
        assert decision(action, resource) is Decision.EXPLICIT_DENY, (action, resource)


def test_every_explicitly_forbidden_action_of_the_ceiling_is_explicitly_denied():
    forbidden = json.loads(CEILING_PATH.read_text(encoding="utf-8"))["explicitly_forbidden_actions"]
    assert len(forbidden) >= 19
    for action in forbidden:
        for resource in PROBE_RESOURCES:
            assert decision(action, resource) is Decision.EXPLICIT_DENY, (action, resource)


@pytest.mark.parametrize("action", ["acme:GetSomethingNew", "iam:SimulateSomethingNew",
                                    "iam:GetPolicyVersions", "s3:GetObject", "s3:DeleteObjectVersion"])
def test_an_unknown_or_unrelated_action_is_explicitly_denied(action):
    assert decision(action, "*") is Decision.EXPLICIT_DENY


def test_the_universal_deny_does_not_lapse():
    late = {**CTX, "aws:CurrentTime": _shift(EXPIRY, days=3650)}
    for action in ("iam:PutRolePolicy", "iam:PassRole", "sts:AssumeRole"):
        assert decision(action, API_TASK, late) is Decision.EXPLICIT_DENY


# =====================================================================================
# The generator refuses to emit anything wider
# =====================================================================================


def test_the_generator_refuses_a_third_role(monkeypatch):
    monkeypatch.setattr(rv, "D9_TASK_ROLE_ARNS", TASK_ROLES + [OTHER_MODULE_ROLES[0]])
    with pytest.raises(ValueError, match="exactly two exact role ARNs"):
        rv.d9_readback_verifier_policy(EXPIRY, issuance=ISSUANCE)


def test_the_generator_refuses_all_eight_roles(monkeypatch):
    monkeypatch.setattr(rv, "D9_TASK_ROLE_ARNS", list(rv.TARGET_ROLE_ARNS))
    with pytest.raises(ValueError, match="exactly two exact role ARNs"):
        rv.d9_readback_verifier_policy(EXPIRY, issuance=ISSUANCE)


@pytest.mark.parametrize("wild", ["*", f"arn:aws:iam::{identity.ACCOUNT}:role/*",
                                  f"arn:aws:iam::{identity.ACCOUNT}:role/signalnest-staging-?-task"])
def test_the_generator_refuses_a_wildcard_role(monkeypatch, wild):
    monkeypatch.setattr(rv, "D9_TASK_ROLE_ARNS", [API_TASK, wild])
    with pytest.raises(ValueError, match="exactly two exact role ARNs"):
        rv.d9_readback_verifier_policy(EXPIRY, issuance=ISSUANCE)


def test_the_generator_refuses_one_role_named_twice(monkeypatch):
    monkeypatch.setattr(rv, "D9_TASK_ROLE_ARNS", [API_TASK, API_TASK])
    with pytest.raises(ValueError, match="exactly two exact role ARNs"):
        rv.d9_readback_verifier_policy(EXPIRY, issuance=ISSUANCE)


@pytest.mark.parametrize("pair", [
    [OTHER_MODULE_ROLES[0], OTHER_MODULE_ROLES[1]],
    [API_TASK, OTHER_MODULE_ROLES[0]],
    [WORKER_TASK, API_TASK],
    [API_TASK, _ROLE + "aws-reserved/sso.amazonaws.com/AWSReservedSSO_AdministratorAccess_0123456789abcdef"],
    [API_TASK.replace(identity.ACCOUNT, "999988887777"), WORKER_TASK.replace(identity.ACCOUNT, "999988887777")],
    [API_TASK.replace(":role/", ":user/"), WORKER_TASK.replace(":role/", ":group/")],
], ids=["two-other-module-roles", "one-task-role-and-another-role", "reordered",
        "task-role-and-reserved-role", "other-account", "user-and-group"])
def test_the_generator_refuses_two_exact_principals_that_are_not_the_two_task_roles(monkeypatch, pair):
    assert len(set(pair)) == 2 and not any("*" in arn or "?" in arn for arn in pair)
    monkeypatch.setattr(rv, "D9_TASK_ROLE_ARNS", pair)
    with pytest.raises(ValueError, match="exactly two exact role ARNs"):
        rv.d9_readback_verifier_policy(EXPIRY, issuance=ISSUANCE)


def test_the_statements_are_built_from_the_pair_derived_inside_the_generator():
    by_sid = _by_sid(policy())
    for sid in ("D9VerifierTaskRoleReadsExact", "D9VerifierSimulateTaskRolesExact"):
        assert by_sid[sid]["Resource"] == [API_TASK, WORKER_TASK], sid
    assert by_sid["D9VerifierDenySimulationOutsideTaskRoles"]["NotResource"] == [API_TASK, WORKER_TASK]


def test_the_generator_refuses_a_role_name_the_identity_module_does_not_manage(monkeypatch):
    monkeypatch.setattr(rv, "D9_API_TASK_ROLE_NAME", "signalnest-staging-api-task-renamed")
    with pytest.raises(ValueError, match="not a module role"):
        rv.d9_readback_verifier_policy(EXPIRY, issuance=ISSUANCE)


@pytest.mark.parametrize("action", ["iam:PutRolePolicy", "iam:PassRole", "iam:DeleteRolePolicy",
                                    "sso:GetRoleCredentials", "sts:AssumeRole"])
def test_the_generator_refuses_a_non_read_action(monkeypatch, action):
    monkeypatch.setitem(rv.D9_SIMULATION_READS, action, "escalation probe")
    monkeypatch.setattr(rv, "D9_ALL_ACTIONS", sorted(set(rv.D9_ALL_ACTIONS) | {action}))
    with pytest.raises(ValueError, match="non-read actions"):
        rv.d9_readback_verifier_policy(EXPIRY, issuance=ISSUANCE)


def _bypass_classifier(monkeypatch):
    monkeypatch.setattr(ac, "is_read_only", lambda action: True)
    monkeypatch.setattr(ac, "classify",
                        lambda action: {"action": action, "categories": [ac.READ_ONLY],
                                        "provenance": "BYPASSED", "source_2": "NOT_FORBIDDEN",
                                        "vetoed_by_source_2": False, "prefix_hint": None,
                                        "is_read_only": True, "disqualifying": [],
                                        "conflict": None})


@pytest.mark.parametrize("collection", ["D9_ROLE_READS", "D9_BOUNDARY_READS", "D9_SIMULATION_READS"])
def test_the_generator_consumes_the_ceiling_for_every_new_allow_source(monkeypatch, collection):
    """With the classifier neutralised the authored ceiling is the only control left, and it must
    still refuse — for each of the three new Allow sources, not only one of them."""
    _bypass_classifier(monkeypatch)
    monkeypatch.setitem(getattr(rv, collection), "sso:GetRoleCredentials", "escalation probe")
    monkeypatch.setattr(rv, "D9_ALL_ACTIONS",
                        sorted(set(rv.D9_ALL_ACTIONS) | {"sso:GetRoleCredentials"}))
    with pytest.raises(vc.CeilingViolation, match="GetRoleCredentials"):
        rv.d9_readback_verifier_policy(EXPIRY, issuance=ISSUANCE)


def test_the_ceiling_refuses_a_read_it_does_not_name(monkeypatch):
    """An action that classifies as a read but is absent from the authored ceiling is refused."""
    _bypass_classifier(monkeypatch)
    monkeypatch.setitem(rv.D9_BOUNDARY_READS, "iam:GetContextKeysForPrincipalPolicy", "probe")
    monkeypatch.setattr(rv, "D9_ALL_ACTIONS",
                        sorted(set(rv.D9_ALL_ACTIONS) | {"iam:GetContextKeysForPrincipalPolicy"}))
    with pytest.raises(vc.CeilingViolation, match="GetContextKeysForPrincipalPolicy"):
        rv.d9_readback_verifier_policy(EXPIRY, issuance=ISSUANCE)


def test_the_document_is_inside_the_ceiling_and_the_ceiling_is_wider_than_it():
    result = vc.check(policy())
    assert result["clean"], result["findings"]
    permitted = set(json.loads(CEILING_PATH.read_text(encoding="utf-8"))["permitted_actions"])
    assert EXPECTED_ACTIONS < permitted


def test_the_ceiling_refuses_a_policy_read_on_star():
    """iam:GetPolicy / iam:GetPolicyVersion are not among the ceiling's star-capable actions."""
    doc = policy()
    _by_sid(doc)["D9VerifierBoundaryPolicyReadsExact"]["Resource"] = "*"
    findings = vc.check(doc)["findings"]
    assert any("iam:GetPolicy " in f and "Resource '*'" in f for f in findings), findings
    assert any("iam:GetPolicyVersion" in f and "Resource '*'" in f for f in findings), findings


def test_the_ceiling_alone_does_not_bind_the_simulation_to_two_roles():
    """STATED, NOT PAPERED OVER. The authored ceiling lists iam:SimulatePrincipalPolicy among the
    actions that may use Resource "*", so the ceiling does not refuse a widened simulation scope.
    What binds the simulation to the two task roles is the generator's own refusal, the permanent
    NotResource fence and the exact-resource assertions in this file. If the ceiling is ever
    tightened this test fails, and it should then be replaced by the positive assertion."""
    doc = policy()
    _by_sid(doc)["D9VerifierSimulateTaskRolesExact"]["Resource"] = "*"
    assert vc.check(doc)["clean"]
    # Even so, the fence in the same document keeps the widened Allow from reaching another role.
    assert decision(SIMULATE, OTHER_MODULE_ROLES[0], doc=doc) is Decision.EXPLICIT_DENY


def test_the_ceiling_refuses_an_allow_without_an_expiry():
    doc = policy()
    del _by_sid(doc)["D9VerifierSimulateTaskRolesExact"]["Condition"]
    findings = vc.check(doc)["findings"]
    assert any("D9VerifierSimulateTaskRolesExact" in f and "no expiry" in f for f in findings), findings


@pytest.mark.parametrize("expiry", ["2020-01-01T00:00:00Z", "2099-12-31T23:59:59Z",
                                    _shift(ISSUANCE, hours=24, seconds=1), ISSUANCE,
                                    _shift(ISSUANCE, minutes=14)])
def test_the_generator_refuses_an_unauthorized_window(expiry):
    with pytest.raises(ea.ExpiryAuthorizationError):
        rv.d9_readback_verifier_policy(expiry, issuance=ISSUANCE)


@pytest.mark.parametrize("expiry", ["<EXPIRY-ISO8601>", "", None])
def test_the_generator_refuses_a_placeholder_or_absent_expiry(expiry):
    with pytest.raises(ValueError):
        rv.d9_readback_verifier_policy(expiry, issuance=ISSUANCE)


def test_a_shorter_window_than_the_active_pair_is_stamped_as_given():
    """The window is the operator's to set at issuance; hours, not the 24-hour bound."""
    issuance, expiry = "2026-12-01T09:00:00Z", "2026-12-01T13:00:00Z"
    doc = rv.d9_readback_verifier_policy(expiry, issuance=issuance)
    for statement in doc["Statement"]:
        if statement["Effect"] == "Allow":
            assert statement["Condition"]["DateLessThan"]["aws:CurrentTime"] == expiry
    inside = {"aws:CurrentTime": "2026-12-01T12:59:59Z", "aws:RequestedRegion": identity.REGION}
    outside = {"aws:CurrentTime": "2026-12-01T13:00:00Z", "aws:RequestedRegion": identity.REGION}
    assert decision(SIMULATE, API_TASK, inside, doc=doc) is Decision.EXPLICIT_ALLOW
    assert decision(SIMULATE, API_TASK, outside, doc=doc) is Decision.IMPLICIT_DENY


# =====================================================================================
# Read-only for the right reason
# =====================================================================================

ADDED = [SIMULATE, "iam:GetPolicy", "iam:GetPolicyVersion"]


@pytest.mark.parametrize("action", sorted(EXPECTED_ACTIONS))
def test_every_granted_action_is_read_only_by_exact_curated_classification(action):
    result = ac.classify(action)
    assert result["provenance"] == "CURATED_REVIEWED", result
    assert action in ac.ACTION_METADATA
    assert result["categories"] and set(result["categories"]) <= set(ac.PERMITTED_READ_CATEGORIES)
    if action in ADDED:
        assert result["categories"] == [ac.READ_ONLY]
    assert result["source_2"] == "NOT_FORBIDDEN" and result["conflict"] is None
    assert result["is_read_only"] and ac.is_read_only(action)


@pytest.mark.parametrize("action", ADDED)
def test_the_classification_of_the_added_actions_does_not_come_from_their_spelling(monkeypatch, action):
    """With every prefix hint removed the verdict is unchanged, so the hint is not what decides."""
    monkeypatch.setattr(ac, "_READ_PREFIXES", ())
    monkeypatch.setattr(ac, "_WRITE_PREFIXES", ())
    result = ac.classify(action)
    assert result["prefix_hint"] is None
    assert result["categories"] == [ac.READ_ONLY] and result["is_read_only"]


@pytest.mark.parametrize("action", ADDED)
def test_an_added_action_without_its_curated_entry_fails_closed(monkeypatch, action):
    """Remove the exact entry and the action is UNKNOWN, whatever it is called, and nothing is emitted."""
    monkeypatch.delitem(ac.ACTION_METADATA, action)
    result = ac.classify(action)
    assert result["categories"] == [ac.UNKNOWN] and not result["is_read_only"]
    with pytest.raises(ValueError, match="non-read actions"):
        rv.d9_readback_verifier_policy(EXPIRY, issuance=ISSUANCE)


@pytest.mark.parametrize("action", ADDED)
def test_an_added_action_reclassified_as_risky_is_refused_by_the_ceiling(monkeypatch, action):
    """The ceiling's category rule, isolated: a permitted name that starts classifying as
    authority-bearing is refused on the category alone."""
    doc = policy()
    real = ac.classify

    def reclassified(name):
        if name == action:
            return {"action": name, "categories": [ac.AUTHORITY_BEARING],
                    "provenance": "CURATED_REVIEWED", "source_2": "NOT_FORBIDDEN",
                    "vetoed_by_source_2": False, "prefix_hint": None, "is_read_only": False,
                    "disqualifying": [ac.AUTHORITY_BEARING], "conflict": None}
        return real(name)

    monkeypatch.setattr(ac, "classify", reclassified)
    findings = vc.check(doc)["findings"]
    assert any(action in f and "AUTHORITY_BEARING" in f for f in findings), findings


def test_the_document_is_covered_by_the_classifier_run():
    per_policy = ac.reviewed_policy_actions()
    assert set(per_policy["d9_readback_verifier"]) == EXPECTED_ACTIONS
    result = ac.run()
    assert result["clean"] and result["coverage"] == 1.0
    assert result["policies"]["d9_readback_verifier"] == 9


# =====================================================================================
# The reviewed role-bootstrap verifier document is untouched
# =====================================================================================


def test_the_role_bootstrap_verifier_document_gains_nothing():
    doc = rv.readonly_verifier_policy(EXPIRY, issuance=ISSUANCE)
    assert [s["Sid"] for s in doc["Statement"]] == EXPECTED_ROLE_BOOTSTRAP_SIDS
    assert _allow_actions(doc) == EXPECTED_ROLE_BOOTSTRAP_ACTIONS
    assert set(rv.ALL_ACTIONS) == EXPECTED_ROLE_BOOTSTRAP_ACTIONS
    assert _by_sid(doc)["VerifierDenyEveryMutation"]["NotAction"] == sorted(EXPECTED_ROLE_BOOTSTRAP_ACTIONS)
    assert rv.PERMISSION_SET_NAME == "SignalNestRoleBootstrapROVerify"
    for action in ADDED:
        for resource in ["*", API_TASK, BOUNDARY]:
            assert iam_eval.decide(doc, action, resource, CTX).decision is Decision.EXPLICIT_DENY


def test_the_two_documents_are_separate_objects_with_separate_hashes():
    first = rv.readonly_verifier_policy(EXPIRY, issuance=ISSUANCE)
    before = copy.deepcopy(first)
    second = policy()
    assert first == before, "generating the D-9 document changed the role-bootstrap document"
    assert rv.policy_hash(first) != rv.policy_hash(second)
    assert not {s["Sid"] for s in first["Statement"]} & {s["Sid"] for s in second["Statement"]}


def test_the_role_bootstrap_document_still_reads_all_eight_roles_and_the_d9_one_does_not():
    first = _by_sid(rv.readonly_verifier_policy(EXPIRY, issuance=ISSUANCE))
    assert set(TASK_ROLES + OTHER_MODULE_ROLES) <= set(first["VerifierRoleReadsExact"]["Resource"])
    for statement in policy()["Statement"]:
        resources = statement.get("Resource", statement.get("NotResource"))
        listed = [resources] if isinstance(resources, str) else resources
        assert not set(listed) & set(OTHER_MODULE_ROLES), statement["Sid"]


# =====================================================================================
# The command line
# =====================================================================================


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(GENERATOR), *args], capture_output=True, text=True,
                          cwd=str(REPO_ROOT), check=False)


def test_the_default_invocation_still_prints_the_role_bootstrap_document():
    summary = _run("--issuance", ISSUANCE, "--expiry", EXPIRY)
    assert summary.returncode == 0, summary.stderr
    assert "permission set : SignalNestRoleBootstrapROVerify" in summary.stdout
    assert "actions        : 15 (all reads)" in summary.stdout
    assert "D9" not in summary.stdout
    emitted = _run("--issuance", ISSUANCE, "--expiry", EXPIRY, "--json")
    assert json.loads(emitted.stdout) == rv.readonly_verifier_policy(EXPIRY, issuance=ISSUANCE)
    explicit = _run("--emit", "role-bootstrap", "--issuance", ISSUANCE, "--expiry", EXPIRY, "--json")
    assert explicit.stdout == emitted.stdout


def test_the_d9_readback_document_is_emitted_only_when_asked_for():
    summary = _run("--emit", "d9-readback", "--issuance", ISSUANCE, "--expiry", EXPIRY)
    assert summary.returncode == 0, summary.stderr
    assert "permission set : SignalNestD9ReadbackROVerify" in summary.stdout
    assert "actions        : 9 (all reads)" in summary.stdout
    assert f"canonical hash : {rv.policy_hash(policy())}" in summary.stdout
    emitted = _run("--emit", "d9-readback", "--issuance", ISSUANCE, "--expiry", EXPIRY, "--json")
    assert json.loads(emitted.stdout) == policy()


def test_the_command_line_refuses_an_unknown_document_and_a_missing_expiry():
    assert _run("--emit", "everything", "--expiry", EXPIRY).returncode == 2
    assert _run("--emit", "d9-readback").returncode == 2
    refused = _run("--emit", "d9-readback", "--issuance", ISSUANCE, "--expiry", "2099-12-31T23:59:59Z")
    assert refused.returncode != 0 and "Statement" not in refused.stdout
