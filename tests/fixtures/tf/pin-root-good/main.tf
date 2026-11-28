provider "aws" {
  region = "eu-west-1"
}

module "vpc" {
  source  = "terraform-aws-modules/vpc/aws"
  version = "~> 5.16"
}

module "network" {
  source = "git::https://github.com/example-org/terraform-network.git?ref=v1.4.2"
}

resource "random_id" "suffix" {
  byte_length = 4
}
