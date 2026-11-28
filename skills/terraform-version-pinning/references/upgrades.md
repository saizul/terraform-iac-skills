# Upgrading providers and the CLI

## Provider major upgrade (example: AWS 5 -> 6)

1. Read the provider's upgrade guide (registry docs, "Guides" section) and changelog.
2. Upgrade in the lowest environment first, one provider major per change.
3. Change the constraint (`~> 5.80` -> `~> 6.0`) and run `terraform init -upgrade`.
4. `terraform plan`: look for replacements, removed arguments, new defaults. Review with
   terraform-plan-review. Deprecation warnings in the plan output list what to change next.
5. Commit `versions.tf` and `.terraform.lock.hcl` together; apply; repeat per environment.

## CLI upgrade

- Within 1.x, Terraform keeps compatibility promises for the language and state; still
  upgrade one minor at a time for large jumps and read each release's upgrade notes.
- State written by a newer CLI cannot be used by an older one: upgrade CI and all
  developers together, and bump `required_version` in the same change.
- OpenTofu and Terraform diverge in newer features; when switching, follow the OpenTofu
  migration guide for the exact versions involved.

## Dependabot

```yaml
# .github/dependabot.yml
version: 2
updates:
  - package-ecosystem: terraform
    directory: /infra/prod
    schedule:
      interval: weekly
  - package-ecosystem: github-actions
    directory: /
    schedule:
      interval: weekly
```

One entry per root module directory.

## Renovate

```json
{
  "extends": ["config:recommended"],
  "terraform": { "enabled": true },
  "packageRules": [
    { "matchManagers": ["terraform"], "matchUpdateTypes": ["major"], "dependencyDashboardApproval": true }
  ]
}
```

Renovate can also update `.terraform.lock.hcl`; check its Terraform manager docs for
lock file maintenance options.
