output "alb_dns_name" {
  value = module.alb.dns_name
}

output "cluster_name" {
  value = aws_ecs_cluster.this.name
}

output "private_subnet_ids" {
  value = module.network.private_subnet_ids
}

output "services" {
  description = "Per-service data used by scripts/deploy.sh"
  value = {
    for k, s in module.service : k => {
      service_name      = s.service_name
      task_family       = s.task_definition_family
      security_group_id = s.security_group_id
    }
  }
}

output "db_bootstrap" {
  value = {
    task_family       = aws_ecs_task_definition.db_bootstrap.family
    security_group_id = aws_security_group.ops.id
  }
}

output "alerts_topic_arn" {
  value = module.monitoring.alerts_topic_arn
}
