# Requires AWS provider >= 6.64.0 for both Managed Bedrock Knowledge Base
# (managed_knowledge_base_configuration / managed_knowledge_base_connector_configuration)
# and Amazon Bedrock AgentCore (Runtime, Memory, Memory Strategy, Gateway, Gateway Target).
terraform {
  required_version = ">= 1.6.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 6.64.0"
    }
    archive = {
      source  = "hashicorp/archive"
      version = ">= 2.4.0"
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
