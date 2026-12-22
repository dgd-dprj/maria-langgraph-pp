# Task role das tasks ECS em São Paulo: só Bedrock (mesmo escopo do stack da Virgínia), mas restrita aos modelos de var.bedrock_model_arns.
data "aws_iam_policy_document" "ecs_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "task" {
  name               = "${var.project}-${var.environment}-sp-ecs-task"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

data "aws_iam_policy_document" "task" {
  statement {
    sid = "InvocarModelosNoBedrock"
    actions = [
      "bedrock:InvokeModel",
      "bedrock:InvokeModelWithResponseStream",
    ]
    resources = var.bedrock_model_arns
  }

  # #767: com o guardrail enforçado na conta, a chamada ao modelo também aplica o guardrail, e a role precisa dessa permissão.
  dynamic "statement" {
    for_each = var.bedrock_guardrail_id == "" ? [] : [1]
    content {
      sid       = "AplicarGuardrailDeAnonimizacao"
      actions   = ["bedrock:ApplyGuardrail"]
      resources = ["arn:aws:bedrock:${var.aws_region}:${data.aws_caller_identity.atual.account_id}:guardrail/${var.bedrock_guardrail_id}"]
    }
  }

  # Na primeira chamada a um modelo, o Bedrock assina o produto no Marketplace em nome da role.
  statement {
    sid = "HabilitarModeloNaPrimeiraChamada"
    actions = [
      "aws-marketplace:ViewSubscriptions",
      "aws-marketplace:Subscribe",
    ]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "aws:CalledViaLast"
      values   = ["bedrock.amazonaws.com"]
    }
  }
}

resource "aws_iam_role_policy" "task" {
  name   = "app-permissions"
  role   = aws_iam_role.task.id
  policy = data.aws_iam_policy_document.task.json
}

# #714: o classificador de sentimento chama o Bedrock pelo projeto com retenção zero (#712), e a chamada por projeto
# exige InvokeModel também no ARN do projeto. Política separada e só no release: não muda a app-permissions, que a
# produção compartilha (prod.tf). A produção ganha a dela quando a #699 liberar a análise de sentimento lá.
# #729: desligada por padrão (`sentimento_zdr_ativo`). A análise de sentimento fica só na develop até 2027 (#717), e a
# esteira promove a develop inteira: sem a chave, a promoção de 14/12 levou a permissão para a staging e a main.
data "aws_iam_policy_document" "projeto_sentimento" {
  statement {
    sid     = "InvocarPeloProjetoComRetencaoZero"
    actions = ["bedrock:InvokeModel"]
    resources = [
      "arn:aws:bedrock:${var.aws_region}:${data.aws_caller_identity.atual.account_id}:project/${var.bedrock_projeto_sentimento}",
    ]
  }
}

resource "aws_iam_role_policy" "task_projeto_sentimento" {
  count  = var.sentimento_zdr_ativo ? 1 : 0
  name   = "invocar-projeto-sentimento"
  role   = aws_iam_role.task.id
  policy = data.aws_iam_policy_document.projeto_sentimento.json
}

# A Maria relê o VERDE_JWT_TOKEN deste segredo ao receber 401 (verde.py: recarregar_token_verde), sem reinício. Só leitura, só o segredo do app.
data "aws_iam_policy_document" "ler_token_verde" {
  statement {
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [aws_secretsmanager_secret.app.arn]
  }
}

resource "aws_iam_role_policy" "ler_token_verde" {
  name   = "ler-token-verde"
  role   = aws_iam_role.task.id
  policy = data.aws_iam_policy_document.ler_token_verde.json
}
