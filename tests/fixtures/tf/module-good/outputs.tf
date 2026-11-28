output "bucket_id" {
  description = "Name of the assets bucket"
  value       = aws_s3_bucket.assets.id
}

output "web_ip" {
  description = "Public IP of the web instance, or null"
  value       = one(aws_instance.web[*].public_ip)
}
