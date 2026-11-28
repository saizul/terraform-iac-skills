output "db_password" {
  value = var.db_password
}

output "generated_password" {
  description = "Generated password"
  value       = random_password.db.result
}

output "web" {
  description = "The whole instance"
  value       = aws_instance.web
}

output "WebIP" {
  description = "Public IP"
  value       = aws_instance.web.public_ip
}
