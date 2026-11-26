variable "aws_region" {
  type    = string
  default = "eu-central-1"
}

variable "project" {
  type    = string
  default = "shop"
}

variable "github_repository" {
  description = "owner/name of the GitHub repository allowed to assume the CI roles"
  type        = string
  default     = "Tim0fii/fastapi-shop-microservices"
}
