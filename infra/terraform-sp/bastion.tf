# Bastion opcional (#622) para consultar o banco de produção pelo terminal. Fica DESLIGADO por padrão (bastion_enabled = false):
# o `plan` sem -var dá `No changes`. Sem IP público, sem porta 22 e sem nenhuma entrada de rede: o acesso é só por SSM Session
# Manager (port forwarding até o RDS Proxy). A saída para o SSM vai pelo NAT (nat_count = 1). O RDS continua aceitando só o Proxy.
variable "bastion_enabled" {
  type        = bool
  default     = false
  description = "Liga o bastion de consulta ao banco (#622). Ligar e desligar com -var e -target, com OK escrito do Ícaro."
}

variable "bastion_instance_type" {
  type        = string
  default     = "t4g.nano"
  description = "Tipo do bastion (ARM). Só repassa o túnel; não roda psql."
}

data "aws_ssm_parameter" "bastion_ami" {
  count = var.bastion_enabled ? 1 : 0
  name  = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-arm64"
}

data "aws_iam_policy_document" "bastion_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

# IAM é global: sufixo -sp para não colidir com a Virgínia.
resource "aws_iam_role" "bastion" {
  count              = var.bastion_enabled ? 1 : 0
  name               = "${var.project}-sp-bastion"
  assume_role_policy = data.aws_iam_policy_document.bastion_assume.json
}

resource "aws_iam_role_policy_attachment" "bastion_ssm" {
  count      = var.bastion_enabled ? 1 : 0
  role       = aws_iam_role.bastion[0].name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_instance_profile" "bastion" {
  count = var.bastion_enabled ? 1 : 0
  name  = "${var.project}-sp-bastion"
  role  = aws_iam_role.bastion[0].name
}

resource "aws_security_group" "bastion" {
  count       = var.bastion_enabled ? 1 : 0
  name        = "${var.project}-${var.environment}-sp-bastion"
  description = "Bastion SSM - sem entrada; sai por 443 (SSM) e 5432 (Proxy)"
  vpc_id      = aws_vpc.main.id

  egress {
    description = "SSM pelo NAT"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  egress {
    description = "Postgres do Proxy (dentro da VPC)"
    from_port   = 5432
    to_port     = 5432
    protocol    = "tcp"
    cidr_blocks = [var.vpc_cidr]
  }

  tags = { Name = "${var.project}-${var.environment}-sp-bastion" }
}

resource "aws_instance" "bastion" {
  count                       = var.bastion_enabled ? 1 : 0
  ami                         = data.aws_ssm_parameter.bastion_ami[0].value
  instance_type               = var.bastion_instance_type
  subnet_id                   = aws_subnet.private[0].id
  vpc_security_group_ids      = [aws_security_group.bastion[0].id]
  iam_instance_profile        = aws_iam_instance_profile.bastion[0].name
  associate_public_ip_address = false

  metadata_options {
    http_tokens   = "required"
    http_endpoint = "enabled"
  }

  root_block_device {
    volume_type = "gp3"
    volume_size = 8
    encrypted   = true
  }

  tags = { Name = "${var.project}-${var.environment}-sp-bastion" }

  lifecycle {
    ignore_changes = [ami] # AMI nova não pode trocar a instância sozinha
  }
}

output "bastion_instance_id" {
  value       = var.bastion_enabled ? aws_instance.bastion[0].id : null
  description = "ID do bastion (alvo do `aws ssm start-session`). Null com o bastion desligado."
}
