# Comando /status no bot do Telegram (#581). Aplicar em DUAS etapas, só com -target e OK escrito do Ícaro:
#   1) os dois segredos (contêineres vazios): -target=aws_secretsmanager_secret.avisos_bot -target=aws_secretsmanager_secret.status_api
#      O Ícaro grava os valores por `aws secretsmanager put-secret-value` (nunca aqui).
#   2) só depois a Lambda, a URL, a variável do app e a revisão da tarefa de produção. Task definition com `secrets` apontando
#      para um segredo sem valor impede a tarefa de subir.
resource "aws_secretsmanager_secret" "avisos_bot" {
  name        = "${var.project}-avisos/bot"
  description = "Segredo do webhook do bot do Telegram (webhook_secret) e a chave do /status do app (status_api_key), preenchidos fora do Terraform."
}

resource "aws_secretsmanager_secret" "status_api" {
  name        = "${var.project}-prod/status"
  description = "STATUS_API_KEY de GET /status/dependencias da produção (a mesma chave de status_api_key do segredo do bot), preenchida fora do Terraform."
}

data "archive_file" "avisos_bot" {
  type        = "zip"
  source_dir  = "${path.module}/lambdas/avisos_bot"
  output_path = "${path.module}/.build/avisos_bot.zip"
  excludes    = ["__pycache__"]
}

resource "aws_iam_role" "avisos_bot" {
  name               = "${var.project}-avisos-bot-sp"
  assume_role_policy = data.aws_iam_policy_document.avisos_lambda_assume.json
}

resource "aws_iam_role_policy_attachment" "avisos_bot_logs" {
  role       = aws_iam_role.avisos_bot.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

data "aws_iam_policy_document" "avisos_bot" {
  statement {
    sid       = "LerSegredosDoBot"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [aws_secretsmanager_secret.avisos_telegram.arn, aws_secretsmanager_secret.avisos_bot.arn]
  }
}

resource "aws_iam_role_policy" "avisos_bot" {
  name   = "ler-segredos-do-bot"
  role   = aws_iam_role.avisos_bot.id
  policy = data.aws_iam_policy_document.avisos_bot.json
}

# Fora da VPC de propósito: só precisa da internet pública (Telegram e o CloudFront da produção) e do Secrets Manager.
resource "aws_lambda_function" "avisos_bot" {
  function_name    = "${var.project}-avisos-bot-sp"
  role             = aws_iam_role.avisos_bot.arn
  runtime          = "python3.12"
  handler          = "handler.lambda_handler"
  filename         = data.archive_file.avisos_bot.output_path
  source_code_hash = data.archive_file.avisos_bot.output_base64sha256
  timeout          = 30
  memory_size      = 256 # o painel do resumo diário (Pillow) desenha em memória
  layers           = aws_lambda_layer_version.pillow[*].arn

  environment {
    variables = {
      SEGREDO_TELEGRAM = aws_secretsmanager_secret.avisos_telegram.name
      SEGREDO_BOT      = aws_secretsmanager_secret.avisos_bot.name
      URL_PRODUCAO     = "https://${aws_cloudfront_distribution.api_prod_sp.domain_name}"
    }
  }
}

# URL pública: quem protege é o segredo do webhook e o chat_id conferidos dentro da função (handler.py).
resource "aws_lambda_function_url" "avisos_bot" {
  function_name      = aws_lambda_function.avisos_bot.function_name
  authorization_type = "NONE"
}

output "avisos_bot_url" {
  value       = aws_lambda_function_url.avisos_bot.function_url
  description = "URL do webhook do bot do Telegram (setWebhook, com o secret_token)."
}

# URL com autorização NONE só responde se a política da função liberar as duas ações para qualquer um; sem isto, 403.
resource "aws_lambda_permission" "avisos_bot_url" {
  statement_id           = "AllowPublicFunctionUrl"
  action                 = "lambda:InvokeFunctionUrl"
  function_name          = aws_lambda_function.avisos_bot.function_name
  principal              = "*"
  function_url_auth_type = "NONE"
}

# O provider 5.x ainda não tem a condição `lambda:InvokedViaFunctionUrl`; a defesa continua sendo o segredo do webhook e o chat_id
# conferidos no handler (uma invocação direta sem o segredo também não responde nada).
resource "aws_lambda_permission" "avisos_bot_invoke" {
  statement_id  = "AllowPublicInvokeViaFunctionUrl"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.avisos_bot.function_name
  principal     = "*"
}

# Resumo diário em imagem (#587). Ligado por padrão (é o que está aplicado em SP): layer do Pillow e as agendas (diária às 9h e mensal, no dia 1º, às 10h, de Brasília). A layer vem de `scripts/construir_layer_pillow.sh` (wheel manylinux do Python 3.12), que gera o zip em .build/ (fora do git).
# O plan agendado do GitHub (#584) não tem o zip: `try` evita o erro e `ignore_changes` impede o falso drift. Para publicar uma versão nova da layer, rode o script e `terraform apply -replace=aws_lambda_layer_version.pillow[0]`, com OK escrito.
# Sem a layer a Lambda segue respondendo, mas o resumo sai só em texto.
resource "aws_lambda_layer_version" "pillow" {
  count               = var.avisos_resumo_diario ? 1 : 0
  layer_name          = "${var.project}-pillow"
  filename            = "${path.module}/.build/pillow-layer.zip"
  source_code_hash    = try(filebase64sha256("${path.module}/.build/pillow-layer.zip"), null)
  compatible_runtimes = ["python3.12"]
  description         = "Pillow para o painel do resumo diário (#587)."

  lifecycle {
    ignore_changes = [filename, source_code_hash]
  }
}

resource "aws_cloudwatch_event_rule" "resumo_diario" {
  count               = var.avisos_resumo_diario ? 1 : 0
  name                = "${var.project}-resumo-diario-sp"
  description         = "Resumo do dia anterior no grupo do Telegram, às 9h de Brasília (12h UTC)."
  schedule_expression = "cron(0 12 * * ? *)"
}

resource "aws_cloudwatch_event_target" "resumo_diario" {
  count = var.avisos_resumo_diario ? 1 : 0
  rule  = aws_cloudwatch_event_rule.resumo_diario[0].name
  arn   = aws_lambda_function.avisos_bot.arn
  input = jsonencode({ resumo_diario = true })
}

resource "aws_lambda_permission" "resumo_diario" {
  count         = var.avisos_resumo_diario ? 1 : 0
  statement_id  = "AllowEventBridgeResumoDiario"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.avisos_bot.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.resumo_diario[0].arn
}

# Resumo do mês anterior: dia 1º de cada mês, 10h de Brasília (13h UTC; o Brasil está sem horário de verão).
resource "aws_cloudwatch_event_rule" "resumo_mensal" {
  count               = var.avisos_resumo_diario ? 1 : 0
  name                = "${var.project}-resumo-mensal-sp"
  description         = "Resumo do mês anterior no grupo do Telegram, todo dia 1º às 10h de Brasília (13h UTC)."
  schedule_expression = "cron(0 13 1 * ? *)"
}

resource "aws_cloudwatch_event_target" "resumo_mensal" {
  count = var.avisos_resumo_diario ? 1 : 0
  rule  = aws_cloudwatch_event_rule.resumo_mensal[0].name
  arn   = aws_lambda_function.avisos_bot.arn
  input = jsonencode({ resumo_mensal = true })
}

resource "aws_lambda_permission" "resumo_mensal" {
  count         = var.avisos_resumo_diario ? 1 : 0
  statement_id  = "AllowEventBridgeResumoMensal"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.avisos_bot.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.resumo_mensal[0].arn
}
