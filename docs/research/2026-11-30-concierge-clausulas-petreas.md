# Comércio conversacional | Cláusulas pétreas e onde estão sendo violadas (30/11/2026)

Pedido do dono (30/11): "revisão DESDE A BASE... PROVE que entende a real intenção dessa
empreita". Compromisso: DEV-2026-104. Fontes: [v2](INTELIGENCIA-COMERCIO-CONVERSACIONAL-v2.md)
(referência definitiva), [ADR-049](../decisions/adr-049-comercio-conversacional-pacote-puro.md),
[plano do adaptador](../plans/COMERCIO-CONVERSACIONAL-ADAPTADOR-NICE-PLANO.md). Código lido em
`origin/main` de 30/11.

## A intenção, em cinco linhas

1. **O produto é o framework**, genérico: qualquer canal, qualquer modelo, qualquer sistema de comércio. A Nice é só a primeira instância (dono, 17/11).
2. **A tese:** "um sistema de decisão que fala". A língua fica nas duas bordas (entender e dizer); o meio é um núcleo tipado, pequeno, auditável e reexecutável, que decide (v2 §0 e §1.3).
3. **Verdade por construção:** só afirma o que tem lastro, só promete o que tem dono, só executa o que foi autorizado.
4. **A Nice = perfil + adaptadores + moldes da casa.** Nada de lógica de turno própria: o turno da Nice é o `engine.turn()` do framework (plano do adaptador, N9).
5. **Boa por construção no dia 1**, sem depender de "aprender com dados" (dez conversas por dia não ensinam nada em meses).

## As cláusulas pétreas e o estado de cada uma

| # | Cláusula (fonte) | Hoje | Prova |
|---|---|---|---|
| 1 | **Um lugar só decide**, com ordem fixa: proteger, resolver, esclarecer, e só então vender (v2 §0 decisão 2, §4.1) | **Violada.** Há dois turnos: o motor do framework e o caminho antigo (`intents.py`), e um juiz escolhe entre eles a cada turno | `turn_framework.run` devolve `None` e o caminho antigo responde: com mais de uma bolha (`service.py:1082`), com classe desligada ou sem molde aprovado (`judge`, `turn_framework.py:820`) |
| 2 | **A língua só nas bordas**; o meio é tipado (v2 1.3, C1) | **Violada.** Decisão por listas de palavras no meio do turno | `intents.py` 10 listas, `dialogue.py` 8, `tools.py` 4 (`_ORDER_WORDS`, `_REMOVE_WORDS`, `_FULFILLMENT_WORDS`...). O conserto de 30/11 (`a298cb36e`) decide oferecer ou não a próxima fornada pela presença de "quando", "de novo", "volta" |
| 3 | **Espaço de ações fechado e tipado**: o que não está no catálogo de movimentos não existe (v2 C1, C2) | **Violada.** A consulta de estoque, que é o pedido mais comum, não existe como movimento | Os moldes de `inform` são só horário e preço; não há movimento de disponibilidade. "Tem X?" sai sempre do caminho antigo |
| 4 | **Restrição de conselheiro**: iniciativa comercial só com necessidade declarada, no máximo uma não pedida por episódio, recusa respeitada (v2 4.1, 4.3) | **Existe no núcleo e é contornada.** O caminho antigo oferece substituto sem passar por ela | Núcleo: `catalog/preconditions.py:28,200,292`. Contorno: `intents._offer_alternatives`, ligado em 21/11 (`ac5613750`) |
| 5 | **Substituto na indisponibilidade é experimento X5**, com registro e sorteio, e "para o cliente é só Indisponível" continua valendo (v2 11.5); fica fora do N9 (plano do adaptador, 10) | **Violada.** Foi ao ar como comportamento padrão, sem experimento | `ac5613750` (21/11). O episódio do suco é esse comportamento |
| 6 | **Resposta com prova**: toda afirmação aponta para um fato, recibo, política ou compromisso; a verificação de saída vale para TODA mensagem (v2 4.6) | **Violada no caminho antigo.** `verify()` só roda dentro do motor | `reply/compose.py:113`; o caminho antigo monta por `intents.compose`, que deduplica por bloco e repetiu a linha do Campagne |
| 7 | **Molde é a base; redação por modelo só com prova de que melhora**, e o dono já decidiu que o modelo não redige (v2 4.6, 11.6) | **Violada.** A resposta de FAQ é redigida por IA e vai ao cliente, conferida só por número e travessão | `intents.py:1761` chama `faq_answer.answer_with_model`; `faq_answer.inventions` aceita "aberta" quando a fonte diz "fechada" (reproduzido) |
| 8 | **Juiz automático só depois de medido contra pessoa** (v2 2.6) | **Em sombra, com critério que não está na v2 e contradiz a cláusula 1** | `reply/conference.py`: "útil" exige próximo passo; reprova o "Indisponível." seco e aprova a resposta com o suco (rodado) |
| 9 | **O núcleo é agnóstico e enxuto**; a casa entra como perfil e dado, nunca como código (v2 §0 decisão 10, ADR-049) | **Respeitada no pacote** (K38 verde), **mas o peso foi para fora dele** | Desde 22/11: pacote +3.953 linhas; adaptador da Nice +7.616. O adaptador tem 26.925 linhas, o dobro do núcleo (13.160) |
| 10 | **A régua vem antes do motor**, e mede o que importa (v2 §0 decisão 9, §8) | **Parcial.** As réguas medem leitura e destino; o placar premia oferecer próximo passo | 68/68 na bateria e 5/5 nos cartões com o replay quebrando no ar no mesmo dia; `has_next_step` no placar e no portão |
| 11 | **Política da casa é dado que o motor obedece** (Admin, regra configurável) | **Violada no motor de substitutos.** 4 dos 5 parâmetros da regra são mostrados e validados, mas nenhum código os lê | `suggestion.substitute`: só `must_match` é lido (`substitutes._same_boundary`); #3766 |

## Emenda de 28/12/2026 (cláusulas 1 e 7)

O dono, em 28/12: "não preciso da concierge atual. assim que for possivel meu teste, ligue a nova, apenas para o meu contato, claro! e ponto final."

- **Cláusula 1, como passa a valer:** um lugar só decide, e esse lugar é o turno novo (`shopman/shop/conversational/turn`,
  ligado em `concierge/turn_run.py`), no lugar do `engine.turn()` do framework. A IA lê a conversa e a tela da loja e pede a
  ação; quem decide se ela acontece, e o que fica valendo, é a loja. Não há segundo caminho nem queda para o antigo: sem
  resposta segura, a conversa vai para a equipe.
- **Cláusula 7, como passa a valer:** a IA escreve a resposta. Nome, preço, quantidade e horário entram pelo dado da loja, o
  código confere o texto antes de sair, e "registrado", "cancelado" ou "pago" só saem depois de feito. Alergia, resumo do
  pedido, recibo e cobrança continuam com o texto da casa, sem redação da IA.
- **As outras cláusulas não mudam.** Os itens 1 e 3 de "O que a reconstrução precisa respeitar" se leem com esta emenda.

## O diagnóstico

O plano dizia: o turno da Nice **passa a ser** o turno do framework, e o caminho antigo é só
queda (N9). O que aconteceu foi o contrário: **o caminho antigo continuou sendo o turno**, e o
framework virou um desvio estreito para saudação, horário e fechamento de pedido. Todo defeito
novo foi consertado no caminho antigo, com uma regra a mais, porque era lá que a resposta
saía. Em 8 dias foram 31 consertos na Concierge, 6 só em 30/11 (`git log`). É isso que produz a
"área cinza que nunca fecha": não é falta de inteligência do modelo, é a decisão morando no
lugar errado.

## O que a reconstrução precisa respeitar (para retomar do início)

1. **Um turno só: `engine.turn()`.** O caminho antigo não é queda; ele sai. Onde o motor não sabe responder, a resposta é a abstenção de primeira classe ("vou verificar" com dono e prazo), nunca outro decisor.
2. **O catálogo de movimentos cobre o comércio básico antes de ir ao ar:** informar disponibilidade (à venda, esgotado, fora de venda, quando volta), preço, horário; esclarecer qual; pedido. Movimento novo é versão nova, com precondição e teste.
3. **O modelo só lê** (atos tipados com trecho e confiança). Nenhuma lista de palavras decide no meio.
4. **Toda resposta passa por `verify()`** e por um contrato estrutural no núcleo: tudo o que foi perguntado foi respondido, nada do que não foi perguntado foi oferecido, nada se repete.
5. **A Nice é perfil, portas e moldes.** O que hoje é regra no `intents.py` vira linha de perfil ou dado da casa, ou não existe.
6. **Iniciativa comercial (substituto, próxima fornada, complemento) só pelo movimento `recommend`**, sob a restrição de conselheiro, e só como experimento registrado quando o dono ligar.
