# DIRETRIZES-NO-BI: as diretrizes comerciais vivendo no Shopman

> **Status: 📐 plano, sem código.** Compromisso `DEV-2026-146`. A implementação começa com a
> palavra do dono sobre as decisões do §10. Base auditada: `origin/main @ fa0c53277`
> (02/12/2026). Irmão de [BI-DATA-FOUNDATION-PLAN](completed/BI-DATA-FOUNDATION-PLAN.md) e de
> [BI-JEV-PILOT](BI-JEV-PILOT.md); liga ao `DEV-2026-067` (IA usada com juízo e com conta).

## 0. O pedido, nas palavras do dono (02/12/2026)

1. "as diretrizes PRECISAM viver de alguma forma no sistema... COMO? Insights? Abordagem simples,
   robusta e elegante! Flexivel, configuravel, etc!!!"
2. "Vejo algo como o proprio BI sugerindo Diretrizes Comerciais [...] Me parece 'pertencer' ao
   dominio do BI [...] Objetivos? Missões? O que as boas práticas dizem a respeito, para não
   reinventarmos a roda??? Entendo que há diretrizes macro e micro também, por setor, por
   colaborador, talvez por app [...] Elas são dinamicas, mudam, as vezes tem prazo".
3. Depois, pela coordenação: "Metas parece bom... Sugeridor vira Consultor (eletrônico), vamos dar
   um nome a ele, assim como a Nice. Ele saberá basicamente TUDO sobre o negocio, estrategias,
   etc. (permissão apenas para o dono, por óbvio!) Meta por colaborador não precisa ser
   constrangedora [...] vamos precisar desenvolver (talvez outro assunto adjancente) alguma
   metrica de avaliação deles". E: "veja o melhor nome ok, diretriz, meta, objetivo ou outra
   coisa... (semantica importa!)".

O primeiro caso de uso são as quatro diretrizes de 2027 (Notion, "Diretrizes 2027", versão 1 de
02/12/2026): **Almoço rápido**, **Folhado infinito**, **Tesouro esquecido** e **Sal da terra**.

## 1. Em um fôlego

A **Diretriz** é uma linha de dado do B.I.: uma **meta** (o que, quanto, até quando, medido por
um indicador que o B.I. já sabe ler) mais as **medidas** (o que a casa faz para chegar lá). A
meta é de **manter** (um padrão que vale todo dia) ou de **melhorar** (um salto com prazo).
Uma medida que tem número próprio vira a meta de uma diretriz de baixo: esse é o
**desdobramento** da casa ao setor e à pessoa. Todo dia o B.I. lê cada diretriz ativa e diz
"cumpriu", "não cumpriu" ou "sem medição" (nunca um zero inventado). O **Consultor**, um agente
só do dono, lê o B.I. e a estratégia uma vez por semana e propõe diretrizes em rascunho com a
evidência medida; o dono aprova. Nada aqui toca `packages/`.

## 2. O que as boas práticas dizem (sem reinventar a roda)

| Prática | O que ela diz | O que tomamos |
|---|---|---|
| **Hoshin Kanri** (policy deployment, Toyota/Lean) | Poucos objetivos de ruptura que a operação normal não entrega; a **gestão diária** mantém o padrão e o hoshin o eleva. A direção desce pelos níveis com **catchball** (o nível de baixo devolve a proposta: viável? com que meios?). PDCA nos dois, em ritmos diferentes: horas e dias na rotina, meses no hoshin. | A separação manter × melhorar; o desdobramento com volta; a revisão periódica. |
| **Gerenciamento pelas Diretrizes** (Falconi, 1996; a tradução brasileira do hoshin) | **Diretriz = meta + medidas.** **Meta = objetivo + valor + prazo.** Desdobrar uma diretriz é dividi-la em diretrizes sob responsabilidade de outras pessoas. Corre junto com o **Gerenciamento da Rotina**, que padroniza e mantém. | O vocabulário inteiro (§3). É português, é o termo do mercado brasileiro e é o mesmo método japonês, coerente com a casa franco-nipo. |
| **OKR** (Intel/Google) | Objetivo qualitativo + resultados-chave medidos, com prazo. Distingue OKR **comprometido** (espera-se 100%) de **aspiracional** (espera-se ~70%). Métrica de saúde contínua (ex.: disponibilidade 99,95%) não é OKR, é painel de KPI. OKR separado de avaliação e de remuneração (Laszlo Bock: "totally divorced from compensation"). | Confirma a separação manter × melhorar. Fica de fora a nota 0,0 a 1,0 e o ciclo trimestral fixo: a casa não precisa deles. |
| **Balanced Scorecard / mapa estratégico** (Kaplan e Norton, HBR 1992) | Medir em quatro perspectivas (financeira, cliente, processo, aprendizado) e ligar os objetivos numa cadeia de causa e efeito. | Só a ideia de **cadeia**: a diretriz-mãe é o efeito, as filhas são as causas. As quatro perspectivas não entram como campo (seria taxonomia sem uso hoje). |
| **North Star** (Amplitude) | Uma métrica que representa o valor entregue, "um nível fora do alcance direto", movida por poucas métricas de entrada que o time controla. | A regra de que a meta da pessoa tem de ser algo que ela controla (métrica de entrada), e a da casa pode ficar um nível acima. |
| **Deming** (ponto 11) e **lei de Goodhart** | Meta numérica imposta sem meio vira número fabricado; indicador que vira alvo perde a informação. | Toda meta nasce com medidas (o "como"); a meta individual só sobre o que a pessoa controla; nada de ranking (§8). |
| **Conselho Estratégico** (§0, §2, §4) | "Simples, Robusto, Elegante"; **a calibração se declara ANTES** de extrair o resultado; iteração em passos curtos com métrica de corte definida antes; regra de nomenclatura (clareza vence beleza). | Meta e linha de base gravadas antes de medir; mudar a meta é **nova versão**, visível, nunca edição silenciosa. |

**A distinção central se confirma.** Diretriz de **manter** (Folhado infinito, Sal da terra: um
padrão contínuo, sem prazo) é o que o lean chama de gestão diária e o OKR chama de métrica de
saúde. Diretriz de **melhorar** (+10 almoços por dia até uma data) é o hoshin, o OKR, a meta de
melhoria do Falconi. As fontes acrescentam um ponto que o desenho adota: **as duas se
encadeiam**. Uma meta de melhorar cumprida vira o novo padrão a manter (o hoshin eleva, a rotina
segura). Ao encerrar uma meta de melhorar cumprida, o sistema propõe a meta de manter que a
sucede.

## 3. O vocabulário (a semântica importa)

| Na tela (português) | No código (inglês) | Definição, em uma frase |
|---|---|---|
| **Diretriz** | `Guideline` | O que a casa decidiu perseguir: uma meta com as suas medidas. |
| **Meta** | campos `target_*` da `Guideline` | Objetivo + valor + prazo: o indicador, o número e, se for de melhorar, a data. |
| **Meta de manter** | `kind="maintain"` | Um padrão que vale todo dia, sem prazo (Folhado infinito). |
| **Meta de melhorar** | `kind="improve"` | Um salto com prazo, medido contra a linha de base (+10 almoços por dia). |
| **Medida** | `measures` (lista) | O que se faz para atingir a meta ("aviso das 10h30 no App Mkt"). |
| **Desdobramento** | `parent` | A medida de cima que tem número vira a meta de uma diretriz de baixo. |
| **Leitura do dia** | `GuidelineDay` | Cumpriu, não cumpriu ou sem medição, com o valor e a origem. |
| **Revisão** | `review_*` | O dono olha a diretriz no ritmo combinado: manter, ajustar (nova versão) ou encerrar. |
| **Consultor** (nome próprio a escolher pelo dono) | `consultant` (propósito de IA) | O agente do dono que lê o B.I. e a estratégia e propõe diretrizes. |

Por que não os outros nomes: **Objetivo** é só uma parte da meta (falta valor e prazo).
**Missão** é a razão de ser da casa, não algo que se mede por dia. **Insight** é o que o
Consultor encontra, não o que a casa decide. **`Directive`** já é o comando assíncrono do
orderman (ADR-003) e não pode ser usado. **`Policy`** colide com `shopman/shop/policies/`.
`Guideline` entrega o conceito sem explicação e não colide com nada (conferido no main).

## 4. A entidade

Mora em `shopman/backstage/models/guideline.py`, ao lado de `BIAlertRule`, `DailySalesFact` e
`BIScenarioReport`. O B.I. é backstage; o Core não muda (nenhuma das peças abaixo precisa de
campo em `packages/`). É dado de loja editado no Admin/Unfold, não `settings` nem env (ADR-042).

### 4.1 `Guideline`

| Campo | Tipo | Para quê |
|---|---|---|
| `ref`, `title`, `why` | slug, texto | Nome que entrega o conceito ("Folhado infinito") e o porquê, com o número que o motivou. |
| `kind` | `maintain` \| `improve` | Meta de manter ou de melhorar. |
| `status` | `draft` \| `active` \| `ended` | Rascunho (do dono, da área ou do Consultor), ativa, encerrada. |
| `origin` | `owner` \| `area` \| `consultant` | Quem propôs. Só o dono ativa. |
| `end_reason` | `met` \| `missed` \| `declined` \| `superseded` \| `dropped` | Por que acabou. Sugestão recusada é `declined`, nunca apagada. |
| `starts_on`, `ends_on` | data | Vigência. `improve` exige `ends_on` (o prazo da meta). |
| `parent` | FK para `Guideline` | Desdobramento. A filha diz qual medida da mãe realiza (`parent_measure`). |
| `scope_level` | `house` \| `area` \| `person` | Casa, setor, pessoa. **App não é nível**: app é onde a diretriz aparece, e quem responde por uma meta é uma área ou uma pessoa. |
| `area` | as audiências do `OperatorAlert` (`production`, `orders`, `finance`, `operations`) | O setor dono da meta (vazio na casa). |
| `assignee` | FK `User`, só em `person` | De quem é a meta individual (§8). |
| `owner` | FK `User` | Quem responde pela diretriz e faz a revisão. |
| `window` | JSON | Dias da semana e horário em que a meta vale (`{"weekdays": [1..6], "from": "11:00", "to": "14:00"}`). |
| `collection_refs`, `skus`, `channel_refs` | listas de ref | O recorte de produto e de canal. Reusa as coleções do offerman (`folhados`, `salgados` já existem na taxonomia do Cardápio 2027; a do almoço nasce como coleção). |
| `indicator` | JSON | Qual leitura do B.I. mede a meta (§5): `{"metric": "unavailable_minutes", "per": "day"}`. Vocabulário fechado, validado pela mesma gramática do explorador. |
| `target_comparator`, `target_value`, `target_unit` | texto, decimal, texto | O número: "≤ 0 minutos", "≥ 3 opções", "≥ 40 almoços". |
| `baseline_value`, `baseline_note` | decimal, texto | A linha de base **medida e gravada antes** (Conselho §2), com a janela e a fonte. |
| `measures` | JSON | As medidas: `[{"ref", "text", "area"}]`. A que tem número vira filha. |
| `nudge` | JSON | A medida que o sistema executa sozinho: o aviso ao operador (§6). |
| `evidence` | JSON | O que justificou a diretriz (do Consultor ou da análise do dono): números, janelas, fontes. |
| `consultant_report` | FK `BIScenarioReport` | A rodada do Consultor que a propôs, para reproduzir o que ele viu. |
| `supersedes` | FK para `Guideline` | Versão. Diretriz ativa não tem meta editável: mudar indicador, valor, prazo ou recorte cria a próxima versão e encerra a anterior como `superseded`. Texto (`title`, `why`, `measures`) se edita livremente. |
| `review_every_days`, `last_reviewed_at` | inteiro, data | O ritmo do PDCA (padrão sete dias). |
| `decided_by`, `decided_at` | FK `User`, data | Quem ativou ou recusou, e quando. |

Chaves novas de JSON (`window`, `indicator`, `measures`, `nudge`, `evidence`) entram antes em
`docs/reference/data-schemas.md` (regra 6.3).

### 4.2 `GuidelineDay` (a leitura do dia)

Uma linha por diretriz ativa por dia: `value`, `target_value` daquele dia, `result`
(`met` \| `missed` \| `no_data`), `source` (`shopman`, `yooga`, `manual`), `coverage_note`
("balcão no Yooga: vitrine não medida"). Recomputável do zero, como o `DailySalesFact`: nada
aqui é fonte de verdade. `source="manual"` existe porque o próprio Notion decidiu que o tempo do
almoço se mede "por amostra registrada à mão" até o KDS entrar no balcão; a amostra entra como
leitura manual do dia, com quem registrou.

### 4.3 As quatro diretrizes de 2027 modeladas

| Diretriz | Nível | Tipo | Meta | Medidas (as com número viram filhas) |
|---|---|---|---|---|
| **Almoço rápido** | casa | melhorar | almoços por dia, 11h a 14h, seg a sáb: linha de base ~30 (fev–jun 2026, medido) → +10 até a data que o dono fixar | cardápio curto (coleção `almoco`); aviso diário ~10h30 no App Mkt; **serviço em até 10 min** (filha) |
| ↳ Serviço do almoço | área `production` | manter | mediana do pedido ao pronto ≤ 10 min na janela, itens da coleção `almoco` | o almoço cabe em uma pessoa (Filtro 4 do Conselho) |
| **Folhado infinito** | casa | manter | 0 minuto de vitrine vazia por item da coleção `folhados`, da abertura ao horário de corte | "quando restarem 3, asse 6", calibrado por item (nudge da filha) |
| ↳ Reposição do folhado | área `production` | manter | mesma meta, por item | nudge: `{"at_most": 3, "bake": 6, "until": "16:00"}` com exceção por SKU |
| **Sal da terra** | casa | manter | ≥ N opções salgadas à venda em cada hora do expediente (N a fixar) | aumentar a oferta primeiro; depois calibrar pelo B.I. |
| ↳ Salgados de volta | casa | melhorar | faturamento de salgados por mês contra o mesmo mês de 2025 (ago–nov: R$ 136 mil em 2025, R$ 86 mil em 2026, medido no Yooga) | só o dono vê (é dinheiro; regra do Gerente) |
| **Tesouro esquecido** | casa | melhorar | sobra final do dia (`leftover`) em unidades e em R$; % do que saiu na rota que foi vendido | rota pela lista do WhatsApp; preço = custo direto ÷ (1 − comissão). **Espera o parecer do contador** (comissão e NFC-e) antes de virar ativa |

## 5. Os indicadores que já existem no main (conferidos, um a um)

| Peça (arquivo) | O que mede de fato | Serve a | O que falta |
|---|---|---|---|
| `ShelfOutage` (`backstage/models/shelf_outage.py`) | De que hora a que hora um SKU ficou sem poder vender, por canal, com o motivo (esgotado ou pausado). Aberto por evento de estoque/reserva (`services/shelf_outages.observe`) e por reconciliação periódica. | Folhado infinito, Sal da terra | Recorte por **coleção** e por **janela de horário**; a leitura "opções disponíveis por hora" (derivada: itens ativos da coleção menos os em falta). **Só diz a verdade do balcão quando o balcão vender pelo Shopman** (§7). |
| `KDSTicket` (`backstage/models/kds.py`) | `created_at`, `started_at`, `completed_at`, `cancelled_at` por estação. A projection `bi_delivery_timing` já calcula o preparo real (início no KDS até `Order.ready_at`) por SKU e hora. | Almoço rápido (10 min) | "Do pedido à entrega" pede `Order.created_at` até o pronto, recortado pela coleção `almoco` e pela janela. É uma métrica nova sobre dado que existe. |
| `BIAlertRule` + `BIAlertEvent` (`backstage/models/bi_alerts.py`) | Cinco métricas enumeradas, parâmetros explícitos, cooldown obrigatório, dispara `OperatorAlert`. `import_silence` é exatamente o alarme que falta ligar para o Yooga. | Aviso de "diretriz não cumprida ontem" (fase 3) e a F0 | Nada para a F1. Na F3, uma métrica `guideline_missed` (a leitura de ontem falhou), com o mesmo cooldown. |
| `DailySalesFact` (`daily_sales.py`) | Faturamento e vendas por dia, conciliado (o dia nativo vence o histórico). | Contexto e linha de base | Não tem produto nem hora: as metas por coleção leem o explorador, não esta série. |
| `HistoricalSale` + `HistoricalSaleItem` (`historical_sale.py`) | Venda do Yooga com hora, itens, SKU pelo de-para, categoria crua. `modality`/mesa do Yooga não são confiáveis; o modo de consumo é inferido (regra "âncora de bebida"). | Almoço rápido (contagem 11h–14h), Sal da terra (R$ de salgados) | **Dados só até 20/07/2026** (medido 28/11): a importação parou. O de-para precisa estar curado para as coleções `salgados` e `folhados` (o alarme `curation_pending` mede isso). |
| Explorador (`projections/bi_explore.py`) | Gramática fechada métrica × dimensão: `orders`, `qty_sold`, `revenue`, `unavailable_hours`, `hours_without_stock`, `leftover`, `room_*`, por `hour`, `sku`, `channel`, `weekday`… | O **vocabulário** do `indicator` | Hoje não aceita **filtro** (coleção, janela de horário, canal). O caminho é estender a gramática com filtros, não criar outro motor. |
| Coleções do offerman | `folhados`, `salgados` (taxonomia do Cardápio 2027, no seed). | Recorte de produto | Coleção `almoco` não existe. Conferir no alpha que as coleções reais são as do seed. Folhado salgado está nas duas, de propósito. |
| "Ontem" | Não é um campo: é a linha de **lote** do dia anterior, com desconto, só no balcão (`shop/policies/promise_expiry_margin.py`, `services/cart.py`). | Tesouro esquecido | Uma rota é um canal novo (config, sem código) e depende do parecer fiscal. A métrica `leftover` já existe. |
| `OperatorAlert` | O bus de avisos com reconhecimento, por audiência. O tipo `stock_low` ("Estoque baixo", público Produção) **existe e nada o emite hoje** (conferido). | O aviso "restam 3, asse 6" | O emissor (§6). |
| `AiInvocation`, `AiSpendDay`, `ai_governor` | Toda chamada de IA medida; teto por dia na loja e **por função** (`Shop.ai_limits["purposes"]`); 80% avisa, 100% para. | Trava de custo do Consultor | Um propósito novo `consultant` em `shopman/shop/ai.py::PURPOSES`. |
| `BIScenarioReport` | "O B.I. propõe, versionado; nunca executa": guarda o que a IA viu (com hash), o que devolveu, quem pediu, com que modelo. | A rodada do Consultor | Um foco novo (`guidelines`) em vez de um pipeline novo. |

## 6. Onde a diretriz aparece

1. **B.I., tela "Diretrizes"** (bi-nuxt, por uma projection registrada): a lista das ativas com a
   leitura de hoje e da semana, a árvore do desdobramento, o histórico de versões e a fila de
   **revisão** (manter, ajustar como nova versão, encerrar). As propostas do Consultor ficam numa
   área só do dono.
2. **Central** (hub-nuxt): um cartão por diretriz ativa visível ao público da tela, com o estado
   do dia ("Folhado: 0 min de vitrine vazia até agora"; "Almoço: mediana 8 min, 22 pedidos").
3. **Aviso no momento certo** pelo bus do `OperatorAlert`, sem canal novo. O nudge da diretriz de
   reposição pendura no mesmo observador que já abre o `ShelfOutage` (evento de estoque): item da
   coleção, dentro da janela, com disponível ≤ `at_most`, emite `stock_low` para a Produção:
   "Restam 3 Folhados de frango. Asse 6." Um aviso aberto por SKU; depois do horário de corte, nada.
   Conferir a copy pelo omotenashi antes do PR.
4. **Admin/Unfold**: cadastro e edição (é backstage novo, nasce no Admin, regra 8).

## 7. Limite honesto: o que funciona em cada momento

O balcão ainda vende pelo Yooga. Enquanto for assim, o estoque do Shopman não baixa na venda de
balcão, então `ShelfOutage` e KDS **não descrevem a vitrine nem o tempo do balcão**.

| Diretriz | Hoje (balcão no Yooga) | Com o balcão no Shopman |
|---|---|---|
| Almoço rápido: almoços por dia | Mede, **se a importação do Yooga voltar** (hoje parada desde 20/07) | Mede ao vivo |
| Almoço rápido: 10 min | Leitura manual (amostra) ou "sem medição" | KDS, ao vivo |
| Folhado infinito | "Sem medição" (aviso "restam 3" não funciona: o estoque não baixa) | `ShelfOutage` + aviso à Produção |
| Sal da terra: opções por hora | "Sem medição" | `ShelfOutage` |
| Sal da terra: R$ de salgados | Mede, se a importação voltar e o de-para estiver curado | Mede ao vivo |
| Tesouro esquecido | Espera o contador e o canal da rota | `leftover` + canal da rota |

A tela diz "sem medição" e o porquê. Um zero nessas linhas seria mentira.

## 8. Meta por colaborador

O dono decidiu que pode existir e que não precisa constranger. O desenho segue três travas, que
vêm das fontes do §2 e da jurisprudência trabalhista (o TST e os TRTs não condenam a meta em si;
condenam a exposição: ranking com nomes, comparação pública, cobrança vexatória):

1. **Nada de ranking nem placar público.** A meta da pessoa aparece para ela e para o dono. Nenhuma
   tela lista pessoas por desempenho (a mesma família de regra do caixa às cegas e do "Gerente vê
   o valor de um registro, nunca o agregado").
2. **Só o que a pessoa controla** (métrica de entrada, Deming e North Star): "repor o folhado
   quando o aviso chega" sim; "vender mais" não.
3. **Desdobrada de uma diretriz de área**, com medida própria e combinada com a pessoa (o catchball).

Nota: o resumo da coordenação citava que o Conselho prefere "prêmio do time". Procurei no texto
do Conselho Estratégico e não achei essa regra; ela não foi usada como fonte aqui. A **métrica de
avaliação dos colaboradores** é assunto adjacente e ficou de fora deste plano (issue no PR).

## 9. O Consultor (o sugeridor do B.I.)

**O que é.** Um agente com nome próprio (a escolher pelo dono; aqui, "Consultor"), que conhece o
negócio e a estratégia e propõe diretrizes. Não é uma instância do framework de comércio
conversacional: aquele é para falar com cliente; o Consultor fala só com o dono e não vende.

**Permissão.** Só o dono. Uma permissão própria (`backstage.use_consultant`) que nenhum grupo
recebe; as propostas, a evidência e as rodadas ficam invisíveis para qualquer outro usuário,
inclusive o Gerente. Teste de 403 em toda rota e listagem.

**O que ele lê.** Só a camada de leitura do B.I. (agregados com unidade, nunca `Order` nem nome de
cliente), as diretrizes e o histórico das revisões, e um retrato da estratégia (o Conselho
Estratégico e as diretrizes vigentes; §11, decisão 4).

**Como trabalha (Jev ≠ LLM).**

1. **Rastreador determinístico, sem IA, custo zero.** Uma lista fechada de varreduras sobre o B.I.:
   coleção contra o mesmo período do ano anterior, hora do dia por modo de consumo, minutos sem
   vender por coleção, sobra por item. Cada varredura devolve candidatos com o número, a janela e
   a fonte. Se nada passa da régua, a rodada termina sem chamar modelo.
2. **Redator (LLM), só com candidato.** Recebe o pacote de evidência e o retrato da estratégia e
   devolve, num contrato JSON validado, a proposta: título, porquê, manter ou melhorar, indicador,
   meta, medidas. Resposta fora do contrato vira rodada `failed` com o motivo, nunca uma diretriz
   inventada (o padrão do `BIScenarioReport`).
3. **Jev só onde houver decisão tipada medida.** O arranjo da v1 é "só LLM" atrás do rastreador.
   O Jev entra se um placar provar que uma decisão tipada (por exemplo, manter × melhorar, ou
   "propor ou não" com confiança) acerta mais e custa menos. Escalar para um modelo mais capaz só
   com teto próprio.

**Trava de custo (o piloto gastou cerca de US$ 1.180 em loop entre 28/10 e 11/11).** Quatro
travas, todas obrigatórias:

- propósito próprio `consultant` com teto diário em `Shop.ai_limits["purposes"]` (o freio já para
  a função no teto e avisa a 80%);
- **uma rodada por semana**, guardada no banco (se já existe rodada da semana, não roda), mais as
  perguntas que o dono fizer, cada uma com teto por pergunta;
- no máximo três candidatos por rodada, uma chamada por candidato, **sem novo envio automático**
  quando falha;
- a mesma evidência (mesmo hash) não paga duas vezes.

O gasto aparece na seção IA do B.I. (`DEV-2026-067`) como uma linha "Consultor". O custo por
rodada é **estimado pela tabela de preços, não medido**; a primeira rodada mede.

**O primeiro teste do Consultor (é o critério de aceite).** Rodar com o B.I. cortado em
30/11/2026, com o Yooga importado até lá. Ele tem de achar, sozinho, os dois sinais da análise
manual de 02/12: salgados de ago–nov caindo de R$ 136 mil (2025) para R$ 86 mil (2026), e o salão
das 12h caindo 37% em fev–jun; e propor algo equivalente ao Sal da terra e ao Almoço rápido, com
esses números na evidência, dentro do teto. Se não acha, o rastreador está errado e não se chama
modelo maior para compensar.

## 10. Fases

| Fase | Entrega | Valor | Depende de |
|---|---|---|---|
| **F0** | Importação do Yooga de volta (o B.I. está sem venda desde 20/07) e o alarme `import_silence` ligado para ela; de-para curado nas coleções `salgados` e `folhados`. | Sem isto nenhuma diretriz tem número hoje. | Nada de código novo de diretriz. |
| **F1** (o menor passo que entrega valor) | `Guideline` + `GuidelineDay` + Admin; as quatro diretrizes cadastradas como dado, com linha de base; leitura diária do que já dá para medir (almoços por dia e R$ de salgados pelo Yooga; o resto declara "sem medição"); filtros de coleção e janela no explorador; tela "Diretrizes" no B.I., só do dono. | O dono vê, todo dia, se as diretrizes andam. | F0. |
| **F2** | O Consultor: propósito `consultant`, rastreador, redator, foco `guidelines` no `BIScenarioReport`, propostas como rascunho, aprovação pelo dono. Aceite = o teste do §9. | O B.I. começa a propor. | F1. |
| **F3** | Com o balcão no Shopman: cartão na Central, aviso "restam 3, asse 6", leitura por `ShelfOutage` e KDS, alarme `guideline_missed`. | A diretriz vira gesto no chão de loja. | Balcão no Shopman. |
| **F4** | Desdobramento com catchball: a área propõe a filha em rascunho, o dono ativa; meta individual com as travas do §8. | Macro e micro. | F1; decisões 5 e 6. |

Tesouro esquecido entra na F1 como rascunho e só vira ativa depois do parecer do contador.

## 11. Decisões que só o dono toma (respondíveis com 1 ou 2)

1. **Vocabulário.** Diretriz (meta + medidas), meta de **manter** ou de **melhorar**, desdobramento
   (o do Falconi). **1** sim · **2** outro nome.
2. **Primeiro passo.** **1** F0 + F1 agora: Yooga de volta e as quatro medidas pelo que já existe ·
   **2** esperar o balcão no Shopman.
3. **Ritmo do Consultor.** **1** uma rodada por semana sozinho, mais as suas perguntas, com teto de
   US$ 5 por mês (estimado) · **2** só quando você pedir.
4. **Estratégia que o Consultor lê.** **1** um retrato do Conselho e das diretrizes guardado no
   sistema, atualizado quando o Conselho muda · **2** ler o Notion direto pelo conector.
5. **Quem vê a meta individual.** **1** só a pessoa e você · **2** a pessoa, o gerente da área e você.
6. **Quem vê as diretrizes de área** (o Consultor é sempre só seu). **1** a área vê as metas em
   minutos e unidades; as em R$ só você · **2** tudo só você.

Também com o dono, já listado no Notion: o nome do Consultor, a meta de almoços e a data, o N de
opções salgadas, o horário de corte do folhado, e a comissão do Diofer.

## 12. Fontes

- Lean Enterprise Institute, "Two systems, one discipline" (Daily Management × Hoshin Kanri):
  https://info.lean.org/hubfs/HTML_webpages/Daily_Management_Hoshin_Kanri_Relationship_Diagram.html
- Lean Enterprise Institute, Policy deployment (hoshin kanri):
  https://www.lean.org/the-lean-post/articles/policy-deployment-aka-strategy-alignment-aka-hoshin-kanri-appendix-2-to-the-eletter-lead-from-the-front-lead-from-behind/
- Falconi, *Gerenciamento pelas Diretrizes* (1996), pelo material de curso da USP (diretriz = metas
  e meios; meta = objetivo, valor, prazo; desdobramento): https://edisciplinas.usp.br/mod/resource/view.php?id=2479461
  (o livro em si não foi lido; a terminologia "metas de manter / de melhorar" é a do Gerenciamento
  da Rotina do mesmo autor, a conferir no texto primário).
- Google re:Work, Set goals with OKRs: https://rework.withgoogle.com/en/guides/set-goals-with-okrs
- What Matters, Google's OKR Playbook (comprometido × aspiracional):
  https://whatmatters.com/resources/google-okr-playbook
- Laszlo Bock, OKR separado de remuneração:
  https://whatmatters.com/stories/okrs-separate-pay-compensation-bonuses
- Kaplan e Norton, mapa estratégico (HBS Working Knowledge):
  https://hbswk.hbs.edu/archive/mapping-your-corporate-strategy
- Amplitude, North Star Playbook: https://amplitude.com/books/north-star/about-north-star-framework
- The Deming Institute, "The Futility of a Numerical Goal": https://deming.org/the-futility-of-a-numerical-goal/
- Lei de Goodhart: https://wikidoc.org/index.php/Goodhart%27s_law
- CSJT/TRT-3, ranking de vendas com destaque em cores condenado:
  https://www.csjt.jus.br/web/csjt/-/empresa-%C3%A9-condenada-ap%C3%B3s-criar-ranking-de-vendas-com-destaques-em-cores-em-minas-gerais
- Conselho Estratégico, Parâmetros de Decisão (Notion, §0, §2, §3 Filtro 4, §4); Diretrizes 2027
  (Notion, versão 1, 02/12/2026).
