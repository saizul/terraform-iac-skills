# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.0] - 2026-11-28

### Added

- `terraform-plan-review`: `plan_review.py` for plan JSON - action counts, destroys and
  replacements with `replace_paths` and reasons, stateful resource types, deletion
  protection turned off, sensitive attribute and output changes (values hidden),
  security-relevant changes, imports, moves, drift, errored/incomplete plans; text,
  JSON and Markdown output.
- `terraform-security-scan`: `hcl_security_scan.py`, an offline HCL scanner with 27 rules
  for AWS, Google Cloud and Azure (open ingress, public buckets, encryption, public
  databases, wildcard IAM and trust policies, IMDSv1, hard-coded secrets, KMS rotation,
  EKS endpoint, Azure storage), `var.x` default resolution, inline suppressions and SARIF.
- `terraform-state-operations`: `state_moves.py` pairs destroys with creates and prints
  `moved` blocks or `state mv` commands, and generates `import` and `removed` blocks;
  runbooks for backups, locks, restores and splitting states.
- `terraform-module-design`: `module_audit.py` (layout, README inputs/outputs, CHANGELOG,
  examples, tests, provider/backend blocks in modules, hard-coded names, regions and
  account IDs, `[0]` on count resources, prevent_destroy, tfvars in modules); design,
  layout, testing and versioning references.
- `terraform-variables-outputs`: `vars_outputs_lint.py` for variables, outputs, locals and
  tfvars (types, descriptions, validation, unused/undeclared, sensitive handling, literal
  secrets); patterns for typed objects, validation, nullable and secrets.
- `terraform-version-pinning`: `pin_audit.py` for required_version, required_providers,
  `.terraform.lock.hcl` (missing providers, constraint violations, single-platform
  hashes) and module sources; constraint and upgrade guides with Dependabot/Renovate.
- `terraform-drift-cost-review`: `drift_cost_review.py` for drift classification and cost
  signals (new billable resources, size steps, storage, scaling, multi-AZ, log retention);
  scheduled drift detection workflow.
- `terraform-ci-pipelines`: `ci_workflow_audit.py` for GitHub Actions workflows and AWS OIDC
  trust policies; plan/apply workflow, trust policy and OIDC roles as assets; GitLab CI,
  Azure and Google Cloud OIDC references.
- Embedded, tested HCL parser shared by four scripts (`tools/sync_hcl_parser.py` keeps the
  copies identical), Claude Code plugin marketplace manifest, `tools/validate_skills.py`,
  CI and release workflows.

[Unreleased]: https://github.com/saizul/terraform-iac-skills/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/saizul/terraform-iac-skills/releases/tag/v0.1.0
