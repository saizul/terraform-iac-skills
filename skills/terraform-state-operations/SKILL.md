---
name: terraform-state-operations
description: Safely refactor and repair Terraform/OpenTofu state - rename resources, move them into or out of modules, switch count to for_each, split or merge root modules, adopt existing infrastructure, and stop managing resources without destroying them. Prefers declarative moved, import and removed blocks over terraform state mv/rm, always backs up state first and verifies with a plan that shows no destroys. Includes a script that reads plan JSON, pairs each destroy with the matching create and prints ready-to-review moved blocks (or state mv commands), plus generators for import and removed blocks. Use when a plan wants to destroy and re-create something that was only renamed or moved, when the user asks about terraform state mv, state rm, import, moved blocks, "adopt existing resources", "Terraform wants to recreate everything after a refactor", a stuck state lock or a corrupted state.
license: MIT
compatibility: Python 3.8+ standard library only. moved blocks need Terraform 1.1+, import blocks 1.5+, removed blocks 1.7+ (OpenTofu supports all three).
metadata:
  author: Saizul Amin
  version: "0.1.0"
---

# Terraform state operations

State is the most dangerous file in the repository. Every operation here starts with a
backup, prefers a reviewable code change (`moved`, `import`, `removed` blocks) over an
imperative `terraform state ...` command, and ends with a plan that shows **no destroys**.

Paths below are relative to this skill's folder (in Claude Code: `${CLAUDE_SKILL_DIR}`).

## When to use

- A rename, module extraction or `count` -> `for_each` change makes the plan destroy and re-create
- Bringing resources created by hand (console, scripts) under Terraform
- Removing a resource from Terraform while keeping it running
- Splitting one big state into several, or moving resources between states
- "state lock", "Error acquiring the state lock", corrupted or lost state

## When not to use

- Deciding whether a plan is safe in general: `terraform-plan-review`
- Drift (real infrastructure changed outside Terraform): `terraform-drift-cost-review`
- Designing module boundaries before the refactor: `terraform-module-design`

## Safety rules

- Never edit state JSON by hand. Never run `terraform state push` or `force-unlock`
  without the user's explicit go-ahead and a backup.
- Back up first, every time: `terraform state pull > backup-$(date +%Y%m%d-%H%M%S).tfstate`.
  The backup contains secrets: keep it out of git and delete it when done.
- Make sure nobody else applies meanwhile (pause CI applies for this workspace).
- One kind of change per apply: refactor (moves only) first, real changes after.

## Workflow

1. **Back up and get the plan.**
   ```bash
   terraform state pull > backup.tfstate
   terraform plan -out=tfplan && terraform show -json tfplan > plan.json
   ```
2. **Generate moved blocks** for destroy/create pairs:
   ```bash
   python3 scripts/state_moves.py plan.json             # moved blocks, with confidence
   python3 scripts/state_moves.py plan.json --json
   python3 scripts/state_moves.py plan.json --cli       # terraform state mv commands (old CLIs)
   ```
   Pairs are matched by type, attribute similarity and name; values are never printed.
   Review every pair: `confidence low` pairs and `UNMATCHED` destroys need a human
   decision. Exit 1 means moves or destroys remain.
3. **Paste the moved blocks** into the configuration (next to the new resource, or a
   `moved.tf`). Rules in [references/blocks.md](references/blocks.md): addresses are
   relative to the module the block is in; moving between modules works from the calling
   module; you cannot move between different resource types (use `removed` + `import`)
   except where the provider supports it.
4. **Plan again.** Expected: `N to move` / `has moved to`, `0 to destroy`. If anything is
   still destroyed, repeat step 2 or fix the pairing by hand. Run
   `terraform-plan-review` on the new plan if available.
5. **Apply the refactor** (the user runs it, or you run it after an explicit yes), then
   keep the moved blocks for at least one release if other people or workspaces use
   the module; delete them later.

### Adopt existing resources (import)

1. Write `address,id` lines (the id format is in each resource's registry docs, "Import" section):
   ```text
   aws_s3_bucket.assets,acme-assets-example
   module.dns.aws_route53_zone.main,Z0123456789EXAMPLE
   ```
2. `python3 scripts/state_moves.py --import-csv imports.csv > imports.tf`
3. `terraform plan -generate-config-out=generated.tf` writes resource blocks for imports
   without configuration. Clean them up (remove computed and default attributes, use
   variables), then plan until it shows `import` with **no** changes or only intended ones.

### Stop managing a resource without destroying it

`python3 scripts/state_moves.py --removed aws_instance.legacy module.old` prints
`removed { from = ... lifecycle { destroy = false } }` blocks (Terraform 1.7+/OpenTofu
1.7+). Delete the resource block, add the removed block, plan (shows "will no longer be
managed"), apply. On older versions use `terraform state rm ADDRESS` after a backup.

### Split or move between states

Use `removed` (destroy = false) in the source configuration and `import` in the target;
do the target import first, then the removal. The step-by-step runbook and the
`state mv -state-out` fallback are in [references/runbooks.md](references/runbooks.md).

### Locks and broken state

See [references/runbooks.md](references/runbooks.md): who holds the lock, when
`force-unlock` is safe, restoring from S3 versioning / GCS object versions / Terraform
Cloud state versions, and recovering from a failed apply.

## Output

```
Backup: backup-20261128-1015.tfstate (contains secrets, not committed)

moved {                                   # confidence high
  from = aws_instance.web[0]
  to   = aws_instance.web["a"]
}
moved {                                   # confidence medium - check bucket names match
  from = aws_s3_bucket.logs
  to   = module.storage.aws_s3_bucket.this
}
UNMATCHED: aws_sqs_queue.jobs will be destroyed - was it removed on purpose?

Next: add these to moved.tf, run terraform plan, expect "0 to destroy".
```
