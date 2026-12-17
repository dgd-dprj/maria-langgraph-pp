# Alarmes de infra da produção em SP (#583): entrada em alarme e volta ao normal chegam ao grupo pelo tópico de avisos.
# Aplicar só por -target e com OK escrito do Ícaro (ver CLAUDE.md desta pasta).
# Só produção: a task do release e o banco de testes não têm alarme.

# Quem pode publicar no tópico, além da própria conta (a declaração padrão do SNS é mantida): o CloudWatch (alarmes)
# e o Budgets (orçamento do ECR), sempre dentro desta conta.
data "aws_caller_identity" "atual" {}

data "aws_iam_policy_document" "avisos_topico" {
  statement {
    sid       = "DonoDaContaAdministra"
    effect    = "Allow"
    actions   = ["sns:Publish", "sns:Subscribe", "sns:Receive", "sns:GetTopicAttributes", "sns:SetTopicAttributes", "sns:ListSubscriptionsByTopic", "sns:AddPermission", "sns:RemovePermission", "sns:DeleteTopic"]
    resources = [aws_sns_topic.avisos.arn]
    principals {
      type        = "AWS"
      identifiers = ["*"]
    }
    condition {
      test     = "StringEquals"
      variable = "AWS:SourceOwner"
      values   = [data.aws_caller_identity.atual.account_id]
    }
  }

  statement {
    sid       = "CloudWatchPublicaAlarmes"
    effect    = "Allow"
    actions   = ["sns:Publish"]
    resources = [aws_sns_topic.avisos.arn]
    principals {
      type        = "Service"
      identifiers = ["cloudwatch.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.atual.account_id]
    }
  }

  statement {
    sid       = "BudgetsPublicaOrcamento"
    effect    = "Allow"
    actions   = ["sns:Publish"]
    resources = [aws_sns_topic.avisos.arn]
    principals {
      type        = "Service"
      identifiers = ["budgets.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.atual.account_id]
    }
  }
}

resource "aws_sns_topic_policy" "avisos" {
  arn    = aws_sns_topic.avisos.arn
  policy = data.aws_iam_policy_document.avisos_topico.json
}

locals {
  alarme_aviso = [aws_sns_topic.avisos.arn]
}

resource "aws_cloudwatch_metric_alarm" "prod_sem_tarefa" {
  count = var.alarmes_infra ? 1 : 0

  alarm_name          = "Produção sem tarefa rodando"
  alarm_description   = "O serviço ${aws_ecs_service.api_prod.name} ficou 5 minutos sem nenhuma tarefa rodando: a Maria de produção está fora do ar."
  namespace           = "ECS/ContainerInsights"
  metric_name         = "RunningTaskCount"
  dimensions          = { ClusterName = aws_ecs_cluster.main.name, ServiceName = aws_ecs_service.api_prod.name }
  statistic           = "Minimum"
  period              = 60
  evaluation_periods  = 5
  datapoints_to_alarm = 5
  comparison_operator = "LessThanThreshold"
  threshold           = 1
  treat_missing_data  = "breaching" # sem tarefa, o Container Insights nem publica a métrica
  alarm_actions       = local.alarme_aviso
  ok_actions          = local.alarme_aviso
}

resource "aws_cloudwatch_metric_alarm" "banco_pouco_espaco" {
  count = var.alarmes_infra ? 1 : 0

  alarm_name          = "Banco de produção com pouco espaço"
  alarm_description   = "O espaço livre do banco ${aws_db_instance.main.identifier} ficou abaixo de ${var.alarme_banco_espaco_livre_gib} GiB."
  namespace           = "AWS/RDS"
  metric_name         = "FreeStorageSpace"
  dimensions          = { DBInstanceIdentifier = aws_db_instance.main.identifier }
  statistic           = "Minimum"
  period              = 300
  evaluation_periods  = 1
  comparison_operator = "LessThanThreshold"
  threshold           = var.alarme_banco_espaco_livre_gib * 1024 * 1024 * 1024
  treat_missing_data  = "missing"
  alarm_actions       = local.alarme_aviso
  ok_actions          = local.alarme_aviso
}

resource "aws_cloudwatch_metric_alarm" "banco_cpu_alta" {
  count = var.alarmes_infra ? 1 : 0

  alarm_name          = "Banco de produção com CPU alta"
  alarm_description   = "A CPU do banco ${aws_db_instance.main.identifier} ficou acima de ${var.alarme_banco_cpu_percentual}% por 10 minutos."
  namespace           = "AWS/RDS"
  metric_name         = "CPUUtilization"
  dimensions          = { DBInstanceIdentifier = aws_db_instance.main.identifier }
  statistic           = "Average"
  period              = 300
  evaluation_periods  = 2
  datapoints_to_alarm = 2
  comparison_operator = "GreaterThanThreshold"
  threshold           = var.alarme_banco_cpu_percentual
  treat_missing_data  = "missing"
  alarm_actions       = local.alarme_aviso
  ok_actions          = local.alarme_aviso
}

# #550: o Verde recusou o token da produção por 6 dias (401) e ninguém soube. Cada consulta tenta até 3 vezes, então
# o limite padrão (5 por hora) dispara com pouco mais de 1 consulta recusada. O aviso chega pelo tópico de avisos.
resource "aws_cloudwatch_log_metric_filter" "verde_401_prod" {
  count = var.alarmes_infra ? 1 : 0

  name           = "verde-401-prod"
  log_group_name = aws_cloudwatch_log_group.api_prod.name
  pattern        = "{ $.evento = \"verde_chamada\" && $.status = 401 }"

  metric_transformation {
    name          = "Verde401"
    namespace     = "MariaLanggraphPP/Prod"
    value         = "1"
    default_value = "0"
  }
}

resource "aws_cloudwatch_metric_alarm" "verde_401_prod" {
  count = var.alarmes_infra ? 1 : 0

  alarm_name          = "Verde recusando o token da produção (401)"
  alarm_description   = "Mais de ${var.alarme_verde_401_por_hora} respostas 401 do Verde em 1 hora na produção: o token pode ter sido invalidado. Confira o token (GET /autenticacao/token/status) e o workflow verificar-token-verde. Logs: filter evento = 'verde_chamada' and status = 401."
  namespace           = "MariaLanggraphPP/Prod"
  metric_name         = "Verde401"
  statistic           = "Sum"
  period              = 3600
  evaluation_periods  = 1
  comparison_operator = "GreaterThanThreshold"
  threshold           = var.alarme_verde_401_por_hora
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarme_aviso
  ok_actions          = local.alarme_aviso

  depends_on = [aws_cloudwatch_log_metric_filter.verde_401_prod]
}
