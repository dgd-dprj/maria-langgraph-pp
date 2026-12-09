# Gravação da conversa inteira (#649)

Guarda cada mensagem do assistido e da Maria, uma linha por mensagem, para o Visor Maria mostrar o chat inteiro e para relatórios de contagem. **Tudo vem desligado**: sem `GRAVAR_CONVERSA=true` nada é criado nem gravado.

## O que existe

| Tabela | Para quê |
|---|---|
| `conversas` | uma linha por `chatId`, criada no primeiro contato (inclusive no orquestrador); guarda o contador atômico de turno e sequência |
| `mensagens` | id próprio por mensagem, `chat_id` (chave estrangeira de `conversas`), `autor` (`assistido`, `maria`, `humano`), `turno`, `seq`, `flow_id` |
| `mensagens_texto` | o texto, **cifrado** (Fernet), separado da mensagem, com `expira_em` opcional |
| `mensagens_rotulos` | emoção (normal, triste, ansioso, irritado, vulnerável), `violencia` (nulas desde o prompt `v3`, #667; linhas antigas mantidas) e `tom` (número de 1 muito negativo a 5 muito positivo, 3 neutro; nulo até o classificador preencher, #662), uma linha por mensagem e versão do prompt |

Relatórios só de números, sem texto: views `mensagens_por_dia`, `mensagens_por_conversa` e `rotulos_por_dia`.

A ligação com `atendimentos` é por `chat_id` (junção), não por chave estrangeira: `atendimentos` só nasce depois de o fluxo ser escolhido, e o orquestrador já conversa antes disso.

## Como funciona

- As rotas `/atendimentos`, `/atendimentos/respostas` e as do orquestrador gravam **depois** de responder, em segundo plano. Erro ou lentidão do banco nunca muda a resposta. Só respostas com status 200 são gravadas; a repetição tratada na #484 não duplica.
- **O relato não se perde quando a Maria falha (#659):** com erro 500 ou exceção, a mensagem da pessoa é gravada sozinha, no mesmo `chat_id`. Se a Tykhe repetir a mesma mensagem logo depois, a nova rodada reaproveita essa mensagem (a resposta da Maria entra no mesmo turno) em vez de duplicar; só vale quando a última mensagem do chat é da pessoa e tem o mesmo texto, então um "sim" repetido de propósito, com a Maria respondendo no meio, continua sendo duas mensagens. Respostas 4xx não gravam.
- Cada rodada (fala da pessoa e resposta da Maria) é uma transação só, com o turno reservado no banco.
- Sem `MENSAGENS_CHAVE_CIFRA`, a mensagem é gravada e o texto não.
- Com `CLASSIFICAR_TOM=true`, a mensagem da pessoa vai ao Bedrock (sa-east-1) sem e-mail nem números longos, e o rótulo é gravado, só com o número do tom (1 a 5, prompt `v3`; emoção e violência deixaram de ser classificadas, #667). O rótulo só orienta o humano e o relatório; a Maria não muda o que diz por causa dele.
- `MENSAGENS_RETENCAO_DIAS` define quando o texto pode ser apagado (a mensagem e o rótulo ficam). Sem a variável, nada expira. Nada roda sozinho: `apagar_textos_expirados` só apaga quando alguém a chama.

## Ler o histórico (#653)

`GET /conversas/:chatId`, com a mesma `API_KEY` das outras rotas. Desligada por padrão: sem `LER_HISTORICO=true` a rota não existe (404). Devolve `{chatId, mensagens: [{id, seq, turno, autor, fluxoId, criadoEm, texto, textoDisponivel, rotulos: [{tom}]}]}` em ordem de `seq`. `texto` vem decifrado; `null` com `textoDisponivel: false` quando não há texto (sem chave na gravação, expirado, ou chave que não decifra). 404 para chat sem conversa gravada; 503, sem detalhe, se o banco falhar. O texto nunca vai para o log. Aparece no `/docs` (tag `conversas`) só onde `LER_HISTORICO` está ligada. O caminho não é `/atendimentos/:chatId/...` porque o roteador aceita um parâmetro só no fim.

## Limites conhecidos

- Nomes não são removidos antes de ir ao Bedrock.
- O classificador foi validado só com mensagens inventadas.
- O autor `humano` existe na tabela, mas nada o grava ainda.
- O mesmo relato repetido pela Tykhe depois de um sucesso (sem falha) é gravado duas vezes, com duas respostas da Maria.
- Duas rodadas muito próximas do mesmo chat podem ser gravadas fora de ordem de chegada (a numeração não repete nem falha).
- **Não ligar em produção** antes das decisões de LGPD: prazo de retenção, quem pode ler o texto, o que fazer com conversas antigas e base legal/RIPD com o encarregado da DPRJ.
