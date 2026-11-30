# Avisos da equipe (#577): quem avisa publica neste tópico SNS; o Telegram (Lambda) e o e-mail são destinos.
# Aplicar só por -target e com OK escrito do Ícaro (ver CLAUDE.md desta pasta). O valor do segredo entra por
# `aws secretsmanager put-secret-value` (JSON com `token` e `chat_id`), nunca aqui.
resource "aws_sns_topic" "avisos" {
  name = "${var.project}-avisos-sp"
}

# E-mails assinantes do tópico (cada um confirma pelo link que o SNS manda). Vazio: nenhum e-mail.
resource "aws_sns_topic_subscription" "avisos_email" {
  for_each  = toset(var.avisos_emails)
  topic_arn = aws_sns_topic.avisos.arn
  protocol  = "email"
  endpoint  = each.value
}

resource "aws_secretsmanager_secret" "avisos_telegram" {
  name        = "${var.project}-avisos/telegram"
  description = "Token do bot do Telegram e chat_id do grupo da equipe (JSON com token e chat_id), preenchidos fora do Terraform."
}

data "archive_file" "avisos_telegram" {
  type        = "zip"
  source_file = "${path.module}/lambdas/avisos_telegram/handler.py"
  output_path = "${path.module}/.build/avisos_telegram.zip"
}

data "aws_iam_policy_document" "avisos_lambda_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "avisos_telegram" {
  name               = "${var.project}-avisos-telegram-sp"
  assume_role_policy = data.aws_iam_policy_document.avisos_lambda_assume.json
}

resource "aws_iam_role_policy_attachment" "avisos_telegram_logs" {
  role       = aws_iam_role.avisos_telegram.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

data "aws_iam_policy_document" "avisos_telegram" {
  statement {
    sid       = "LerSegredoDoTelegram"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [aws_secretsmanager_secret.avisos_telegram.arn]
  }
}

resource "aws_iam_role_policy" "avisos_telegram" {
  name   = "ler-segredo-do-telegram"
  role   = aws_iam_role.avisos_telegram.id
  policy = data.aws_iam_policy_document.avisos_telegram.json
}

# Fora da VPC de propósito: precisa só da internet pública (api.telegram.org) e do Secrets Manager.
resource "aws_lambda_function" "avisos_telegram" {
  function_name    = "${var.project}-avisos-telegram-sp"
  role             = aws_iam_role.avisos_telegram.arn
  runtime          = "python3.12"
  handler          = "handler.lambda_handler"
  filename         = data.archive_file.avisos_telegram.output_path
  source_code_hash = data.archive_file.avisos_telegram.output_base64sha256
  timeout          = 20

  environment {
    variables = {
      SEGREDO_ID = aws_secretsmanager_secret.avisos_telegram.name
    }
  }
}

resource "aws_lambda_permission" "avisos_sns" {
  statement_id  = "AllowSnsAvisos"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.avisos_telegram.function_name
  principal     = "sns.amazonaws.com"
  source_arn    = aws_sns_topic.avisos.arn
}

resource "aws_sns_topic_subscription" "avisos_telegram" {
  topic_arn = aws_sns_topic.avisos.arn
  protocol  = "lambda"
  endpoint  = aws_lambda_function.avisos_telegram.arn
}

output "avisos_topic_arn" {
  value       = aws_sns_topic.avisos.arn
  description = "ARN do tópico de avisos da equipe (variável de repositório AVISOS_TOPIC_ARN do GitHub)."
}

# #579: a Maria de produção publica no tópico (Verde fora e handoff por erro). Só a task role de produção.
data "aws_iam_policy_document" "avisos_publicar_prod" {
  statement {
    actions   = ["sns:Publish"]
    resources = [aws_sns_topic.avisos.arn]
  }
}

resource "aws_iam_role_policy" "avisos_publicar_prod" {
  name   = "publicar-avisos-da-equipe"
  role   = aws_iam_role.task_prod.id
  policy = data.aws_iam_policy_document.avisos_publicar_prod.json
}
