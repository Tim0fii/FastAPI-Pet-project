# One-off "db-bootstrap" task: creates per-service databases and roles on the shared RDS
# instance. Run by scripts/deploy.sh before migrations (idempotent).

data "aws_caller_identity" "current" {}

resource "aws_security_group" "ops" {
  name        = "${var.name}-ops"
  description = "One-off operational ECS tasks (db bootstrap)"
  vpc_id      = module.network.vpc_id
}

#trivy:ignore:AWS-0104
resource "aws_vpc_security_group_egress_rule" "ops_https" {
  security_group_id = aws_security_group.ops.id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
  description       = "AWS APIs (ECR, Secrets Manager, CloudWatch Logs)"
}

resource "aws_vpc_security_group_egress_rule" "ops_postgres" {
  security_group_id = aws_security_group.ops.id
  cidr_ipv4         = module.network.vpc_cidr_block
  ip_protocol       = "tcp"
  from_port         = 5432
  to_port           = 5432
  description       = "RDS"
}

resource "aws_cloudwatch_log_group" "ops" {
  name              = "/ecs/${var.name}-ops"
  retention_in_days = var.log_retention_days
}

data "aws_iam_policy_document" "ops_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
  }
}

resource "aws_iam_role" "ops_execution" {
  name               = "${var.name}-ops-exec"
  assume_role_policy = data.aws_iam_policy_document.ops_assume.json
}

data "aws_iam_policy_document" "ops_execution" {
  statement {
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }
  statement {
    actions   = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"]
    resources = [data.aws_ecr_repository.this["users"].arn]
  }
  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.ops.arn}:*"]
  }
  statement {
    actions   = ["secretsmanager:GetSecretValue"]
    resources = concat([module.database.master_secret_arn], values(module.secrets.db_password_arns))
  }
}

resource "aws_iam_role_policy" "ops_execution" {
  name   = "execution"
  role   = aws_iam_role.ops_execution.id
  policy = data.aws_iam_policy_document.ops_execution.json
}

resource "aws_ecs_task_definition" "db_bootstrap" {
  family                   = "${var.name}-db-bootstrap"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 256
  memory                   = 512
  execution_role_arn       = aws_iam_role.ops_execution.arn

  container_definitions = jsonencode([{
    name      = "app"
    image     = "${data.aws_ecr_repository.this["users"].repository_url}:${var.image_tag}"
    essential = true
    command   = ["python", "-m", "shop_common.db_bootstrap"]
    environment = [
      { name = "DB_HOST", value = module.database.address },
      { name = "DB_PORT", value = tostring(module.database.port) },
      { name = "DB_MASTER_USER", value = module.database.master_username },
      { name = "BOOTSTRAP_SERVICES", value = join(",", local.service_names) },
    ]
    secrets = concat(
      [{ name = "DB_MASTER_PASSWORD", valueFrom = "${module.database.master_secret_arn}:password::" }],
      [for s in local.service_names : { name = "${upper(s)}_DB_PASSWORD", valueFrom = module.secrets.db_password_arns[s] }],
    )
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.ops.name
        awslogs-region        = data.aws_region.current.region
        awslogs-stream-prefix = "db-bootstrap"
      }
    }
  }])

  lifecycle {
    ignore_changes = [container_definitions] # image tag is bumped by CI
  }
}
