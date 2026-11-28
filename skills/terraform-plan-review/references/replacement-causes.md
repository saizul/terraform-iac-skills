# Why Terraform replaces a resource, and what to do

`replace_paths` names the attribute. The provider decides which attributes force a new
resource (the registry docs mark them "Forces new resource" / "Changing this forces a new
resource to be created").

| Cause | Typical attributes | Options |
| --- | --- | --- |
| Immutable attribute changed in code | `name`, `identifier`, `availability_zone`, `engine`, `storage_encrypted`, `kms_key_id`, `subnet_id`, `cidr_block`, `location` | Revert; or migrate deliberately (below) |
| Attribute changed outside Terraform (console, autoscaler) and the code still has the old value | `ami`, `user_data`, `image`, `tags` on some resources | Update the code to match, or `lifecycle { ignore_changes = [ami] }` with a comment why |
| Value derived from something `known after apply` | ids, ARNs of resources that are themselves replaced | Fix the first replacement; the rest follow |
| `-replace=ADDR` or tainted | any | Intended; confirm |
| Provider upgrade changed defaults or the schema | varies | Read the provider changelog / upgrade guide; pin the old version until the change is understood |
| Rename or refactor (address changed) | whole resource shows delete + create | `moved` block (terraform-state-operations) |

## Migrating a stateful resource on purpose

Example: encrypt an existing unencrypted RDS instance (cannot change in place).

1. Take a manual snapshot and verify it (`aws rds describe-db-snapshots`).
2. Copy the snapshot with encryption (`aws rds copy-db-snapshot --kms-key-id ...`).
3. Add a **new** resource restored from the encrypted snapshot (`snapshot_identifier`),
   with a new identifier, and apply it while the old one still runs.
4. Switch clients (DNS / connection string), verify, then remove the old resource from
   the configuration. Keep `deletion_protection = true` until the very end.

The same shape (new alongside old, switch, remove old) works for buckets (copy objects),
volumes (snapshot + new volume), DNS zones (new zone, delegate, wait out TTLs) and keys
(new key, re-encrypt, schedule deletion of the old key with the longest window).

## Guard rails in code

```hcl
lifecycle {
  prevent_destroy = true            # plan fails instead of destroying
}
```

`prevent_destroy` also blocks intentional removals; remove it in a separate, reviewed
change first. Provider-level `deletion_protection` (RDS, Cloud SQL, DynamoDB
`deletion_protection_enabled`, ...) protects against deletes from any tool, not only Terraform.
