# Plan JSON and the checks in plan_review.py

`terraform show -json tfplan` (and `tofu show -json tfplan`) prints the machine-readable
plan described in the Terraform "JSON Output Format" documentation. The parts the script uses:

| Key | Meaning |
| --- | --- |
| `resource_changes[]` | one entry per resource instance: `address`, `type`, `mode`, `change`, optional `action_reason`, `previous_address` |
| `change.actions` | `["no-op"]`, `["create"]`, `["read"]`, `["update"]`, `["delete"]`, `["delete","create"]` (replace, destroy first), `["create","delete"]` (replace, create first) |
| `change.before` / `after` | attribute values; **contain secrets in plain text** |
| `change.before_sensitive` / `after_sensitive` | same shape, `true` where a value is sensitive |
| `change.after_unknown` | same shape, `true` where the value is known only after apply |
| `change.replace_paths` | attribute paths that force the replacement |
| `change.importing` | present when an `import` block imports the object |
| `action_reason` | why: `replace_because_cannot_update`, `replace_because_tainted`, `replace_by_request`, `delete_because_no_resource_config`, `delete_because_no_module`, `delete_because_wrong_repetition`, `delete_because_count_index`, `delete_because_each_key`, ... |
| `resource_drift[]` | objects that changed outside Terraform since the last apply |
| `output_changes` | output values with the same sensitive markers |
| `errored`, `complete`, `applyable` | plan status flags (newer Terraform versions) |

Unknown action or reason values are reported as they are; treat them as "needs a look".

## Checks

| Check | Severity | What to do |
| --- | --- | --- |
| `plan.errored` | critical | The plan failed part way. Fix the error and plan again. |
| `plan.replace` | critical (stateful) / high | Read `forced by`. Revert, `moved`, `ignore_changes` or a planned migration. |
| `plan.delete` | critical (stateful) / high | Was it removed on purpose? If the object should stay but leave Terraform, use a `removed` block with `destroy = false`. |
| `plan.maybe_moved` | medium | Destroy caused by an address change. Generate moved blocks with `terraform-state-operations`. |
| `plan.protection_disabled` | high | `deletion_protection` / `disable_api_termination` going from true to false. Confirm intent. |
| `plan.sensitive_change` | medium | A sensitive attribute changes (rotation?). Values are hidden; confirm the change is expected and dependants can handle it. |
| `plan.security_change` | medium | IAM, security group, firewall, bucket policy or public access block is created/updated/replaced. Read the diff. |
| `plan.drift` | medium | Someone changed resources outside Terraform; apply reverts it. See `terraform-drift-cost-review`. |
| `plan.incomplete` | medium | Deferred changes (unknown values in `count`/`for_each`, or provider deferral). Apply and plan again. |
| `plan.sensitive_output` | low | A sensitive output changes. |
| `plan.import` / `plan.moved` | info | Expected results of `import` / `moved` blocks. |

## Stateful types

Destroying these loses data or breaks dependants beyond Terraform: AWS RDS/Aurora,
DynamoDB, S3, EFS, EBS, ElastiCache, Redshift, DocumentDB, Neptune, OpenSearch, KMS keys,
Route 53 zones, Secrets Manager, ECR, MSK, FSx, Cognito user pools, Kinesis, SQS; Google
Cloud SQL, GCS, BigQuery, disks, Spanner, Bigtable, Filestore, KMS, DNS zones, Memorystore,
Secret Manager; Azure databases, SQL servers, storage accounts and containers, managed
disks, Key Vault, Cosmos DB, Redis, DNS zones, Recovery Services vaults; Kubernetes
persistent volumes and namespaces; DigitalOcean databases, volumes, Spaces; Cloudflare
zones; `tls_private_key` and `random_password` (a new value breaks whatever used it).

Extend `STATEFUL_TYPES` in the script for your providers and add a test.

## Reading the human plan too

`terraform show tfplan` prints the familiar diff with `# forces replacement` comments
next to the attributes in `replace_paths`. Use it to quote the exact lines to the user;
sensitive values appear as `(sensitive value)`.
