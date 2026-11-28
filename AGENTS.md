# AGENTS.md

Guidance for Codex CLI and other coding agents that use or work on this repository.

## Using the skills

The skills live in `skills/<name>/SKILL.md` and follow the Agent Skills format. Codex
discovers them when they are copied to `~/.agents/skills/` or `.agents/skills/` (see
README "Install"). If you are reading this file inside the repository instead:

1. Pick the skill whose `description` matches the user's request:

   | Request is about | Skill |
   | --- | --- |
   | a plan, "safe to apply?", forces replacement, destroys | `terraform-plan-review` |
   | security review of .tf code, open ports, public buckets, IAM wildcards, secrets in code | `terraform-security-scan` |
   | renames, moving into modules, count -> for_each, import, state mv/rm, locks | `terraform-state-operations` |
   | creating, reviewing, testing or versioning modules | `terraform-module-design` |
   | variables.tf, outputs.tf, tfvars, validation, sensitive values | `terraform-variables-outputs` |
   | version constraints, lock file, provider upgrades, module refs | `terraform-version-pinning` |
   | drift, refresh-only, changes outside Terraform, cost of a change | `terraform-drift-cost-review` |
   | GitHub Actions / GitLab CI for Terraform, OIDC, trust policies | `terraform-ci-pipelines` |

2. Read that `SKILL.md` completely and follow its Workflow section in order.
3. Paths such as `scripts/x.py`, `references/y.md` and `assets/z.yml` are relative to the
   skill folder. `${CLAUDE_SKILL_DIR}` in the text means that folder; Codex does not expand it.
4. Read files in `references/` only when a workflow step points to them.

## Safety rules (apply to every skill)

- The scripts are read-only and work on files. Never run `terraform apply`, `destroy`,
  `import` (CLI), `state mv/rm/push`, `force-unlock` or `apply -refresh-only` unless the
  user explicitly asks for that exact command; show it first and wait for confirmation.
  `terraform plan`, `show`, `validate`, `fmt -check` are fine when the user agreed to run
  Terraform at all (plan reads real infrastructure with their credentials).
- Never print, paste or commit secrets: cloud keys, tokens, passwords, state files, plan
  files, plan JSON, `.tfvars` with secrets. The scripts hide values; keep it that way when
  summarising. State and plan files contain secrets in plain text.
- When a hard-coded secret is found, tell the user to rotate it; removing it from the
  code is not enough (git history, state, CI logs).
- Do not create cloud roles, change repository settings or push tags yourself; give the
  user the exact steps or code.
- Prefer declarative, reviewable changes (`moved`, `import`, `removed` blocks, code
  changes) over imperative state commands.

## Working on this repository

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python tools/validate_skills.py   # frontmatter, sections, links, assets, marketplace listing
python tools/sync_hcl_parser.py --check
ruff check . && ruff format --check .
pytest
```

- Scripts: Python 3.8+ standard library only, `#!/usr/bin/env python3`, `argparse` with
  `--help`, `--json` where output is structured, exit 0/1/2 (ok / findings / error).
- Scripts must stay standalone (one file each, no shared module) so a single skill folder
  can be copied on its own. The HCL parser is therefore embedded in four scripts between
  `# --- hcl-parser start` and `# --- hcl-parser end ---`. Edit it in
  `skills/terraform-security-scan/scripts/hcl_security_scan.py`, then run
  `python tools/sync_hcl_parser.py`; a test fails if the copies differ.
- Every script needs tests in `tests/test_<skill_with_underscores>.py`. Fixtures: plan
  JSON in `tests/fixtures/plans/`, HCL in `tests/fixtures/tf/<case>/`, CI files in
  `tests/fixtures/ci/`. Use `example.com`, account `111122223333`, documentation CIDRs
  (192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24) and obviously fake secrets that
  secret scanners do not match.
- Keep each `SKILL.md` under 400 lines; move detail to `references/`.
- A new skill must be added to `.claude-plugin/marketplace.json` (`plugins[0].skills`), the
  README table, the table above, the bug report dropdown and `CHANGELOG.md`. The validator
  enforces the manifest.
