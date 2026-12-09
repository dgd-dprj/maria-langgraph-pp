# Apply automático do Terraform de SP na staging (#687)

Desdobra a #396. Workflow: `.github/workflows/terraform-apply-staging.yml`. Trava: `scripts/guardar_apply_terraform.py` com a lista `infra/terraform-sp/apply-protegidos.txt`.

## Como funciona

1. Merge em `staging` que mude `infra/terraform-sp/**` dispara o job `plano` (`plan` com a role de leitura de sempre) e a trava.
2. A trava **falha antes de pedir aprovação** se o plano tiver `delete`/recriação ou mudar qualquer endereço protegido (`*prod*` e os recursos compartilhados: rede, RDS, Proxy, ALB, cluster, ECR, segredos e valores de segredo, papel de deploy, bastion).
3. Plano liberado: o job `apply` espera a aprovação no environment `infra-staging`. Aprovado, refaz o plano, confere o SHA-256 do resumo aprovado (se mudou, aborta), roda a trava de novo e aplica o mesmo plano.
4. O arquivo do plano não vira artefato (repositório público). O resumo mostra só ação e endereço, sem chave entre colchetes e sem valores.
5. `concurrency: terraform-apply-sp`, sem cancelar apply em andamento. O lock do state (S3 + `maria-tf-lock`) continua valendo.

## O que continua manual

Produção, recursos compartilhados e qualquer `delete` (única recriação liberada: `aws_ecs_task_definition.api`, que só registra revisão nova; lista `RECRIAVEIS` em `scripts/guardar_apply_terraform.py`, #697): `terraform apply -target=...` com OK escrito do Ícaro (regra do `CLAUDE.md`). Plano bloqueado pela trava cai aqui. Para liberar um endereço na esteira, edite `apply-protegidos.txt` em PR.

## Passo a passo para o Ícaro (nada disso é aplicado pelo PR)

1. **Environment:** GitHub → Settings → Environments → New environment `infra-staging` → *Required reviewers*: Ícaro → *Deployment branches*: só `staging`.
2. **Role IAM** (conta `185327115563`), com credenciais de administrador do IAM:
   ```
   aws iam create-role --role-name maria-langgraph-pp-tf-apply-sp --assume-role-policy-document file://infra/terraform-sp/iam-apply/trust-maria-tf-apply-sp.json
   aws iam put-role-policy --role-name maria-langgraph-pp-tf-apply-sp --policy-name terraform-apply-sp --policy-document file://infra/terraform-sp/iam-apply/politica-maria-tf-apply-sp.json
   ```
   Conferir o `sub` do trust no primeiro uso: com o environment, o token traz `...:environment:infra-staging`.
3. **Variável do repositório:** Settings → Secrets and variables → Actions → Variables → `AWS_APPLY_ROLE_ARN` = ARN da role criada.
4. Primeiro teste: `workflow_dispatch` na `staging` sem mudança pendente (deve terminar no `plano`, sem pedir aprovação).

## Limites conhecidos

- A role do apply tem `Deny` explícito em escrita no service e nos segredos de produção e em apagar recurso compartilhado, mas o IAM não separa "release" de "produção" em tudo (ex.: `cloudfront:UpdateDistribution`); quem separa é a trava por endereço.
- Homologação e produção seguem no mesmo state; separar em dois roots é migração à parte.
- Os checks de Terraform (`terraform-drift.yml`) deixaram de rodar em push na `develop`; rodam em `staging`, `main` e na agenda diária das 8h. Os checks obrigatórios da `develop` (`test` e `imagem`) não dependiam deles.
