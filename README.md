# terraform-iac-skills

[![CI](https://github.com/saizul/terraform-iac-skills/actions/workflows/ci.yml/badge.svg)](https://github.com/saizul/terraform-iac-skills/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/saizul/terraform-iac-skills?sort=semver)](https://github.com/saizul/terraform-iac-skills/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Stars](https://img.shields.io/github/stars/saizul/terraform-iac-skills?style=social)](https://github.com/saizul/terraform-iac-skills/stargazers)

**Agent Skills that help Claude Code and Codex review plans, secure HCL, refactor state and run Terraform/OpenTofu safely in CI - with tested, offline scripts instead of guesswork.**

Eight skills for the work that comes up on every infrastructure team: reading a plan
before apply, catching open security groups and public buckets, renaming resources
without destroying them, designing modules people can reuse, keeping variables and
secrets clean, pinning versions, spotting drift and cost jumps, and building a CI
pipeline with OIDC instead of stored cloud keys. Every skill ships a Python script that
uses only the standard library and works offline.

- **Deterministic checks.** The scripts parse `terraform show -json` plans, `.tf` files,
  `.terraform.lock.hcl` and GitHub Actions workflows and report findings with file, line
  and address, as text, JSON, Markdown or SARIF, with CI-friendly exit codes.
- **Safe by default.** Read-only. No `terraform apply`, no cloud API calls, no network.
  Secret values (passwords, tokens, keys, sensitive plan attributes) are never printed,
  only where they are.
- **No setup.** No `terraform init`, no provider downloads, no pip install: a small HCL
  parser is built into the scripts. Terraform and OpenTofu (`.tofu` files,
  `registry.opentofu.org` lock entries) are both supported.
- **Tested.** 300 tests with realistic fixtures (risky plans, insecure AWS/GCP/Azure code,
  lock files, workflows, trust policies), run on Python 3.11-3.13 in CI.

## Skills

| Skill | What it does | Try asking |
| --- | --- | --- |
| [terraform-plan-review](skills/terraform-plan-review/SKILL.md) | Parses plan JSON: destroys and replacements with the attributes forcing them, stateful resources at risk, deletion protection turned off, sensitive and IAM/network changes, imports, moves, drift; Markdown for PR comments | "Is this plan safe to apply? Why does it replace the database?" |
| [terraform-security-scan](skills/terraform-security-scan/SKILL.md) | Offline HCL scanner: 0.0.0.0/0 on SSH/RDP/DB ports, public S3/GCS, unencrypted RDS/EBS/EFS, wildcard IAM and trust policies, IMDSv1, hard-coded secrets, Azure storage; SARIF and inline suppressions | "Security review our infra/ folder before we merge" |
| [terraform-state-operations](skills/terraform-state-operations/SKILL.md) | Turns destroy/create pairs in a plan into `moved` blocks; generates `import` and `removed` blocks; runbooks for state locks, restores and splitting states | "I renamed resources and moved them into a module - stop Terraform from recreating them" |
| [terraform-module-design](skills/terraform-module-design/SKILL.md) | Module boundaries, layout, providers from the root, naming, `terraform test`, semver releases; audit for provider/backend blocks in modules, hard-coded names/regions/account IDs, missing docs | "Turn this copy-pasted VPC code into a reusable module" |
| [terraform-variables-outputs](skills/terraform-variables-outputs/SKILL.md) | Lints variables, outputs, locals and tfvars: types, descriptions, validation, unused/undeclared, secrets not marked sensitive, literal secrets in tfvars | "Clean up variables.tf and outputs.tf in modules/db" |
| [terraform-version-pinning](skills/terraform-version-pinning/SKILL.md) | Audits required_version, required_providers, the lock file (missing providers, constraint violations, single-platform hashes) and module sources (git refs, registry versions) | "Our CI broke after a provider release - how should we pin?" |
| [terraform-drift-cost-review](skills/terraform-drift-cost-review/SKILL.md) | Classifies drift from `-refresh-only` plans (security, deleted, tags) and flags cost signals: new NAT gateways/LBs/clusters, size steps, storage, node counts, multi-AZ | "What changed outside Terraform in prod, and will this PR raise our bill?" |
| [terraform-ci-pipelines](skills/terraform-ci-pipelines/SKILL.md) | GitHub Actions plan-on-PR / apply-on-main workflow with OIDC, AWS roles in Terraform, GitLab CI; audits workflows and trust policies for stored keys, apply on PRs, missing gates, wildcard `sub` | "Set up Terraform in GitHub Actions without AWS access keys" |

## Install

### Claude Code: plugin marketplace (recommended)

```text
/plugin marketplace add saizul/terraform-iac-skills
/plugin install terraform-iac-skills@terraform-iac-skills
```

Or from your shell:

```bash
claude plugin marketplace add saizul/terraform-iac-skills
claude plugin install terraform-iac-skills@terraform-iac-skills
```

Plugin skills are namespaced, e.g. `/terraform-iac-skills:terraform-plan-review`. Claude
also picks them up automatically when your request matches a skill's description.
Update later with `/plugin marketplace update terraform-iac-skills`.

### Claude Code: copy the skills

```bash
git clone https://github.com/saizul/terraform-iac-skills.git
# all projects (personal skills)
mkdir -p ~/.claude/skills && cp -r terraform-iac-skills/skills/* ~/.claude/skills/
# or just one project
mkdir -p .claude/skills && cp -r terraform-iac-skills/skills/terraform-plan-review .claude/skills/
```

Each release also has one zip per skill and an all-skills zip under
[Releases](https://github.com/saizul/terraform-iac-skills/releases).

### Codex CLI

Codex reads skills from `~/.agents/skills` (all repositories) and `.agents/skills` in a
repository (from the current directory up to the repository root):

```bash
git clone https://github.com/saizul/terraform-iac-skills.git
mkdir -p ~/.agents/skills && cp -r terraform-iac-skills/skills/* ~/.agents/skills/
# or per repository
mkdir -p .agents/skills && cp -r terraform-iac-skills/skills/terraform-security-scan .agents/skills/
```

Codex also ships a `$skill-installer` skill that can install skills from a GitHub
repository; ask it to install from `saizul/terraform-iac-skills`. Skill locations and the
installer are described in the [Codex skills documentation](https://developers.openai.com/codex/skills);
check it if your Codex version behaves differently. [AGENTS.md](AGENTS.md) explains how
Codex and other agents should use these skills.

### Any other agent

The skills follow the open [Agent Skills format](https://agentskills.io/specification):
a folder with `SKILL.md` (YAML frontmatter + instructions), `scripts/`, `references/` and
`assets/`. Point your agent at the folder, or run the scripts yourself; every script has `--help`.

## Usage examples

```text
> Here is plan.json for the prod network change. Can I apply it?
  (Runs plan_review.py: an RDS instance is replaced because
   storage_encrypted changed, deletion_protection goes false. Explains the snapshot-and-
   restore migration instead, and says not to apply.)

> I switched aws_instance.web from count to for_each and the plan wants to destroy both.
  (Runs state_moves.py on the plan and returns two moved blocks; after adding them the
   plan shows "2 to move, 0 to destroy".)

> Review infra/ for security problems before the audit.
  (hcl_security_scan.py finds SSH open to 0.0.0.0/0 via a variable default, an IAM policy
   with Action "*", a hard-coded RDS password - rotate first - and an unencrypted volume,
   with HCL fixes for each.)

> Our deploy workflow uses AWS keys from secrets. Move it to OIDC.
  (ci_workflow_audit.py flags the keys and the missing environment gate, then installs
   the asset workflow and oidc-roles.tf with a trust policy scoped to one repo and the
   production environment.)
```

Run the scripts directly too:

```bash
terraform show -json tfplan > plan.json
python3 skills/terraform-plan-review/scripts/plan_review.py plan.json --markdown
python3 skills/terraform-security-scan/scripts/hcl_security_scan.py infra/ --sarif > tfscan.sarif
python3 skills/terraform-state-operations/scripts/state_moves.py plan.json
python3 skills/terraform-module-design/scripts/module_audit.py modules/vpc
python3 skills/terraform-variables-outputs/scripts/vars_outputs_lint.py infra/ -r
python3 skills/terraform-version-pinning/scripts/pin_audit.py infra/prod
python3 skills/terraform-drift-cost-review/scripts/drift_cost_review.py plan.json
python3 skills/terraform-ci-pipelines/scripts/ci_workflow_audit.py .github/workflows/ --trust-policy trust.json
```

Plan files and plan JSON contain sensitive values in plain text: keep them out of git
and chat, and delete them after review.

## How skills work

At startup the agent loads only each skill's `name` and `description` (about 100 tokens
each). When your request matches a description, it reads that skill's `SKILL.md`: the
workflow, decision points and safety rules. Longer material lives in `references/` and is
read only when a step needs it; `assets/` holds files to copy (a CI workflow, an OIDC
trust policy, Terraform for CI roles). Scripts run as normal commands, so their output is
exact and repeatable.

```
skills/<skill-name>/
  SKILL.md          frontmatter (name, description) + workflow
  scripts/          standalone Python 3 helpers (stdlib only, --help, --json)
  references/       rules, runbooks, patterns
  assets/           files to copy into your repository
```

## FAQ

**Do the scripts run Terraform or talk to my cloud?**
No. They read files you already have: `.tf`, `.tfvars`, `.terraform.lock.hcl`, plan JSON,
workflow YAML, trust policy JSON. Producing a plan (`terraform plan`) is up to you or the
agent with your permission; nothing is ever applied.

**Does the HCL scanner replace Checkov, Trivy or tfsec?**
No. It is a fast, dependency-free first pass for the most common and most dangerous
misconfigurations, useful where installing tools is hard and as an agent's quick check.
Run a full scanner in CI as well if you can; the rule table in
[terraform-security-scan](skills/terraform-security-scan/references/rules.md) lists what it covers.

**OpenTofu?**
Yes. The skills use the same commands with `tofu`, the scripts read `.tofu` files and
OpenTofu lock files, and the CI references cover `opentofu/setup-opentofu`.

**Which clouds?**
Plan review, state operations, drift, pinning, modules and variables are cloud-agnostic.
The security scanner checks AWS, Google Cloud and Azure resources; the CI assets target
GitHub Actions with AWS, with Azure, Google Cloud and GitLab covered in the references.

**Can I use the scripts in CI?**
Yes: every script supports `--json`, exits 1 when findings reach `--fail-on`, and the
scanner writes SARIF for GitHub code scanning.

## Roadmap

Ideas for new skills (great first contributions; see [CONTRIBUTING.md](CONTRIBUTING.md)):

- `terraform-policy-as-code` - OPA/Conftest and Sentinel-style policies on plan JSON, with a starter policy set
- `terraform-tagging-standards` - check required tags and `default_tags`, generate tag maps per environment
- `terraform-import-from-cloud` - inventory unmanaged resources and generate import blocks in bulk
- `terraform-kubernetes-helm` - kubernetes/helm provider pitfalls, cluster bootstrapping order
- `terraform-backend-setup` - S3/GCS/Azure backends with locking, encryption and versioning, migration between backends
- `terraform-testing` - `terraform test` suites, mocks and contract tests for modules
- `terraform-cdk-pulumi-migration` - map CDKTF/Pulumi/CloudFormation stacks to Terraform
- `terraform-upgrade-assistant` - read provider changelogs against your code before a major bump

## Contributing

Contributions are welcome: new rules, new skills, fixtures from real (redacted) projects,
false-positive fixes and better docs. Read [CONTRIBUTING.md](CONTRIBUTING.md) for the
skill template, the quality bar and how to run the validator and tests:

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python tools/validate_skills.py && ruff check . && ruff format --check . && pytest
```

Please follow the [Code of Conduct](CODE_OF_CONDUCT.md) and report security issues
privately as described in [SECURITY.md](SECURITY.md).

Terraform is a trademark of HashiCorp; OpenTofu is a Linux Foundation project. This
project is independent and not affiliated with either.

## License

[MIT](LICENSE) (c) Saizul Amin
