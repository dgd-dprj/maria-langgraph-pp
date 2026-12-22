# Testes

## Runner

`pytest`, com `pytest-asyncio` (`asyncio_mode = "auto"`: teste `async def` roda sem decorador). Configuração em `pyproject.toml`.

```bash
uv run pytest                          # suíte padrão: modo mock, sem banco, sem rede, sem .env
uv run pytest -m postgres              # contra um Postgres real com pgvector (precisa de DATABASE_URL)
uv run pytest -m integracao            # chama o Bedrock de verdade (custo real; precisa de credencial AWS)
```

A verificação completa antes de um PR é `uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest` (no Windows PowerShell 5.1, que não tem `&&`, um comando por vez).

## Camadas

Os testes espelham `src/maria/` (`tests/<pasta>/test_*.py`).

| Camada | Onde | O que cobre |
|---|---|---|
| Unidade do grafo | `tests/fluxos/`, `tests/subgrafos/`, `tests/orquestrador/` | Lógica de decisão de cada grafo, invocado direto, sem HTTP. |
| HTTP | `tests/api/` | Mecânica das rotas (autenticação, `/health`, idempotência, status, `_links`), o pipeline que reproduz a ordem e os formatos de erro do Fastify da versão anterior, o TTL de inatividade (issue #166, com `TTL_INATIVIDADE_HORAS=0` para forçar a expiração sem mexer no relógio) e o bridge do WhatsApp. |
| Contrato Tykhe | `tests/api/test_contrato.py`, `tests/test_fixtures_contrato.py` | As 50 respostas HTTP e as 5 de log gravadas contra a versão TypeScript (`tests/fixtures/contrato/`), conferidas byte a byte (ver [`docs/contrato-tykhe.md`](contrato-tykhe.md)). |
| Conferência com a versão TypeScript | `tests/api/test_conferencia_pr1.py`, `tests/api/test_conferencia_pr2.py` | Centenas de cenários gravados contra a versão TypeScript, repetidos a cada execução como teste de regressão. |
| IA | `tests/ia/` | O padrão comum das chamadas ao Bedrock (simulação, retentativa, prazos), com um Bedrock falso que conta as requisições (`tests/ia/conftest.py`). Os limites da IA (o que ela pode e não pode fazer) têm um teste cada em `tests/ia/test_limites_da_ia.py`, citado na seção "Limites da IA" de [`docs/ia.md`](ia.md#limites-da-ia-750) (#750). |
| Integrações | `tests/integracoes/` | O cliente do Verde e o do WhatsApp contra servidores falsos. |
| Persistência | `tests/shared/` | As stores (`atendimentos`, `perguntas`, `fluxos_planejados`, embeddings), o checkpointer, o pool e o logger. Os testes marcados `postgres` rodam contra banco real. |
| Scripts | `tests/scripts/` | Os scripts de manutenção, inclusive a verificação dos 74 fluxos planejados contra o seed original. |
| Sem TypeScript | `tests/test_sem_typescript.py` | Nenhum arquivo `.ts`/`.js`, `package.json`, lockfile ou `tsconfig` fora da lista `MANTER` (os hooks do Claude Code e as fixtures de evidência). Protege contra um merge que traga arquivos de volta sem conflito. |
| Documentação | `tests/test_documentacao.py` | Links e caminhos dos documentos, referências à versão TypeScript só em registro histórico, e as variáveis de ambiente do código contra a tabela do README. |
| Banco de frases (#750) | `tests/frases/` | Frases inventadas de cada pergunta que a Maria entende por regra (RG, tem processo, número do processo, CPF, parentesco), com a ação esperada. Uma frase que regride derruba o CI; uma lacuna conhecida fica marcada `pendente` com `xfail` estrito. O acerto por pergunta sai em `uv run python -m tests.frases.avaliar`. Detalhe e regras de LGPD em [`docs/banco-de-frases.md`](banco-de-frases.md). |
| Integração real com IA | `tests/integracao/ia/` | Chama o Bedrock de verdade — não roda na suíte padrão nem no CI, só sob demanda (custa tempo e dinheiro real). |
| Ponta a ponta (#502) | `scripts/qa/fluxos_ponta_a_ponta.py`, job `ponta_a_ponta` do CI | A Maria inteira no Docker (imagem, uvicorn, Postgres e checkpoint), com o Verde, a IA e o e-mail simulados. Conversa pela API, como a Tykhe, até o fim da pessoa presa, da violência doméstica e do plano de saúde, mais os caminhos de falha (CPF não encontrado, falha do Verde, CPF no lugar do RG, CPF com a conta errada, falha do encaminhamento). É o que o QA da staging não confere, porque o Verde de homologação tem cópia de dados reais. |

## Modo mock — por que os testes não tocam infra real

`tests/conftest.py` fixa `APP_ENV=test` e `API_KEY=teste-fixo-chave` antes de importar a aplicação, e a suíte roda **sem** `VERDE_JWT_TOKEN` e **sem** `DATABASE_URL`. Isso já é o gatilho do modo mock: o cliente do Verde (`src/maria/integracoes/verde.py`) cai nas respostas simuladas, o checkpointer cai no `InMemorySaver`, as stores ficam em memória, e as chamadas de IA devolvem respostas simuladas (ver [`docs/ia.md`](ia.md)). Resultado: a suíte roda em qualquer máquina, sem AWS, sem segredo e sem rede.

**Store Postgres.** Os testes marcados `postgres` precisam de `DATABASE_URL` apontando para um Postgres 16 com pgvector, e apagam as tabelas de negócio antes de cada teste. **Nunca apontar para banco de produção ou de release.** Localmente, com Docker: `docker run -d --rm --name pg-teste -e POSTGRES_USER=maria -e POSTGRES_PASSWORD=maria -e POSTGRES_DB=maria -p 55432:5432 pgvector/pgvector:pg16` e `DATABASE_URL=postgresql://maria:maria@localhost:55432/maria uv run pytest -m postgres`. A issue #217 mostrou por que isso importa: um defeito que a store em memória escondia.

**Windows.** `tests/conftest.py` troca o loop de eventos pelo `WindowsSelectorEventLoopPolicy`, porque o psycopg assíncrono não funciona com o loop padrão do Windows. O CI e a imagem são Linux. Alguns testes precisam de um `sh` POSIX ou do comportamento de rede do Linux e são pulados no Windows; no CI, nada é pulado. Exceção: os 2 testes do `publish-grafana` (`tests/test_workflows.py`) só são pulados quando não há `bash` no PATH. Se o `bash` encontrado for o do WSL sem uma distribuição funcionando, eles **falham** em vez de serem pulados; a falha é do ambiente, não do código.

## O que NÃO existe ainda

- **Teste de contrato automatizado contra o Verde real** — a validação contra a API real do Verde (shape de resposta, bugs de doc) é manual (ver checklist em [`docs/integracao-verde.md`](integracao-verde.md)); já causou bug descoberto tarde (issue #108).
- **Coverage report** — sem cobertura medida nem limite mínimo; nenhuma decisão tomada ainda.

## CI

O `.github/workflows/ci.yml` tem três jobs:
- **`test`:** `ruff check` (com as regras de segurança `S` em `src/`, #502), `ruff format --check`, `mypy`, a suíte padrão e, numa segunda etapa, a suíte `postgres` contra um Postgres 16 com pgvector (serviço do próprio job);
- **`imagem`:** constrói a imagem Docker e confere que ela sobe e responde `/health`;
- **`ponta_a_ponta` (#502):** sobe a Maria com `docker-compose.yml` mais `docker-compose.ponta-a-ponta.yml` e roda o roteiro de ponta a ponta nos dois grupos (`normal` e `falha-encaminhamento`). No fim, confere no log que o Verde ficou no mock e que não houve erro de nível 50. Não usa credencial da AWS nem segredo. O resumo aparece na página da execução.

O `.github/workflows/codeql.yml` (#502) roda o CodeQL (Python e os próprios workflows, consultas `security-extended`) em todo PR, em todo push na `develop` e toda segunda-feira. Os alertas ficam em Security → Code scanning.

**Depuração com IA (#503).** Quando o CI de um PR **do próprio repositório** falha, o `.github/workflows/depuracao.yml` roda o `scripts/depuracao/investigar.py`. Nunca roda para PR de fork, porque executa o código do PR com acesso à AWS.

| Fase | O que a rotina faz | Usa IA? |
|---|---|---|
| 1 | Lê os testes e os cenários que falharam e classifica o defeito | sim (Qwen3 Coder, `sa-east-1`) |
| 2 | Roda 3 vezes os arquivos desses testes, para separar o defeito consistente do intermitente | não |
| 3 | Roda o `git bisect` entre a base do PR e o commit que falha | não |
| 4 | Testa até 3 hipóteses, cada uma com um patch aplicado e conferido pelos testes | sim |
| 5 | Roda a suíte rápida com o patch | não |
| 6 | Abre a issue `[BUG]` com a etiqueta `depuracao-ia` e o bloco de dados do Visor | não |

- **O patch** fica no artefato da execução: a rotina **não abre PR**.
- **O teto** é de US$ 0,10 por investigação. Se for passar, a rotina para e menciona a Nicole e o Ícaro.
- **A issue pública** leva os nomes dos testes, os commits e as hipóteses, nunca a saída do CI.
- **Os testes da rotina** (`tests/scripts/test_depuracao.py`) simulam a IA, o git e o pytest, sem gasto.
- **Para validar na máquina:** `uv run python scripts/depuracao/investigar.py --log <saída do pytest> --base <commit bom> --head <commit que falha> --sem-issue`. Essa validação chama o Bedrock e custa cerca de US$ 0,01.

**QA da staging (#502, parte C).** Depois de cada "Deploy — release (homolog)" da `staging` que termina bem, o `.github/workflows/qa-staging.yml` roda o `scripts/qa/qa_staging.py` contra o release de São Paulo e comenta o resumo no último PR que entrou na `staging`.

- **O que confere:** a publicação é do commit atual da `staging`; o `/health` e o `/docs`; os fluxos que não consultam pessoa no Verde (orquestrador, ordem, assuntos em aberto, a recusa do CPF antes do Verde); e nenhum erro de nível 50 no log do release durante o teste.
- **O que não confere:** os fluxos que consultam pessoa no Verde, porque a homologação tem cópia de dados reais. Isso fica para o teste da equipe.
- **Teto de IA:** US$ 0,10 por rodada. Se passar, o QA para e o comentário menciona a Nicole e o Ícaro.
- **Precisa do segredo `RELEASE_API_KEY`** no repositório (a chave da API do release). Sem ele, o QA não roda e o comentário diz o que falta. A AWS só é lida, pelo papel do repositório.
- **Na máquina:** `uv run python -X utf8 scripts/qa/qa_staging.py` (a chave vem do Secrets Manager, pela sua credencial).

**Rodar o ponta a ponta na sua máquina** (Docker; nada sai dela):

```sh
docker compose -f docker-compose.yml -f docker-compose.ponta-a-ponta.yml up -d --build --wait
uv run python scripts/qa/fluxos_ponta_a_ponta.py
```

Os deploys (`deploy-release.yml` e `deploy-prod.yml`) rodam os testes de novo antes de publicar — falha em qualquer etapa bloqueia o merge ou o deploy. Durante a migração, o `ci.yml` roda só em PR para a branch `migration`; os gatilhos de `develop` e `main` voltam no corte (#208).
