# CONCIERGE-RECONSTRUCAO-PLANO: um turno só, o do framework

Aprovado pelo dono em 30/11/2026 ("Sim, reconstrua!"), depois da prova de entendimento em
[cláusulas pétreas](../research/2026-11-30-concierge-clausulas-petreas.md). Fecha a #3767.
Compromisso: DEV-2026-104.

> **Emenda de 28/12/2026.** O dono: "não preciso da concierge atual. assim que for possivel meu teste, ligue a nova, apenas para o meu contato, claro! e ponto final." O alvo deixa de ser o `engine.turn()` e passa a ser o
> turno novo (`shopman/shop/conversational/turn`, ligado em `concierge/turn_run.py`): a IA lê a tela da loja, pede ações e
> escreve; a loja decide, e o código confere o texto. Seguem valendo: um lugar só decide, nenhuma queda para o antigo, e
> nenhuma fonte de fato própria. As ondas abaixo ficam como registro. O código do motor sai em PR próprio, depois do teste
> do dono (#6173).

## O alvo

O turno da Nice é `engine.turn()` do `conversational-commerce`, e nada mais. A Nice é perfil,
portas e frases da casa. O caminho antigo (`intents.py`, `dialogue.py`, a composição dele, a
redação de FAQ por IA, as alternativas) **sai**: não fica como queda. Onde o motor não sabe, ele
se abstém pelo caminho nobre (verificar com a equipe, com dono e prazo), nunca por outro decisor.

**Um lugar só decide: o motor do framework**, que se alimenta agnosticamente do backend
(dono, 30/11: "se alimenta, agnosticamente, do nosso Core/Backend/Projections/Etc, confere?").
O motor lê fatos só pelas portas de leitura do Shopman (`shopman/shop/conversational/`, N4) e
age só pelo executor do contrato de efeito (N6); nunca importa o Shopman (K38). **O adaptador
da Nice não tem fonte de fato própria:** catálogo, estoque, preço, horário, FAQ, sacola e
pedido vêm de porta sobre os cores, os services do orquestrador e as projections. Nada de
consulta direta a model nem cópia de regra de negócio dentro de `concierge/`.

Por que cortar sem sombra (D-045, decisão do dono): a Concierge responde só ao dono (allowlist). Não há cliente
exposto; o corte não precisa de meses de sombra.

## Ondas

Cada onda é um PR, no núcleo primeiro. Nada de regra da casa em código: o que é da casa vira
linha de perfil ou dado.

| Onda | O quê | Onde | Prova |
|---|---|---|---|
| **O1** | "Tem X?" vira movimento: `inform` responde disponibilidade pela promessa de hoje (à venda, indisponível, fora de venda). Indisponível sem motivo; a alternativa vem do O8, por `recommend`. Contrato da promessa: `promisable` é `Known(bool)` | núcleo, porta de leitura do Shopman | `tests/engine/test_availability.py` (6 casos, inclusive "não sei" nunca vira "indisponível" e o mesmo item duas vezes sai uma vez) |
| **O1b** | "Tem X?" de item que só sai mais tarde hoje diz "Disponível a partir das 15h", a mesma regra da Loja; "disponível hoje" sem hora sugeriria "agora". A porta de promessa separa o que há em mãos do que é esperado, com a hora | núcleo + porta de leitura | caso com estoque zero e fornada às 15h (#3792) |
| **O1c** | "Tem X?" com X à venda confirma e oferece o próximo passo natural sobre o item pedido: quantos, ou reservar (D-046); o preço pode vir junto. É a pergunta que leva ao `change_cart`, não iniciativa de outro produto, e não conta no limite de iniciativa não pedida | núcleo (`inform` com a pergunta da quantidade) + frase da Nice | "tem pão de campanha?" responde "Tem, sim" e pergunta quantos; "2" na resposta põe dois na sacola |
| **O2** | Resolução de referência como porta: o modelo devolve o trecho ("baguete"); a porta de leitura resolve com a conversa e a sacola (um, vários, nenhum); o padrão da casa (baguete é Tradition) é linha de perfil. Vários vira `ask_clarification.which`. O leitor deixa de chamar `intents.read_cart_item` | núcleo + adaptador | casos da bateria de 30/11 (baguete com e sem contexto, brioche, campagne no singular, Chausson) passando pelo motor |
| **O3** | Rajada é um evento: as bolhas que chegam juntas entram como uma fala só no passo RECEBER. Cai o `len(inbound) != 1` | núcleo (`turn`), `service.py` | a fala do replay de 30/11 ("Boa tarde / Tudo bem? / Ainda tem pão champagne e folhado de maçã?") respondida pelo motor |
| **O4** | Contrato estrutural da resposta no núcleo: toda necessidade lida tem parte; nada é oferecido sem `recommend` elegível; nenhuma parte repete outra. A conferência deixa de exigir "próximo passo"; juiz por modelo só depois de medido contra pessoa (v2 2.6) | núcleo (`reply/`) | o replay de 30/11 reprovado pelo contrato; o "Indisponível." seco aprovado |
| **O5** | FAQ por molde: `knowledge` devolve a pergunta frequente com lastro, e a resposta cita o texto aprovado. Sem redação por IA. Horário e feriado só pelo relógio da casa | núcleo + adaptador | `concierge_faq_eval` pelo motor, sem `answer_with_model` |
| **O6** | Frases da Nice para os moldes novos, reaproveitando as que o dono já aprovou (`CONCIERGE_NOT_FOR_SALE`, a do indisponível de 30/11) | adaptador (`turn_framework.NICE_TEMPLATE_COPY`) | prévia lado a lado com a frase de hoje |
| **O7** | O corte, sem sombra (D-045: "Só o novo!"): quando a bateria e os cartões passarem pelo motor, `service.run_turn` chama só o motor e o código do caminho antigo é apagado no mesmo PR, junto com as réguas que só ele usa. Nenhuma queda para o velho | adaptador | bateria e cartões pelo motor, replay pago, e o caminho antigo fora do repositório |
| **O8** | Indisponível oferece **uma** alternativa relevante, por padrão (D-043, que vale sobre a v2 e supera o X5): `recommend` fica elegível quando o item pedido está indisponível, sob a restrição de conselheiro (uma iniciativa não pedida por conversa, recusa respeitada). Sem alternativa relevante, só "indisponível". O motor de substitutos lê a regra inteira e ganha portão de natureza (#3766). A próxima fornada só quando o cliente pergunta quando | núcleo + loja | replay de 30/11: Campagne esgotado oferece pão, nunca suco; sem pão à venda, só "indisponível" |

## Regras da reconstrução

1. **Núcleo primeiro.** Se o adaptador precisa de algo que o núcleo não tem, o PR do adaptador para e a mudança vai ao núcleo (plano do adaptador, seção 8).
2. **Nenhuma lista de palavras decide no meio do turno.** Palavra só no portão sem modelo (cortesia) e como queda quando o modelo cai.
3. **Nenhum conserto no caminho antigo**, salvo defeito que afirme algo falso ao dono antes do O7.
4. **A régua mede o que importa:** respondeu tudo o que foi perguntado, nada além do que a política permite, nada falso, nada repetido.
5. **Nenhuma fonte de fato no adaptador da Nice.** Fato novo que o motor precisa vira operação de porta sobre o backend, com teste de conformidade, nunca consulta dentro de `concierge/`.
