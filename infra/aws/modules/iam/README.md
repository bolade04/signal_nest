# Module: `iam` (implemented — offline-validated only, root-composed)

## 1. Purpose
Least-privilege IAM identity plane for the staging compute plane: the **four
ECS-consumed roles** locked by `docs/operations/aws-staging-iac-plan.md` §26.8 —
one shared **ECS task execution role** plus three distinct **application task
roles** (API, worker, migration). Implemented and offline-validated; ~~**no
role exists in AWS** and nothing is provisioned~~ *(struck 2026-10-13: accurate when written on 2026-07-24; stale since 2026-07-27 — see the notice)*. The module **is root-composed**
(wired in `infra/aws/main.tf` by the root-composition tranche, PR #120;
composition is configuration only).

> **Live-state notice (2026-10-13 read-only observation; `P6-GOV-1`).** All five roles of §2 were present — the execution role (last used 2026-07-28), the API, worker and migration task roles (never used) and the CI image-publisher role (last used 2026-07-29T06:18Z, matching the last observed image pushes) — each with a permissions boundary attached, which CloudTrail dates to 2026-08-13 (an out-of-band boundary bootstrap, not this module's HCL; the boundary is supplied through the root `role_permissions_boundary_arn` input). The roles' policy documents were not re-read on 2026-10-13, so whether the live inline policies equal this module's rendering is not established by that read. The 2026-07-28 reference refresh read them as already existing (`../../operator-closure-contract.json`). Each fact here is a snapshot of 2026-10-13; current state is not recorded here. Root composition (`main.tf`) is configuration only and establishes neither provisioning nor deployment; the dated observations above are what establish existence, and nothing here establishes successful operation.

## 2. Implemented AWS scope (eight ECS-role resources + up to two publisher-role resources)
- `aws_iam_role.execution` — `<name_prefix>-ecs-execution`, trust
  `ecs-tasks.amazonaws.com` (all four roles add an `aws:SourceAccount`
  condition against the deploying account — confused-deputy guard).
- `aws_iam_role_policy.execution` — inline least-privilege policy:
  1. `ecr:GetAuthorizationToken` at `Resource: "*"` — the **single documented
     wildcard exception** (AWS supports this action only at `*`);
  2. `ecr:BatchCheckLayerAvailability`/`GetDownloadUrlForLayer`/`BatchGetImage`
     scoped to the two application repository ARNs (`registry -> iam`);
  3. `logs:CreateLogStream`/`logs:PutLogEvents` scoped to the **deterministic**
     prefix `/ecs/<name_prefix>-*` (account/region/partition resolved by data
     source at plan time; **no `logs:CreateLogGroup`** — `ecs` owns the three
     log groups and `awslogs-create-group` is disabled, §26.9);
  4. `secretsmanager:GetSecretValue` scoped to exactly the four container ARNs
     (`secrets -> iam`);
  5. `kms:Decrypt` scoped to exactly the secrets CMK, conditioned on
     `kms:ViaService = secretsmanager.<region>.amazonaws.com`.
- `aws_iam_role.api_task` + `aws_iam_role_policy.app_s3["api"]` — API task role
  with the application-bucket S3 policy, **plus (6B-4C, founder decision FD-1)
  `aws_iam_role_policy.api_ses_send`** — the transactional-mail send grant:
  `ses:SendEmail` on **exactly one** identity ARN, the sending **domain** identity
  named by `mail_sending_identity_domain`
  (`arn:<partition>:ses:<region>:<account>:identity/<domain>`, composed from data
  sources at plan time), conditioned on `ses:FromAddress` **equal to the one bare
  From address** `mail_from_address` and `ses:ApiVersion = "2"` (the SES v2 API the
  client calls). No `ses:SendRawEmail`, no `identity/*`, no configuration-set
  resource, no recipient identities, no `ses:FromDisplayName` condition (the display
  name is a separate header and a separate decision — runtime contract §F). The
  policy name is pinned (`<name_prefix>-api-ses-send`): renaming or removing an
  inline policy needs `iam:DeleteRolePolicy`, which no repository principal holds.
  A precondition refuses a From address outside the identity domain before any plan.
  The SES identity and its DKIM records are created **out of band**, never here.
- `aws_iam_role.worker_task` + `aws_iam_role_policy.app_s3["worker"]` — worker
  task role with the same application-bucket S3 policy.
- `aws_iam_role.migration_task` — **intentionally empty** (no attached policy):
  migration code calls no AWS API; its DB access is network + execution-role
  secret injection (§26.8).
- `aws_iam_role.ci_publisher` + `aws_iam_role_policy.ci_publisher` — the
  **CI image-publisher role** (GitHub OIDC → ECR push, INFRA-9 execution-path
  tranche), created **only when `github_oidc_provider_arn` is supplied**
  (`count = provider_arn == null ? 0 : 1`). Trust: `sts:AssumeRoleWithWebIdentity`
  restricted to `aud = sts.amazonaws.com` **and**
  `sub = repo:bolade04/signal_nest:environment:staging` (repo + protected
  environment — blocks pull-request/fork execution). Policy: least privilege —
  `ecr:GetAuthorizationToken` at `Resource:"*"` (the same single documented
  exception) plus push/read-back actions
  (`BatchCheckLayerAvailability`/`InitiateLayerUpload`/`UploadLayerPart`/
  `CompleteLayerUpload`/`PutImage`/`BatchGetImage`/`DescribeImages`) scoped to
  exactly the two application repository ARNs. **No** ECS, IAM, Secrets Manager,
  RDS, or any other permission — this role can only push images. The account-wide
  OIDC **provider** is consumed, never created (external prerequisite).

The S3 policy mirrors the executable client exactly
(`apps/api/app/infra/storage.py`: `put_object`/`get_object`/`head_object`/
`delete_object`/`head_bucket`/presigned `get_object`): `s3:ListBucket` on the
bucket ARN plus `s3:GetObject`/`s3:PutObject`/`s3:DeleteObject` on
`<bucket_arn>/*`. No `s3:*`, no ACL/policy mutation, no cross-bucket access.
*(Added 2026-11-28, Phase 7A D-9:)* object erasure and the media purge also call the adapter's `list_object_versions`, `list_multipart_uploads`, `delete_version` and `abort_multipart_upload`, so the same policy carries `AppBucketVersionAndUploadListing` (`s3:ListBucketVersions` + `s3:ListBucketMultipartUploads` on the bucket ARN) and `AppBucketVersionAndUploadRemoval` (`s3:DeleteObjectVersion` + `s3:AbortMultipartUpload` on `<bucket_arn>/*`). Organization and account deletion reach these calls with media disabled, so the grant must be applied and verified on both deployed roles before the first S3-backed deployment of a build that contains the M0-A0 adapter.
*(Added 2026-10-18, P6-CI-6:)* the bucket is SSE-KMS with the secrets CMK, so the same policy carries `AppBucketKmsViaS3Only`: `kms:GenerateDataKey` + `kms:Decrypt` on exactly `kms_key_arn`, conditioned on **both** `kms:ViaService = s3.<region>.amazonaws.com` and `kms:EncryptionContext:aws:s3:arn = <bucket_arn>` (S3's context with a Bucket Key). AWS documents `GenerateDataKey` for `PutObject` and `Decrypt` for `GetObject`; the presigned GET runs with the role's credentials. The roles cannot call KMS directly or through Secrets Manager. `app_bucket_kms_scope.tftest.hcl` pins the rendering.

## 3. Out of scope
*[Updated 2026-07-24, INFRA-9 execution-path tranche: the CI image-publisher
role moved OUT of this list and INTO §2 — it is now authored here (see §2),
superseding the earlier "CI-OIDC deployment role ... INFRA-5" deferral (INFRA-5
authored only the workflow + prose spec).]* The account-wide GitHub Actions
**OIDC provider** resource itself (consumed via `github_oidc_provider_arn`,
never created here — an external prerequisite); **operator/observer/break-glass**
human roles (trust boundaries not yet designed — a later, separately authorized
tranche); secret material
(`secrets`); any resource the roles grant access to (owned by their modules);
IAM database authentication (not implemented — no RDS/Redis IAM permission
exists, §26.8).

## 4. Upstream dependencies (all producer outputs EXIST; §26.15)
Producer → `iam`: `secrets` (`secret_arns`, `kms_key_arn`), `storage`
(`bucket_arn` — singular), `registry` (`repository_arns`).
`data_sql`/`data_cache` produce **no** `iam` input — RDS/Redis socket access is
a network/credential matter, not an IAM permission by default. `iam` consumes
**no** ECS or observability output: the execution-role Logs policy is scoped to
the deterministic `/ecs/<name_prefix>-*` prefix built from `name_prefix`,
breaking the `iam -> observability -> ecs -> iam` cycle. One-way `iam -> ecs`.
See `docs/operations/aws-staging-iac-plan.md` §26.8/§26.15.

## 5. Inputs (implemented)
`name_prefix` (≤48 chars so every derived role name fits IAM's 64-char limit),
`secret_arns` (map, from `secrets`), `kms_key_arn` (from `secrets`),
`bucket_arn` (from `storage` — singular; the `storage` module outputs exactly
one `bucket_arn`), `repository_arns` (map, from `registry`),
`mail_sending_identity_domain` and `mail_from_address` (6B-4C; root variables
supplied via a git-ignored `*.tfvars` — a bare FQDN and one bare address at it;
no real domain or address is committed). ARN inputs are
statically validated for the expected service prefix. No `log_group_arns` input
(removed by §26.8). No `tags` input (root provider `default_tags`; this module
adds only per-resource `Name` tags).

## 6. Outputs (five)
`execution_role_arn`, `api_task_role_arn`, `worker_task_role_arn`,
`migration_task_role_arn` (the four ECS-consumed ARNs), plus
`ci_publisher_role_arn` (the CI image-publisher role ARN, or **null** when the
publisher role is uncreated). The `ecs` module consumes the four task-role
ARNs; the publisher ARN is consumed by no module — the operator sets it as the
`staging-publish.yml` workflow's `AWS_STAGING_PUBLISH_ROLE_ARN` environment
variable.

## 7. Security boundaries
No long-lived keys; image publishing via GitHub OIDC (trust design specified by
INFRA-5, HCL authored here — §2/§3). The CI publisher role can only push to the
two application repositories (least privilege; no ECS/IAM/secrets/RDS). Application
containers never receive execution-role credentials. **Execution role:** ECR
retrieval, prefix-scoped log delivery, retrieval of only the referenced secret
ARNs, `kms:Decrypt` only on the secrets CMK via Secrets Manager. **Application
task roles:** only the AWS API calls the code actually makes — S3 for API and
worker (proven use; *(2026-10-18, P6-CI-6)* plus the S3-scoped `kms:GenerateDataKey`/`kms:Decrypt` on the secrets CMK that SSE-KMS requires), and `ses:SendEmail` for the **API only** (the mail seam is
reached solely from the auth routes in the API process; the worker never imports
it), scoped to one identity ARN and one From address — **no** RDS/Redis IAM
permission, **no** ECR/Logs-driver/secret-injection permission; migration task
role empty. All
policies are resource-scoped by ARN or deterministic name prefix; the only
`Resource: "*"` is `ecr:GetAuthorizationToken`. Trust policies are limited to
`ecs-tasks.amazonaws.com` with an `aws:SourceAccount` condition. No ARN,
account id, or credential is committed — account/region/partition enter only
through data sources at plan time.

## 8. Staging-only assumptions
Roles scoped to staging resources only; single account; break-glass and human
roles deferred (§3). Data sources (`aws_partition`/`aws_region`/
`aws_caller_identity`) are read at plan/apply time only — offline `tofu
validate` does not contact AWS.

## 9. Scope boundaries (this tranche)
Implemented and **root-composed** (wired in root `main.tf` by the later
root-composition tranche)~~, but **unprovisioned** and **inactive**. No AWS
access, no live role, no policy attachment to any existing principal~~ *(struck 2026-10-13: accurate when last edited on 2026-07-24 (UTC); stale since 2026-07-27 — the roles were observed on 2026-10-13, see the §1 notice; "inactive" in the sense of no running workload still matched that observation)*. Offline
validation only (`tofu fmt` / `init -backend=false` / `validate` with the
committed root lockfile, backend disabled, AWS credentials suppressed). ~~GitHub
CI does not independently validate HCL (its five jobs are
application/integration checks)~~ *(stale since 2026-07-29 — the sixth job, *Revision reader (unit, IaC contract, in-image)*, runs `tofu validate`, the root wiring check and the offline `tofu test` suites; `.github/workflows/ci.yml`)*; HCL correctness rests on the offline harness,
static validations, and independent review.

## 10. Owning tranche
Implemented by the INFRA-4 `iam` module resource-definition tranche;
root-composed by the INFRA-4 root-composition tranche. The CI image-publisher
role HCL was added by the INFRA-9 execution-path tranche (specified by INFRA-5
in `docs/operations/staging-publish-workflow.md` §4; created only when
`github_oidc_provider_arn` is supplied). Any live `plan`/`apply` (INFRA-9), the
account-wide OIDC provider creation, and the operator/observer/break-glass roles are later,
separately authorized tranches.
