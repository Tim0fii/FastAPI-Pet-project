output "alb_dns_name" {
  value = module.stack.alb_dns_name
}

output "deploy_config" {
  description = "Consumed by scripts/deploy.sh"
  value = {
    cluster_name       = module.stack.cluster_name
    private_subnet_ids = module.stack.private_subnet_ids
    services           = module.stack.services
    db_bootstrap       = module.stack.db_bootstrap
  }
}
