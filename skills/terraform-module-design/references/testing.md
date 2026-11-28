# Testing modules with terraform test

`terraform test` (Terraform 1.6+; `tofu test` in OpenTofu) runs `*.tftest.hcl` files in
the module root or `tests/`.

## Plan-only assertions (no resources created)

```hcl
# tests/defaults.tftest.hcl
variables {
  name = "test"
}

run "bucket_is_private_by_default" {
  command = plan

  assert {
    condition     = aws_s3_bucket_public_access_block.this.block_public_acls == true
    error_message = "public ACLs must be blocked"
  }
}

run "no_instance_when_disabled" {
  command = plan

  variables {
    create_instance = false
  }

  assert {
    condition     = length(aws_instance.web) == 0
    error_message = "instance must not be created"
  }
}

run "rejects_bad_name" {
  command = plan

  variables {
    name = "Bad_Name"
  }

  expect_failures = [var.name]
}
```

Plan-only runs still need provider credentials for data sources and provider
configuration. Newer Terraform versions offer `mock_provider` and `override_resource` /
`override_data` to run without credentials; check the `terraform test` docs for your version.

## Apply runs

`command = apply` (the default) creates real resources in the configured account and
destroys them at the end. Use a sandbox account, unique names (`run.setup` with
`random_pet`) and a CI job with a timeout; never point tests at production credentials.

## What to test

- Secure defaults (encryption on, public access off).
- Conditional resources (create flags, empty maps).
- Validation rules reject bad input (`expect_failures`).
- Outputs have the expected shape.
