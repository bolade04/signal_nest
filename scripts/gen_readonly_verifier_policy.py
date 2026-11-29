#!/usr/bin/env python3
"""SignalNestRoleBootstrapROVerify — policy generator (Gate 4N-I16, Defect 5).

THE DEFECT. The lifecycle graph assigned twelve steps and eleven distinct AWS actions to a
principal called READ_ONLY_VERIFIER. That principal existed in exactly two files — the graph
and its test. There was no permission set, no policy, no trust document, no creation path,
and no retirement. The action-availability proof, whose docstring said "for every non-root
step", skipped it by name at scripts/role_bootstrap_lifecycle.py:217, so the graph reported
`unavailable_actions: 0` while six of the verifier's steps could not have executed at all —
including the inline-policy hash verification, BOTH provisioning polls, the residual-access
check and the CloudTrail evidence capture.

A design whose verification steps are assigned to a principal that does not exist is not a
design that can be executed.

WHAT THIS PRINCIPAL MAY DO. Reads only. Every action here answers a question the lifecycle
must answer to be safe: did provisioning reach a terminal state, does the inline policy match
the reviewed hash, is the assignment really gone, did the roles come out as expected, and is
there a CloudTrail record of every mutation. It holds NO mutating action, and the generator
refuses to emit a policy if one appears.

TWO SCOPING LIMITS, STATED RATHER THAN PAPERED OVER:

  1. THE ACTION PREFIX IS `sso:`, NOT `sso-admin:`. The API namespace is sso-admin but the
     IAM action prefix for IAM Identity Center is `sso:` (AWS Service Authorization
     Reference). A policy written with the API namespace would grant nothing at all while
     looking correct — the same class of defect as a wrong ARN shape.

  2. THE IDENTITY CENTER RESOURCES CANNOT BE SCOPED YET. Identity Center authorizes on
     `arn:aws:sso:::permissionSet/ssoins-<id>/ps-<id>` plus the instance ARN. No gate in this
     chain has been authorized to make the `sso-admin:ListInstances` call that would recover
     those identifiers, and the provenance record for the instance is explicitly UNKNOWN. So
     those statements carry Resource "*" with a region condition, and that is recorded as an
     open residual rather than presented as scoped. Inventing a plausible instance ARN would
     be worse than admitting the gap: it would produce a policy that denies at the worst
     moment.

Usage:
    python3 scripts/gen_readonly_verifier_policy.py \
        --issuance <ACTIVE_ISSUANCE_UTC> --expiry <ACTIVE_EXPIRY_UTC> [--json]

    Both halves come from the single reviewed pair in scripts/expiry_authorization.py. Gate
    4N-I26A corrected this line: it previously showed `--expiry` alone, carrying a stamp two
    windows out of date, so the documented invocation taught the exact defect Gate 4N-I19
    closed — an expiry travelling without the issuance that bounds it. `--issuance` defaults to
    the authoritative constant when omitted, but the documented form passes both, because a
    reader copying this line should see the pair travel together.

A SECOND, SEPARATE DOCUMENT: THE D-9 READBACK VERIFIER (`--emit d9-readback`). The combined KMS +
D-9 apply is read back by a verifier and never by the apply principal. That readback needs three
reads the role-bootstrap document above does not hold: iam:SimulatePrincipalPolicy on the API and
worker task roles, and iam:GetPolicy / iam:GetPolicyVersion on the reviewed permissions boundary.
They are NOT added to the document above. That document belongs to the role-bootstrap lifecycle
and its permission set; this one is its own permission set, its own expiring window and its own
canonical hash, and it carries only what that readback needs:

    sts:GetCallerIdentity                    am I the verifier and not the apply principal
    iam:ListRolePolicies, iam:GetRolePolicy,
    iam:ListAttachedRolePolicies, iam:GetRole     on exactly the two task roles
    iam:GetPolicy, iam:GetPolicyVersion           on exactly the reviewed boundary policy
    iam:SimulatePrincipalPolicy                   on exactly the two task roles
    cloudtrail:LookupEvents                       the audit record of the apply

It holds no iam:SimulateCustomPolicy and no iam:GetContextKeysForPrincipalPolicy: the verifier
passes the boundary document it has just read back and proven by digest as the simulation's
permissions-boundary input, on a principal simulation of the two roles.

    python3 scripts/gen_readonly_verifier_policy.py --emit d9-readback \
        --issuance <ISSUANCE_UTC> --expiry <EXPIRY_UTC> [--json]

    Without `--emit` the invocation above is unchanged and prints the role-bootstrap document.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import signalnest_identity as identity  # noqa: E402

# IAM Identity Center caps permission-set names at 32 characters (CreatePermissionSet
# rejects longer names server-side — proven live by the B-1 executor rename, 2026-08-12).
# The original 39-character "…ReadOnlyVerifier" spelling could never have been created, and
# its reserved role AWSReservedSSO_<name>_<16-hex> would have exceeded IAM's 64-character
# role-name cap as well. This is the single source for the verifier's name; the lifecycle
# graph and every consumer import it rather than restating it.
PERMISSION_SET_NAME = "SignalNestRoleBootstrapROVerify"

# Every action this principal holds, and the lifecycle question each one answers.
IDENTITY_CENTRE_READS = {
    "sso:DescribePermissionSet": "did the permission set come out as reviewed",
    "sso:GetInlinePolicyForPermissionSet": "does the inline policy match the reviewed hash",
    "sso:DescribePermissionSetProvisioningStatus": "did provisioning reach a terminal state",
    "sso:DescribeAccountAssignmentCreationStatus": "did the assignment creation terminate",
    "sso:DescribeAccountAssignmentDeletionStatus": "did the removal terminate",
    "sso:ListAccountAssignments": "is the assignment really gone",
    "sso:ListManagedPoliciesInPermissionSet": "were managed policies attached behind our back",
}
IAM_READS = {
    "iam:GetRole": "does the role exist with the reviewed trust and boundary",
    "iam:ListRolePolicies": "which inline policies does the role carry",
    "iam:GetRolePolicy": "does the inline policy match what was reviewed",
    "iam:ListAttachedRolePolicies": "were managed policies attached to the role",
    "iam:ListRoleTags": "do the tags match the reviewed set",
}
IAM_STAR_READS = {
    "iam:ListRoles": "is the role inventory exactly the expected set, with no extras",
}
AUDIT_READS = {
    "cloudtrail:LookupEvents": "is every mutating step recorded in the audit trail",
}
CALLER_READS = {
    "sts:GetCallerIdentity": "am I the principal I believe I am",
}

ALL_ACTIONS = sorted({*IDENTITY_CENTRE_READS, *IAM_READS, *IAM_STAR_READS,
                      *AUDIT_READS, *CALLER_READS})

# GATE 4N-I17 DEFECT 4. The prefix list and its dead allowlist are GONE.
#
# What was here classified an action as mutating if its verb STARTED WITH one of a hand-written
# list. The list omitted Stop, Run, Pass, Terminate, Schedule and Invoke, so cloudtrail:StopLogging,
# ecs:RunTask and iam:PassRole all came back "read" and this generator would have emitted them
# while printing "all reads". The seven-entry MUTATION_ALLOWLIST that was supposed to protect the
# classification was dead code: every entry returned False without it, so it had never bypassed
# anything and had never been exercised.
#
# Classification now comes from scripts/action_classifier.py, which decides from curated action
# metadata plus the repository's own forbidden-capability invariant, and which refuses to guess.
import action_classifier  # noqa: E402


def is_mutating(action: str) -> bool:
    """True unless the action is authoritatively READ_ONLY. Fails closed on the unknown."""
    try:
        return not action_classifier.is_read_only(action)
    except action_classifier.ClassificationError:
        return True


# The roles this verifier inspects: exactly the eight the composition manages, plus the
# materialized Identity Center role for the bootstrap operator.
TARGET_ROLE_ARNS = [identity.iam_role_arn(n) for n in identity.ALL_ROLE_NAMES]
# NO region segment in the reserved-role path. THIS account's reserved roles
# materialize at /aws-reserved/sso.amazonaws.com/ directly — proven live 2026-08-15
# during B-2, when the region-bearing form of this glob matched NOTHING and the
# verifier's own reserved-role GetRole was denied while an identically-scoped read
# through the region-less path succeeded (finding D-1). The region-bearing form is
# NOT universally wrong — Identity Center emits it in some instance/region
# configurations — which is exactly why the compat form below exists. But a PRIMARY
# grant must name the path this account actually uses.
RESERVED_SSO_ROLE_GLOB = (
    f"arn:{identity.PARTITION}:iam::{identity.ACCOUNT}:role/aws-reserved/"
    f"sso.amazonaws.com/AWSReservedSSO_*")

# Defensive second form carrying the region segment. The two path forms are DISJOINT
# (the literal after sso.amazonaws.com/ differs), so listing both is a resilience
# measure, not a widening: if Identity Center ever materializes a reserved role under
# a region-bearing path, the verifier's reads keep working instead of failing
# mid-window. Consumed ONLY by the policy resources below — the lifecycle's step-18
# resource stays on the primary region-less form the live account actually uses.
RESERVED_SSO_ROLE_GLOB_REGION_COMPAT = (
    f"arn:{identity.PARTITION}:iam::{identity.ACCOUNT}:role/aws-reserved/"
    f"sso.amazonaws.com/{identity.REGION}/AWSReservedSSO_*")

REGION_CONDITION = {"StringEquals": {"aws:RequestedRegion": identity.REGION}}

# ---------------------------------------------------------------------------------------------
# THE D-9 READBACK VERIFIER — a second document. Nothing above this line is changed by it.
#
# Proposed name, 28 characters (the Identity Center cap is 32, see PERMISSION_SET_NAME above). The
# name is the operator's to confirm at provisioning; nothing in the document depends on it.
D9_PERMISSION_SET_NAME = "SignalNestD9ReadbackROVerify"

# The four role reads the readback takes on the two task roles. Each is also in IAM_READS above;
# they are restated because this document is scoped to two roles, not to the eight plus the
# reserved roles, and iam:ListRoleTags answers no readback question.
D9_ROLE_READS = {
    "iam:ListRolePolicies": "are the inline policy names exactly the expected set",
    "iam:GetRolePolicy": "does each inline document match the approved digest",
    "iam:ListAttachedRolePolicies": "is any managed policy attached to the role",
    "iam:GetRole": "does the role carry the reviewed permissions boundary",
}
# The boundary's live default version, proven by digest before it is passed to the simulation.
# iam:GetPolicyVersion is authorized on the POLICY ARN (IAM has no per-version resource).
D9_BOUNDARY_READS = {
    "iam:GetPolicy": "which version of the boundary policy is the default",
    "iam:GetPolicyVersion": "does the live default version match the reviewed render",
}
# Read-level: it returns AWS's evaluation of the simulated role's policies and changes nothing.
# It DISCLOSES that role's permissions, which is why it is granted on two exact roles and fenced
# off every other principal by a Deny that does not expire.
D9_SIMULATION_READS = {
    "iam:SimulatePrincipalPolicy": "does AWS allow the D-9 actions to the role, and nothing wider",
}
D9_ALL_ACTIONS = sorted({*CALLER_READS, *D9_ROLE_READS, *D9_BOUNDARY_READS,
                         *D9_SIMULATION_READS, *AUDIT_READS})

# Exactly the API task role and the worker task role, by the identity module's own names. Not the
# eight module roles, not a prefix, not a wildcard.
D9_API_TASK_ROLE_NAME = f"{identity.PREFIX}-api-task"
D9_WORKER_TASK_ROLE_NAME = f"{identity.PREFIX}-worker-task"
D9_TASK_ROLE_ARNS = [identity.iam_role_arn(n)
                     for n in (D9_API_TASK_ROLE_NAME, D9_WORKER_TASK_ROLE_NAME)]


def readonly_verifier_policy(expiry: str, *, issuance: str | None = None) -> dict:
    """Reads expire. There is no Deny with a date condition — denies are permanent."""
    # GATE 4N-I19, ADV-A. The window must be AUTHORIZED, not merely well-formed. Gate 4N-I17
    # showed a 2099 stamp generating cleanly with the whole suite green; this call is what
    # makes an unbounded or already-expired window fail BEFORE any policy output exists.
    import expiry_authorization

    expiry_authorization.authorize(
        issuance=issuance if issuance is not None else expiry_authorization.ACTIVE_ISSUANCE_UTC,
        expiry=expiry, purpose="readonly_verifier")

    if not expiry or "<" in expiry:
        raise ValueError(f"refusing to stamp a placeholder expiry: {expiry!r}")

    def expiring(extra: dict | None = None) -> dict:
        condition = {"DateLessThan": {"aws:CurrentTime": expiry}}
        for key, value in (extra or {}).items():
            condition.setdefault(key, {}).update(value)
        return condition

    offenders = {}
    for action in ALL_ACTIONS:
        result = action_classifier.classify(action)
        if not result["is_read_only"]:
            offenders[action] = result["categories"]
    if offenders:
        raise ValueError(
            "the read-only verifier was given non-read actions: "
            + ", ".join(f"{a} {cats}" for a, cats in sorted(offenders.items())))

    document = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "VerifierCallerIdentity",
                "Effect": "Allow",
                "Action": sorted(CALLER_READS),
                "Resource": "*",
                "Condition": expiring(),
            },
            {
                # RESIDUAL, stated: Resource "*" because the Identity Center instance and
                # permission-set ARNs are not recoverable without an unauthorized live call.
                "Sid": "VerifierIdentityCentreReadsUnscopedResidual",
                "Effect": "Allow",
                "Action": sorted(IDENTITY_CENTRE_READS),
                "Resource": "*",
                "Condition": expiring(REGION_CONDITION),
            },
            {
                "Sid": "VerifierRoleReadsExact",
                "Effect": "Allow",
                "Action": sorted(IAM_READS),
                "Resource": TARGET_ROLE_ARNS + [RESERVED_SSO_ROLE_GLOB,
                                                RESERVED_SSO_ROLE_GLOB_REGION_COMPAT],
                "Condition": expiring(),
            },
            {
                # iam:ListRoles does not accept a resource scope: the question "is the
                # inventory exactly the expected set" is account-wide by construction.
                "Sid": "VerifierRoleInventoryStar",
                "Effect": "Allow",
                "Action": sorted(IAM_STAR_READS),
                "Resource": "*",
                "Condition": expiring(),
            },
            {
                # cloudtrail:LookupEvents is likewise not resource-scopable.
                "Sid": "VerifierAuditLookupStar",
                "Effect": "Allow",
                "Action": sorted(AUDIT_READS),
                "Resource": "*",
                "Condition": expiring(REGION_CONDITION),
            },
            {
                # PERMANENT. No date condition: a Deny that expires is not a Deny.
                #
                # GATE 4N-I19, AWS-1: THIS DENY IS DEFENCE IN DEPTH ONLY AND IS NOT THE
                # DECISIVE CONTROL. Its NotAction is computed from ALL_ACTIONS — the union of
                # this policy's own Allow sets — so anything added to the Allow is
                # automatically exempted here. Gate 4N-I17 executed that escalation: adding
                # sso:GetRoleCredentials produced an internally consistent policy that
                # evaluated EXPLICIT_ALLOW. The decisive check is the independently authored
                # ceiling enforced below, which shares no ancestor with this list.
                "Sid": "VerifierDenyEveryMutation",
                "Effect": "Deny",
                "NotAction": ALL_ACTIONS,
                "Resource": "*",
            },
        ],
    }

    # THE DECISIVE CHECK. Compared against tests/fixtures/readonly-verifier-ceiling.json, which
    # is authored from what this permission set is FOR and is not derived from the Allow list,
    # the Deny list, the classifier output or any candidate artifact. Widening the Allow and
    # the generated Deny together still fails here.
    import verifier_ceiling

    verifier_ceiling.require_within_ceiling(document)
    return document


def d9_readback_verifier_policy(expiry: str, *, issuance: str | None = None) -> dict:
    """The D-9 readback verifier's document. Reads expire; the two Denies do not.

    A separate document from `readonly_verifier_policy`, which this function neither calls nor
    changes. It is held to the same three controls: the authorized window, the fail-closed
    classification of every action, and the independently authored ceiling.
    """
    import expiry_authorization

    # The same purpose as the role-bootstrap verifier: the purpose selects the bound on a
    # temporary read-only verifier's window, and this is one.
    expiry_authorization.authorize(
        issuance=issuance if issuance is not None else expiry_authorization.ACTIVE_ISSUANCE_UTC,
        expiry=expiry, purpose="readonly_verifier")

    if not expiry or "<" in expiry:
        raise ValueError(f"refusing to stamp a placeholder expiry: {expiry!r}")

    # The two roles must be roles the composition manages, under the names the identity module
    # gives them. A rename there must stop generation here, not silently grant a simulation on a
    # role name nothing owns.
    for name in (D9_API_TASK_ROLE_NAME, D9_WORKER_TASK_ROLE_NAME):
        if name not in identity.MODULE_IAM_ROLE_NAMES:
            raise ValueError(f"{name!r} is not a module role in signalnest_identity; the D-9 "
                             "readback verifier is scoped to the API and worker task roles")
    if len(set(D9_TASK_ROLE_ARNS)) != 2 or any("*" in arn or "?" in arn
                                               for arn in D9_TASK_ROLE_ARNS):
        raise ValueError("the D-9 readback verifier is scoped to exactly two exact role ARNs; "
                         f"got {D9_TASK_ROLE_ARNS!r}")
    # The scope is these two roles, not merely "two exact ARNs". The pair is derived here from
    # the identity module and the statements below are built from this local value, so a module
    # list naming two other principals (other module roles, a reserved role, another account, a
    # user or a group) stops generation instead of moving the simulation scope.
    api_task_arn = identity.iam_role_arn(f"{identity.PREFIX}-api-task")
    worker_task_arn = identity.iam_role_arn(f"{identity.PREFIX}-worker-task")
    task_role_arns = [api_task_arn, worker_task_arn]
    if list(D9_TASK_ROLE_ARNS) != task_role_arns:
        raise ValueError("the D-9 readback verifier is scoped to exactly two exact role ARNs, "
                         "the API task role and the worker task role; "
                         f"got {D9_TASK_ROLE_ARNS!r}")

    offenders = {}
    for action in D9_ALL_ACTIONS:
        result = action_classifier.classify(action)
        if not result["is_read_only"]:
            offenders[action] = result["categories"]
    if offenders:
        raise ValueError(
            "the D-9 readback verifier was given non-read actions: "
            + ", ".join(f"{a} {cats}" for a, cats in sorted(offenders.items())))

    def expiring(extra: dict | None = None) -> dict:
        condition = {"DateLessThan": {"aws:CurrentTime": expiry}}
        for key, value in (extra or {}).items():
            condition.setdefault(key, {}).update(value)
        return condition

    document = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "D9VerifierCallerIdentity",
                "Effect": "Allow",
                "Action": sorted(CALLER_READS),
                "Resource": "*",
                "Condition": expiring(),
            },
            {
                "Sid": "D9VerifierTaskRoleReadsExact",
                "Effect": "Allow",
                "Action": sorted(D9_ROLE_READS),
                "Resource": list(task_role_arns),
                "Condition": expiring(),
            },
            {
                "Sid": "D9VerifierBoundaryPolicyReadsExact",
                "Effect": "Allow",
                "Action": sorted(D9_BOUNDARY_READS),
                "Resource": identity.BOUNDARY_POLICY_ARN,
                "Condition": expiring(),
            },
            {
                "Sid": "D9VerifierSimulateTaskRolesExact",
                "Effect": "Allow",
                "Action": sorted(D9_SIMULATION_READS),
                "Resource": list(task_role_arns),
                "Condition": expiring(),
            },
            {
                # cloudtrail:LookupEvents is not resource-scopable (as in the document above).
                "Sid": "D9VerifierAuditLookupStar",
                "Effect": "Allow",
                "Action": sorted(AUDIT_READS),
                "Resource": "*",
                "Condition": expiring(REGION_CONDITION),
            },
            {
                # PERMANENT. The simulation is fenced to the two task roles whatever else is ever
                # attached to this permission set: a simulation of any other principal is an
                # explicit Deny, not merely something this document does not grant.
                "Sid": "D9VerifierDenySimulationOutsideTaskRoles",
                "Effect": "Deny",
                "Action": sorted(D9_SIMULATION_READS),
                "NotResource": list(task_role_arns),
            },
            {
                # PERMANENT, and DEFENCE IN DEPTH ONLY, exactly as in the document above: the
                # NotAction is computed from this document's own Allow sets. The decisive check
                # is the independently authored ceiling enforced below.
                "Sid": "D9VerifierDenyEveryMutation",
                "Effect": "Deny",
                "NotAction": D9_ALL_ACTIONS,
                "Resource": "*",
            },
        ],
    }

    import verifier_ceiling

    verifier_ceiling.require_within_ceiling(document)
    return document


def canonical(policy: dict) -> str:
    return json.dumps(policy, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def policy_hash(policy: dict) -> str:
    return hashlib.sha256(canonical(policy).encode()).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--expiry", required=True,
                        help="ISO-8601 UTC expiry; there is deliberately NO default")
    # GATE 4N-I19, ADV-A: issuance travels WITH the expiry. A window is authorized as a pair,
    # never as a lone endpoint, so the CLI cannot express an unbounded one.
    parser.add_argument("--issuance", default=None,
                        help="ISO-8601 UTC issuance; defaults to the reviewed active pair")
    parser.add_argument("--json", action="store_true")
    # The default is the role-bootstrap document, so the invocation that existed before the
    # second document was added prints exactly what it printed before.
    parser.add_argument("--emit", choices=["role-bootstrap", "d9-readback"],
                        default="role-bootstrap",
                        help="which verifier document to generate (default: role-bootstrap)")
    args = parser.parse_args()
    if args.emit == "d9-readback":
        policy = d9_readback_verifier_policy(args.expiry, issuance=args.issuance)
        name, actions = D9_PERMISSION_SET_NAME, D9_ALL_ACTIONS
    else:
        policy = readonly_verifier_policy(args.expiry, issuance=args.issuance)
        name, actions = PERMISSION_SET_NAME, ALL_ACTIONS
    if args.json:
        print(json.dumps(policy, indent=2, ensure_ascii=True))
    else:
        print(f"  permission set : {name}")
        print(f"  actions        : {len(actions)} (all reads)")
        print(f"  canonical hash : {policy_hash(policy)}")
        print("READONLY VERIFIER POLICY: generated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
