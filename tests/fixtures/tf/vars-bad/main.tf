locals {
  name_prefix = "app-${var.environment}"
  leftover    = "never used"
}

resource "random_password" "db" {
  length = 24
}

resource "aws_db_instance" "main" {
  identifier = "${local.name_prefix}-db"
  password   = var.db_password
  count      = var.instance_count
}

resource "aws_instance" "web" {
  ami           = var.ami_id
  instance_type = "t3.micro"
  tags          = { Region = var.region, Settings = jsonencode(var.Settings) }
}
