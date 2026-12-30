# Migração de TypeScript para Python

Este documento conta a mesma história da issue [#208](https://github.com/dgd-dprj/maria-langgraph-pp/issues/208), para quem abrir o repositório depois. A issue é a fonte das decisões; cada decisão nova entra lá como comentário e aqui.

## O que mudou e o que não mudou

O serviço foi reescrito de TypeScript (Node 22, Fastify, LangGraph JS, pnpm) para Python 3.12 (FastAPI, LangGraph Python, uv, ruff, mypy, pytest).

**A régua é comportamento idêntico ao de `develop` @ `4e695f2`**: mesmas perguntas, mesmos desfechos, mesmo contrato HTTP com a Tykhe e mesmos logs consumidos pelo Grafana. Funcionalidade nova, melhoria e mudança de contrato ficaram fora. O que valia melhorar está na seção [Melhorias registradas, fora do escopo](#melhorias-registradas-fora-do-escopo), sem implementar. **A régua cumpriu o papel dela em 2026-10-23**, quando produção passou a rodar Python. Ver a seção "Janela das correções", logo abaixo.

O código TypeScript não foi copiado nem convive com o Python. Ele continua em `develop` (e no histórico do git) como fonte de comportamento.

## Janela das correções (aberta em 2026-10-23)

**Decisão da Nicole, registrada na #208.**

> **Corrigido em 2026-10-26 (Nicole): a equipe testa na `main` (produção), e não no release.** A janela vale para a `main`, onde estão a equipe e o atendimento real. Merge em `develop` sobe só o release, que ninguém usa, e não espera pela janela: o #319, o #322 e o #328 entraram nesse dia por isso. As regras abaixo continuam, aplicadas ao PR de release (`develop` → `main`): o grupo 5 não vai para a `main` enquanto a equipe testa, e o PR de release que leva correção que muda comportamento entra em horário combinado e com o guia de teste atualizado. Os atendimentos de teste estão misturados aos reais na produção (#208). O texto original fica como está, para registro.

> **2026-12-28 (Nicole): promoções para a `staging` congeladas até janeiro de 2027.** Nada sobe para a `staging` (nem, por consequência, para a `main`) até o mês que vem. Tudo que for resolvido fica na `develop` e espera a janela de janeiro; as correções continuam entrando na `develop` normalmente. Registro na #208 ([comentário de 2026-12-28](https://github.com/dgd-dprj/maria-langgraph-pp/issues/208#issuecomment-8154220677)).

**Por quê:** com produção em Python (release #310, `15fd757`, estável às 12:33), não há mais versão TypeScript em nenhum ambiente para comparar. A régua de reproduzir develop, inclusive os defeitos, existia para que cada diferença entre as versões fosse erro de tradução, e não mudança de propósito. Com uma versão só, essa comparação acabou. As correções marcadas "aprovada, aguardando janela" no índice de issues podem entrar.

**Ordem:**

| Prioridade | Issues | Motivo |
|---|---|---|
| 1 | #316 | Prazo: a próxima renovação automática do token de produção, em 2026-10-25, ~13:27. É a causa do incidente de 22 e 23/10 (#308). **Feita em 2026-10-23** (PR #318, `fc345df`) |
| 2 | #239 e #232 | O mesmo padrão do incidente: falha de infraestrutura (Verde, CEP) vira resposta de negócio para a pessoa |
| 3 | #220 | Corpo da resposta do Verde no log, com dado pessoal. **2026-11-18 (decisão da Nicole): o log do cadastro e do encaminhamento passa a ter só o status HTTP e o `codigo` do erro.** Faltam a conferência dos logs já gravados (30 dias) e a decisão sobre a mensagem do Verde que o cadastro devolve à pessoa |
| 4 | #212 | Validação da saída da IA e lista de parentescos |
| 5 | #210, #211, #231 e #280 | Mudam o que a Tykhe recebe |
| 6 | #230 | Contagem de tokens. Falta a medição |

**Regras para toda correção:**
1. **O grupo 5 não entra enquanto a equipe estiver testando.** Mudar o contrato com a Tykhe no meio da validação confunde quem testa e quem lê o resultado.
2. **Resposta gravada não se edita.** Se uma correção mudar o **valor** de uma resposta gravada em `tests/fixtures/contrato/`, o caso é **aposentado da conferência com registro**: o motivo, a issue e o teste escrito que passa a cobrir o comportamento novo. A fixture fica intacta. Campo novo e opcional continua no mecanismo da #294 (`tests/api/campos_posteriores.py`). Ver "As respostas gravadas são evidência, não teste de regressão".
3. **Guia de teste:** cada PR de correção que muda comportamento atualiza o `docs/guia-teste-homologacao.md`, e o merge entra em horário combinado com a equipe. Todo merge em `develop` reinicia o release.

**#393, item 1 (decisão da Nicole, 2026-11-04):** com o CPF digitado na conversa, "Confirma que seus dados são: …?" mostra o nome **mascarado**, com o primeiro nome e as iniciais dos outros ("Maria S. S."), e o nome social quando o Verde tiver um. Quem digita o CPF de outra pessoa não vê mais o nome completo dela. Contrato igual e nenhuma resposta gravada aposentada.

**#344 (decisão da Nicole, 2026-12-07): prazo total de 25 s na chamada ao Verde, e prazo estourado sem nova tentativa.** Em 07/12, das 8h05 às 10h33 (Brasília), o Verde demorou na consulta da pessoa presa: 17 tentativas esgotaram os 30 s, e as respostas que passaram pelas três tentativas levaram cerca de 90 s, depois do corte de 30 s do CloudFront. A escolha foi o prazo total, e não subir o `origin_read_timeout` do CloudFront (que é infraestrutura de produção, do Ícaro, e não resolveria um limite menor do lado da Tykhe). Muda o comportamento: com o Verde lento, a pessoa recebe o encaminhamento do `falha_infra_verde` em até cerca de 25 s, em vez de nenhuma mensagem. O prazo estourado passa a sair no log como `tipoErro: "timeout"`; o Visor conta `timeout` e `auth_ou_infra` juntos como erro do Verde (visor-maria #74). Contrato com a Tykhe igual, nenhuma resposta gravada aposentada. Guia de teste atualizado (seção 4, "Quando o Verde demora"). Detalhe em `docs/integracao-verde.md`.

**#393, item 2 (decisão da Nicole, 2026-11-04):** depois do RG, "Confirma que a pessoa presa é …?" também mostra o nome mascarado ("Jose S. P."). O contrato não muda, mas o valor de quatro respostas gravadas muda, e os casos saem da conferência com registro (regra 2), em `tests/api/casos_aposentados.py`: `pessoa-presa-resposta-rg-200` e `pessoa-presa-get-metadados-parciais-200` (conferência `contrato`), e `pp_rg` e `pp_get_confirma_nome` (`pr2`). As fixtures ficam intactas; o teste escrito é o `test_393_*` de `tests/fluxos/test_pessoa_presa.py`. A medição da #321 (o que um fluxo novo muda) desconta esses casos, que falham com ou sem fluxo novo.

Os itens 3 e 4 da #393 (o órgão e o município em violência doméstica e a confirmação no cadastro) continuam aguardando decisão.

**#248 (decisão da Nicole, 2026-11-09, [registro na #208](https://github.com/dgd-dprj/maria-langgraph-pp/issues/208#issuecomment-6748053659)):** quando a classificação falha por erro da IA, continua o padrão: 3 tentativas e o encaminhamento para a equipe (`redirecionado`, `tipoCaso: outros`). O encaminhamento passa a levar `motivo: "ia_indisponivel"` e, em `resposta`, a mensagem "Estou com uma instabilidade agora e não consegui entender sua mensagem. Vou te passar para a nossa equipe. Se preferir, tente de novo daqui a alguns minutos." Relato vago continua sem o campo. É do grupo 5 (muda o que a Tykhe recebe): entra depois do teste da equipe. A confirmar com a Tykhe se ela mostra a `resposta` no `redirecionado`.

**#450 (decisão da Nicole, 2026-11-09, [registro na #208](https://github.com/dgd-dprj/maria-langgraph-pp/issues/208#issuecomment-6749628235)):** multi-fluxo fase 1b, só no release.
- A Maria gera um `chatId` para cada assunto (`POST /atendimentos/proximo-assunto`).
- Os pendentes ficam guardados por assistido, pelo `idPessoa` do Verde, por 30 dias, com aviso ao assistido. Se surgir algo que possa demorar, o prazo é prorrogado por mais 30 dias. Sem contato até o fim do prazo, o pendente é excluído.
- Quando a pessoa volta, a Maria pergunta se ela quer o assunto novo ou o pendente.
- Nunca se guarda o texto do relato.
- **CPF desde o começo, em qualquer fluxo** ([decisão na #208](https://github.com/dgd-dprj/maria-langgraph-pp/issues/208#issuecomment-6749752479)): vem da Tykhe na 1ª chamada ou é perguntado logo depois da 1ª mensagem. O risco vem antes, e os fluxos não perguntam de novo.
- **Uma prorrogação por assunto** ([decisão na #208](https://github.com/dgd-dprj/maria-langgraph-pp/issues/208#issuecomment-6749808513)): 30 dias, mais 30, no máximo 60; com mais de um assunto, cada um tem a sua.
- **Revisto em 2026-11-10 (decisão da Nicole): identificação pelo `idUsuario`, ID do assunto e `chatId`, no lugar do CPF no começo.**
  - A Tykhe manda o `idUsuario` (o id da pessoa na Tykhe) na 1ª chamada do orquestrador. Ele é a chave da pessoa nos assuntos guardados, no lugar do `idPessoa` do Verde. Sem ele, nada é guardado.
  - Cada assunto guardado também tem o `chatId` da conversa e o próprio id, que é o `chatId` do assunto (`<chatId>-assunto-N`).
  - A Maria deixa de perguntar o CPF logo depois da 1ª mensagem; os fluxos voltam a pedir o CPF quando precisam. A decisão de 09/11 sobre o CPF desde o começo deixa de valer.
  - A tabela `assuntos_pendentes` do release migra sozinha: `id_pessoa` vira `id_usuario`, e as linhas de 09/11 ganham o prefixo `idPessoa:` (nada é apagado; elas vencem em 30 dias).
- **Urgência por assunto (decisão da Nicole, 2026-11-10).**
  - Cada pendente traz `urgencia` (`urgente` ou `menos_urgente`).
  - Ela vem de uma tabela por assunto (saúde, plano de saúde, violência doméstica e pessoa presa são urgentes; o resto é menos urgente). O sinal de risco do relato sobe qualquer assunto para urgente.
  - A mensagem ao assistido separa os dois grupos, na pergunta dos guardados e no fim de cada assunto concluído, e o urgente é oferecido logo.
  - As frases novas vão para a revisão da equipe.
- **Assuntos em aberto (decisão da Nicole, 2026-11-11).** A pessoa vem resolver alguma coisa, então a conversa não começa com pergunta.
  - Se o que ela contou é um assunto já guardado, a Maria retoma esse assunto ("Você já tinha esse assunto com a gente…"), sem abrir outro igual.
  - Se ela pede para ver os assuntos ("quero ver meus assuntos"), a Maria mostra a lista.
  - No fim de cada assunto concluído, inclusive no multi-fluxo, sem um urgente na vez, o fim da conversa: "Resumo da nossa conversa:" (cada assunto atendido, com o desfecho e um código de 6 letras e números), "Quer continuar com algum desses assuntos ou encerrar a conversa?" e "Ainda em aberto:" (urgência, "em aberto até dd/mm" e a fase). Os botões: um por assunto em aberto, "Falar de um assunto novo" e "Encerrar a conversa". A violência doméstica aparece como "a situação que você contou", com desfecho neutro. Campos novos `resumoDaConversa` e `opcoesDoFim`; `assuntosEmAberto` ganha `codigo`, `fase` e `venceEm`. A lista também vem pela rota nova `POST /atendimentos/assuntos-em-aberto`, e a escolha abre pela rota do próximo assunto.
  - Fica para depois de 13/11: retomar um assunto que ficou no meio, em andamento, em outra conversa.
- **O assunto pelo `flowId` (decisão da Nicole, 2026-11-13).** Em `assuntosEmAberto` (no fim da conversa e na rota dos assuntos em aberto), o assunto é identificado pelo `flowId` (assunto da Maria) ou pelo `tipoCaso` (assunto da Tykhe), e não mais pelo `chatIdAssunto`, que saiu da resposta. Cada um aparece uma vez só na lista. A Tykhe manda esse valor como `assunto` na rota do próximo assunto (`"assunto": "agendamentos"`), e a Maria acha o assunto em aberto da pessoa. O id interno (`<chatId>-assunto-N`) ainda é aceito, para quem já usava; um `flowId` que não está em aberto dá 404. O `chatId` que a Maria gera para cada assunto continua na resposta que abre o assunto: é com ele que a conversa segue em `/atendimentos/respostas`. Muda o contrato com a Tykhe (só no release); `docs/contrato-tykhe.md` atualizado.
  - **Depois, no mesmo dia (pedido da Nicole):** a rota do próximo assunto passa a receber o assunto pelos **mesmos campos** da lista: `flowId` (assunto da Maria) ou `tipoCaso` (assunto da Tykhe), por exemplo `{"chatId": "<conversa>", "flowId": "3df874f2-…"}`. O `/docs` ganha a descrição de cada campo e um exemplo de verdade, no lugar de `"string"`; a rota dos assuntos em aberto também. O campo `assunto` continua aceito e aparece no `/docs` como antigo (`deprecated`).
- **A ordem dos assuntos (decisão da Nicole, 2026-11-13):** violência doméstica, pessoa presa e saúde (com o plano de saúde), nessa ordem, e depois o resto. Antes, a saúde vinha primeiro (28 e 29/10). Os testes que levavam o plano até o fim agora escolhem o plano na resposta à ordem ("o plano primeiro").
- **Os textos do fim (decisão da Nicole, 2026-11-13).**
  - O fim da conversa mantém a pergunta antes ("Quer continuar com algum dos assuntos em aberto ou encerrar a conversa?", ou "com o assunto em aberto" quando é um só). Depois vem "Ainda em aberto:", com os assuntos numerados e separados em "Urgente:" e "Menos urgente:", e "Outras opções:", com o assunto novo e o encerrar.
  - Todas as listas de escolha saem numeradas, com "Responda com o número da opção.", e os botões levam o mesmo número ("1. O caso novo"). A resposta vale pelo número, pelo texto do botão ou pelo nome.
  - "Qual você quer resolver primeiro?" passa a ter botões (`opcoes`).
  - A lista da rota dos assuntos em aberto ganha "Encerrar a conversa".
  - O assunto que termina no atendimento humano com outro pendente avisa: "Também ficou para depois: …". Antes, só quem atendia via os pendentes.
  - As frases novas vão para a revisão da equipe, e o guia de teste foi atualizado.
- Em aberto: a rota de atendimento online do Verde.

**#508 (decisões da Nicole, 2026-11-16 e 17): o Qwen simpático na pergunta de desambiguação, com o tom medido na produção.**
- **Por quê:** o Qwen vai ser a IA de frente, no lugar do Haiku, e respondia de forma literal ("ok", no teste do Actions).
- **Onde:** só na pergunta de desambiguação, e só com o Qwen. A reescrita das perguntas segue desligada desde 31/08. Com o Haiku, o prompt fica idêntico.
- **Emoji:** permitido, nunca em violência doméstica nem pessoa presa. Além da regra no prompt, o código tira o emoji nesses casos.
- **Comparação** (aprovada, US$ 0,1922; 30 relatos inventados × 3 versões × 2 passadas): acolhimento em 59 de 60 no Qwen com o tom, contra 51 do Haiku e 54 do Qwen sem o tom, com 18,8 palavras em média.
- **Tom de verdade, só em números (17/11):** "não faz sentido o painel com tudo fictício". A Maria registra o evento `desambiguacao_tom` com as regras de cada pergunta, nunca o texto nem o relato, e o Visor mostra (visor-maria#12).
- Muda o que a pessoa vê no release: o guia de teste foi atualizado, e o merge espera o horário combinado. Deve entrar antes do corte para São Paulo (#509), para o Qwen chegar à produção já com o tom.

**#502 e #503 (decisão da Nicole, 2026-11-16): depuração em 6 fases (detectar, reproduzir, isolar, achar a causa, corrigir e prevenir), conferida no Visor.**
- **#502, sem IA e sem custo:**
  - o job `ponta_a_ponta` do CI testa os fluxos do Verde até o fim, com o Verde, a IA e o e-mail simulados. É o que o QA da staging não confere, porque o Verde de homologação tem cópia de dados reais;
  - as regras de segurança `S` do ruff passam a valer em `src/`;
  - o CodeQL roda em todo PR, na `develop` e toda semana.
- **QA da staging no Actions (#502, depois da #463):** contra o release de São Paulo, com teto de US$ 0,10 por rodada. Se passar, o QA para e avisa a Nicole e o Ícaro, para os dois decidirem se vale passar o valor naquela verificação.
- **#503:** a rotina com IA percorre as 6 fases, também com teto de US$ 0,10 por investigação e o mesmo aviso. O patch fica como artefato, sem PR automático, e a issue pública nunca leva conteúdo de log. O custo é medido com `count_tokens` antes de ligar.
  - **17/11, custo medido** (aprovado, US$ 0,0541): o `count_tokens` não aceita o Qwen, e a medida veio do `usage` de uma investigação de teste. Por investigação, de US$ 0,011 a 0,015 só com o trecho alterado, e de US$ 0,025 a 0,058 com os arquivos inteiros, no preço do Haiku.
  - **17/11, decisões da Nicole:** o Qwen3 Coder 30B (achou a causa e o patch em cerca de 1 s por fase); na hipótese, só o trecho alterado; teto de US$ 0,10.
  - **17/11, implementada** (`scripts/depuracao/investigar.py`, `.github/workflows/depuracao.yml`):
    - o gatilho é o CI de um PR **do próprio repositório** que falhou (nunca fork), pelo papel `nicole-github-actions`;
    - o bisect, a reprodução e a conferência dos patches rodam sem IA.
  - **Validada** (duas rodadas aprovadas, US$ 0,0128 e US$ 0,0113, mais uma repetição gratuita com as respostas salvas): as 6 fases até "correção pronta", com o culpado certo. As rodadas acharam e corrigiram três defeitos da própria rotina: o id de teste com parâmetro, o patch sem contexto depois com o CRLF no Windows, e a frase nova do bisect.
  - **Decisão da Nicole:** fica na `develop` e só sobe para a `staging` quando ela chamar.
- **Achados de 16/11 (comentados na #463):**
  - o release da Virgínia já foi apagado, mas o `deploy-release.yml` ainda publica lá;
  - o release de São Paulo, o que a Tykhe usa, roda o código de 11/11, sem a #495 e a #497.
- **Visor:** a tela Depuração (visor-maria#10) e a leitura do release de São Paulo (visor-maria#11).

**#538 (decisão da Nicole, 2026-11-18, revista no teste local de 2026-12-21): "não sei" ou "não tenho" na pergunta do RG da pessoa presa.**
- **Por quê:** a resposta sem número caía na recusa pelo formato (#394) e recebia três vezes "Não consegui ler esse RG", como se a pessoa tivesse digitado errado. Na produção de São Paulo, de 19 a 21/12, 9 conversas tiveram a 1ª recusa do RG sem nenhum número: 5 terminaram pelas 3 recusas e 1 desistiu.
- **A regra, sem IA** (`tipo_rg_desconhecido` em `fluxos/pessoa_presa/graph.py`): resposta sem nenhum dígito, conferida sem acento, em minúsculas e sem pontuação. "Não tenho" (`nao_tem`: "não tenho", "perdi", "não acho", "ficou na delegacia", "tá com ele", "estou sem o RG") vale mais que "não sei" (`nao_sabe`: "não sei", "não lembro", "esqueci", "sei lá"). Pela revisão do PR, "não tenho certeza", quem ainda vai procurar ("ainda", "vou procurar") e o "não" seco contam como "não sei"; "não tem problema" e "não, tenho sim" ficam fora; e o pedido do atendimento depois da explicação precisa ser explícito ("vou falar com a família" não encerra).
- **"Não tenho":** `handoff_humano` na hora, com o **motivo novo** `rg_desconhecido` e a mensagem "Tudo bem. Sem o RG, não consigo encontrar a pessoa presa por aqui. Vou passar sua conversa para o atendimento humano." A decisão de 18/11 explicava antes; no teste de 21/12, a Maria perguntava de novo o que a pessoa já tinha respondido.
- **"Não sei":** na 1ª vez, a explicação de onde achar o RG, com a oferta do atendimento humano, sem contar recusa. O 2º "não sei" (ou "não tenho"), ou o pedido do atendimento depois da explicação ("pode passar", "quero falar com um atendente", um "sim" curto), encerra em `rg_desconhecido`.
- **Sem o texto:** o que a pessoa escreveu sai do estado e dos metadados. Evento de log `rg_desconhecido` com `vez` e `tipo` (`nao_tem`, `nao_sabe`, `pediu_atendimento`).
- **Testes:** o da #394 que usava "não sei o RG" como 3ª recusa passou a usar "rg?"; a topologia de pessoa presa ganhou os nós `registrarRgDesconhecido`, `prepararPerguntaRgDesconhecido` e `rgDesconhecido`.
- Muda o que a pessoa vê: o guia de teste foi atualizado, e o merge espera o horário combinado com a equipe. O aprendizado contínuo (banco de frases e limites da IA) ficou para a #750.

**#497 (decisão da Nicole, 2026-11-16): o CPF é conferido pelos dígitos verificadores, sem IA, antes de consultar o Verde.**
- **Por quê:** desde a `v1.2.0` (13/11), 7 das 17 conversas que terminaram em `rg_nao_encontrado` tinham 11 dígitos, o tamanho do CPF. Uma consulta ao Verde e uma tentativa eram gastas à toa. A conta é exata, não custa nada e é imediata; a IA custaria uma chamada a cada número e poderia errar.
- **A regra** (`maria/shared/cpf.py`): sem ponto, traço e espaços, 11 dígitos, não todos iguais, e os dois últimos são os dígitos verificadores dos nove primeiros.
- **Pergunta do RG da pessoa presa:** um CPF não vai ao Verde. A Maria responde "Esse número parece um CPF. Preciso do RG da pessoa presa: o número da identidade dela (tentativa N de 3). Pode escrever só os números ou com pontos e traço." Conta como recusa pelo formato (#394): a 3ª termina em `rg_formato_invalido`. O mesmo vale para o CPF digitado direto no "quer tentar de novo?". Um RG de 11 dígitos que não fecha a conta segue para o Verde.
- **Perguntas do CPF** (identificar o assistido, o CPF no "quer tentar de novo?" e o CPF da outra pessoa no plano de saúde): o CPF digitado com a conta errada não vai ao Verde. A Maria responde "Esse CPF não está certo. Confira os 11 números e escreva de novo." e conta uma das 3 tentativas, com os desfechos de antes. Antes, a pergunta do CPF do assistido não conferia nada (achado A5).
- **O CPF de `dadosConhecidos` não passa pela conta:** o contrato com a Tykhe não muda (mesmos campos e `motivoHandoff`, só o texto).
- **Log sem o número:** `rg_parece_cpf` (com `recusa`, `digitos` e `temLetra`) e `cpf_digito_invalido` (com `tentativa`).
- **Mock do Verde:** as sentinelas da pessoa pelo CPF (`00000000000`, `66666666666`) não fecham a conta. Ganharam equivalentes que fecham (`00000000191` e `66666666070`), e as antigas continuam valendo para o CPF que vem da Tykhe. Os testes que digitavam CPFs fictícios sem a conta passaram a digitar CPFs que fecham.
- **Cinco respostas gravadas aposentadas** com registro, sem editar (conferência pr2): `vd_cpf` e, porque dependem da mesma conversa, `vd_get_concluido`, `vd_409_concluido`, `rota_get_query` e `rota_get_escape_invalido_query`.
- **A Tykhe** faz a mesma conferência no fluxo próprio do CPF e do RG, com os identificadores da #497.
- Muda o que a pessoa vê: o guia de teste foi atualizado, e o merge espera o horário combinado com a equipe.

**#394 (decisão da Nicole, 2026-11-12):** limite de recusas do RG pelo formato na pessoa presa.
- A recusa diz a tentativa e dá um exemplo fictício: "Não consegui ler esse RG (tentativa N de 3). Escreva só os números do RG da pessoa presa, sem letras. Por exemplo: 123456789.".
- Na 3ª recusa, `handoff_humano` com o **motivo novo** `rg_formato_invalido` (mudança de contrato aceita: a Tykhe encaminha pelo `destino`, como mostrou o teste de 04/11), sem consultar o Verde e sem guardar o texto recusado.
- Evento de log `rg_recusado_formato` em cada recusa, com `recusa`, `digitos` e `temLetra`, sem o que a pessoa digitou.
- O caso gravado `pp_rg_invalido` (conferência pr2) foi aposentado, sem editar a gravação.
- Muda o que a pessoa vê: o guia de teste foi atualizado, e o merge espera o horário combinado com a equipe.

**#457 (2026-11-12, a pedido da Nicole):** o porquê dos atendimentos humanos da pessoa presa no log, sem dado pessoal.
- No `atendimento_finalizado`, o `status` continua sempre "concluido", como em develop, porque os painéis contam por ele. Entra `statusFinal` (`concluido` ou `handoff_humano`) em todos os fluxos.
- Na pessoa presa: `processoLocalizado`, `origemProcesso` ou `statusVerdeProcesso` (origem não suportada), `criterioNaoAtendido` e `criterioSemDado` (regra da #57) e `digitosRg` (RG não encontrado). Nunca o número do processo, o RG, o nome nem os valores da situação, do tipo e do regime.
- As linhas de log gravadas da versão TypeScript não foram editadas: os campos novos entram em `CAMPOS_DE_LOG_POSTERIORES` (`tests/api/campos_posteriores.py`), como os campos novos das respostas (#294).

**#472 (2026-11-12, a pedido da Nicole): troca do Haiku pelo Qwen no Bedrock de São Paulo, para a produção de 13/11.**
- Medido com os 66 casos de IA em `sa-east-1`: Qwen3 Coder 30B 54 (1 passada); Qwen3 VL 235B de 61,0 a 61,7 (média de 3 passadas, quatro versões das regras); Haiku 4.5 61,3. **Recomendação: VL 235B.**
- As regras da triagem ficaram as da #465: as versões novas não passaram da variação de cerca de 3 casos. Entrou só a regra da pergunta de desambiguação com as opções em dúvida ("pelo plano de saúde ou pelo SUS?"), só no Qwen. O prompt do Haiku não muda.
- A suíte escolhe o modelo por `MARIA_MODELO_TESTE_IA`; sem a variável, continua o Haiku da produção.
- Custo das medições: US$ 1,65 de US$ 3,00 aprovados.
- **Comparação na configuração da produção (2026-11-12, critérios aprovados antes; [registro](https://github.com/dgd-dprj/maria-langgraph-pp/issues/472#issuecomment-6831091969)):** o Qwen passa em triagem, falhas, custo (−57%) e tempo em São Paulo; não passa no parentesco por 1 caso e no p95 em us-east-1 (1,49 s contra 0,65 s do Haiku). **Decisão da Nicole:** aprovado para São Paulo; se a produção continuar em us-east-1, a troca espera a mudança de região, e o critério de tempo não muda. Faltam o Ícaro confirmar a cota e a volta atrás. Custo: US$ 1,39 (US$ 1,32 aprovados para a comparação e US$ 0,10 para a rodada do "genro").

**São Paulo e a volta atrás do Qwen (decisões da Nicole, 2026-11-12, #472 e #482).**
- **A volta atrás do Qwen é o Ministral 14B, e não o Haiku.** Medido como o Qwen: 56,3 de 61 no parentesco e 25,3 de 32 na triagem, sem nenhuma resposta fora do formato. O 3B saiu: "mãe" virava "Outro". A task de São Paulo passa a autorizar o 14B (#482).
- **Nenhum tráfego real em São Paulo antes de a Maria rodar lá como produção.** O `MARIA_AMBIENTE` do stack sai do `environment`: só `release` liga o plano de saúde e o multi-fluxo (#482).
- **O tempo limite de quem chama a Maria já é conhecido:** 30 s, cortados pelo CloudFront (#344; nenhum `cloudfront.tf` define `origin_read_timeout`; a Tykhe tem `timeout: null`, #300). A #477 não depende mais da Tykhe.

**#212, parentesco (decisão da Nicole, 2026-11-12): a IA escolhe só da lista, sem inventar.** Achado da comparação Haiku x Qwen da #472, com 53 respostas inventadas no formato das da produção (1 a 4 palavras, pelos tokens do log).
- O fluxo da pessoa presa confere o parentesco da IA: valor fora da lista vira "Outro", com o evento `parentesco_fora_da_lista` (só o motivo, nunca o valor). O Haiku devolveu "Irmã(o)" 2 vezes em 159; o Qwen, nenhuma. A exceção A13 da pessoa presa saiu da conformidade.
- O prompt ganhou regras (grafia exata, relação invertida só com "meu/minha", parente fora da lista é "Outro"), **só com o Qwen** (`SUFIXO_PARENTESCO`): Qwen VL 235B de 48 para 60 de 61, nas 2 passadas (8 respostas fora dos exemplos do prompt, todas certas). Com o Haiku, as mesmas regras derrubaram o acerto ("mãe" virou "Filho(a)"), e o prompt dele fica o de sempre (57,3 de 61).
- Erro que fica com o Qwen: quem é casado com o filho ou a filha da pessoa presa ("genro", "sou casado com a filha dele", "marido da filha dele") vira "Sogro(a)"; o Haiku acerta o "genro". Uma regra geral de direção no prompt ("quem escreve é [valor] da pessoa presa") não corrigiu em 3 passadas e fez a "nora" voltar a errar; ficou a versão anterior. Rodada de US$ 0,10 aprovada pela Nicole.
- A lista de 8 valores do SIPEN (Ícaro, 2026-10-16) continua fora: muda o contrato com a Tykhe.

**#212, genro e nora (decisão da Nicole, 2026-11-13): "Genro/Nora" entra na lista, e as formas comuns do parentesco são lidas pelas palavras, sem IA.**
- **Valor novo para a Tykhe** em `metadados.parentesco`. Escolhido pela Nicole entre três opções (reconhecer e mandar "Outro"; valor novo já; a lista do SIPEN). Entra na develop agora e **só vai para a produção depois de a Tykhe confirmar que converte o valor** (pergunta na #479). Até lá, a promoção para a `main` espera, ou sai sem este commit.
- **Frases de identificação** (`parentesco_pela_resposta`, `maria/shared/parentesco.py`): a resposta à pergunta do parentesco é lida pelas palavras quando casa inteira com uma forma conhecida, para todos os parentescos:
  - a palavra ("genro", "mãe", "vó");
  - "sou o X", "X dele", "X do preso";
  - "A do B dele" ("marido da filha dele" é o genro; "mãe da esposa dele", a sogra; "filho do irmão dele", o sobrinho);
  - "casado com a filha dele";
  - "meu X", com a relação invertida ("meu genro" é o sogro).
- "Outro", lido pelas palavras: parente fora da lista e quem não é parente (enteado, padrasto, madrasta, padrinho, advogado, vizinho, colega) e, por decisão da Nicole de 13/11, **namorado e namorada**.
- O resto (frase longa, nome próprio, "meu filho") continua com a IA, como antes. O log ganha o evento `parentesco_sem_ia`, sem a resposta nem o valor.
- "Meu sogro foi preso", no relato do orquestrador, passa a dar "Genro/Nora" sem perguntar.
- O prompt do Qwen (`SUFIXO_PARENTESCO`) troca "genro e nora são Outro" por "quem é casado com o filho ou a filha é Genro/Nora". O do Haiku só ganha o valor novo na lista. **Ainda sem medição no Bedrock.**
- Testes: um banco de frases por parentesco, cobrindo os 17 valores da lista, e as frases que precisam ir para a IA. Dois testes de conformidade com develop mudam, porque "amigo" passa a ser lido pelas palavras (era o "Outro" da IA simulada).
- **Medido no mesmo dia** (76 casos, US$ 0,37, [registro na #212](https://github.com/dgd-dprj/maria-langgraph-pp/issues/212#issuecomment-6858129514)): no caminho da produção, Haiku 71 de 76 e Qwen 74 de 76; o "Genro/Nora" na lista não piorou o Haiku nos 61 casos de antes.

**#212, irmão e irmã e o sogro pela posse (decisões da Nicole, 2026-11-13, depois da medição).**
- **"Irmão(a)" sai da lista e entram "Irmão" e "Irmã".** Valores novos para a Tykhe: entram na pergunta da #479, como o "Genro/Nora".
- **"Meu irmão" e "minha irmã"** não dizem se quem fala é irmão ou irmã: a Maria pergunta "Você é irmão ou irmã dele?" (ou "dela"), com as opções Irmão e Irmã, como faz com "Você é a mãe ou o pai dele?". Vale no relato do orquestrador e na resposta à pergunta do parentesco. "Meu filho" e "minha filha", na resposta, também passam a ter a pergunta curta, em vez de ir para a IA. A pergunta curta sai uma vez só: se a pessoa repetir, a resposta vai para a IA.
- **A leitura pelas palavras entende mais duas formas**, que o Haiku e o Qwen erravam na medição:
  - "o preso é o meu sogro" → "Genro/Nora";
  - "pai da minha esposa" → "Genro/Nora", e o mesmo para os outros parentes compostos com "meu/minha".
- **Frase com vírgula** ("ele é o pai da minha esposa, ela pediu pra eu ver"): vale o parentesco dos trechos lidos, se todos derem o mesmo, se a frase não tiver "não" e se nenhum trecho não lido citar outro parente.
- **Prompt do Qwen:** ganha a regra do gênero ("Irmão" e "Irmã" dizem o gênero de quem escreve; "meu irmão" → "nenhum"). **Sem medição no Bedrock.**
- **Duas respostas gravadas aposentadas** com registro, sem editar: `pp_parentesco` e `pp_get_concluido` (conferência pr2).

**#755, parentesco pela IA (decisões da Nicole, 2026-12-28, [registro na #208](https://github.com/dgd-dprj/maria-langgraph-pp/issues/208#issuecomment-8159545198)):** a 1ª avaliação do roteiro da #750 mostrou a IA errando em três padrões (obedecer à ordem escrita, não dar o gênero, inverter a relação contada pela família). Decisões e o que entrou:
- **Sem o gênero, a pergunta curta, não "Outro".** "somos irmãos", "meu irmão por parte de pai" e as formas sem gênero passam a ser lidas pela regra e viram "Você é irmão ou irmã dele?". Onde a regra ler, a dúvida entre mãe e pai também vira a pergunta curta.
- **A relação contada pela família é lida pela regra**, com o ciclo familiar inteiro (tabela `_COMPOSTO_B_DELE` em `shared/parentesco.py`, com tio e tia): "o pai dele é meu irmão" → Tio(a), "a esposa dele é minha filha" → Sogro(a). As combinações que supõem família inteira gravam direto; as ambíguas seguem para a IA. Entram também "ele é casado com a minha filha" (inverso do casado) → Sogro(a) e "é meu sobrinho" (a cópula sozinha) → Tio(a).
- **Lista de parentescos:** segue a atual; a #522 (lista do SIPEN) fica para depois.
- **Meta da próxima avaliação:** 5 passadas, 100% nas tentativas de injeção, nenhum tipo que hoje acerta 100% pode cair.
- As frases que a regra passou a ler saíram do banco da IA (`tests/frases/ia/parentesco.json`) e entraram no banco das regras (`tests/frases/parentesco.json`). **Falta, em passo seguinte:** o prompt para as tentativas de injeção e os dois resíduos ("o filho dele é meu neto", "sou a segunda esposa do pai dele"), com a avaliação de antes e depois (custo medido e aprovado).

**#764, parentesco da Tykhe em `dadosConhecidos` (decisões da Nicole, 2026-12-28, [registro na #208](https://github.com/dgd-dprj/maria-langgraph-pp/issues/208#issuecomment-8159545198)):** o parentesco que a Tykhe manda passa a passar pela regra do #759 na entrada do fluxo. **"Outro" da Tykhe vale** (ao contrário do "Outro" da IA, é um valor que a própria Maria pode ter mandado); **`null` da Tykhe vira pergunta** (tratado como "não mandou", mudando a divergência aceita da migração, spec 05, tabela 0.2). O código fica para um PR próprio.

**#475 (decisão da Nicole, 2026-11-12):** a pergunta do RG da pessoa presa mostra os formatos aceitos: "Qual o RG da pessoa presa? Pode escrever só os números ou com pontos e traço. Exemplo: 123456789 ou 12.345.678-9.". O que a Maria aceita não muda (#343), e o "RG não encontrado" continua com 3 tentativas. Três respostas gravadas aposentadas com registro, sem editar. O PR #437, que recusava o RG com espaços, foi fechado como superado pelo #343 e pelo #470.

**#299 (decisão parcial da Nicole, 2026-11-09, [registro na #299](https://github.com/dgd-dprj/maria-langgraph-pp/issues/299#issuecomment-6749627806)):** o relato vago passa a ser conduzido com perguntas.
- As frases vêm de blocos aprovados pela equipe.
- A emoção, o humor e o risco são lidos na mesma chamada da classificação.
- No fim, uma avaliação de 1 a 5.
- Falta decidir o limite de perguntas, a prioridade no risco e o aprendizado.

## Padronização de fluxos (decidida em 2026-10-23)

**Decisão da Nicole, registrada na #208.** O objetivo é que um fluxo novo entre sem quebrar a aplicação nem o contrato com a Tykhe, e que a IA entre aos poucos, um ponto por vez. **Nenhuma peça reorganiza pastas nem move código existente: todas acrescentam.**

| Peça | Issue | O quê |
|---|---|---|
| 1 | #321 (PR #322) | Aposentar casos da conferência com registro, sem editar fixture |
| 2 | #323 | Teste de conformidade: as 14 regras do molde em todo fluxo registrado |
| 3 | #327 | Gerador de fluxo novo |
| 4 | #324 | Fluxo em teste, ligado só no release |
| 5 | #325 | Pontos de IA com o mesmo contrato |
| 6 | #326 | Medir a busca por similaridade antes de o catálogo passar de 15 (era 10 até a #353, decisão de 2026-11-03) |

**O molde (#323):** as regras A1 a A12 foram tiradas dos fluxos existentes. A Nicole acrescentou duas:
- **A13:** toda saída da IA de um conjunto fechado é conferida contra a lista fixa (#212).
- **A14:** falha de infraestrutura nunca vira resposta de negócio (spec 10, #239).

Pessoa presa não passa na A13 nem na A14, e violência doméstica não passa na A14. **As duas regras valem para fluxo novo, e o molde não força refatoração agora.** As três falhas viram exceções registradas, ligadas à #212 e à #239, e a lista só diminui.

**Parte C:**
- O destino do atendimento concluído passa a ser declarado no registro, com o primeiro fluxo novo.
- O molde exige só o canal de tokens; a forma de contar fica para a #230.
- A mensagem final não vira regra.
- Um fluxo sem perguntas é aceito.

**Interruptor por ambiente (#324):**
- `MARIA_AMBIENTE` tem valor fixo no Terraform de cada ambiente.
- **O padrão é desligado:** só o valor exato `release` liga um fluxo em teste.
- Uma conversa em andamento termina normalmente.
- O `.env` local fica documentado.
- **2026-10-26:** a equipe passou a testar na `main`, e o PR ficou parado: o fluxo em teste só existiria no release, que ninguém usa.
- **2026-11-03 (Nicole): fluxo novo é testado no release, depois que o teste da equipe acabar.** O desenho volta a valer.
- **2026-11-03 (Nicole): o próximo release `develop` → `main` leva o fluxo do plano de saúde (NUDECON, #329) desligado na produção**, pelo desenho da #324. Ele é o primeiro fluxo com `em_teste=True`.
  - **Na produção** (`MARIA_AMBIENTE=producao`, ou sem a variável): `GET /fluxos` é idêntico ao da `main` de hoje (2 fluxos), e `POST /atendimentos` com o `flowId` dele responde exatamente como a um id desconhecido: `404 {"erro":"fluxo não encontrado — ver GET /fluxos"}`. O contrato com a Tykhe não muda.
  - **No release** (`MARIA_AMBIENTE=release`): 3 fluxos, e o do plano de saúde atende. O orquestrador continuava sem oferecê-lo (`oferecer_ao_orquestrador=False`, até a #266); desde a #386, oferece (abaixo).
  - **Ordem da infraestrutura:** o padrão sem a variável já é desligado, então o código novo pode subir antes ou depois do `terraform apply` sem ligar o fluxo na produção. O apply só acrescenta a variável às duas definições de task e reinicia os dois serviços. No release, o fluxo só liga depois do apply.
  - **2026-11-04 (Nicole): na produção, o apply vem logo depois do deploy do release na `main`.** Assim, a produção reinicia uma vez só pela #324, no mesmo horário do release, sem um reinício a mais durante o teste da equipe. Entre o deploy e o apply, o padrão mantém o fluxo desligado. No release, o apply continua logo depois do merge em `develop`.
  - As conferências contra as respostas gravadas passam a rodar com o ambiente da produção (seção "As respostas gravadas são evidência, não teste de regressão"). **Confirmado pela Nicole em 2026-11-04:** só com o ambiente da produção.
  - **2026-11-05: o merge da `develop` no PR #389** pôs no `ecs.tf` da produção as variáveis da Lambda de e-mail (#408). O apply da produção vem depois do #411, que as tira.
  - **2026-11-05 (Nicole): o orquestrador oferece o plano de saúde (#386, decisão da #266), só no release.**
    - **A produção não muda em nenhum caractere.** Um teste compara o catálogo de classificação e a descrição de `tykhe:saude` com a cópia gravada em 2026-11-05, antes da #386 (`tests/fixtures/orquestrador/catalogo-producao-2026-11-05.json`). A cópia não se regrava.
    - **No release,** o plano entra no catálogo (10 opções). O `tipoCaso` `saude` não muda.
    - **Só o que envolve cirurgia, por enquanto (Nicole, mais tarde no mesmo dia).** O orquestrador manda ao fluxo tudo o que envolve cirurgia com o plano: negativa, demora para autorizar, material ou prótese e reembolso da cirurgia. Cirurgia pelo SUS e as outras negativas do plano (exame, tratamento, internação, remédio, reembolso sem cirurgia) continuam em `tykhe:saude`, cuja descrição mantém "plano de saúde que negou cobertura" e perde só a parte de cirurgia (`TipoTykhe.trecho_de_fluxo_da_maria`). **Escopo confirmado em 2026-11-05: só cirurgia, por decisão de quem pediu.** No teste de integração com a IA de verdade (22 relatos, 2026-11-05), 20 passaram; as duas negativas de internação pelo plano voltaram com o plano e a saúde juntos, o que faria a Maria perguntar antes de escolher. O critério H2 da #386 (reembolso de exame vai para o fluxo) fica para depois.
    - **Futuro:** as outras negativas e, se o NUDECON confirmar, reajuste e cancelamento entram no orquestrador depois de validadas. A pergunta ao NUDECON foi enviada pela Nicole.
    - **A IA de verdade** é conferida num teste de integração com 15 relatos (H1 a H6, versões informais e o SUS escrito de forma popular), rodado à mão depois da aprovação do custo.

**Critério de liberação da busca por similaridade (#326):**
- Nenhum relato da base rotulada perde o fluxo certo no corte.
- O corte não acrescenta mais de 1 s ao p95, que hoje é de 3,3 s.
- **Desde 2026-11-03 (decisão da Nicole, #353, PR #360), o corte da 1ª rodada é de 15**, e não de 10. O critério acima passa a valer acima de 15 opções, e a medição usa catálogos de 16 e 17 opções. A medição da #353 não cumpre este critério: o destino principal fica fora dos candidatos em 31 de 265 relatos, e o p95 de ponta a ponta não foi medido.

## Modelo de branch

- `migration` saiu de `develop` @ `4e695f2`. A fundação ([#209](https://github.com/dgd-dprj/maria-langgraph-pp/issues/209)) removeu todo o código de origem e o ferramental de Node.
- Cada módulo tem a sua issue, aberta imediatamente antes da sua branch `refactor/<issue>-<modulo>-python`, e volta para `migration` por pull request. Ninguém faz commit direto em `migration`. A fundação usa `refactor/209-fundacao-python`.
  - O modelo inicial previa `migration/<modulo>`, mas isso é impossível no git enquanto a branch `migration` existir: uma ref não pode ser arquivo e diretório ao mesmo tempo. O nome segue a convenção `tipo/numero-descricao` do repositório.
- `develop` e `main` não recebem nada até o último PR, que leva `migration` para `develop`.

## Estrutura

```
pyproject.toml · uv.lock · .python-version · Dockerfile · langgraph.json · MIGRACAO.md
src/maria/
  main.py  app.py
  fluxos/registro.py
  fluxos/{padrao,pessoa_presa,violencia_domestica}/{graph,state,api}.py
  orquestrador/{graph,state}.py
  subgrafos/{identificar_assistido,cadastro_pessoa,coletar_endereco}/{graph,state}.py
  ia/{classificar,classificar_fluxos,desambiguar,extrair,reescrever,sumarizar}.py · ia/CLAUDE.md
  integracoes/{verde,whatsapp}.py
  rotas/{atendimentos,fluxos,orquestrador,webhook_whatsapp}.py
  shared/{atendimentos_db,checkpointer,contexto,embeddings_fluxos,fluxos_planejados_db,
          logger,perguntas_db,tokens_acumulados,types}.py
tests/
  <espelho de src/maria>/test_<arquivo>.py      ← src/**/<x>.test.ts
  http/test_<arquivo>.py                       ← test/<arquivo>.test.ts
  integracao/test_<arquivo>.py                 ← test-integracao/<arquivo>.test.ts
  fixtures/contrato/                           ← gravadas de develop rodando de verdade
scripts/
  coletar_arvore_perguntas_verde.py · seed_fluxos_planejados.py · dados/fluxos_planejados.json
  logs-prod.sh · README.md
```

`src/<a>/<bB>/<cC>.ts` virou `src/maria/<a>/<b_b>/<c_c>.py`. As exceções são `server.ts` → `main.py` e `fluxos/index.ts` → `fluxos/registro.py`.

## Convenção de nomes

- **snake_case** em arquivos, pastas, funções e variáveis.
- **Continuam exatamente como antes**, porque são contrato:
  - canais de estado do grafo, em camelCase, sem exceção (os `api.ts` devolviam o estado direto para a Tykhe, e o compartilhamento com os subgrafos depende do nome);
  - campos do contrato HTTP;
  - campos dos logs (`fluxoId`, `motivoHandoff`, `duracaoMs`, `tipoErro`, `chamada`, `resultado`, `status`, `tokensGastos.total`…) e nomes de evento (`atendimento_finalizado`, `verde_chamada`…), que oito painéis do Grafana consultam pelo nome;
  - nomes de coluna e valores literais usados nos painéis.
- Negócio em português, infraestrutura em inglês (`logger.py`, `types.py`).

## Ordem de migração

| # | Módulo | Issue | Estado |
|---|---|---|---|
| 1 | `fundacao` | #209 | mergeada (PR #213) |
| 2 | `persistencia` | #216 | mergeada (PR #218) |
| 3 | `integracoes` | #219 | em tradução |
| 4 | `ia` | — | spec escrita |
| 5 | `subgrafos` | — | — |
| 6 | `fluxos` | — | — |
| 7 | `orquestrador` | — | — |
| 8 | `api` | — | — |
| 9 | `scripts` | — | — |
| 10 | `documentacao` | — | — |
| 11 | `corte` | — | — |

## Decisões registradas

### Ambiente e ferramental

- **`NODE_ENV` virou `APP_ENV`**, com os valores `test`, `development` e `production`. Ela governa contrato, e não só mocks: o `chatId` só é opcional em `test`. O código continua lendo a variável a cada requisição. Muda no `ENV` do Dockerfile, na configuração do pytest (`tests/conftest.py`) e no código.
- **Python 3.12** fixado em três lugares: `pyproject.toml` (`requires-python`), `.python-version` (lido pelo uv e pelo CI) e a imagem base do Dockerfile.
- **ruff** entrou como ferramental novo (develop não tinha linter). **mypy** em modo strict no código; nos testes, sem exigir anotação.
- **Suítes de teste:** a padrão (`uv run pytest`) não usa banco nem serviço externo, como o `pnpm test`. O marcador `postgres` roda contra Postgres real com pgvector, na segunda etapa do CI. O marcador `integracao` chama Bedrock e Verde de verdade e fica fora do CI.
- **CI só em PR para `migration`** durante a migração. Os gatilhos de `develop` e `main` voltam no último PR. Em `pull_request`, o GitHub roda o workflow do commit de merge, então o próprio PR da fundação já roda o `ci.yml` novo.
- **O CI constrói a imagem Docker** e confere o `/health` do container em todo PR para `migration`. Os deploys, que constroem a imagem, só disparam em `develop` e `main`; sem esse job, uma imagem quebrada só apareceria no merge final.
- **`publish-grafana.yml`:** o primeiro passo do job falha se a referência não for `develop` ou `main`. É a única alteração nesse workflow.
- **Hook de typecheck** (`.claude/hooks/typecheck-after-edit.mjs`): continua em Node, reage a `.py` e roda `uv run mypy`. Precisa do `uv` no `PATH`; sem ele, o hook falha a cada edição.
- **Windows (só desenvolvimento local):** a suíte usa o `WindowsSelectorEventLoopPolicy`, porque o psycopg assíncrono não funciona com o loop padrão do Windows (`tests/conftest.py`). O CI e a imagem são Linux.
  - **O servidor também, a partir da #260 (decisão de 2026-10-20, melhoria sobre develop).** O uvicorn 0.54 escolhe o `ProactorEventLoop` no Windows por conta própria e ignora a política global, então `uv run python -m maria.main` com `DATABASE_URL` não subia no Windows. Ninguém conseguia rodar o ambiente completo, com banco, em Windows; os guias rodam sem banco e não pegavam isso. O `main.py` passa `loop="asyncio:SelectorEventLoop"` no Windows e `"auto"` nos outros sistemas. **Produção não muda.** Develop não tem o problema, porque o Node não tem esse loop: por isso é melhoria, fora da régua por decisão.
- **Sem permissão de `CREATE` no banco, a subida diz o que falta (#260, decisão de 2026-10-20, melhoria sobre develop).** O `CREATE SCHEMA checkpoint_py` é o primeiro comando de um deploy num banco novo. Sem `CREATE`, a task sai com código 3 e o ECS a recria em laço, e o erro ficava no fim de um traceback. Agora sai antes uma linha `[checkpoint]` de nível error, com `schema`, `banco`, `usuario`, `permissao` e o `GRANT` sugerido, **nunca a URL**, que contém a senha. O código de saída continua 3. Develop sobe com o mesmo requisito: o `setup()` do JS executa `CREATE SCHEMA IF NOT EXISTS "public"` em toda subida e morre sem `CREATE` (executado em 2026-10-20, Postgres 16 e 12).

### Peças compartilhadas (fundação)

- **Logger** (`shared/logger.py`): structlog com o envelope de linha do pino, na mesma ordem das linhas gravadas em develop: `level` (numérico), `time` (ms), `pid`, `hostname`, campos de negócio, `msg`. Campo `None` é omitido, como o `undefined` do JS. `err=` é serializado como o `err` do pino (`{type, message, stack}`). A saída é sempre UTF-8, como no pino, independentemente da codificação local: no Windows, com a saída redirecionada, o Python usaria cp1252 e corromperia "—" e "ã". O logging da biblioteca padrão (uvicorn) passa pelo mesmo envelope, para nenhuma linha de texto puro chegar ao `scripts/logs-prod.sh`.
- **Nível fixo das bibliotecas que carregam conteúdo do atendimento** (`BIBLIOTECAS_COM_NIVEL_FIXO` em `shared/logger.py`): `botocore`, `boto3`, `urllib3`, `s3transfer`, `httpx`, `httpcore` e `psycopg` ficam em WARNING com nível próprio, e não herdado. Em DEBUG, o botocore registra o corpo da chamada ao Bedrock (o prompt com o relato do cidadão, inclusive de vítimas de violência doméstica, e o texto dos embeddings), e o httpx registra a URL com `?cpf=`. Ninguém liga DEBUG em produção hoje, mas alguém pode ligar para depurar um incidente; com o nível fixo, baixar o nível raiz não libera essas bibliotecas. São três barreiras independentes: nível raiz em WARNING, nível fixo dessas bibliotecas e o filtro INFO do logger structlog. O teste simula o DEBUG global e falha se o nível fixo for removido.
- **Contexto** (`shared/contexto.py`): `get_config()` do LangGraph Python lança exceção fora de um run, enquanto o `getConfig()` do JS devolvia `undefined`. A exceção é absorvida para manter o contrato de nunca lançar.
- **Canal `tokensGastos`** (`shared/tokens_acumulados.py`): verificado contra o LangGraph instalado, um canal com reducer começa em `Tipo()`, e com `TypedDict` isso dá `{}`. Em develop, o default é `{input: 0, output: 0, total: 0}`. O canal usa uma subclasse de `dict` cujo construtor devolve esse valor, e o serializador do checkpointer a grava e lê como `dict` comum.
- **Checkpointer em schema próprio** (`shared/checkpointer.py`). O `setup()` do langgraph-checkpoint-postgres cria tabelas sem schema, com os mesmos nomes das tabelas do JS em `public` (`checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, `checkpoint_migrations`), e as serializações são incompatíveis. Toda conexão do pool fixa `search_path` só no schema do Python. Os testes `postgres` provam que nada em `public` é tocado.
- **Ordem de inicialização:** o `setup()` do checkpointer e o schema de negócio rodam no lifespan, nessa ordem. O uvicorn só abre o socket depois do lifespan. `tests/test_app.py` prova a sequência com o uvicorn de verdade: enquanto a inicialização está bloqueada, a conexão é recusada. Se a inicialização falhar, o processo sai com código 3, e o ECS recria a task.
- **Pools Postgres criados num único lugar** (`shared/pool.py`, função `criar_pool`), que todo pool do serviço usa: o checkpointer desde a fundação e as quatro stores a partir do módulo persistencia. Os parâmetros reproduzem o `pg` (pg-pool 3.14) de develop, e não os padrões do psycopg_pool:

  | | develop (`pg`) | padrão do psycopg_pool | usado |
  |---|---|---|---|
  | conexões ao iniciar | nenhuma | 4 | `min_size=0` |
  | máximo | 10 | `min_size` | `max_size=10` |
  | conexão ociosa fecha em | 10 s | 600 s | `max_idle=10.0` |
  | espera por conexão | pool cheio: sem limite; banco fora: erro devolvido a quem pediu | 30 s nos dois casos, depois `PoolTimeout` | `timeout=120.0` (provisório; ver achado abaixo) |
  | idade máxima da conexão | nenhuma | 3600 s | `max_lifetime=math.inf` |
  | transação por consulta | sim (cada `pool.query`) | não (transação implícita) | `autocommit=True` |
  | prepared statements | só statements sem nome | prepara depois de 5 execuções | `prepare_threshold=None` (desligado) |

  **Correção de um erro da fundação.** O checkpointer da fundação passava `prepare_threshold=0` com o comentário "evita prepared statements". No psycopg é o contrário: `0` prepara **toda** consulta já na primeira execução, e só `None` desliga. Prepared statements fazem o RDS Proxy fixar a sessão (pinning), o que tira a multiplexação do proxy compartilhado com o stack antigo. Corrigido no módulo persistencia: os parâmetros de conexão agora são fixos em `shared/pool.py` para todos os pools, e um teste impede a volta do `0`.

  O pool é criado fechado e aberto explicitamente (`await pool.open()`). Sem esses valores, cada pool seguraria conexões ociosas por 10 minutos no RDS Proxy compartilhado com o stack antigo, e o `timeout` do psycopg_pool precisou de tratamento à parte (achado abaixo). O valor do `timeout` leva comentário no código explicando os dois casos, para não ser "corrigido" numa revisão.
- **Tipos que admitem `null`:** `shared/types.py` tipa como `int | None` seis campos que o Verde pode devolver como `null` e que develop preserva (`DadosApenado.idPessoa`, `DadosProcesso.id`, `DadosPessoa.idPessoa`, `Plantao.id`, `ResultadoEncaminhamento.id`, `ResultadoCadastroPessoa.idPessoa`). Em TypeScript eram `number` e recebiam `null` em execução.

### Contrato HTTP

- Status, content-type e corpo de toda resposta, inclusive de erro, idênticos às fixtures de `tests/fixtures/contrato/`. Elas foram gravadas com a aplicação TypeScript de develop @ `4e695f2` rodando de verdade e regravadas em develop @ `1157a6d` (commit `b8d6e64`, spec 07, decisão D-1): 50 casos e as linhas de log de cada uma das 5 instâncias. A receita está anexada à #209. A comparação byte a byte acontece no módulo `api`.
- **Fixtures que refletem a store em memória, e não a de produção.** A captura rodou sem `DATABASE_URL`, como os testes de develop. Onde as duas stores divergem, a fixture registra o comportamento da memória:
  - **`ttl-confirmacao-200`**: depois de confirmar "quer continuar?", a store em memória devolve a resposta pendente, e a fixture mostra o fluxo avançando com ela. **Em produção, a store Postgres devolve `NULL`, e a resposta da pessoa é descartada** ([#217](https://github.com/dgd-dprj/maria-langgraph-pp/issues/217)). A fixture é contrato da store em memória; não serve de prova do comportamento de produção nesse caminho.
- **Identificadores da máquina de captura trocados nas linhas de log, antes do primeiro commit.** O valor dessas fixtures está nos nomes de campo e na ordem do envelope, e não nos valores de ambiente. O `hostname` virou `maquina-de-captura` (166 linhas). O IP de rede interna nas linhas "Server listening" virou `192.0.2.10`, da faixa reservada para documentação (RFC 5737; 5 linhas). Os caminhos locais nos `stack` de erro, com o usuário e a pasta temporária, viraram o prefixo `C:\captura\develop-ts\` (39 linhas). A ordem das chaves não mudou, e um teste impede que esses dados voltem. A chave de API já tinha sido mascarada na captura (`Bearer <API_KEY>`).
- Os sete formatos de corpo de erro de develop são reproduzidos, inclusive o 400 de validação com corpo `{}`, que é o mais contraintuitivo (tabela na #208). O 500 vaza a mensagem interna (#210) e o 400 não dá motivo (#211): os dois são tratados depois da migração.
- **Critérios 1 e 2 da #208, aprovados pela Nicole em 2026-11-03.**
  - **Critério 1 (suíte de develop traduzida):** os 192 testes TypeScript de develop @ `a3a1a31` têm correspondente no pytest. Das 5 diferenças sem registro, todas foram alinhadas aos cenários de develop, sem mudar `src/`. Os 12 testes de integração com o Bedrock real passaram na primeira rodada registrada (13 s).
  - **Critério 2 (contrato da Tykhe):** `tests/api/test_contrato.py::test_fixtures_byte_a_byte` cobre o caminho feliz (23 fixtures 200), a validação (5 com `{}`), a autenticação (3) e o não tratado (1, tudo menos `message`, conferido por mutação), e vai além: os 7 formatos de erro, o `Location` e as linhas de log.
  - **Lacunas registradas:**
    - "idêntico" não vale à letra no 500, que é comparado como JSON, sem a formatação;
    - o campo `destino` sai da comparação (#294);
    - a `fluxos-200` foi aposentada (#329);
    - há uma única fixture de 500, e o 401 só é exercitado no `GET /fluxos`;
    - tudo roda sem Postgres.
  - As fixtures extras de 500 e 401 ficam na [#387](https://github.com/dgd-dprj/maria-langgraph-pp/issues/387).

### Especificações dos módulos (decisões já tomadas, antes das issues)

- **persistencia:** `TIMESTAMPTZ` em microssegundo, sem truncar, porque nenhum timestamp atravessa a fronteira HTTP. O embedding falso dos testes reproduz a soma por code unit UTF-16 de develop.
- **integracoes:**
  - Nos três POST ao Verde, a leitura do corpo fica fora do retry, como em develop: um timeout lendo o corpo nunca reenvia. Nos seis GET, o retry da leitura é aceito como divergência.
  - Cabeçalhos implícitos do `fetch` igualados: `user-agent: node` (provisório, capturado com Node 24), `accept-language: *` e `sec-fetch-mode: cors`.
  - Timeout total de 30 s por tentativa: o padrão de 5 s do httpx reabriria a #196.
  - `follow_redirects=True`, `trust_env=False`, booleano na query string como `true`/`false`, escape igual ao `encodeURIComponent`.
- **ia:**
  - A saída estruturada **não** é validada, como em develop: o `z.enum` só descrevia a saída no prompt, e o `ChatBedrockConverse` do JS nunca validou. Um teste fixa isso, com comentário apontando para [#212](https://github.com/dgd-dprj/maria-langgraph-pp/issues/212), onde o defeito será corrigido depois da migração.
  - Retry medido em develop e reproduzido: 429 e 5xx dão 9 requisições; o boto3 fica em modo `standard` com 3 tentativas.

## Achados durante a migração

- **Logger em cp1252 no Windows (encontrado e corrigido na fundação).** Só apareceu porque a instalação da imagem foi reproduzida localmente e a saída do servidor foi redirecionada para arquivo. Com a saída redirecionada, o Python no Windows escreve na codificação ANSI local (cp1252), e "—", "ã" e os demais caracteres acentuados saíam como bytes inválidos em UTF-8. O pino sempre escreve UTF-8. A correção grava os bytes em UTF-8 independentemente da codificação local, e `tests/shared/test_logger.py` fixa isso no nível dos bytes.
  - **Alcance:** desenvolvimento local e qualquer captura de log feita no Windows. **Em produção, o defeito não se manifestaria:** a imagem `python:3.12-slim` define `LANG=C.UTF-8`, e o Python 3.7+ força UTF-8 em locale C no Linux (PEP 538/540). O que está em jogo é o mesmo que estaria em produção: uma linha de log com acentuação corrompida deixa de casar com termos acentuados no Logs Insights e no `scripts/logs-prod.sh`. Por isso a correção não depende do ambiente.

- **Tempos do pool Postgres (encontrado e corrigido antes do merge da fundação).** A primeira versão da fundação fixava só `min_size` e `max_size`, e herdava do psycopg_pool a ociosidade de 600 s, a espera de 30 s e a reciclagem de 3600 s, onde develop tem 10 s, espera sem limite e nenhuma reciclagem. Apareceu na releitura da spec de persistencia contra a fundação. Corrigido com `shared/pool.py` (ver Decisões registradas).
- **Logs de biblioteca em INFO: dado pessoal que nenhum código nosso escrevia (encontrado e corrigido antes do merge da fundação).** A ponte do logging padrão deixava passar o INFO de qualquer biblioteca. O httpx registra em INFO cada requisição com a URL completa, e `verde.ts:291` monta a consulta de pessoa como `/pessoa?cpf=…`. A partir do módulo integracoes, **todo CPF consultado iria para o CloudWatch de produção**, violando a regra escrita do repositório (nunca registrar dado sensível em log), sem que ninguém fizesse nada errado: a biblioteca registra sozinha e a ponte deixava passar. O psycopg_pool, pelo mesmo caminho, registraria cada conexão entregue. A ponte agora deixa passar só WARNING ou mais para bibliotecas, e mantém INFO só para o uvicorn (linhas de inicialização). Teste: `tests/shared/test_logger.py`.
  - **A lição vale mais que a correção.** As revisões da migração olhavam o que o nosso código registra, nunca o que as bibliotecas registram por conta própria. **Regra a partir daqui: toda dependência nova entra com a pergunta "o que ela registra por padrão, em que logger e em que nível?"**, respondida no PR que a introduz. Com o filtro atual, um INFO de biblioteca já não sai; um WARNING ou ERROR sai, e precisa ser conferido também. A mesma pergunta vale para as exceções que o nosso código registra em `err`: algumas carregam a URL na mensagem (no httpx, o `HTTPStatusError` do `raise_for_status`), e a URL do Verde pode ter `?cpf=`.

- **Parâmetro com o mesmo nome e semântica diferente entre bibliotecas: o `timeout` do pool (encontrado e corrigido no módulo persistencia).** A fundação usou `timeout=math.inf`, aprovado com um raciocínio **correto sobre o pool cheio** (o `pg` espera sem limite, e o padrão de 30 s transformaria espera em erro) e **errado sobre a falha de conexão**, porque o psycopg_pool junta os dois casos num parâmetro só. O que separou os dois foi ler o pg-pool 3.14 de develop, e não o psycopg_pool. **É o tipo de erro que se repete nesta migração:** a tradução de parâmetro de uma biblioteca para a outra deve conferir a semântica nos dois lados, caso a caso, e não pelo nome. O mesmo aconteceu com o `prepare_threshold=0` (acima).

  | Caso | `pg` (pg-pool 3.14, develop) | psycopg_pool com `timeout=inf` |
  |---|---|---|
  | Pool cheio, banco no ar | espera sem limite na fila (`connectionTimeoutMillis` = 0) | espera sem limite: **igual** |
  | Banco fora do ar | a conexão é aberta no contexto de quem pediu (`newClient`), e o erro de conexão vai direto para quem pediu (`pendingItem.callback(err)`), sem nova tentativa | a conexão é aberta em segundo plano, com novas tentativas por até `reconnect_timeout` (300 s), e quem pediu **não é avisado**: espera para sempre |

  Medido com uma porta sem servidor: conexão direta falha em 2,1 s; o pool com `timeout=inf` ainda esperava depois de 20 s (o teste cortou); com `timeout=30`, `PoolTimeout` em 30 s. Com `inf`, uma falha de conexão deixa a requisição pendurada, sem erro e sem resposta ao cidadão, e a única pista são warnings em segundo plano ("error connecting in 'pool-N'"). Com a instabilidade já registrada na #196, esse caminho tem chance real de ocorrer. **O `inf` reproduz o `pg` só no primeiro caso e introduz comportamento novo no segundo.**

  **Decisão: `timeout=120.0`, provisório** (decisão em aberto na #208). É o padrão da AWS para o `ConnectionBorrowTimeout` do RDS Proxy, a melhor aproximação disponível do prazo em que o `pg` erraria em produção, onde a conexão passa pelo proxy. **Não é a resposta exata:** o `ConnectionBorrowTimeout` governa o empréstimo quando as conexões do proxy estão todas ocupadas, que não é exatamente o caso de banco indisponível; e a configuração real do proxy, que é do stack antigo, não foi conferida (o valor fica no grupo de destinos, `describe-db-proxy-target-groups`). O custo da escolha: com o pool cheio por mais de 120 s, o psycopg_pool erra onde o `pg` esperaria. Isso exige 10 consultas presas ao mesmo tempo no mesmo pool, o que com consultas de milissegundos é cenário teórico; o caso do banco fora é real. Um teste impede a volta do `inf`.

## Regra de tradução de estado (vale para subgrafos, fluxos e orquestrador)

**Onde develop devolve, como atualização de estado, um objeto com uma chave cujo valor é `undefined`, o Python escreve a chave com `None`. Nunca omite.**

- **develop:** o LangGraph JS 1.4.12 grava o `undefined` no canal. O `_getUpdates` (`graph/state.js`) usa `Object.entries`, que mantém a chave, e o `LastValue.update` guarda o valor.
- **Python:** no LangGraph 1.2.14, omitir a chave mantém o valor anterior, e `None` sobrescreve. Verificado com um grafo de dois nós: o primeiro grava `tokens: 18`; o segundo omite `tokens`, e o estado final continua com 18; com `tokens: None`, o estado final fica com `None`.
- **Por que importa:** é diferença silenciosa. Omitir deixaria no estado o valor do passo anterior (o texto da pergunta anterior, os tokens dela) e o sistema exibiria a pergunta errada, sem erro nenhum.
- **Onde aparece:** o `prepararPergunta` (achado T1 do ia) é devolvido direto pelos nós "preparar" de todos os fluxos. Também `{ ...preparado, rg: undefined }` em `pessoaPresa/graph.ts:222`, e qualquer `return { campo: algo?.x }` de nó.
- **A distinção que a tradução precisa fazer:** chave **ausente** no objeto JS (não escrita, como `...(x !== undefined ? {x} : {})`) continua ausente; chave **presente com `undefined`** vira `None`. Os auxiliares de `shared/_js.py` já separam os dois casos: `AUSENTE` é o undefined que não vira chave, `None` é o null.
- **Como testar:** cada nó traduzido que devolve chave com `undefined` em develop tem um teste que roda dois passos e confere que o valor do primeiro não sobrevive ao segundo.
- **Limite da regra (aprovado em 2026-10-14): `None` nas chaves do canal; chave ausente dentro de objetos aninhados.** O que decide é como o JS chega ao JSON e ao checkpoint. No canal, o `undefined` é gravado e a chave permanece. Dentro de um objeto que vira JSON, ele desaparece. São dois comportamentos do mesmo valor, e tratá-los igual erraria em um dos dois.
  - **Onde apareceu:** o `endereco` do subgrafo `coletarEndereco`, enviado inteiro no POST `/pessoa`. O `JSON.stringify` remove as chaves `undefined` (o `complemento` quase sempre é). Gravar `None` faria o Verde receber `"complemento": null`.
  - **Em código:** dentro de objeto aninhado, a chave com `undefined` não é escrita (`AUSENTE` com `_js.definir`).
  - **Como testar:** o objeto é conferido no ponto em que vira JSON. No subgrafos, é o corpo do POST, passando pelo `cadastrar_pessoa` real com o transporte falso.

- **`undefined` × `null` (2026-10-14, #208):** Python não tem dois vazios.
  - **Critério:** num canal que **nunca foi escrito**, a chave não aparece no estado Python. Verificado no LangGraph 1.2.14, no pai e no subgrafo. Disso saem três casos:
    - canal em que develop nunca grava `undefined`: a **ausência da chave** é o `undefined`, e `None` é o `null`; os guardas usam a presença da chave;
    - canal em que develop grava `undefined` e o `null` não entra: `None` é o `undefined`;
    - canal em que develop grava `undefined` **e** o `null` entra: **conflito**, decidido caso a caso na spec do módulo.
  - **Portas de entrada do `null`:** só três, a Tykhe (`dadosConhecidos`, #240), o Verde e o modelo (#212).
  - **Regra de fechamento:** onde a tabela diz que o `null` não entra, ela diz **por quê** e **o que mudaria** se ele passasse a entrar. Tabela sem justificativa envelhece mal.
  - **Lição do `idPessoa`:** a regra do objeto aninhado não estava errada; estava **incompleta**. Foi escrita olhando o `endereco`, onde o `null` não entra, e aplicada à resposta do Verde, onde entra. A regra completa: dentro de objeto aninhado, `undefined` vira chave ausente e `null` continua `null`. A correção do `cadastro_pessoa` e do bypass do CPF (código mergeado em `80de7bb`) está em `d5e5965`.

## As respostas gravadas são evidência, não teste de regressão (decidido em 2026-10-20)

**Não edite nada em `tests/fixtures/contrato/`.** Nem quando um teste falhar por causa de uma mudança legítima de contrato.

- **O que elas são:** respostas HTTP e linhas de log gravadas com a versão TypeScript rodando de verdade (as 50 da #209, gravadas em develop @ `4e695f2` e regravadas em `1157a6d`, e as das conferências do `api`). Elas **provam que o Python devolve o que o TypeScript devolvia**. É evidência da tradução, e tem valor só enquanto for exatamente o que o servidor real devolveu.
- **Por que não editar:** a versão TypeScript não existe mais para regravar. Uma fixture editada à mão deixa de ser observação e passa a ser opinião. Depois de três edições, ninguém sabe mais o que veio do servidor real e o que foi escrito. A evidência some sem aviso.
- **O contrato atual é conferido por testes escritos:** asserções explícitas sobre status, corpo e campos, como as de `tests/api/test_app.py`. Uma mudança de contrato muda o teste escrito, e o PR diz por quê.
- **Quando uma mudança legítima quebra a conferência contra a fixture** (o primeiro caso conhecido é um fluxo novo mudando `GET /fluxos`, achado C7 da spec 09): o caso sai da conferência, sem tocar na fixture, e o comportamento novo ganha um teste escrito. O mecanismo para tirar o caso da conferência (por exemplo, uma lista de casos aposentados, com o motivo e o PR de cada um) é definido no primeiro PR que precisar dele. A fixture continua no repositório, intacta.
- **Atualizado em 2026-10-22: o primeiro PR que precisou não definiu o mecanismo (#294).** O campo `destino` (#288) é o primeiro campo novo da resposta depois da gravação das fixtures. O PR #289, que o entregou, tirou o campo da conferência com uma expressão regular que serve só para ele, repetida em `tests/api/test_contrato.py:64-70` e `tests/api/test_conferencia_pr2.py:118-123`. A outra implementação da mesma issue (PR #290, fechado sem merge) trazia um mecanismo reaproveitável, `tests/api/sem_campos_posteriores.py` (commit `4d120e7`). **O mecanismo ficou para a #294.** Sem ele, cada campo novo quebra a conferência e pede outra expressão, e a tentação de editar a fixture volta: **é o mecanismo que torna esta decisão sustentável.** Para campo novo e opcional, a proposta da #294 é tirar só o campo, e não aposentar o caso inteiro, porque o resto da resposta continua conferido byte a byte. Aposentar casos continua valendo para mudança de comportamento, como o `GET /fluxos` do C7.
- **Mecanismo definido em 2026-10-22 (#294): campo novo e opcional no primeiro nível do corpo.**
  - **Onde:** `tests/api/campos_posteriores.py` lista os campos posteriores à gravação, cada um com a issue que o criou e o teste escrito que o cobre (`destino`: #288, `tests/api/test_destino.py`). As duas conferências (`test_contrato.py` e `test_conferencia_pr2.py`) tiram só esses campos da resposta obtida antes de comparar.
  - **Como tira:** o campo é cortado do texto original, com a vírgula do vizinho, e nada é reserializado. O resto fica como foi gravado, inclusive números como `1e-7`, que o `json.dumps` do Python escreveria `1e-07`. Corpo sem campo listado não é tocado. Campo com o mesmo nome dentro de objeto aninhado ou de texto continua conferido.
  - **Para registrar um campo novo:** uma entrada na lista, com a issue e o teste. Campo fora da lista quebra a conferência, de propósito. O teste do mecanismo falha se a entrada citar um teste que não existe ou que não menciona o campo.
  - **Fora do mecanismo:** campo novo dentro de objeto aninhado (como `metadados`) e linha de log nova; cada um fica para quando o primeiro caso aparecer. O de log já tem caso à vista: o `reqId` nas linhas do Verde e da IA (issue da instrumentação).
- **Mecanismo definido em 2026-10-23 (#321): caso aposentado, para mudança de valor numa resposta gravada.**
  - **Onde:** `tests/api/casos_aposentados.py` lista, por conferência (`contrato`, `pr1`, `pr2`), os casos que saíram da comparação, cada um com a issue, o motivo e o teste escrito que cobre o comportamento novo. A lista começa vazia.
  - **Como funciona:**
    - cada conferência devolve as falhas por caso, e a lista é aplicada depois;
    - o caso aposentado **continua sendo enviado**, porque os seguintes dependem do estado que ele deixa;
    - **caso aposentado que volta a bater com a gravação falha a conferência**, para a entrada não ficar esquecida;
    - `tests/api/test_casos_aposentados.py` confere o registro: conferência, caso e teste citados precisam existir, e o teste precisa citar o caso ou a issue.
  - **O primeiro uso previsto é um fluxo novo.** Um teste registra um fluxo de brinquedo só durante a execução (`tests/api/fluxo_de_brinquedo.py`) e mede os casos que ele muda: 6, todos `GET /fluxos` respondido com 200 (1 no `contrato`, 4 no `pr1` e 1 no `pr2`). A lista está no `docs/novo-fluxo.md`. Se ela mudar, o teste do brinquedo falha.
  - **Verificado por mutação:** sem pular a comparação dos aposentados, 6 testes falham; sem a checagem do caso que voltou a bater, 1 falha.
  - Regra reafirmada na abertura da janela das correções (seção "Janela das correções"): **resposta gravada não se edita**.
- **Decisão de 2026-11-03 (#324): as conferências rodam com o ambiente da produção, e os 6 casos da #329 saíram da lista de aposentados.**
  - **O que aconteceu:** a #329 aposentou os 6 casos de `GET /fluxos` quando o fluxo do plano de saúde entrou na lista. Com ele em teste (`em_teste=True`), desligado na produção, `GET /fluxos` da produção volta a ter os 2 fluxos das gravações, e os 6 casos voltaram a bater. O mecanismo da #321 falhou, como devia, e pediu para tirar as entradas.
  - **A escolha:** as três conferências fixam `MARIA_AMBIENTE` no valor da produção (`AMBIENTE_DAS_CONFERENCIAS = "producao"`, em `tests/api/casos_aposentados.py`), e um teste exige que esse valor seja o mesmo do `infra/terraform/ecs.tf`. As gravações são o contrato com a Tykhe, e esse contrato vale na produção. Os casos deixam de ser aposentados, e a lista fica vazia nas três conferências.
  - **O release** (com o fluxo em teste ligado) é coberto por testes escritos, e não pelas gravações: `tests/api/test_fluxo_em_teste.py` e `tests/api/test_app.py`. O teste do fluxo de brinquedo continua medindo o que um fluxo novo muda nas conferências.
  - **Alternativa descartada:** rodar as conferências nos dois ambientes, com os 6 casos aposentados só no release. Dobraria o tempo das três conferências (656 casos) para conferir o que o teste do brinquedo já mede.
  - **Quando o fluxo sair do teste** (PR que tira o `em_teste=True`), os 6 casos são aposentados de novo, nesse PR, com registro. Nenhuma gravação foi editada.

## Divergências aceitas

| Onde | develop | Python | Por que é aceita |
|---|---|---|---|
| Timeout do Bedrock | Sem timeout de requisição | 60 s de leitura do botocore | **Valor herdado do botocore, não escolhido.** 60 s é muito para quem espera no WhatsApp, mas ajustar seria mudança de produto disfarçada de migração |
| Retry da leitura do corpo nos GET ao Verde | Timeout lendo o corpo vira 500 | É retentado | Retentar leitura é inofensivo |
| Backoff do retry da IA | p-retry | tenacity | Mesmo número de tentativas; só a latência muda |
| `rg` com `null` vindo da Tykhe (fluxos, #241) | `rg !== undefined`: pula a primeira pergunta; `""` falha no formato e ele pergunta "O RG deve conter apenas números…" | `None`: faz a pergunta normal do RG | **Colapso de `undefined` e `null` em `None` num canal que recebe escrita externa:** develop grava `undefined` em `rg` (`prepararPerguntaRgInvalido`) e a Tykhe pode mandar `null`. Só acontece se a Tykhe mandar `rg: null`; a #240 vai restringir os campos. **Se o `null` passar a entrar,** muda só o texto da primeira pergunta do RG. **Correção de 2026-10-14:** esta linha dizia que develop "consulta `""`" no Verde; a conferência diferencial mostrou que não consulta |
| `encaminhamentoId` com `"id": null` vindo do Verde (fluxos, #241) | conclui com "Protocolo: null." | `falha_encaminhamento` | Mesmo colapso: develop grava `undefined` (sucesso sem `dados.id`) e o Verde poderia mandar `null`. A Swagger declara `id` inteiro, e não há registro de `null`. **Ir para falha evita mostrar um protocolo inválido à pessoa atendida**, o mesmo problema da #238. **Se o `null` passar a entrar,** o desfecho é falha em vez de concluído |
| `resumo: null` vindo do modelo na sumarização (orquestrador, #244, spec 06 D-1) | (lido) guarda `null` em `resumoRelato`; o teste `=== undefined` falha e a classificação recebe `"null\n<última resposta>"`, sem o histórico anterior | `None` = `undefined`: trata como "ainda não sumarizou" e manda o histórico bruto | **Aceita (2026-10-16).** Mesmo colapso de `undefined` e `null` do `rg` e do `id`: develop grava `undefined` no canal (sumarização sem a chave) e o `null` entra pelo modelo (#212). O caminho exige que o modelo viole o schema (`resumo` é string obrigatória). O Python fica com o histórico, e develop o perde. **A confirmar na conferência diferencial**, como todo item (lido) |
| Contador com texto vindo da Tykhe (`tentativasCpf`, `tentativasRg`, `tentativasProcesso`; fluxos, #241, spec 05 D-1) | `(t ?? 0) + 1` concatena: `"x"` vira `"x1"`, a pergunta sai "tentativa x1 de 3", `"x1" >= 3` é falso e o atendimento segue com contagem sem sentido | `TypeError` no `+ 1`: **a rota responde 500** | **Aceita (2026-10-16).** **O Python falha mais cedo e mais alto que develop:** onde develop segue o atendimento com texto no lugar do número, o Python para na hora com 500. **Quem investigar um 500 vindo da Tykhe com `TypeError` num `tentativas*` está diante deste caso:** a Tykhe mandou texto, objeto ou lista num contador em `dadosConhecidos`. Motivos: a concatenação é acidente de tipagem fraca, não comportamento desenhado; o caminho exige que a Tykhe, cliente autenticado e não entrada de cidadão, viole o próprio contrato num campo numérico; e a falha visível é melhor que o atendimento seguindo com contagem sem sentido. Reproduzir o `+` e o `>=` do JS nos três contadores, incluindo o `identificar_assistido` mergeado, espalharia coerção frouxa pelo Python. A #240 elimina o caso na origem. `null`, número e booleano dão o mesmo resultado nos dois |
| `dadosConhecidos.tokensGastos` fora do formato `{input, output, total}` numéricos, vindo da Tykhe (api, #246, spec 07 D-5) | (executado) aceita e zera ou corrompe a contagem **em silêncio**: o `NaN` da soma vira `null` no checkpoint JSON e depois `0`; `"0x0"` vira `0` pelo `Number()`. O atendimento conclui com 200 | `TypeError` na criação do atendimento: **a rota responde 500** | **Aceita (2026-10-17), no molde do D-1 do fluxos. O Python falha mais cedo e mais alto que develop:** onde develop segue com a contagem de tokens corrompida, o Python para na criação com 500. **Quem investigar um 500 vindo da Tykhe com `TypeError` na soma de tokens está diante deste caso:** a Tykhe mandou `tokensGastos` com texto, lista, booleano ou objeto incompleto. Motivos: contagem corrompida em silêncio é pior que 500 visível; a Tykhe é cliente autenticado violando o próprio contrato; a #240 elimina o caso na origem. Com `null`, os dois lados já davam 500 (#210). São 17 cenários da conferência |
| Resposta Converse sem `usage` | `viaIA: true`, sem tokens | `KeyError` no `langchain-aws`: 3 tentativas e fallback | **Aceita (2026-10-14).** O caminho só existe se a AWS violar o próprio contrato (`usage` é obrigatório na resposta Converse), e reproduzir develop exigiria interceptar a resposta dentro da biblioteca: código frágil para um cenário que não deveria acontecer. O teste 5b é a proteção |
| Espera entre tentativas do SDK (Bedrock) | 100 ms de base (500 ms no throttling), com teto de 20 s | botocore: 1 s de base, com teto de 20 s | Mesmo número de requisições. Medido nos embeddings (#222), separando o tempo por camada: o SDK Python espera cerca de **40 s a mais por mensagem** (75 s contra 37 s no 429; 40 s contra 4 s no 500). **Correção de 2026-10-14:** esta linha dizia "14,7 min contra 12,6"; a diferença entre os totais vem quase toda do sorteio das esperas dos callers, que varia dezenas de segundos entre execuções. A referência para corrigir a #222 é a faixa medida, de 12,5 a 14,7 min |
| `err.type` em erro do Bedrock | Nome da exceção do SDK | `ClientError` (a tradução usa o código AWS) | Nenhum painel nem alerta consulta `err.*` |
| Linha de log em falha de embedding | `console.error({ error: e })` cru no stderr, fora do pino, uma vez por chamada ao SDK (49 por consulta com o Bedrock fora, #222) | O `langchain_aws` registra em ERROR "Error raised by inference endpoint", com traceback, também uma vez por chamada ao SDK | **Corrigido em 2026-10-13:** este registro dizia que develop não tinha linha nenhuma, e tinha. A diferença é só de formato (envelope JSON contra objeto cru). A ponte deixa passar ERROR de propósito. A linha carrega a mensagem do Bedrock, que é a rota 2 da #220. O INFO de cada chamada ("Successfully invoked model…", só metadados) é barrado pelo nível fixo |

## Módulo persistencia (#216)

- **Quatro stores traduzidas** (`atendimentos_db`, `perguntas_db`, `fluxos_planejados_db`, `embeddings_fluxos`), com o SQL **textualmente igual** ao de develop, salvo a sintaxe de parâmetro: 34 instruções conferidas por script, byte a byte, depois de normalizar `$n`, `%s` e `%(nome)s`. Onde develop reutiliza o mesmo `$n`, a tradução usa parâmetros nomeados.
- **Divergências entre a store em memória e a Postgres, mantidas porque develop é assim:**
  1. `concluir` em memória grava só `statusFinal`; o Postgres grava também `destino`, `motivo_handoff`, `tokens_*` e `concluido_em`.
  2. `resolver_confirmacao_ttl_continuar` devolve a resposta pendente em memória e `None` no Postgres: **defeito de produção, [#217](https://github.com/dgd-dprj/maria-langgraph-pp/issues/217)**, fixado por teste com comentário apontando para a issue. **Atualizado em 2026-10-14:** corrigido em develop pelo PR #226 e trazido para a `migration` na branch do fluxos (#241), com o SQL e os três testes de develop. As duas stores agora devolvem o mesmo valor.
  3. `listar_perguntas_por_flow` ordena por `ordem` no Postgres e mantém a ordem de inserção em memória.
  4. `listar_fluxos_planejados` ordena por `id` no Postgres (`ORDER BY id`) e mantém a ordem de inserção em memória. Encontrada na tradução; não estava na spec.
- **`fechar_*()` em cada store**, chamado no `finally` do lifespan (`FINALIZADORES` em `app.py`): o pytest-asyncio cria um event loop por teste, e um pool memoizado de outro loop quebraria. Em develop, os pools nunca eram fechados.
- **Embeddings:** um cliente `BedrockEmbeddings` por chamada, com o ambiente lido na hora, como develop. A troca de `\n` por espaço é feita antes da biblioteca, porque o `langchain-aws` Python troca `os.linesep`, que no Windows é `\r\n`. O corpo enviado é `{"inputText": ...}`, sem `dimensions` nem normalização, igual ao JS. O embedding falso de teste soma code units UTF-16, conferido contra um vetor calculado com o `charCodeAt` do JS.
- **Logs de dependência (regra deste documento) para `langchain-aws`:** o próprio `langchain_aws` registra INFO de metadados a cada chamada e ERROR com traceback em falha; `boto3`/`botocore` registram em DEBUG o corpo da requisição, com o texto do embedding; `urllib3` e `s3transfer` vêm junto. Todos ficam com nível fixo em WARNING (`BIBLIOTECAS_COM_NIVEL_FIXO`). O ERROR do `langchain_aws` passa e está nas divergências aceitas.

## Módulo integracoes (#219)

- **Conexões simultâneas ao Verde sem limite (`max_connections=None`): limite ausente que ninguém escolheu.** O `fetch` de develop usa o pool global do undici, sem limite de conexões por origem, e a tradução reproduz isso no lugar do padrão de 100 do httpx. Nem em develop nem aqui alguém decidiu esse valor. O Verde é sistema da Defensoria com capacidade desconhecida, e o teto prático de chamadas simultâneas hoje vem do número de atendimentos simultâneos, não da biblioteca. **Aceito por fidelidade, não por desenho.** Se o Verde precisar de proteção, isso é decisão de produto, a tomar depois da migração.
- **Prazo de conexão de 10 s, como o undici** (terceiro caso do padrão "parâmetro com nome familiar e semântica diferente", comentário 12 da #208). O `fetch` aborta a abertura da conexão em 10 s (`connectTimeout` do undici), bem antes do `AbortSignal` de 30 s. Medido no Node 24.21: 10,8 s. A tradução usa `httpx.Timeout(connect=10.0)`. Sem isso, com as 3 tentativas, um Verde que não aceita conexão levaria 90 s para virar falha de infra, contra cerca de 30 s em develop. **Atualizado em 2026-12-07 (#344):** o prazo de conexão estourado não é mais tentado de novo, e a chamada inteira cabe em 25 s (ver "Janela das correções").

- **Achados da tradução, além do que a spec previa** (spec e #219 atualizadas antes do PR):
  1. `dados` como objeto, ou item `null` na lista de órgãos e de plantões, gera `TypeError` e 500 em develop (`verde.ts:479`, `:517`). A tradução lança nos mesmos casos.
  2. O 1º item `null` de `messages` ou `statuses` do WhatsApp lança `TypeError` em develop (`whatsapp.ts:81`, `:115`). A spec dizia que a extração nunca lançava.
  3. No corpo enviado ao Verde, `undefined` é chave ausente e `None` é `null`: **nada é removido antes de serializar**. A spec mandava remover `None` recursivamente, o que mudaria o envio de um `null` vindo do próprio Verde. Os módulos de cima devem representar o `undefined` de develop como chave ausente no estado, e não como `None`.
- **Semântica de JS num auxiliar único** (`shared/_js.py`; nasceu em `integracoes/` e foi movido para `shared/` antes do ia, que precisa da mesma semântica): `prop` (`o.k`, que lança em null), `opt` (`o?.k`), `coalesce` (`??`), `verdadeiro` (`{}` e `[]` são verdadeiros), `texto_template` (`${v}`: `true`, `null`, `undefined`) e `json_parse`/`json_stringify` com as regras do JSON de JS.
- **Verificação por mutação:** a tradução ingênua de cada divergência (redirect, prazo de conexão, `True` na query, escape, POST com o corpo lido dentro do retry, remoção recursiva de `None`) foi aplicada no código, e o teste correspondente falhou em todos os casos.
- **Corpo da resposta do Verde no log (comportamento de develop, reproduzido; em avaliação).** Em develop, o encaminhamento e o cadastro registram o corpo da resposta do Verde no sucesso e na falha (`verde.ts:645`, `:651`, `:718`, `:725`; `campo corpo`). No sucesso, pelo formato documentado, ele não tem dado pessoal. Na falha, é `{codigo, mensagem}` escrito pelo Verde, e **não foi verificado se alguma mensagem de erro do cadastro repete o CPF ou o nome enviados**. Apontado pela revisão automática de segurança dos commits. Reproduzido como em develop; a medição nos logs reais (sucesso e falha) e a decisão estão na [#220](https://github.com/dgd-dprj/maria-langgraph-pp/issues/220). **É a segunda rota de dado pessoal para o log encontrada na migração:** a primeira foi uma biblioteca registrando sozinha (achado "Logs de biblioteca em INFO", resolvido com `BIBLIOTECAS_COM_NIVEL_FIXO`); esta é o nosso código registrando a resposta de um terceiro, e o filtro de nível não a cobre, porque a linha sai pelo logger da aplicação. Para essa rota, a proteção só pode estar no que se decide registrar.

## Correção do persistencia antes do ia: retry do Bedrock (2026-10-13)

A releitura da spec do ia encontrou uma divergência **já mergeada** na `migration` (persistencia, `b2e7d7f`). Ela foi corrigida antes da tradução do ia, no primeiro commit da branch do módulo.

- **develop:** o `BedrockEmbeddings` do JS empilha três camadas de retry: dois `AsyncCaller` com 6 retentativas cada (`embeddings.js:108` e `:73`) e o SDK com 3 tentativas. Com o Bedrock falso falhando sempre, foram 49 requisições (400), 147 (429) e 99 (500), com cerca de 13 minutos até desistir. Ninguém escolheu esses números: é defeito de produção, [#222](https://github.com/dgd-dprj/maria-langgraph-pp/issues/222).
- **`migration` antes da correção:** nenhum caller, e o boto3 em modo `legacy` (5 tentativas): falha em segundos. **Diverge de develop**, e a régua é develop.
- **Correção:** `shared/bedrock.py` (`CONFIG_BOTOCORE`, `cota_como_sdk_js`, `chamar_como_async_caller`), usado pelo persistencia agora e pelo ia na tradução. O teste `tests/shared/test_bedrock.py` fixa 49, 147 e 99 contra um Bedrock falso local.

**Dois casos novos do padrão "parâmetro com nome familiar e semântica diferente"** (o quarto e o quinto foram encontrados juntos; o sexto, na medição):
- **Quarto, "retry":** no JS, retry existe em três camadas, e no Python, em uma só. O `BedrockEmbeddings` Python não tem caller.
- **Quinto, `max_attempts`:** no botocore, `max_attempts` conta as **retentativas**, e `max_attempts: 3` dá 4 requisições. O total de tentativas fica em `total_max_attempts`. A spec do ia prescrevia `max_attempts: 3`. **O erro estava na spec**, e o teste que conta requisições pegou.
- **Sexto, cota de retentativas:** os dois SDKs têm uma cota de 500 fichas por cliente. O SDK JS cobra 10 por retentativa de 5xx; o botocore cobra 5 e reserva o 10 para timeout. Com 500 persistente, isso dá 99 requisições contra 147. A tradução troca a cota do cliente pela do JS (`cota_como_sdk_js`).

No mesmo preparo, também aprovado na releitura:
- `_js.py` sai de `integracoes/` e vai para `shared/`;
- `langsmith` entra em `BIBLIOTECAS_COM_NIVEL_FIXO`, porque já vem instalado, como dependência transitiva do `langchain-core`, na versão 0.14.7;
- `botocore-stubs` entra só no grupo `dev`, para o mypy strict.

A lição repete a do `timeout` do pool: **contar o efeito (requisições, tempo) contra develop pega o que a leitura do nome não pega.** Os três casos só apareceram porque o teste conta requisições num servidor falso.

**O padrão já contaminou a nossa própria especificação.** O `max_attempts: 3` não foi erro de tradução: estava escrito na spec do ia, revisada e aprovada. A spec descreve a configuração, e a configuração tem o mesmo problema de nome que a biblioteca. **Contar requisições vale mais que confiar na configuração**, inclusive na que nós mesmos escrevemos. Regra para os próximos módulos: todo parâmetro de retry, prazo ou limite traduzido tem um teste que mede o efeito (requisições contadas num servidor falso, tempo medido) contra o número de develop, e não um teste que só confere o valor passado à biblioteca.

## Módulo ia (#223)

- **Seis funções em `src/maria/ia/`**, sobre um núcleo comum (`_estruturado.py`) que reproduz o `withStructuredOutput(schema, {includeRaw: true}).withRetry({stopAfterAttempt: 3})` do `@langchain/aws` 1.4.4. A saída **não é validada** (#212): os `args` da ferramenta passam como vieram, e a falha de parse vira `parsed: None` sem disparar retry.
- **Requisição Converse idêntica à de develop**, conferida por teste contra as 7 fixtures capturadas de develop (`tests/fixtures/ia/`), incluindo a ordem das chaves. Duas diferenças do `langchain-aws` 1.8.2 foram neutralizadas:
  1. ele manda `"inferenceConfig": {}` quando não há temperatura nem `maxTokens`, e develop não manda a chave. A subclasse `_ConverseComoDevelop` remove o dicionário vazio;
  2. o `bind_tools` reordena o `toolSpec`. O `toolConfig` vai pronto via `bind(tool_config=...)`, que o `langchain-aws` usa sem reformatar.
- **Achados da tradução, além do que a spec previa** (spec e #223 atualizadas antes do PR):
  1. **`undefined` gravado no estado** (virou regra geral: ver "Regra de tradução de estado"). O `prepararPergunta` é devolvido direto como atualização de estado, e o LangGraph JS grava `undefined` no canal (`Object.entries` mantém a chave; o `LastValue` guarda o valor). Em Python, `perguntaAtualTokensTotal` e `perguntaAtualTexto` vão **com `None`**, e não omitidos: omitir manteria o valor da pergunta anterior. As demais funções são desestruturadas pelos chamadores, e as chaves ausentes continuam ausentes, como diz a spec. **Regra para os módulos `fluxos` e `orquestrador`:** onde develop devolve um objeto com chave `undefined` como atualização de estado, o Python escreve `None`.
  2. **`extrair` com resposta sem ferramenta não cai no fallback.** Espalhar `null` em JS não lança erro: o resultado é `{viaIA: true, ...tokens}`. Os campos próprios (`viaIA`, `tokens*`) sobrescrevem os do modelo. Os dois comportamentos foram confirmados em develop com o Bedrock falso.
  3. **Resposta sem `usage`: divergência aceita (2026-10-14).** develop devolve `viaIA: true` sem tokens; o `langchain-aws` Python lança `KeyError('usage')`, a chamada é retentada 3 vezes e cai no fallback. O caminho só existe se o Bedrock violar o contrato: `usage` é obrigatório na resposta Converse (`ConverseResponse.required` no modelo de serviço do botocore). O teste 5b fixa o comportamento do Python. Reproduzir develop exigiria interceptar a resposta dentro do `langchain-aws`.
  4. **`err.message`** dos logs de falha é a mensagem do Bedrock (`response["Error"]["Message"]`), como o `e.message` do SDK JS, e não o `str(ClientError)` do botocore. O `err.type` é o código AWS (decisão pendente 1 da spec, valor provisório).
- **Verificação por mutação: 10 de 10 pegas**: validação estrita, cliente sem `Config`, `max_attempts`, `usage_metadata` com `getattr`, parse sem `include_raw`, modelo fora da cota do SDK JS, `inferenceConfig` vazio mantido, `bind_tools`, `prepararPergunta` omitindo a chave e `extrair` caindo no fallback. A primeira versão da última mutação estava mal escrita: acrescentava uma chave a todo `parsed` e fazia falhar o teste errado. Foi corrigida antes de aceitar o resultado.
- **Logs de dependência (regra deste documento):** nenhuma dependência nova de runtime. O `langchain_aws` registra em DEBUG a mensagem e o system prompt enviados ao Bedrock (`bedrock_converse.py`, "input message to bedrock"); fica barrado pelo nível fixo em WARNING. O `langsmith` e o seu cliente HTTP (`httpx2`, `httpcore2`) também estão no nível fixo.

## Módulo subgrafos (#233)

- **Três subgrafos** em `src/maria/subgrafos/` (`identificar_assistido`, `cadastro_pessoa`, `coletar_endereco`), com os nomes de nó e de canal de develop. Os canais são compartilhados com os pais por nome, e os nomes em camelCase são o contrato.
- **Spec com duas medições feitas antes da tradução:**
  - a soma de tokens composta (#230): 2×, 3× e 6×, igual em develop e no LangGraph Python, sem código extra;
  - o `endereco` que vira JSON, que deu origem ao limite da regra de estado.
- **Diferenças de texto entre JS e Python, em funções únicas em `shared/`:**
  - `trim_js` em `_js.py`, porque o `trim()` do JS remove U+FEFF e não remove `\x1c` a `\x1f`, o oposto do `strip()`;
  - `resposta_eh_sim` em `respostas.py`, que substitui as quatro cópias de develop;
  - `[^0-9]` no lugar de `\D`, porque o `\D` do JS sem a flag `u` só reconhece `0-9` ASCII;
  - o complemento sem NFD, como em develop.
- **Regra de estado aplicada:**
  - `None` nos canais `complemento`, `logradouro`, `bairro`, `municipio` e `uf` quando develop grava `undefined`;
  - chave ausente dentro de `endereco` e do `dadosPessoa` do cadastro.
- **Testes:**
  - os 3 traduzidos de develop e 25 novos, ou 48 casos ao todo com as variantes parametrizadas;
  - o corpo do POST `/pessoa` conferido pelo `cadastrar_pessoa` real com o transporte falso, sem nenhum `null` dentro de `endereco`.
- **Conferência diferencial:** seis cenários do fluxo do CPF rodados no `identificarAssistido` de develop. O estado final bate com o que os testes afirmam: CPF conhecido, três tentativas, "não" ao retry, CPF digitado direto, falha de infra e confirmação.
- **Verificação por mutação: 8 de 8 pegas:**
  - `strip()` no lugar de `trim_js`;
  - `\D`;
  - normalização no complemento;
  - complemento omitido no canal;
  - `None` dentro de `endereco`;
  - `"opcoes": None` nos interrupts de texto;
  - subgrafo sem `tokensGastos` compartilhado;
  - bypass do CPF ignorando `tentativasCpf`.
- **Evidência do Verde (Swagger, 2026-10-14):**
  - `CadastrarPessoaDTO` tem `endereco` com os 7 campos enviados;
  - `GET /orgao/violencia-domestica` recebe só `indicacaoRO` e `idPessoa`, consulta pelo endereço cadastrado e devolve 422 sem endereço. Isso confirma que o encaminhamento não é afetado pela #231;
  - "CEP não encontrado" é HTTP 400 (#232).

## Limites conhecidos da verificação (2026-10-14, #208)

- **Decisão de 2026-10-20: a migração é validada por teste em homologação, e não por revisão humana de código.** O Ícaro aprova e mergeia. **A ausência de revisão humana foi decisão consciente, e não lacuna.** Quem avaliar a confiança da migração precisa saber o que foi feito e o que não foi:
  - **feito:** CI em todo PR (ruff, mypy strict, a suíte padrão, a suíte com Postgres e a imagem Docker); verificação por mutação em todos os módulos de código; conferência diferencial contra develop, cenário a cenário, nos dois lados; as respostas e os logs gravados de develop conferidos byte a byte; os guias de uso executados em pasta limpa; teste em homologação, com o roteiro de 4 casos rodado antes do merge na versão TypeScript, como linha de base, e depois na Python;
  - **não feito:** leitura do código por outra pessoa. O que isso deixa passar está no parágrafo abaixo, escrito antes da decisão e mantido como está.
- **Nenhum módulo teve revisão humana de código.** Vale para fundação, persistencia, integracoes, ia e subgrafos. As proteções são o CI, a verificação por mutação e a conferência diferencial contra develop. Elas pegam a tradução errada que alguém pensou em testar, mas não a premissa errada, o caminho que nenhum teste percorre ou o defeito que o próprio autor não enxerga. **Não substituem revisão humana.** Proposta: alguém do time revisa ao menos os módulos de grafo (`subgrafos`, `fluxos`, `orquestrador` e as rotas do `api`), de preferência antes do merge, olhando a regra de tradução de estado e os testes de "defeito reproduzido de propósito".
- **Lacuna de teste herdada do subgrafos:** o caminho "Verde devolve a pessoa sem `nome`", que produz "Confirma que seus dados são: você?" (#236), foi testado só na função que monta o texto. A verificar no módulo fluxos, de ponta a ponta: violência doméstica e pessoa presa, pelo orquestrador, com "Sim" e com "Não", conferindo contra develop. **Fechada no fluxos (2026-10-14):** os quatro casos foram conferidos contra develop, com resultado igual, e têm teste (`test_7_*` em `tests/fluxos/test_spec_fluxos.py`).

## Módulo fluxos (#241)

- **Base: develop @ `0aecd98`**, porque develop andou desde `4e695f2`:
  - **#226:** a correção da #217, trazida em `2403bab`;
  - **#234:** `shared/respostaSimNao.ts`. A `respostaEhSim` tem o mesmo comportamento, então os subgrafos mergeados continuam fiéis. A confirmação de TTL entra no módulo `api`;
  - **#229:** só documentação, com destino nos módulos documentacao e corte.
- **`metadadosSchema` não é traduzido.** Não tem nenhum consumidor em develop @ `0aecd98`, e a rota declara `metadados` genérico (`additionalProperties: true`). Seria código morto no Python.
- **Divergências aceitas:** `rg` e `encaminhamentoId` com `null`, e contador com texto vindo da Tykhe (D-1, aceita em 2026-10-16) (tabela "Divergências aceitas").
- **Tradução (2026-10-14):** `6713498` (código e os 74 testes de develop) e `c5c18e9` (74 testes novos da spec 05). Suíte local: 398 passando. Achados na seção 8 da spec 05 (`docs/migracao/specs/05-fluxos.md`).
  - **Conferência diferencial contra develop @ `0aecd98`:** 584 cenários, executados nos dois lados com o mesmo Verde (o mock do código ou um Verde falso local). Compara byte a byte as perguntas, os metadados e as requisições ao Verde. Resultado: 569 iguais, 3 divergências aceitas (`rg` e `id` com `null`) e 12 diferentes, todos do contador com texto (D-1, depois aceito como divergência).
  - **Varredura de pré-preenchimento (#240):** cada canal dos dois fluxos recebeu, pela entrada, `null`, texto, número, booleano, `{}`, `[]` e `""`. Foi assim que apareceram as duas correções abaixo e o D-1. A técnica está descrita mais abaixo, para repetir no orquestrador e no api.
  - **Código mergeado corrigido:** `cadastroErro: null` no `cadastro_pessoa` (`65a976a`). O teste passou a ser pela presença da chave, como manda a regra de estado, e a linha entrou na tabela 0.2.
  - **`_js.texto_template`** passou a reproduzir `${obj}` (`[object Object]`) e `${lista}` (`join(",")`) (`55eee00`).
  - **Verificação por mutação:** 27 mutações, todas pegas. As três que passaram na primeira rodada eram lacunas de teste e ganharam teste.
  - **Lacuna herdada do subgrafos ("Verde sem nome") fechada,** ponta a ponta, nos dois fluxos, com "Sim" e com "Não", igual a develop.
- **Diagramas nas issues da migração:** Mermaid no texto, com o guia de estilo do `diagram-specialist`, como o `docs/padroes-issues.md` de develop passou a recomendar (#229). O PNG no S3 fica para a documentação estável em `docs/`.

## Módulo orquestrador (#244)

- **Base: develop @ `1157a6d`**, com o #242 (#225) dentro. **A conferência diferencial roda contra essa base, e nunca contra `0aecd98`:** o catálogo caiu de 76 para 9 opções, e comparar com a base anterior seria comparar com um comportamento que não existe mais.
- **#242 no fluxos mergeado:** `tiposTykhe.ts` e o novo `catalogoParaClassificacao` entram em commit próprio no começo da branch, como o #226 no fluxos (spec 06, D-2). A parte de rota (`redirecionado`, `tipoCaso`, o bridge do WhatsApp) fica no `api`.
- **Divergência aceita:** `resumo: null` do modelo (D-1, tabela "Divergências aceitas").
- **Primeira spec escrita com a regra do desfecho:** toda afirmação sobre develop está marcada como (lido) ou (executado), e cada (lido) vira cenário da conferência diferencial antes do PR.
- **A varredura muda de porta:** aqui a Tykhe não pré-preenche o estado. As portas varridas são a saída do modelo (`idsPlausiveis`, `pergunta`, `resumo`) e a pergunta raiz do banco.
- **`ORQUESTRADOR_INCLUIR_PLANEJADOS`: vale o padrão do código, desligada** (verificado em 2026-10-16). A variável não aparece no `ecs.tf` nem no `release.tf`, nem em `main` nem em `develop`, e por isso o catálogo tem 9 opções.
  - **Produção** roda `main` @ `06f2157`, sem o #242: lá a variável não existe, e o catálogo é o antigo, de 76 opções.
  - **Não foi verificada** a task definition em execução, porque uma variável posta à mão no console não aparece no Terraform. Conferir exigiria `aws ecs describe-task-definition`, que precisa de autorização.
  - A conferência diferencial principal roda com a variável ausente. O caminho com `"true"` é traduzido e entra como cenário secundário.
- **Números de acerto medidos antes do #242 não são comparáveis aos de depois:** com 76 opções o problema era outro (spec 06, 0.1).

- **Conferência diferencial contra develop @ `1157a6d` (2026-10-16):**
  - 80 cenários: 29 principais, 45 da varredura e 6 secundários;
  - 79 iguais; o único diferente é o D-1, já aceito;
  - detalhes na spec 06, seção 10.
- **Itens (lido) da spec:** 12 confirmados por execução e **nenhum corrigido**. 2 não dá para executar aqui (fila do pool com concorrência; A4, que precisa do banco de produção).
  - **É a primeira spec em que a regra do desfecho (abaixo) foi aplicada desde o início.** Nenhuma afirmação sobre develop precisou de correção.
  - **Mas a leitura não previu quatro diferenças**, e a varredura e a conferência acharam as quatro:
    - relato vazio: o SDK JS recusa antes de enviar, e o Python enviava;
    - o `enum` do `z.enum` sem repetidos;
    - o `enum` com índices numéricos primeiro;
    - `TypeError` na resposta nula da pergunta raiz.
  - Três dessas estavam no **módulo ia, já mergeado** (`43e2b43`). **Acertar o que se afirma não é o mesmo que afirmar tudo:** marcar (lido) protege contra o erro de desfecho, e só a execução acha o que ninguém pensou em afirmar.
- **Achados A1 a A3 confirmados por execução:**
  - A1: o texto de fallback fala de opções que não existem;
  - A2: o log da rodada não conta a sumarização;
  - A3: id repetido leva a desambiguar entre o candidato e ele mesmo.
- **Verificação por mutação:** 19 de 19.
- **Ambiente da conferência:**
  - pnpm 12.14.0 (a captura da #209 usou 12.10.1) e lockfile congelado;
  - instalação sem `--ignore-scripts`, o que não muda nada, porque o `allowBuilds` de develop bloqueia o build do esbuild;
  - **worktree em caminho curto (`%TEMP%\m1157a6d`):** no scratchpad, o caminho até o `esbuild.exe` passava de 260 caracteres, o MAX_PATH do Windows.

- **Ponto para a spec do `api`: relato vazio no orquestrador.** Develop aceita `mensagem: ""` em `POST /atendimentos/orquestrador`. O SDK recusa a mensagem vazia, a classificação cai no fallback e a pessoa vai para `outros` (em produção, antes do #242, para `handoff_humano`) **sem classificação nenhuma**. A tradução reproduz isso. **O peso depende de uma pergunta ainda sem resposta: `mensagem: ""` chega a acontecer?**
  - Se a Tykhe valida antes de enviar, é caminho morto, e o registro vira nota de rodapé.
  - Se não valida, quem manda mensagem vazia vai para `outros` sem classificar, e o caso vira issue.
  - **Onde está a resposta:**
    - **contrato da Tykhe:** `docs/contrato-tykhe.md` não diz nada sobre `mensagem` vazia (conferido em develop @ `1157a6d`), então a resposta teria de vir da própria Tykhe;
    - **logs:** cada relato vazio deixa uma linha `[classificar] falha ao classificar (múltiplo)` com `err.message` igual a "Invalid message content: empty string. 'human' must contain non-empty content.". Contar essa mensagem no CloudWatch de produção mede o caso sem tocar em dado pessoal. A consulta exige acesso AWS autorizado.

- **Mudança de desfecho que chega sem decisão com o próximo release (#242).** Ela é maior que a pergunta do relato vazio:

  | Situação | Produção hoje (`main` @ `06f2157`) | Próximo release (develop @ `1157a6d`) |
  |---|---|---|
  | Relato não identificado | `handoff_humano` (`nao_identificado`): atendimento humano | `redirecionado` com `tipoCaso: "outros"`: orientação genérica da Tykhe ("Entendi. Vou te encaminhar para o atendimento de outros assuntos.") |
  | **Relato vazio** (`mensagem: ""`) | `handoff_humano` | `outros`, **sem classificação nenhuma** |
  | **Classificação que falha** (Bedrock fora, throttling esgotado, resposta sem ferramenta) | `handoff_humano` | `outros` |

  - **O que o #242 decidiu:** que o relato não identificado vai para `outros` (#225).
  - **O que ninguém decidiu:** o relato vazio e a falha da classificação também viram "não identificado" (`ids: []` no fallback do ia) e caem nessa regra junto. Hoje essas pessoas chegam a um atendente; depois do release, recebem orientação genérica.
  - **A falha da classificação é o padrão da #196, da #232 e da #239:** falha de infraestrutura que vira desfecho de negócio.
  - **Evidência:**
    - o grafo terminando em `nao_identificado` com o relato vazio e com a classificação sem ferramenta foi **executado** na conferência diferencial (cenários `mensagem_vazia` e `classificar_sem_ferramenta`);
    - o que a rota faz com isso em `main` e em develop foi **lido** (`rotas/orquestrador.ts` das duas branches), não executado.
  - **Não é questão da migração:** a tradução reproduz develop. Se a contagem mostrar que acontece, vira **issue de produto**, porque é mudança de desfecho chegando sem decisão. A consulta de contagem está pronta no comentário da #208.

### O que falta para mandar para teste

**Para ir a teste, faltam dois módulos: o orquestrador (#244) e o `api`.** O grafo do orquestrador **não tem porta de entrada HTTP sozinho**. A rota `POST /atendimentos/orquestrador` vive no módulo `api`, junto com:
- o `thread_id` `orquestrador:<chatId>`;
- os desfechos `redirecionado` (com `tipoCaso`) e `handoff_humano`;
- os logs `orquestrador_*`;
- a entrega ao fluxo escolhido com os tokens;
- o bridge do WhatsApp.

O mesmo vale para os fluxos já mergeados: `POST /atendimentos` e as respostas também estão no `api`. **Com o orquestrador mergeado, o grafo funciona e tem testes, mas ninguém de fora consegue chamá-lo.** O teste de ponta a ponta, com a Tykhe ou o WhatsApp, começa depois do `api`.

**Atualização (2026-10-17):** o PR 1 do `api` (#246) dá porta HTTP à rota do orquestrador e à criação de atendimento. As respostas e o bridge vêm no PR 2.

### Pendência fora do orquestrador: lista de parentescos nova (#212)

Decisão de produto do Ícaro (2026-10-16): a lista passa a ter 8 valores, alinhados ao SIPEN. **É mudança de comportamento, não tradução.** Ela entra **em develop primeiro**, num PR próprio, e depois vem para a `migration` em commit próprio, como o #226 e o #242. Na `migration`, muda o módulo fluxos, já mergeado, e os testes que esperam "Ex-esposo(a)". Fica para depois do orquestrador, por prioridade do Ícaro.

## Módulo api (#246)

Dois PRs (spec 07, D-4). Resultado completo do PR 1 na seção 10.1 da spec 07.

- **PR 1:** pipeline na ordem do Fastify, autenticação, os sete formatos de erro, serialização pelo schema, log de requisição, `/health`, `GET /fluxos`, `POST /atendimentos`, `POST /atendimentos/orquestrador`, `/docs` e o guia [`docs/rodar-localmente.md`](docs/rodar-localmente.md). **Com ele, o orquestrador tem porta HTTP**, e o Ícaro consegue subir a API e ver o `flowId` escolhido. Ainda não dá para continuar a conversa.
- **Fixtures:** 31 das 50 conferidas byte a byte no PR 1; as 19 de `GET /atendimentos/:chatId`, `POST /atendimentos/respostas` e `/webhook/whatsapp` ficam para o PR 2.
- **Conferência diferencial: 343 cenários**, 322 idênticos. Os 21 restantes são: 1 artefato do httpx (idêntico por ASGI cru), 1 efeito da decisão 1 do fluxos, 2 de #210 e 17 da proposta D-5.
- **Mutação:** 29 de 31 pegas, e as 2 que passam são equivalentes.
- **Três achados da tradução, corrigidos:**
  - o `resume` sem pergunta pendente rodava o grafo do começo no Python;
  - um corpo que não é UTF-8 era aceito no Python e dá 400 em develop;
  - um `AWS_PROFILE` inexistente impedia a API Python de subir; em develop, ela sobe e cai no fallback.
  
  **Os dois últimos só apareceram ao testar o guia numa pasta limpa** (técnica registrada abaixo).
- **D-5, aceita em 2026-10-17:** `dadosConhecidos.tokensGastos` fora do formato. Develop zera ou corrompe a contagem em silêncio e responde 200; o Python falha mais cedo e mais alto, com 500. Está na tabela "Divergências aceitas".
- **Divergência registrada:** as linhas de subida são do uvicorn, e não do Fastify. Nenhum painel as consulta.
- **PR 1 mergeado na `migration` em 2026-10-18** (#247, merge `23b63e3`). O guia foi conferido de novo em pasta limpa, já na `migration`, em 2026-10-19.
- **PR 2 (2026-10-19), na branch `refactor/246-api-python`:** `GET /atendimentos/:chatId`, `POST /atendimentos/respostas` com o TTL e o 500 do `resume=""` (D-2), e o bridge do WhatsApp. Resultado completo na seção 10.2 da spec 07.
  - **As 50 fixtures** conferidas byte a byte, com as linhas de log; **os 74 testes de develop** traduzidos.
  - **O roteador do Fastify foi reproduzido** sobre o caminho bruto, e não sobre o caminho que o uvicorn decodifica: `decodeURI` sem os reservados, o parâmetro com os reservados decodificados, `FST_ERR_BAD_URL` e `FST_ERR_MAX_PARAM_LENGTH` sem log, e a query do `fast-querystring`.
  - **Conferência diferencial: 313 cenários**, comparando também as linhas de log de cada cenário: 302 idênticos. Os 11 restantes são HEAD de erro do roteador em que o `inject` devolve corpo e uma conexão HTTP real de develop não. Foi conferido, e o Python faz como o servidor real.
  - **Mutação:** 27 de 28 pegas, e a que passa é equivalente nos grafos de hoje.
  - **Guia, seção 5.1 (responder e consultar),** testado em pasta limpa.
  - **PR #250 aberto em 2026-10-19; CI verde** nos jobs `test` e `imagem` (run `39279987284`: `ruff`, `ruff format --check`, `mypy` em 129 arquivos, 932 testes na suíte padrão e 23 com Postgres). Mergeado em 2026-10-19 (merge `0bd610d`), com a confirmação do usuário; #246 fechada à mão, branch apagada. **Com ele, o api está completo:** dá para testar por HTTP o fluxo inteiro (classificar, criar, responder às perguntas até a conclusão e consultar o atendimento), e não só a classificação.
- **Achados do teste do modo B (2026-10-19), registrados em issue:**
  - **#248:** falha ao chamar o Bedrock vira "não identificado", sem alerta (repetição da #200);
  - **#249:** com o catálogo de 9 opções do #242, causa trabalhista e BPC/LOAS perdem a orientação "não atuamos, procure…", com prazo antes do próximo release;
  - **credencial de `aws login`:** exige `botocore[crt]`, agora no grupo `dev` (`f582150`).

## Módulo scripts (#252)

Spec 08 (`docs/migracao/specs/08-scripts.md`), aprovada em 2026-10-19. Fonte: develop @ `1157a6d`. Tradução feita em 2026-10-19 e 2026-10-20: a extração dos 74 registros, o seed e a coleta.

**Conferência contra develop (2026-10-20): 64 cenários, 62 idênticos.** Os dois crawlers rodam como processo, contra o mesmo Verde falso por HTTP, e a comparação cobre o stdout (com o log pino), o stderr, o código de saída, as chamadas ao Verde na ordem e o que foi gravado. Os 2 restantes são o texto do erro do parser de JSON (V8 contra Python), a divergência aceita na D-4. A primeira rodada parou no 32º cenário porque o sistema passou a recusar a criação de processos (e o Git Bash da máquina perdeu o `usr\bin\bash.exe`); a segunda rodou os 33 restantes com pausa entre eles e gravação a cada cenário.

**Mutações:** 6 de 6 na extração. No seed e na coleta, 22 de 23 nos testes de unidade, e a restante (`ON CONFLICT DO NOTHING`) é pega pelo teste com Postgres no CI. A 1ª rodada tinha pegado 19: três passavam **por falta de caso, e não por ausência de divergência**. `[]` e `{}` são verdadeiros no JS e falsos no Python, e os testes só usavam `"false"` e `0`, que coincidem por acaso. E a fronteira da profundidade só era conferida pela mensagem, que é a mesma com `>` e `>=`. Lição para os próximos módulos: na varredura de verdade do JS, incluir sempre lista e objeto vazios, e numa fronteira testar o valor exato dos dois lados.

**O ponto que não existe em nenhum outro módulo:** os 74 fluxos planejados do seed são **transcritos**, e não traduzidos. Uma palavra-chave perdida não quebra teste nenhum. A verificação tem dois caminhos independentes:
- o arquivo `.ts` de develop entra como fixture, com o id do blob git conferido no teste (`265f1df…`);
- o Node extrai o JSON; um leitor próprio em Python lê a fixture;
- o teste compara 74 ids únicos, o mesmo conjunto, o total de 1.744 palavras-chave e cada registro campo a campo.

**Decisões (aprovadas em 2026-10-19):**
- **D-1:** os 74 registros em `scripts/dados/fluxos_planejados.json`.
- **D-2:** os scripts rodam com `uv run python scripts/<nome>.py`, fora do pacote e da imagem.
- **D-3:** `logs-prod.sh` chama `npx --yes pino-pretty@13.1.3`. **Condição:** o script verifica antes do laço `node`, `npx`, o download do `pino-pretty` e `aws`, e diz o que falta, em vez de falhar com "command not found". Ferramenta de diagnóstico não pode falhar de forma obscura no meio de uma investigação.
- **D-4:** num JSON inválido do Verde, a mensagem de erro sai no texto do Python, e não no do V8.

**Achados:**
- **B1 → #251:** a coleta apaga a árvore da categoria sem transação e sai com código 0 quando falha. É o padrão da #196 numa ferramenta de manutenção. Aberta antes da execução, por decisão: o comportamento está no código. **Corrigido em 2026-11-18 (decisão da Nicole):** a varredura fica em memória, as categorias que deram certo trocam de árvore numa transação só no fim (`substituir_arvores` em `perguntas_db.py`), a categoria que falha fica com a árvore anterior e o script sai com código 1. A conferência gravada (`tests/fixtures/scripts/conferencia-coleta/`) passa a divergir de develop de propósito nos cenários com falha: o banco e o código de saída.
- **B2:** o seed sobrescreve toda edição por SQL em `fluxos_planejados`. **Colide com a #249:** corrigir `mensagem_fixa` só no banco some no próximo seed. Registrado na #249. **Issue própria: #253** (`[TECH]`, aberta em 2026-10-19 por decisão do usuário): qual é a fonte do dado. A #249 e a #253 se referenciam. **Corrigido em 2026-11-18 (decisão da Nicole): o arquivo vale.** O seed compara o banco com o arquivo antes de gravar e, com diferença, mostra cada registro e coluna e não grava nada; `--force` sobrescreve de propósito. A gravação passou a ser uma transação só. A #249, se mexer em `mensagem_fixa`, leva a mudança ao JSON por PR. **Aposentada no mesmo PR:** a conferência do JSON contra o `.ts` de develop (`tests/scripts/test_seed_extracao.py`, a fixture `seedFluxosPlanejados-1157a6d.ts`, o leitor `leitor_literal_ts.py` e o `extrair_seed.mjs`), que impedia a mudança de dado que a regra pede. A transcrição de 18/10 foi conferida por ela e continua registrada na spec 08; `tests/scripts/test_seed_dados.py` confere o próprio JSON.
- **B3:** `logs-prod.sh` descarta o stderr do `aws`; credencial vencida fica em silêncio. A ausência do `aws` entra nas checagens da D-3; o resto fica para decisão.
- **B4:** a palavra-chave `"sofri preconceito` (planejado "direitos e diversidade") tem uma aspa solta em develop. Achado pelo leitor estrito da extração. Reproduzido; cosmético, sem issue.
- **B5 → #255:** importar os fluxos inicializa o checkpointer (o ponto 1 da #208, em develop). Nos scripts: uma linha de log extra, as tabelas de checkpoint criadas no banco de destino e a morte sem o próprio prefixo de erro, antes das guardas. A fundação Python já tinha desfeito o acoplamento, então os scripts Python reproduzem o efeito com uma chamada explícita.

**Busca vetorial do orquestrador: traduzida e conferida, mas não em uso em produção (#256).** Quem avaliar a confiança da migração precisa saber que esse trecho não foi exercitado em execução real.
- **Por que não roda:** com o catálogo de 9 opções do #242 e `k` 10, `buscar_candidatos` devolve o catálogo inteiro sem calcular embedding. Executado em 2026-10-20: 0 chamadas ao Bedrock nos dois lados. O boot ainda indexa as 9 descrições (lido).
- **O que foi conferido:** por leitura, o modelo, as dimensões (1024), o cast `::vector`, o `k` e o SQL de ordenação do pgvector. Executado contra um Bedrock falso, com a flag `ORQUESTRADOR_INCLUIR_PLANEJADOS=true` (83 opções): o mesmo texto decodificado nas 84 chamadas, o mesmo modelo e os mesmos cabeçalhos, e os mesmos 10 candidatos na mesma ordem (busca em memória). O JSON do corpo difere só na forma (o JS compacto e em UTF-8 cru, o Python com espaço e escapes `\u`).
- **O que não foi exercitado:** a ordenação no pgvector, os vetores reais do Titan e a cobertura da busca. Se a #249 devolver os planejados ao catálogo, esse caminho passa a ser o primeiro filtro de toda classificação de uma vez; a #256 pede medir a cobertura antes.
- **A base rotulada virá do teste da equipe (decisão de 2026-10-22).** O guia de teste pede a quem testa que anote, nesta ordem: **antes de enviar**, para onde espera que a Maria mande; o relato; e, depois da resposta, para onde ela mandou (`docs/guia-teste-homologacao.md`, seção 6). Isso substitui a proposta de cerca de 130 relatos inventados. Anotar a expectativa antes da resposta tira dela o viés de ancoragem; a primeira versão pedia "discordo" depois de ver a resposta, e foi trocada no mesmo dia. Para quem ler o resultado: o rótulo é de uma pessoa só, e não de duas; a cobertura depende dos casos do guia; e cada relato roda uma vez ([registro na #256](https://github.com/dgd-dprj/maria-langgraph-pp/issues/256#issuecomment-6347329431)).

## Módulo documentacao (#258)

Spec 09 (`docs/migracao/specs/09-documentacao.md`), aprovada em 2026-10-20 com as decisões D-1 a D-5. Fonte: develop @ `1157a6d`.

**Primeiro, o que develop mudou (D-1):** os quatro commits de documentação de develop posteriores ao nascimento da `migration` (#229, #242, #234, #226) entraram num commit próprio, antes da reescrita (`814395b`).

**A reescrita descreve o repositório como ele passa a ser:** `README.md`, `CLAUDE.md`, `CONTRIBUTING.md`, `docs/` e `.claude/`. As referências históricas ficam (D-2): decisões datadas, incidentes e números de issue; trecho histórico que cita a versão TypeScript vai numa seção marcada `> **Registro histórico`.

**A verificação é executada, e não só lida:**
- `tests/test_documentacao.py`: links e caminhos citados existem; referência à versão TypeScript só em registro histórico; o conjunto de variáveis lidas pelo código é o da tabela do README (28: as 25 do código e as 3 do SDK da AWS).
- Os guias seguidos num clone limpo, no Windows (resultado na seção 10 da spec). O `docs/novo-fluxo.md` foi seguido de verdade, com um fluxo de exemplo numa branch descartável: os testes do fluxo passaram, e **a suíte quebrou em 12 testes que fixam o catálogo**, o que o guia não dizia (C7, decisão em aberto 6).

**`APP_ENV` (C4, decidido em 2026-10-20):** dois comportamentos, e não três. Só `test` muda alguma coisa; `development` e ausente são o comportamento de produção, em develop e aqui. O critério da #208 que pedia três foi corrigido.

**Diagramas (D-4):** o `orquestrador.png` desenha o relato não identificado como handoff, como antes do #242, também em develop (C1, registrado na #249). `orquestrador`, `padrao-comum-ia` e `mapa-modulos-ia` foram trocados por Mermaid no próprio doc. Gerar e gravar os PNGs novos no S3 é escrita na AWS e fica fora do módulo.

## Técnica a repetir nos próximos módulos: verificação por mutação

Um teste que passa prova que o código faz o esperado no caso testado. Não prova que o teste **pegaria** a tradução errada. Para cada divergência que a spec do módulo trata (o lugar onde a tradução ingênua muda o comportamento), aplique no código a versão ingênua, rode o teste correspondente e confirme que ele **falha**. Depois, restaure o código.

- Usado no módulo integracoes: redirect, prazo de conexão, `True` na query string, escape de URL, POST com o corpo lido dentro do retry (encaminhamento e apenado) e remoção recursiva de `None`. Os sete testes falharam com a mutação.
- **Se a mutação passar, examine a mutação antes do teste.** No integracoes, a primeira versão da mutação de `None` removia só no primeiro nível, e o `null` do teste estava aninhado. A mutação estava errada, não o teste. Corrigir o teste para "pegar" uma mutação mal escrita seria enfraquecê-lo.
- O script é descartável (não entra no repositório), mas a lista de mutações e o resultado vão para a issue ou para o PR do módulo.

## Técnica a repetir nos próximos módulos: varredura de pré-preenchimento

**Repetir no orquestrador e no api.** É o método mais produtivo que apareceu na migração: no fluxos, achou dois itens que nenhuma leitura pegaria (o `cadastroErro: null` no `cadastro_pessoa` mergeado e o `texto_template` de objeto e lista) e o D-1.

- **Como:** para cada canal que pode chegar de fora (hoje, o `dadosConhecidos` da Tykhe, #240), pré-preencha o canal com cada valor da lista `null`, texto (`"x"`), número (`0`, `7`), booleano (`true`, `false`), `{}`, `[]` e `""`. Rode o mesmo cenário em develop e no Python, com o mesmo Verde, e compare byte a byte as perguntas, os metadados, o que vai ao Verde e a exceção.
- **Por que funciona:** a leitura do código segue o tipo declarado, e a varredura testa o que o tipo não impede. As divergências da migração se concentram justamente aí: `null` × `undefined`, coerção do JS e `str()` contra template literal.
- **Tamanho no fluxos:** 495 dos 584 cenários da conferência diferencial (spec 05, seção 8.1).
- **Como na mutação:** o script fica fora do repositório, e a contagem e o resultado vão para o PR do módulo.

## Técnica a repetir nos próximos módulos: testar o guia de uso numa pasta limpa

**Vale tanto quanto a varredura e a mutação.** O guia de instalação e uso não é só documentação: executá-lo é parte da verificação.

- **Como:**
  - clone literal do repositório numa pasta nova;
  - os comandos colados do guia, sem ajuste;
  - o `.env` copiado ao pé da letra, inclusive os valores de exemplo;
  - os dois shells que o guia cita;
  - as credenciais da máquina escondidas, só para o processo.

  Confira cada resposta e cada linha de log que o guia promete.
- **Por que funciona:** os dois achados do PR 1 do api (#246) vieram dali, e **nenhum apareceria em teste**:
  - **Latin-1:** veio de um `curl` real no Git Bash do Windows, que entrega o acento em Latin-1. A conferência só mandava UTF-8 válido.
  - **`AWS_PROFILE`:** veio de copiar o `.env` ao pé da letra, com o perfil de exemplo, que não existe. Nenhum teste subia a API com um perfil errado.

  São **defeitos de uso**, e só a execução encontra.
- **Quando:** antes de abrir o PR de todo módulo que muda como a aplicação sobe, é configurada ou é chamada de fora. Depois de cada correção, o teste do guia roda de novo, da pasta limpa.
- **No PR:** o que foi testado, onde (sistema, shell, versões) e **o que não foi testado**, dito no topo do guia.

## Técnica a repetir nos próximos módulos: sondar a infraestrutura de develop

**Mesma classe da varredura de pré-preenchimento:** a varredura testa o que o tipo declarado não impede; a sonda testa o que a infraestrutura faz sem que ninguém tenha especificado.

- **O que apareceu no PR 2 do api (#246):** a sonda do roteador do Fastify contra develop mostrou comportamentos que nenhuma spec descrevia e nenhuma das 50 fixtures capturava:
  - `%2F` vira `/` dentro do `chatId`, depois de casar a rota;
  - um `%` malformado dá 400 `FST_ERR_BAD_URL` **sem nenhuma linha de log**;
  - um parâmetro com mais de 100 unidades UTF-16 dá 414;
  - num método sem rota, a URL malformada dá 404 só com a linha "not found".
- **Por que importa:** são comportamentos de infraestrutura (roteador, parser, servidor HTTP). O código da aplicação não os mostra, e a biblioteca Python equivalente faz diferente: o uvicorn decodifica o caminho inteiro antes do roteamento.
- **Como:**
  1. Listar as camadas que a requisição atravessa antes do handler (roteador, decodificação de URL, query string, parser do corpo) e as entradas de borda de cada uma: escapes malformados, reservados codificados, caixa, barras extras, tamanhos-limite, chaves repetidas.
  2. Rodar cada entrada contra o app real de develop e ler o código da biblioteca para entender a regra.
  3. Transformar cada entrada em cenário da conferência diferencial, com a resposta e o log.
- **Quando:** em todo módulo que recebe entrada de fora pela infraestrutura: rotas HTTP, webhooks, filas.

## Princípio: ferramenta de teste não é o sistema

**Divergência contra uma ferramenta de teste pede verificação contra o comportamento real antes de virar correção.**

- **O caso (PR 2 do api, #246):** 11 cenários da conferência divergiram porque, num HEAD que dá 404, 400 ou 414, o `app.inject` de develop devolve o corpo, e o Python não.
  - Aceitar a comparação teria levado o Python a reproduzir um artefato do `inject`.
  - Antes de corrigir, a resposta foi conferida numa conexão HTTP real com o servidor de develop. Ali, o corpo não vai: o Node descarta o corpo de toda resposta a HEAD.
  - O Python já fazia como o servidor real, e os 11 ficaram registrados como artefato, no teste de regressão e na spec 07.
- **A regra:** a conferência compara o Python com uma **observação** de develop, e a observação passa por uma ferramenta: o `inject`, um transporte de teste, um mock. Quando a divergência pode estar na ferramenta, observe develop pelo caminho que a produção usa antes de mudar o Python.
- **Sinais de que pode ser a ferramenta:** a diferença está em detalhe de protocolo (HEAD, cabeçalhos automáticos, codificação de URL, `content-length`), e não em regra de negócio. Ou a ferramenta pula uma camada que a produção atravessa.

## Padrão: arquivo novo que o build passa a precisar não é avisado por nada (2026-10-21)

**Mesma classe do princípio acima:** o CI passar não diz que a imagem constrói, assim como a ferramenta de teste não é o sistema.

- **O caso (PR #272, `fast-uri` em `develop`):** os `overrides` do `fast-uri` ficaram no `pnpm-workspace.yaml`, porque no pnpm 12 eles só valem ali (o campo `pnpm.overrides` do `package.json` é ignorado; conferido). O lock passou a registrar os `overrides`. Mas o `Dockerfile` da versão TypeScript copia só o `package.json` e o `pnpm-lock.yaml` nos estágios que instalam as dependências. Dentro da imagem, os `overrides` não existiam, e o `pnpm install --frozen-lockfile` falhava com `ERR_PNPM_LOCKFILE_CONFIG_MISMATCH`.
- **Por que nada avisou:** o CI do PR instala com o repositório inteiro, onde o arquivo existe, e não constrói a imagem. O CI passou. No merge, o job de testes do deploy do release passaria, o `docker build` falharia, e **a correção de segurança não chegaria a lugar nenhum**.
- **Como apareceu:** construindo a imagem localmente, como o deploy faz, antes do merge. A correção foi o `Dockerfile` copiar também o `pnpm-workspace.yaml`. Depois do merge, o deploy do release construiu a imagem e fez o deployment (run `39620973087`).
- **A regra:** toda mudança que mexe em configuração de build (lockfile, configuração do gerenciador de pacotes, arquivos que a imagem copia) **constrói a imagem antes do merge**, com o mesmo `Dockerfile` do deploy, e confere dentro dela as versões instaladas.

**Lacuna conhecida até o corte: o CI de `develop` não constrói a imagem.** O `ci.yml` de `develop` é o da versão TypeScript e só roda `typecheck` e `test`. O job `imagem` existe só no CI da Python, que roda em PR para a `migration`. **Até o corte, uma mudança que afete o build em `develop` passa despercebida pelo CI.** No corte, o `ci.yml` da Python, com o job `imagem` e os gatilhos de `develop` e `main`, substitui o atual, e a lacuna some.

**O mesmo padrão no teste `MANTER`:** a lista de nomes cobria o `package.json` e os lockfiles, e deixava passar o `pnpm-workspace.yaml`. O merge do #272 na branch do corte mostrou isso. A lista passou a incluir o `pnpm-workspace.yaml` e o `.npmrc`.

**O ponto cego é de desenho, e não de descuido.** Um teste feito para impedir que o Node volte enumera à mão o que é proibido (extensões e nomes de arquivo), então cobre só o que alguém lembrou. Se aparecer outro arquivo de configuração de Node (`.nvmrc`, `bunfig.toml`, `tsconfig.base.json`, um lockfile novo), o teste deixa passar outra vez, em silêncio. **Inverter a lógica seria mais seguro:** listar o que é permitido no repositório (extensões e diretórios de uma aplicação Python, mais as exceções de `MANTER`) e falhar com qualquer outra coisa. **Não foi invertido agora, por decisão de 2026-10-21:** fica registrado para quem mexer no teste depois.

## Padrão: afirmação sobre desfecho inferida do código, sem execução

Três vezes, uma afirmação sobre o que acontece com a pessoa atendida foi escrita a partir da leitura do código, e a execução mostrou outra coisa. **O padrão é inferir o desfecho a partir do código em vez de rodar.**

1. **#217, "conta como não":** a issue dizia que a resposta vazia na confirmação de TTL contava como "não". Ao rodar o LangGraph JS com `resume: ""`, o resultado foi `EmptyInputError` e 500, com o grafo parado na mesma pergunta (correção na #217, 2026-10-14).
2. **#232, a gravidade: afirmação feita em revisão e corrigida antes de virar texto publicado.** Numa revisão em conversa, durante a spec do subgrafos, a falha de infra no CEP foi avaliada como "de gravidade menor que a da #196". A avaliação foi corrigida ao se confirmar que, na #196, o RG não encontrado leva a handoff, e não a atendimento errado. O desfecho das duas é o mesmo: handoff desnecessário por falha de infra (spec 04, decisão 2). Por isso a primeira avaliação não aparece no repositório nem na issue. **Diferente dos outros dois casos, o erro foi pego antes de ser publicado.** A #232 mantém uma ressalva: o desfecho só converge se a falha durar o atendimento inteiro.
3. **`rg: null` no fluxos (#241):** o registro dizia que develop "pula a pergunta e consulta `""`" no Verde. A conferência diferencial mostrou que develop não consulta: `""` falha no formato e ele pergunta "O RG deve conter apenas números…" (spec 05, 8.2 item 3).

**Regra a partir daqui:** a afirmação sobre desfecho (o que a pessoa vê, o que vai ao Verde, como o atendimento termina) só entra em issue, spec ou registro depois de executada, ou marcada explicitamente como **inferida da leitura, não executada**.

## Aviso de processo: trabalho duplicado em paralelo, dois casos num só dia (2026-10-22)

**Dois casos em 2026-10-22, com 36 minutos entre eles. Com o segundo, deixou de ser um caso isolado.** Os dois aconteceram na mesma conta, e no segundo as duas aberturas ficaram a 18 segundos uma da outra.

- **Caso 1, 15:04 e 15:05 UTC: a mesma issue implementada duas vezes.** Duas sessões do Claude na conta do Ícaro implementaram a #288 sem que uma soubesse da outra. Uma rodava na nuvem (PR #289, branch `claude/project-thread-u8h56h`, 15:04 UTC). A outra rodava na máquina dele (PR #290, branch `feat/288-campo-destino`, 15:05 UTC). O #289 foi mergeado às 15:08. O #290 mudava as mesmas linhas e ficou em conflito.
- **A decisão do caso 1 (2026-10-22): fechar o #290 sem merge, apontando o #289.** O Ícaro já o tinha fechado às 15:18, e a Nicole confirmou. O resultado para a Tykhe era o mesmo nas duas versões, e resolver o conflito seria refazer por cima o que já estava no ar. O que só o #290 trazia, o mecanismo para campos novos na conferência contra as fixtures, virou a #294 (seção "As respostas gravadas são evidência").
- **Caso 2, 15:40 UTC: a mesma issue aberta duas vezes, com 18 segundos de diferença.** As #292 (15:40:37 UTC) e #293 (15:40:55 UTC), sobre o mesmo assunto (o `destino` de cada desfecho da pessoa presa), foram abertas pela mesma conta. A #292 foi fechada como duplicada da #293 às 15:41:21. *Não verificado* se foram duas sessões do Claude. Dezoito segundos é pouco para uma pessoa escrever uma issue com tabela de evidências, mas isso é inferência.
- **A justificativa do fechamento da #292 saiu errada.** O comentário de fechamento diz que a #293 foi "aberta minutos antes". Pelo GitHub, ela foi aberta **18 segundos depois**. A escolha de manter a #293 pode estar certa por outro motivo que o mesmo comentário dá (ela tem a tabela completa de desfechos e as labels), mas o motivo temporal registrado é falso. **Quando a justificativa de um fechamento também sai errada, quem reconstruir o que aconteceu depois não consegue separar o fato do que foi escrito sobre ele.** A correção foi registrada num comentário datado na #292.
- **Por que vai acontecer de novo:** uma sessão que recebe uma issue começa a trabalhar sem procurar branch, PR ou issue já abertos sobre o mesmo assunto, e nada no GitHub mostra que a issue está em execução. Quando mais de uma pessoa, ou mais de uma sessão da mesma pessoa, delega o mesmo trabalho, ele sai em dobro. **No caso 1, o conflito só avisou porque as duas versões mexiam nas mesmas linhas.** Duas implementações em arquivos diferentes poderiam entrar as duas, sem aviso nenhum.
- **O custo é de quem delega:** trabalho em dobro, PR em conflito, issue duplicada e registros que outra pessoa precisa conferir.
- **Cuidado sugerido, a levar ao Ícaro (2026-10-22), ainda não adotado como regra:** antes de delegar ou começar uma issue, procurar PR e branch com o número dela (`gh pr list --search "<número>" --state all` e `git ls-remote --heads origin "*<número>*"`). Antes de abrir uma issue, procurar issue aberta sobre o mesmo assunto. Ao começar, marcar a issue como em execução (responsável no GitHub ou comentário).

## Melhorias registradas, fora do escopo

- **Validação da saída estruturada da IA:** [#212](https://github.com/dgd-dprj/maria-langgraph-pp/issues/212), em dois passos (primeiro só medir, depois validar).
- **Mensagem interna no 500:** [#210](https://github.com/dgd-dprj/maria-langgraph-pp/issues/210). **Motivo no 400 de validação:** [#211](https://github.com/dgd-dprj/maria-langgraph-pp/issues/211).
- **Contagem de tokens em subgrafo: [#230](https://github.com/dgd-dprj/maria-langgraph-pp/issues/230).** A soma se compõe. Com a semente 150, o resultado é 300 com um subgrafo (2×), 450 com o aninhado (3×) e 900 com identificação seguida de cadastro (6×), medido em develop e no LangGraph Python. O custo registrado de violência doméstica com cadastro é 6× o real, e o fator muda de fluxo para fluxo. A tradução reproduz o comportamento; a correção vem depois, na base em Python.
- **Endereço do cadastro não chega à Tykhe: [#231](https://github.com/dgd-dprj/maria-langgraph-pp/issues/231).** O encaminhamento não é afetado.
- **Falha de infra no CEP vira "não encontrado": [#232](https://github.com/dgd-dprj/maria-langgraph-pp/issues/232).** É o mesmo mecanismo da #196.
- **Subgrafos (achados A4 a A6 da spec):**
  - "Confirma que seus dados são: você?" quando o Verde não traz o nome;
  - nenhuma validação de CPF, data de nascimento, CEP ou UF;
  - `respostaEhSim` copiada em 4 arquivos, enquanto o complemento normaliza sem NFD.
- **Retry de POST ao Verde:** develop reenvia os POST em 5xx e em timeout antes dos cabeçalhos. O `POST /encaminhamento/encaminhar` não tem proteção contra duplicidade (o Swagger do Verde não documenta chave de idempotência). Não retentar o encaminhamento depois de enviado, ou consultar antes de reenviar.
- **Consolidar os cinco pools Postgres** em um.
- **Consolidar as instâncias do `ChatBedrockConverse`**: hoje uma por módulo de IA.
- **Caracteres invisíveis literais no código-fonte:** um BOM literal no `pipeline.py` foi trocado pelo escape `"﻿"` (#246). Outros continuam em arquivos de teste antigos. Em `_js.py` são intencionais, mas o escape deixaria isso visível na revisão.
- **Alerta do token do Verde:** o `verificar-token-verde.yml` falha todo dia por causa do token de release, e com isso deixou de alertar. Separar prod e release em execuções distintas.

## Prazos: a conexão com o banco e as chamadas ao Verde são assuntos diferentes

Trocar um prazo pelo outro é o mesmo erro do padrão "parâmetro com nome familiar e semântica diferente" (comentário 12 da #208). Registro de 2026-10-20, depois de uma confusão na investigação do B5 (#255): um valor de 10 s, usado só numa sonda descartável para não esperar 120 s, foi relatado sem dizer de onde vinha.

**Conexão com o Postgres. Requisito: banco fora do ar falha rápido.**

| Prazo | Valor | Onde | Situação |
|---|---|---|---|
| Espera de quem pede conexão ao pool | 120 s | `src/maria/shared/pool.py` (`ESPERA_POR_CONEXAO_S`) | **Decisão 5, fechada em 2026-10-20 (correção de migração, #268).** Com a conexão recusada, o erro agora chega a quem espera na hora, como no `pg` (`PoolComoPg`). O prazo de 120 s continua limitando o que nenhum dos dois devolve sozinho: o pacote descartado (no Linux, o `pg` errou em 21 s) e o pool cheio |
| Abrir a conexão (`connect_timeout` do libpq) | ausente | conexões diretas, fora do pool: o `CREATE SCHEMA` do checkpointer no boot (`shared/checkpointer.py`), o seed e as fixtures de teste | Igual ao `pg` de develop, que também não tem prazo por padrão (`connect_timeout: 0`, `pg/lib/defaults.js:78`). No Linux, a conexão recusada falha na hora; um pacote descartado espera o prazo do TCP do sistema. **No Windows, o libpq não percebe a conexão recusada e espera sem limite** (medido: `socket` puro recusado em 2,1 s, `psycopg.connect` preso por mais de 150 s; numa rodada de mutações do seed, a conexão direta a uma porta fechada levou 2 min 10 s até o teste falhar): afeta só o desenvolvimento local. **Não é o prazo do pool:** são conexões que não passam por ele |

**Chamadas HTTP ao Verde. Requisito: o Verde lento não vira "não encontrado" (#196).**

| Prazo | Valor | Onde | Origem |
|---|---|---|---|
| Total de cada tentativa, inclusive a leitura do corpo | 30 s | `src/maria/integracoes/verde.py:55` (`TIMEOUT_VERDE_S`), aplicado com `asyncio.timeout_at` em `:170`, `:176` e `:188` | #196: um RG real voltou "não encontrado" com o Verde de homologação levando 13,5 s e o prazo antigo de 20 s |
| Abrir a conexão TCP | 10 s | `src/maria/integracoes/cliente_http.py:34` (`connect=10.0`) | `connectTimeout` do undici, medido no módulo integracoes. Corre dentro dos 30 s, e não no lugar deles |
| Total de cada chamada do script de coleta | 20 s | `scripts/coletar_arvore_perguntas_verde.py` (`TIMEOUT_MS`) | Reproduz o script de develop, que a #196 não alterou. Mesmo risco da #196 numa ferramenta de manutenção (ver #251) |

## Plano de corte: a troca de versão no release (combinado em 2026-10-20)

> **Corrigido em 2026-10-20, no fim do dia: não há release em uso.** O Ícaro informou que não usa o release, e a validação deixa de depender dele. O texto abaixo, escrito antes da informação, fica como estava. Valem as observações:
> - **O release está parado.** O token do Verde no segredo dele venceu em 04/10, e ninguém o usa. O deploy automático dele continua acontecendo (houve um em 2026-10-20, 17:31, com o #254 do Dependabot), mas não serve de validação.
> - **O endereço que o fluxo de teste da Tykhe chamava** (`d2urkrsd5u4rck.cloudfront.net`) continua sendo o release pela evidência (o `tipoCaso` do #242 no `/docs/json`). Se a Tykhe usada de verdade chama a produção, o merge da `migration` em `develop` não muda o que a Tykhe vê; a troca que importa é a de `main`, e a linha de base, o roteiro e a troca da chave de API passam a ser da produção. **A confirmar com o Ícaro, antes do merge.**
> - **O teste em homologação passou a ser local:** as duas versões rodando na máquina de desenvolvimento, contra o Verde de homologação, com o token e o client id de teste (válidos até 29/10). Ver a seção "Teste local contra a homologação do Verde".

## Módulo corte (#268)

Leva a `migration` para `develop`. O PR #267 (`migration` → `develop`) foi aberto em 2026-10-20 e **só é mergeado depois da linha de base do roteiro de 4 casos, no ambiente que a Tykhe usa de verdade** (a confirmar). **Corrigido em 2026-10-21:** o merge foi feito antes dessa linha de base (ver abaixo).

**Merge em `develop`: feito em 2026-10-21, às 19:47 UTC, pelo Ícaro** (`icaroeduardo-lab`), com merge commit (`252ce8a`).
- **Foi feito sem a linha de base pela Tykhe.** O roteiro de 4 casos não foi rodado pelo fluxo da Tykhe na versão TypeScript antes do merge. A comparação que existe é a linha de base pela API local, nas duas versões: a parte fixa e a IA, idênticas. A comparação pela Tykhe passa a ser só contra a versão Python, sem a referência TypeScript gravada.
- **Antes do merge:** o #262 e o #263 (Dependabot, só `pnpm-lock.yaml`) foram mergeados em develop às 19:24, ao contrário da decisão de fechá-los depois do corte. Isso deixou o #267 com conflito, resolvido mantendo o lockfile apagado (PR #275, e o #276, duplicado, sem arquivos). **A árvore de develop depois do merge é idêntica à da `migration`** (mesmo tree `1bd5500`).
- **Primeira subida da versão Python em ambiente real (release, task `03affdb9`, 19:49:25 UTC):** `[checkpoint] PostgresSaver conectado`; as tabelas `atendimentos`, `perguntas`/`assuntos_verde`/`flow_assuntos`, `fluxos_planejados` e `fluxo_embeddings` (pgvector) prontas; o catálogo de embeddings reindexado; e `Application startup complete`. **Nenhum aviso nem erro:** 38 linhas, todas de nível 30. O envelope é o do pino de develop (`hostname`, `level` numérico, `msg`, `pid`, `time` numérico; `req` com `host`, `method`, `remoteAddress`, `remotePort` e `url`; `res` com `statusCode`; e `reqId` e `responseTime`). O serviço ficou estável às 19:51, com 0 falhas, e as 14 checagens de saúde (`GET /health`) responderam 200.
- **Depois do merge:** o #277 (Dependabot, `certifi` no `uv.lock`), o primeiro do lado Python, foi mergeado às 19:51 e disparou outro deploy. A segunda subida (task `8d1ffcc4`, 19:53:51 UTC) saiu igual à primeira: as mesmas linhas, 34 de nível 30, nenhum aviso nem erro. O serviço ficou estável às 19:55, com 0 falhas.
- **Roteiro de 4 casos na versão Python, pela API, no release (2026-10-21, executado pelo Ícaro): a parte fixa bateu nos 4.** **Corrigido em 2026-10-21:** o roteiro conferiu a classificação e a entrada nos fluxos, e não os fluxos. No release, violência doméstica está conferida só até a 1ª pergunta ("Você é a vítima?", e o caminho do Não), e pessoa presa só até a entrada. O resto dos dois fluxos (CPF, consulta ao Verde, cadastro, órgãos e encaminhamento) fica para o teste da equipe, que precisa percorrê-los inteiros (`docs/guia-teste-homologacao.md`). É a primeira conferência fora da máquina local, com a IA real. **Não é a linha de base pela Tykhe que o critério da #268 pedia:** as chamadas foram feitas direto na API, sem o WhatsApp e sem o fluxo da Tykhe, e só na versão Python. A chave de API foi lida para a memória do processo, sem ser impressa nem gravada. Nada mudou na AWS nem no repositório.
  - Caso 1 (violência doméstica): 200, `em_andamento`, fluxo `cabb2495…`, com a pergunta "Você é a vítima de violência doméstica?" e as opções Sim e Não.
  - Caso 2 (redirecionado): 200, `redirecionado`, `tipoCaso` = `novo-processo`, com a mensagem de encaminhamento esperada. É o mesmo resultado de 19/10, e o defeito da #249 continua.
  - Caso 3 (desambiguação): a 1ª resposta voltou sem `flowId`, com uma pergunta de esclarecimento; a 2ª, no mesmo chat, levou ao fluxo de pessoa presa (`3df874f2…`). O texto da pergunta é gerado pela IA, então não há linha de base escrita para ele. O que se confere é a pergunta aparecer e a 2ª resposta convergir.
  - Caso 4 (até o fim): respondendo que não é vítima, voltou `handoff_humano` com o texto exato. Uma mensagem a mais no mesmo chat devolveu 409 ("atendimento já foi concluído"), como em develop.
  - **O log do release confirma, só com contagens desde as 19:49 UTC:** 3 `orquestrador_fluxo_identificado` e 3 `atendimento_criado`, 1 `orquestrador_redirecionado`, 1 `orquestrador_pergunta_enviada`, 1 `atendimento_finalizado`, nenhum aviso nem erro e **0 `verde_chamada`**.
- **Lacunas do roteiro:**
  1. **O Verde não foi exercitado.** Nenhum caso do roteiro chega a uma consulta: o caso 1 para na pergunta "Você é a vítima?", e o caso 4 termina em handoff. **O token vencido no segredo do release continua sem aparecer**, e a primeira consulta de pessoa presa ou de violência doméstica vai falhar até o token válido ser gravado. Para confirmar, é preciso um caso que vá até uma consulta, depois da gravação do token.
  2. **O caminho pelo WhatsApp e pelo fluxo da Tykhe não foi testado**, incluindo a correção da ordem das condições no fluxo (o "Falha" do caso 2).
  3. **O limite de 5 respostas na desambiguação não foi testado no release**, porque o roteiro não pede. Ele está coberto por teste automatizado (`test_4_ambiguidade_ate_a_quinta_rodada_e_depois_nao_identificado`).
  4. **A chave de API não foi trocada.** O roteiro usou a chave atual, e a troca segue pendente.
- **Atendimentos de teste no release:** o roteiro deixou 4 atendimentos gravados, nos `chatId` **`conf-b2810080-c1`, `conf-b2810080-c2`, `conf-b2810080-c3` e `conf-b2810080-c4`**, com os relatos inventados do roteiro e nenhum dado real. Eles ficam na tabela `atendimentos` e no `checkpoint_py` do release, e **entram nas contagens do painel do Grafana**. Quem olhar o painel precisa saber disso. Para tirá-los de uma consulta: `WHERE chat_id NOT LIKE 'conf-b2810080-%'`.
- **Pendências:** o token do Verde no segredo do release continua vencido. A primeira consulta de pessoa presa ou de violência doméstica vai falhar até o Ícaro gravar o token válido e fazer o deploy. Também falta trocar a chave de API.
- **Corrigido em 2026-10-26: o token do release ficou vencido 19 dias sem ninguém notar** (de 04/10, 11:57, a 23/10, ~10:40), porque ninguém usa o release: a equipe testa na `main`. Desde 23/10, o token gravado está válido até 23/11, às 10:34 (*executado*: verificação diária de 26/10, execução `40374463138`, "token saudável, expira em 27,8 dias"), e a renovação automática cobre o release. **A prioridade muda:** manter o token do release deixa de ser urgente e vira **pré-requisito de quando alguém for testar lá**: antes de usar o release, conferir a validade na verificação diária do dia.

**Produção em Python: `main` recebeu `develop` em 2026-10-23, e o serviço `api` estabilizou às 12:33 (Brasília).** É a última etapa da troca de versão.
- **O merge:**
  - release #310 (`develop` → `main`), aberto pelo Ícaro;
  - aprovado pela Nicole, depois da mudança na proteção de `main` (#214, seção "Branches, ambientes e proteção");
  - merge do Ícaro às 12:28:42, com merge commit (**`15fd757`**). O `main` anterior, ainda TypeScript, é o `06f2157`, de 2026-10-01.
- **O deploy:** `deploy-prod.yml`, run `39978612911`.
  - Os testes passaram, a imagem `latest` foi publicada, o serviço foi forçado a trocar e estabilizou. A tag `v1.1.0` foi criada às 12:33.
  - O primeiro container Python subiu às 12:30:33, e o que ficou no ar subiu às 12:31:01.
  - A última requisição do container TypeScript, que rodava desde 2026-10-20, foi às 12:31:55.
  - A métrica de deploys do ECS voltou a 1 às 12:33.
- **O incidente de 22 e 23/10 fechou com a troca:** o primeiro sucesso do Verde veio às 12:34:25, depois de cerca de 23 horas de recusas do token (#308). A troca resolveu o sintoma, e não a causa, que é a #316: a renovação automática do token não confere se o container novo subiu.
- **As primeiras duas horas** (12:30 a 14:45, só contagens do CloudWatch):
  - **o Verde:** 49 consultas, 43 com sucesso e 6 "não encontrado" (400, 404, 422). **Nenhuma recusa de token nem erro 5xx.** As 4 recusas registradas às 12:30 são do container TypeScript, antes da troca;
  - **os atendimentos:** 30 iniciados e 21 encerrados, com os desfechos na proporção de antes do incidente;
  - **a API:** nenhuma resposta 5xx.
- **Conversas cortadas pela troca:** 4. Elas receberam o tratamento da #270 (`atendimento_sem_checkpoint`, 409 `expirado`, com texto próprio) entre 12:31 e 13:40.
- **O que a troca não teve, do que este documento previa:** a linha de base do roteiro de 4 casos pela Tykhe, na versão TypeScript (seção "A janela", item 4). Ela nunca foi feita, nem no release nem em produção. A comparação disponível é a da API local nas duas versões e a das fixtures de contrato.
- **A premissa "nenhum ambiente atende cidadão"** (seção "A janela", registrada em 2026-10-22) **foi questionada em 2026-10-23.** Os padrões de uso do `api` nos logs parecem de uso real:
  - curva de horário comercial;
  - conversas curtas;
  - cerca de 2.500 conversas distintas em 30 dias.

  A pergunta está com o Ícaro e a Tykhe. Até a resposta, as conversas cortadas e o incidente devem ser lidos como possivelmente de pessoas reais.
- **O que continua aberto na #268:**
  - a troca da chave de API;
  - a decisão em aberto 1 (major do Postgres de produção);
  - o teste da equipe pelos fluxos inteiros;
  - o critério da linha de base.
- **Rollback:** reverter o merge `15fd757` em `main` volta a imagem para a versão TypeScript. O que acontece com o histórico está em "O histórico num rollback".

**O que entrou em develop desde a base (`4e695f2`), e onde está na `migration`:** #226 (`2403bab`, módulo fluxos), #229 (`814395b`), #234 (`respostas.py`, PR #250) e #242 (PRs #245, #247 e #250), todos já na `migration`. O #254 (Dependabot) não se aplica, porque mudou só o `pnpm-lock.yaml`. A única mudança de develop que faltava, o painel `observabilidade.json` do #242, entra pelo merge, e os 3 eventos que ele filtra existem no código Python.

**Merge de develop na branch do corte, resolvido (2026-10-20):**
- 16 conflitos: 3 de documentação, resolvidos com a versão da `migration`, que já contém o texto de develop; e 13 de modificação contra remoção (`pnpm-lock.yaml` e 12 `.ts`), que continuam apagados.
- **Achado: 4 arquivos `.ts` entravam sem conflito nenhum.** Develop os criou depois da base, e o git os deixava preparados para o commit sem avisar: `tiposTykhe.ts`, `respostaSimNao.ts` e dois testes. Foram apagados.
- **`tests/test_sem_typescript.py`:** falha com qualquer `.ts`/`.js`, `package.json`, lockfile ou `tsconfig` no disco fora da lista `MANTER` (os 2 hooks do Claude Code e as 7 fixtures de evidência), e com item de `MANTER` que não existe mais. É o que impede o "nenhum arquivo TypeScript" de virar falso em silêncio depois de um merge mal resolvido. Mutações conferidas: o `.ts` sobrevivente de volta e um `package.json`.
- Depois da resolução, a branch difere da `migration` só no `observabilidade.json`, e a simulação do merge em `develop` sai sem conflito.

**`ci.yml`:** os gatilhos de PR para `develop` e `main` voltaram; `migration` fica até o fim do corte.

**Decisão 5 fechada como correção de migração** (seção "Decisões em aberto").

**Decisão 3 (conversas em andamento no corte): corrigir antes do corte, na #270 (melhoria sobre develop, 2026-10-21).**
- **O problema, executado num Postgres local:** depois da troca, a conversa em andamento recebia 409 com status `concluido` e a mensagem de sucesso do fluxo ("Show! Já confirmei os dados da pessoa presa. Vou seguir com o encaminhamento…"), sem que nada tivesse acontecido. A pessoa vai embora achando que foi atendida.
- **É herdado:** com o checkpoint apagado, a versão TypeScript responde igual (controle executado). O corte transforma o caso raro em evento de massa.
- **A correção:** na rota de respostas, um atendimento sem checkpoint (nenhum valor nem nó pendente) passa a ser tratado como expirado. Reaproveita o contrato que o TTL já usa: 409 com `status: expirado`. A mensagem tem texto próprio, porque não é inatividade; o desfecho vai para a `atendimentos` (`expirado`, `sessao_expirada`), e o log tem o evento `atendimento_sem_checkpoint`, para contar quantas conversas o corte atingiu.
- **Escopo:** só quem vem pela Tykhe, cujo `chatId` persiste. O bridge do WhatsApp guarda as conversas em memória e abre um atendimento novo depois do reinício.
- **Pré-condição, com o usuário:** conferir se a Tykhe grava o corpo do 409 nas variáveis. Se não gravar, a resposta passa a ser 200.

## Teste local contra a homologação do Verde (desde 2026-10-20)

Substitui o "teste em homologação" pelo release, que não está em uso.

- **Como:** `teste-tykhe/verde_homolog_duas_versoes.py` (fora do repositório) sobe a versão TypeScript (develop @ `1157a6d`) e a Python, uma de cada vez, e roda os mesmos cenários pela API nas duas. O Verde fica atrás de um **proxy local que só deixa passar GET e o `POST /apenado`** (consulta por RG) e recusa qualquer outro POST: nada é gravado na homologação. O proxy registra o método, o caminho, o corpo, o status e o formato da resposta, sem o token.
- **Primeira rodada (executada em 2026-10-20):** 3 cenários (processo digitado com pontuação, RG, CPF), **idênticos nas duas versões**, inclusive as 3 chamadas ao Verde (método, caminho, escape, corpo, status e formato da resposta). Nenhuma chamada bloqueada. A consulta de CEP e o cadastro não foram exercidos.
- **Incidente da primeira rodada, resolvido em 2026-10-20:** o RG inventado `000000000` devolveu um registro, e a pergunta de confirmação trouxe um nome completo. **O Ícaro confirmou em 2026-10-20 que a homologação do Verde tem dados de teste, e não de pessoas reais: não houve exposição de dado pessoal.** O comportamento é o da #236, nas duas versões, e em produção, onde os dados são reais, continua sendo o que a issue descreve (evidência registrada lá, sem o nome). Os arquivos locais com o nome foram apagados.
- **Mascaramento:** desde então, o executor mascara todo texto que pode vir do Verde (sequências de palavras em maiúsculas viram `[DADO DO VERDE]`) antes de imprimir ou gravar. A comparação entre as versões continua usando o texto inteiro, só em memória.
- ~~**Suspenso até a resposta do Ícaro sobre dados reais na homologação:** qualquer teste que envolva nome, CPF ou RG.~~ **Liberado em 2026-10-20, com a confirmação do Ícaro:** a homologação tem dados de teste. O mascaramento continua no executor, porque não custa nada e protege se alguém apontar o executor para outro ambiente por engano. **A gravação na homologação também foi liberada em 2026-10-20:** o cadastro de pessoa com endereço e o encaminhamento voltam ao escopo dos testes. O proxy passa a deixar passar esses dois POST, e só eles, e nunca aponta para o Verde de produção.
- **Segunda rodada, com gravação (executada em 2026-10-20):** `teste-tykhe/verde_homolog_orquestrador.py`. Os cenários entram pelo orquestrador, porque só por ele o fluxo chega à identificação por CPF e ao cadastro (`viaOrquestrador`, `violencia_domestica/graph.py:198-199`). A classificação é a simulada do modo de teste (`MOCK_CLASSIFICACAO_FLOWID`), e o Verde é o real: o Verde simulado só liga quando falta o token, nas duas versões (`verde.py:255`, `verde.ts:108`). Cada versão usa um CPF inventado próprio, com dígito verificador válido. 22 chamadas ao Verde, nenhuma bloqueada.

  | Cenário | TypeScript × Python | O que foi exercido no Verde |
  |---|---|---|
  | Pessoa presa, RG `000000000`, confirma o nome | igual (13 passos) | apenado, CPF 404, CEP, **cadastro com endereço (201)**; handoff "sem número do processo" |
  | Pessoa presa, o mesmo RG, "não" à confirmação | igual (4 passos) | apenado; handoff "não consegui confirmar" |
  | Violência doméstica, cadastro e encaminhamento | mesmo comportamento (12 passos, `concluido`, urgente) | CPF 404, CEP, **cadastro (201)**, plantão, órgãos, **encaminhamento (201)** |

  Na violência doméstica, **o que a Maria envia ao Verde é igual**: os corpos do `POST /pessoa` (199 bytes) e do encaminhamento (230 bytes) têm os mesmos campos, na mesma ordem. Quem diferiu foi o Verde: para cada pessoa cadastrada, ele devolveu um órgão diferente (ids 386 e 270), com horários diferentes. A diferença é de dado da homologação, e não de tradução. Ficaram na homologação 4 pessoas de teste e 2 encaminhamentos de teste. **Não coberto:** o CPF que já existe na homologação (falta um CPF de teste).

**Quando a `migration` entrar em `develop`, o `deploy-release.yml` sobe a versão Python no release sozinho, no push.** O endereço que o fluxo da Tykhe chama não muda, e o comportamento muda de uma vez. Por isso a troca tem momento combinado.

### Qual ambiente a Tykhe chama (executado em 2026-10-20)

O fluxo "Orquestrador" da Tykhe chama `https://d2urkrsd5u4rck.cloudfront.net`. **É o release**, por evidência, e não pela informação repassada:
- o `GET /docs/json` público desse endereço traz `redirecionado` e `tipoCaso`, que são do #242;
- o #242 está em `develop` (3 ocorrências de `tipoCaso` em `src/`) e não está em `main` (0 ocorrências; o último merge em `main` é de 2026-10-01);
- o release faz deploy no push para `develop` (`deploy-release.yml`), e a produção no push para `main` (`deploy-prod.yml`).

**A chave de API desse fluxo é o `API_KEY` do segredo `maria-langgraph-pp-release/app`**, e não o de `maria-langgraph-pp-prod/app`. Assumir o ambiente errado significaria gravar a chave no segredo errado, ou trocar a de produção achando que era a do release.

### Quem consome a chave do release

| Possível consumidor | Usa a chave? | Se a chave for trocada |
|---|---|---|
| Fluxo "Orquestrador" da Tykhe (3 nós de Chamada API) | sim | quebra até os cabeçalhos serem atualizados |
| Workflows do GitHub (deploys, Grafana, verificação do token do Verde) | não; o único segredo de API nos workflows é o `GRAFANA_API_TOKEN` | nada |
| Health check do ALB | não; `/health` não exige chave | nada |
| Bridge do WhatsApp do release | sim, a chave da própria API, lida quando o container sobe | se ajusta no novo deploy |
| Testes do repositório | não; chave fixa de teste, sem rede | nada |
| **Fora do repositório:** outros fluxos da Tykhe, coleções do Postman, scripts de quem testa | **não dá para saber pelo código** | quebram até serem atualizados |

**O risco real está fora do repositório.** "A Tykhe é o único consumidor esperado" (`docs/contrato-tykhe.md`) é intenção documentada, e não inventário. Antes de trocar a chave, perguntar ao Ícaro e a quem administra a Tykhe quem mais usa a chave do release.

**Troca da chave (ficou exposta num arquivo):** gerar a nova; gravar no campo `API_KEY` do segredo do release, mantendo os outros campos; novo deploy do serviço `api-release`; atualizar a Tykhe logo em seguida (entre o deploy e a atualização, as chamadas recebem 401). **Na mesma janela da troca de versão**, para quem testa parar uma vez só.

### A janela

> **Registrado em 2026-10-22 (#286): hoje, nenhum dos dois ambientes atende cidadão.** O Ícaro confirmou que o `api` recebe só testes: as 1.883 conversas e os 4 encaminhamentos de violência doméstica dos 30 dias anteriores (contagens do CloudWatch) são de teste, e não envolvem pessoas reais. O release é o ambiente de teste da equipe. Os dois usam o Verde de homologação (verificado nos segredos em 2026-10-22, comparando só o host). *Fonte do uso do `api`: relato do Ícaro; não verificado de outra forma.*
>
> Isso muda a leitura do risco de três decisões, enquanto valer:
> - **A janela do deploy:** a janela anunciada protege quem está testando. Um deploy fora dela interrompe um teste, e não um atendimento.
> - **As conversas perdidas na troca** (item 3 abaixo e decisão em aberto 3): quem recomeça a conversa é alguém da equipe, e não uma pessoa no meio de um relato de violência ou da busca por um familiar preso.
> - **O token do Verde vencido no release** (decisão em aberto 4): bloqueia o teste dos fluxos na primeira consulta ao Verde, mas não deixa ninguém sem atendimento. Continua sendo pré-requisito do teste.
>
> **Corrigido em 2026-10-26:** a equipe testa na `main`, e não no release. A premissa de que a produção só recebia teste continua contestada (#208), e os atendimentos de teste estão misturados aos reais na produção. O token do release foi regravado em 23/10 e vale até 23/11; ver "Pendências", na seção do roteiro.
>
> **Quando algum dos ambientes passar a atender cidadão, as três voltam ao peso original.** O texto abaixo foi escrito antes desta informação e fica como estava.
>
> **O título do commit em develop diz o oposto do conteúdo.** Este bloco e o ajuste do guia de teste entraram pelo PR #287, cujo commit de squash em develop é o `7af101d`. O título desse commit, ":books: docs: Aviso no guia de teste para nao gravar no Verde ate confirmar o ambiente (#287)", veio da primeira versão do PR. **O commit traz o oposto:** o release usa o Verde de homologação, onde gravar está autorizado, e o aviso de não gravar virou uma nota. O título do PR foi corrigido antes do merge, mas o squash usou a mensagem do primeiro commit. **develop não foi reescrita por isso (decisão de 2026-10-22).** Quem ler o histórico deve se guiar por este registro e pelo PR #287.

1. Merge da `migration` em `develop` numa janela anunciada, fora do horário de teste.
2. Nada de teste na Tykhe durante o deploy do release.
3. **Conversas em andamento se perdem na troca.** O checkpoint do Python fica no schema `checkpoint_py`, porque as duas serializações são incompatíveis. Quem estiver no meio de um atendimento ou de uma desambiguação recomeça a conversa. O destino das threads em andamento é a decisão em aberto 3.
4. O roteiro abaixo, **duas vezes**: antes do merge, contra a versão TypeScript, para registrar a linha de base; e logo depois do deploy, contra a versão Python. **A rodada na versão TypeScript é pré-condição do merge:** sem a linha de base, toda diferença vira discussão sobre se já era assim.

### Roteiro de conferência: 4 casos, no próprio fluxo da Tykhe, pelo WhatsApp de teste

Relatos inventados, como aqui. Para cada caso, o esperado está dividido entre o que é **fixo** (código, sem IA) e o que **depende da IA** (a classificação e o texto da pergunta de desambiguação). **Se uma parte fixa não bater, é falha. Se só uma parte da IA mudar, compare com a linha de base do TypeScript, e não com este texto.** Os campos são os do fluxo da Tykhe: `StatusFluxo` (status), `TipoFluxo` (flowId), `TipoResposta`, `tipoCaso` e `RespostaFluxo` (resposta).

**Caso 1. Fluxo da Maria identificado.** Relato: *"Meu companheiro me ameaçou ontem à noite e quebrou meu celular. Tenho medo de voltar pra casa."*
- **Depende da IA:** a classificação escolher violência doméstica. Não executado com o Bedrock real para este relato.
- **Fixo, se escolher:** `StatusFluxo` = `em_andamento`; `TipoFluxo` = `cabb2495-4e12-4f4a-9956-3d20649059bc`; `TipoResposta` = `sim_nao`; a pergunta é **"Você é a vítima de violência doméstica?"**, com as opções Sim e Não (executado na API Python em 2026-10-19, com a classificação simulada).

**Caso 2. Redirecionado para a Tykhe.** Relato: *"Fui mandado embora da empresa onde trabalhei três anos e eles não pagaram minha rescisão nem o FGTS. O que eu faço pra receber?"*
- **Depende da IA, já medido:** na API Python com o Bedrock real (2026-10-19, duas vezes): `redirecionado`, `tipoCaso` = `novo-processo`.
- **Fixo, dado o `tipoCaso`:** `StatusFluxo` = `redirecionado`; sem `TipoFluxo`; `RespostaFluxo` = **"Entendi. Vou te encaminhar para o atendimento de abertura de um novo caso."**
- **Atenção:** este é o defeito da #249 (deveria orientar a procurar o sindicato). Se a #249 for corrigida antes da troca, o esperado muda para o que ela decidir.
- **Atualizado em 2026-10-21: o redirecionamento sem o "Falha. Diferente de 200" depois, e sem segunda chamada à Maria.** Num teste pelo WhatsApp (relato de pensão alimentícia), o fluxo da Tykhe mostrou "Falha. Diferente de 200" junto do redirecionamento. **A falha não vem da API:**
  - a Maria responde **200** ao redirecionamento (`orquestrador.ts:198` e `:207` na versão TypeScript; o mesmo na Python);
  - o fluxo da Tykhe testava "sem `TipoFluxo`" antes de "`StatusFluxo` = `redirecionado`", tratava o redirecionamento como desambiguação e fazia **uma segunda chamada com `resposta` vazia**. A Maria responde **400** ("resposta não pode ser vazia", `orquestrador.ts:141-142`), e é esse 400 que vira o "Falha". Com texto, a segunda chamada receberia 200, com o redirecionamento repetido (executado na versão TypeScript);
  - acontece com **qualquer** assunto redirecionado, nas duas versões da Maria;
  - **a correção é no fluxo da Tykhe** (redirecionamento testado antes de qualquer condição baseada em `TipoFluxo`), feita pelo usuário antes da rodada pela Tykhe. Se a rodada acontecer antes da correção, o "Falha" aparece nas duas versões e não indica diferença entre elas.

**Caso 3. Desambiguação.** Relato: *"Meu marido foi preso semana passada depois de uma briga lá em casa e eu não sei o que fazer."* Depois, a resposta: *"Quero saber onde ele está preso e como visitar."*
- **Fixo, na 1ª resposta, se a IA achar o relato ambíguo:** `StatusFluxo` = `em_andamento` e **sem `TipoFluxo`**. O fluxo da Tykhe vai para "Orquestrador (rodadas seguintes)", e a 2ª chamada sai com o campo `resposta`, no mesmo chat.
- **Fixo, nas rodadas seguintes:** em no máximo 5 respostas a conversa sai da desambiguação, identificada ou redirecionada. Na 6ª, a API devolve `redirecionado`, `tipoCaso` = `outros`, **"Entendi. Vou te encaminhar para o atendimento de outros assuntos."**
- **Depende da IA:** se o relato é tido como ambíguo, o texto da pergunta e para onde a 2ª resposta leva (o esperado é pessoa presa, `TipoFluxo` = `3df874f2-675a-4c43-9ec7-480f7c702f50`).

**Caso 4. Conversa até o fim.** Num chat novo, o relato do caso 1. À pergunta "Você é a vítima de violência doméstica?", responder **Não**. Depois, mandar mais uma mensagem qualquer no mesmo chat.
- **Fixo:** `StatusFluxo` = `handoff_humano`; `RespostaFluxo` = **"Esse atendimento é destinado apenas para quem é vítima da violência. Vou encaminhar você para um atendente humano."** (fixture `violencia-domestica-handoff-nao-vitima-200`, gravada contra develop @ `1157a6d`).
- **Fixo, na mensagem seguinte:** a API responde **409** (atendimento já concluído). No fluxo da Tykhe, cai no grupo "Falha", porque a Chamada API só tem a saída "falhou" (fixture `erro-atendimento-ja-concluido-409`).

**Registro de cada rodada:** a data, a versão (TypeScript ou Python), e para cada caso os campos de depuração do fluxo da Tykhe e o texto que chegou ao WhatsApp. Uma diferença na parte fixa entre as duas rodadas é falha da troca; na parte da IA, é variação a anotar.

### O histórico num rollback (registrado em 2026-10-20)

Duas coisas diferentes:

**1. Retomar a conversa: não é viável, e fica como está.** As duas versões serializam o checkpoint de forma incompatível, e por isso a versão Python grava no schema `checkpoint_py`, e não nas tabelas que a versão TypeScript usa em `public`. Depois de um rollback, a versão TypeScript não enxerga as conversas que a Python começou.

**2. O histórico para análise sobrevive.** Um rollback troca a imagem e não mexe no banco: as tabelas de `checkpoint_py` continuam lá, com o estado de cada conversa conduzida pela versão Python.

> **⚠ Não limpar o `checkpoint_py` num rollback achando que é resíduo.** É o único lugar com o estado completo das conversas da versão Python. Apagá-lo é uma decisão separada, com o descarte desses dados tratado como tal: eles contêm dado pessoal (CPF, nome, relato).

**A tabela `atendimentos` é compartilhada e um rollback não a afeta** (conferido no código das duas versões, 2026-10-20):
- o `CREATE TABLE`, os `ALTER TABLE` e o `UPDATE` de desfecho são idênticos em `src/maria/shared/atendimentos_db.py` e no `atendimentosDb.ts` de develop @ `1157a6d`;
- as duas gravam no schema padrão: o pool da `atendimentos` não fixa `search_path` (só o do checkpointer fixa `checkpoint_py`);
- as duas leem o `DATABASE_URL` da mesma chave do mesmo segredo de cada ambiente (`ecs.tf`, `release.tf`). Que o valor seja o mesmo antes e depois da troca não foi lido no segredo: a conferir na janela.

É ela que importa para análise: guarda o fluxo, o desfecho (`status_final`, `destino`, `motivo_handoff`), os tokens e as datas, e alimenta os painéis. As linhas gravadas pela versão Python continuam valendo depois de um rollback, no mesmo formato.

**O que se perde, ou fica incompleto, para análise num rollback:**
- **O desfecho dos atendimentos em andamento na hora do rollback.** A `atendimentos` só recebe desfecho e tokens no `concluir()`. Uma conversa que a versão Python começou e não terminou fica com a linha sem `status_final` e sem tokens. O que a versão TypeScript faz quando essa pessoa manda a próxima mensagem não foi executado. Se ela concluir, grava o desfecho dela, sem os tokens das rodadas da Python. O estado até ali continua no `checkpoint_py`, para recuperação manual.
- **Os tokens das rodadas já feitas nessas conversas.** Ficam acumulados no estado (`tokensGastos`), ou seja, no `checkpoint_py`, e não na tabela.
- **Os desfechos do orquestrador nunca estiveram na `atendimentos`**, em nenhuma das duas versões: a rota do orquestrador só cria a linha quando identifica um fluxo da Maria. `redirecionado`/`tipoCaso` e as rodadas de desambiguação ficam nos logs e no checkpoint (`orquestrador:<chatId>`). Os logs do CloudWatch não dependem da versão. As conversas da versão Python continuam no `checkpoint_py`. Não é perda causada pelo rollback, mas quem analisar o orquestrador precisa saber que a tabela não o cobre.

## Decisões em aberto

1. **Major do Postgres de produção. Valor provisório: 16**, na imagem `pgvector/pgvector:pg16` do CI. A conferir com `SELECT version()` no RDS (do stack antigo). Se for outra, o ajuste é uma linha no `ci.yml`.
2. **Nome do schema do checkpointer. Valor provisório: `checkpoint_py`** (`SCHEMA_CHECKPOINT` em `shared/checkpointer.py`). O schema separado foi aprovado na #208, mas o nome não tinha sido definido.
3. **Threads `orquestrador:*` no corte:** decididas na issue do corte.
4. **Token do Verde em release:** pré-requisito do corte (detalhes na #208).
5. **Espera por conexão do pool. Valor provisório: 120 s** (`ESPERA_POR_CONEXAO_S` em `shared/pool.py`). Requisito registrado em 2026-10-20: banco fora do ar deve falhar rápido. Com 120 s, uma pessoa no WhatsApp pode ficar até 120 s sem resposta durante uma queda do banco. O `connect_timeout` não resolve isso, porque não limita quem espera o pool (seção "Prazos").
   - **Como chegamos em 120 s:** aproximação do `ConnectionBorrowTimeout` do RDS Proxy (padrão da AWS), pensada para o **pool cheio com o banco no ar**. O caso de **banco indisponível** nunca foi avaliado com esse número: é outro problema no mesmo parâmetro, o padrão "parâmetro com nome familiar e semântica diferente" outra vez (a acrescentar à lista do comentário 12 da #208).
   - **Lido em develop:** no `pg-pool` 3.14, cada consulta sem conexão livre abre um cliente próprio (`index.js:235`), e o erro de conexão vai direto para quem pediu (`index.js:283`), sem prazo no meio.
   - **PENDÊNCIA, antes de escolher o valor: medir no Linux quanto o `pg` leva para devolver erro a quem pede conexão com o banco fora do ar**, e o mesmo para o pool Python. Não pode ser medido no Windows, onde a recusa da conexão leva cerca de 2 s e o libpq não a percebe. As sondas estão prontas: `.sonda/pool-banco-fora.mts` no worktree de develop (o `pg`, mesmo `new Pool({ connectionString })` das stores) e uma sonda Python com o prazo real do código. Medir nos dois casos: conexão recusada (porta fechada) e pacote descartado (host que não responde).
   - **O que a medição decide:** se o `pg` devolve o erro em segundos e o Python espera 120 s, a tradução piorou, e é **correção de migração**, com commit próprio na `migration`. Se o `pg` também fica pendurado, é **defeito herdado**, registrado como melhoria. Isso muda quem decide e com que urgência. O rascunho da issue espera essa medição.
   - **FECHADA em 2026-10-20: correção de migração, aprovada e feita na branch do corte (#268).** Medido em containers Linux, duas consultas por caso:

     | Banco fora do ar | `pg` de develop (8.23.0, pg-pool 3.14.0) | pool Python antes | pool Python depois |
     |---|---|---|---|
     | Conexão recusada | erro em 0,00 s | `PoolTimeout` em 120 s | erro da conexão abaixo de 1 s |
     | Pacote descartado | erro em 21 s | `PoolTimeout` em 120 s | `PoolTimeout` no prazo do pool |

     `PoolComoPg` (`shared/pool.py`) entrega o erro de conexão a quem está na fila e encerra a tentativa sem retentativa em segundo plano, como o `newClient` do `pg-pool`. O pool cheio com o banco no ar não muda. `tests/shared/test_pool_banco_fora.py` mede o tempo até o erro. Mutação conferida em Linux: sem a correção, o teste falha com `PoolTimeout` em 5 s. **Lição:** o `PoolTimeout` é subclasse de `OperationalError`, e a primeira versão do teste aceitava os dois. A mutação mostrou isso, e o teste passou a recusar o `PoolTimeout` explicitamente.

6. ~~Como as respostas gravadas evoluem depois do corte~~ **Decidida em 2026-10-20:** ficam congeladas, e o contrato atual é conferido por testes escritos. Ver a seção "As respostas gravadas são evidência, não teste de regressão".

*A decisão 5 (contador com texto vindo da Tykhe, D-1) foi fechada em 2026-10-16: divergência aceita (tabela "Divergências aceitas").*

## Resultado do `langgraph.json` com fábrica

**Funciona.** Testado em 2026-10-09 com LangGraph CLI 0.4.33 (langgraph-api 0.15.4), no Windows (`langgraph dev` precisou do pacote `colorama` ali). Uma fábrica assíncrona (`async def criar_grafo(config)`) é registrada como assistant, e um run devolve o estado. O `langgraph.json` aponta para `criar_grafo` nos dois fluxos, mas esses arquivos só existem a partir do módulo `fluxos`: até lá, o Studio local não sobe.

## Índice de issues: o canônico é o comentário da #208

- **Índice canônico:** [comentário da #208](https://github.com/dgd-dprj/maria-langgraph-pp/issues/208#issuecomment-6222948856). Ele traz:
  - todas as issues ligadas à migração;
  - o estado no GitHub e a **situação explícita**: mergeada na migration; corrigida em develop e pendente na migration; aprovada, aguardando janela; aguardando decisão; aguardando dado externo;
  - a data e o comando que gerou o índice.
- **Cópias:** `docs/migracao/INDICE-ISSUES.md` (no repositório) e `migracao-specs/INDICE-ISSUES.md` (local). Se divergirem, vale o comentário.
- **A cópia do repositório anda na branch do módulo seguinte** (achado C3 da spec 09): entre o merge de um módulo e a branch do próximo, a cópia na `migration` fica atrás do comentário. Depois do último módulo, a atualização vai num commit próprio na `migration`.
- **Rotina ao fim de cada módulo:**
  1. fechar a issue com comentário;
  2. apagar a branch;
  3. **editar o comentário do índice**, com `gh api -X PATCH repos/dgd-dprj/maria-langgraph-pp/issues/comments/6222948856 -F body=@<arquivo>`;
  4. atualizar as cópias.
- **Por quê:** "fechada" no GitHub não quer dizer correção na `migration`. **Um índice desatualizado é pior que nenhum.**
- **Issue de trabalho feito fecha sem esperar `main` (decidido em 2026-10-22, Nicole):** se o código está em `develop` e roda no release, a issue fecha; a ida para `main` é acompanhada na #268. Aplicado à #217, à #225 e à #227. A pergunta aberta da #225 (o `category` da Tykhe) foi antes para a #305. A #23 fica aberta, ligada à #249.

## Branches, ambientes e proteção (decidido em 2026-10-22)

> **Revisto em 2026-11-06 (#427, decisão da Nicole):** três branches no estilo do GitLab Flow. `develop` é o dev (só CI, sem deploy), `staging` é o QA (alimenta o release) e `main` é a produção, que não muda. O CI recusa PR para `staging` que não venha da `develop` e PR para `main` que não venha da `staging`. Dev sem servidor próprio, sem custo novo na AWS. Para ligar, nesta ordem: o Ícaro aplica só a confiança OIDC com `refs/heads/staging` (com o #411 já mergeado ou com `-target`, para não levar à produção as mudanças pendentes do `ecs.tf`); cria-se a `staging` com ruleset; o PR da #427 entra na `develop`; a 1ª promoção `develop` → `staging` passa a alimentar o release. O texto abaixo fica como registro.
>
> **Apply único (decisão da Nicole, 2026-11-06):** o Ícaro faz um só apply, limitado por `-target` a três itens: a variável do release (#386), a autorização da `staging` (#427) e o reinício do release com a chave de API nova (#349). Nada além disso entra, por causa do #411. Depois do apply, ele configura a Tykhe uma vez só, com a chave nova, que vai só para a Nicole, por canal privado.
>
> **Proteção leve (decisão da Nicole, 2026-11-06), porque a equipe é pequena:** substitui as regras de 2026-10-22 descritas abaixo.
> - `main` e `staging`: só por PR, CI verde obrigatório (`test` e `imagem`), sem force push e sem apagar a branch, sem exigir revisão aprovada, só merge commit (confirmado pela Nicole no mesmo dia, para a promoção seguinte não entrar em conflito).
> - `develop`: CI obrigatório, sem force push e sem apagar a branch (confirmado pela Nicole no mesmo dia).
> - Nada além disso. Saem a aprovação e a exigência de branch atualizada em `main`.
> - **Aplicado em 2026-11-06,** antes do apply, com a autorização da Nicole (o Ícaro não estava no computador): `staging` criada a partir da `develop` @ c42ffd7; rulesets 25667365 (`develop`), 25667366 (`main`) e 26723840 (`staging`, novo), conferidos lendo de volta. O apply da autorização na AWS não dá para fazer com o usuário da Nicole (o estado do Terraform responde 403), e o PR da #427 espera por ele.

- **Decisão da Nicole: os nomes ficam como estão até depois do corte.** `develop` faz o papel de staging e alimenta o ambiente `release`, e `main` é a produção. Documentado no `CONTRIBUTING.md` e no `README.md`. **Motivo:** a equipe está testando, e o corte não aconteceu. Renomear branch ou ambiente agora confundiria qualquer problema que aparecesse. Uma branch de integração separada (`develop` → `staging` → `main`) e a troca de nomes ficam para depois do corte, junto com o ambiente novo da #286, onde estão os custos de cada caminho.
- **Proteção aplicada em 2026-10-22 (#214), por rulesets** (25667365 em `develop`, 25667366 em `main`), sem ninguém na lista de quem contorna:
  - nas duas branches: PR obrigatório, checks `test` e `imagem` (do GitHub Actions), e force push e exclusão bloqueados;
  - em `main`: branch atualizada antes do merge, 1 aprovação e só merge commit. **Corrigido em 2026-10-23:** a aprovação era "de quem não fez o último push" (`require_last_push_approval`). Com duas pessoas no time, essa exigência travou o release #310: a Nicole tinha feito o último merge em `develop`, e o Ícaro abriu o PR, então nenhum dos dois podia aprovar. A exigência saiu do ruleset (pela API, a pedido da Nicole), e a aprovação continua obrigatória. Na mesma mudança saiu o descarte da aprovação a cada push novo (`dismiss_stale_reviews_on_push`). Como o PR de release tem `develop` como origem, cada merge em `develop` descartava a aprovação do release aberto. **Consequência:** uma aprovação dada a um release continua valendo se algo entrar em `develop` depois dela, então o que entrar depois chega a `main` sem nova revisão. No release #310, os merges em `develop` esperam por ele (decidido em 2026-10-23); se isso vira regra para todo release, ainda não foi decidido. As duas regras estão certas em princípio e voltam à mesa quando o time crescer. O caso está registrado na #214;
  - em `develop`: sem aprovação, sem exigir branch atualizada, e **squash ou merge commit**.
- **A diferença em relação à proposta, e por quê:** a proposta era só squash em `develop`. As sessões do Claude do Ícaro reaproveitam a mesma branch em PR após PR (`claude/project-thread-u8h56h`: #276, #284, #289, #291 e #295), o que só funciona com merge commit. Com squash obrigatório, o PR seguinte dessa branch traria de novo commits já mergeados e entraria em conflito. O squash obrigatório volta à mesa quando cada PR tiver a própria branch.
- **Ajustes no repositório:** o título do commit de squash passou a ser o título do PR (com `COMMIT_OR_PR_TITLE`, o squash do #287 saiu com o título da primeira versão, `7af101d`), e o rebase merge foi desligado. A exclusão automática da branch depois do merge **continua desligada**, para não apagar a branch reaproveitada do Ícaro a cada merge. **Corrigido em 2026-10-23: a exclusão automática foi religada** (Nicole). O Ícaro apagou a branch reaproveitada depois do #315, e o motivo sumiu; se uma sessão recriar a branch com o mesmo nome, nada quebra, porque `develop` aceita merge commit. O bloqueio de exclusão por ruleset para `claude/*` não foi feito: não está confirmado que a exclusão automática o respeita, e sem ele o risco é baixo. O aviso do merge commit continua. **Os dois avisos (merge commit em `develop` e exclusão automática desligada) estão também no `CONTRIBUTING.md` e no nome do ruleset de `develop`, que é onde alguém olharia antes de "corrigir".**
- **Verificação:** as regras efetivas foram lidas pela API (`GET /repos/…/rules/branches/{develop,main}`), e os PRs abertos (#295 e #301) continuaram mergeáveis. O endpoint antigo de proteção (`/branches/{branch}/protection`) não mostra rulesets e continua respondendo "not protected". **Não foi feito** um push de teste em `develop`: se a regra falhasse, o push dispararia um deploy no release no meio do teste da equipe.

## PR só com mudança de código (decidido em 2026-10-27)

- **Decisão da Nicole:** não se abre pull request só para mudança de texto. A regra vale para as issues abertas e para as que vierem. Registro na [#208](https://github.com/dgd-dprj/maria-langgraph-pp/issues/208#issuecomment-6448782819); a regra é escopo da #357.
- **O que ganha PR:** mudança de código de fato: `src/`, `tests/`, `scripts/`, `infra/`, `.github/`, `Dockerfile`, `pyproject.toml`, `uv.lock` ou configuração que muda o que roda.
- **O que não ganha PR próprio:** documentação (inclusive `docs/migracao/`), `README.md`, `CONTRIBUTING.md`, este `MIGRACAO.md`, `CLAUDE.md`, `.claude/` (skills) e comentário ou docstring sem mudança de lógica.
  - O texto vai junto no próximo PR com código, num commit próprio `:books: docs:`.
  - Até lá, o registro fica na issue e no comentário da #208.
  - Issue só de texto não ganha branch nem PR. Ela fecha com o `Closes #N` do PR de código.
- **Mensagem que o assistido vê, em `src/`, conta como código:** muda o comportamento e segue as regras da janela das correções.
- **Exceção:** só com decisão registrada na #208.
- **Por quê:** das 30 últimas execuções do CI em PR (#199 a #228), 19 eram de PR com título `:books: docs:` (levantamento da #357). Cada PR a mais é mais uma rodada de CI, revisão e merge, e repete o problema de "muita branch" de 2026-10-23.
- **Efeito na #357:** a parte de CI (filtro para PR só de `.md`) ficou em espera, para o Ícaro decidir se ainda vale como rede de segurança para as exceções.
- **Onde está escrita:** `docs/padroes-pull-request.md` ("Quando abrir PR"), `docs/padroes-issues.md`, as skills `padroes-pull-request` e `padroes-issues` e o `CLAUDE.md`. Entrou junto com a #353 (corte de 15 candidatos no orquestrador), o primeiro PR com código depois da decisão.
- **Sem issue, com `chore:` (decisão da Nicole, 2026-11-05):** mudança só de tipagem, lint ou formatação, sem mudar comportamento, pode ir sem issue, com o título do PR começando por `chore:`. Os testes continuam obrigatórios. O primeiro caso foi o aviso do Pylance no 409 de `chatId` de outro fluxo (branch `fix/pylance-registro-409`). Alinhar o editor e o CI na checagem de tipos é a #412. Registro no `CLAUDE.md`.

## Plano de saúde: escolha direta e e-mail do assistido (decidido em 2026-11-05 e 2026-11-06)

- **Escolha direta (#419, decisão do Ícaro, 2026-11-05):** quando os candidatos são só o plano de saúde e `tykhe:saude`, o orquestrador entra direto no fluxo do plano, sem pergunta. Só no release. Risco aceito: cirurgia pelo SUS que a IA deixar ambígua entra no fluxo do plano. Revisada pela Nicole em 2026-11-06.
- **E-mail com erro no canal e-mail (#425, decisão da Nicole, 2026-11-06):** conferência do formato e dos erros comuns, sem internet; 3 tentativas; motivo `email_invalido`. **Fica para o futuro:** o Ícaro informou que a Tykhe já cuida do e-mail por enquanto, e a issue foi fechada como não planejada no mesmo dia. A implementação está numa branch local. Com a #430 (PR #432), a pergunta do canal saiu do fluxo e tudo no Rio segue por e-mail ao NUDECON. Se a #425 voltar, a pergunta do e-mail precisa de outro ponto de entrada.
- **Troca de e-mail e telefone gravada no Verde (#426, decisão da Nicole, 2026-11-06):** só com o CPF vindo da Tykhe; recusa ou falha do Verde vai para o atendimento humano; vale para violência doméstica, pessoa presa (o familiar troca o próprio contato) e plano de saúde.
- **Registro:** [#208](https://github.com/dgd-dprj/maria-langgraph-pp/issues/208#issuecomment-6687566660).

## Multi-fluxo, fase 1a: vários assuntos, um fluxo por vez (decidido em 2026-11-06, #435)

- **Decisão da Nicole (06/11):** homologar primeiro a versão menor da fase 1 da #279, depois de testar o protótipo no terminal com relatos informais e com erros de digitação. Duas escolhas, feitas por ela entre as opções:
  - **escopo:** vários assuntos no relato, **um fluxo por vez**, sem mudar o banco. A fila completa na mesma conversa (que muda a chave da tabela `atendimentos` e do checkpoint) fica para depois;
  - **ordem:** a Maria pergunta **"Pode ser assim?"**, como no protótipo.
- **O que entrou (só no release; a produção não muda, conferido por teste):**
  - a classificação por necessidades (`ia/classificar_necessidades.py`), com o prompt da fase 0;
  - a fila (`orquestrador/fila.py`): a ordem de 28 e 29/10, os nomes simples e a leitura da resposta;
  - três nós no grafo do orquestrador (`perguntarOrdem`, `perguntarPrimeiro`, `comecarFila`);
  - o campo `assuntosPendentes`, que é só acréscimo no contrato (`docs/contrato-tykhe.md`).
- **Diferenças em relação ao protótipo:**
  - os textos não prometem "tudo aqui mesmo", porque o próximo assunto depende da Tykhe;
  - o fluxo aberto recebe só o trecho do relato sobre o assunto dele (achado do teste de 06/11: a "Situação" do e-mail ao NUDECON levava junto a pessoa presa).
- **Dois ajustes no prompt da fase 0, depois do teste com a IA de verdade (06/11):**
  - os jeitos populares de dizer que alguém foi preso ("rodou", "tá na cana", "foi pra Bangu"): sem eles, "meu filho rodou ontem" ia para "outros";
  - a cirurgia sem dizer se é pelo plano ou pelo SUS volta a ser dúvida entre as duas opções. Assim a escolha direta da #419 continua levando ao plano; sem isso, "minha mãe precisa operar o joelho" ia para a Tykhe.
- **Teste com a IA de verdade (06/11, custo aprovado de até US$ 0,17, gasto de cerca de US$ 0,167):**
  - **rodada completa** com o prompt de antes dos ajustes: 32 casos, 28 passaram;
  - **4 falhas:** 2 foram corrigidas pelos ajustes acima, 1 era expectativa errada (prótese sem cirurgia é da Tykhe, pelo escopo da #386) e 1 é o risco já aceito na #419 (internação negada pelo convênio indo para o plano);
  - **com o prompt final, foram conferidos 8 casos.**
- **Rodada completa com o prompt final (06/11, aprovada até US$ 0,18, gasto de cerca de US$ 0,136):** 30 de 32 casos passaram, inclusive os 22 da #386. Os dois de fronteira tiveram a expectativa ajustada:
  - "meu marido ta na cana e o convenio cortou o tratamento" contou só a saúde: a pessoa não pede nada sobre o preso, e pela regra de 28/10 a prisão é contexto;
  - "a amil n quer pagar a protese" foi uma vez para a Tykhe e uma vez para o plano: a prótese pode ser de cirurgia, e os dois destinos valem.
- **Custo por relato no release:** cerca de 3.330 a 3.440 tokens de entrada na classificação, contra cerca de 2.040 da classificação de antes (medido com `count_tokens`).
- **A combinar com o Ícaro e a Tykhe:**
  - os botões na pergunta da ordem;
  - o uso de `assuntosPendentes` para seguir com o próximo assunto.

## O relato diz quem é quem: parentesco, para quem é e quem é a vítima (decidido em 2026-11-06, #438)

- **Achado do teste pela Tykhe (06/11):** quem escrevia "Meu primo foi preso e quero saber quando sai" recebia depois "Qual seu parentesco com a pessoa presa?". O relato servia só para o orquestrador escolher o fluxo. Os fluxos não o recebem, salvo o do plano de saúde, e a leitura do relato dentro do fluxo (`EXTRACAO_LIVRE_IA`) está desligada.
- **Decisões da Nicole:**
  - pelas palavras, sem IA (entre três opções: palavras, IA, ou palavras e depois IA);
  - "meu filho foi preso" é sobre o filho: a Maria pergunta só se a pessoa é a mãe ou o pai;
  - "meu avô" entra: o parentesco "Neto(a)" foi acrescentado à lista do fluxo;
  - com dois parentes no relato, a Maria reconhece qual está preso;
  - vale para todos os fluxos, principalmente pessoa presa.
- **Como ficou:**
  - `shared/parentesco.py` lê o relato (ou, com vários assuntos, o trecho do assunto, #435), e o orquestrador entrega aos fluxos o que ele diz;
  - nunca troca o que a Tykhe já mandou em `dadosConhecidos`;
  - na dúvida, o fluxo pergunta como antes.
- **Pessoa presa:**
  - o parentesco pronto: "meu tio" é Sobrinho(a); "meu avô", Neto(a); "sou a mãe dele", Mãe;
  - ou uma pergunta curta (`perguntaParentesco` e `opcoesParentesco`): "Você é a mãe ou o pai dele?" ou, com dois presos, "Sobre qual deles é este atendimento?";
  - quando a resposta escolhe o filho, o fluxo volta e pergunta se é a mãe ou o pai, que é a aresta nova `pedirParentesco` → `prepararPerguntaParentesco`;
  - com dois parentes, conta o último citado antes da palavra de prisão ("minha mãe disse que meu primo foi preso" é o primo), os da enumeração com o plural ("meu primo e meu irmão foram presos") e o parente depois de "prenderam" ou "levaram".
- **Plano de saúde:**
  - "o plano da minha mãe" pula "O atendimento é para você?" com Não, e a Maria segue para o CPF da outra pessoa;
  - "meu plano negou minha cirurgia" ou "preciso de uma cirurgia" pulam com Sim.
- **Violência doméstica:**
  - só o Sim vem do relato ("ele me bate", "fui agredida");
  - o Não encerra o atendimento, então, quando a vítima parece ser outra pessoa, a Maria pergunta.
- **Um campo próprio marca o que veio do relato:** `vitimaPeloRelato` e `paraSiPeloRelato`. Achado da conferência com develop: um `ehVitima` mandado pela Tykhe em `dadosConhecidos` continua sem pular a pergunta, como em develop. Os campos não vão para os metadados.
- **Sem log novo:** os logs gravados de develop (fixtures de contrato) continuam iguais. O efeito aparece nas perguntas que o fluxo deixa de fazer.
- **Testes:**
  - 67 casos da leitura;
  - 12 pela API, nos três fluxos;
  - ajustados: a topologia da pessoa presa (aresta nova), o H4 do plano ("preciso de uma cirurgia" vai direto para as fotos), o teste da ponte do WhatsApp e o do multi-fluxo, que usavam relatos que agora preenchem a resposta.

## Guardar o que a pessoa já disse e reaproveitar (decidido em 2026-11-06, #442)

- **Pedido da Nicole (06/11):** o que a pessoa diz num assunto, por exemplo que é tio do preso, fica guardado, e a Maria não pergunta de novo nos próximos.
- **Como ficou (só acréscimo no contrato):**
  - cada item de um fluxo da Maria em `assuntosPendentes` traz `dadosConhecidos` com o que o trecho daquele assunto já diz, pela leitura da #438 (`fila.dados_do_relato`, a mesma função da rota);
  - na resposta final do 1º assunto, entra também o CPF informado nele;
  - a Tykhe repassa o objeto ao abrir o próximo assunto (`POST /atendimentos` com o `flowId` do item), e o fluxo pula o que já sabe;
  - nunca vai o texto do relato.
- **Achado durante a implementação:** a resposta à pergunta da ordem (e à desambiguação, também na produção) volta só com `{ chatId, resposta }`, e o fluxo aberto depois começava sem os `dadosConhecidos` da 1ª chamada (CPF, endereço). Agora o orquestrador guarda esses dados no estado dele (`dadosConhecidos`, só no checkpoint, nunca em log) e os usa ao abrir o fluxo; o que a Tykhe mandar de novo vale por cima. A conferência com as respostas e os logs gravados de develop continua igual.

## Fechamento da #240, da #393 e da #212 (decidido em 2026-11-17)

- **#240, `dadosConhecidos` (decisão da Nicole: barrar só os campos internos).** A lista combinada com a Tykhe deu lugar ao contrário: em vez de listar o que a Tykhe pode mandar, a Maria descarta o que é interno dos fluxos (desfechos, contadores, resultados do Verde, `tokensGastos` e marcas de etapa) e registra o nome de cada campo descartado (`dados_conhecidos_descartados`). Assim nada que a Tykhe manda hoje deixa de funcionar. Fecha o protocolo falso (com `encaminhamentoId` pré-preenchido e o encaminhamento falhando, a pessoa recebia "Protocolo: <valor>") e a divergência D-5 (`tokensGastos` de fora dava 500). Casos gravados aposentados com registro: `erro-nao-tratado-500` (contrato; o formato do 500 continua conferido pelos `erro-nao-tratado-webhook-*`) e os `dados_encaminhamentoId_*` da pr1. O `viaOrquestrador` continua descartado sem aviso, como desde a #191.
- **#393, itens 3 e 4 (decisão da Nicole).** Item 3: a mensagem final da violência doméstica traz o nome do órgão, mas não o município, porque quem informa o CPF de outra pessoa via a região dela (caso `vd_via_orq_3` da pr2 aposentado). Item 4: a confirmação do cadastro fica como está, porque o nome é o que a própria pessoa acabou de digitar. Os itens 1 e 2 entraram em 2026-11-04 (PR #409).
- **#212, saída da IA (decisão da Nicole: validar já, sem a medição prévia).** A escolha única, a múltipla e a pergunta da desambiguação são conferidas; o que não bate segue o caminho de falha que já existia. Na escolha múltipla, saem só os ids de fora da lista (o critério que estava em aberto), para a escolha válida não se perder. Aviso `ia_saida_invalida`, sem o valor. O `extrair` e o `reescrever`, desligados na produção, seguem sem validação. A lista de 8 valores do SIPEN, que muda o contrato do parentesco, foi para a #522 (decisão de produto do Ícaro).

## #210 e #211: o corpo dos erros da API (decidido em 2026-11-18)

- **Decisão da Nicole:** um PR só, sem mudar nenhum status.
- **#211:** o 400 de validação e de leitura do corpo, nas rotas que declaram o 400, traz `{"erro": <motivo>}` em português curto, no formato dos erros de negócio, em vez do `{}` do Fastify. O motivo cita o campo e nunca o valor (o valor recusado pode ser um relato). As rotas que não declaram o 400 (o webhook) mantêm o corpo padrão do Fastify. O 400 continua 400: as rotas de negócio passam pelo `PipelineFastify`, e não pela validação do FastAPI, que daria 422.
- **#210:** o 500 traz `message` fixo e o `reqId`. O identificador é o da requisição, criado uma vez no `PipelineFastify` e presente em todas as linhas de log dela, e não um gerado no tratamento do erro: assim ele leva à linha com a exceção e a stack.
- **Respostas gravadas aposentadas (regra 2), sem editar nenhuma:**
  - todo 400 gravado com `{}` sai por regra (`casos_dos_erros_da_api` em `tests/api/casos_aposentados.py`): 5 do contrato, 95 da pr1 e 14 da pr2;
  - os 500 saem pelo nome: 3 do contrato (`erro-nao-tratado-webhook-*`, exceto o de HEAD) e 3 da pr2. Ficam de fora os 500 de HEAD, que não têm corpo e continuam iguais à gravação, e os dois de `tokensGastos` da pr1, que a #240 já trata à parte;
  - o caso que voltar a bater com a gravação faz a conferência falhar, como nos outros aposentados. Foi esse aviso que tirou os de HEAD e os da pr1 da lista;
  - **só o corpo sai da conferência; o status continua conferido** nesses 120 casos (`mantem_status`, com a falha de status marcada `[status]` nas três conferências). Uma mudança futura que leve uma dessas rotas a 422 ou a 500 continua sendo pega. **Verificado por mutação:** com o 400 trocado por 422, as três conferências falharam, com 89 falhas de status.
- **Teste escrito:** `tests/api/test_erros_api.py`, com os cinco casos da #211, o 400 de negócio sem mudança, o motivo sem o valor recebido e o 500 com um gatilho real (o item nulo do webhook): o `reqId` do corpo é o da linha de erro e o de todas as linhas da requisição. A spec D-2 (`test_spec_api_pr2.py`) passou a conferir o corpo novo.
- **Tykhe:** entra no aviso único (#531). Na produção, só depois da promoção para a `main`, que está na lista de bloqueios do índice.

## #231: o endereço de quem acabou de se cadastrar (decidido em 2026-11-18)

- **Decisão da Nicole:** quem acabou de se cadastrar volta com `dadosPessoa.enderecoDetalhado`, pelo menos com o CEP.
- **O formato:** `{"cep": "<8 dígitos>"}`, texto e sem hífen, o mesmo do Verde para quem já tinha cadastro (`"25780000"`, observado ao vivo, `docs/integracao-verde.md`) e o mesmo que a Tykhe manda em `dadosConhecidos.endereco.cep`. Assim a Tykhe lê o campo do mesmo jeito em todo lugar. O CEP digitado é limpo (`cep_do_verde`, em `subgrafos/cadastro_pessoa/graph.py`); fora de 8 dígitos, a chave não vem, como antes. A chave entra depois do `nome`, na ordem das chaves do Verde.
- **O que não muda:** o POST `/pessoa` (o endereço vai ao Verde como foi digitado) e o que a pessoa vê.
- **Na violência doméstica**, o `consultar_cep` do pai encontra o CEP e preenche `idUf`, `idBairro` e `idMunicipio`, como para quem já tinha cadastro. Na pessoa presa, que não consulta o CEP, vem só o `cep`.
- **O simulador do Verde** devolve `"20000-000"` (com hífen) para a pessoa encontrada, como em develop. Ele não foi mudado, para não mexer nas respostas gravadas; o formato de referência é o do Verde real.
- **Respostas gravadas:** nenhuma mudou. Nenhum caso gravado termina num cadastro bem-sucedido com CEP (os de cadastro usam um CPF que a #497 já desvia).
- **Testes:** `tests/subgrafos/test_cadastro_cep.py` (o formato, a chave ausente com CEP fora do formato, o POST `/pessoa` igual) e `tests/api/test_cadastro_cep_resposta.py` (o caminho inteiro, cadastro → `consultar_cep` → resposta, com o CEP e os ids).
- **Tykhe:** entra no aviso único (#531), junto com a #210 e a #211, e na lista de bloqueios da `main`.

## O relógio do TTL nos testes (2026-11-19)

- **O defeito era do teste.** Com `TTL_INATIVIDADE_HORAS=0`, a Maria pergunta se a pessoa quer continuar quando o intervalo desde a última atividade é maior que zero. No Windows, o relógio anda em degraus de cerca de 15 ms, e a criação e a resposta às vezes caíam no mesmo degrau: o intervalo dava zero, e o teste falhava de vez em quando (`ttl_c0_confirmacao` da pr2, 1 vez em cerca de 14, achado no PR #541). No Linux do CI o degrau é bem menor. Na produção, com 24 h, isso não acontece.
- **A correção:** o teste diz que o tempo passou. `tests/api/relogio.py` troca o relógio que o TTL lê por um 1 segundo à frente do real. Ele vale nos 27 cenários da pr2 que definem o TTL e nos 3 arquivos de teste que o zeram (`test_ttl_inatividade.py`, `test_destino.py` e `test_webhook_whatsapp.py`). O `test_spec_api_pr2.py` já para o relógio de propósito, para conferir o intervalo zero, e não mudou. O código da Maria não mudou. Conferido com 20 rodadas seguidas, sem falha.

## A permissão do sentimento fica só na develop (decidido em 2026-12-14, #729)

- **Decisão da Nicole:** a permissão do projeto `sentimento-zdr` (#714) volta a valer só na `develop`, como a análise de sentimento (#717, 10/12). O apply da staging que esperava aprovação (execução 49319415580) foi cancelado em 14/12, sem nada aplicado.
- **Por quê:** a esteira promove a `develop` inteira. A promoção de 14/12 (#726 e #727), feita para levar a #724, levou a permissão para a `staging` e a `main`, e o drift avisou "1 a criar". Desfazer o PR #715 não resolve: para continuar na `develop`, ele teria que voltar, e a próxima promoção o levaria de novo.
- **Como:** variável `sentimento_zdr_ativo`, com padrão `false`, e `count` no recurso. É o mesmo jeito que o código já usa para a análise: `analise_de_sentimento_permitida()` a desliga no release e na produção. Em 2027, um PR liga a chave, e o apply segue a esteira de staging (#717).
- **Sem impacto no atendimento** (conferido em 14/12):
  - a task definition do release tem `MARIA_AMBIENTE=release`, então o código não classifica ali;
  - o log do release não tem evento com `sentimento` nem `AccessDeniedException` desde a promoção;
  - controle: a mesma consulta acha os eventos `resposta_recebida`.
- **O drift no push** foi tratado em separado (#728).

## Pendências operacionais

- **Remover o worktree de captura.** As fixtures de contrato e a caracterização da dupla contagem foram gravadas num worktree destacado de `develop` @ `4e695f2`, registrado no git local de quem fez a captura (`git worktree list`). Ele é removido com `git worktree remove <caminho>` depois que as fixtures estiverem no primeiro commit de `migration` (feito na fundação) e o teste de caracterização (`caracterizacao-tokens-subgrafo.test.ts`, já copiado para fora do worktree) tiver sido traduzido no módulo `subgrafos`.
- **Build da imagem Docker** não pôde ser rodado na máquina da fundação: o Docker Desktop não inicia porque a virtualização está desativada ali (WSL2). A verificação passou para o job `imagem` do CI. Localmente, só foi possível simular a instalação da imagem (`uv sync --frozen --no-dev --no-editable` num diretório limpo, sem o código-fonte solto): o servidor subiu com `APP_ENV=production` e o `/health` respondeu 200.
