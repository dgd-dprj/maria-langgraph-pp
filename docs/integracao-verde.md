# Integração com o Verde

Todo o código de chamada ao Verde mora em `src/maria/integracoes/verde.py`, sobre o cliente HTTP único do processo (`src/maria/integracoes/cliente_http.py`). Base URL de homolog: `https://homologacao.verde.rj.def.br/api/integra`. Autenticação: `Authorization: Bearer <VERDE_JWT_TOKEN>` + `X-Client-ID: <VERDE_CLIENT_ID>`.

**Modo mock**: sem `VERDE_JWT_TOKEN` no ambiente (dev local sem `.env`, ou testes), toda função cai num mock local com CPFs/RGs/números sentinela (`"000000000"` = não encontrado, etc — ver comentário de cada função). Nunca chama a Verde de verdade nesse modo.

## Token expira — renovação automática (issues #113/#187/#194)

`VERDE_JWT_TOKEN` é temporário (emitido como app "Tykhe" pelo Verde). Um workflow agendado (`.github/workflows/verificar-token-verde.yml`) roda diário e:

1. Consulta `GET /autenticacao/token/status` — resposta vem **envelopada em `dados`** (`{"dados": {"valido":..., "expirado":..., "revogado":..., "expiraEm":...}}`), achado ao vivo (issue #194) diferente do exemplo flat do Swagger — mesmo padrão de inconsistência já visto no `/cep` (issue #127). `POST /autenticacao/token/refresh`, ao contrário, devolve FLAT de verdade (`{"token":..., "expiraEm":...}`, sem `dados`, confirmado no mesmo teste ao vivo).
2. **Revogado** → falha o workflow direto (`::error::`) — não tem renovação possível, precisa de token novo emitido manualmente na Verde.
3. **Saudável** (mais de 7 dias pro vencimento) → só loga, não faz nada.
4. **Perto de vencer ou já expirado dentro do grace period** (Verde aceita renovar até 5 dias depois de expirado — nesse caso o token só serve pra chamar o refresh, nenhuma outra chamada) → chama `POST /autenticacao/token/refresh`, grava o token novo no Secrets Manager (`aws secretsmanager put-secret-value`) e força redeploy do ECS (`--force-new-deployment`) pra task pegar o valor novo no próximo boot. **Depois espera o serviço estabilizar** (`aws ecs wait services-stable`, como os deploys) e confere que o deploy que sobrou não é um dos que já existiam antes da renovação (#316). Se o serviço não estabilizar, ou se sobrar um deploy antigo, o workflow falha com a mensagem "token renovado e gravado no Secrets Manager, mas o container novo não subiu".
5. Refresh falhou (grace period estourado, erro de rede) → falha o workflow, mesmo canal de alerta de antes (e-mail via GitHub Actions).

### Aviso por e-mail a cada renovação e a cada falha (#571)

O último passo do workflow (`scripts/avisar_token_verde.py`) chama a função `maria-email-nudecon` com o campo `aviso` (modelo neutro, sem a marca do NUDECON) e manda um e-mail ao Ícaro **só** quando o token foi renovado ou quando o job falhou; token saudável não manda nada. O e-mail leva o ambiente, o resultado, a nova expiração (na renovação), a etapa em que falhou (na falha) e o link da execução, nunca o token. O `protocolo` (`TOKEN-VERDE-<AMBIENTE>-<RENOVADO|FALHA>-<AAAAMMDD>`) é a chave de idempotência da função: no máximo um e-mail por ambiente, resultado e dia. O passo é `continue-on-error`: se o aviso não sair, o resultado do job continua o da renovação, e o erro aparece só como aviso no log. A URL e a chave da função vêm dos secrets do repositório `EMAIL_AVISO_URL` e `EMAIL_AVISO_API_KEY`. A função precisa estar na versão com o campo `aviso` (maria-email-nudecon#15); antes disso ela devolve 400 e o aviso não sai. **Para testar o caminho sem renovar nada:** rode o workflow à mão (`workflow_dispatch`) com `testar_aviso` marcado; ele pula a consulta ao Verde e a renovação e só manda um aviso de teste por ambiente (o `protocolo` leva o id da execução, então dá para repetir no mesmo dia).

### O container só lê o token quando inicia (#316)

O Verde invalida o token antigo **na hora** da renovação. Com `VERDE_SEGREDO_ID` definido (task do ECS de SP), a Maria relê o segredo ao receber 401 (no máximo uma leitura a cada 30 s) e segue com o token novo, sem reinício; a task precisa de `secretsmanager:GetSecretValue` nesse segredo (`infra/terraform-sp`). Sem `VERDE_SEGREDO_ID`, cada container lê o `VERDE_JWT_TOKEN` só quando sobe, e até trocar o container toda consulta ao Verde recebe 401. O stack da Virgínia (legado) não tem a recarga.

Foi o incidente de 2026-10-22 e 23 (#308): a renovação rodou, o redeploy travou no ECS, o workflow terminou com sucesso, e o container antigo ficou cerca de 23 horas no ar com o token invalidado. A troca manual do segredo no dia seguinte também não teve efeito, porque nenhum container novo subiu.

**Depois de trocar o token à mão** no segredo `maria-langgraph-pp-<ambiente>/app`:

1. Reinicie o serviço (`api` para produção; o release roda em São Paulo: cluster `maria-langgraph-pp-sp`, serviço `api-release-sp`, `--region sa-east-1`):
   ```
   aws ecs update-service --cluster maria-langgraph-pp --service <servico> --force-new-deployment --region us-east-1
   ```
2. Espere estabilizar. Se o comando falhar por tempo esgotado, o deploy travou: veja os eventos do serviço no console do ECS.
   ```
   aws ecs wait services-stable --cluster maria-langgraph-pp --services <servico> --region us-east-1
   ```
3. Confirme que sobrou um deploy só e que as tarefas são novas (`deployments` com um item, e `runningCount` igual a `desiredCount`):
   ```
   aws ecs describe-services --cluster maria-langgraph-pp --services <servico> --region us-east-1 --query "services[0].{deploys:length(deployments),rodando:runningCount,desejado:desiredCount}"
   ```
4. Confirme nos logs que as consultas voltaram: o evento `verde_chamada` com `resultado = 'sucesso'` depois do horário do reinício, e nenhum `status = 401`.

Esse workflow é o único "dono" da renovação — a aplicação nunca se auto-renova em runtime. Motivo: o serviço roda com múltiplas tasks ECS lendo o MESMO token; se 2 tasks tentassem renovar ao mesmo tempo, a primeira invalidaria o token na hora (regra da própria Verde) e a segunda colidiria. Um único processo agendado como dono evita essa corrida — as tasks só LEEM o token (no boot), nunca escrevem.

## Avisos da equipe no Telegram — issue #577

O último passo do `verificar-token-verde.yml` publica o aviso (renovação ou falha) num tópico SNS de SP (`maria-langgraph-pp-avisos-sp`), pela função única `scripts/avisos.py`. O tópico entrega ao grupo da equipe no Telegram (Lambda `maria-langgraph-pp-avisos-telegram-sp`, código em `infra/terraform-sp/lambdas/avisos_telegram/`) e aos e-mails em `var.avisos_emails`. O ARN do tópico vai na variável do repositório `AVISOS_TOPIC_ARN`; vazia, o passo só manda o e-mail da #571.

- Token do bot e `chat_id` ficam no segredo `maria-langgraph-pp-avisos/telegram` (JSON com `token` e `chat_id`), gravado com `aws secretsmanager put-secret-value`; nunca no código, no Terraform nem no GitHub.
- A mensagem leva só ambiente, resultado, expiração, etapa e link da execução; nunca token, client id nem corpo do Verde.
- Para avisar de outro problema, chame `avisos.publicar(...)`; para um destino novo, assine o tópico.
- **A Maria também avisa (#579, só produção):** `src/maria/shared/avisos_equipe.py` publica no mesmo tópico quando um atendimento termina no humano por `erro_interno`, `falha_cadastro`, `falha_encaminhamento` ou `falha_envio_email`. No máximo 1 aviso a cada 30 min por tipo (o seguinte conta as ocorrências). **O Verde fora do ar não avisa na hora** (decisão do Icaro em 2026-12-03: ele sempre volta e o aviso virava ruído): a falha aparece como `falha_infra_verde` nos erros do sistema do resumo diário e do mensal, e `/status` continua mostrando o Verde. Só com `AVISOS_TOPIC_ARN` e `MARIA_AMBIENTE=producao`; o release não avisa. Nunca leva `chatId` nem dado do assistido.
- **Aviso de deploy (#582):** o último job (`avisar`) de `deploy-prod.yml` roda (o `deploy-release.yml` não avisa desde a #645) com `if: always()` e `continue-on-error: true` e publica "Deploy da produção concluído" (commit, tag `sha-<commit>`, PR de origem e link) ou "falhou"/"cancelado" (com o nome do passo que falhou, lido da API de Actions). `scripts/avisar_deploy.py` só monta e publica: nada de segredo. Sem a variável `AVISOS_TOPIC_ARN`, não avisa. A mensagem de rollback ("Produção voltou para <tag>", com `TAG_DO_ROLLBACK`) já existe, mas o disparo manual do rollback continua fora desta issue.
- Teste do canal: `workflow_dispatch` com `testar_aviso`.

## Erros: distinguir "não encontrado" de "token/infra quebrado" — issue #112

Toda chamada passa por `logHttpNaoOk()` quando o HTTP não é 2xx:

| Status | Classificação | Nível de log |
|---|---|---|
| 401, 403 | `auth_ou_infra` (token expirado/inválido) | `error` |
| 5xx | `auth_ou_infra` (problema do lado do Verde) | `error` |
| 404, 422, outros | `nao_encontrado` (dado de negócio genuíno) | `warn` |
| sem resposta no prazo (desde a #344) | `timeout` | `error` |

Antes dessa distinção existir, um token expirado virava indistinguível de "CPF não encontrado" nos logs — quase fez a gente culpar dado de teste em vez de credencial (achado ao vivo 2026-09-18). Painel no Grafana separa os dois tipos por ambiente/chamada.

### Retry automático em `auth_ou_infra` + sinal `falhaInfra` — issue #172

Antes, `auth_ou_infra` (401/403/5xx, timeout/erro de rede incluso) virava o MESMO `encontrado:false` de "não encontrado de negócio" (404/422) pro resto do grafo — token expirado ou Verde fora do ar virava indistinguível de "CPF/RG genuinamente não existe", e o fluxo tratava os dois igual (retry de negócio "quer tentar de novo?", que é especificamente pra erro de digitação).

Agora, `chamar_verde_com_retry()` (helper interno de `verde.py`, usado por todas as 9 funções) tenta de novo automaticamente em `auth_ou_infra` — até `TENTATIVAS_RETRY_VERDE` (3) vezes, mesmo número dos módulos de IA. 404/422 (negócio) **nunca** retenta, sai na 1ª tentativa — é resposta válida da Verde, não falha.

**Prazos:** cada tentativa tem 30 s no total, inclusive a leitura do corpo (`TIMEOUT_VERDE_S`, issue #196: um RG real voltou "não encontrado" com o Verde de homologação levando 13,5 s e o prazo antigo de 20 s), e 10 s para abrir a conexão TCP, dentro desses 30 s (`cliente_http.py`). Não confundir com os prazos de conexão com o banco (`MIGRACAO.md`, seção "Prazos").

**Prazo total e prazo estourado (issue #344, 2026-12-07):** quem chama a Maria em produção (o CloudFront) desiste aos 30 s, e três tentativas de 30 s levavam a resposta a 90 s, que nunca chegava. Agora:

| O quê | Valor | Onde |
|---|---|---|
| Prazo total da chamada, somadas as tentativas | 25 s | `PRAZO_TOTAL_VERDE_S` |
| Prazo de cada tentativa | o menor entre 30 s e o que sobrar do total | `TIMEOUT_VERDE_S` e `_requisicao` |
| Nova tentativa depois de prazo estourado (o de 30 s, o total ou os 10 s de conexão) | **nenhuma**: sai como falha de infra na hora | `chamar_verde_com_retry` |
| Nova tentativa depois de 401, 403, 5xx ou erro rápido de rede | até 3 tentativas, se sobrarem pelo menos 2 s | `PRAZO_MINIMO_DA_TENTATIVA_S` |

O prazo estourado sai no log com `tipoErro: "timeout"` (antes, `auth_ou_infra`). O resto não muda: 401, 403 e 5xx continuam `auth_ou_infra`, e 404 e 422, `nao_encontrado`. Com o Verde lento, a pessoa recebe a mensagem do `falha_infra_verde` em até cerca de 25 s, em vez de nenhuma.

Se esgotar as 3 tentativas por infra, `consultar_apenado_por_rg`/`consultar_pessoa_por_cpf` devolvem `falhaInfra: true` (em vez de só `encontrado: false`) — `DadosApenado`/`DadosPessoa` (`src/maria/shared/types.py`). Os fluxos que consomem isso (`src/maria/fluxos/pessoa_presa/graph.py`, `src/maria/fluxos/violencia_domestica/graph.py`, `src/maria/subgrafos/identificar_assistido/graph.py`) checam `falhaInfra` ANTES de "não encontrado" e vão direto pro `handoff_humano` (motivo `falha_infra_verde`) — nunca entram no retry de negócio "quer tentar de novo?" nem tentam `cadastroPessoa` em cima disso (arriscaria duplicar cadastro de quem já tem registro, só não deu pra confirmar).

## Endpoints usados

### `POST /apenado` (por RG) — pessoa presa

```json
// request: { "rg": "12345678" }
// response (encontrado):
{ "dados": { "idSeap": 1, "idPessoa": 2, "nome": "...", "situacao": "ATIVO", "tipoPreso": "CONDENADO", "regime": "SEMIABERTO" } }
// response (NÃO encontrado): dados é OBJETO VAZIO, não null/ausente
{ "dados": {} }
```

⚠️ **Achado ao vivo (2026-08-28)**: checar só `!corpo.dados` não pega o caso "não encontrado" — `{}` é truthy. O código checa um campo que só existe se achou de verdade (`idPessoa`).

### `GET /processo/consultar/{numero}` — pessoa presa e violência doméstica

```json
{ "dados": { "id": 1, "origem": "SEEU", "instancia": 1, "nomeAssunto": "...", "nomeOrgaoJulgador": "...", "movimentos": [{ "titulo": "...", "data": "...", "descricao": "...", "traducao": "..." }] } }
```

`origem` importa: só `"SEEU"` é considerado "resolvido pelo bot" no fluxo de pessoa presa (issue #51) — qualquer outra origem vira handoff.

### `GET /caso/consultar-casos-pessoa/{idPessoa}` — pessoa presa (#558)

Conferir se o processo informado é da pessoa do RG. Executado em 2026-11-26 no Verde de produção (3 RGs de teste e 9 processos): devolve `{ "dados": [casos] }`; cada caso tem, entre outros, `numeroProcesso` (formato do CNJ, com ou sem pontuação: a Maria compara só os dígitos) e `idProcesso`. Os processos de cada RG apareceram nos casos dele, e nenhum nos de outro RG. **Não verificado:** se todo processo legítimo de um apenado aparece nos casos dele; por isso uma falha da consulta não barra o fluxo.

### `GET /pessoa?cpf=` — violência doméstica

```json
{
  "dados": {
    "idPessoa": 2861514,
    "nome": "...",
    "nomeSocial": "",
    "genero": "Feminino",
    "endereco": "Rua A, nº 501, ...",
    "enderecoDetalhado": { "cep": "25780000", "bairro": "CENTRO", "municipio": "...", "uf": "RJ", "logradouro": "...", ... }
  }
}
```

⚠️ A Verde devolve `enderecoDetalhado.bairro`/`.municipio`/`.uf`/`.logradouro`/`.numero`/`.complemento` também, mas **só `cep` é lido** — os demais são texto sem id, ninguém usava em lógica de fluxo (issue #127 removeu do nosso tipo — se algo novo precisar do texto, tem que voltar a capturar).

### `GET /cep/{cep}` — violência doméstica (issue #127, texto na #176)

```json
{ "dados": { "uf": { "id": 19, "sigla": "RJ", "nome": "Rio de Janeiro" }, "bairro": { "id": 9948, "nome": "Centro" }, "municipio": { "id": 3643, "nome": "Rio de Janeiro" }, "logradouro": "Rua Exemplo", "numero": null } }
```

Quando cadastrado, `uf`/`bairro`/`municipio` vêm como `{id, nome}` (`sigla` só em `uf`) e `logradouro` como string solta — capturamos tanto o `id` quanto o texto (`_id_de_campo_cep()`/`_nome_de_campo_cep()` em `verde.py`). Usado por `coletar_endereco` (issue #176) pra não perguntar de novo o que a Verde já sabe.

⚠️ **Achado ao vivo (2026-09-21)**, testando com 2 CEPs reais: `bairro`/`municipio` vieram `null` nos dois — só `uf` veio populado. Não é regra geral da API, é CEP a CEP: outro CEP testado depois (2026-09-25) veio com tudo populado (exemplo acima). O código lê defensivamente (`idDeCampoCep()`/`nomeDeCampoCep()`), sem assumir shape fixo — se vier `null` ou objeto sem `id`/`nome`, só fica `undefined`, não quebra nada; `coletarEndereco` pergunta de volta o que faltou.

### `GET /plantao/vigente` — violência doméstica

Sem parâmetros. `{ "dados": [{ "id": 1, "tipo": "..." }] }` — vazio = fora de plantão.

### `GET /orgao/violencia-domestica?indicacaoRO=&idPessoa=` — violência doméstica

```json
{ "dados": [{ "id": 1226, "nome": "DP ÚNICA DE...", "enderecos": [{ "logradouro": "...", "idLocalAtendimento": 1009, "horariosUrgencia": [...] }] }] }
```

Devolve em **ordem de prioridade** — o código sempre usa `orgaos[0]`. Código especial `"CONTACTAR_CRC"` = "não achei nada, liga 129" (só com `indicacaoRO=true`; sem RO sempre tem fallback do lado do Verde).

### `GET /orgao/plantao/violencia-domestica?idPlantao=&idAssistido=` — violência doméstica, em plantão

⚠️ **Divergência doc x realidade**: o Swagger do Verde documenta `dados` como **objeto único** aqui (diferente do endpoint normal, que é array). O código normaliza os dois formatos (`Array.isArray(bruto) ? bruto : [bruto]`) — não confia 100% na doc depois de já ter visto ela divergir. Qualquer resposta com campo `codigo` (ex: `REQUISICAO_INVALIDA`, visto ao vivo pra assistido sem endereço) é tratada como erro, mesma UX do `CONTACTAR_CRC`.

### `POST /encaminhamento/encaminhar` — violência doméstica, escreve de verdade

```json
// request:
{ "idPessoa": 1, "idOrgao": 1226, "idLocalAtendimento": 1009, "urgencia": true, "preferenciaAtendimento": "Remoto", "fluxoEncaminhamento": "VIOLENCIA_DOMESTICA", "motivoUrgencia": "..." }
// response real (HTTP 201):
{ "dados": { "id": 1177688, "urgente": false } }
```

⚠️ **Bug real corrigido (issue #108, achado ao vivo 2026-09-18)**: o código lia `corpo.id` na **raiz** da resposta — esse campo nunca existiu de verdade, o id vem **aninhado em `dados.id`** (mesmo padrão de pessoa/órgão). Resultado: `id` sempre vinha `undefined`, e **todo** encaminhamento de violência doméstica que chegava até essa etapa terminava em `handoff_humano` (`falha_encaminhamento`) **mesmo com a Verde tendo criado o registro de verdade** (HTTP 201 OK). Provável efeito colateral em produção: encaminhamentos duplicados no Verde (a chamada real deu certo, só a leitura do resultado que estava errada) — vale conferir com o time se aconteceu.

`idAssunto` NÃO é enviado — confirmado com o time do Verde (2026-09-04) que não é necessário pra esse fluxo. `preferenciaAtendimento` sempre `"Remoto"` (é chatbot, não tem atendimento presencial nesse canal).

### `POST /integra/pessoa` — cadastro de pessoa nova (issue #171, endereço na #176)

```json
// request:
{
  "nome": "...", "cpf": "...", "dtNascimento": "...",
  "endereco": { "logradouro": "...", "numero": "...", "complemento": "...", "cep": "...", "bairro": "...", "municipio": "...", "uf": "..." }
}
// response (sucesso):
{ "dados": { "idPessoa": 123456 } }
```

Usado pelo subgrafo `src/maria/subgrafos/cadastro_pessoa/` quando o CPF informado não tem cadastro no Verde (depois de esgotar as tentativas de busca por CPF). `endereco` vem do subgrafo `src/maria/subgrafos/coletar_endereco/` (issue #176), embutido dentro do cadastro — **achado ao vivo**: pessoa cadastrada sem endereço pode não ter órgão disponível na consulta de violência doméstica (a consulta de órgão parece depender do endereço cadastrado), mesmo em casos que teriam fallback com endereço presente. `coletar_endereco` consulta `GET /cep/{cep}` primeiro e só pergunta os campos que a Verde não devolveu em texto (ver seção acima) — número e complemento nunca vêm do CEP, sempre perguntados.

`CadastrarPessoaDTO` completo também aceita telefones, gênero, nacionalidade e representante legal — nenhum desses é enviado ainda (decisão registrada na issue #171: chatbot não pede esses dados por enquanto, fica pra melhoria futura).

## Comando `/status` no Telegram (issue #581)

No grupo "Monitoramento Maria CRC", `/status` responde se a produção, o banco e o Verde estão de pé (desde 2026-11-30 a parcial do dia é só do `/hoje`; o resumo diário da #587 usa a mesma consulta, com `?dia=`). A Lambda do bot (`infra/terraform-sp/lambdas/avisos_bot/`) só atende com o segredo do webhook e o `chat_id` do grupo certos; chama `/health` e `GET /status/dependencias` (Bearer `STATUS_API_KEY`, rota que não existe sem a chave). O Verde é consultado por duas leituras sem dado de pessoa, com cache de 30 s: `GET /plantao/vigente` (prova que a API responde de verdade; lista vazia também é 200) e `GET /autenticacao/token/status` (token válido, com a data de expiração e os dias que faltam). A resposta leva só ✅/❌ e texto fixo. Rollout: ver o cabeçalho de `infra/terraform-sp/avisos_bot.tf` (apply em duas etapas, `setWebhook` pelo Ícaro).

### Comando `/hoje` (issue #595)

No mesmo grupo, `/hoje` mostra a parcial do dia (desde 00:00 de Brasília): atendimentos iniciados, por assunto, situação, destino, atendimento humano por motivo, erros do sistema e tokens. A Lambda chama `GET /status/hoje` (mesma `STATUS_API_KEY`), que lê só agregados (`GROUP BY`) de `atendimentos`; `chat_id`, texto e dado de pessoa nunca saem do banco. "Pessoas" são atendimentos iniciados: quem volta no mesmo dia com outro `chatId` conta de novo. Erros do sistema: `erro_interno`, `falha_cadastro`, `falha_encaminhamento`, `falha_envio_email` e `falha_infra_verde`. **Voltaram para a Tykhe:** o orquestrador devolve `redirecionado` + `tipoCaso` sem criar atendimento, então isso só existia no log. Desde a #595 cada redirecionamento grava uma linha em `redirecionamentos_tykhe` com **só a data e o `tipoCaso`** (sem `chatId`, relato ou `idUsuario`; falha ao gravar nunca atrapalha a resposta), e a parcial mostra a contagem por `tipoCaso`. A tabela é criada no primeiro redirecionamento depois do deploy; antes disso a contagem é zero.

### Painel em imagem: `/status`, `/hoje`, `/ontem`, `/mes` e os resumos agendados (issue #587)

Cada comando tem um papel: `/status` é só a **saúde da infra** (Produção, Banco, Verde e a validade do token), em texto e rápido; `/hoje` (parcial do dia), `/ontem` (dia anterior fechado) e `/mes` (mês anterior fechado) saem como **imagem de painel** no visual do Visor Maria (tema claro, fonte Archivo, cartões e barras), com a legenda em texto. Duas agendas do EventBridge mandam sozinhas: **todo dia às 9h** o resumo de ontem e **todo dia 1º às 10h** o do mês anterior (horário de Brasília; 12h e 13h UTC), cada um com o comparativo contra o período anterior (anteontem; mês anterior).

`GET /status/hoje` devolve a parcial de hoje; com `?dia=AAAA-MM-DD` ou `?mes=AAAA-MM`, o período fechado de Brasília (parâmetro mal escrito, no futuro, ou `dia` junto com `mes`: 400). A Lambda do bot desenha o PNG com Pillow (`painel.py`, sem Bedrock: os números são os do banco) e envia por `sendPhoto`. Sem o Pillow na Lambda, tudo sai em texto. A layer do Pillow e as agendas ficam desligadas por padrão (`avisos_resumo_diario = false`): `scripts/construir_layer_pillow.sh` gera o zip (cerca de 8 MB) e o apply é só com `-target` e OK escrito. Só contagens: nenhum dado de assistido entra na imagem.

### Aviso de drift do Terraform de SP (issue #584)

O `terraform-drift.yml` agora roda o `plan` (só leitura, `-lock=false`, nunca aplica) da Virgínia e de SP, por push e todo dia às 8h de Brasília. No SP, `scripts/avisar_drift.py` publica no tópico de avisos: **Drift no Terraform de SP** quando o plan tem diferença (contagem por ação e endereço dos recursos, sem chave nem valor) e **o plan falhou** quando ele não termina; plan limpo não avisa. A Virgínia (legado) segue só falhando o check. O papel OIDC precisa ler os recursos de SP; se faltar permissão, o aviso diário será o "plan falhou".

### Alarmes de infra no grupo (issue #583)

Quatro alarmes do CloudWatch de produção em SP publicam no tópico de avisos, na entrada em alarme e na volta ao normal: **Produção sem tarefa rodando** (`api-prod-sp` com 0 tarefas por 5 minutos), **Banco de produção com pouco espaço** (livre abaixo de `alarme_banco_espaco_livre_gib`, padrão 4 GiB) e **Banco de produção com CPU alta** (acima de `alarme_banco_cpu_percentual`, padrão 80%, por 10 minutos). Um quarto alarme, **Verde recusando o token da produção (401)** (#550), conta as linhas `verde_chamada` com `status = 401` do log da produção (filtro de métrica `Verde401`) e dispara acima de `alarme_verde_401_por_hora` (padrão 5 por hora; cada consulta tenta até 3 vezes). Nomes dos recursos: `verde_401_prod` (filtro e alarme). O orçamento de US$ 20 do ECR também publica no tópico. A política do tópico deixa só o CloudWatch e o Budgets da própria conta publicarem. A Lambda do Telegram entende o JSON do alarme e o texto do Budgets. Apply só por `-target` e com OK escrito.

### Respostas aos comandos em silêncio (issue #613)

A resposta do bot a `/status`, `/hoje`, `/ontem` e `/mes` sai com `disable_notification=true` (sem som nem vibração no grupo). Os resumos agendados (9h e dia 1º, 10h) e os alertas do tópico seguem com notificação normal. Vale depois do apply da Lambda `avisos-bot-sp`.

## RDS Proxy tem allowlist própria — achado configurando o Grafana (issue #83)

Não é sobre a API do Verde em si, mas relevante pra quem for configurar outro acesso ao mesmo Postgres: o **RDS Proxy** que fica na frente do banco (compartilhado com o app) tem uma lista de credenciais autorizadas própria (`Auth`, `AuthScheme: SECRETS`), **separada** das roles que existem de fato no Postgres. Criar uma role no Postgres com `CREATE ROLE` não basta — o proxy rejeita a conexão com `"This RDS proxy has no credentials for the role"` até você registrar um secret (formato `{"username":..., "password":...}`, chaves minúsculas — diferente do formato livre que usamos pros nossos próprios secrets) na allowlist do proxy via `aws rds modify-db-proxy`, e dar `secretsmanager:GetSecretValue` nesse secret pra role IAM que o proxy assume.

## Checklist pra investigar um bug "estranho" no Verde

Pela ordem do que já rendeu confusão real nesta sessão:
1. **É token expirado, não dado ausente?** Confira o campo `tipoErro` no log (`auth_ou_infra` vs `nao_encontrado`) antes de qualquer outra hipótese.
2. **O campo que você espera está mesmo na raiz, ou aninhado em `dados`?** Já teve endpoint com os dois padrões dentro do mesmo arquivo (`encaminhamento` tinha campo na raiz que nunca existiu).
3. **A doc do Swagger bate com a resposta real?** Já teve pelo menos 1 caso documentado como array virando objeto único na prática.
4. **Teste com uma chamada real** antes de mudar código às cegas — via `ecs run-task` com o `VERDE_JWT_TOKEN` que já está no ambiente (não precisa nunca extrair o token pra fora do container pra isso).
