# Drift handling

## Decide per resource

| Situation | Action |
| --- | --- |
| Emergency fix in the console that should stay (hotfix) | Adopt: change the code to match, plan shows no change, merge |
| Unreviewed or unknown change, security-relevant | Investigate first (audit logs), then revert with a normal apply |
| Attribute owned by another system (autoscaling desired count, tags added by tools, Lambda code deployed by CI) | `lifecycle { ignore_changes = [attr] }` with a comment naming the owner |
| Object deleted outside Terraform and it should exist | Apply re-creates it (data is gone; restore from backup if needed) |
| Object deleted on purpose | Remove it from the code (or `removed` block) |
| Value differs only in formatting (JSON policy whitespace, order) | Normalise in code (`jsonencode`, `aws_iam_policy_document`); provider bugs: pin/upgrade provider |

`terraform apply -refresh-only` writes the refreshed values into state without changing
infrastructure. It is useful after adopting, but it also makes Terraform forget what the
code wanted; only run it with the user's explicit approval.

## Finding who changed it

- AWS: CloudTrail event history (e.g. `AuthorizeSecurityGroupIngress`, `PutBucketPolicy`,
  `ModifyDBInstance`), filter by resource name.
- Azure: Activity Log on the resource.
- Google Cloud: Cloud Audit Logs (Admin Activity).

## Scheduled drift detection (GitHub Actions)

```yaml
name: drift
on:
  schedule:
    - cron: "17 6 * * 1-5"
  workflow_dispatch:
permissions:
  contents: read
  id-token: write
  issues: write
jobs:
  drift:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: hashicorp/setup-terraform@v4
        with:
          terraform_wrapper: false
      - uses: aws-actions/configure-aws-credentials@v6
        with:
          role-to-assume: ${{ vars.AWS_PLAN_ROLE_ARN }}   # read-only role
          aws-region: ${{ vars.AWS_REGION }}
      - run: terraform -chdir=infra init -input=false -lockfile=readonly
      - id: plan
        run: terraform -chdir=infra plan -refresh-only -input=false -detailed-exitcode -out=drift.tfplan
        continue-on-error: true
      - if: steps.plan.outcome == 'failure'
        run: |
          terraform -chdir=infra show -json drift.tfplan > drift.json
          python3 tools/drift_cost_review.py drift.json --fail-on none > drift.txt || true
          gh issue create --title "Terraform drift detected" --body-file drift.txt
        env:
          GH_TOKEN: ${{ github.token }}
```

`-detailed-exitcode` returns 2 when there are changes (step "fails"), 1 on errors; tell
the two apart in a real setup (check `steps.plan.outputs.exitcode` if you keep the
setup-terraform wrapper, or capture `$?` in a shell step). HCP Terraform and other
platforms have built-in drift detection as an alternative.
