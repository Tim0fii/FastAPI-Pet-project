variable "aws_region" {
  type    = string
  default = "eu-central-1"
}

variable "image_tag" {
  description = "Image tag for the initial task definitions (CI passes the commit SHA)"
  type        = string
}

variable "admin_emails" {
  description = "Emails that get the admin role on registration"
  type        = list(string)
  default     = []
}

variable "alert_emails" {
  type    = list(string)
  default = []
}

variable "certificate_arn" {
  description = "Optional ACM certificate ARN to serve HTTPS"
  type        = string
  default     = null
}
