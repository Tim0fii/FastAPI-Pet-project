terraform {
  required_version = ">= 1.10"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.74"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.9"
    }
  }

  # Partial configuration: bucket/region come from -backend-config (see README / CI).
  backend "s3" {
    key          = "shop/production/terraform.tfstate"
    encrypt      = true
    use_lockfile = true
  }
}

provider "aws" {
  region = var.aws_region
  default_tags {
    tags = {
      Project     = "fastapi-shop-microservices"
      Environment = "production"
      ManagedBy   = "terraform"
    }
  }
}

module "stack" {
  source = "../../modules/stack"

  name         = "shop-production"
  environment  = "production"
  image_tag    = var.image_tag
  admin_emails = var.admin_emails
  alert_emails = var.alert_emails

  vpc_cidr                    = "10.30.0.0/16"
  single_nat_gateway          = false
  min_tasks                   = 2
  max_tasks                   = 6
  db_instance_class           = "db.t4g.small"
  db_multi_az                 = true
  deletion_protection         = true
  enable_waf                  = true
  certificate_arn             = var.certificate_arn
  secret_recovery_window_days = 7
}
