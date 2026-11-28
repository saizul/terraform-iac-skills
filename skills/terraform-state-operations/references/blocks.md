# moved, import and removed blocks

## moved (Terraform 1.1+, OpenTofu)

```hcl
moved {
  from = aws_instance.web          # old address
  to   = aws_instance.app          # new address
}

moved {                            # count -> for_each, one block per instance
  from = aws_instance.web[0]
  to   = aws_instance.web["a"]
}

moved {                            # into a module (written in the calling module)
  from = aws_s3_bucket.logs
  to   = module.storage.aws_s3_bucket.this
}

moved {                            # rename a module call: moves everything inside
  from = module.old_name
  to   = module.new_name
}
```

Rules:

- Addresses are relative to the module that contains the block; a module can only
  refer to its own resources and its child modules.
- Both sides must be the same resource type. Some providers support moves between
  types (`moved` across types needs provider support, e.g. `null_resource` to `terraform_data`);
  otherwise use `removed` (destroy = false) plus `import`.
- Chains are allowed (`a -> b`, later `b -> c`); keep old blocks while anyone may still
  apply an old state.
- In a published module keep moved blocks across at least one major version so callers'
  plans do not destroy anything when they upgrade.

## import (Terraform 1.5+, OpenTofu 1.5+)

```hcl
import {
  to = aws_s3_bucket.assets
  id = "acme-assets-example"
}

import {                                   # 1.7+: for_each in import blocks
  for_each = var.existing_buckets          # map: key => bucket name
  to       = aws_s3_bucket.imported[each.key]
  id       = each.value
}
```

- `terraform plan -generate-config-out=generated.tf` writes configuration for imports
  that have no resource block yet (review it; it includes every attribute).
- The id format is documented per resource ("Import" section in the registry docs).
- Imports run during apply; a plan shows `will be imported`.
- Remove import blocks after the apply, or keep them: once imported they are no-ops.

## removed (Terraform 1.7+, OpenTofu 1.7+)

```hcl
removed {
  from = aws_instance.legacy        # no instance keys: the whole resource
  lifecycle {
    destroy = false                 # forget it, keep the real object
  }
}
```

With `destroy = true` (or without the lifecycle block in Terraform) the object is
destroyed, which is what deleting the resource block would do anyway.

## Imperative fallbacks (older versions, or one-off fixes)

```bash
terraform state list
terraform state show 'aws_instance.web[0]'
terraform state mv 'aws_instance.web[0]' 'aws_instance.web["a"]'
terraform state rm 'aws_instance.legacy'
terraform import aws_s3_bucket.assets acme-assets-example
```

Quote addresses with brackets for the shell. These change state immediately, with no
plan to review and no record in git: back up first and prefer blocks.
