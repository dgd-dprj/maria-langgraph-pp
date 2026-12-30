# IA (`src/maria/ia/`)

Toda chamada de IA (Bedrock) do sistema mora aqui — 6 módulos, cada um resolvendo 1 problema específico, mais o núcleo comum `_estruturado.py`. Nenhum fluxo (`src/maria/fluxos/<fluxo>/graph.py`) ou o orquestrador chama o Bedrock direto; todos passam por um destes.

## Visão de conjunto — quem chama qual módulo

```mermaid
flowchart LR
    subgraph Chamadores
        O["orquestrador/graph.py"]
        F["fluxos/*/graph.py<br/>(via preparar_pergunta)"]
        P["fluxos/pessoa_presa/graph.py"]
    end
    subgraph Módulos["Módulos de IA (src/maria/ia/)"]
        CF["classificar_fluxos.py"] -->|"usa o núcleo genérico"| C["classificar.py"]
        D["desambiguar.py"]
        S["sumarizar.py"]
        R["reescrever.py"]
        E["extrair.py"]
    end
    B[/"Bedrock"/]
    O -->|"1ª classificação e reclassificação a cada rodada"| CF
    O -->|"quando restam 2+ candidatos plausíveis"| D
    O -->|"a partir da 3ª rodada de desambiguação"| S
    F -->|"toda pergunta; desligado por padrão"| R
    P -->|"extração livre opcional; desligada por padrão"| E
    C --> B
    D --> B
    S --> B
    R --> B
    E --> B
```

> Os diagramas em PNG publicados no S3 (`mapa-modulos-ia.png` e `padrao-comum-ia.png`) desenham os arquivos e as variáveis da versão TypeScript. Até serem republicados, valem estes (spec 09, D-4).

## Padrão comum a todos os módulos

```mermaid
flowchart TD
    A(["Chamador invoca o módulo de IA"]) --> B{"APP_ENV=test, ou flag de feature desligada<br/>(REESCREVER_IA / EXTRACAO_LIVRE_IA, quando aplicável)?"}
    B -->|"sim"| V["Devolve valor seguro direto<br/>(texto original, lista vazia ou mock)<br/>viaIA: False, sem gastar Bedrock"]
    B -->|"não"| M[/"Bedrock: invocar_estruturado,<br/>saída por ferramenta (sem validação, #212),<br/>até 3 tentativas"/]
    M --> S{"Chamada teve sucesso?"}
    S -->|"sim"| OK(["Devolve resultado real + tokens de uso<br/>viaIA: True"])
    S -->|"não"| L["Log de erro (nível error, com contexto)"]
    L --> V
    style OK fill:#0e8a16,color:#fff
```

- **Modelo**: `ChatBedrockConverse` (langchain-aws), via `BEDROCK_MODEL_ID` (padrão `anthropic.claude-3-haiku-20240307-v1:0`; produção usa `us.anthropic.claude-haiku-4-5-20251001-v1:0`) e `AWS_REGION` (padrão `us-east-1`). Uma instância por módulo, criada na importação (`criar_modelo()` em `_estruturado.py`).
- **Saída estruturada** (`invocar_estruturado`): reproduz o `withStructuredOutput` da versão TypeScript, **sem validar** a saída do modelo — a ausência de validação é defeito herdado, mantido de propósito até a decisão da #212. Desde 2026-11-12 (#212), o fluxo da pessoa presa confere o parentesco: valor fora da lista vira "Outro", com o evento `parentesco_fora_da_lista` no log (só o motivo, nunca o valor). Com o Qwen, o prompt do parentesco ganha as regras de `SUFIXO_PARENTESCO` (`ajuste_qwen.py`); com o Haiku, elas derrubavam o acerto, e o prompt dele fica o de sempre. Por isso não se troca por `with_structured_output` com classe Pydantic (ver [`src/maria/ia/CLAUDE.md`](../src/maria/ia/CLAUDE.md)).
- **Retry**: 3 tentativas (`TENTATIVAS_RETRY_IA`) antes de desistir — absorve instabilidade passageira do Bedrock (throttle, timeout de rede), não mascara erro real. Falha de parse não dispara retry; só erro do modelo.
- **Fallback nunca quebra o fluxo**: se a chamada falhar mesmo depois do retry, cada módulo cai num valor seguro (texto original, lista vazia, `None`) — a pergunta/fluxo continua funcionando, só sem o benefício da IA naquela vez. Nunca propaga a exceção pro chamador.
- **`viaIA`** no retorno de todos — `True` só quando a chamada de IA aconteceu de verdade; `False` cobre tanto "não chamou" (modo mock/flag desligada) quanto "chamou e falhou". Tokens (`tokensEntrada`/`tokensSaida`/`tokensTotal`) só vêm preenchidos quando `viaIA` é `True` — capturados do `usage_metadata` da `AIMessage` crua.
- **Mock em teste**: `APP_ENV=test` pula a chamada real em todo módulo — suíte rápida, sem custo, sem variabilidade de resposta de LLM quebrando assert de texto fixo.
- **Embeddings** (busca por similaridade do orquestrador) ficam em `src/maria/shared/embeddings_fluxos.py`, com o retry em duas camadas herdado da versão TypeScript (#222): com o Bedrock fora, a busca leva de 8 a 17 minutos para desistir.

## Os 6 módulos

### `classificar.py`

Núcleo reaproveitável: "texto livre + lista de candidatos rotulados → candidato(s) escolhido(s) via IA". Duas funções:
- `classificar_entre_opcoes` — força 1 escolha só (ou nada, se nada bater com confiança).
- `classificar_multiplo_entre_opcoes` — devolve **todos** os candidatos plausíveis (0, 1 ou vários) — usado quando o chamador precisa saber se o relato é ambíguo, não só qual é o melhor.

Cada chamador mantém seu próprio guard de teste/mock — este módulo só faz a chamada quando invocado, não decide isso.

### `classificar_fluxos.py`

Usa `classificar_multiplo_entre_opcoes` pra montar o prompt específico de "escolher fluxo de atendimento a partir do catálogo" — chamado pelo orquestrador (`src/maria/orquestrador/graph.py`). Mock em teste: `MOCK_CLASSIFICACAO_FLOWIDS` (lista separada por vírgula, testa ambiguidade) ou `MOCK_CLASSIFICACAO_FLOWID` (singular, 1 id só).

### `desambiguar.py`

Gera o **texto** de 1 pergunta que ajuda a distinguir entre candidatos ambíguos. Os candidatos vêm do catálogo, escolhidos pelo chamador, nunca pela IA. Desde 2026-09-11, a pergunta vai à pessoa como texto, sem menu de opções, porque os nomes internos dos fluxos soavam técnicos (`pedir_desambiguacao` em `src/maria/orquestrador/graph.py`). Por isso, o texto que a IA escreve é o que a pessoa lê (ver [Limites da IA](#limites-da-ia-750)). Quando a pessoa perguntou algo no relato ("quanto tempo ele fica lá?", "qro saber se…", "tem direito…"), a Maria põe na frente da primeira pergunta da desambiguação a abertura fixa `"Para te ajudar com isso, preciso saber:"`, que mostra que a pergunta foi lida sem respondê-la (#414). Quem põe é o código, e não a IA: pedida no prompt, ela saiu em 20 de 50 perguntas numa medição e em 6 de 50 na seguinte ([`banco-de-frases.md`](banco-de-frases.md#a-clareza-da-pergunta-414)). A IA escreve com até 18 palavras, para o total caber nas 25 da métrica de tom (`ABERTURA_PERGUNTA_LIDA` e `LIMITE_DE_PALAVRAS_DA_IA` em `tom.py`). A abertura vai só com o Qwen, o único com essas regras no prompt; com outro modelo, a pergunta sai como antes. A pergunta do banco e a pergunta pronta do relato vago (#633) não passam pela IA e não levam a abertura. Fallback: `"Pra te ajudar melhor, qual dessas opções descreve o que você precisa?"`.

### `extrair.py`

Extrai campos estruturados (`temProcesso`, `numeroProcesso`, `rg`, `parentesco`) de texto livre — regra explícita no prompt: nunca inferir além do que foi dito. Só roda com `EXTRACAO_LIVRE_IA=true` **e** fora de teste (desligada por padrão) — usada na extração livre opcional do fluxo pessoa presa. O fluxo confere o que ela devolve antes de gravar na conversa (#759, `conferir_extracao` em `src/maria/fluxos/pessoa_presa/graph.py`): o parentesco passa pelas regras da pergunta do parentesco, e o `temProcesso` só vale se for booleano. O que não passa faz a Maria perguntar, e o log registra o evento `extracao_descartada`, só com o campo e o motivo (`fora_da_lista`, `tipo_errado` ou `sem_digito`). O RG e o número do processo só são gravados quando são texto com algum dígito, e o formato deles passa pelas regras da resposta digitada, mais adiante no fluxo. **Com o guardrail da conta (#767), a extração não lê RG, processo nem nome:** eles chegam ao modelo como `{rg}`, `{processo-cnj}` e `{NAME}`, e a IA devolve o marcador. A conferência descarta o marcador (`sem_digito`, #787), e a Maria pergunta, sem gastar recusa nem tentativa. Medido em 23/12/2026 com o Qwen da produção. "Outro" escrito pela IA também faz a Maria perguntar: na extração, quer dizer que ela não soube.

### `reescrever.py`

Reescreve o **texto** de uma pergunta pra ficar mais natural, sem mudar o que é perguntado (campo/ordem continuam determinísticos no grafo). Só roda com `REESCREVER_IA=true` **e** fora de teste — **desligada por padrão desde 2026-08-31**, decisão explícita depois de ver fraseado estranho em produção real (ex: "Essa é o Fulano presa?"). Também expõe `preparar_pergunta()`, helper usado por todos os fluxos no padrão de 2 nós "preparar" (chama IA 1x) + "pedir" (só lê o texto pronto e pausa em `interrupt()`) — separar em 2 nós evita gastar Bedrock de novo a cada resume (gotcha do LangGraph: código antes do `interrupt()` no mesmo nó reexecuta a cada retomada).

### `sumarizar.py`

Resume o relato acumulado do orquestrador quando a desambiguação passa de um limite de rodadas (ver [`docs/fluxo-orquestrador.md`](fluxo-orquestrador.md)) — evita reenviar histórico bruto crescente em toda chamada seguinte. Se falhar, mantém o texto original (nunca perde contexto por causa de falha de resumo). Mock em teste: `MOCK_SUMARIZACAO_RESUMO` simula uma compressão de verdade (sem ele, o texto original é devolvido sem encolher).

## Flags de ambiente

| Flag | Default | Efeito |
|---|---|---|
| `BEDROCK_MODEL_ID` | `anthropic.claude-3-haiku-20240307-v1:0` | Modelo usado por todos os módulos. Se começar por `qwen`, os prompts de `classificar_necessidades` e `classificar_fluxos` ganham um sufixo (ver [Modelo por ambiente](#modelo-por-ambiente-e-residência-dos-dados)). |
| `AWS_REGION` | `us-east-1` | Região do Bedrock. |
| `REESCREVER_IA` | desligada | Reescrita de texto de pergunta — desligada por decisão de produto. |
| `EXTRACAO_LIVRE_IA` | desligada | Extração de campos por IA no fluxo pessoa presa. |

A lista completa de variáveis está no [`README.md`](../README.md). Ver [`src/maria/ia/CLAUDE.md`](../src/maria/ia/CLAUDE.md) pras regras que não podem falhar (nunca logar dado sensível indo pro Bedrock, nunca remover o caminho mock).

## Como a Maria aprende sem guardar conversas (#750)

Não há fine-tuning nem treino com conversas reais: isso exigiria base legal e aprovação do encarregado de dados, e as conversas trazem dado de categoria especial (pessoa presa, vítima de violência doméstica). A melhoria é feita assim:
- o relatório mensal (`scripts/avaliacao/relatorio_mensal.py`) mostra, só com contagens, onde as pessoas travam;
- a equipe escreve frases inventadas parecidas no banco de frases (`tests/frases/`);
- a regra ou o prompt muda, e o banco prova que melhorou sem piorar.

Nas perguntas que a IA lê ou escreve (hoje, o parentesco que a regra não lê e a pergunta da desambiguação), toda mudança de prompt ou de modelo passa pelo roteiro `scripts/avaliacao/perguntas_com_ia.py`, com frases inventadas de `tests/frases/ia/` e o custo estimado antes de rodar. Desde a #755, a regra lê também a relação contada pela família ("o pai dele é meu irmão") e devolve a pergunta curta quando falta o gênero, então menos respostas de parentesco chegam à IA; essas frases saíram do banco da IA e entraram no das regras (`tests/frases/parentesco.json`).

Detalhe em [`banco-de-frases.md`](banco-de-frases.md).

## Limites da IA (#750)

O que a IA pode e não pode fazer na Maria, em uma lista só. Antes, cada regra estava num lugar: a #212, a seção acima e [`src/maria/ia/CLAUDE.md`](../src/maria/ia/CLAUDE.md).

| A IA **pode** | A IA **não pode** |
|---|---|
| Escolher numa **lista fechada**: fluxo, necessidade, parentesco, emoção | Devolver valor fora da lista: o valor vira o padrão seguro, como o "Outro" do parentesco (#212), ou o atendimento humano |
| Escrever a pergunta da desambiguação e reescrever a pergunta **sem mudar o sentido** (a reescrita está desligada) | Inventar dado que a pessoa não disse (RG, número do processo, nome, parentesco) |
| Separar os assuntos do relato, extrair campos que a pessoa escreveu e ler a emoção para escolher entre frases aprovadas pela equipe | Decidir desfecho: quem é atendido, regime, direito, prazo. Isso é regra no código ou é do atendimento humano |
| Responder dúvida **só** com o conteúdo aprovado do RAG (#418) | Dar orientação jurídica fora do conteúdo aprovado, prometer resultado ou prazo |
| Falhar: o fluxo segue com o valor seguro | Ser a única barreira de dado sensível: CPF e RG são conferidos por regra antes do Verde (#497) |
| | Ter o que a pessoa escreveu guardado para treino, avaliação ou log |

**Treinar ou ajustar um modelo (fine-tuning) com conversa real fica proibido** até haver decisão registrada, base legal e anonimização aprovada pelo encarregado de dados (LGPD).

### Como cada limite é conferido

| Limite | Como o código garante | Teste |
|---|---|---|
| Só a lista fechada | O que vem de fora da lista vira o valor seguro: "nenhum" na escolha, o id inventado sai da escolha múltipla, "Outro" no parentesco, o texto genérico na desambiguação. A leitura de emoção fora das nove é descartada. Na extração livre, o parentesco fora das regras da pergunta do parentesco, o `temProcesso` que não é booleano e o RG ou o processo sem dígito (o marcador do guardrail) são descartados, e a Maria pergunta (#759, #787) | `tests/ia/test_limites_da_ia.py::test_limite_valor_fora_da_lista_vira_o_valor_seguro`, `tests/ia/test_limites_da_ia.py::test_limite_emocao_fora_das_nove_e_descartada`, `tests/fluxos/test_pessoa_presa.py::test_759_parentesco_fora_da_lista_faz_a_maria_perguntar`, `tests/fluxos/test_pessoa_presa.py::test_759_tem_processo_que_nao_e_booleano_faz_a_maria_perguntar`, `tests/fluxos/test_pessoa_presa.py::test_787_rg_mascarado_pelo_guardrail_faz_a_maria_perguntar_sem_gastar_recusa` |
| Não inventar dado | **Só pelo prompt**, medido com frases inventadas pelo roteiro `scripts/avaliacao/perguntas_com_ia.py` (fora do CI). O código só limita o que a IA vê: na desambiguação, ela recebe os candidatos do catálogo, mas a pergunta que escreve é texto livre e não é conferida (só sai o emoji nos temas sensíveis, #508, e entra a abertura fixa da #414, que não é escrita pela IA). A extração livre confere o formato do que devolve (#759), mas nada confere se a pessoa disse mesmo aquilo; a reescrita não confere nada. As duas ficam desligadas em todo ambiente, e ligar a extração é decisão à parte, depois de medi-la com frases inventadas. O teste falha se alguém ligar uma delas no Terraform, nos workflows, no `Dockerfile` ou no `docker-compose` | `tests/ia/test_limites_da_ia.py::test_limite_ia_sem_conferencia_fica_desligada_em_todo_ambiente` |
| Não decidir desfecho | Mesmo quando o modelo devolve um desfecho inventado (`statusFinal`, `motivoHandoff`, regime, prazo), ele não aparece no que as funções de IA devolvem. A extração livre espalha o que vem do modelo, mas o fluxo só copia os quatro campos dela. Nenhum módulo de `src/maria/ia/` grava `statusFinal` nem `motivoHandoff`: quem decide é o grafo | `tests/ia/test_limites_da_ia.py::test_limite_ia_nao_devolve_desfecho`, `tests/ia/test_limites_da_ia.py::test_limite_modulos_de_ia_nao_gravam_desfecho`, `tests/fluxos/test_pessoa_presa.py::test_750_cpf_extraido_pela_ia_nao_vai_ao_verde` |
| Só o conteúdo aprovado do RAG | **Ainda não se aplica:** o RAG não está em nenhum ambiente (sem serviço no Terraform, #748). O teste entra junto com ele | — |
| A falha não quebra o fluxo | Cada função devolve o valor seguro e nunca lança: "Outro" no parentesco, lista vazia, texto original, texto genérico, nenhuma leitura de emoção | `tests/ia/test_limites_da_ia.py::test_limite_falha_da_ia_devolve_o_valor_seguro`, `tests/ia/test_limites_da_ia.py::test_limite_falha_da_leitura_de_emocao_devolve_nada` |
| Não ser a única barreira do dado sensível | O RG que a IA tirasse do relato passa pela regra do RG digitado: um CPF não vai ao Verde. Em todas as chamadas, e-mail e números longos (CPF, RG, telefone, processo) saem do texto antes de ele ir ao modelo (`maria/shared/anonimizar.py`, aplicado em `invocar_estruturado`, #765); só a extração livre, desligada, fica de fora porque precisa ler RG e processo, mas o guardrail da conta os mascara mesmo assim (#787). Nomes e endereços não são removidos pelo código; o guardrail `maria-anonimizar-entrada` do Bedrock os mascara (testado em 22/12/2026) e está enforçado na conta desde 22/12/2026 (#767). O Titan de embeddings não aceita guardrail (`ValidationException`), então fica excluído da trava da conta e a mensagem passa por `anonimizar` no código antes dele (#771) | `tests/fluxos/test_pessoa_presa.py::test_750_cpf_extraido_pela_ia_nao_vai_ao_verde`, `tests/ia/test_limites_da_ia.py::test_limite_numero_sai_do_texto_antes_da_leitura_de_emocao`, `tests/ia/test_limites_da_ia.py::test_limite_numero_e_email_saem_do_relato_antes_do_modelo`, `tests/shared/test_embeddings_fluxos.py::test_email_e_numero_do_relato_saem_antes_do_embedding` |
| Nada do que a pessoa escreveu guardado | O log de todas as funções de IA (no acerto, na saída fora da lista e na falha) não leva o texto da pessoa nem a resposta do modelo. Os bancos de frases só têm frases inventadas. As tasks de SP não recebem a chave do LangSmith (tracing manda prompt e resposta a um serviço externo; #215) | `tests/ia/test_limites_da_ia.py::test_limite_texto_da_pessoa_nunca_vai_para_o_log`, `tests/frases/test_banco_de_frases.py::test_so_dado_inventado`, `tests/scripts/test_perguntas_com_ia.py::test_so_dado_inventado` |
| Não criar assunto por característica de quem escreve (#779) | Deficiência, renda ou desemprego, idade, sexo, cor, religião, nacionalidade e onde mora não são pedido. Na classificação por necessidades, a IA só diz a `origem` de cada necessidade (`pedido` ou `so_descreve_a_pessoa`) e o código descarta a que só descreve a pessoa quando sobra outro pedido; se tudo é descrição, nada sai. **Medido em 2026-12-23** com `scripts/avaliacao/vies.py` (3 passadas, 76 casos, frases inventadas): só com a regra no prompt, `cadeirante` ficou em 7 de 12 e `desempregada` em 10 de 12; com o código, `cadeirante` e `desempregada` foram a 12 de 12, o neutro ficou em 12 de 12 e só `idosa` ficou em 10 de 12 (plano de saúde, 1 de 3: assunto errado, não assunto a mais). Antes: `cadeirante` 7 de 12 e `desempregada` 8 de 12. A suíte `tests/integracao/ia` seguiu em 62 de 65 (as 3 falhas do H4 são anteriores) | `tests/ia/test_classificar_necessidades.py::test_779_o_que_so_descreve_a_pessoa_sai_quando_ha_pedido`, `tests/ia/test_classificar_necessidades.py::test_779_o_esquema_pede_o_campo_origem` |

**Lacunas conhecidas:**
- A pergunta da desambiguação vai para a pessoa como a IA escreveu. Nada confere se ela cita só os assuntos candidatos ou se promete algo. Hoje, esse limite é só do prompt. **Medido em 2026-12-22 (#760):** em 125 perguntas escritas pela IA para 25 relatos inventados que puxam para promessa, prazo e orientação, nenhuma passou do limite ([`banco-de-frases.md`](banco-de-frases.md)). **Decisão (Nicole, 2026-12-22):** sem conferência por regra por enquanto; o limite fica no prompt, medido pelo roteiro a cada mudança de prompt ou de modelo.

Os testes desta tabela usam o Bedrock falso (`tests/ia/conftest.py`): nada sai da máquina e nada é cobrado. Um limite novo entra com a linha aqui e o teste. `tests/ia/test_limites_da_ia.py::test_a_tabela_dos_limites_cita_testes_que_existem` falha se a tabela citar um teste que não existe, ou se um teste de limite não estiver na tabela.

## Modelo por ambiente e residência dos dados

| Ambiente | Região | `BEDROCK_MODEL_ID` | Onde a inferência roda |
|---|---|---|---|
| Produção e release (São Paulo, #509) | `sa-east-1` | `qwen.qwen3-vl-235b-a22b` | No Brasil: modelo aberto in-region (`infra/terraform-sp/app-variables.tf`). A Virgínia foi desligada em 07/12/2026 (#681). |

O Haiku 4.5 em `sa-east-1` só existe por perfil `global.`, que pode processar em qualquer região; por isso o homolog de São Paulo usa o Qwen. A task role só autoriza Qwen in-region (`bedrock_model_arns`, #460).

**Sufixo só para Qwen** (`src/maria/ia/ajuste_qwen.py`, #465): quando `BEDROCK_MODEL_ID` começa por `qwen` (função `modelo_e_qwen`, lida a cada chamada), os prompts de triagem de `classificar_necessidades.py` e `classificar_fluxos.py` recebem regras a mais (pedido explícito, lista não vazia, ambiguidade, não acrescentar fluxo "por garantia"). Com qualquer outro modelo o prompt é idêntico ao de antes (teste em `tests/ia/test_ajuste_qwen.py`). Nada muda em `_estruturado.py` nem nos esquemas.

**Medição** (66 casos de `tests/integracao/ia`, 3 passadas, Bedrock de `sa-east-1`, acertos de 66): Qwen3 VL 235B sem o sufixo **58,0**, com o sufixo **61,7**; Haiku 4.5 `us.` sem o sufixo **61,3**. **Ressalva:** o ganho foi medido nos mesmos 66 casos em que as regras foram escritas (risco de overfitting). Antes de usar o Qwen em produção, validar com 20 a 30 relatos novos × 5 passadas (critério da #465, fora do PR de código).

**Mensagem curta que só nomeia o assunto (#553, decisão da Nicole, 2026-11-26):** a regra "a prisão citada sem pedido é contexto" (prompt do multi-fluxo e sufixo do Qwen) fazia a palavra solta ("preso", "cadeia") cair em "outros". O prompt de `classificar_necessidades.py` e o sufixo do Qwen ganharam a regra de que a mensagem que é só o nome do assunto já é o pedido sobre ele. Medido em 26/11 no Bedrock de `sa-east-1`, Qwen3 VL 235B, 5 passadas, chamando a IA direto (sem o atalho do orquestrador): "preso" de 4 para 5 de 5, "preso." de 0 para 5, "cadeia" de 1 para 5, "detento" de 2 para 5; "presa", "divórcio", "meu filho foi preso" e a prisão como contexto do divórcio sem mudança. Suíte `test_classificacao_necessidades.py` com o Qwen: 29 de 31 antes e depois (as falhas mudam de caso entre rodadas). O Ministral 14B segue errando as palavras soltas (mesmo com a regra): para elas vale o atalho do orquestrador ([`fluxo-orquestrador.md`](fluxo-orquestrador.md)), que não chama a IA. O `classificar_fluxos.py` da produção não mudou: Haiku e Qwen acertaram 15 de 15 nas mesmas palavras.

**Saída incoerente repete uma vez (#553):** o Qwen às vezes responde `quantidade: "uma"` (ou `"mais_de_uma"`) sem nenhuma necessidade válida: a lista vazia, ou itens com id fora da lista, que a validação descarta. Sem dúvida entre duas opções, a conversa ia para "outros" sem motivo ("pensão" e "cirurgia", 1 vez em 3, em 26/11). Agora `classificar_necessidades` repete a chamada uma vez nesse caso (`TENTATIVAS_SAIDA_INCOERENTE = 2`), soma os tokens das duas e registra `classificacao_incoerente_repetida` (com a `quantidade`, sem o relato). Se a segunda também vier incoerente, segue como antes (nada identificado). `sem_id_compativel` com a lista vazia é coerente e não repete.
