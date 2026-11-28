# Fix snippets

## Admin access without an open port (AWS)

```hcl
# No ingress on 22: connect with SSM Session Manager.
resource "aws_iam_role_policy_attachment" "ssm" {
  role       = aws_iam_role.instance.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}
```

If SSH is required, restrict it:

```hcl
resource "aws_vpc_security_group_ingress_rule" "ssh_office" {
  security_group_id = aws_security_group.bastion.id
  cidr_ipv4         = var.office_cidr        # e.g. "203.0.113.0/24"
  from_port         = 22
  to_port           = 22
  ip_protocol       = "tcp"
}
```

## Private S3 bucket

```hcl
resource "aws_s3_bucket_public_access_block" "this" {
  bucket                  = aws_s3_bucket.this.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "this" {
  bucket = aws_s3_bucket.this.id
  rule {
    object_ownership = "BucketOwnerEnforced"     # disables ACLs
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "this" {
  bucket = aws_s3_bucket.this.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.this.arn
    }
  }
}
```

## Least-privilege IAM

```hcl
data "aws_iam_policy_document" "app" {
  statement {
    actions   = ["s3:GetObject", "s3:PutObject"]
    resources = ["${aws_s3_bucket.this.arn}/uploads/*"]
  }
}
```

Generate a starting point from real usage with IAM Access Analyzer policy generation
(CloudTrail-based) instead of guessing.

## Secrets without literals

```hcl
variable "db_password" {
  type      = string
  sensitive = true          # supply via TF_VAR_db_password or a secret store
}

# Or let RDS manage it in Secrets Manager (no secret in Terraform at all):
resource "aws_db_instance" "main" {
  manage_master_user_password = true
  # ...
}
```

Sensitive values still land in state; protect the state backend (encryption, access
control, versioning). Newer Terraform versions support ephemeral values and write-only
arguments that keep secrets out of state - check the docs for your version and provider.

## IMDSv2

```hcl
metadata_options {
  http_tokens                 = "required"
  http_put_response_hop_limit = 1        # 2 if containers on the host need IMDS
}
```

## RDS encryption and exposure

```hcl
storage_encrypted   = true
kms_key_id          = aws_kms_key.rds.arn
publicly_accessible = false
deletion_protection = true
```

On an existing instance `storage_encrypted` forces replacement: migrate via an
encrypted snapshot restore (see terraform-plan-review references).
