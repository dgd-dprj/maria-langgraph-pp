# Fluxo: Pessoa Presa

`flowId`: `3df874f2-675a-4c43-9ec7-480f7c702f50` — código em `src/maria/fluxos/pessoa_presa/`.

Quem busca informação/encaminhamento sobre alguém que está presa (geralmente um familiar).

![Diagrama do fluxo pessoa presa](https://maria-langgraph-pp-docs-185327115563.s3.amazonaws.com/diagramas/pessoa-presa.png)

## Passo a passo

```
1. [opcional] "Pode me contar a situação com suas palavras?"        ← só se EXTRACAO_LIVRE_IA=true (desligado por padrão)
2. "Você tem o número do processo?"           (sim/não; aceita "tenho"/"sim, tenho"/"claro"... e o número digitado direto, #753)
     sim → 3. "Qual o número do processo?"     (texto) → formato CNJ (#624) → consulta Verde (informativo, não bloqueia)
     número direto (20 dígitos no lugar do "sim", #753) → pula o passo 3 e consulta o Verde com ele
          ANDAMENTO (#733): a consulta espera até 6 s; se o processo vier localizado com movimentos, o andamento ("Detalhes do processo": número, órgão responsável, assunto e as 3
          últimas movimentações com a `traducao` do Verde) sai junto da pergunta do RG, uma vez só. Verde mais lento: segue
          em segundo plano (#484) e o andamento não é mostrado. Nada do processo vai para log.
     não → pula pro passo 4
4. "Qual o RG da pessoa presa? Pode escrever só os números ou com pontos e traço. Exemplo: …" (texto; #475)
     ponto, traço e espaços saem antes de conferir (#343): "12.345.678-9" vale como "123456789"
     formato inválido (sobra algo que não é número), 1ª e 2ª vez → "Não consegui ler esse RG (tentativa N de 3). Escreva só os números…" (#394)
     formato inválido, 3ª vez       → HANDOFF: rg_formato_invalido (#394), sem consultar o Verde
     "não tenho" sem nenhum número ("perdi", "ficou na delegacia", "tá com ele")
                                     → HANDOFF: rg_desconhecido (#538), na hora, sem consultar o Verde
     "não sei" sem nenhum número ("não lembro", "esqueci"), 1ª vez
                                     → "Tudo bem. O RG fica na carteira de identidade…" (#538), sem contar recusa
     "não sei" de novo, ou pedido do atendimento ("pode passar", "sim") depois da explicação
                                     → HANDOFF: rg_desconhecido (#538)
     formato válido → consulta Verde (/apenado) só com os dígitos
        não encontrado, < 3 tentativas → "Quer tentar de novo?" (sim/não/RG direto)
        não encontrado, 3ª tentativa    → HANDOFF: rg_nao_encontrado
        encontrado                       → 5. "Confirma que a pessoa presa é <nome completo>?" (sim/não;
                                              #551: nome completo, ex.: "Jose dos Santos Pereira"; a #393 mascarava)
           não confirmado                 → HANDOFF: nome_nao_confirmado
           confirmado                     → 6. "Qual seu parentesco?" (texto; a regra lê as formas comuns sem IA, #212 e #755; o que ela não lê vai à IA numa lista fechada; fora da lista vira "Outro")
                                              → SEM viaOrquestrador (Tykhe, issue #191): conclui DIRETO, nunca
                                                pergunta CPF do assistido — idêntico ao comportamento de antes
                                                da issue #183.
                                              → COM viaOrquestrador (issue #191): 7. [subgrafo
                                                `identificarAssistido`, issue #183] "Qual o seu CPF?"
                                                 → consulta Verde (/pessoa) — identifica quem está CONVERSANDO,
                                                   diferente do RG acima (que identifica o PRESO)
                                                 encontrado                     → "Confirma que seus dados são: <nome mascarado>?" (sim/não, issue #189;
                                                                                    #393: primeiro nome e iniciais, ex.: "Maria S. S.", e o nome social se houver); sem a pergunta se o CPF veio da Tykhe (#236)
                                                                                    confirmou    → conclui
                                                                                    NÃO confirmou → HANDOFF: assistido_nao_confirmado
                                                 não encontrado, esgotou (3x)   → [subgrafo `cadastroPessoa`, issue #183]
                                                                                    nome, data de nascimento, endereço
                                                                                    (subgrafo `coletarEndereco`, CEP-first)
                                                                                    → POST /integra/pessoa
                                                 cadastrou com sucesso          → "Confirma que seus dados são: <nome>?" (sim/não, issue #189)
                                                                                    confirmou    → conclui (com o idPessoa novo)
                                                                                    NÃO confirmou → HANDOFF: assistido_nao_confirmado
                                                 falhou                         → HANDOFF: falha_cadastro
```

`identificarAssistido`/`cadastroPessoa` (que embute `coletarEndereco`) são os mesmos subgrafos reaproveitáveis de violência doméstica (issues #171/#176/#178) — aqui aplicados depois do RG/parentesco em vez de antes, mesmo racional (ver `docs/novo-fluxo.md`). RG do PRESO e CPF do ASSISTIDO identificam pessoas diferentes; nada na lógica de RG/processo/parentesco muda.

### `viaOrquestrador` — por que a Tykhe nunca pergunta CPF do assistido (issue #191)

Mesmo racional de `docs/fluxo-violencia-domestica.md`: a Tykhe consome este fluxo direto via `POST /atendimentos` com `flowId` explícito, contrato que já existia antes da issue #183. `viaOrquestrador` (setado só pela rota do orquestrador, `src/maria/api/orquestrador.py`, nunca pela Tykhe) decide se `identificarAssistido`/`cadastroPessoa` rodam depois do parentesco — sem esse sinal, o fluxo pula os 2 subgrafos inteiros e conclui direto, exatamente como era antes da #183.

## Regras de negócio (o que decide handoff vs conclusão)

A conclusão (`concluir`, em `src/maria/fluxos/pessoa_presa/graph.py`) checa, nesta ordem:

1. **Sem número de processo** (`temProcesso === false`) → `handoff_humano`, motivo `sem_numero_processo`. Mesmo com RG/nome/parentesco todos ok — sem processo não tem como acompanhar a situação de verdade (issue #49).
2. **Processo que não é resolvido pelo bot** (#51, #341/#352; **desde a #624** o motivo se divide em três, e `origem_processo_nao_suportada` deixou de ser emitido). Só processos de origem **SEEU** são resolvidos pelo bot; o fallback é sempre `handoff_humano`:
   - `origem_outro_sistema`: o Verde achou o processo e `dadosProcesso.origem !== "SEEU"` (PJe, DCP…). Mensagem: "o processo informado tem uma origem que ainda não consigo tratar por aqui".
   - `processo_nao_localizado`: o Verde respondeu que não achou o número (400, 404 ou 422). Mensagem: "Não consegui localizar esse número de processo no sistema…" (decisão da Nicole, 2026-11-03).
   - `falha_infra_verde`: o Verde não respondeu (erro, 5xx, demora além do prazo) ou devolveu `dados` sem `id` (#239). Sem `mensagemFinal`: vale a mensagem genérica de encaminhamento, que não fala em origem. Sem consulta (pergunta do número pulada), o motivo é `sem_numero_processo`.
   - **Número do processo (#624):** antes de consultar, a Maria tira o que não é dígito e, com 20 dígitos, monta o formato CNJ `NNNNNNN-DD.AAAA.J.TR.OOOO` que o Verde espera (o 400 do Verde é "fora do padrão"). Se não fechar 20 dígitos, pergunta **uma vez** de novo, sem consultar o Verde; na 2ª vez o número segue como digitado e o Verde decide. O log traz só quantos dígitos havia (evento `processo_recusado_formato`).
3. **Processo que não é da pessoa do RG** (issue #558, decisão do Icaro de 2026-11-26) → `handoff_humano`, `destino: atendimento_humano`, motivo `processo_nao_vinculado_ao_rg`. A Maria chama `GET /caso/consultar-casos-pessoa/{idPessoa}` (o `idPessoa` vem do `POST /apenado`) e confere se o número do processo informado (só dígitos) ou o `id` do processo consultado está entre os `numeroProcesso`/`idProcesso` dos casos. Se não está, a pessoa **não é avisada do motivo**: vale a mensagem genérica de encaminhamento. Sem número de processo, sem `idPessoa` ou com a consulta de casos falhando (infra do Verde), a conferência é pulada e o fluxo segue como antes (evento de log `processo_rg_nao_conferido`). O log traz só o resultado e a contagem de casos.
4. **Situação ou regime fora do permitido** → `handoff_humano`, motivo `dados_pessoa_nao_atendidos` (issue #57):
   - `situacao` precisa estar em: `ATIVO`, `RESDOM`, `TRABALHO EXTRAMURO`, `BAIXA HOSPITALAR`, `VPF`, `VPF/TRABALHO EXTRAMURO`, `VPF/ATIVIDADE EDUCACIONAL`, `ABERTO/DOMICÍLIO COVID-19` (comparado sem prefixo `"EM "`, que o Verde usa de forma inconsistente).
   - `tipoPreso` **não é mais critério** (issue #561, decisão do Felipe de 2026-11-26): `CONDENADO`, `SENTENCIADO` ou `PROVISÓRIO` passam se a situação e o regime passam. O valor continua nos metadados.
   - `regime` precisa ser `FECHADO` ou `SEMIABERTO` (não `ABERTO`).
5. **Tudo ok** → `concluido`.

Outros motivos de handoff, fora dessa função:
- `rg_nao_encontrado` — esgotou as 3 tentativas de consulta ao Verde (RG do preso).
- `rg_formato_invalido` (#394, decisão de 2026-11-12) — o RG foi recusado pelo formato 3 vezes (letra, barra ou texto que não é RG). O Verde não é consultado, e o texto recusado não fica nos metadados. Cada recusa gera o evento de log `rg_recusado_formato`, com `recusa`, `digitos` e `temLetra`, sem o que a pessoa digitou.
- `rg_desconhecido` (#538, decisão de 2026-11-18, revista em 2026-12-21) — a pessoa disse que não tem o RG ("não tenho", "perdi", "não acho", "ficou na delegacia", "tá com ele", "estou sem o RG"), e a conversa vai na hora, sem a Maria perguntar de novo; ou disse duas vezes que não sabe ("não sei", "não lembro", "esqueci"). Na 1ª vez do "não sei", a Maria explica onde achar o RG e oferece o atendimento humano; um pedido do atendimento depois disso ("pode passar", "quero falar com um atendente", um "sim" curto) também encaminha. Vale só para resposta **sem nenhum dígito** (regra sem IA em `graph.py`, `tipo_rg_desconhecido`); quando a frase tem "não tenho" e "não sei", vale o "não tenho". Quem ainda pode achar ("não tenho certeza", "não encontrei ainda, vou procurar") e o "não" seco recebem a explicação, como o "não sei"; "não tem problema" e "não, tenho sim" não entram na regra. Depois da explicação, só um pedido explícito encaminha: "vou falar com a família" não encerra. Não conta como recusa pelo formato e não consulta o Verde. A mensagem final é "Tudo bem. Sem o RG, não consigo encontrar a pessoa presa por aqui. Vou passar sua conversa para o atendimento humano." O evento de log `rg_desconhecido` leva `vez` e `tipo` (`nao_tem`, `nao_sabe` ou `pediu_atendimento`), nunca o texto.
- `nome_nao_confirmado` — achou a pessoa mas a pessoa que está perguntando disse que não é ela.
- `falha_cadastro` (issue #183, só no caminho `viaOrquestrador`) — CPF do assistido esgotou as 3 tentativas **e** o cadastro novo no Verde (subgrafo `cadastroPessoa`) também falhou. Roda DEPOIS da conclusão normal do RG/processo/parentesco — não confundir com os motivos acima, que são sobre o PRESO.
- `assistido_nao_confirmado` (issue #189, só no caminho `viaOrquestrador`) — achou o assistido por CPF **ou** cadastrou com sucesso, mas ele negou que os dados são dele. Diferente de `falha_cadastro` (que é sobre o `POST /integra/pessoa` em si falhar) e de `nome_nao_confirmado` (que é sobre o PRESO, via RG).
- `falha_infra_verde` (issue #172) — RG do preso **ou** CPF do assistido esgotou o retry automático de infra (401/403/5xx, `docs/integracao-verde.md`) — diferente de `rg_nao_encontrado`/"CPF não encontrado" (que são dado genuinamente não encontrado/digitado errado): nunca entra no retry de negócio "quer tentar de novo?" nem tenta `cadastroPessoa` (arriscaria duplicar cadastro de quem já tem registro).

## Medição do PJe e do DCP (#683, só log)

Desde 26/11, cerca de 1 em cada 3 atendimentos termina em `origem_outro_sistema` (56% PJe, 44% DCP). Antes de decidir se a Maria passa a tratar esses processos, o `atendimento_finalizado` traz, sem dado pessoal e sem mudar o desfecho:

- com o processo localizado, em qualquer desfecho (o SEEU serve de comparação): `instanciaProcesso` (1 ou 2), `tipoOrgaoJulgador` (só a categoria: `execucao_penal`, `violencia_domestica`, `infancia_juventude`, `segundo_grau`, `juizado`, `criminal` ou `outro`; nunca o nome do órgão) e `temMovimentos`;
- em `origem_outro_sistema`: `passariaSituacaoRegime` (as regras do item 4 aplicadas aos dados da conversa) e, quando não passaria, `criterioNaoAtendido` e `criterioSemDado`.

A conferência do processo com o RG (item 3) não entra na medição, porque exigiria uma consulta a mais ao Verde. Leitura no Logs Insights:

```
filter evento = "atendimento_finalizado" and processoLocalizado = 1
| stats count(*) as n, sum(passariaSituacaoRegime) as passaria by origemProcesso, tipoOrgaoJulgador, instanciaProcesso
```

## Tolerâncias (achadas ao vivo, ver comentários no código)

- **Sim/não tolerante** — aceita `"true"`/`"sim"`/`"s"`/`"yes"` (com/sem acento) como "sim", não só o literal `"true"` que o contrato prevê. A Tykhe às vezes repassa o texto que o usuário digitou/clicou, não o valor normalizado (issue achada 2026-08-31).
- **"Tenho" conta como sim na pergunta do processo** (#753) — só nessa pergunta, além do Sim, contam como sim as formas comuns de "tenho" (`"tenho"`, `"sim, tenho"`, `"tenho sim"`, `"sim."` com ponto) e os ACEITES do orquestrador (`"claro"`, `"ss"`, `"pode"`...), por regra, sem IA. A negação vem antes, então `"não tenho"` e `"ainda não"` seguem como não, pelo RG. A `resposta_eh_sim` geral não muda (`resposta_afirma_ter_processo` em `shared/respostas.py`). Quem digita o número de 20 dígitos no lugar do "sim" vai direto consultar, sem a Maria perguntar o número de novo (como a violência doméstica já fazia).
- **RG digitado direto na confirmação de retry** (issue #54) — na pergunta "quer tentar de novo?", se a resposta já é um RG válido (só números, com ou sem ponto, traço e espaços, #343), usa direto como novo RG, sem perguntar "qual o RG?" de novo.
- **Parentesco lido pelas palavras** (#212, #755) — a resposta à pergunta do parentesco é lida sem IA quando casa inteira com uma forma conhecida: o parentesco direto ("sou a mãe dele", "genro"), o composto ("marido da filha dele", "pai da minha esposa"), a relação contada pela família ("o pai dele é meu irmão" vira Tio(a); "ele é casado com a minha filha" vira Sogro(a)) e "é meu sobrinho". Sem o gênero ("meu irmão", "somos irmãos", "meu irmão por parte de pai"), a Maria pergunta "Você é irmão ou irmã dele?". O que a regra não lê vai à IA. Evento `parentesco_sem_ia`, sem a resposta nem o valor.
- **Extração livre por IA** (desligada por padrão, `EXTRACAO_LIVRE_IA=true` liga) — deixa a pessoa contar tudo de uma vez ("processo tal, RG tal, sou mãe dele") e extrai `temProcesso`/`numeroProcesso`/`rg`/`parentesco` de uma vez, pulando as perguntas correspondentes. Desde a #759, o parentesco extraído passa pelas regras da pergunta do parentesco, e o `temProcesso` só pula a pergunta se for booleano; o que não passa faz a Maria perguntar (evento `extracao_descartada`, só com o campo e o motivo). Desde a #787, o RG e o número do processo sem nenhum dígito também são descartados: com o guardrail da conta (#767), o modelo recebe `{rg}` e `{processo-cnj}` no lugar dos números e devolve o marcador, que a Maria recusaria como RG ou processo digitado errado.

## Dados do Verde usados

- `POST /apenado` (por RG) — `idSeap`, `idPessoa`, `nome`, `situacao`, `tipoPreso`, `regime`. RG não encontrado vem como `"dados": {}` (objeto vazio, não `null`).
- `GET /processo/consultar/{numero}` — `id`, `origem`, `instancia`, `nomeAssunto`, `nomeOrgaoJulgador`, `movimentos` (com `traducao` em linguagem simples, pronta do Verde).
- `GET /pessoa?cpf=` e `POST /integra/pessoa` (issue #183, mesmos usados por `identificarAssistido`/`cadastroPessoa`) — identifica/cadastra o ASSISTIDO, não o preso.

Ver `docs/integracao-verde.md` pros detalhes de cada chamada.
