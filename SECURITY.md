# Security Policy

## Supported versions

| Version | Supported |
| --- | --- |
| 0.1.x | yes |

## What counts as a vulnerability

These skills are run by AI agents against real infrastructure code, so unsafe guidance
is treated like a code vulnerability:

- A script that prints a secret value (sensitive plan attributes, passwords, tokens,
  provider keys, tfvars secrets, credentials in workflows) instead of only its location
- A script that writes files it was not asked to write, makes network calls, runs
  `terraform`/`tofu`, or calls a cloud API
- Command or code injection: crafted `.tf`, plan JSON, lock files, workflows or trust
  policies that make a script execute something, or generated `moved`/`import` blocks
  and shell commands that inject code
- A `SKILL.md` workflow that tells the agent to apply, destroy, push state, force-unlock,
  create credentials or change repository settings without asking the user first
- Security advice that is wrong in a way that leaves users exposed, for example an OIDC
  trust policy in `assets/` that any repository can assume, or a scanner rule that
  reports an open port as safe

A check that misses a problem (false negative) is a normal bug: please open an issue.

## Reporting

Please **do not** open a public issue. Use
[GitHub private vulnerability reporting](https://github.com/saizul/terraform-iac-skills/security/advisories/new)
with the affected skill, version, impact and steps to reproduce. Remove real state,
plans, account IDs, hostnames and secrets from examples.

You will get an answer within 5 working days. Fixes are released as soon as possible and
credited in the changelog unless you prefer otherwise.

Vulnerabilities in Terraform, OpenTofu or a provider should go to those projects, not here.
