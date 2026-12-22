variable "project" {
  type        = string
  default     = "maria-langgraph-pp"
  description = "Nome do projeto (tag e prefixo de recursos)."
}

variable "environment" {
  type        = string
  default     = "release"
  description = "Ambiente deste stack. Só o release migra primeiro (blue/green)."
}

variable "aws_region" {
  type        = string
  default     = "sa-east-1"
  description = "Região AWS deste stack (São Paulo)."
}

variable "vpc_cidr" {
  type        = string
  default     = "10.30.0.0/16"
  description = "CIDR da VPC nova. Diferente do 10.20.0.0/16 da Virgínia, para permitir peering entre as regiões durante a migração."
}

variable "azs" {
  type        = list(string)
  default     = ["sa-east-1a", "sa-east-1c"]
  description = "Duas zonas de disponibilidade (o RDS e o Proxy exigem subnets em 2 AZs)."
}

variable "nat_count" {
  type        = number
  default     = 1
  description = "NAT gateways (0 ou 1). Padrão 1: o NAT foi criado em 2026-11-11 para dar IP de saída fixo (EIP 18.228.145.80) às tasks, que ficam em subnet privada, para o Verde, a Tykhe e a Meta. Custa ~US$ 0,093/h em sa-east-1 (Price List de 2026-11-10). 0 remove o NAT e a rota."

  validation {
    condition     = contains([0, 1], var.nat_count)
    error_message = "nat_count deve ser 0 ou 1."
  }
}

variable "bedrock_endpoint" {
  type        = bool
  default     = true
  description = "Cria o VPC endpoint interface do bedrock-runtime nesta região (a chamada ao Bedrock sai da VPC sem passar pela internet)."
}

variable "bedrock_model_arns" {
  type = list(string)
  default = [
    "arn:aws:bedrock:sa-east-1::foundation-model/qwen.*",
    # #482: a volta atrás do Qwen (decisão da Nicole, #472). Trocar o modelo continua sendo só o bedrock_model_id.
    "arn:aws:bedrock:sa-east-1::foundation-model/mistral.ministral-3-14b-instruct",
    "arn:aws:bedrock:sa-east-1::foundation-model/amazon.titan-embed-text-v2:0",
  ]
  description = "ARNs que a task role pode invocar no Bedrock. O padrão cobre os modelos Qwen in-region (dados no Brasil), o Ministral 14B (a volta atrás do Qwen, #482) e o Titan Embed Text v2 (embeddings dos fluxos, `BEDROCK_EMBEDDING_MODEL_ID`). Para um perfil global (ex.: Claude Haiku), acrescente o inference-profile e o foundation-model das outras regiões."
}

variable "bedrock_guardrail_id" {
  type        = string
  default     = "yf9eljyyeljm"
  description = "ID do guardrail `maria-anonimizar-entrada` do Bedrock (sa-east-1), que mascara nome, endereço, telefone, e-mail, CPF, RG e processo na entrada (#767). Criado pelo CLI, fora do Terraform por enquanto. A task role precisa de `bedrock:ApplyGuardrail` nele para o enforcement da conta não derrubar as chamadas. Vazio = sem a permissão."
}

variable "bedrock_projeto_sentimento" {
  type        = string
  default     = "proj_g4uengtpffhdsmnqhqh6"
  description = "ID do projeto do Bedrock `sentimento-zdr` (retenção zero, #712), por onde o classificador de sentimento chama o modelo. A task role do release pode invocar por ele (#714)."
}

variable "sentimento_zdr_ativo" {
  type        = bool
  default     = false
  description = "Cria a política que deixa a task role do release invocar pelo projeto `sentimento-zdr` (#714). Desligada até 2027: a análise de sentimento fica só na develop (#717, #729). Ligar por PR, e o apply segue a esteira de staging."
}

variable "alerta_custo_ecr_emails" {
  description = "E-mails que recebem o alerta quando o custo mensal do ECR passar do limite (#544). Vazio = sem orçamento."
  type        = list(string)
  default     = []
}

variable "alerta_custo_ecr_limite_usd" {
  description = "Limite mensal do ECR, em dólares, que dispara o alerta (#544)."
  type        = number
  default     = 20
}

variable "avisos_emails" {
  type        = list(string)
  default     = []
  description = "E-mails que assinam o tópico de avisos da equipe (#577). Vazio: só o Telegram recebe."
}

variable "avisos_resumo_diario" {
  description = "Liga o resumo diário em imagem (#587): layer do Pillow e as agendas (diária às 9h, mensal no dia 1º às 10h, de Brasília). O zip de scripts/construir_layer_pillow.sh em .build/ só é lido no apply (o plan do CI, sem o zip, não acusa drift)."
  type        = bool
  default     = true
}

variable "alarmes_infra" {
  description = "Liga os alarmes de infra da produção que avisam no tópico de avisos (#583): sem tarefa, pouco espaço e CPU alta no banco, e 401 do Verde (#550)."
  type        = bool
  default     = true
}

variable "alarme_banco_espaco_livre_gib" {
  description = "Espaço livre do banco, em GiB, abaixo do qual o alarme dispara (#583). O banco tem 20 GiB e cresce sozinho até 100; o padrão é 20%."
  type        = number
  default     = 4
}

variable "alarme_banco_cpu_percentual" {
  description = "CPU do banco, em %, acima da qual o alarme dispara depois de 10 minutos (#583)."
  type        = number
  default     = 80
}

variable "alarme_verde_401_por_hora" {
  description = "Respostas 401 do Verde na produção, por hora, acima das quais o alarme dispara (#550). Cada consulta tenta até 3 vezes."
  type        = number
  default     = 5
}
