# MCP Lambda backend (get_employee_record) + Amazon Bedrock AgentCore Gateway (MCP + AWS_IAM)

data "archive_file" "employee_record_lambda" {
  type        = "zip"
  source_file = "${path.module}/../lambda/get_employee_record/handler.py"
  output_path = "${path.module}/.terraform/get_employee_record.zip"
}

resource "aws_cloudwatch_log_group" "lambda_employee" {
  name              = "/aws/lambda/${var.project_prefix}-get-employee-record"
  retention_in_days = var.log_retention_days
}

resource "aws_lambda_function" "get_employee_record" {
  function_name    = "${var.project_prefix}-get-employee-record"
  description      = "Read-only HR employee lookup MCP tool backed by DynamoDB"
  role             = aws_iam_role.lambda.arn
  handler          = "handler.lambda_handler"
  runtime          = "python3.13"
  timeout          = 15
  memory_size      = 256
  filename         = data.archive_file.employee_record_lambda.output_path
  source_code_hash = data.archive_file.employee_record_lambda.output_base64sha256

  tracing_config {
    mode = "Active"
  }

  environment {
    variables = {
      EMPLOYEES_TABLE = aws_dynamodb_table.employees.name
    }
  }

  depends_on = [
    aws_cloudwatch_log_group.lambda_employee,
    aws_iam_role_policy.lambda
  ]
}

resource "aws_bedrockagentcore_gateway" "ops" {
  name            = "${var.project_prefix}-mcp-gateway"
  description     = "MCP Gateway exposing read-only Northstar Cloud HR tools via AWS_IAM SigV4"
  role_arn        = aws_iam_role.gateway.arn
  authorizer_type = "AWS_IAM"
  protocol_type   = "MCP"

  depends_on = [aws_iam_role_policy.gateway]
}

resource "aws_bedrockagentcore_gateway_target" "employee_record" {
  name               = "hr-employee-directory"
  gateway_identifier = aws_bedrockagentcore_gateway.ops.gateway_id
  description        = "Lambda MCP target exposing get_employee_record backed by DynamoDB"

  credential_provider_configuration {
    gateway_iam_role {}
  }

  target_configuration {
    mcp {
      lambda {
        lambda_arn = aws_lambda_function.get_employee_record.arn

        tool_schema {
          inline_payload {
            name        = "get_employee_record"
            description = "Look up a Northstar Cloud employee's HR profile, hire date, tenure, PTO entitlement & balance, and home office stipend usage/eligibility by employee_id (e.g., E-101)."

            input_schema {
              type        = "object"
              description = "Employee identifier lookup payload"

              property {
                name        = "employee_id"
                type        = "string"
                description = "Employee ID such as E-101, E-102, E-103, or E-104"
                required    = true
              }
            }
          }
        }
      }
    }
  }

  depends_on = [
    aws_bedrockagentcore_gateway.ops,
    aws_iam_role_policy.gateway
  ]
}
