variable "name" {
  type = string
}

variable "vpc_id" {
  type = string
}

variable "vpc_cidr_block" {
  type = string
}

variable "public_subnet_ids" {
  type = list(string)
}

variable "services" {
  description = "Service name -> listener rule priority and path patterns"
  type = map(object({
    priority      = number
    path_patterns = list(string)
  }))
}

variable "certificate_arn" {
  description = "ACM certificate for HTTPS; when null the ALB serves plain HTTP"
  type        = string
  default     = null
}

variable "enable_waf" {
  type    = bool
  default = true
}

variable "login_rate_limit_per_5min" {
  type    = number
  default = 100
}

variable "deletion_protection" {
  type    = bool
  default = false
}
