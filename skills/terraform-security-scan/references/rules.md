# hcl_security_scan.py rules

Severity is the default; tune with `--fail-on` and `--skip`. Suppress one finding with
`# tfscan:ignore=RULE[,RULE] reason` inside the block or on the line above it
(`tfscan:ignore=ALL` suppresses every rule for that block).

| Rule | Severity | Resources | Triggers when | Common false positive |
| --- | --- | --- | --- | --- |
| SG001 | critical | `aws_security_group` ingress, `aws_security_group_rule`, `aws_vpc_security_group_ingress_rule`, `google_compute_firewall`, `azurerm_network_security_rule` / `security_rule` | 0.0.0.0/0, ::/0, `*` or `Internet` can reach 22, 3389, 5985/5986 | none worth keeping; use SSM / IAP / Bastion service |
| SG002 | critical | same | open to the internet on 3306, 5432, 1433, 1521, 6379, 27017, 9200, 11211, 2375, 6443 | public Kubernetes API by design: restrict CIDRs instead |
| SG003 | critical | same | protocol -1 / all, or ports 0-65535 | egress rules are not checked |
| SG004 | high | same | open to the internet on any other port except 80/443 | game servers, VPN endpoints (suppress with reason) |
| S3001 | critical | `aws_s3_bucket` (`acl`), `aws_s3_bucket_acl` | `public-read`, `public-read-write` | static website buckets: prefer CloudFront + OAC |
| S3002 | high | `aws_s3_bucket_public_access_block` | any of the four flags false or unset | intentionally public bucket |
| S3003 | medium | `aws_s3_bucket` | no public access block for the bucket in scanned files | account-level `aws_s3_account_public_access_block` covers it |
| S3004 | high | `aws_s3_bucket_policy` | `Principal "*"` without any `Condition` | CloudFront OAC policies use a service principal with a condition (not flagged) |
| GCS001 | critical | `google_storage_bucket_iam_member/binding`, `google_storage_bucket_acl` | `allUsers` / `allAuthenticatedUsers` | public assets bucket (suppress with reason) |
| GCS002 | low | `google_storage_bucket` | `uniform_bucket_level_access` not true | - |
| ENC001 | high | `aws_db_instance`, `aws_rds_cluster` | `storage_encrypted` not true (read replicas skipped) | - |
| ENC002 | medium | `aws_ebs_volume` | `encrypted` not true | account has EBS encryption by default |
| ENC003 | medium | `aws_efs_file_system` | `encrypted` not true | - |
| ENC004 | medium | `aws_instance`, `aws_launch_template` block devices | `encrypted = false` explicitly | - |
| DB001 | high | `aws_db_instance`, `aws_rds_cluster` | `publicly_accessible = true` | - |
| DB002 | critical | `google_sql_database_instance` | `authorized_networks` value 0.0.0.0/0 | - |
| IAM001 | critical / high | `aws_iam_*policy` (JSON, heredoc, `jsonencode`), `data.aws_iam_policy_document` | Allow with `Action "*"` (critical when Resource is also `*`) | break-glass admin role: keep it, but outside CI-managed code |
| IAM002 | medium | same | service wildcards like `s3:*`, `iam:*` | - |
| IAM003 | critical | `aws_iam_role.assume_role_policy`, policy documents | Principal `*` / `AWS: "*"` without a condition | - |
| IAM004 | low | `aws_iam_access_key` | any (secret is stored in state) | legacy integrations that cannot use roles |
| SEC001 | critical (provider) / high | any block; variable defaults | attribute named like password/secret/token/api_key/private_key with a literal string | test fixtures: use obviously fake values and `--skip` in that directory |
| EC2001 | medium | `aws_instance`, `aws_launch_template` | `metadata_options.http_tokens` not `"required"` | - |
| KMS001 | low | `aws_kms_key` (symmetric) | `enable_key_rotation` not true | - |
| EKS001 | medium | `aws_eks_cluster` | public endpoint without `public_access_cidrs` | private clusters set `endpoint_public_access = false` |
| AZ001 | high | `azurerm_storage_account` | `allow_nested_items_to_be_public = true` | - |
| AZ002 | high | `azurerm_storage_account` | `https_traffic_only_enabled = false` | - |
| AZ003 | medium | `azurerm_storage_account` | `min_tls_version` TLS1_0/TLS1_1 | - |

## Limits

- Only literal values and `var.x` with a literal default are evaluated. Values from
  tfvars, locals, modules and functions are not: review those by hand.
- JSON policies are matched with patterns, not parsed as IAM; unusual formatting may be
  missed. `data.aws_iam_policy_document` is checked structurally.
- `.tf.json` files are not scanned.
- This is not a replacement for Checkov, Trivy (tfsec), KICS or provider-aware tools that
  evaluate the full configuration or the plan; run one of them in CI if you can.
