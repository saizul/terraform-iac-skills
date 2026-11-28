---
name: terraform-ci-pipelines
description: Build and review CI/CD pipelines for Terraform/OpenTofu - plan on pull requests with the plan posted as a comment, apply only from main through a protected environment with required reviewers, apply exactly the saved plan, concurrency groups, -input=false, no -lock=false, and short-lived cloud credentials through OIDC federation (AWS IAM roles, Azure workload identity, Google workload identity federation) instead of stored keys. Ships a GitHub Actions workflow, an AWS trust policy and Terraform for the OIDC provider and plan/apply roles, plus an audit script that flags long-lived keys, OIDC without id-token write, apply on pull_request, pull_request_target checking out PR code, missing environment or concurrency, branch-pinned actions, TF_LOG debug and weak trust policies (no sub, wildcard repos or branches, no aud). Use when the user wants to automate terraform plan/apply in GitHub Actions or GitLab CI, set up OIDC for Terraform, remove AWS access keys from CI, or review an existing Terraform pipeline.
license: MIT
compatibility: Python 3.8+ standard library only for the audit script. Assets target GitHub Actions with hashicorp/setup-terraform@v4 and aws-actions/configure-aws-credentials@v6 (verified November 2026); adjust versions if newer majors exist.
metadata:
  author: Saizul Amin
  version: "0.1.0"
---

# Terraform CI pipelines

The pipeline is the only thing that should apply to production. Make it boring:
plan on every pull request, human approval, apply the reviewed plan from `main`, with
credentials that expire in an hour and work only for this repository and environment.

Paths below are relative to this skill's folder (in Claude Code: `${CLAUDE_SKILL_DIR}`).

## When to use

- "Set up Terraform in GitHub Actions / GitLab CI", "plan on PR, apply on merge"
- "Remove AWS keys from our pipeline", "OIDC for Terraform", "assume role from GitHub"
- Reviewing an existing workflow or a role trust policy

## When not to use

- What the plan contains: `terraform-plan-review` (used inside the pipeline)
- Scheduled drift detection: `terraform-drift-cost-review` (has a workflow)
- Atlantis, HCP Terraform, Spacelift and similar platforms: their own docs; the
  OIDC and approval principles still apply

## Workflow

1. **Gather facts**: CI system, cloud(s), where state lives (backend), root module
   directories, environments and who approves production. Do not create cloud roles or
   change repository settings yourself; give the user the exact steps and code.
2. **Audit what exists** (read-only):
   ```bash
   python3 scripts/ci_workflow_audit.py .github/workflows/
   python3 scripts/ci_workflow_audit.py .github/workflows/ --json --fail-on medium
   python3 scripts/ci_workflow_audit.py --trust-policy trust.json     # aws iam get-role ... AssumeRolePolicyDocument
   ```
   Exit 1 = findings at or above `--fail-on` (default `high`). Literal credentials are
   reported without their values: tell the user to rotate them immediately.
3. **Set up OIDC** (cloud side, once, by an admin):
   - AWS: `assets/oidc-roles.tf` creates the GitHub OIDC provider, a read-only plan role
     (assumable from pull requests) and an apply role (assumable only from the
     `production` environment). Trust policy example: `assets/aws-oidc-trust-policy.json`.
   - Azure and Google Cloud equivalents, `sub` claim formats and pitfalls:
     [references/oidc.md](references/oidc.md).
4. **Add the workflow**: copy `assets/github-actions-terraform.yml` to
   `.github/workflows/terraform.yml`, set `TF_DIR`, the repository variables
   (`AWS_REGION`, `AWS_PLAN_ROLE_ARN`, `AWS_APPLY_ROLE_ARN`), create the `production`
   environment with required reviewers and a `main` deployment-branch rule, and copy
   `plan_review.py` from `terraform-plan-review` to `tools/`. GitLab CI version and
   multi-environment layouts: [references/pipelines.md](references/pipelines.md).
5. **Harden**: branch protection on `main` requiring the plan job, CODEOWNERS for infra
   paths, actions pinned by tag or SHA (Dependabot keeps them current), state bucket
   with versioning and encryption, no `-lock=false`, no `TF_LOG=DEBUG` in CI.
6. **Re-run the audit** on the new workflow and trust policy; expect no high findings.
7. **Dry run**: open a pull request with a harmless change (a tag), check the plan
   comment, merge, approve the deployment, check the apply log.

## Decision points

- **Apply the PR plan or re-plan on main?** The asset re-plans on `main` and applies that
  saved plan within the same job, after the environment approval and a
  `plan_review.py --fail-on critical` gate. Applying the exact PR plan needs the plan
  artifact (contains secrets) and fails if anything changed since; choose it only with
  artifact retention of a day and restricted access.
- **One workflow per environment or a matrix?** Separate jobs (and roles) per
  environment when approvals or accounts differ; a matrix over directories for many
  similar stacks.
- **Plan role permissions**: read-only plus state access. Never give the plan role write
  access to infrastructure; pull requests from anyone with write access can run it.

## Output

```
CI review: .github/workflows/deploy.yml

CRITICAL pull_request_target checks out PR code with cloud credentials
CRITICAL ARM_CLIENT_SECRET literal in the workflow (value hidden) -> rotate now
HIGH     apply runs on pull_request events; -lock=false
MEDIUM   AWS keys from secrets -> OIDC; no environment gate; no concurrency; setup-terraform@main

Proposed: assets/github-actions-terraform.yml (plan on PR, apply on main via "production"),
assets/oidc-roles.tf (plan role: repo:org/infra:pull_request, apply role:
repo:org/infra:environment:production). Steps for you: 1) apply oidc-roles.tf with admin
credentials, 2) add repository variables, 3) create the environment with reviewers,
4) delete the old access keys.
```
