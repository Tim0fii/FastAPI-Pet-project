variable "name" {
  description = "Environment prefix, e.g. shop-staging"
  type        = string
}

variable "service" {
  description = "Service name, e.g. orders"
  type        = string
}

variable "image" {
  description = "Full image reference (repository:tag)"
  type        = string
}

variable "ecr_repository_arn" {
  type = string
}

variable "cluster_arn" {
  type = string
}

variable "cluster_name" {
  type = string
}

variable "vpc_id" {
  type = string
}

variable "private_subnet_ids" {
  type = list(string)
}

variable "alb_security_group_id" {
  type = string
}

variable "target_group_arn" {
  type = string
}

variable "service_discovery_namespace_id" {
  type = string
}

variable "environment" {
  description = "Plain environment variables"
  type        = map(string)
  default     = {}
}

variable "secrets" {
  description = "Env var name -> Secrets Manager ARN (optionally ARN:json-key::)"
  type        = map(string)
  default     = {}
}

variable "publish_topic_arns" {
  type    = list(string)
  default = []
}

variable "consume_queue_arns" {
  type    = list(string)
  default = []
}

variable "cpu" {
  type    = number
  default = 512
}

variable "memory" {
  type    = number
  default = 1024
}

variable "min_count" {
  type    = number
  default = 1
}

variable "max_count" {
  type    = number
  default = 4
}

variable "cpu_target_percent" {
  type    = number
  default = 60
}

variable "log_retention_days" {
  type    = number
  default = 30
}

variable "enable_xray" {
  type    = bool
  default = true
}

variable "otel_collector_image" {
  type    = string
  default = "public.ecr.aws/aws-observability/aws-otel-collector:v0.51.0"
}

variable "vpc_cidr_block" {
  type = string
}

variable "messaging_kms_key_arn" {
  description = "KMS key encrypting the SNS topics (needed by publishers)"
  type        = string
  default     = null
}
