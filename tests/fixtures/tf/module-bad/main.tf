terraform {
  backend "s3" {
    bucket = "acme-tfstate-example"
    key    = "modules/web.tfstate"
    region = "eu-west-1"
  }
}

provider "aws" {
  region = "eu-west-1"
}

variable "enabled" {
  type = bool
}

resource "aws_s3_bucket" "assets" {
  bucket = "acme-web-assets"

  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_instance" "web" {
  count             = var.enabled ? 1 : 0
  ami               = "ami-0abcdef1234567890"
  instance_type     = "t3.micro"
  availability_zone = "eu-west-1a"
  iam_instance_profile = "arn:aws:iam::111122223333:instance-profile/web"
}

output "web_ip" {
  value = aws_instance.web[0].public_ip
}
