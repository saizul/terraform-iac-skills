# Variable and output patterns

## Typed, documented, validated

```hcl
variable "environment" {
  description = "Deployment environment."
  type        = string

  validation {
    condition     = contains(["dev", "staging", "prod"], var.environment)
    error_message = "environment must be one of dev, staging, prod."
  }
}

variable "vpc_cidr" {
  description = "IPv4 CIDR of the VPC, /16 to /24."
  type        = string

  validation {
    condition     = can(cidrhost(var.vpc_cidr, 0)) && tonumber(split("/", var.vpc_cidr)[1]) >= 16
    error_message = "vpc_cidr must be a valid IPv4 CIDR between /16 and /24."
  }
}

variable "name" {
  description = "Name prefix: lowercase letters, digits and hyphens, max 32 characters."
  type        = string
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,31}$", var.name))
    error_message = "name must match ^[a-z][a-z0-9-]{1,31}$."
  }
}
```

Since Terraform 1.9, validation conditions may reference other variables; on older
versions (and check OpenTofu's docs for its version) only the variable itself.

## Grouped settings with optional attributes (Terraform 1.3+)

```hcl
variable "database" {
  description = "Database settings."
  type = object({
    instance_class    = optional(string, "db.t4g.medium")
    allocated_storage = optional(number, 50)
    multi_az          = optional(bool, false)
    backup_days       = optional(number, 7)
  })
  default = {}
}
```

Callers set only what they change; new optional attributes are not breaking changes.

## nullable

`nullable = false` makes `null` from a caller fall back to the default instead of
passing null into resources:

```hcl
variable "tags" {
  type     = map(string)
  default  = {}
  nullable = false
}
```

## Secrets

```hcl
variable "db_password" {
  description = "Master password. Supply via TF_VAR_db_password; never commit it."
  type        = string
  sensitive   = true
}
```

- `sensitive = true` hides the value in plan/apply output; it is still in the state file.
- Prefer not to handle the secret at all: provider-managed secrets (RDS
  `manage_master_user_password`), or read it from a secret store data source.
- Newer Terraform versions add `ephemeral = true` variables and write-only arguments so
  values never reach state or plan files; check support in your Terraform/OpenTofu and
  provider versions before relying on it.
- Never set secrets in `terraform.tfvars` or `*.auto.tfvars` (loaded automatically and
  usually committed). If a local secrets file is needed, name it `secrets.tfvars`, add it
  to `.gitignore` and pass it with `-var-file`.

## Outputs

```hcl
output "db_endpoint" {
  description = "Hostname:port of the database."
  value       = aws_db_instance.main.endpoint
}

output "db_password" {
  description = "Generated master password (for the migration job)."
  value       = random_password.db.result
  sensitive   = true
}

output "instance_ip" {
  description = "Public IP, or null when the instance is disabled."
  value       = one(aws_instance.web[*].public_ip)
}
```

## Naming

- snake_case everywhere; nouns for values (`subnet_ids`), `enable_*`/`create_*` for booleans.
- Plural names for lists and maps; units in names when ambiguous (`retention_days`).
- Keep the same names for the same concept across modules.
