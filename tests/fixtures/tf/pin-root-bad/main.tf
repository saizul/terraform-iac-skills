terraform {
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 4.0"
    }
    random = {
      source = "hashicorp/random"
    }
    cloudflare = {
      source  = "cloudflare/cloudflare"
      version = "~> 4.20"
    }
  }

  backend "s3" {
    bucket = "acme-tfstate-example"
    key    = "prod/terraform.tfstate"
    region = "eu-west-1"
  }
}

provider "aws" {
  region  = "eu-west-1"
  version = "~> 4.0"
}

module "vpc" {
  source = "terraform-aws-modules/vpc/aws"
}

module "network" {
  source = "git::https://github.com/example-org/terraform-network.git"
}

module "dns" {
  source = "git::https://github.com/example-org/terraform-dns.git?ref=main"
}

module "local" {
  source = "./modules/app"
}

resource "random_id" "suffix" {
  byte_length = 4
}

resource "tls_private_key" "deploy" {
  algorithm = "ED25519"
}

resource "terraform_data" "marker" {
  input = "x"
}
