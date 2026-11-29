# Live-value reconciliation pins — offline, fully mocked provider, no backend, no AWS call.
#
# A full plan of this root (read-only, 2026-11-29) proposed two in-place updates that change
# nothing anyone asked for, because the configuration did not state what the service holds:
#   - the DB parameter group: `rds.force_ssl` is "1" on both sides, but the service reports
#     the parameter's apply method as "pending-reboot" and the provider plans "immediate"
#     when the configuration names none;
#   - the Redis replication group: `snapshot_retention_limit` was fixed at the data_cache
#     module's default because the root did not pass the setting, so a var-file could not
#     state another value.
# This suite fails if the parameter block loses its value or its apply method, or if the
# data_cache module stops rendering the retention it is given. The root's half of the Redis
# wiring (variable -> module argument) is pinned textually by tests/test_staging_window.py and
# exercised by input_boundary.tftest.hcl: module resources are not addressable from a root run.
#
# Module-targeted runs (a `module` block) so the assertions can read each module's resource.

mock_provider "aws" {}

# --- data_sql: rds.force_ssl keeps value "1" and states apply_method "pending-reboot" ------
run "force_ssl_parameter_is_value_one_with_pending_reboot_apply_method" {
  command = plan

  module {
    source = "./modules/data_sql"
  }

  variables {
    name_prefix               = "signalnest-staging"
    vpc_id                    = "vpc-0123456789abcdef0"
    private_subnet_ids        = ["subnet-0123456789abcdef3", "subnet-0123456789abcdef4"]
    engine_version            = "16.4"
    database_name             = "synthetic"
    master_username           = "synthetic_admin"
    final_snapshot_identifier = "signalnest-staging-postgres-final"
  }

  assert {
    condition     = length(aws_db_parameter_group.this.parameter) == 1
    error_message = "the DB parameter group must set exactly one parameter (rds.force_ssl)"
  }

  assert {
    condition     = one([for p in aws_db_parameter_group.this.parameter : p.value if p.name == "rds.force_ssl"]) == "1"
    error_message = "rds.force_ssl must stay \"1\" (TLS in transit is enforced by this parameter)"
  }

  assert {
    condition     = one([for p in aws_db_parameter_group.this.parameter : p.apply_method if p.name == "rds.force_ssl"]) == "pending-reboot"
    error_message = "rds.force_ssl must state apply_method \"pending-reboot\" (the method the service reports; without it every plan proposes an update that changes no setting)"
  }
}

# --- data_cache: the retention the caller passes is the retention the group renders --------
run "redis_snapshot_retention_keeps_the_module_default_of_one" {
  command = plan

  module {
    source = "./modules/data_cache"
  }

  variables {
    name_prefix        = "signalnest-staging"
    vpc_id             = "vpc-0123456789abcdef0"
    private_subnet_ids = ["subnet-0123456789abcdef1", "subnet-0123456789abcdef2"]
    engine_version     = "7.1"
  }

  assert {
    condition     = aws_elasticache_replication_group.this[0].snapshot_retention_limit == 1
    error_message = "the data_cache module default for snapshot_retention_limit must stay 1"
  }
}

run "redis_snapshot_retention_of_zero_is_rendered_when_passed" {
  command = plan

  module {
    source = "./modules/data_cache"
  }

  variables {
    name_prefix              = "signalnest-staging"
    vpc_id                   = "vpc-0123456789abcdef0"
    private_subnet_ids       = ["subnet-0123456789abcdef1", "subnet-0123456789abcdef2"]
    engine_version           = "7.1"
    snapshot_retention_limit = 0
  }

  assert {
    condition     = aws_elasticache_replication_group.this[0].snapshot_retention_limit == 0
    error_message = "a caller-supplied snapshot_retention_limit of 0 must reach the replication group"
  }
}
