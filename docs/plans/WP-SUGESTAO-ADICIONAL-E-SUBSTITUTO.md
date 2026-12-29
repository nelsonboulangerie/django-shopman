# WP-SUGESTÃO — Adicional que combina e substituto à altura: um motor, dois objetivos

> Estado: **proposto (2026-09-04), perguntas respondidas pelo dono no mesmo dia (abaixo).** Nasce do piloto do
> concierge: a regra de adicional em vigor ("o item mais popular que não está na
> sacola", a mesma do carrinho do site) ofereceu Água a quem levava pão. O dono
> pediu um mecanismo **simples, robusto e elegante**, o mesmo para o site e para o
> chat, e um irmão para substituição quando o item pedido não existe ou acabou.
>
> | # | Pergunta | Recomendado (a confirmar) |
> |---|---|---|
> | 1 | Sinais | histórico de vendas (co-ocorrência, ano inteiro com peso decrescente) + três facetas de vocação do SKU (natureza, sabor, consumo) + coleção + palavras-chave + gramatura. **Sem** "combina com" por SKU como pré-requisito; ele existe só como ajuste fino, opcional |
> | 2 | Onde vive a regra | `shop/projections/suggestions.py`, uma função pura sobre uma tabela de afinidade recalculada de madrugada |
> | 3 | Quem consome | carrinho do site (hoje `build_cart.upsell`), concierge (`review_order.suggestion` e `set_item` sem estoque), PDV depois |
> | 4 | Palavras-chave | as que já existem em `Product.keywords`; a IA do Gestor **sugere** no painel do produto, o gestor aprova |
> | 5 | Explicabilidade | toda sugestão carrega `reasons` (códigos); o Admin mostra e o B.I. mede aceitação |

## O que já existe (o WP não inventa sinal)

| Sinal | Onde | Estado |
|---|---|---|
| Substituto por palavras-chave + mesma coleção + pontuação | `packages/offerman/.../contrib/substitutes/substitutes.py::find_substitutes` (`Product.keywords`) | no ar; é o que o estoque devolve em `CartUnavailableError.substitutes` |
| Vocação do SKU: leitura (consumo no local / para levar / híbrido), tipo de bebida, peso de salão | `shopman/backstage/models/consumption.py` (`ConsumptionRole`, `ProductConsumptionTag`) | no ar, alimenta o B.I. |
| Histórico de vendas com itens por venda | `backstage_historicalsale` / `historicalsaleitem` (81 mil vendas importadas) + pedidos nativos (`orderman_order`/`orderitem`) | no ar |
| Popularidade | `shop/projections/storefront_context.popular_skus` (favoritos do Guestman) | no ar, fraco: favorito ≠ vendido |
| Portões de canal e disponibilidade | `catalog_context.visible_skus_in_channel`, `listing_sellable_map`, `availability.check` | no ar; já filtram o adicional de hoje |
| Assist de IA no painel do produto | `shopman/backstage/api/catalog.py::CatalogAiAssistView` + `shop/services/copy_assist` | no ar para descrição e legenda |

O que falta é **um lugar** que combine esses sinais com pesos, e não uma regra por superfície.

## A vocação do produto: três facetas, nenhuma coleção nova

O "papel de consumo" de hoje (`ConsumptionRole`: consome aqui / leva / híbrido,
bebida preparada / pronta, peso de salão) responde "senta ou leva" para o B.I. e
fica como está. O motor precisa de mais duas perguntas, e cada uma é uma
**faceta do produto**, não uma coleção:

| Faceta | Valores | Para quê |
|---|---|---|
| Natureza | comida · bebida · acompanhamento (manteiga, geleia, molho) · outro (varejo, grão) | regras de adicional genéricas: comida → acompanhamento, comida → bebida, bebida → bebida |
| Sabor | doce · salgado · neutro | fronteira do substituto (doce → doce) e a regra doce → café |
| Consumo | o papel de hoje, intocado | contexto de salão × balcão (B.I. e filtro do adicional) |

Moram no mesmo registro de vocação do SKU (`ProductConsumptionTag` ganha
`nature` e `flavor`), editáveis no painel do produto e sugeridas pela IA.
Coleção continua sendo o mapa do cliente, publicada por mérito de vitrine: não
se cria coleção para o motor, nem coleção oculta, nem regra de "só a primária".
Carga inicial derivada das coleções atuais (doces → doce, bebidas → bebida) e
revisada uma vez; produto novo nasce com sugestão da IA e aprovação do gestor.
Faceta em branco vira "outro/neutro" e o motor cai para coleção e palavras-chave.

## Desenho: um motor, dois objetivos

```
suggest(objective, *, cart_skus, anchor_sku=None, channel_ref, context) -> tuple[Suggestion, ...]
   objective = "complement" (adicional)  |  "substitute" (no lugar de)
   Suggestion = {sku, name, price_display, score, reasons: ("bought_together", "beverage_for_food", "same_collection", "keyword:centeio", ...)}
```

Uma função pura em `shop/projections/suggestions.py`, sem IO além de ler a
tabela de afinidade e o catálogo. Os mesmos **portões** para os dois objetivos:
visível no canal, vendável, disponível agora, fora da sacola (adicional) ou fora
do próprio item (substituto). Sugestão que não passa nos portões não existe.

### Sinais e pesos por objetivo

| Sinal | Adicional | Substituto | Fonte |
|---|---|---|---|
| Co-ocorrência (lift do par no histórico, ano inteiro com peso decrescente) | forte | fraco (quem compra junto não substitui) | tabela de afinidade |
| Natureza complementar (comida → acompanhamento; comida → bebida; bebida → bebida; doce → café) | forte | nulo | facetas |
| Sabor (doce → doce, salgado → salgado) | filtro para doce → café | fronteira | facetas |
| Gramatura (o mais próximo disponível, sem faixa) | nulo | forte | peso por unidade do produto |
| Contexto de consumo (retirada, entrega, salão) | filtro: no salão vale bebida; na entrega não sugere sorvete | filtro | `context` (fulfillment/canal) |
| Mesma coleção | fraco | forte; fora da coleção só quando dentro não há disponível, no mesmo sabor | `Collection` |
| Palavras-chave em comum | nulo | forte | `Product.keywords` |
| Proximidade de nome (fuzz) | nulo | médio | nome |
| Faixa de preço | mais barato que a média da sacola | ±30% do item | listing do canal |
| Popularidade (vendido, não favoritado) | desempate | desempate | tabela de afinidade |
| Ajuste manual ("combina com", "substituível por") | soma, nunca pré-requisito | idem | `Product.metadata["pairs_with"]`, opcional |

O resultado é uma lista curta e ordenada; a superfície decide quantos mostra
(o carrinho do site um, o concierge um por conversa, o substituto até três).

### A tabela de afinidade

Um model pequeno `ProductAffinity(sku_a, sku_b, together_count, lift, window_days,
computed_at)` recalculado pelo `maintenance_worker` (comando
`compute_product_affinity`, uma vez por noite) a partir do histórico importado e
dos pedidos nativos. Robustez: produto novo, sem histórico, cai nos sinais de
vocação e coleção; histórico fino (poucos pares) não gera lift acima do ruído
(mínimo de suporte). Nada é calculado na hora do pedido.

### Palavras-chave com a IA no lugar certo

As palavras-chave já são o coração do substituto e são úteis para busca e SEO.
No painel do produto do Gestor, o mesmo assist que escreve descrição passa a
**sugerir palavras-chave** (a partir de nome, descrição, coleção, vocação); o
gestor aprova ou edita. A IA nunca grava sozinha. Assim o dado nasce barato e
sem ficha por SKU.

## Fases

| Fase | Entrega | Gate |
|---|---|---|
| F1 | **ENTREGUE (04/09, PRs #510 #511 #512).** Registro de atributos com carga derivada; `suggestion.complement`/`substitute` em `RuleConfig` com esquema validado (recusa atributo ou opção inexistente, no save); `ProductAffinity` + `compute_product_affinity` no worker; `suggestions.suggest("complement")` com portões e `reasons`; `build_upsell_suggestion` morto; `CONCIERGE_SUGGEST_ADD_ONS` religado | ✅ `test_the_pilot_cart_gets_coffee_and_never_water` — a sacola do piloto recebe café/acompanhamento com a Água passando nos portões e mesmo assim perdendo |
| F2 | **Refino do Core aprovado pelo dono (04/09):** `find_substitutes` do Offerman deixa de exigir palavra-chave (coleção sozinha já é sinal), a coleção vira preferência em vez de filtro duro (dentro primeiro, fora como reserva), o peso por unidade entra na pontuação (mais próximo ganha) e uma função irmã devolve pontuação e motivos; assinatura atual preservada, um teste por defeito na suíte do Offerman, nota no guia. Por cima, `shop/services/substitutes.find` (que já faz disponibilidade e preço de canal) ganha sabor igual (atributo do tenant). Estoque e concierge consomem | item esgotado devolve até três à altura; produto sem palavra-chave passa a ter substituto |
| F3 | assist de palavras-chave em lote com Search Console/Trends como fonte; Admin lista sugestões com `reasons`; B.I. mede aceitação por superfície | métrica: aceitação ≥ 10% no chat |
| F4 (opcional) | `pairs_with` / `substitute_for` como ajuste fino, e contexto de salão para o PDV | só se F1–F3 pedirem |

## As regras são configuráveis, não fixas em atributo (decidido em 04/09/2026)

O motor não conhece natureza, sabor ou temperatura. Ele lê duas regras da
família `RuleConfig` (as regras configuráveis via Admin que o motor de regras da
casa já avalia por contexto), com esquema pequeno e validado:

```
suggestion.complement:
  pairings: [{when: {attr: natureza, value: comida}, suggest: {attr: natureza, in: [acompanhamento, bebida]}, weight: 3},
             {when: {attr: sabor, value: doce}, suggest: {tag: café}, weight: 2},
             {when: {attr: temperatura, value: quente}, suggest: {attr: temperatura, value: gelado}, weight: 2}]
  affinity_weight: 3        # co-ocorrência (lift) do histórico
  price: below_cart_average
  context: {delivery: {exclude: {attr: temperatura, value: gelado}}}   # exemplo
  per_surface: {web: 1, concierge: 1}

suggestion.substitute:
  must_match: [sabor]
  prefer: [collection]
  approximate: [peso_unidade_g]
  price_band: 0.30
  cross_collection_when_empty: true
```

- **Qualquer atributo do registro** pode aparecer numa regra; a validação recusa
  atributo ou opção que não existe. Atributo novo no Admin amplia o vocabulário
  das regras sem deploy.
- **Regra em branco não quebra**: o adicional roda só com co-ocorrência e portões;
  o substituto só com o Core. Cada atributo cadastrado acrescenta sinal.
- **Defaults seedados** com as regras ditadas pelo dono, inclusive `temperatura`
  (atributo quente / gelado / ambiente, e o par quente → gelado), já na F1.
- **`reasons` citam a regra** que produziu a sugestão; o ajuste no Admin é mensurável.
- **Limite, para não virar ManyChat:** o esquema é só isto (pareamentos, exigir,
  preferir, aproximar, pesos, contexto, por superfície). Regra que precise de mais
  virou lógica, e lógica vai para código com teste.
- **Nomes:** `ref` de atributo e valores de opção são dados do tenant, em
  português, como as coleções `paes` e `folhados`; a convenção de identificador em
  inglês vale para model, campo e tipo de regra (`suggestion.complement`).

Custo sobre a versão fixa: meio dia a um dia (esquema, validação, formulário).

## Refino do Core: o que entra e o que não entra (aprovado em 04/09/2026)

A divisão já existente está certa e fica: o Offerman pontua similaridade de
catálogo (`contrib/substitutes`), o orquestrador aplica a política do tenant
(`shop/services/substitutes.find`: disponibilidade e preço do canal). O Core
muda só onde tem defeito medível hoje:

| Defeito no Core | Refino |
|---|---|
| `if not product_keywords: return []` — produto sem palavra-chave não tem substituto | palavras-chave opcionais; coleção sozinha gera candidatos |
| `same_collection=True` é filtro duro — fora da coleção é impossível | coleção vira preferência (já pontua); fora entra como reserva |
| `unit_weight_g` ignorado | distância relativa de peso na pontuação; o mais próximo ganha |
| só produtos, sem explicação | função irmã devolve `(produto, pontuação, motivos)`; `find_substitutes` mantém a assinatura |

Fora do Core, de propósito: sabor (atributo do tenant, em `shop`), disponibilidade
e preço de canal (já em `shop`), similaridade de nome (o docstring do Offerman
explica por que infla "Pão X/Pão Y").

## Respostas do dono (04/09/2026)

1. **Histórico:** ano inteiro com peso decrescente (custa nada: cálculo noturno).
2. **Vocação:** "comida → acompanhamento" genérico, em vez de manteiga/geleia por SKU; e revisar o papel de consumo com as facetas acima, sem estragar o que o B.I. já lê.
3. **Substituto:** dentro da coleção primeiro, fora como reserva; doce → doce e salgado → salgado são fronteira.
4. **Palavras-chave:** rodar o assist em lote, com peso de SEO: fontes Google que valem são o Search Console (buscas reais que já trazem ao site; API gratuita, exige autorização da propriedade) e o Trends (volume relativo para desempatar sinônimos). Keyword Planner exige conta do Ads: fora.
5. **Gramatura:** o mais próximo disponível, sem faixa.

## O que a F1 fixou, e que o plano não dizia (04/09/2026)

**Portão é portão; sinal é sinal.** O plano lista os portões nominalmente —
visível no canal, vendável, disponível agora, fora da sacola — e **preço não está
entre eles**, está na tabela de sinais. A implementação seguiu isso ao pé da
letra: `price: below_cart_average` é preferência (entra na pontuação), porque um
filtro duro de preço calaria a sugestão numa sacola barata, e "sugestão que não
sai" é pior que "sugestão um pouco cara". Já `context` (não sugerir gelado numa
entrega) é portão de verdade: ali a sugestão seria uma promessa que a casa não
cumpre.

**Sem motivo, sem sugestão.** Candidato que não casa com nenhum pareamento e não
tem afinidade nenhuma não é oferecido. Sem essa regra o motor devolveria o
primeiro SKU em ordem alfabética — o tipo de "sugestão" que não significa nada.

**A cadência mora no comando, não no worker.** O `maintenance_worker` roda o
ciclo a cada 5 minutos e não tem mecanismo de cadência; um ano de cestas não
cabe nisso. Em vez de ensinar cadência ao worker, o `compute_product_affinity`
recusa recalcular com a tabela mais nova que 20h, usando o `computed_at` que ela
já tem como relógio. Quem sabe quanto custa o cálculo é o comando.

**`reasons` não vai para o cliente.** Fica na projection do `shop`, para o Admin
explicar e o B.I. medir. Na tela de quem compra, é só um convite.

## Adicional é complemento, não substituto (23/09/2026)

O dono pôs 2 Croque Madame na sacola e recebeu "Que tal adicionar? Croque
Monsieur". Três portas do motor, todas em `shop/projections/suggestions.py`:

1. **Nada excluía o mesmo papel.** Os três croques moram em `salgados` e têm
   os mesmos atributos (comida/salgado/quente). Agora a **coleção primária
   igual** à de um item da sacola é portão (definição de complemento, não
   configurável), e `distinct_from_cart` (default `["natureza", "sabor"]`) é
   portão configurável: mesmos valores em todos = mesmo papel. Atributo em
   branco nunca exclui.
2. **Afinidade sem teto passava por cima do pareamento.** Quem pede um croque
   para a mesa pede o outro: lift alto, `3×(lift−1)` contra `comida → bebida`
   peso 3. Agora **o pareamento vem primeiro na ordem**; a afinidade ordena
   dentro dele e só fala sozinha quando nenhum pareamento casa.
3. **O pareamento não via a bebida.** A fila do pareamento só ganhava a vaga
   que a afinidade deixasse, em ordem alfabética de SKU. Agora ela é o
   catálogo que de fato casa algum pareamento, por peso. E preço deixou de ser
   motivo sozinho ("mais barato" fazia de qualquer item uma sugestão).

Default novo, a confirmar com o dono: `natureza=bebida → sabor=doce` (peso 2),
o espelho de "doce pede café". Migração `0069` troca a regra no ar só se ela
ainda é a da `0030`; se o gestor mexeu, só acrescenta o portão.

## Os critérios do dono, e o estresse que os mede (23/09/2026, 2ª rodada)

Palavras dele: "a primeira frente de sugestão de complemento deve ser bebida
com comida e comida com bebida"; bebida quente + doce e bebida gelada + salgado
"são preferenciais, mas não devem excluir cruzamentos diferentes"; "bebida com
bebida acho que não"; "se já tem salgado e já tem bebida, oferece um doce,
claro!"; "um sistema bastante útil e inteligente, não algo desumano ou
engessado".

| Sacola | Frente (peso 3) | Preferência (soma) |
|---|---|---|
| só comida | bebida | salgado → gelada (+2) · doce → quente (+2) · temperatura ambiente (pão, folhado, doce) → quente (+1) |
| só bebida | comida | quente → doce (+2) · gelada → salgado (+2) |
| salgado + bebida | doce (3, +1 genérico, +1 "salgado pede doce") | — |
| comida + bebida | doce (+1) | pão → acompanhamento (+2) |
| doce + bebida, sem salgado | pão para levar (`sabor=neutro` + `tag: pao`, +1) | **pergunta aberta** |
| salgado + doce + bebida | nada (a mesa está completa) | — |
| sem bebida disponível | salgado → doce (+1) | — |

Portões novos: `one_per_cart: [natureza=bebida]` (bebida com bebida, não) e
**qualquer coleção em comum**, não só a primária (o Pain au Chocolat é Folhados
e também Doces). Esquema novo: `when` aceita lista (a sacola tem cada uma),
`when_absent` (a sacola não tem nenhuma), `suggest` aceita lista (o candidato
é tudo isso). O histórico e o preço **desempatam**: somam no máximo 0,9, abaixo
do menor degrau entre pesos, então nunca invertem uma preferência.

Saíram: `quente → gelado` (era bebida com bebida) e `doce → tag: café` (a
palavra-chave do seed é `cafe`, sem acento: o pareamento nunca casou).

`propose_product_attributes`: a coleção secundária responde o **sabor** que a
primária deixa em branco, quando as secundárias concordam (Pain au Chocolat →
doce). Natureza e temperatura continuam da primária.

**O estresse** (`shop/tests/test_suggestion_stress.py`): 396 sacolas geradas
sobre um recorte fiel do seed (32 SKUs, coleções e palavras-chave do
`seed.py`, atributos pelo próprio `propose_product_attributes`), histórico de
mesa adversário, casos-limite (tudo esgotado, sem gelada, sem bebida alguma,
sacola com tudo) e uma nota de atendente por sacola, dada por uma rubrica que
não lê os atributos do motor (3 ideal · 2 aceitável · 1 estranho · 0 absurdo).

| | 3 | 2 | 1 | 0 | média |
|---|---|---|---|---|---|
| antes (`main` com #1029) | 84 | 72 | 0 | 240 | 1,00 |
| depois, cardápio como está no seed | 287 | 80 | 11 | 18 | 2,61 |
| depois, Brioche Chocolat curado (`sabor=doce`) | 303 | 93 | 0 | 0 | 2,77 |

Os 29 que sobram (11 com nota 1, 18 com nota 0) são **todos** com o Brioche
Chocolat: ele mora só em Macios (vira `sabor=neutro`, como o pão de forma), sem
palavra-chave, enquanto os irmãos recheados (Pain aux Raisins, Pain au Chocolat)
também estão em Doces. É lacuna de dado, não de peso: com o sabor curado, zero.
Os 2 que ficam são os cruzamentos quando a preferida está esgotada (o
"não exclui" dele), a mercearia sozinha e o doce + bebida, que é a pergunta
aberta.

## Doce + bebida pede salgado, e os pães doces entram em Doces (24/09/2026)

Respostas do dono às três perguntas da rodada anterior:

1. **"Brioche Chocolat é Doce sim. E tem mais opções que provavelmente deveriam
   estar em doces."** Entraram em Doces como coleção ADICIONAL (Macios continua
   a casa deles), no `seed.py` e no alpha: Brioche Chocolat, Cornet de
   Chocolate, Coelhinho de Chocolate, Ursinho e Porquinho. Ficaram de fora por
   dúvida: Cornet (recheio do dia), Melonpan e Kuro Pan ("levemente doce").
   Pain Perdu, Maçã e Bichon au Citron já estavam lá.
2. `propose_product_attributes`: "neutro" é o palpite mais fraco (pão macio não
   é doce nem salgado), e uma secundária que concorda em doce ou salgado o
   vence. Rodado no alpha em 24/09: **0 valores preenchidos**, e não por
   defeito — só 13 produtos estão publicados e vendáveis lá, todos já com os
   três atributos, e nenhum dos cinco novos doces está à venda.
3. **Doce + bebida, sem salgado → 1º um salgado** (peso 3; o leve, de
   temperatura ambiente, +1; com bebida gelada, +2), **2º o pão para levar**
   (peso 1). "Bebida quente ↔ doce, bebida gelada ↔ salgado são bidirecionais e
   não excluem outras sugestões, desde que tenham outro fator preponderante":
   o fator preponderante (bebida ↔ comida, depois o prato que falta) pesa 3; as
   duas afinidades somam por cima, nos dois sentidos, e nunca filtram.

O portão de coleção em comum ganhou uma exceção: não exclui quando os dois têm
valor conhecido e diferente num atributo de `distinct_from_cart`. Folhados
agrupa pela massa, não pela função, e o croissant de presunto e queijo completa
o pain au chocolat em vez de substituí-lo.

| estresse (449 sacolas, Doces corrigidos) | 3 | 2 | 1 | 0 | média |
|---|---|---|---|---|---|
| antes (`main` com #1035) | 311 | 84 | 54 | 0 | 2,57 |
| depois | 424 | 25 | 0 | 0 | 2,94 |

Os 25 com nota 2 são a mercearia sozinha e os cruzamentos quando a preferida
está esgotada. Esse cruzado é o "não exclui" do dono.

## Pão pede mercearia, e as bebidas voltam ao catálogo (24/09/2026, 2ª rodada)

**Pão para levar** (sacola só de pão, sem refeição) → a mercearia é o
complemento principal: o pote genérico pesa 3 e perde para o café (3 + 1); o
pote que VAI naquele pão soma +2 e ganha. **Em refeição** (já há bebida) os
pares de pote não falam — o doce que falta na mesa vem antes.

Pares (peso 2, bônus, nunca filtro; `tag` = palavra-chave do produto,
`collection` = coleção; o lado "pão" exige `sabor=neutro` no MESMO item, pela
condição nova `all`, para a focaccia salgada não pedir o queijo do pão):

| pão | pote |
|---|---|
| Rústicos (baguete, campagne, ciabatta…) | queijo · patê · tapenade · picles · manteiga |
| focaccia · pão italiano | tapenade · azeite |
| campagne | camembert |
| croissant | geleia · mel · manteiga |
| brioche | geleia · doce de leite · mel |
| pain perdu (rabanada) | mel · doce de leite |
| shokupan · **Kuro Pan** (dono: "combinação clássica") | manteiga · geleia |
| pão de hot dog | mostarda |
| pão de hambúrguer | mostarda · picles · queijo · bacon |

E o caminho de volta (pote na sacola → o pão em que ele vai): queijo e patê →
rústico; tapenade → focaccia/italiano; geleia → croissant/brioche/shokupan/Kuro
Pan; manteiga → shokupan/Kuro Pan/rústico; mostarda → hot dog/hambúrguer;
picles → hambúrguer.

⚠️ Hoje a mercearia do alpha é placeholder (preço a definir, fora de venda) e
não há geleia, manteiga, mel, azeite nem doce de leite no catálogo. Os pares
estão prontos e não sugerem nada até o produto existir e estar à venda.

| estresse (722 sacolas, com pão para levar e mercearia) | 3 | 2 | 1 | 0 | média |
|---|---|---|---|---|---|
| antes (#1040) | 555 | 167 | 0 | 0 | 2,77 |
| depois | 684 | 38 | 0 | 0 | 2,95 |

## Referências

- [WHATSAPP-CONCIERGE-PLAN](completed/WHATSAPP-CONCIERGE-PLAN.md) (a sugestão no chat é uma por conversa; desligada até F1)
- `docs/plans/BI-DATA-FOUNDATION-PLAN.md` (vocação de consumo), `packages/offerman/.../contrib/substitutes/`
