---
name: terraform-security-scan
description: Security review of Terraform/OpenTofu HCL with an offline, dependency-free scanner (no terraform init, no provider downloads) - security groups, NSGs and firewalls open to 0.0.0.0/0 on SSH/RDP/database ports or all ports, public S3/GCS buckets and ACLs, disabled S3 public access blocks, bucket policies with Principal "*", unencrypted RDS/EBS/EFS, publicly accessible databases, wildcard IAM actions and trust policies, long-lived IAM access keys, IMDSv1, hard-coded passwords and provider keys (values never printed), KMS rotation, public EKS endpoints and weak Azure storage settings, with SARIF for GitHub code scanning and inline suppressions. Use when the user asks to security-review, audit or harden Terraform code, before merging infrastructure changes, when asking "is this security group / bucket / IAM policy safe?", or wants a lightweight IaC security gate in CI next to or instead of Checkov, Trivy, tfsec or KICS.
license: MIT
compatibility: Python 3.8+ standard library only. Reads .tf/.tofu files directly; never runs terraform and makes no network calls.
metadata:
  author: Saizul Amin
  version: "0.1.0"
---

# Terraform security scan

A fast, offline first pass over the code. The scanner catches the misconfigurations
that cause most cloud breaches; you add context (is this bucket meant to be a public
website? is that port behind a load balancer?) and propose fixes.

Paths below are relative to this skill's folder (in Claude Code: `${CLAUDE_SKILL_DIR}`).

## When to use

- "Security review this Terraform", "harden our infra code", "is this policy too broad?"
- Before merging a pull request that touches `.tf` files
- A CI gate for IaC when installing Checkov/Trivy is not an option, or as a quick extra check

## When not to use

- Reviewing what an apply will actually change: `terraform-plan-review`
- Secrets in variables/outputs/tfvars hygiene: `terraform-variables-outputs` (overlaps, more detail)
- CI credentials and OIDC trust policies: `terraform-ci-pipelines`
- Runtime posture of deployed accounts (CSPM): out of scope; the scanner sees code only

## Workflow

1. **Scope.** Ask which directories are root modules and which are shared modules, and
   which cloud(s). Exclude vendored modules (`.terraform/` is skipped automatically).
2. **Run the scanner (read-only).**
   ```bash
   python3 scripts/hcl_security_scan.py infra/
   python3 scripts/hcl_security_scan.py infra/ --json
   python3 scripts/hcl_security_scan.py infra/ --sarif > tfscan.sarif     # GitHub code scanning
   python3 scripts/hcl_security_scan.py infra/ --fail-on critical --skip S3003,KMS001
   ```
   Exit 1 = findings at or above `--fail-on` (default `high`). `PARSE` lines mean a file
   could not be parsed; report them, the rest is still scanned.
3. **Triage** (rule meanings, false positives and fixes in
   [references/rules.md](references/rules.md)):
   1. `SEC001` literal secrets: the secret is burned (git history, state, CI logs).
      Tell the user to **rotate it first**, then move it to a secret store.
   2. `SG001`-`SG003`, `DB001`, `DB002`, `GCS001`, `S3001`, `IAM001`, `IAM003`: exposure
      to the internet or full account access. Fix before merge.
   3. Encryption, IMDSv2, public access blocks, EKS endpoint: fix in this change or
      track with an owner.
   4. Low: rotation, uniform bucket access, access keys.
4. **Check what the scanner cannot see.** It evaluates literals and simple `var.x`
   defaults only. Look at: values coming from tfvars or modules, `dynamic` blocks fed by
   variables, policies built with `templatefile()`, module inputs that open ports. For
   third-party modules, scan the module source too (`.terraform/modules/` after init).
5. **Propose fixes as code** (exact HCL; snippets in
   [references/fixes.md](references/fixes.md)). Encryption changes on existing RDS
   volumes force replacement: point to `terraform-plan-review` and plan a migration.
6. **Accepted risks** get a suppression with a reason, right above the block:
   `# tfscan:ignore=SG004 public game server port, approved in OPS-12`.
   Never suppress `SEC001`; fix it.
7. **Re-run** and show before/after counts.

## Output

```
Security scan: infra/ - 4 critical, 3 high, 2 medium

CRITICAL SG001 network.tf:11 aws_security_group.bastion: 22 (SSH) open to the internet
         -> remove the rule; use SSM Session Manager (no inbound port) or office CIDRs
CRITICAL IAM001 iam.tf:12 aws_iam_policy.admin: Allow Action "*" on Resource "*"
CRITICAL SEC001 storage.tf:36 aws_db_instance.main: password is a literal (rotate now)
HIGH     ENC001 storage.tf:30 aws_db_instance.main: storage_encrypted not true
         -> forces replacement on the existing instance: snapshot + encrypted restore

Patch: (HCL diff)    Accepted risks: none    Not checked: module inputs from tfvars
```
