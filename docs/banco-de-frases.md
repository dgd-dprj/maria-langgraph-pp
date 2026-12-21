# Banco de frases e relatório mensal (#750)

A Maria melhora o entendimento das respostas **sem guardar o que a pessoa escreve**. O ciclo é este:

1. o relatório mensal mostra, só com contagens, onde as pessoas travam;
2. a equipe escreve frases **inventadas** parecidas no banco;
3. muda a regra (ou o prompt);
4. o banco prova que a mudança melhorou sem piorar outra pergunta.

Decisões da Nicole (2026-12-21, #750):
- o banco fica em `tests/frases/`;
- o primeiro PR cobre as perguntas que a Maria entende por regra, sem IA;
- toda frase nova passa pela revisão da Nicole no PR;
- a Nicole faz o relatório mensal.

## O banco: `tests/frases/<pergunta>.json`

Um arquivo por pergunta: `rg`, `tem_processo`, `numero_processo`, `cpf` e `parentesco`. Cada um traz o texto da pergunta, as **ações** possíveis (o que a Maria pode fazer), os **tipos** de frase e as frases. Campos de cada frase:

| Campo | Obrigatório | O que é |
|---|---|---|
| `frase` | sim | A resposta inventada, escrita como no WhatsApp |
| `tipo` | sim | Um dos `tipos` do arquivo (por exemplo, `nao_tenho`, `processo_no_lugar`) |
| `esperado` | sim | Uma das `acoes`: o que a Maria **deve** fazer |
| `contexto` | não | `depois_da_explicacao`: a resposta vem depois da explicação do "não sei" (#538) |
| `pendente` | não | A Maria ainda não faz o esperado: a issue (`#539`) ou `sem issue: <motivo>` |
| `nota` | não | Por que o esperado é esse, quando não é óbvio |

**Sem decisão, não há `pendente`.** Quando ninguém decidiu o que a Maria deve fazer, o `esperado` é o que ela faz hoje, e a `nota` diz que falta decisão (por exemplo, "não tenho cpf" na pergunta do CPF).

### Regras do banco (LGPD)

- **Só frases inventadas.** Nunca uma frase copiada de conversa real, nem "anonimizada".
- **O teste confere sozinho:**
  - um número que fecha a conta do CPF só entra se estiver na lista de fictícios (`CPFS_FICTICIOS` em `tests/frases/avaliar.py`);
  - um número de processo só entra se começar por `00000`;
  - nenhuma frase passa de 120 caracteres.
- Nome de pessoa, endereço e qualquer outro dado real ficam fora. Isso a revisão do PR confere.

### O teste (`tests/frases/test_banco_de_frases.py`, roda no CI)

- **Regressão:** uma frase sem `pendente` que a regra erra derruba o CI.
- **Lacuna corrigida:** uma frase com `pendente` que passa a acertar também derruba o CI (`xfail` estrito), para a marca sair no mesmo PR. Assim, o acerto de referência só sobe.
- **Formato:** o teste também confere o formato do arquivo, frases repetidas e as travas de LGPD.

### O acerto, por pergunta e por tipo

```bash
uv run python -m tests.frases.avaliar
```

Sem rede e sem custo. Mostra o acerto e a lista do que a Maria ainda não faz como devia. Em 2026-12-21: 139 frases, 14 lacunas conhecidas:
- 7 no "tem processo?": "tenho", "sim, tenho", "claro" viram "não";
- 6 no RG: o número do processo (#539), o prefixo "rg" e "tão com a polícia";
- 1 no parentesco: "kkk" no fim.

### Como acrescentar frases

1. Escreva a frase inventada no arquivo da pergunta, com o `tipo` e o `esperado`.
2. Se a Maria ainda não faz o esperado, marque `pendente` com a issue (ou abra uma).
3. Rode `uv run pytest -q tests/frases` e `uv run python -m tests.frases.avaliar`.
4. Abra o PR junto com a mudança de código que ele mede (regra de PR só com código, #357). A Nicole revisa as frases.

## Relatório mensal: `scripts/avaliacao/relatorio_mensal.py`

```bash
uv run python scripts/avaliacao/relatorio_mensal.py                                            # o mês passado, produção
uv run python scripts/avaliacao/relatorio_mensal.py --inicio 2026-12-19T00:00 --fim 2026-12-21T10:00
```

Precisa de uma credencial AWS que leia o CloudWatch Logs de São Paulo (só leitura). Datas no horário de Brasília. A saída é em Markdown, com três tabelas:
- **Como os atendimentos terminaram:** `atendimento_finalizado` por fluxo, `statusFinal` e `motivoHandoff`.
- **Como a Maria leu as respostas:** recusas e leituras sem IA por tipo (`rg_recusado_formato`, `rg_parece_cpf`, `rg_desconhecido`, `processo_recusado_formato`, `cpf_digito_invalido`, `parentesco_sem_ia`, `parentesco_fora_da_lista`), com `recusa`, `vez`, `tipo`, `temLetra` e se havia número.
- **Onde as conversas param:** nas conversas sem desfecho, o último evento antes de a pessoa parar.

As consultas só agregam. Nenhuma lê `@message`, e o `chatId` só junta os eventos de uma conversa no meio da conta; a saída nunca o mostra (o teste e o próprio roteiro conferem).

### Conferência manual (2026-12-21)

Rodado contra a produção de 19/12 00h a 21/12 10h, e comparado com as contagens feitas à mão no mesmo dia (comentários na #538 e na #539):

| O quê | Relatório | À mão |
|---|---|---|
| Atendimentos encerrados | 41 | 41 |
| `rg_recusado_formato` | 24 | 24 |
| `rg_parece_cpf` | 9 | 9 |
| `processo_recusado_formato` | 6 | 6 |
| Conversas sem desfecho | 7 | 8, contando até 10h16; a 8ª começou depois das 10h |
