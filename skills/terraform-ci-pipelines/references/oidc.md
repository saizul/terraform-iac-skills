# OIDC federation for Terraform in CI

GitHub Actions issues a short-lived OIDC token per job (needs `permissions: id-token: write`).
The cloud trusts tokens from `https://token.actions.githubusercontent.com` and checks claims:

| Claim | Example | Use |
| --- | --- | --- |
| `aud` | `sts.amazonaws.com` (AWS default) | must match what the cloud expects |
| `sub` | `repo:example-org/infra:ref:refs/heads/main` | push to main |
| `sub` | `repo:example-org/infra:environment:production` | job with `environment: production` (replaces the ref form) |
| `sub` | `repo:example-org/infra:pull_request` | pull_request events |
| `sub` | `repo:example-org/infra:ref:refs/tags/v1.2.0` | tag pushes |

Organisations can customise the `sub` claim template (for example to include
`job_workflow_ref`); check the repository's OIDC settings when a trust condition
unexpectedly fails.

## AWS

- IAM OIDC provider for `token.actions.githubusercontent.com`, audience `sts.amazonaws.com`.
- Trust policy with `StringEquals` on `:aud` and `:sub` (use `StringLike` only for
  intended wildcards, never `repo:org/*` for an apply role).
- `aws-actions/configure-aws-credentials` with `role-to-assume` and `aws-region`.
- Two roles: plan (ReadOnlyAccess + state bucket read/write for the lock file) and apply
  (the permissions the stacks need), apply role trusting only the protected environment.

## Azure (azurerm / azuread providers)

- App registration or user-assigned managed identity with a **federated credential**:
  issuer `https://token.actions.githubusercontent.com`, subject e.g.
  `repo:example-org/infra:environment:production`, audience `api://AzureADTokenExchange`.
- In Terraform: `use_oidc = true` in the provider (or `ARM_USE_OIDC=true`), plus
  `ARM_CLIENT_ID`, `ARM_TENANT_ID`, `ARM_SUBSCRIPTION_ID` as non-secret variables.
  The azurerm backend supports OIDC as well (`use_oidc = true`).
- No `ARM_CLIENT_SECRET` anywhere.

## Google Cloud

- Workload Identity Pool + OIDC provider for GitHub with an attribute condition such as
  `assertion.repository == "example-org/infra"` (a condition is required; never leave it open).
- Grant `roles/iam.workloadIdentityUser` on a service account to the principal set for
  the repository, or grant roles directly to the federated principal.
- `google-github-actions/auth` with `workload_identity_provider` (and `service_account`).

## GitLab CI

GitLab issues ID tokens with `id_tokens:` in the job; `sub` looks like
`project_path:group/infra:ref_type:branch:ref:main`. AWS/Azure/Google trust works the same
way with GitLab's issuer URL (`https://gitlab.com` or your instance).

## Pitfalls

- Missing `id-token: write` -> "Credentials could not be loaded" / no token.
- Job-level `permissions:` replaces the workflow-level block entirely; repeat
  `contents: read` there.
- Using `environment:` changes the `sub` claim; trust conditions written for
  `ref:refs/heads/main` stop matching.
- `pull_request` runs from forks cannot request an OIDC token and get no secrets: by design.
