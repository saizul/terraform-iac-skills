variable "region" {
  type = string
}

variable "db_password" {
  description = "Database master password"
  type        = string
  default     = "example-only"
}

variable "environment" {
  description = "Deployment environment"
  type        = string
}

variable "unused_flag" {
  description = "Not used anywhere"
  type        = bool
  default     = false
}

variable "Settings" {
  description = "Free-form settings"
  type        = any
}

variable "instance_count" {
  description = "How many instances"
}
