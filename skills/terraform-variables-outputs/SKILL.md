---
name: terraform-variables-outputs
description: Lint and improve Terraform/OpenTofu input variables, outputs, locals and tfvars files with a deterministic script - missing descriptions and types, type = any, secret-looking variables not marked sensitive or with literal defaults, unused and undeclared variables, unused locals, non-snake_case names, enum-like variables without validation blocks, outputs without descriptions, outputs exposing passwords/keys/tokens without sensitive = true, outputs returning whole resource objects, tfvars keys no variable declares and literal secrets in committed tfvars (values never printed). Also covers writing good variable types (object with optional()), validation rules, nullable, sensitive and ephemeral values. Use when the user asks to clean up variables.tf or outputs.tf, review a module's interface, "terraform validate warns about undeclared variable", wants validation blocks, or asks how to handle secrets in variables and tfvars.
license: MIT
compatibility: Python 3.8+ standard library only. Works offline on .tf and .tfvars files.
metadata:
  author: Saizul Amin
  version: "0.1.0"
---

# Terraform variables and outputs

A module's variables and outputs are its API. Make them typed, documented, validated
and secret-safe. The script finds the mechanical problems; you design the interface.

Paths below are relative to this skill's folder (in Claude Code: `${CLAUDE_SKILL_DIR}`).

## When to use

- "Clean up our variables", "review this module's inputs/outputs"
- Secrets in variables, outputs or tfvars; "Output refers to sensitive values"
- Adding validation, better types, defaults; removing unused variables
- `Value for undeclared variable` warnings from tfvars

## When not to use

- Module layout, versioning and README: `terraform-module-design`
- Secrets hard-coded in resources and other misconfigurations: `terraform-security-scan`
- Provider/module version constraints: `terraform-version-pinning`

## Workflow

1. **Run the linter** on each module directory (root modules and shared modules):
   ```bash
   python3 scripts/vars_outputs_lint.py modules/network
   python3 scripts/vars_outputs_lint.py infra/ -r                     # every directory with .tf files
   python3 scripts/vars_outputs_lint.py envs/prod --var-file envs/prod/secrets.tfvars --json
   ```
   Exit 1 = findings at or above `--fail-on` (default `medium`). Secret values are never printed.
2. **Fix secrets first.**
   - `tfvars.secret` / `variable.secret_default`: the value is in git history. Tell the
     user to rotate it, remove it, and supply it via `TF_VAR_<name>`, the CI secret
     store, or a data source (Secrets Manager, Key Vault, Secret Manager, Vault).
   - `variable.not_sensitive`, `output.not_sensitive`: add `sensitive = true`. Remember
     sensitive values are still stored in state in plain text.
3. **Undeclared and unused.** `variable.undeclared` breaks `terraform validate`;
   `tfvars.undeclared` is usually a typo. Before deleting an unused variable in a shared
   module, check callers (search for `name =` in module blocks): removing an input that
   callers set is a breaking change.
4. **Types and validation.** Replace `any` and untyped variables with precise types;
   use `object({...})` with `optional(attr, default)` for grouped settings; add
   `validation` blocks for enums, CIDRs, name formats. Patterns in
   [references/patterns.md](references/patterns.md).
5. **Outputs.** Every output gets a description. Output the attributes callers need
   (ids, ARNs, endpoints), not whole resource objects (it couples callers to the provider
   schema and can leak sensitive attributes).
6. **Re-run** the linter and `terraform validate` (user runs it, or you if allowed) and
   report before/after counts.

## Output

```
vars/outputs lint: modules/db - 4 high, 3 medium, 5 low

HIGH  var.db_password: secret not marked sensitive; has a literal default (hidden)
      -> rotate it, remove the default, add sensitive = true, pass TF_VAR_db_password
HIGH  output.generated_password: random_password.db.result without sensitive = true
MED   var.instance_count: no type -> type = number + validation (1..10)
MED   tfvars api_token: not declared by any variable (typo?)
LOW   var.region, output.db_password: no description

Patch: variables.tf / outputs.tf diff below.
```
