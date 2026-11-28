---
name: terraform-plan-review
description: Review a Terraform or OpenTofu plan before apply with a deterministic script that parses `terraform show -json` output - counts creates/updates/replaces/deletes, flags destroys and replacements with the attributes that force them, destroys of stateful resources (databases, buckets, volumes, KMS keys, DNS zones), deletion_protection turned off, sensitive attribute changes (values never printed), IAM/security group/firewall changes, imports, moved blocks, drift and errored or incomplete plans, with Markdown output for PR comments and CI exit codes. Use when the user shares a plan, asks "is this plan safe to apply?", "why does Terraform want to replace/destroy X", "forces replacement", wants a plan summary for a pull request, or before any terraform/tofu apply.
license: MIT
compatibility: Python 3.8+ standard library only. Needs a plan file and the terraform or tofu CLI to export it as JSON; the script itself is offline.
metadata:
  author: Saizul Amin
  version: "0.1.0"
---

# Terraform plan review

Read the plan, not the diff. The script turns the plan JSON into a ranked list of risks;
you explain them and decide with the user whether to apply. Never run `apply` yourself
unless the user explicitly asks, and never with `-auto-approve` on their behalf.

Paths below are relative to this skill's folder (in Claude Code: `${CLAUDE_SKILL_DIR}`).

## When to use

- "Review this plan", "is it safe to apply?", "what will this change do?"
- A plan says `# forces replacement`, `must be replaced` or unexpected `destroy`
- Writing a plan summary for a pull request or a change ticket
- A CI gate that blocks applies which destroy stateful resources

## When not to use

- Destroys caused by renames or refactors you want to avoid: `terraform-state-operations`
- Drift and cost questions in depth: `terraform-drift-cost-review`
- Static review of `.tf` code without a plan: `terraform-security-scan`, `terraform-variables-outputs`

## Workflow

1. **Produce the plan JSON** (read-only against real infrastructure; needs credentials
   with read access). Ask the user to run it, or run it if they asked you to:
   ```bash
   terraform plan -input=false -out=tfplan        # or: tofu plan -out=tfplan
   terraform show -json tfplan > plan.json         # or: tofu show -json tfplan > plan.json
   ```
   Plan files and plan JSON contain **sensitive values in plain text** (passwords, keys
   in `before`/`after`). Do not paste them into chat, do not commit them, delete them
   after the review (`rm tfplan plan.json`). The script never prints values.
2. **Run the review.**
   ```bash
   python3 scripts/plan_review.py plan.json                 # ranked findings
   python3 scripts/plan_review.py plan.json --changes       # + every change with changed attribute paths
   python3 scripts/plan_review.py plan.json --markdown      # PR comment / $GITHUB_STEP_SUMMARY
   python3 scripts/plan_review.py plan.json --json --fail-on critical
   ```
   Exit 1 = findings at or above `--fail-on` (default `high`), 2 = not a plan JSON
   (for example state JSON from `terraform show -json` without a plan file).
3. **Triage in this order** (details and fixes per check in
   [references/plan-json.md](references/plan-json.md)):
   1. `plan.errored` - never apply an errored plan.
   2. `plan.replace` / `plan.delete` on **stateful** resources (critical): find out why.
      `forced by:` lists `replace_paths`. Typical causes and fixes are in
      [references/replacement-causes.md](references/replacement-causes.md). Options:
      revert the attribute, use a `moved` block, `lifecycle { ignore_changes = [...] }`
      for attributes changed outside Terraform, or a planned migration (snapshot first).
   3. `plan.maybe_moved` - a destroy because an address changed: almost always a
      rename or `count` -> `for_each`; switch to `terraform-state-operations`.
   4. `plan.protection_disabled` - someone is turning off deletion protection; confirm intent.
   5. `plan.security_change`, `plan.sensitive_change` - read those resources' diffs
      with the user (`terraform show tfplan` shows the human diff; sensitive values stay masked).
   6. `plan.drift` - changes made outside Terraform will be reverted by this apply.
4. **Explain each non-trivial change** in plain words: what happens, downtime risk
   (replacements of instances, load balancers, databases), data loss risk, blast radius.
   Mark anything you are unsure about as "verify" instead of guessing provider behaviour.
5. **Recommend** one of: apply as is / apply after a change (state exactly which) /
   split into smaller applies / do not apply. If the user decides to apply, they should
   apply **the same saved plan** (`terraform apply tfplan`) so nothing changes in between.

## Decision rules

- A replace of a database, bucket, volume, key or DNS zone is a stop sign until a backup
  or snapshot exists and the user confirms in writing.
- `create_before_destroy` changes the order but still replaces; unique names can then
  collide - check it in the resource's lifecycle block.
- `-target` is for emergencies only; it leaves the rest of the configuration unapplied.
- `known after apply` on an attribute that other resources use for `count`/`for_each`
  can cascade into more replacements on the next plan; mention it.

## CI usage

```yaml
- run: terraform show -json tfplan > plan.json
- run: python3 tools/plan_review.py plan.json --markdown --fail-on none >> "$GITHUB_STEP_SUMMARY"
- run: python3 tools/plan_review.py plan.json --fail-on critical   # gate before apply
```

A full plan/apply workflow is in the `terraform-ci-pipelines` skill.

## Output

```
Plan: 1 create, 2 update, 1 replace, 2 delete

CRITICAL aws_db_instance.main: replaced (destroy and re-create) - stateful resource,
         data loss possible (forced by: storage_encrypted)
HIGH     aws_db_instance.main: deletion_protection changes from true to false
MEDIUM   aws_instance.web[1]: destroy caused by an address change? -> moved block

Verdict: do not apply yet.
1. storage_encrypted cannot change in place: snapshot, restore an encrypted copy, then
   switch the identifier (runbook in replacement-causes.md) - or revert the change.
2. aws_instance.web[1]: count -> for_each refactor; add the moved blocks below.
```
