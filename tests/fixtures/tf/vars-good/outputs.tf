output "db_endpoint" {
  description = "Connection endpoint of the database"
  value       = aws_db_instance.main.endpoint
}

output "db_password" {
  description = "Database password, for the migration job"
  value       = var.db_password
  sensitive   = true
}
