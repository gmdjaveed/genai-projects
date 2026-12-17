# Container 2 (Dockerfile.ui): Gradio Web UI on Amazon ECS Fargate + Target Tracking Auto Scaling

resource "aws_ecr_repository" "ui" {
  name                 = "${var.project_prefix}-ui"
  image_tag_mutability = "MUTABLE"
  force_delete         = true

  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_ecr_lifecycle_policy" "ui" {
  repository = aws_ecr_repository.ui.name

  policy = jsonencode({
    rules = [
      {
        rulePriority = 1
        description  = "Keep last 5 AMD64 Gradio UI container images"
        selection = {
          tagStatus   = "any"
          countType   = "imageCountMoreThan"
          countNumber = 5
        }
        action = {
          type = "expire"
        }
      }
    ]
  })
}

resource "aws_cloudwatch_log_group" "ui" {
  name              = "/ecs/${var.project_prefix}-ui"
  retention_in_days = var.log_retention_days
}

resource "aws_ecs_cluster" "ui" {
  name = "${var.project_prefix}-ui-cluster"
}

resource "aws_ecs_task_definition" "ui" {
  family                   = "${var.project_prefix}-ui-task"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.ui_task_cpu
  memory                   = var.ui_task_memory
  execution_role_arn       = aws_iam_role.ecs_execution.arn
  task_role_arn            = aws_iam_role.ui_task.arn

  runtime_platform {
    cpu_architecture        = "X86_64"
    operating_system_family = "LINUX"
  }

  container_definitions = jsonencode([
    {
      name      = "northstar-ops-ui"
      image     = "${aws_ecr_repository.ui.repository_url}:${var.ui_image_tag}"
      essential = true

      portMappings = [
        {
          containerPort = var.ui_port
          hostPort      = var.ui_port
          protocol      = "tcp"
        }
      ]

      environment = [
        { name = "APP_MODE", value = "aws" },
        { name = "AWS_REGION", value = var.aws_region },
        { name = "AGENT_RUNTIME_ARN", value = var.deploy_agent_runtime ? aws_bedrockagentcore_agent_runtime.ops[0].agent_runtime_arn : "" },
        { name = "AGENT_ENDPOINT_NAME", value = var.deploy_agent_runtime ? aws_bedrockagentcore_agent_runtime_endpoint.ops[0].name : "" },
        { name = "DDB_EMPLOYEES_TABLE", value = aws_dynamodb_table.employees.name },
        { name = "DDB_PTO_REQUESTS_TABLE", value = aws_dynamodb_table.pto_requests.name },
        { name = "DDB_EXPENSE_CLAIMS_TABLE", value = aws_dynamodb_table.expense_claims.name },
        { name = "DDB_PENDING_ACTIONS_TABLE", value = aws_dynamodb_table.pending_actions.name },
        { name = "DDB_AUDIT_LOG_TABLE", value = aws_dynamodb_table.audit_log.name },
        { name = "APP_DEMO_USERS", value = var.app_demo_users },
        { name = "APP_HOST", value = "0.0.0.0" },
        { name = "APP_PORT", value = tostring(var.ui_port) },
        { name = "OTEL_PYTHON_DISTRO", value = "aws_distro" },
        { name = "OTEL_PYTHON_CONFIGURATOR", value = "aws_configurator" },
        { name = "OTEL_SERVICE_NAME", value = "${var.project_prefix}-ui" },
        { name = "OTEL_PROPAGATORS", value = "tracecontext,baggage,xray" },
        { name = "OTEL_TRACES_EXPORTER", value = "otlp" },
        { name = "OTEL_METRICS_EXPORTER", value = "none" },
        { name = "OTEL_LOGS_EXPORTER", value = "none" },
        { name = "OTEL_EXPORTER_OTLP_PROTOCOL", value = "http/protobuf" },
        { name = "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", value = "https://xray.${var.aws_region}.amazonaws.com/v1/traces" },
        { name = "OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED", value = "true" }
      ]

      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.ui.name
          "awslogs-region"        = var.aws_region
          "awslogs-stream-prefix" = "ecs"
        }
      }
    }
  ])

  depends_on = [
    aws_cloudwatch_log_group.ui,
    aws_iam_role_policy_attachment.ecs_execution_managed,
    aws_iam_role_policy.ui_task
  ]
}

resource "aws_ecs_service" "ui" {
  name                              = "${var.project_prefix}-ui-service"
  cluster                           = aws_ecs_cluster.ui.id
  task_definition                   = aws_ecs_task_definition.ui.arn
  desired_count                     = var.ui_desired_count
  launch_type                       = "FARGATE"
  health_check_grace_period_seconds = 60

  network_configuration {
    subnets          = aws_subnet.private[*].id
    security_groups  = [aws_security_group.ecs_ui.id]
    assign_public_ip = false
  }

  load_balancer {
    target_group_arn = aws_lb_target_group.ui.arn
    container_name   = "northstar-ops-ui"
    container_port   = var.ui_port
  }

  depends_on = [
    aws_lb_listener.http,
    aws_iam_role_policy.ui_task
  ]
}

# Target Tracking Auto Scaling (CPU > 80% & Memory > 80%, min=1, max=ui_max_capacity)
# Activated automatically in Pass 2 when ui_desired_count > 0.
resource "aws_appautoscaling_target" "ui" {
  count = var.ui_desired_count > 0 ? 1 : 0

  max_capacity       = var.ui_max_capacity
  min_capacity       = max(1, var.ui_desired_count)
  resource_id        = "service/${aws_ecs_cluster.ui.name}/${aws_ecs_service.ui.name}"
  scalable_dimension = "ecs:service:DesiredCount"
  service_namespace  = "ecs"
}

resource "aws_appautoscaling_policy" "ui_cpu" {
  count = var.ui_desired_count > 0 ? 1 : 0

  name               = "${var.project_prefix}-ui-cpu-scaling"
  policy_type        = "TargetTrackingScaling"
  resource_id        = aws_appautoscaling_target.ui[0].resource_id
  scalable_dimension = aws_appautoscaling_target.ui[0].scalable_dimension
  service_namespace  = aws_appautoscaling_target.ui[0].service_namespace

  target_tracking_scaling_policy_configuration {
    predefined_metric_specification {
      predefined_metric_type = "ECSServiceAverageCPUUtilization"
    }
    target_value       = 80.0
    scale_in_cooldown  = 180
    scale_out_cooldown = 60
  }
}

resource "aws_appautoscaling_policy" "ui_memory" {
  count = var.ui_desired_count > 0 ? 1 : 0

  name               = "${var.project_prefix}-ui-memory-scaling"
  policy_type        = "TargetTrackingScaling"
  resource_id        = aws_appautoscaling_target.ui[0].resource_id
  scalable_dimension = aws_appautoscaling_target.ui[0].scalable_dimension
  service_namespace  = aws_appautoscaling_target.ui[0].service_namespace

  target_tracking_scaling_policy_configuration {
    predefined_metric_specification {
      predefined_metric_type = "ECSServiceAverageMemoryUtilization"
    }
    target_value       = 80.0
    scale_in_cooldown  = 180
    scale_out_cooldown = 60
  }
}
