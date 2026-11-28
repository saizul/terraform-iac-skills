# Version constraints

| Constraint | Allows | Use for |
| --- | --- | --- |
| `= 5.80.0` or `5.80.0` | exactly 5.80.0 | almost never (blocks every caller) |
| `>= 5.0` | 5.0 and anything newer, including 6.x, 7.x | reusable modules (minimum) |
| `>= 5.0, < 7.0` | 5.x and 6.x | modules tested on two majors |
| `~> 5.80` | >= 5.80.0, < 6.0.0 | root modules: new minors, no new major |
| `~> 5.80.0` | >= 5.80.0, < 5.81.0 | root modules that want patch updates only |
| `~> 1.9` (required_version) | 1.9 and later 1.x | root modules |
| `!= 5.81.0` | excludes one broken release | temporary, with a comment |

The lock file records the exact version and checksums chosen inside the constraint;
`terraform init` reuses it, `terraform init -upgrade` picks the newest allowed version.

## versions.tf for a root module

```hcl
terraform {
  required_version = "~> 1.9"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.80"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }

  backend "s3" {
    bucket       = "acme-tfstate-example"
    key          = "prod/network.tfstate"
    region       = "eu-west-1"
    encrypt      = true
    use_lockfile = true
  }
}
```

## versions.tf for a reusable module

```hcl
terraform {
  required_version = ">= 1.5"

  required_providers {
    aws = {
      source                = "hashicorp/aws"
      version               = ">= 5.0"
      configuration_aliases = [aws.us_east_1]   # only if the module needs a second provider config
    }
  }
}
```

## Module sources

```hcl
module "vpc" {
  source  = "terraform-aws-modules/vpc/aws"     # registry: use version
  version = "~> 5.16"
}

module "network" {                               # git: pin a tag or commit
  source = "git::https://github.com/example-org/terraform-network.git//modules/core?ref=v1.4.2"
}
```

`?ref=` accepts a tag, a branch or a commit SHA. Tags can be moved by whoever controls the
repository; a full 40-character SHA cannot. Branches always move.

## OpenTofu

OpenTofu uses the same syntax. Providers resolve from `registry.opentofu.org` by default,
so its lock file entries start with that host; the audit compares providers by
`namespace/name` and works for both. `.tofu` files are read as well.
