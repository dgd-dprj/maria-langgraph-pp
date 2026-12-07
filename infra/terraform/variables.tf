variable "project" {
  type        = string
  default     = "maria-langgraph-pp"
  description = "Nome do projeto (tag e prefixo de recursos)."
}

variable "environment" {
  type        = string
  default     = "prod"
  description = "Ambiente (prod | staging)."
}

variable "aws_region" {
  type        = string
  default     = "us-east-1"
  description = "Região AWS — mesma do stack antigo (mesma VPC/RDS)."
}
