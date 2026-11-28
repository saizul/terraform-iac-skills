# Module design rules

## Make a module when

- The same group of resources is created more than once (per service, per region, per tenant).
- The group has one clear purpose you can name in a few words ("static site with CDN").
- You want to enforce standards (encryption, tags, logging) in one place.

## Do not make a module when

- It wraps a single resource and passes every argument through: callers get a worse API
  than the provider's. Use the resource directly.
- It is "all of production": that is a root module (a configuration), not a module.
- Nobody but one root module will ever call it: use files in the root module instead.

## Boundaries

- Split by lifecycle and ownership: networking changes rarely, apps change daily;
  separate root modules (states) for them, joined by outputs/data sources.
- Split by blast radius: a mistake in one state should not be able to delete another
  team's database.
- Avoid deep nesting (module calling module calling module). Prefer composition in the
  root module: the root wires small modules together.
- Pass dependencies in as inputs (subnet ids, KMS key ARN) instead of looking them up
  inside the module with data sources by name; it keeps the module testable and explicit.

## Conditional and repeated resources

- `for_each` over a map or set of strings keyed by stable names; `count` only for 0/1
  toggles. Removing an element from a `count` list shifts every later index (destroys).
- 0/1 toggles: `count = var.create_x ? 1 : 0`, outputs with `one(resource.x[*].id)`.
- Never derive `for_each` keys from values known only after apply (ids, ARNs).

## Naming

- Accept `var.name` (and optionally `var.tags`) and derive every physical name from it;
  use `name_prefix` / `bucket_prefix` where the provider supports it. Two instances of the
  module must never collide.
- Merge tags: `tags = merge(var.tags, { Module = "web" })`; prefer the provider's
  `default_tags` in the root module for organisation-wide tags.

## Providers

- Reusable modules declare `required_providers` (source + minimum version) and never
  configure providers. A module with its own `provider` block cannot be used with
  `count`, `for_each` or `depends_on`, and removing it from a configuration breaks.
- Modules that need two configurations (e.g. us-east-1 for CloudFront certificates)
  declare `configuration_aliases = [aws.us_east_1]`; the caller passes
  `providers = { aws = aws, aws.us_east_1 = aws.virginia }`.

## Opinions that belong in modules

Encryption on, public access off, deletion protection on for data stores, logs enabled,
least-privilege IAM, sensible tags. Make the secure choice the default and the
insecure one an explicit, documented input.
