output "db_password_arns" {
  value = { for k, s in aws_secretsmanager_secret.db : k => s.arn }
}

output "jwt_secret_arn" {
  value = aws_secretsmanager_secret.jwt.arn
}
