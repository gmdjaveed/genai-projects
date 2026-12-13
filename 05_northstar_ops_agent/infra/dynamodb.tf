# Operational DynamoDB tables (single-region us-east-1, PAY_PER_REQUEST for $0 idle cost)

resource "aws_dynamodb_table" "employees" {
  name         = "${var.project_prefix}-employees"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "employee_id"

  attribute {
    name = "employee_id"
    type = "S"
  }
}

resource "aws_dynamodb_table" "pto_requests" {
  name         = "${var.project_prefix}-pto-requests"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "request_id"

  attribute {
    name = "request_id"
    type = "S"
  }
}

resource "aws_dynamodb_table" "expense_claims" {
  name         = "${var.project_prefix}-expense-claims"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "claim_id"

  attribute {
    name = "claim_id"
    type = "S"
  }
}

resource "aws_dynamodb_table" "pending_actions" {
  name         = "${var.project_prefix}-pending-actions"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "action_id"

  attribute {
    name = "action_id"
    type = "S"
  }

  ttl {
    attribute_name = "ttl_epoch"
    enabled        = true
  }
}

resource "aws_dynamodb_table" "audit_log" {
  name         = "${var.project_prefix}-audit-log"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "audit_id"

  attribute {
    name = "audit_id"
    type = "S"
  }
}
