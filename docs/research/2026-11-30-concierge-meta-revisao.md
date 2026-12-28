# Concierge | Meta-revisão da revisão adversarial (30/11/2026)

Revisa o [#3757](https://github.com/nelsonboulangerie/django-shopman/pull/3757)
(`docs/research/2026-11-30-concierge-revisao-adversarial.md`, base `9d3147b86`), que respondeu ao
[roteiro do #3756](2026-11-30-concierge-revisao-adversarial-roteiro.md). Código lido em `2496f9070`
(main, depois do #3755). Compromisso: DEV-2026-103.

## Veredito

1. **Parcial.** As medições conferem, e a direção (o modelo interpreta, o código compõe, testes que mudam um fato só) se aproveita. **[MEDIDO]** na tabela abaixo.
2. **Mas ela olhou a leitura e não olhou a composição nem a conferência**, que é onde o replay de 30/11 quebrou: a conferência aprova o que o dono reprova e reprovaria o que ele quer. **[MEDIDO]** em `confer()`.
3. **Sem consertar essa régua primeiro, nenhum dos caminhos A, B ou C pode ser medido**, porque o placar e o portão de envio premiam a oferta não pedida. **[INFERÊNCIA]**

## Afirmação da revisão × confere? × prova

| Afirmação da revisão | Confere? | Prova |
|---|---|---|
| 4 arquivos de teste (baguete, bateria 30/11, fora de venda, horário) passam: `48 passed` | Sim | **[MEDIDO]** Mesmo comando em `2496f9070`: `61 passed in 188s`. Os 13 a mais vieram do #3755. |
| "A ainda pode oferecer a próxima fornada sem pedido" | Era verdade na base dela; corrigido depois | **[MEDIDO]** `a298cb36e` (#3755) não é ancestral de `9d3147b86`. Hoje a próxima fornada só sai quando a fala pergunta "quando". |
| "O placar recompensa" oferecer passo seguinte: `has_next_step("Indisponível.")` falso, com "Volta amanhã." verdadeiro | Sim, e é pior do que ela disse | **[MEDIDO]** Reproduzido. E a mesma função está dentro da conferência antes do envio (`conference.py:31,156`), não só no placar. Ver achado 1. |
| `faq_answer.inventions` aceita "Domingo a loja está aberta" com a fonte "fechada" | Sim | **[MEDIDO]** Reproduzido: `inventions(...) == []`. A função só olha referência, número e travessão (`faq_answer.py:95`). |
| US$ 0,00009 por mensagem e p95 de 1,22 s (porteiro + leitura) | Sim | **[MEDIDO]** `docs/reports/concierge-ensaio.md:241`: "US$ 0.000090 · p95 1224 ms" (#2911). |
| Números de produção do roteiro (68/68, 5/5, 220/221, 60/85, 76/85, 23/24) | Copiados do roteiro, não medidos por ela | **[MEDIDO]** Batem com a seção 4 do roteiro. Não os rodei de novo: a bateria chama IA paga e o SQLite local é de 02/09, sem migrar. |
| "11 de 39 mensagens dependentes de contexto exigiam fala da equipe" | Sim | **[MEDIDO]** `OBS0310-L`, linha 36: "resposta da equipe que o sistema não viu (11)". A janela é 26/09 a 03/10, não "outubro". |
| "O núcleo já verifica validade dos fatos e recibos de ações" | Verdade, mas não vale para o turno que falhou | **[MEDIDO]** `verify()` roda só dentro do motor do pacote (`reply/compose.py:113`). O motor só pega turno de **uma** bolha (`service.py:1082`, `len(inbound) != 1 → None`) e das classes ligadas. A consulta de estoque sai de `intents.execute`/`compose`, que não chama `verify()`. |
| Custos de A, B e C (US$ 0,00044 / 0,00216 / 0,00078) | Coerentes como cenário | **[INFERÊNCIA]** Marcados como inferência por ela mesma; premissa de 1.000/100 tokens é razoável. B não precisa redigir com Pro; Flash com fatos já custaria perto de C. |
| "A casa decide uma vez; outra grafia ou variante dispensam decisão nova" | Não demonstrado | **[MEDIDO]** `git log` desde 23/11: 31 commits `fix(nice)` ou `fix(concierge)`, 6 só em 30/11. **[INFERÊNCIA]** Desses 6, uns 4 são de composição ou política (citar os dois, item esgotado como frase, próxima fornada, alternativa de outra família), não de grafia. A área cinza que sobra não é léxica. |
| Prova em 7 dias com A, B e C em sombra | Inviável como escrita | **[INFERÊNCIA]** B e C não existem em código. Montar dois braços, congelar 60 turnos com resposta aceitável e rodar sombra em 7 dias não cabe, e o critério dela usa o placar viciado do achado 1. |

## Achados que a revisão não viu

1. **A conferência inverte a regra 2 do dono.** **[MEDIDO]** Rodei `conversational_commerce.reply.confer()`:
   - resposta parecida com a do replay (linha repetida, suco, "Quer algum?"), `by_construction=True` → `send`, os três checks `pass`;
   - a resposta que o dono pede, só "“Pain de Campagne” está indisponível hoje." → `fallback`, `useful=fail, no_next_step`.

   Em sombra não muda nada; ligada, ela trocaria a resposta certa pela segura e deixaria passar a errada.
2. **"Por molde" é dado como "correto".** **[MEDIDO]** `confer()`: `by_construction` dá `correct=pass` sem olhar o texto montado (`reply/conference.py:105`). Molde sobre fato garante cada frase, não a resposta inteira.
3. **O detector de repetição existe e não está ligado.** **[MEDIDO]** `conversation_eval.repeated_sentence()` devolve `True` para o texto do replay, mas a conferência importa só `has_next_step` (`conference.py:31`). O juiz Jev recebe a resposta sem valores (`triage.house_line`) e só "contradicts" reprova.
4. **O suco vem do motor de substitutos da Loja, não da Concierge.** **[MEDIDO]** `intents._alternatives` → `shop/services/substitutes.find` → similaridade do Offerman (palavra-chave, coleção, peso, faixa de preço de ±30%). A fronteira da casa é só `must_match: ["sabor"]` (`config/instances/nelson.json:1815`), e "ausência de dado não é divergência" (`substitutes.py:217`). **[INFERÊNCIA]** O suco não tem `sabor` cadastrado, cai na faixa de preço (R$ 16 contra R$ 22) e passa.

## O replay de 30/11 contra a proposta da revisão (C)

| Problema | C evitaria? | Mecanismo |
|---|---|---|
| Linha duplicada | **Não pelo que ela descreve.** **[INFERÊNCIA]** | "Código compõe" é o `compose()` de hoje, que deduplica por bloco inteiro (`_same_block`), e o bloco com alternativa difere do bloco sem. Nenhuma regra dela trata repetição. Evitaria: `repeated_sentence` no portão, e uma afirmação por SKU por turno. |
| Suco no lugar de pão | **Sim, mas por política, não por mecanismo.** **[INFERÊNCIA]** | A linha "estoque negativo produz só Indisponível" corta toda alternativa. Só que, com a conferência de hoje ligada, essa resposta cai em `fallback` (achado 1). B pioraria: o pacote de fatos incluiria o suco e o verificador só confere se o fato existe, não se é pertinente. |
| Conferência aprovou tudo | **Não.** **[INFERÊNCIA]** | A revisão não lê `conference.py`, conta a conferência Jev como custo de A e usa o placar com `has_next_step` como controle do ensaio. |

## O que falta para uma implementação excelente

- **Aproveitar da revisão** **[INFERÊNCIA]**: modelo só interpreta; código compõe a partir do fato vivo; nome curto resolvido por contexto, depois padrão da casa, depois pergunta; testes que mudam um fato só (estoque, data, contexto) e exigem que só a parte correspondente mude; a métrica "decisões novas do dono por 100 turnos", que mede exatamente a área cinza.
- **Errado ou insuficiente** **[INFERÊNCIA]**: tratou o problema como leitura; não abriu composição nem conferência; o ensaio compara braços inexistentes com uma régua que premia a oferta.
- **A lacuna das duas** **[INFERÊNCIA]**: as regras do dono não existem como **contrato executável da resposta**. Cada regra virou conserto num ponto (próxima fornada, alternativa do fora de venda), e a regra geral ("só o perguntado") nunca foi escrita como propriedade que todo texto que sai tem de cumprir. Sem esse contrato, A acumula casos, B não tem como ser verificado, e C herda os dois problemas. Qualquer caminho precisa dele primeiro.

## Plano mínimo

**Contrato da resposta**, funções puras sobre (fala, atos lidos, fatos do turno, texto), no pacote ou ao lado da conferência:

1. nenhuma frase repetida (já existe: `repeated_sentence`);
2. todo produto perguntado tem resposta (a trava "cita os N" do #3755 vira propriedade);
3. nenhum produto citado fora dos perguntados, salvo pedido explícito de sugestão (regra 2 do dono);
4. preço, estoque e data só de fato do turno (`verify()` já faz para o motor);
5. sem travessão e sem motivo de indisponível;
6. "útil" deixa de exigir próximo passo quando o ato é consulta.

**Primeiro passo, uma semana, sem tocar na Concierge congelada** **[INFERÊNCIA]**: escrever o contrato como verificador offline e passá-lo sobre (a) as respostas do replay de 7 dias, que já estão no banco, via `concierge_conversation_eval --replay` (parte grátis); (b) a bateria e os cartões, `concierge_eval --battery --cards`; (c) uma matriz que muda um fato só: cada consulta da bateria × {à venda, esgotado, fora de venda} × {1 bolha, 3 bolhas}.

**Como medir e o que decide** **[INFERÊNCIA]**:
- Prova: o contrato acusa os três defeitos do replay de 30/11 e não acusa nenhuma resposta que o dono já aprovou (zero falso alarme nos 5 cartões).
- Derruba A: se, ligadas as seis regras, a matriz ainda produzir violações que pedem regra nova (decisão do dono) a cada rodada, o motor de moldes não fecha e B entra em sombra, usando **o mesmo contrato** como portão.
- Confirma A/C: violações na matriz caem a zero e a semana seguinte de replay pago (`--replay --paid`, US$ 0,02 a 0,09 por rodada) não traz classe nova de defeito.
- Custo: o contrato é código, US$ 0 por mensagem; o p95 não muda.

## Adendo, pergunta do dono: o framework está servindo? O problema é da base?

**O framework já tem a regra certa, e o turno que falhou passou por fora dele.**

- **[MEDIDO]** O pacote tem 13.160 linhas; a adaptação da Nice (`shopman/storefront/concierge/`) tem 26.925, das quais 2.890 só em `intents.py`, o caminho antigo que respondeu o replay.
- **[MEDIDO]** A regra 2 do dono já está no pacote: `recommend` só com necessidade declarada (`need_explicit`) e limite de iniciativa não pedida por episódio (`catalog/preconditions.py:28,200,292`). As alternativas do caminho antigo (`intents._offer_alternatives`) não passam por essa política.
- **[MEDIDO]** O pacote não tem movimento nem molde de disponibilidade. Os moldes de `inform` são só horário e preço (`inform.price` ficou sem frase em 22/11; em 28/12 o dono deu a frase do preço, a mesma de "tem X?"). Logo, "tem X?" nunca é atendido pelo motor: sai sempre do caminho antigo, com composição e alternativas próprias.
- **[MEDIDO]** O motor só pega turno de uma bolha (`service.py:1082`) e de classe ligada no `Shop`; as três chaves nascem desligadas. **[INFERÊNCIA]** Não medi quanto do tráfego real passou pelo motor; o log `concierge.turn_framework.legacy` com o motivo (`class_off`, `no_nice_template`) é o que conta.
- **[MEDIDO]** Parte do defeito é **da base**: o `confer()` que exige próximo passo para ser "útil" e dá "correto" a quem é por molde mora no pacote (`reply/conference.py:105,112`), não na Nice.

**[INFERÊNCIA] Sim, estamos resolvendo na implementação o que pertence à base.** O contrato da resposta é estrutural (atos lidos, itens citados, frases), sem língua nem padaria, e cabe no pacote puro (ADR-049), ao lado de `verify()` e `confer()`. A ordem que decorre:

1. o contrato entra no pacote, e o `confer()` usa ele (útil = respondeu tudo o que foi perguntado, não "tem próximo passo");
2. o pacote ganha o movimento de disponibilidade (à venda, esgotado, fora de venda), com a alternativa sujeita à mesma política do `recommend`;
3. a consulta de estoque migra do `intents.py` para o motor, e o caminho antigo encolhe em vez de crescer.

Enquanto a consulta não passar pelo motor, cada conserto no `intents.py` é feito fora da base e não vale para o próximo caso de uso do framework.

## Adendo: substitutos × complementos (episódio do suco)

- **[MEDIDO] A separação existe e a Concierge usa o motor certo.** Complemento: `shop/projections/suggestions.suggest`, regra `suggestion.complement`, com portão de função (`distinct_from_cart`: `natureza` + `sabor`). Substituto: `shop/services/substitutes.find`; o `suggest("substitute")` recusa e aponta para ele. `intents._alternatives` chama `substitutes.find`, não o de complementos.
- **[MEDIDO] O defeito está dentro do motor de substitutos.** Da regra `suggestion.substitute`, só `must_match` é lido (`substitutes._same_boundary`). `prefer`, `approximate`, `price_band` e `cross_collection_when_empty` são validados no Admin e gravados no descritor, mas nenhum código os lê; a pontuação usa constantes do Offerman (`PRICE_BAND = 0.3`, pesos fixos). O Admin mostra uma política que o motor não aplica.
- **[MEDIDO]** A fronteira do substituto é só `sabor`; falta `natureza` (comida, bebida), que o motor de complementos já usa como portão. E item sem o atributo cadastrado passa ("ausência de dado não é divergência").
- **[INFERÊNCIA]** O suco entrou por palavra-chave ou coleção em comum, caiu na faixa de preço e não tinha `sabor` divergente cadastrado. Não conferi os atributos do suco no banco do ar.
- Registrado na [#3766](https://github.com/nelsonboulangerie/django-shopman/issues/3766).

## Pergunta de produto para o dono (uma linha)

Quando o cliente pergunta "tem X?" e X está indisponível: **1)** só "indisponível", nada mais; **2)** oferecer alternativa, só da mesma família (pão por pão).
