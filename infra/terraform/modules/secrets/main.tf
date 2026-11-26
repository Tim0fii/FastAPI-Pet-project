# Application secrets in Secrets Manager. Values are generated here and never leave AWS
# except through ECS task-definition `secrets` (fetched by the task execution role).

resource "random_password" "db" {
  for_each = toset(var.services)
  length   = 32
  special  = false # used inside a libpq connection URL
}

resource "aws_secretsmanager_secret" "db" {
  for_each                = toset(var.services)
  name                    = "${var.name}/${each.key}/db-password"
  description             = "Password of the ${each.key}_svc PostgreSQL role"
  recovery_window_in_days = var.recovery_window_in_days
}

resource "aws_secretsmanager_secret_version" "db" {
  for_each      = toset(var.services)
  secret_id     = aws_secretsmanager_secret.db[each.key].id
  secret_string = random_password.db[each.key].result
}

resource "random_password" "jwt" {
  length  = 64
  special = false
}

resource "aws_secretsmanager_secret" "jwt" {
  name                    = "${var.name}/jwt-secret"
  description             = "HMAC key used to sign/verify access tokens"
  recovery_window_in_days = var.recovery_window_in_days
}

resource "aws_secretsmanager_secret_version" "jwt" {
  secret_id     = aws_secretsmanager_secret.jwt.id
  secret_string = random_password.jwt.result
}
