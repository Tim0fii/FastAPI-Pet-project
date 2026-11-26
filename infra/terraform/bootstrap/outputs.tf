output "state_bucket" {
  value = aws_s3_bucket.state.bucket
}

output "ci_role_arn" {
  value = aws_iam_role.ci.arn
}

output "deploy_role_arns" {
  value = { for k, r in aws_iam_role.deploy : k => r.arn }
}

output "ecr_registry" {
  value = split("/", aws_ecr_repository.service["users"].repository_url)[0]
}
