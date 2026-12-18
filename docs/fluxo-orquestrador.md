# Fluxo: orquestrador (classificação automática)

Alternativa a `POST /atendimentos` pra quem **não sabe de antemão** qual `flowId` usar: manda um relato livre (`mensagem`) e a Maria classifica com IA qual fluxo atende o caso, criando o atendimento normalmente nele.

Grafo próprio (`src/maria/orquestrador/graph.py`), rota HTTP dedicada (`POST /atendimentos/orquestrador`, `src/maria/api/orquestrador.py`).

Usa 4 dos 6 módulos de `src/maria/ia/` (`classificar`, `classificar_fluxos`, `desambiguar`, `sumarizar`) — **só o orquestrador chama esses 4**, nenhum fluxo de negócio (`src/maria/fluxos/<fluxo>/graph.py`) usa. Os outros 2 módulos (`reescrever`, `extrair`) são o inverso: usados por fluxos, nunca pelo orquestrador. Sem sobreposição — ver `docs/ia.md` pro que cada módulo faz.

```mermaid
flowchart TD
    A(["Relato livre (mensagem)"]) --> P{"Só uma expressão curta<br/>da lista do atalho? (#553)"}
    P -->|"sim: preso, remédio, tchau…<br/>(sem IA)"| E
    P -->|"não"| V{"Só uma expressão vaga<br/>da lista? (#633)"}
    V -->|"sim: processo, pensão, oi, só um número…<br/>(pergunta pronta, sem IA)"| J
    V -->|"não"| B[/"Busca por similaridade no catálogo<br/>(só corta com mais de 15 opções; hoje são 9 na produção e 10 no release, #256 e #353)"/]
    B --> C[/"IA: classificar candidatos plausíveis<br/>(nas rodadas seguintes, só entre os que sobraram)"/]
    C --> D{"Quantos candidatos<br/>restaram?"}
    D -->|"0"| R(["redirecionado<br/>tipoCaso: outros"])
    D -->|"1"| E{"Fluxo da Maria<br/>ou tipo da Tykhe?"}
    E -->|"fluxo da Maria"| F(["Cria o atendimento no flowId<br/>e devolve a 1ª pergunta"])
    E -->|"tipo da Tykhe"| G(["redirecionado<br/>tipoCaso do tipo"])
    D -->|"2 ou mais"| H{"Rodada já<br/>chegou a 5?"}
    H -->|"sim"| R
    H -->|"não"| I[/"Pergunta de desambiguação<br/>(texto real do Verde se todos compartilham a raiz; senão, IA)"/]
    I --> J["interrupt: pergunta à pessoa"]
    J -->|"resposta volta para classificar"| C
    style F fill:#0e8a16,color:#fff
    style G fill:#0e8a16,color:#fff
    style R fill:#d93f0b,color:#fff
```

> O diagrama em PNG publicado no S3 (`orquestrador.png`) é de antes do #242 e desenha o relato não identificado como `handoff_humano`. Até ele ser republicado, vale este (achado C1 da spec 09; ver #249).

## Passo a passo

0. **Atalho por palavra (#553, decisão da Nicole, 2026-11-26)** — antes da busca e da IA, na produção e no release: se o relato inteiro, sem caixa, acento, pontuação e espaços a mais, é uma expressão curta da lista (`src/maria/orquestrador/atalho.py`), o orquestrador vai direto ao destino, com 0 token. As listas, uma por destino:
   - **pessoa presa:** preso, presa, cadeia, detento, presidiário (com feminino e plural); soltura, alvará (de soltura), progressão (de regime) (#633);
   - **violência doméstica:** violência doméstica, (lei) Maria da Penha, medida(s) protetiva(s), agressão, agredida, agressor, espancada;
   - **saúde (Tykhe):** remédio, medicamento, internação, UTI, CTI, vaga na UTI, fralda, leite especial, cadeira de rodas, erro médico, prontuário;
   - **novo processo (Tykhe):** novo processo, abrir processo, divórcio, inventário, pensão alimentícia;
   - **andamento (Tykhe):** andamento (do processo), número do processo, consultar processo;
   - **agendamentos (Tykhe):** agendamento(s), meu(s) agendamento(s), remarcar, cancelar agendamento;
   - **aplicativo (Tykhe):** aplicativo, app, senha, esqueci a senha, erro no app;
   - **sair (Tykhe):** sair, tchau, encerrar, finalizar, não quero mais.

   **Ficam de fora** as palavras que pedem a pergunta da Maria para decidir: "cirurgia" (plano ou SUS), "exame" (pode ser de DNA), "audiência" (pode ser de custódia), "processo" e "pensão" (novo ou andamento), "obrigado"; desde a #633, elas (menos "cirurgia") ganham a pergunta pronta do passo 0b. A linha de log `orquestrador_fluxo_identificado` (fluxo da Maria) ou `orquestrador_redirecionado` (tipo da Tykhe) ganha o campo `atalho` com o motivo (por exemplo, `palavra_de_prisao`), nunca a mensagem. Vale só para o relato (1ª classificação ou relato novo); a resposta a uma pergunta de esclarecimento e a frase com mais contexto ("meu marido foi preso e quero me divorciar") seguem com a IA. Origem: em 25/11, "preso" sozinho caiu em "outros" no release de SP, porque a IA do multi-fluxo leu a palavra como prisão citada sem pedido (ver [`ia.md`](ia.md)).
0b. **Pergunta pronta para relato vago (#633, decisão da Nicole, 2026-12-03)** — logo depois do atalho, com a mesma normalização: se o relato inteiro é uma expressão vaga da lista (`src/maria/orquestrador/relato_vago.py`, até 4 palavras), a Maria faz uma pergunta pronta, sem busca e sem IA, e os candidatos ficam só os assuntos que fazem sentido. Exemplos: "processo" pergunta entre processo novo, andamento e pessoa presa; "audiência" entre andamento e pessoa presa; "pensão" entre processo novo, andamento e outros; "consulta" entre saúde, andamento e agendamentos; "oi", "?", só emoji, "ajuda", "atendente" pedem o assunto (catálogo inteiro); "socorro" e "urgente" trazem "Se você estiver em perigo agora, ligue 190". Erros comuns contam (procesu, prosseso).
   - **A resposta**, antes da IA: uma expressão do atalho vale o destino dela, mesmo fora das opções ("medida protetiva" depois de "audiência"); uma resposta curta que a pergunta conhece vai direto ("caso novo" → processo novo; "não" depois de "obrigado" → sair); vaga de novo ganha uma 2ª pergunta, com exemplos, uma vez só. Fora disso, a IA classifica dentro das opções, com o limite de rodadas de sempre.
   - **Número sozinho** (CPF, telefone, RG: 7 dígitos ou mais) é dado pessoal: a Maria pede o assunto, e o número não entra na `mensagem` nem vai para a IA (também quando chega como resposta a qualquer pergunta). O número de processo (20 dígitos) pergunta entre andamento e pessoa presa.
   - Com uma opção só no catálogo (a outra desligada), segue direto, sem perguntar. "cirurgia" fica fora: a escolha direta (#419) já decide.
   - Log: `orquestrador_pergunta_enviada` ganha `perguntaPronta` com o motivo (por exemplo `palavra_vaga_processo`); o desfecho (`orquestrador_redirecionado`, `orquestrador_fluxo_identificado` ou `orquestrador_finalizado_sem_fluxo`) ganha `relatoVago`; a resposta resolvida sem IA leva `atalho: "resposta_<motivo>"`. Nunca a mensagem.
   - Origem: em 03/12, no release de SP, "processo" sozinho foi direto para andamento do processo, sem pergunta.
1. **`classificar`** — 1ª rodada: busca por similaridade (embedding, `fluxo_embeddings`) no catálogo de classificação (`catalogo_para_classificacao()`: 2 fluxos implementados + 7 tipos atendidos pela Tykhe, issue #225; os planejados só entram com `ORQUESTRADOR_INCLUIR_PLANEJADOS=true`), retorna até 15 candidatos (`CANDIDATOS_MAXIMOS`; era 10 até a #353, que mediu o ganho com as 74 categorias ligadas fora do ar). **Com o catálogo de 9 opções (10 no release, com o plano de saúde, #386), a busca não corta nada:** com até 15 opções, o catálogo inteiro passa sem calcular embedding nenhum (#256). Chama IA (`classificar_fluxos_plausiveis`) pra filtrar quais desses candidatos são plausíveis de verdade a partir do relato. Rodadas seguintes: classifica de novo, mas só **dentro** do subconjunto que já sobrou — nunca alarga de volta pro catálogo todo.
2. Decisão por quantos candidatos restaram (`depois_de_classificar`):
   - **0** → `nenhum` → nó `naoIdentificado` → `redirecionado` com `tipoCaso: "outros"` (issue #225; antes era `handoff_humano`).
   - **1** → `um` → nó `identificado` → segue pra criar o atendimento nesse `flowId`.
   - **2+** → `muitos` → precisa desambiguar (próximo passo) — **a menos que já tenha esgotado `LIMITE_RODADAS` (5)**, aí também cai em `nenhum` → `redirecionado`/`outros` (nunca fica perguntando pra sempre).
2b. **Escolha direta (#419):** se os candidatos que sobraram são **exatamente** o fluxo Problemas com plano de saúde e `tykhe:saude` (`ESCOLHA_DIRETA`, em qualquer ordem), o orquestrador **não pergunta nada** e identifica direto o fluxo do plano de saúde, que devolve a sua primeira pergunta (o canal). Qualquer outro grupo, inclusive um trio que contenha o par, segue a desambiguação normal.
3. **`prepararPerguntaDesambiguacao`** — Antes de gerar pergunta por IA, checa se **todos** os candidatos restantes compartilham literalmente a mesma pergunta raiz do Verde (mesmo texto + mesmas opções, `buscar_pergunta_real_compartilhada`) — se sim, usa esse texto real (não gasta token de IA). Senão, gera pergunta por IA (`gerar_pergunta_desambiguacao`).
4. **`pedirDesambiguacao`** — `interrupt()` pausa esperando a resposta da pessoa (`tipoResposta: "texto"` sempre — decisão deliberada: mostrar nomes internos dos candidatos como menu soava técnico, deixa responder com as próprias palavras). Resposta é concatenada no relato bruto (`mensagem`, auditoria completa) e volta pro `classificar`.
5. A partir da 3ª rodada (`LIMITE_RODADAS_SUMARIZACAO`), o histórico vira resumo por IA (`sumarizar_relato`) + última resposta verbatim — evita mandar um relato bruto gigante pra classificação/desambiguação depois de várias idas e vindas.
6. Quando identifica um **tipo da Tykhe** (`src/maria/fluxos/tipos_tykhe.py`): não cria atendimento; responde `status: "redirecionado"` + `tipoCaso` e a Tykhe continua (issue #225). Log: `orquestrador_redirecionado` com `tipoCaso`.
7. Quando identifica 1 fluxo: `buscar_fluxo(flowIdEscolhido)` resolve pro grafo implementado de verdade OU pro grafo padrão (fluxo planejado sem implementação própria ainda) — dali em diante o tratamento é idêntico nos 2 casos. O total de tokens gastos na triagem (classificação + desambiguação) é repassado como ponto de partida do acumulador do fluxo escolhido (`dadosConhecidos.tokensGastos`) — não perde o custo da fase de identificação.

## Regras de negócio

| Regra | Valor | Por quê |
|---|---|---|
| Atalho por palavra antes da IA | relato que é só uma expressão curta da lista (`atalho.py`, até 4 palavras) → destino direto | #553 — "preso" sozinho caía em "outros" no multi-fluxo; o atalho é 0 token e não depende do modelo. Cada expressão tem um destino só (teste). |
| Pergunta pronta para relato vago | relato que é só uma expressão vaga da lista (`relato_vago.py`, até 4 palavras) → pergunta fixa, candidatos restritos | #633 — com uma palavra só, a IA às vezes escolhia um assunto em vez de perguntar. Nenhuma expressão é do atalho e de uma pergunta ao mesmo tempo (teste). |
| Número sozinho nunca vai para a IA | 7 dígitos ou mais, fora o número de processo (20) | #633 — CPF, telefone e RG são dado pessoal. |
| Candidatos por rodada de retrieval | 10 | Mesmo valor de antes da issue #28. |
| Limite de rodadas de desambiguação | 5 | Subiu de 3 (issue #43) — com 76 categorias no catálogo (na época), relatos ambíguos entre categorias parecidas levam mais idas e vindas pra convergir. |
| Rodada em que começa a sumarizar | 3 | Issue #47 — histórico bruto cresce demais depois de algumas rodadas. |
| `candidatosRestantes` nunca alarga de volta | — | Cada rodada de classificação só filtra dentro do que já sobrou, nunca reconsidera candidato já descartado. |
| Pergunta usa texto real do Verde quando possível | — | Issue #32 — só quando **todos** os candidatos restantes compartilham a mesma pergunta raiz (mesmo texto + mesmas opções); senão, gera por IA. |
| `tipoResposta` sempre `"texto"` na desambiguação | — | Decisão 2026-09-11 — nomes internos de categoria como menu de opção soava técnico pro usuário real. |

## Tipos atendidos pela Tykhe (issue #225)

| `tipoCaso` | Menu da Tykhe |
|---|---|
| `saude` | Questões de saúde |
| `novo-processo` | Iniciar um novo processo |
| `andamento-processo` | Ver andamento do processo |
| `agendamentos` | Ver meus agendamentos |
| `ajuda-app` | Ajuda APP Defensoria RJ |
| `outros` | Outros (também o destino de relato não identificado) |
| `sair` | Sair |

Pessoa presa e violência doméstica continuam conduzidos pela Maria. Descrições usadas na classificação: `src/maria/fluxos/tipos_tykhe.py`.

### Plano de saúde (#386, decisão da #266)

O fluxo **Problemas com plano de saúde** (NUDECON, #329) está em teste (#324): só entra no catálogo onde `MARIA_AMBIENTE` é `release`. Se o atendimento for para outra pessoa, o fluxo pede o CPF dela e usa os dados do Verde no resto da conversa (#433), sem voltar ao orquestrador; o e-mail ao NUDECON leva também o nome e o CPF de quem pediu (#444). Se o Verde não tem cadastro dela (404), a Maria pede os dados dela na conversa e segue o mesmo fluxo (#446). Os dados dela e os do solicitante voltam em `dadosColetados` (`outraPessoa` e `solicitante`, #448). O fluxo não verifica o município (#439); o endereço de quem fala vem da Tykhe só para o resumo e o e-mail.

| | Produção | Release |
|---|---|---|
| Catálogo | 9 opções, igual ao de 2026-11-05 | 10 opções: o plano entra depois de violência doméstica |
| Tudo o que envolve cirurgia com o plano (negativa, demora para autorizar, material ou prótese, reembolso da cirurgia) | `tykhe:saude` (redirecionado, `tipoCaso: "saude"`) | o fluxo do plano, conduzido pela Maria |
| Outras negativas do plano (exame, tratamento, internação, remédio, reembolso sem cirurgia) | `tykhe:saude` | `tykhe:saude`, como hoje |
| Cirurgia pelo SUS | `tykhe:saude` | `tykhe:saude`, como hoje |
| Descrição de `tykhe:saude` | com "plano de saúde que negou cobertura" | a frase do plano fica e perde só a cirurgia: "plano de saúde que negou cobertura de exame, remédio, tratamento, internação ou reembolso (menos cirurgia)" (`TipoTykhe.trecho_de_fluxo_da_maria`) |

- **A produção não muda em nenhum caractere.** `tests/api/test_orquestrador_plano_saude.py` compara o catálogo e a descrição de `tykhe:saude` com a cópia gravada em 2026-11-05 (`tests/fixtures/orquestrador/`). Nunca regrave essa cópia para fazer o teste passar.
- **Por enquanto, só o que envolve cirurgia com o plano** (decisão da Nicole, 2026-11-05). O `tipoCaso` `saude` não muda; no release, ele só deixa de cobrir a cirurgia com o plano.
- **Relato ambíguo** ("preciso de uma cirurgia") deve devolver o plano e `tykhe:saude` juntos, e o orquestrador pergunta antes de escolher.
- **Com a IA de verdade,** os cenários H1 a H6 estão em `tests/integracao/ia/test_classificacao_plano_saude.py` (marcador `integracao`, rodado à mão).
- **Futuro:** as outras negativas do plano e, se o NUDECON confirmar, reajuste e cancelamento entram no orquestrador depois de validadas. Ao ampliar, mudam juntos a descrição do fluxo (`src/maria/fluxos/__init__.py`), a troca em `tipos_tykhe.py` e os casos "plano-fora" do teste de integração. No bridge do WhatsApp (sem Tykhe por trás), `redirecionado` encerra a conversa com uma orientação fixa (aplicativo Defensoria RJ ou 129).

## Logs do orquestrador (#340)

Os quatro eventos de log do orquestrador (`orquestrador_pergunta_enviada`, `orquestrador_finalizado_sem_fluxo`, `orquestrador_redirecionado` e `orquestrador_fluxo_identificado`) registram o gasto da rodada dividido no mesmo formato de `atendimento_finalizado`:

- **`tokensGastos`**: `{input, output, total}` com a soma de entrada e de saída das chamadas de IA daquela rodada (`input + output = total`).
- **`tokensGastosTotal`**: mantido igual a `tokensGastos.total` por compatibilidade com o painel financeiro até a migração para `tokensGastos`.
- **Sem medição / sem IA (decisão de 2026-11-18)**: uma rodada que chama a IA nunca registra zero — se os tokens não forem capturados, ambos os campos ficam ausentes. Rodadas sem IA por atalho, pergunta pronta ou pergunta compartilhada do banco também omitem os campos. A única rodada que registra zero verdadeiro (`{"input": 0, "output": 0, "total": 0}` e `tokensGastosTotal: 0`) é a mensagem em branco (#303, `orquestrador_finalizado_sem_fluxo`).

## Contrato HTTP (resumo — ver `docs/contrato-tykhe.md` pro genérico)

- 1ª chamada: `{ chatId, mensagem }`.
- Enquanto desambiguando (`status: em_andamento` sem `flowId`): manda `{ chatId, resposta }` pra essa mesma rota (não `mensagem`).
- Quando resolve: `flowId` aparece na resposta e o atendimento já foi criado nesse fluxo — dali em diante é `GET`/`POST /atendimentos/respostas` normais, como qualquer atendimento criado direto.
- Checkpoint do orquestrador usa `thread_id` com prefixo (`orquestrador:${chatId}`) — namespace separado do fluxo final escolhido (que usa o `chatId` puro), pra não colidir os 2 grafos no mesmo `thread_id`.
