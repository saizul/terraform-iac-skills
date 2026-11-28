# Contributing to terraform-iac-skills

Thank you for helping! New rules, new skills, false-positive fixes, fixtures from real
projects (redacted) and clearer docs are all welcome.

- [Ways to contribute](#ways-to-contribute)
- [Good first issues](#good-first-issues)
- [Development setup](#development-setup)
- [Repository layout](#repository-layout)
- [Write a new skill](#write-a-new-skill)
- [Quality bar](#quality-bar)
- [Pull request process](#pull-request-process)

## Ways to contribute

| Size | Idea |
| --- | --- |
| 10 minutes | Fix a typo, clarify a workflow step, add a fix snippet to a reference |
| 30 minutes | Add a fixture that shows a false positive or a missed finding |
| 1-2 hours | Add a rule or check to an existing script (see below) |
| Half a day | Write a new skill from the template |

Comment on an issue before you start so nobody else picks the same one.

## Good first issues

Each of these is self-contained and touches one script and its test file.

1. **terraform-security-scan: CloudFront without TLS 1.2.** Flag
   `aws_cloudfront_distribution` whose `viewer_certificate.minimum_protocol_version` is
   older than `TLSv1.2_2021`, and `viewer_protocol_policy = "allow-all"`.
2. **terraform-security-scan: RDS/Aurora backups.** Report `backup_retention_period = 0`
   on `aws_db_instance` / `aws_rds_cluster` as medium.
3. **terraform-security-scan: GCP firewall `source_tags`.** Treat rules that use
   `source_tags` or `source_service_accounts` as not internet-facing, with a test.
4. **terraform-security-scan: `.tf.json` support.** Load `*.tf.json` files into the same
   Block/Attr model so JSON configurations are scanned too.
5. **terraform-plan-review: `--ignore` addresses.** Accept glob patterns
   (`module.sandbox.*`) whose findings are dropped, for noisy known changes.
6. **terraform-plan-review: replace reason summary.** Group replacements by the attribute
   that forces them ("3 resources replaced because of `ami`").
7. **terraform-state-operations: module renames.** When every resource under
   `module.a` is deleted and the same set appears under `module.b`, suggest one
   `moved { from = module.a  to = module.b }` instead of one block per resource.
8. **terraform-version-pinning: required_version vs lock file.** Warn when a lock file
   contains providers that require a newer CLI than `required_version` allows (use a
   small table of known minimums; document it).
9. **terraform-variables-outputs: `nullable = false` for collections.** Suggest
   `nullable = false` on map/list variables with a `{}`/`[]` default.
10. **terraform-drift-cost-review: GCP and Azure size ladders.** Rank `e2-small` /
    `Standard_D4s_v5` style sizes so up/down detection works for them too.
11. **terraform-ci-pipelines: GitLab CI audit.** Parse `.gitlab-ci.yml` for stored cloud
    keys, apply in merge request pipelines and missing `resource_group`.
12. **New skill: `terraform-policy-as-code`** (see the roadmap in the README).

## Development setup

```bash
git clone https://github.com/saizul/terraform-iac-skills.git
cd terraform-iac-skills
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt

python tools/validate_skills.py        # SKILL.md frontmatter, sections, links, assets, marketplace listing
python tools/sync_hcl_parser.py --check
ruff check . && ruff format --check .
pytest
```

PyYAML is optional; without it the workflow-asset YAML test is skipped. Terraform itself
is not needed for the tests.

To try your changes in Claude Code, either copy a skill to `~/.claude/skills/` or add
your checkout as a local marketplace:

```bash
claude plugin marketplace add ./terraform-iac-skills
claude plugin install terraform-iac-skills@terraform-iac-skills
```

For Codex, copy the skill folder to `~/.agents/skills/`.

## Repository layout

```
.claude-plugin/
  marketplace.json      marketplace + plugin entry listing every skill
  plugin.json           plugin manifest (name, version, author)
skills/<name>/
  SKILL.md              frontmatter + workflow (the part agents read)
  scripts/*.py          standalone helpers, Python 3.8+ stdlib only
  references/*.md       detail loaded on demand
  assets/               files users copy (workflow, trust policy, Terraform)
templates/skill/        copy this to start a new skill
tests/
  test_<skill>.py       one test module per skill, plus test_hcl_parser.py
  fixtures/plans/       plan JSON (risky, safe, refactor, drift/cost, errored, state)
  fixtures/tf/<case>/   HCL fixtures (insecure, secure, vars-*, pin-*, module-*)
  fixtures/ci/          workflows and trust policies
tools/
  validate_skills.py    repository validator
  sync_hcl_parser.py    keeps the embedded HCL parser identical in every script
```

## Write a new skill

1. Open a "New skill proposal" issue first so we can agree on scope.
2. Copy the template:
   ```bash
   cp -r templates/skill skills/terraform-my-skill
   mv skills/terraform-my-skill/scripts/your_script.py skills/terraform-my-skill/scripts/my_check.py
   ```
3. Edit `SKILL.md`:
   - `name` equals the folder name: lowercase letters, digits, single hyphens, max 64 chars.
   - `description` (max 1024 chars) says **what** it does with concrete keywords and
     **when** to use it, starting the second part with "Use when ...". This text decides
     whether the agent picks the skill, so list the phrases and error messages users type.
   - Required sections: `## When to use`, `## When not to use`, `## Workflow`, `## Output`.
   - Workflow steps are imperative and numbered, with exact commands, decision points and
     the point where the agent must ask before changing anything.
   - Keep it under 400 lines; move tables, snippets and long configs to `references/`.
4. Write the script: `argparse` with a useful `--help`, `--json` output, exit codes
   0 (ok) / 1 (findings) / 2 (error), read-only, no network, never print secret values.
   If it reads `.tf` files, paste the parser section from `hcl_security_scan.py` (between
   the `hcl-parser` markers) and run `python tools/sync_hcl_parser.py --check`.
5. Add `tests/test_terraform_my_skill.py`. Reuse fixtures where possible and add new ones
   for your cases. Cover a bad input, a good input with no findings, edge cases and the
   CLI exit codes.
6. Add the skill to `.claude-plugin/marketplace.json` (`plugins[0].skills`), the README
   skills table, the table in `AGENTS.md`, the bug report dropdown and `CHANGELOG.md`
   under "Unreleased".
7. Run the validator, ruff and pytest.

## Quality bar

- **Grounded in real Terraform.** Resource types, argument names and plan JSON keys must
  match the provider and Terraform documentation. Link the docs in the PR for new rules.
- **Safety first.** A skill must never tell the agent to apply, destroy, push state or
  change cloud or repository settings without showing the change and getting confirmation.
- **Deterministic where it matters.** If a step is "parse this plan and find X", write a
  script and test it instead of relying on the model reading a 20,000-line plan.
- **Low false positives.** If a rule is often wrong, lower its severity or drop it, and
  document known false positives in the rule table.
- **Fake data only.** Use `example.com`, account `111122223333`, documentation CIDRs and
  fake secrets built so secret scanners do not match the repository.

## Pull request process

1. Fork, create a branch, make focused commits.
2. Make sure CI passes locally (validator, parser sync, ruff, pytest).
3. Fill in the pull request template.
4. A maintainer reviews within a few days. Small, focused pull requests are merged fastest.

By contributing you agree that your contributions are licensed under the MIT License.
