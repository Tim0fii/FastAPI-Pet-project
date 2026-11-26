# A complete environment (staging / production) of the shop.

data "aws_region" "current" {}

data "aws_ecr_repository" "this" {
  for_each = toset(local.service_names)
  name     = "${var.ecr_repository_prefix}/${each.key}"
}

locals {
  service_names = ["users", "catalog", "orders", "notifications"]
  namespace     = "${var.name}.local"

  # Routing, messaging permissions and service-specific configuration.
  services = {
    users = {
      priority      = 10
      path_patterns = ["/auth/*", "/users/*"]
      publish       = []
      consume       = []
      environment   = { ADMIN_EMAILS = jsonencode(var.admin_emails) }
    }
    catalog = {
      priority      = 20
      path_patterns = ["/products", "/products/*"]
      publish       = ["stock-events"]
      consume       = ["catalog-order-events"]
      environment = {
        STOCK_EVENTS_TOPIC_ARN = module.messaging.topic_arns["stock-events"]
        ORDER_EVENTS_QUEUE_URL = module.messaging.queue_urls["catalog-order-events"]
      }
    }
    orders = {
      priority      = 30
      path_patterns = ["/orders", "/orders/*"]
      publish       = ["order-events"]
      consume       = ["orders-stock-events"]
      environment = {
        CATALOG_URL            = "http://catalog.${local.namespace}:8000"
        ORDER_EVENTS_TOPIC_ARN = module.messaging.topic_arns["order-events"]
        STOCK_EVENTS_QUEUE_URL = module.messaging.queue_urls["orders-stock-events"]
      }
    }
    notifications = {
      priority      = 40
      path_patterns = ["/notifications", "/notifications/*"]
      publish       = []
      consume       = ["notifications-order-events"]
      environment = {
        ORDER_EVENTS_QUEUE_URL = module.messaging.queue_urls["notifications-order-events"]
      }
    }
  }

  common_environment = {
    ENVIRONMENT = var.environment
    LOG_JSON    = "true"
    LOG_LEVEL   = "INFO"
    AWS_REGION  = data.aws_region.current.region
    DB_HOST     = module.database.address
    DB_PORT     = tostring(module.database.port)
    DB_SSL      = "require"
  }
}

module "network" {
  source             = "../network"
  name               = var.name
  cidr_block         = var.vpc_cidr
  az_count           = var.az_count
  single_nat_gateway = var.single_nat_gateway
}

module "secrets" {
  source                  = "../secrets"
  name                    = var.name
  services                = local.service_names
  recovery_window_in_days = var.secret_recovery_window_days
}

module "messaging" {
  source            = "../messaging"
  name              = var.name
  max_receive_count = var.max_receive_count
}

module "alb" {
  source              = "../alb"
  name                = var.name
  vpc_id              = module.network.vpc_id
  vpc_cidr_block      = module.network.vpc_cidr_block
  public_subnet_ids   = module.network.public_subnet_ids
  certificate_arn     = var.certificate_arn
  enable_waf          = var.enable_waf
  deletion_protection = var.deletion_protection
  services = {
    for k, s in local.services : k => { priority = s.priority, path_patterns = s.path_patterns }
  }
}

resource "aws_ecs_cluster" "this" {
  name = var.name
  setting {
    name  = "containerInsights"
    value = "enabled"
  }
}

resource "aws_service_discovery_private_dns_namespace" "this" {
  name = local.namespace
  vpc  = module.network.vpc_id
}

module "service" {
  source   = "../ecs-service"
  for_each = local.services

  name                           = var.name
  service                        = each.key
  image                          = "${data.aws_ecr_repository.this[each.key].repository_url}:${var.image_tag}"
  ecr_repository_arn             = data.aws_ecr_repository.this[each.key].arn
  cluster_arn                    = aws_ecs_cluster.this.arn
  cluster_name                   = aws_ecs_cluster.this.name
  vpc_id                         = module.network.vpc_id
  vpc_cidr_block                 = module.network.vpc_cidr_block
  private_subnet_ids             = module.network.private_subnet_ids
  messaging_kms_key_arn          = module.messaging.kms_key_arn
  alb_security_group_id          = module.alb.security_group_id
  target_group_arn               = module.alb.target_group_arns[each.key]
  service_discovery_namespace_id = aws_service_discovery_private_dns_namespace.this.id

  environment = merge(local.common_environment, each.value.environment, {
    SERVICE_NAME = each.key
    DB_NAME      = each.key
    DB_USER      = "${each.key}_svc"
  })
  secrets = {
    DB_PASSWORD = module.secrets.db_password_arns[each.key]
    JWT_SECRET  = module.secrets.jwt_secret_arn
  }
  publish_topic_arns = [for t in each.value.publish : module.messaging.topic_arns[t]]
  consume_queue_arns = [for q in each.value.consume : module.messaging.queue_arns[q]]

  cpu                = var.task_cpu
  memory             = var.task_memory
  min_count          = var.min_tasks
  max_count          = var.max_tasks
  log_retention_days = var.log_retention_days
  enable_xray        = var.enable_xray
}

# orders -> catalog (service-to-service HTTP over Cloud Map DNS)
resource "aws_vpc_security_group_ingress_rule" "orders_to_catalog" {
  security_group_id            = module.service["catalog"].security_group_id
  referenced_security_group_id = module.service["orders"].security_group_id
  from_port                    = 8000
  to_port                      = 8000
  ip_protocol                  = "tcp"
  description                  = "orders-service calls catalog-service"
}

module "database" {
  source                = "../database"
  name                  = var.name
  vpc_id                = module.network.vpc_id
  subnet_ids            = module.network.private_subnet_ids
  instance_class        = var.db_instance_class
  multi_az              = var.db_multi_az
  deletion_protection   = var.deletion_protection
  backup_retention_days = var.db_backup_retention_days
  client_security_group_ids = concat(
    [for s in module.service : s.security_group_id],
    [aws_security_group.ops.id],
  )
}

module "monitoring" {
  source                    = "../monitoring"
  name                      = var.name
  alb_arn_suffix            = module.alb.arn_suffix
  target_group_arn_suffixes = module.alb.target_group_arn_suffixes
  dlq_names                 = module.messaging.dlq_names
  alert_emails              = var.alert_emails
}
