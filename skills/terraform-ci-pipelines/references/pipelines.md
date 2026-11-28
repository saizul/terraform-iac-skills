# Pipeline patterns

## The safe default (GitHub Actions)

`assets/github-actions-terraform.yml` implements:

1. Pull request: `fmt -check`, `init -lockfile=readonly`, `validate`, `plan -out=tfplan`,
   plan review as a PR comment and job summary. Read-only role.
2. Push to `main`: wait for approval of the `production` environment, re-plan, safety
   gate (`plan_review.py --fail-on critical` stops destroys of stateful resources),
   `apply tfplan`. Apply role. One apply at a time (`concurrency`, no cancel).

Settings that make it safe:

- Branch protection: require the `plan` check and a review for `main`.
- Environment `production`: required reviewers, deployment branches = `main`.
- CODEOWNERS for `infra/**`.
- `-lockfile=readonly` makes init fail if the lock file is out of date instead of
  silently changing it in CI.

## Multiple environments

```
infra/
  modules/...
  envs/dev/       backend + tfvars for dev account
  envs/staging/
  envs/prod/
```

Job per environment (`dev` applies automatically after merge, `prod` waits for
approval), each with its own role and environment. Or a matrix:

```yaml
strategy:
  matrix:
    env: [dev, staging]
environment: ${{ matrix.env }}
concurrency:
  group: terraform-apply-${{ matrix.env }}
  cancel-in-progress: false
```

## GitLab CI

```yaml
stages: [plan, apply]

variables:
  TF_DIR: infra
  TF_IN_AUTOMATION: "true"
  TF_INPUT: "false"

.aws_oidc: &aws_oidc
  id_tokens:
    AWS_TOKEN:
      aud: sts.amazonaws.com
  before_script:
    - >
      export $(printf "AWS_ACCESS_KEY_ID=%s AWS_SECRET_ACCESS_KEY=%s AWS_SESSION_TOKEN=%s"
      $(aws sts assume-role-with-web-identity --role-arn "$ROLE_ARN"
      --role-session-name "gitlab-$CI_PIPELINE_ID" --web-identity-token "$AWS_TOKEN"
      --duration-seconds 3600 --query 'Credentials.[AccessKeyId,SecretAccessKey,SessionToken]'
      --output text))

plan:
  stage: plan
  <<: *aws_oidc
  variables:
    ROLE_ARN: $AWS_PLAN_ROLE_ARN
  script:
    - terraform -chdir=$TF_DIR init -lockfile=readonly
    - terraform -chdir=$TF_DIR plan -out=tfplan
    - terraform -chdir=$TF_DIR show -json tfplan > plan.json
    - python3 tools/plan_review.py plan.json --fail-on none
  rules:
    - if: $CI_PIPELINE_SOURCE == "merge_request_event"

apply:
  stage: apply
  <<: *aws_oidc
  variables:
    ROLE_ARN: $AWS_APPLY_ROLE_ARN
  environment: production
  resource_group: terraform-production     # one apply at a time
  script:
    - terraform -chdir=$TF_DIR init -lockfile=readonly
    - terraform -chdir=$TF_DIR plan -out=tfplan
    - terraform -chdir=$TF_DIR show -json tfplan > plan.json
    - python3 tools/plan_review.py plan.json --fail-on critical
    - terraform -chdir=$TF_DIR apply tfplan
  rules:
    - if: $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH
      when: manual
```

The image needs terraform, the AWS CLI and Python 3. Protect the `production`
environment (protected environments, approvals) in GitLab settings. The audit script
checks GitHub Actions workflows only.

## Plan artifacts

A saved plan contains every sensitive value of the changed resources in plain text. If
you upload it (to apply the exact reviewed plan), set `retention-days: 1`, restrict
artifact access, and never upload `plan.json` for public repositories.

## OpenTofu

Use `opentofu/setup-opentofu@v2` and the `tofu` command; everything else is the same.
OpenTofu can also encrypt state and plan files client-side (state encryption); see the
OpenTofu documentation if plan artifacts must be stored.
