# Infra da Maria em São Paulo (`sa-east-1`) — homologação primeiro

Issue #458. A infraestrutura da Maria está na Virgínia (`us-east-1`). Esta página descreve o root Terraform **novo e separado** (`infra/terraform-sp/`) que cria o ambiente de homologação (`release`) em São Paulo, e a regra de como migrar.

## Por que um root novo

O Terraform atual (`infra/terraform/`) divide cluster, ALB, roles, security groups e ECR entre produção e release, e lê a VPC e o RDS do stack antigo (`aws-fargate-v2`). Mudar só `aws_region` nele faria o `plan` procurar o state antigo em São Paulo e proporia substituir a produção. Por isso o ambiente de São Paulo é um root à parte, com state próprio, que **nunca** toca nos recursos nem nos states da Virgínia.

| | Virgínia (blue) | São Paulo (green) |
|---|---|---|
| Código | `infra/terraform/` | `infra/terraform-sp/` |
| State | `maria-langgraph-pp/terraform.tfstate` | `maria-langgraph-pp/sa-east-1-release/terraform.tfstate` |
| Bucket e lock | `maria-tfstate-185327115563`, `maria-tf-lock` (ambos em `us-east-1`) | os mesmos (o state pode ficar numa região e gerir recursos de outra) |
| Região dos recursos | `us-east-1` | `sa-east-1` |
| Nomes | sem sufixo | com `-sp` |

## O que o root novo cria (etapa 1: rede e base)

VPC (`10.30.0.0/16`, variável `vpc_cidr`; outro CIDR que o da Virgínia, `10.20.0.0/16`, para permitir peering entre as regiões durante a migração), 2 subnets públicas e 2 privadas em 2 AZs, IGW, NAT (variável `nat_count`, 0 ou 1; **padrão 1**: a rede foi aplicada sem NAT em 2026-11-11 e o NAT foi criado depois, no mesmo dia), route tables, grupo de subnets do banco, security groups (tasks, Proxy e RDS: 5432 só da tasks para o Proxy e só do Proxy para o RDS; nenhuma entrada aberta à internet) e o endpoint de VPC do `bedrock-runtime` (443 só das tasks). Não cria IAM (é global), RDS, Proxy, ECS nem ALB: vêm nas próximas etapas.

## Como usar

```bash
cd infra/terraform-sp
terraform init
terraform fmt -check
terraform validate
terraform plan -lock=false     # só leitura; o resumo vai no PR
```

**`apply` é sempre manual, com `-target` explícito e só com OK escrito do Ícaro, na conversa, para aquele alvo.** O CI só faz `plan`. Depois do apply, fica a lista exata do que foi criado, para o PR e para a issue.

## NAT: ligado ou desligado

A rede foi aplicada **sem NAT** (18 recursos). As tasks precisam de saída para o Verde, a Tykhe, a Meta e a Lambda de e-mail. Decisão de 2026-11-11: **NAT ligado** (`nat_count = 1`, ~US$ 0,093/h mais US$ 0,093/GB em `sa-east-1`) e **tasks em subnet privada** (`tasks_in_public_subnets = false`, sem IP público). O NAT (`nat-02426cb2130abd20b`) foi criado com 3 recursos (EIP, NAT e a rota) e a task foi movida em seguida (1 mudança no service).

**IP fixo de saída para o Verde: `18.228.145.80`.** É o IP que o time do Verde precisa liberar, se filtrar por IP. Sem NAT (tasks em subnet pública), o IP de saída muda a cada deploy. Como os padrões das variáveis agora acompanham o state, o `plan` sem `-var` deve dar `No changes`.

## Etapa 2: o RDS e o Proxy (`rds.tf` e `proxy.tf`)

Código e `plan` só (nada aplicado). O RDS é **restaurado** da cópia do snapshot `maria-chat-prod-pg-copia-sp-20261111` (em `sa-east-1`, criptografada com `alias/aws/rds`); o Terraform **não** gerencia a senha (a do snapshot é mantida; nada de senha em `.tf`, state ou log).

| Recurso | Nome | Observação |
|---|---|---|
| RDS | `maria-chat-sp-pg` | `db.t3.small`, Postgres 16.13, gp3 20 GB (até 100), single-AZ (`db_multi_az`), privado, `deletion_protection`, backup 7 dias, janelas como na origem, `default.postgres16`, sem Performance Insights, snapshot final `maria-chat-sp-pg-final` |
| Segredo | `maria-chat-sp/db` | criado **vazio**; formato `{"username":"...","password":"..."}` |
| Role e policy do Proxy | `maria-chat-sp-rds-proxy` | lê **só** esse segredo (IAM é global; sufixo `-sp`) |
| Proxy, grupo de destino e destino | `maria-chat-sp-proxy` | atrás de `create_proxy` (padrão `true` desde que o Proxy foi aplicado): PostgreSQL, TLS obrigatório, `idle_client_timeout` 1800, subnets privadas |

`plan` (somente leitura, em cima do state aplicado da etapa 1): **4 a criar** (RDS, segredo, role e policy) com `create_proxy = false`; **7 a criar** com `create_proxy = true` (acrescenta o Proxy, o grupo de destino e o destino). 0 a alterar e 0 a destruir.

**Aplicado em 2026-11-11:** o RDS `maria-chat-sp-pg` (4 recursos, `available` em 9 min 21 s) e o Proxy (3 recursos; o alvo ficou `AVAILABLE` depois de o segredo ter a chave `username` em minúsculas: com `Username`, o Proxy dá `AUTH_FAILURE: Proxy does not have any registered credentials`). A senha mestre foi trocada (RDS → Modify) e gravada no segredo. Os bancos de produção do snapshot **continuam no RDS novo**, à espera da limpeza (com OK escrito).

### Ordem de aplicação (cada passo só com OK escrito do Ícaro, na conversa)
1. **RDS, segredo e role** (`-target` nos 4 recursos). O RDS leva alguns minutos para restaurar.
2. **O Ícaro preenche o segredo** `maria-chat-sp/db` com `put-secret-value` (usuário e senha do RDS, o mesmo par do segredo da Virgínia; nunca em texto, log ou commit).
3. **`create_proxy = true`** (agora o padrão) só depois de o segredo ter valor (o Proxy autentica com ele): plan novo e apply do plan salvo.
4. **Limpar os bancos de produção** do RDS novo e **trocar a senha mestre** (ver abaixo), também com OK escrito.

### Cuidados com o snapshot
- Ele contém **todos os bancos da instância de origem, inclusive os de produção**: tratar como dado de produção (criptografado, sem compartilhar, sem restaurar em ambiente público).
- É uma foto de **2026-11-11 09:57 UTC**. Antes do corte (blue/green), é preciso um **novo snapshot ou dump** para trazer o que entrou depois.
- O release só usa o banco `maria_langgraph_pp_release`. Os outros bancos (produção) devem ser **apagados do RDS novo** por ação manual, nunca por Terraform.
- O RDS restaurado herda a **senha mestre da Virgínia**: depois de validar, trocar a senha (e o segredo) para que o ambiente de São Paulo não compartilhe credencial com a produção.

### Como validar o banco depois de restaurar
Conectar por uma task ECS temporária ou por um ponto dentro da VPC (o RDS é privado) e conferir, sem ler dados pessoais:
- `\l`: existe `maria_langgraph_pp_release` (e quais outros precisam ser apagados);
- `\dx` no banco do release: a extensão **`vector`** (pgvector) está instalada;
- `\dn`: o schema `checkpoint_py` do LangGraph;
- contagens de linhas das tabelas `atendimentos`, `assuntos_pendentes`, `perguntas`, `assuntos_verde`, `flow_assuntos`, `fluxos_planejados` e `fluxo_embeddings` (só números, nunca o conteúdo).

### Custo (Price List de `sa-east-1`, publicado em 2026-10-29; estimativa)
RDS `db.t3.small` Postgres single-AZ: US$ 0,076/h (~US$ 55/mês); gp3: US$ 0,219/GB-mês (20 GB: ~US$ 4,4/mês); RDS Proxy: US$ 0,030 por vCPU-h do RDS associado (2 vCPUs: ~US$ 0,06/h, ~US$ 44/mês); snapshot manual: US$ 0,095/GB-mês (20 GB: ~US$ 1,9/mês); segredo no Secrets Manager: ~US$ 0,40/mês (**não verificado** em `sa-east-1`). Total: ~US$ 0,082/h só com o RDS (~US$ 60/mês) e ~US$ 0,14/h com o Proxy (~US$ 104/mês).

## Etapa 3: a aplicação (`ecr.tf`, `ecs.tf`, `alb.tf`, `app-secrets.tf`, `app-variables.tf`)

Código e `plan` só (nada aplicado). Cria o ECR vazio, o cluster ECS `maria-langgraph-pp-sp`, as roles de execução e a task (a task role de Bedrock vem do `iam.tf`), a task definition do release, o service `api-release-sp`, o ALB `maria-langgraph-pp-sp-alb` com o target group e o listener, os security groups do ALB e da regra das tasks, e os dois segredos do release (`maria-langgraph-pp-release/app` e `maria-langgraph-pp-release/email-nudecon`, com valores `PREENCHER`: os reais entram por `put-secret-value` ou pelo console). **Não** mexe no CloudFront: o corte é uma etapa à parte.

- `plan` em cima do state aplicado (rede, RDS e Proxy): **22 a criar, 0 a alterar, 0 a destruir**, sem NAT (estado de então).
- **O service começa com `app_desired_count = 0`**: o ECR novo está vazio, e as tasks só sobem depois do push da imagem (tag `release`) e do preenchimento dos segredos.
- **NAT e subnet privada (aplicado em 2026-11-11):** `nat_count = 1` e `tasks_in_public_subnets = false` (padrões). As tasks saem pelo EIP `18.228.145.80`. Com `tasks_in_public_subnets = true` elas ficariam nas subnets públicas com IP público (sem NAT), e o IP de saída mudaria a cada deploy.
- **ALB só do CloudFront:** `alb_only_from_cloudfront = true` limita a entrada do ALB à lista de prefixos gerenciada do CloudFront (na Virgínia o ALB aceita HTTP de qualquer lugar e roteia por header). Para testar direto pelo endereço do ALB antes do corte, aplicar com `-var alb_only_from_cloudfront=false` e voltar depois.
- **Embeddings:** a busca de fluxo por similaridade usa `amazon.titan-embed-text-v2:0` (`BEDROCK_EMBEDDING_MODEL_ID`, `src/maria/shared/embeddings_fluxos.py:49`, 1024 dimensões), in-region em `sa-east-1`. O ARN dele está em `bedrock_model_arns`, ao lado do `qwen.*`: sem ele, a task role nega a chamada (`AccessDeniedException`, achado de 2026-11-11 quando a task passou a usar o banco e indexar os fluxos). Só há duas chamadas ao Bedrock no código: o chat (`BEDROCK_MODEL_ID`, `src/maria/ia/_estruturado.py:103`) e os embeddings.
- **Modelo de IA:** o padrão de `bedrock_model_id` (`qwen.qwen3-vl-235b-a22b`) acompanha o escopo da task role (modelos Qwen in-region). A task de São Paulo já sobe com `BEDROCK_MODEL_ID` = esse modelo e `AWS_REGION` = `sa-east-1`. Para o Qwen, os prompts de triagem recebem um sufixo (`src/maria/ia/ajuste_qwen.py`, #465; ver `docs/ia.md`). Trocar de modelo exige ajustar `bedrock_model_arns` e rodar a suíte de integração de IA.
- **Volta atrás do Qwen e ambiente (#482, decisões da Nicole na #472):** a task role também autoriza o Ministral 14B (`mistral.ministral-3-14b-instruct`, in-region), então trocar o modelo é só o `bedrock_model_id`. O `MARIA_AMBIENTE` sai do `environment` do stack: `release` liga o plano de saúde e o multi-fluxo; qualquer outro valor roda como produção, que é a condição para tráfego real chegar a São Paulo.
- **Dependências entre PRs:** esta etapa usa a task role (#460), o RDS e o Proxy (#461) e a rede (#459). Mergear nessa ordem.

Ordem de aplicação (cada passo só com OK escrito do Ícaro): 1) ECR, segredos e roles; 2) o Ícaro preenche os segredos (a `DATABASE_URL` com o endpoint do Proxy, banco `maria_langgraph_pp_release`, `sslmode=require`); 3) ALB, target group, cluster, task e service (com `app_desired_count = 0`); 4) push da imagem `release` para o ECR de São Paulo; 5) `app_desired_count = 1` e teste de ponta a ponta pelo endereço do ALB.

## Blue/green do release

1. **Rede e base** em `sa-east-1` (este root).
2. **Banco:** restaurar o RDS a partir da cópia do snapshot (`maria-chat-prod-pg-copia-sp-20261111`, criptografada com `alias/aws/rds`), criar o Proxy e os segredos (valores à mão, por `put-secret-value`) e **apagar do RDS novo** os bancos de produção (o release só usa `maria_langgraph_pp_release`). O snapshot contém todos os bancos da instância: é dado de produção.
3. **Aplicação:** ECR na região nova, ECS, ALB e target group. O ALB só aceita entrada do CloudFront, então o teste de ponta a ponta usa a distribuição própria de São Paulo (`cloudfront.tf`, saída `api_https_url_release_sp`), sem abrir o ALB e sem tocar na distribuição da Virgínia.
4. **Bedrock:** `AWS_REGION` e `BEDROCK_MODEL_ID` na região nova. O Haiku 4.5 só roda em São Paulo por perfil `global.` (processa em qualquer região); para manter a inferência no Brasil, só os modelos de outros fornecedores (por exemplo, Qwen3 VL 235B), com qualidade menor na suíte da Maria. A escolha é decisão à parte.
5. **Corte (feito em 2026-11-16):** em vez de trocar a origem da distribuição antiga, o Ícaro trocou a URL do release na Tykhe para a distribuição de São Paulo (`cloudfront.tf`, saída `api_https_url_release_sp`), que **fica** como a entrada do release. Ela não usa o header `X-Maria-Env`: o listener do ALB de São Paulo encaminha tudo ao target group por padrão, sem regra por header.
6. **Desligar o release da Virgínia (#500):** o PR da #500 tira o `release.tf` do código (service e task `api-release`, target group, regra de prioridade 10 do ALB, log group, os 2 segredos e a distribuição antiga) e as referências a ele em `iam.tf` e `github-oidc.tf`. O apply é manual, por `-target`, só com OK escrito do Ícaro, **depois** de um dump final do database `maria_langgraph_pp_release` e de a esteira (#463) publicar e redeployar só em São Paulo. O RDS, o Proxy, a VPC e o ALB ficam (o prod usa). O database do release no RDS da Virgínia só é apagado depois do dump, com OK separado.

Fora do escopo desta etapa: produção, Lambda `maria-email-nudecon`, DynamoDB de idempotência e SES (a função é única e funciona a partir de `sa-east-1`).

### Esteira do release em São Paulo (#463)
O `deploy-release.yml` publica a tag `release` no ECR de `sa-east-1`, redeploya o service `api-release-sp` (só se `desiredCount > 0`) e confere o token do Verde no segredo de São Paulo. O `verificar-token-verde.yml` renova o token de cada ambiente na região dele (o release em `sa-east-1`). A role do GitHub (OIDC, a mesma da Virgínia, IAM é global) ganha a política `deploy-sp` em `infra/terraform-sp/github-oidc.tf`: aplicar por `-target=aws_iam_role_policy.github_actions_deploy_sp`, com OK escrito. **Sem esse apply, o deploy e a verificação do release falham com `AccessDenied`.**

## Produção em São Paulo (#509): código pronto, nada aplicado

`infra/terraform-sp/prod.tf` cria, ao lado do release e sem trocar tráfego: service `api-prod-sp` (`prod_desired_count` = 0), task definition com `MARIA_AMBIENTE=producao` fixo (o stack tem `environment = release`, e a produção nunca herda isso), target group, regra de prioridade 10 no ALB (só quem manda `X-Maria-Env: prod`; o padrão continua o release), segredos `maria-langgraph-pp-prod/app` e `/email-nudecon` (mesmas chaves da produção da Virgínia, sem WhatsApp) e roles `maria-langgraph-pp-prod-sp-ecs-execution` e `-task`. A política `deploy-sp` da role do GitHub passa a cobrir também o service e o segredo de produção.

Ordem (cada passo só com OK escrito do Ícaro, por `-target`):
1. Segredos e roles de produção; o Ícaro preenche os segredos por `put-secret-value` (o `DATABASE_URL` aponta para o Proxy de São Paulo, banco `maria_langgraph_pp`).
2. Log group, task definition, target group, regra do ALB e service (0 tasks); depois `-target=aws_iam_role_policy.github_actions_deploy_sp`.
3. Esteira da produção publicando nos dois ECRs (PR à parte); imagem `latest` no ECR de São Paulo.
4. Subir 1 task, testar pelo ALB com o cabeçalho (`/health` e plano de saúde, incluindo falha do Verde caindo no humano).
5. CloudFront novo da produção (`aws_cloudfront_distribution.api_prod_sp`, em `prod.tf`, #509): origem no ALB de São Paulo, mandando `X-Maria-Env: prod`. A URL dele (`api_https_url_prod_sp`) é a que vai na Tykhe; o CloudFront da produção da Virgínia não muda. Aplicar por `-target=aws_cloudfront_distribution.api_prod_sp`, com OK escrito.
6. Corte, em janela: parar a escrita na Virgínia, dump e restore do banco `maria_langgraph_pp` no RDS de São Paulo (o snapshot de 2026-11-11 está desatualizado), subir as tasks de produção (`desired_count` > 0) e o Ícaro trocar a URL na Tykhe. Reversão: voltar a URL antiga na Tykhe (o que foi escrito em São Paulo depois do corte não volta sozinho).

Pontos abertos: o Verde de produção aceitar o IP de saída 18.228.145.80; o apply pendente do prod na Virgínia (#324/#405) mexe na trust da role do GitHub, que São Paulo também usa; qualquer chamada direta ao ALB com o cabeçalho cai na produção (como já era na Virgínia: o ALB só aceita o CloudFront, mas não distingue qual).

### Esteira da produção em São Paulo (#509, só mesclar no corte)
O `deploy-prod.yml` publica `latest` no ECR de `sa-east-1` e redeploya `api-prod-sp` (só se `desiredCount > 0`), e o `verificar-token-verde.yml` renova o token do prod no segredo de São Paulo. **Mesclar só no corte** (banco migrado e origem do CloudFront trocada): enquanto a Tykhe estiver na Virgínia, um push em `main` não atualizaria a produção de lá. Antes de ir para `main`, conferir `desired_count` do `api-prod-sp` maior que 0 e os segredos de prod preenchidos.

## Bastion por SSM para consultar o banco (#622, `bastion.tf`)

Desligado por padrão (`bastion_enabled = false`): o `plan` sem `-var` dá `No changes`. Ligado, cria uma `t4g.nano` na subnet privada, sem IP público, sem porta 22 e sem entrada de rede; o acesso é só por SSM Session Manager, com port forwarding até o RDS Proxy (o RDS continua aceitando só o Proxy). O SG do Proxy passa a aceitar também o SG do bastion. Apply sempre manual, com `-target` e OK escrito do Ícaro. Precisa do `session-manager-plugin` e de `ssm:StartSession` na credencial de quem consulta.

```bash
cd infra/terraform-sp
ALVOS="-target=aws_instance.bastion -target=aws_iam_role_policy_attachment.bastion_ssm -target=aws_security_group.rds_proxy"
terraform plan  -var bastion_enabled=true $ALVOS -out=bastion.tfplan   # ligar
terraform apply bastion.tfplan
# túnel (deixe aberto num terminal)
aws ssm start-session --region sa-east-1 --target "$(terraform output -raw bastion_instance_id)" \
  --document-name AWS-StartPortForwardingSessionToRemoteHost \
  --parameters "host=$(terraform output -raw rds_proxy_endpoint),portNumber=5432,localPortNumber=15432"
# consulta (outro terminal; a senha não aparece na tela)
S=$(aws secretsmanager get-secret-value --region sa-east-1 --secret-id maria-chat-sp/db --query SecretString --output text)
PGPASSWORD=$(jq -r .password <<<"$S") psql "host=127.0.0.1 port=15432 dbname=maria_langgraph_pp user=$(jq -r .username <<<"$S") sslmode=require" -f consulta.sql
# desligar
terraform apply -var bastion_enabled=false $ALVOS
```

Uso combinado: só leitura (a conta é a mestre do RDS). Custo ligado: ~US$ 3/mês; desligado, zero.
