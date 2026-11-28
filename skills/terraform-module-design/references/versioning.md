# Versioning and releasing modules

## Semantic versioning for modules

| Change | Version bump |
| --- | --- |
| Bug fix, docs, new output | patch (1.2.3 -> 1.2.4) |
| New optional input, new optional resource (off by default), refactor with moved blocks | minor (1.2.3 -> 1.3.0) |
| Removed or renamed input/output, new required input, changed default that replaces or destroys resources, raised minimum provider major, raised required_version | major (1.2.3 -> 2.0.0) |

## Release steps

1. Update CHANGELOG.md (Added / Changed / Fixed / Removed; an "Upgrade notes" section for majors).
2. Run `terraform fmt -check -recursive`, `terraform validate` in each example,
   `terraform test`, and the module audit.
3. Tag: `git tag -a v1.3.0 -m "v1.3.0" && git push origin v1.3.0` (the user runs it, or
   you after an explicit yes). Registries (public or private) pick up tags.
4. Callers pin `version = "~> 1.3"` (registry) or `?ref=v1.3.0` (git).

## Non-breaking refactors

Renaming a resource or switching `count` to `for_each` inside a module is a destroy for
every caller unless the module ships `moved` blocks:

```hcl
moved {
  from = aws_instance.this[0]
  to   = aws_instance.this["primary"]
}
```

Keep moved blocks for at least one major version. Use `terraform-state-operations` to
generate them from a plan of an example that uses the old version.

## Monorepo of modules

Tag per module (`network/v1.2.0`) and use `//subdir?ref=network/v1.2.0` sources, or keep
one version for the whole repository. Per-module tags give callers smaller upgrades;
a single version is easier to maintain. Pick one and document it in the README.
