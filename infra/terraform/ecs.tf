# #681: o cluster, a task definition e o serviço ECS da Virgínia foram derrubados (a produção roda em São Paulo, `infra/terraform-sp/`).
# Fica só o log group, para guardar o histórico dos logs (retenção de 30 dias).
# Para religar, reverter o PR da #681 e aplicar por `-target`.
resource "aws_cloudwatch_log_group" "api" {
  name              = "/ecs/${var.project}/api"
  retention_in_days = 30
}
