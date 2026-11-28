---
name: terraform-version-pinning
description: Audit and fix Terraform/OpenTofu version pinning with a deterministic script - required_version, required_providers source and version constraints (tight ~> pins in root modules, minimum >= bounds in reusable modules), providers used but not declared, deprecated version arguments in provider blocks, the .terraform.lock.hcl dependency lock file (missing, providers missing from it, locked versions that violate constraints, hashes for only one platform), git module sources without ?ref= or pinned to a branch, and registry modules without a version. Covers safe upgrade steps (terraform init -upgrade, providers lock for several platforms, reading upgrade guides) for Terraform and OpenTofu. Use when the user asks about version constraints, "which provider version should we pin", lock file conflicts or "checksums did not match", Dependabot/Renovate for Terraform, upgrading the AWS/Azure/Google provider, or CI that breaks because a new provider version was released.
license: MIT
compatibility: Python 3.8+ standard library only. Reads .tf files and .terraform.lock.hcl offline; never runs terraform init.
metadata:
  author: Saizul Amin
  version: "0.1.0"
---

# Terraform version pinning

Reproducible runs need three things pinned: the CLI (`required_version`), providers
(`required_providers` + the committed lock file) and modules (`version` or `?ref=`).
Root modules pin tightly; reusable modules state minimums and let the root decide.

Paths below are relative to this skill's folder (in Claude Code: `${CLAUDE_SKILL_DIR}`).

## When to use

- "How should we pin providers?", "review our versions.tf", "set up Renovate/Dependabot"
- CI broke after a provider release; "Inconsistent dependency lock file"; checksum errors
- Upgrading a provider or the Terraform/OpenTofu CLI
- Module sources pulled from git branches

## When not to use

- Module structure and release/versioning process: `terraform-module-design`
- CI workflow design: `terraform-ci-pipelines`

## Workflow

1. **Audit** each root module and shared module:
   ```bash
   python3 scripts/pin_audit.py infra/prod
   python3 scripts/pin_audit.py . -r --json             # every directory with .tf files
   python3 scripts/pin_audit.py modules/vpc --kind module
   ```
   Kind is detected (lock file, backend or configured provider blocks = root); override
   with `--kind`. Exit 1 = findings at or above `--fail-on` (default `medium`).
2. **Fix by kind** (constraint syntax and examples in
   [references/constraints.md](references/constraints.md)):
   - Root: `required_version = "~> 1.9"`-style, every provider with `source` and
     `version = "~> X.Y"`, the lock file committed.
   - Reusable module: `required_version = ">= 1.5"`, providers with `>= X.Y` (the
     lowest version you test against), no exact pins, no lock file needed.
   - Modules: registry modules with `version = "~> X.Y"`; git sources with
     `?ref=vX.Y.Z` (tag) or a full commit SHA, never a branch.
3. **Lock file problems.**
   - Missing or provider missing: `terraform init` then commit `.terraform.lock.hcl`.
   - Locked version violates the constraint: `terraform init -upgrade`, review the diff
     of the lock file, plan.
   - One platform only (`lock.single_platform`): when developers use macOS and CI uses
     Linux, record hashes for all of them:
     ```bash
     terraform providers lock -platform=linux_amd64 -platform=linux_arm64 \
       -platform=darwin_arm64 -platform=darwin_amd64 -platform=windows_amd64
     ```
     (`tofu providers lock` works the same way.)
4. **Upgrades** follow [references/upgrades.md](references/upgrades.md): one provider
   major at a time, read the upgrade guide, `init -upgrade`, plan, look for replacements
   with `terraform-plan-review`, apply in dev first.
5. **Automate**: configure Dependabot (`package-ecosystem: terraform`) or Renovate to
   open PRs for provider/module bumps; every PR runs plan in CI. Example configs in
   [references/upgrades.md](references/upgrades.md).
6. **Re-run** the audit and report before/after.

## Output

```
pin audit: infra/prod (root module) - 5 high, 3 medium, 1 low

HIGH  random: no version constraint          -> version = "~> 3.6"
HIGH  cloudflare: locked 5.1.0 violates "~> 4.20" -> terraform init -upgrade (major bump!)
HIGH  module.vpc: registry module without version -> version = "~> 5.16"
HIGH  module.network: git source without ?ref=    -> ?ref=v1.4.2
MED   aws: version inside provider block (deprecated) -> move to required_providers
MED   module.dns: ref=main is a branch              -> pin a tag
LOW   aws: lock file has hashes for one platform    -> terraform providers lock -platform=...
```
