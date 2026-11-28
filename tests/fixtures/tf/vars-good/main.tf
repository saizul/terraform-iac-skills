locals {
  common_tags = merge(var.tags, { Environment = var.environment })
}

resource "aws_db_instance" "main" {
  identifier = "app-${var.environment}"
  password   = var.db_password
  tags       = local.common_tags
}
