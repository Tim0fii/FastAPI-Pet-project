variable "name" {
  type = string
}

variable "alb_arn_suffix" {
  type = string
}

variable "target_group_arn_suffixes" {
  type = map(string)
}

variable "dlq_names" {
  type = map(string)
}

variable "alert_emails" {
  type    = list(string)
  default = []
}

variable "five_xx_threshold" {
  type    = number
  default = 5
}

variable "latency_p95_seconds" {
  type    = number
  default = 1
}
