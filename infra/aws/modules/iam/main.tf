
# THE derivation. Every role in this module reads local.effective_permissions_boundary, so a
# role cannot bypass the mode by consuming the ARN directly — and the boundary cannot vanish
# because an ARN happened to be null: in "required" mode a null ARN fails the precondition
# below instead of silently producing an unbounded role.
locals {
  boundary_enforced = var.role_boundary_mode == "required"

  effective_permissions_boundary = (
    local.boundary_enforced ? var.role_permissions_boundary_arn : null
  )

  # GATE 4N-I16 PHASE B. The SAME authoritative state model the revision_reader module uses.
  # Both modules classify identically so a reviewer reads one contract, not two.
  boundary_state = (
    var.role_boundary_mode == "required" && var.role_permissions_boundary_arn != null
    ? "BOUNDARY_ENFORCED"
    : (var.role_boundary_mode == "disabled" && var.role_permissions_boundary_arn == null
      ? "UNBOUNDED_DARK_STATE"
    : "INVALID_PARTIAL_BOOTSTRAP")
  )
}

# Fail at PLAN time, before any resource is touched. Gate 4N-I7 showed that a null ARN
# against bounded deployed roles plans REMOVAL with no error at all.
# GATE 4N-I16. Separate resources per axis so `expect_failures` attributes the failure to the
# axis under test. See the matching comment in modules/revision_reader/iam.tf.

# AXIS 1 — coherent state. Subsumes the old required+null check AND adds the case Gate
# 4N-I15 missed entirely: mode "disabled" carrying a non-null ARN, which reads as protected
# and deploys unbounded.
resource "terraform_data" "boundary_state_coherence" {
  lifecycle {
    precondition {
      condition     = local.boundary_state != "INVALID_PARTIAL_BOOTSTRAP"
      error_message = "Incoherent boundary state. role_boundary_mode = \"required\" requires a non-null role_permissions_boundary_arn — a null ARN in required mode plans REMOVAL of the boundary from every deployed role. role_boundary_mode = \"disabled\" requires role_permissions_boundary_arn = null — a non-null ARN under disabled mode is not a boundary, because the roles consume the mode-derived value."
    }
  }
}

# AXIS 2 — identity of the ceiling.
resource "terraform_data" "boundary_mode_precondition" {
  lifecycle {
    # GATE 4N-I16: this axis owns the IDENTITY of the ceiling, not its PRESENCE. The
    # null case is deliberately excused here because it belongs to the coherence axis —
    # without the excusal, regex() on a null returns false and this axis fires for a
    # required+null configuration, making the two axes indistinguishable to expect_failures
    # and letting a corrupted state classifier hide behind this one.
    precondition {
      condition     = !local.boundary_enforced || var.role_permissions_boundary_arn == null || can(regex("policy/signalnest-staging-role-boundary$", var.role_permissions_boundary_arn))
      error_message = "role_permissions_boundary_arn must name the reviewed boundary policy signalnest-staging-role-boundary."
    }
  }
}

# main.tf — staging IAM identity plane (INFRA-4 iam module)
#
# Owns the FOUR ECS-consumed IAM roles locked by aws-staging-iac-plan.md §26.8:
# one shared ECS task EXECUTION role plus three distinct APPLICATION task roles
# (API, worker, migration). `ecs` later consumes all four ARNs.
#
# It ALSO owns the CI image-publisher role (GitHub OIDC → ECR push), whose design
# was specified by INFRA-5 (staging-publish-workflow.md §4) and is authored here
# by the INFRA-9 execution-path tranche. This SUPERSEDES the earlier note that
# said "the CI-OIDC deployment role ... is INFRA-5" (INFRA-5 authored only the
# workflow + prose spec; the HCL lands here). The role is created ONLY when the
# caller supplies `github_oidc_provider_arn` (the account-wide OIDC provider is
# consumed, never created — it remains an external prerequisite). The
# operator/observer/break-glass human roles remain a later, separately designed
# tranche (their trust boundaries are not yet decided).
#
# CYCLE BREAK (§26.8): the execution-role CloudWatch Logs policy is scoped to the
# DETERMINISTIC name prefix /ecs/<name_prefix>-* built from `name_prefix` — this
# module never consumes an ECS or observability log-group output, so
# `iam -> ecs -> observability` stays one-way and acyclic. The account/region/
# partition segments of that ARN come from data sources resolved at plan time,
# never from committed literals; offline `tofu validate` does not contact AWS
# (data sources are not read during validate).
#
# LEAST PRIVILEGE (§26.8, runtime-contract §E):
# - Execution role: ECR image retrieval (scoped to the two application
#   repositories), CloudWatch Logs stream creation + delivery (prefix-scoped; NO
#   logs:CreateLogGroup — `ecs` owns the log groups and awslogs-create-group is
#   disabled), secretsmanager:GetSecretValue on exactly the four referenced
#   container ARNs, and kms:Decrypt on exactly the secrets CMK via Secrets
#   Manager. The single documented `Resource: "*"` exception is
#   ecr:GetAuthorizationToken, which AWS supports only at "*".
# - API/worker task roles: only the S3 calls the application code actually makes
#   (apps/api/app/infra/storage.py: put_object/get_object/head_object/
#   delete_object/head_bucket/presigned get_object), scoped to the single
#   application bucket, plus — since P6-CI-6 made the bucket SSE-KMS with the
#   secrets CMK — kms:GenerateDataKey/kms:Decrypt on that key ONLY via S3 and ONLY
#   for this bucket's encryption context. No RDS/Redis IAM permission (socket
#   access is a network/credential matter), no ECR/Logs-driver/secret-injection
#   permission, and no direct KMS use.
# - Migration task role: EMPTY (no attached policy) — migration code calls no
#   AWS API; DB access is network+credential, and its secrets are injected by
#   the execution role.
# Application containers never receive execution-role credentials.
#
# No `provider "aws"` block is declared; `versions.tf` declares only the provider
# SOURCE per the sibling-module convention. Tagging is the root provider's
# `default_tags`; this module adds only the conventional per-resource `Name` tag.
# No account id, secret value, credential, or real ARN is committed.

data "aws_partition" "current" {}
data "aws_region" "current" {}
data "aws_caller_identity" "current" {}

locals {
  # Deterministic log-group ARN prefix (§26.8): /ecs/<name_prefix>-* in the
  # deploying account/region. Matches the three ecs-owned groups
  # (/ecs/<name_prefix>-{api,worker,migration}) without consuming their outputs.
  log_group_arn_prefix = "arn:${data.aws_partition.current.partition}:logs:${data.aws_region.current.region}:${data.aws_caller_identity.current.account_id}:log-group:/ecs/${var.name_prefix}-*"

  # Trust policy shared by all four roles: only ECS tasks in THIS account may
  # assume them (aws:SourceAccount guards against the confused-deputy problem).
  ecs_tasks_trust = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "EcsTasksAssume"
      Effect    = "Allow"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
      Action    = "sts:AssumeRole"
      Condition = {
        StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.current.account_id }
      }
    }]
  })

  # The two application task roles that hold the S3 workload policy. The
  # migration role is deliberately absent (empty role, no policy).
  s3_workload_roles = {
    api    = aws_iam_role.api_task.id
    worker = aws_iam_role.worker_task.id
  }
}

# --- Shared ECS task execution role ----------------------------------------------
resource "aws_iam_role" "execution" {
  name                 = "${var.name_prefix}-ecs-execution"
  permissions_boundary = local.effective_permissions_boundary
  description          = "Shared ECS task execution role for ${var.name_prefix}: ECR pull, prefix-scoped log delivery, referenced-secret retrieval. Application containers never receive these credentials."
  assume_role_policy   = local.ecs_tasks_trust

  tags = {
    Name = "${var.name_prefix}-ecs-execution"
  }
}

resource "aws_iam_role_policy" "execution" {
  name = "${var.name_prefix}-ecs-execution"
  role = aws_iam_role.execution.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        # AWS supports ecr:GetAuthorizationToken only at Resource "*" — the
        # smallest documented exception (§26.8), not a blanket wildcard.
        Sid      = "EcrAuthTokenOnly"
        Effect   = "Allow"
        Action   = ["ecr:GetAuthorizationToken"]
        Resource = "*"
      },
      {
        Sid    = "EcrPullApplicationImages"
        Effect = "Allow"
        Action = [
          "ecr:BatchCheckLayerAvailability",
          "ecr:GetDownloadUrlForLayer",
          "ecr:BatchGetImage",
        ]
        Resource = sort(values(var.repository_arns))
      },
      {
        # Stream creation + event delivery into the ecs-owned deterministic
        # groups only. NO logs:CreateLogGroup: groups must pre-exist (§26.9).
        Sid    = "LogsDeliverToEcsPrefix"
        Effect = "Allow"
        Action = [
          "logs:CreateLogStream",
          "logs:PutLogEvents",
        ]
        Resource = [
          local.log_group_arn_prefix,
          "${local.log_group_arn_prefix}:*",
        ]
      },
      {
        Sid      = "SecretsReadReferencedContainers"
        Effect   = "Allow"
        Action   = ["secretsmanager:GetSecretValue"]
        Resource = sort(values(var.secret_arns))
      },
      {
        # Decrypt only the secrets CMK, and only when Secrets Manager in this
        # region is doing the decrypting on the role's behalf.
        Sid      = "KmsDecryptSecretsCmkViaSecretsManager"
        Effect   = "Allow"
        Action   = ["kms:Decrypt"]
        Resource = var.kms_key_arn
        Condition = {
          StringEquals = {
            "kms:ViaService" = "secretsmanager.${data.aws_region.current.region}.amazonaws.com"
          }
        }
      },
    ]
  })
}

# --- API task role ----------------------------------------------------------------
resource "aws_iam_role" "api_task" {
  permissions_boundary = local.effective_permissions_boundary
  name                 = "${var.name_prefix}-api-task"
  description          = "API application task role for ${var.name_prefix}: application-bucket S3 access only. No secret, ECR, logs-driver, RDS, or Redis IAM permission."
  assume_role_policy   = local.ecs_tasks_trust

  tags = {
    Name = "${var.name_prefix}-api-task"
  }
}

# --- Worker task role -------------------------------------------------------------
resource "aws_iam_role" "worker_task" {
  permissions_boundary = local.effective_permissions_boundary
  name                 = "${var.name_prefix}-worker-task"
  description          = "Worker application task role for ${var.name_prefix}: application-bucket S3 access only. No secret, ECR, logs-driver, RDS, or Redis IAM permission."
  assume_role_policy   = local.ecs_tasks_trust

  tags = {
    Name = "${var.name_prefix}-worker-task"
  }
}

# --- Migration task role (deliberately empty) -------------------------------------
# Migration code calls no AWS API (§26.8): database access is network+credential
# (execution-role secret injection), so this role exists only because ECS requires
# a task role per definition and the migration workload must not share the
# API/worker S3 grant. No aws_iam_role_policy is attached.
resource "aws_iam_role" "migration_task" {
  permissions_boundary = local.effective_permissions_boundary
  name                 = "${var.name_prefix}-migration-task"
  description          = "Migration one-shot task role for ${var.name_prefix}: intentionally empty (no attached policy) - migration code calls no AWS API."
  assume_role_policy   = local.ecs_tasks_trust

  tags = {
    Name = "${var.name_prefix}-migration-task"
  }
}

# --- Application-bucket S3 policy (API + worker only) ------------------------------
# Actions mirror the executable client exactly (apps/api/app/infra/storage.py):
# head_bucket -> s3:ListBucket on the bucket; put_object/get_object/head_object/
# delete_object and presigned get_object -> object-level Get/Put/Delete on
# bucket/*. No s3:* wildcard, no cross-bucket access, no ACL/policy mutation.
#
# KMS (P6-CI-6, operator decision 2026-10-18): the bucket's default encryption is
# SSE-KMS with the secrets CMK (the only key the live role boundary lets these roles
# use). AWS documents that PutObject needs kms:GenerateDataKey and GetObject (including
# a presigned GET, which runs with this role's credentials) needs kms:Decrypt; nothing
# else is granted. Both conditions are required together: kms:ViaService confines use
# to S3 in this region, and the encryption-context key confines it to THIS bucket —
# with the S3 Bucket Key on (storage module), S3's encryption context is the bucket
# ARN. The role therefore cannot call KMS directly, cannot use the key through Secrets
# Manager (whose requests carry neither value), and cannot decrypt any other bucket's
# objects with it. KNOWN DETECTOR GAP (review FREEZE-1, permissions lane F3): the repo's
# dead-grant table scripts/iam_eval.py ACTION_CONDITION_KEYS lists only kms:ViaService for
# these two actions, so its validate_policy calls this statement "can never match". AWS
# documents kms:EncryptionContext:<key> for both; NEVER "fix" that report by dropping the
# context condition — that widens the grant to every SSE-KMS bucket under the secrets key.
# Registering the key needs a review record (the table is review-pinned). Removing this
# statement leaves objects already written under the key unreadable to the application
# until they are re-encrypted in place (reverting the bucket default alone changes only
# new objects).
resource "aws_iam_role_policy" "app_s3" {
  for_each = local.s3_workload_roles

  name = "${var.name_prefix}-${each.key}-app-s3"
  role = each.value

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "AppBucketProbe"
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = var.bucket_arn
      },
      {
        Sid    = "AppBucketObjects"
        Effect = "Allow"
        Action = [
          "s3:GetObject",
          "s3:PutObject",
          "s3:DeleteObject",
        ]
        Resource = "${var.bucket_arn}/*"
      },
      # Phase 7A D-9 (review W7A-REV-M0B r1, F-2): object erasure, the media purge and
      # their verification list every object version, delete marker and in-progress
      # multipart upload under an organization's prefix, then delete each version and
      # abort each upload (apps/api/app/privacy/object_erasure.py through the storage
      # adapter's list_object_versions / list_multipart_uploads / delete_version /
      # abort_multipart_upload). Organization deletion, and account deletion that deletes
      # an organization, reach this with the media feature disabled; without these four a
      # denied call makes every such deletion answer 503 object_erasure_incomplete. Two
      # bucket-level listings on the bucket ARN and two object-level removals on its
      # objects: no other bucket, no wildcard action, and no KMS use (none of the four
      # touches the key).
      {
        Sid    = "AppBucketVersionAndUploadListing"
        Effect = "Allow"
        Action = [
          "s3:ListBucketVersions",
          "s3:ListBucketMultipartUploads",
        ]
        Resource = var.bucket_arn
      },
      {
        Sid    = "AppBucketVersionAndUploadRemoval"
        Effect = "Allow"
        Action = [
          "s3:DeleteObjectVersion",
          "s3:AbortMultipartUpload",
        ]
        Resource = "${var.bucket_arn}/*"
      },
      {
        Sid    = "AppBucketKmsViaS3Only"
        Effect = "Allow"
        Action = [
          "kms:GenerateDataKey",
          "kms:Decrypt",
        ]
        Resource = var.kms_key_arn
        Condition = {
          StringEquals = {
            "kms:ViaService"                   = "s3.${data.aws_region.current.region}.amazonaws.com"
            "kms:EncryptionContext:aws:s3:arn" = var.bucket_arn
          }
        }
      },
    ]
  })
}

# --- API task role: SES v2 send grant (P6-AUTH-2 / 6B-4C, founder decision FD-1) ------
# Mirrors the executable client exactly (apps/api/app/infra/mail.py, SesMailSender.send):
# one `sesv2 SendEmail` call with FromEmailAddress, Destination.ToAddresses and
# Content.Simple. The mail seam is reached ONLY from the auth routes inside the API
# process (app/auth/mail_dispatch.py); the worker never imports it, so the grant is on
# the API task role ONLY (the worker carries the MAIL_* environment to boot, nothing
# more). Least privilege, all three axes:
#   Action    ses:SendEmail only — no ses:SendRawEmail (unused), no ses:* .
#   Resource  exactly ONE identity ARN, the sending DOMAIN identity
#             (arn:<partition>:ses:<region>:<account>:identity/<domain>, the format AWS
#             documents for sending identities) — no identity/* wildcard, no
#             configuration-set resource (none is configured), no recipient identities.
#   Condition ses:FromAddress must equal the ONE bare From address (AWS documents the
#             key as restricting the "From" address and ses:FromDisplayName as a separate
#             key for the display name; its FromAddress examples are bare addresses).
#             The client sends FromEmailAddress as `SignalNest <address>` (formataddr),
#             so the ASSUMPTION that SES populates ses:FromAddress with the bare address
#             is confirmed only by the authorized pre-E8 smoke send (E8 plan P6/S7): an
#             AccessDenied there (surfacing as error_class=provider_error) is the signal
#             to revisit this condition by a reviewed change — never by widening.
#             ses:ApiVersion must be "2" (the SES v2 API the client calls; AWS documents
#             this key and value). ses:FromDisplayName is deliberately NOT
#             conditioned: the display name is a separate header and a separate
#             decision, recorded in docs/operations/aws-staging-runtime-contract.md §F.
# The identity is created OUT OF BAND (never by this module) and its ARN is composed
# from data sources at plan time — no account id or real domain is committed. A From
# address outside the identity domain can never match both the Resource and the
# Condition, so the precondition below refuses it before any plan is produced.
locals {
  ses_sending_identity_arn = "arn:${data.aws_partition.current.partition}:ses:${data.aws_region.current.region}:${data.aws_caller_identity.current.account_id}:identity/${var.mail_sending_identity_domain}"
}

resource "aws_iam_role_policy" "api_ses_send" {
  name = "${var.name_prefix}-api-ses-send"
  role = aws_iam_role.api_task.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "SesV2SendFromApprovedIdentity"
        Effect   = "Allow"
        Action   = ["ses:SendEmail"]
        Resource = local.ses_sending_identity_arn
        Condition = {
          StringEquals = {
            "ses:FromAddress" = var.mail_from_address
            "ses:ApiVersion"  = "2"
          }
        }
      },
    ]
  })

  lifecycle {
    precondition {
      condition     = endswith(var.mail_from_address, "@${var.mail_sending_identity_domain}")
      error_message = "mail_from_address must be an address AT mail_sending_identity_domain: otherwise the identity Resource and the ses:FromAddress condition could never both match, and every send would be denied."
    }
  }
}

# --- CI image-publisher role (GitHub OIDC → ECR push, INFRA-9) ----------------------
# Authored per staging-publish-workflow.md §4. Created ONLY when the caller
# supplies github_oidc_provider_arn (the account-wide OIDC provider is consumed,
# never created — an external prerequisite). Trust is restricted to the exact
# SignalNest repository AND the protected `staging` environment (sub condition),
# blocking pull-request/fork execution; audience is the AWS STS default. Least
# privilege: ecr:GetAuthorizationToken at Resource "*" (the sole AWS-mandated
# exception, same as the execution role) plus the push/read-back actions scoped
# to exactly the two application repositories. No ECS, IAM, Secrets Manager,
# RDS, or any other permission — this role can only push images.
resource "aws_iam_role" "ci_publisher" {
  count = var.github_oidc_provider_arn == null ? 0 : 1

  name                 = "${var.name_prefix}-ci-publisher"
  permissions_boundary = local.effective_permissions_boundary

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "GitHubOidcStagingPublish"
        Effect    = "Allow"
        Principal = { Federated = var.github_oidc_provider_arn }
        Action    = "sts:AssumeRoleWithWebIdentity"
        Condition = {
          StringEquals = {
            "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
            "token.actions.githubusercontent.com:sub" = "repo:bolade04/signal_nest:environment:staging"
          }
        }
      },
    ]
  })

  tags = {
    Name = "${var.name_prefix}-ci-publisher"
  }
}

resource "aws_iam_role_policy" "ci_publisher" {
  count = var.github_oidc_provider_arn == null ? 0 : 1

  name = "${var.name_prefix}-ci-publisher-ecr"
  role = aws_iam_role.ci_publisher[0].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        # AWS supports ecr:GetAuthorizationToken only at Resource "*" — the one
        # documented exception, identical to the execution role's own pattern.
        Sid      = "EcrAuthToken"
        Effect   = "Allow"
        Action   = ["ecr:GetAuthorizationToken"]
        Resource = "*"
      },
      {
        # Push + digest read-back, scoped to exactly the two application repos.
        Sid    = "EcrPushToTwoRepos"
        Effect = "Allow"
        Action = [
          "ecr:BatchCheckLayerAvailability",
          "ecr:InitiateLayerUpload",
          "ecr:UploadLayerPart",
          "ecr:CompleteLayerUpload",
          "ecr:PutImage",
          "ecr:BatchGetImage",
          "ecr:DescribeImages",
        ]
        Resource = sort(values(var.repository_arns))
      },
    ]
  })
}
