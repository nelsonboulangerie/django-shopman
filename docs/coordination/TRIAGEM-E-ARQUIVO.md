# Proposta ao Chefe · Triagem e arquivo reversível

[Pedido #6147](https://github.com/nelsonboulangerie/django-shopman/issues/6147) · [DEV-2026-1818](commitments/DEV-2026-1818.json) · Engenharia · primeira revisão proposta em 04/01/2027.

**Decisão solicitada.** Como garantir que todo pedido de produto receba um destino explícito, inclusive entre sessões e agentes diferentes? Levar à revisão do Chefe. Até a decisão e a implementação dos controles, continuam valendo os [estados atuais](commitments/README.md). Este texto não cria um estado aceito pelos scripts.

## O que o Chefe deve ver

Hoje, `make estado` mostra as frentes, travas, alertas de produção e PRs. `make commitments issues=1` e a [cobrança semanal](https://github.com/nelsonboulangerie/django-shopman/issues/2542) cobrem pendências. Um PR de documentação pode sair do painel após o merge com o pedido ainda aberto. Uma data de revisão também pode vencer sem um próximo passo decidido.

Propor no painel de retomada e na revisão semanal uma seção curta com três grupos. Mostrar contagem, itens mais antigos, IDs, origem, motivo de aparecer agora e caminho para a lista completa. Não exigir que o dono transporte a conversa entre agentes.

1. Pedidos novos sem destino, mesmo antes de vencer. Incluir os que chegaram por documentação ou issue. Reconciliar pedido e registro por ID e apontar órfãos.
2. Revisões devidas, itens sem executor ou com sucessor sem vínculo válido. Mostrar a última decisão e o que falta.
3. Itens arquivados com data atingida ou evidência nova que satisfaz a condição de retorno. Agrupar duplicatas e informar a evidência. Se o gatilho não for observável pelo sistema, revisão em data certa pelo responsável.

## Destinos propostos

| Decisão | O que precisa permanecer recuperável |
|---|---|
| Incorporar | Frente, tarefa, responsável, critério de aceite e link de volta. |
| Planejar para depois | Ainda se quer fazer. Registrar sequência ou marco, próximo passo, responsável e revisão. |
| Bloquear | Existe impedimento concreto. Nomear quem pode removê-lo e quando rever. Respeitar a regra atual para falta de executor. |
| Arquivar em quarentena | A conveniência está em aberto. Conservar a razão, a hipótese que perdeu força, o que a faria voltar, responsável e data limite de reavaliação. Sair do trabalho ativo, continuar pesquisável. |
| Descartar em última instância | Decisão explícita do dono sobre a proposta, com motivo, data, autoria e prova. Preservar histórico e permitir novo pedido ligado ao antigo se o contexto mudar. |

Entrega continua a exigir prova. Duplicata ou desdobramento aponta ao sucessor rastreável. Ausência de sinal, idade, custo de triagem e falha em consultar uma fonte nunca justificam descarte. Não transferir em massa itens vencidos para o arquivo. Preservar obrigações de segurança, incidentes e compromissos vinculantes nas rotinas que os regem.

## Quarentena com retorno verificável

- Usar primeiro o que ocorrer entre data e fato novo. Levar de volta à triagem com o mesmo ID e o histórico da decisão. Nada volta diretamente à implementação. Renovar só com justificativa, responsável e nova revisão. Manter visíveis idade original e renovações.
- Exemplo fictício. Um canal comercial fica arquivado por falta de demanda demonstrada. Um pedido formal de piloto de um cliente é evidência para reavaliar antes da data. Sem pedido, a data ainda traz o assunto de volta. Uma renovação exige dizer o que mudou e qual evidência ainda falta.
- Avaliar `ARQUIVADO` como estado reversível, não terminal, ou uma representação equivalente no registro canônico. Evitar uma segunda fila editada à mão. Preservar as dez colunas até migração explícita. Uma issue deve continuar localizável, com link para o compromisso e situação coerente. Não usar fechamento como “não planejado” para representar quarentena.
- Antes de adotar, mapear consumidores de estados e atualizar em conjunto validador, índice, painel, relatório semanal, busca de dormentes, CI, regras de agentes e documentação. Sem implementação, usar somente o fluxo vigente e registrar a proposta na issue. Distinguir o arquivo de demandas da pasta histórica de planos.

## Aceite e primeira decisão

Simular pedido novo com PR documental já integrado, reabertura antecipada por evidência, volta por prazo, gatilhos simultâneos, indisponibilidade da fonte, mudança de agente, sucessor ausente e descarte sem prova. Confirmar que duas execuções geram uma única pendência por ID, que o painel continua curto e que o relatório completo permite encontrar cada registro. Falha de leitura deve aparecer como lacuna. Conferir também que um compromisso antigo mantém o sentido original.

Na primeira revisão, pedir ao Chefe que escolha o primeiro teste, registre em #6147 o executor ou impedimento, a prova esperada e a próxima data. Medir pedidos sem destino por idade, itens que voltaram no prazo e itens com sucessor ausente. Conferir a existência de uma decisão real ao reabrir o painel. A queda bruta de vencidos, sozinha, não demonstra melhora.
