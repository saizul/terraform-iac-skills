---
name: terraform-module-design
description: Design, refactor, document and version reusable Terraform/OpenTofu modules - when to make a module (and when not), boundaries and composition, the standard layout (main.tf, variables.tf, outputs.tf, versions.tf, README, examples/, tests/*.tftest.hcl), providers passed from the root instead of configured inside, for_each over count, safe naming so a module can be used twice, semantic versioning with tags, CHANGELOG and moved blocks for non-breaking refactors, and `terraform test`. Includes an audit script that flags provider or backend blocks inside modules, hard-coded names, regions and account IDs, `[0]` on count resources in outputs, missing README/inputs/outputs docs, examples, tests and changelog. Use when the user asks to create or review a Terraform module, split a large root module, "should this be a module?", publish a module to a registry or git, version modules, or write module tests.
license: MIT
compatibility: Python 3.8+ standard library only for the audit script. `terraform test` needs Terraform 1.6+ (or tofu test on OpenTofu).
metadata:
  author: Saizul Amin
  version: "0.1.0"
---

# Terraform module design

Good modules are small, opinionated where it matters, boring to use and safe to
upgrade. Every design decision here is about the caller.

Paths below are relative to this skill's folder (in Claude Code: `${CLAUDE_SKILL_DIR}`).

## When to use

- Creating a new module, or reviewing one before others depend on it
- Splitting a large root module, extracting repeated code into a module
- Publishing and versioning modules (registry or git tags), writing module tests

## When not to use

- Moving existing resources into the new module without destroying them:
  `terraform-state-operations` (after the design is settled)
- Variables/outputs details: `terraform-variables-outputs`
- Version constraints of callers: `terraform-version-pinning`

## Workflow

1. **Decide whether it should be a module** (rules in
   [references/design.md](references/design.md)): yes for a reusable unit with a clear
   purpose (a service's network, a database with its alarms and secrets); no for a thin
   wrapper around one resource, or "everything for prod".
2. **Design the interface first**: inputs (few, typed, with defaults that are safe),
   outputs (ids/ARNs/endpoints callers need), what is created conditionally
   (`create_*` booleans or `for_each` over a map). Write the README usage example
   before the code.
3. **Lay it out** with the standard structure in
   [references/layout.md](references/layout.md): no `provider` or `backend` blocks,
   `required_providers` with minimum versions, names derived from `var.name`,
   `for_each` keyed by stable strings, outputs via `one()`/`try()` for optional resources.
4. **Audit** the module:
   ```bash
   python3 scripts/module_audit.py modules/web
   python3 scripts/module_audit.py modules/web --json --fail-on high
   python3 scripts/module_audit.py envs/prod --kind root     # relaxed rules for root modules
   ```
   Exit 1 = findings at or above `--fail-on` (default `medium`). Fix high and medium
   findings; discuss low ones.
5. **Test** with `terraform test` (plan-only runs need no cloud resources if you use
   `mock_provider` / `override_resource`, check your version supports them):
   examples in [references/testing.md](references/testing.md). Also run
   `terraform fmt -check`, `terraform validate` in `examples/*`.
6. **Version and release**: semantic versioning with git tags (`v1.4.0`), CHANGELOG
   entry per release, breaking changes only in majors (removed/renamed inputs, changed
   defaults that replace resources, new required inputs). Refactors inside the module
   ship with `moved` blocks so callers' plans show no destroys. Details in
   [references/versioning.md](references/versioning.md).
7. **Report**: interface summary, findings fixed, open questions, and the exact usage
   snippet with a pinned version.

## Output

```
Module review: modules/web (reusable)

HIGH  provider "aws" configured inside the module -> remove; callers pass providers
HIGH  backend "s3" in the module -> remove (root modules own state)
MED   aws_s3_bucket.assets: bucket = "acme-web-assets" is a literal -> bucket_prefix = "${var.name}-assets-"
MED   output web_ip uses aws_instance.web[0] -> one(aws_instance.web[*].public_ip)
LOW   no README / CHANGELOG / examples/; no tests/*.tftest.hcl

Interface after the fix: inputs name, create_instance, tags; outputs bucket_id, web_ip
Release: v1.0.0 (first release), usage:
  module "web" { source = "git::https://github.com/example-org/terraform-web.git?ref=v1.0.0" ... }
```
