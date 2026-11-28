data "aws_region" "current" {}

resource "aws_s3_bucket" "assets" {
  bucket_prefix = "${var.name}-assets-"
}

resource "aws_instance" "web" {
  count         = var.create_instance ? 1 : 0
  ami           = "ami-0abcdef1234567890"
  instance_type = "t3.micro"

  tags = {
    Name = "${var.name}-web"
  }
}
