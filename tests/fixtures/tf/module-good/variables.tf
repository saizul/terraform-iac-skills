variable "name" {
  description = "Name prefix for every resource"
  type        = string
}

variable "create_instance" {
  description = "Whether to create the web instance"
  type        = bool
  default     = true
}
