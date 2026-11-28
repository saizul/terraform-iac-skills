---
name: terraform-drift-cost-review
description: Find and resolve drift (changes made outside Terraform/OpenTofu, from the console, scripts or other tools) and review the cost impact of a plan before apply. A deterministic script reads plan JSON (normal or -refresh-only) and reports drifted resources classified as deleted outside Terraform, security-relevant (IAM, security groups, firewalls, policies), tags-only or other, plus cost signals without needing prices - new billable resources (NAT gateways, load balancers, databases, clusters, instances, elastic IPs), instance/SKU/machine type changes up or down, storage, IOPS and throughput, scaling and node counts, multi-AZ, many new resources of one type and logs kept forever. Use when the user asks "what changed outside Terraform?", "detect drift", "why does plan show changes I did not make", wants scheduled drift detection, asks how much a change will cost or whether a plan increases spend, or before applying scaling changes.
license: MIT
compatibility: Python 3.8+ standard library only. Needs a plan JSON exported by terraform or tofu; makes no network calls and has no price data (use Infracost or the cloud pricing calculator for amounts).
metadata:
  author: Saizul Amin
  version: "0.1.0"
---

# Terraform drift and cost review

Drift means the code no longer describes reality; cost changes hide in one-line diffs
(`t3.medium` -> `m5.2xlarge`, `desired_size = 10`). Both are cheapest to catch in the plan.

Paths below are relative to this skill's folder (in Claude Code: `${CLAUDE_SKILL_DIR}`).

## When to use

- "Detect drift", "what was changed in the console?", unexpected changes in a plan
- Setting up scheduled drift detection
- "Will this change increase our bill?", reviewing scaling or instance size changes

## When not to use

- General plan safety (destroys, replacements): `terraform-plan-review`
- Exact prices: the script gives signals, not dollars; use Infracost or the provider's
  pricing calculator, and never invent prices

## Workflow

### Drift

1. **Detect** without changing anything (read-only refresh against the real infrastructure):
   ```bash
   terraform plan -refresh-only -out=drift.tfplan
   terraform show -json drift.tfplan > drift.json
   python3 scripts/drift_cost_review.py drift.json
   ```
   A normal plan also contains `resource_drift`; `-refresh-only` shows drift without
   proposed changes mixed in.
2. **Classify each drifted resource** with the user (decision table in
   [references/drift.md](references/drift.md)):
   - `drift.security` (high): someone changed IAM / security groups / policies outside
     review. Find out who and why (CloudTrail, Activity Log, Cloud Audit Logs) **before**
     anything reverts it - it may be an incident or an emergency fix.
   - `drift.deleted` (high): the object is gone; the next apply re-creates it (empty).
   - `drift.tags` (low): usually tools adding tags; consider `ignore_changes = [tags]`
     or provider `ignore_tags`.
   - `drift.changed`: decide per resource.
3. **Resolve** each item one of three ways and say which: **revert** (apply the normal
   plan), **adopt** (update the code to match reality, plan shows no change), or
   **ignore** (`lifecycle { ignore_changes = [attr] }` with a comment, for attributes
   managed by something else such as autoscaling `desired_capacity`). Accept the
   refresh into state only with `terraform apply -refresh-only` and the user's explicit yes.
4. **Prevent**: scheduled drift detection in CI (workflow in
   [references/drift.md](references/drift.md)), read-only console roles, SCPs/policies
   that block manual changes to Terraform-managed resources.

### Cost

1. **Run on the normal plan:**
   ```bash
   python3 scripts/drift_cost_review.py plan.json
   python3 scripts/drift_cost_review.py plan.json --json --many 3
   ```
   Exit 1 = findings at or above `--fail-on` (default `high`).
2. **Explain the signals** (rules of thumb in [references/cost.md](references/cost.md)):
   new always-on resources (NAT gateways, load balancers, clusters, databases), size
   steps (each instance size step roughly doubles the price within a family), multi-AZ
   (about double for databases), node counts and storage. Say "roughly" and "verify with
   a pricing tool"; never quote a price you did not compute from a source.
3. **For amounts**, suggest Infracost (`infracost breakdown --path plan.json`) or the
   cloud's pricing calculator; Infracost is a separate tool with its own API key.
4. **Suggest cheaper equivalents** where obvious (one NAT gateway for non-prod, Graviton /
   ARM instance families, gp3 instead of io1/gp2, log retention limits, autoscaling
   instead of fixed counts) and let the user decide.

## Output

```
Drift (refresh-only, prod): 4 resources

HIGH  aws_security_group.web: ingress 22 from 0.0.0.0/0 added outside Terraform
      -> ask who added it (CloudTrail AuthorizeSecurityGroupIngress), then revert
HIGH  aws_sqs_queue.jobs: deleted outside Terraform -> apply would re-create it empty
MED   aws_db_instance.main: backup_retention_period 7 -> 1 outside Terraform -> revert
LOW   aws_instance.app: tag Patched added -> ignore_changes or adopt

Cost signals (plan): 3 new NAT gateways (always on, per-hour + per-GB), instance_type
t3.medium -> m5.2xlarge (several size steps up), RDS multi_az on (~2x), storage 100 -> 500 GB,
node group desired 3 -> 10. Get amounts with: infracost breakdown --path plan.json
```
