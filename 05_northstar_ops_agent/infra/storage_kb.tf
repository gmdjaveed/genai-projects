# Dedicated 05_* S3 handbook bucket + Managed Bedrock Knowledge Base (no OpenSearch hourly fee)

resource "aws_s3_bucket" "handbook" {
  bucket        = "${var.project_prefix}-kb-${local.account_id}"
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "handbook" {
  bucket = aws_s3_bucket.handbook.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_object" "handbook_docs" {
  for_each = fileset("${path.module}/${var.handbook_local_dir}", "*.md")

  bucket       = aws_s3_bucket.handbook.id
  key          = "${var.handbook_s3_prefix}/${each.value}"
  source       = "${path.module}/${var.handbook_local_dir}/${each.value}"
  etag         = filemd5("${path.module}/${var.handbook_local_dir}/${each.value}")
  content_type = "text/markdown; charset=utf-8"

  depends_on = [aws_s3_bucket_public_access_block.handbook]
}

resource "aws_bedrockagent_knowledge_base" "handbook" {
  name        = "${var.project_prefix}-kb"
  description = "Isolated Managed Bedrock Knowledge Base for ${var.project_prefix} Northstar Cloud handbook"
  role_arn    = aws_iam_role.kb_service.arn

  knowledge_base_configuration {
    type = "MANAGED"

    managed_knowledge_base_configuration {
      embedding_model_type = "CUSTOM"
      embedding_model_arn  = "arn:aws:bedrock:${var.aws_region}::foundation-model/${var.embedding_model_id}"

      embedding_model_configuration {
        bedrock_embedding_model_configuration {
          dimensions = 1024
        }
      }
    }
  }

  depends_on = [
    aws_iam_role_policy.kb_service,
    aws_s3_object.handbook_docs
  ]
}

resource "aws_bedrockagent_data_source" "handbook_s3" {
  knowledge_base_id = aws_bedrockagent_knowledge_base.handbook.id
  name              = "${var.project_prefix}-s3-source"

  data_source_configuration {
    type = "MANAGED_KNOWLEDGE_BASE_CONNECTOR"

    managed_knowledge_base_connector_configuration {
      connector_parameters = jsonencode({
        type    = "S3"
        version = "1"
        connectionConfiguration = {
          bucketName           = aws_s3_bucket.handbook.bucket
          bucketOwnerAccountId = local.account_id
        }
        aclEnabled = false
        filterConfiguration = {
          inclusionPrefixes      = ["${var.handbook_s3_prefix}/"]
          maxFileSizeInMegaBytes = "500"
        }
      })

      media_extraction_configuration {
        image_extraction_configuration {
          image_extraction_status = "ENABLED"
        }
      }
    }
  }

  depends_on = [aws_s3_object.handbook_docs]
}
