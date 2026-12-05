# Requires AWS provider >= 6.64.0 for managed_knowledge_base_configuration
# and managed_knowledge_base_connector_configuration support.
terraform {
  required_version = ">= 1.6.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 6.64.0"
    }
  }
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project     = var.project_prefix
      ManagedBy   = "Terraform"
      Environment = "sandbox"
    }
  }
}
