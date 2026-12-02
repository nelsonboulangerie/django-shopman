# DIRETRIZES-NO-BI: as diretrizes comerciais vivendo no Shopman

> **Status: 📐 plano, sem código; decisões 1 a 11 RESPONDIDAS em 02/12/2026 (§11).**
> Compromissos `DEV-2026-146` (diretrizes) e `DEV-2026-147` (a Constituição da casa, seção 4.4). F0 + F1
> aprovadas ("1 já"); as decisões novas do §11 ficam com o dono. Base auditada:
> `origin/main @ fa0c53277` (02/12/2026). Irmão de [BI-DATA-FOUNDATION-PLAN](completed/BI-DATA-FOUNDATION-PLAN.md) e de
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
4. Sobre o papel da IA: "IA não seria para apenas para redigir... seria sobretudo para analisar
   (JEV ou LLM) e propor/sugerir provaveis diretrizes 'necessárias', dentro de uma instrução
   super/supra 'macro' sobre o que observar (visando otimização do negócio, conforme as melhores
   práticas, etc)".
5. Sobre o que fica acima das diretrizes (`DEV-2026-147`): "gosto da ideia de formular/determinar
   essas 'Supra' Diretrizes, ou seja, o que instrui a 'inteligência' a sugerir diretrizes
   práticas (maiores e menores)... são como a constituição da empresa, valores que direcionam,
   objetivos maiores, questões inegociáveis, etc... precisa ser tabulado de forma inteligente e
   robusta. precisa ser inteligivel por uma IA. precisa se passivel de tradução prática em
   diversoss dominios/apps/fluxos/situações/etc. Eventualmente, até a Concierge poderia/deveria
   obedecer essas 'clausulas petreas'/constituição/supra-diretrizes... Seria basicamente o
   primeiro passo em um onboarding, eventualmente..."

O primeiro caso de uso são as quatro diretrizes de 2027 (Notion, "Diretrizes 2027", versão 1 de
02/12/2026): **Almoço rápido**, **Folhado infinito**, **Tesouro esquecido** e **Sal da terra**.

## 1. Em um fôlego

Três andares. No topo, a **Constituição**: as cláusulas que a casa não negocia (valores,
inegociáveis, objetivos maiores, critérios de decisão), tabuladas, versionadas, legíveis por
pessoa e por IA. Dela derivam as **Diretrizes**, e de cada diretriz, as **metas e medidas**.

A **Diretriz** é uma linha de dado do B.I.: uma **meta** (o que, quanto, até quando, medido por
um indicador que o B.I. já sabe ler) mais as **medidas** (o que a casa faz para chegar lá). A
meta é de **manter** (um padrão que vale todo dia) ou de **melhorar** (um salto com prazo).
Uma medida que tem número próprio vira a meta de uma diretriz de baixo: esse é o
**desdobramento** da casa ao setor e à pessoa. Todo dia o B.I. lê cada diretriz ativa e diz
"cumpriu", "não cumpriu" ou "sem medição" (nunca um zero inventado). A **Anaïs**, Conselheira Estratégica & Financeira,
na parte de estratégia só do dono, recebe uma vez por semana o quadro que o B.I. calculou, **analisa** esse quadro à luz
da Constituição e **propõe** as diretrizes que julga necessárias, cada uma citando a cláusula que
serve e os números do quadro; o dono aprova. A IA analisa e propõe; a conta é do B.I. Nada aqui
toca `packages/`.

## 2. O que as boas práticas dizem (sem reinventar a roda)

| Prática | O que ela diz | O que tomamos |
|---|---|---|
| **Hoshin Kanri** (policy deployment, Toyota/Lean) | Poucos objetivos de ruptura que a operação normal não entrega; a **gestão diária** mantém o padrão e o hoshin o eleva. A direção desce pelos níveis com **catchball** (o nível de baixo devolve a proposta: viável? com que meios?). PDCA nos dois, em ritmos diferentes: horas e dias na rotina, meses no hoshin. | A separação manter × melhorar; o desdobramento com volta; a revisão periódica. |
| **Gerenciamento pelas Diretrizes** (Falconi, 1996; a tradução brasileira do hoshin) | **Diretriz = meta + medidas.** **Meta = objetivo + valor + prazo.** Desdobrar uma diretriz é dividi-la em diretrizes sob responsabilidade de outras pessoas. Corre junto com o **Gerenciamento da Rotina**, que padroniza e mantém. | O vocabulário inteiro (§3). É português, é o termo do mercado brasileiro e é o mesmo método japonês, coerente com a casa franco-nipo. |
| **OKR** (Intel/Google) | Objetivo qualitativo + resultados-chave medidos, com prazo. Distingue OKR **comprometido** (espera-se 100%) de **aspiracional** (espera-se ~70%). Métrica de saúde contínua (ex.: disponibilidade 99,95%) não é OKR, é painel de KPI. OKR separado de avaliação e de remuneração (Laszlo Bock: "totally divorced from compensation"). | Confirma a separação manter × melhorar. Fica de fora a nota 0,0 a 1,0 e o ciclo trimestral fixo: a casa não precisa deles. |
| **Balanced Scorecard / mapa estratégico** (Kaplan e Norton, HBR 1992) | Medir em quatro perspectivas (financeira, cliente, processo, aprendizado) e ligar os objetivos numa cadeia de causa e efeito. | Só a ideia de **cadeia**: a diretriz-mãe é o efeito, as filhas são as causas. As quatro perspectivas não entram como campo (seria taxonomia sem uso hoje). |
| **North Star** (Amplitude) | Uma métrica que representa o valor entregue, "um nível fora do alcance direto", movida por poucas métricas de entrada que o time controla. | A regra de que a meta da pessoa tem de ser algo que ela controla (métrica de entrada), e a da casa pode ficar um nível acima. |
| **Deming** (ponto 11) e **lei de Goodhart** | Meta numérica imposta sem meio vira número fabricado; indicador que vira alvo perde a informação. | Toda meta nasce com medidas (o "como"); a meta individual só sobre o que a pessoa controla; nada de ranking (§8). |
| **O topo do hoshin** ("true north", visão e valores) | As diretrizes da alta direção não nascem soltas: derivam da direção de longo prazo e dos valores da casa, que mudam pouco. | O andar de cima, a Constituição (§4.4). |
| **Regras da casa como constituição** (v2 da Concierge, §9.1, e o perfil de implantação, §5.8) | Tabela declarativa e versionada; cada regra com identificador, gatilho, efeito e exemplos que são testes. Regra de segurança não se edita em painel: muda por revisão e teste. Linha do perfil tem dono, data e estado (proposta, em validação, aprovada). | A forma da cláusula e o caminho pelo qual a Concierge a obedece, sem prosa no meio do turno. |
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
| **Constituição** (decisão 7: "por falta de um melhor, Constituição diz o que é") | `HouseConstitution` | O que a casa não negocia e de onde as diretrizes derivam; versionada inteira. |
| **Cláusula** | `HouseClause` | Uma linha da Constituição: tipo, enunciado curto, onde se aplica, precedente. |
| **Diretriz** | `Guideline` | O que a casa decidiu perseguir: uma meta com as suas medidas. |
| **Meta** | campos `target_*` da `Guideline` | Objetivo + valor + prazo: o indicador, o número e, se for de melhorar, a data. |
| **Meta de manter** | `kind="maintain"` | Um padrão que vale todo dia, sem prazo (Folhado infinito). |
| **Meta de melhorar** | `kind="improve"` | Um salto com prazo, medido contra a linha de base (+10 almoços por dia). |
| **Medida** | `measures` (lista) | O que se faz para atingir a meta ("aviso das 10h30 no App Mkt"). |
| **Desdobramento** | `parent` | A medida de cima que tem número vira a meta de uma diretriz de baixo. |
| **Leitura do dia** | `GuidelineDay` | Cumpriu, não cumpriu ou sem medição, com o valor e a origem. |
| **Revisão** | `review_*` | O dono olha a diretriz no ritmo combinado: manter, ajustar (nova versão) ou encerrar. |
| **Anaïs** (persona do tenant; decisão 11) | tipo `strategy_finance`; propósito de IA `strategy` | A Conselheira Estratégica & Financeira: lê o B.I. e a Constituição da casa e propõe diretrizes e cláusulas. |

Por que não os outros nomes: **Objetivo** é só uma parte da meta (falta valor e prazo).
**Missão** é a razão de ser da casa, não algo que se mede por dia. **Insight** é o que o
a Anaïs encontra, não o que a casa decide. **`Directive`** já é o comando assíncrono do
orderman (ADR-003) e não pode ser usado. **`Policy`** colide com `shopman/shop/policies/`.
`Guideline` entrega o conceito sem explicação e não colide com nada (conferido no main).

**Duas Constituições, sem confusão.** O repositório já tem a *Constituição da Suite Shopman*
(`docs/constitution.md`): as invariantes de engenharia do código, que a trava
`scripts/check_semantic_docs.py` protege. A deste plano é a **Constituição da casa**: dado do
tenant, que o dono escreve e aprova. Na tela, para o dono, o nome é só "Constituição" (decisão 7);
no código e na documentação, a da casa leva o prefixo `House` (`HouseConstitution`,
`HouseClause`, na mesma família de `house_rules`) e o texto diz "Constituição da casa", para que
nenhum agente confunda uma com a outra.

## 4. As entidades

Moram em `shopman/backstage/models/guideline.py` e `constitution.py`, ao lado de `BIAlertRule`, `DailySalesFact` e
`BIScenarioReport`. O B.I. é backstage; o Core não muda (nenhuma das peças abaixo precisa de
campo em `packages/`). É dado de loja editado no Admin/Unfold, não `settings` nem env (ADR-042).

### 4.1 `Guideline`

| Campo | Tipo | Para quê |
|---|---|---|
| `ref`, `title`, `why` | slug, texto | Nome que entrega o conceito ("Folhado infinito") e o porquê, com o número que o motivou. |
| `kind` | `maintain` \| `improve` | Meta de manter ou de melhorar. |
| `clauses` | M2M `HouseClause` | As cláusulas que a diretriz serve (§4.4). Obrigatória para ativar: diretriz que não serve a nenhuma cláusula é sinal de que falta cláusula, ou de que a diretriz não deveria existir. |
| `status` | `draft` \| `active` \| `ended` | Rascunho (do dono, da área ou da Anaïs), ativa, encerrada. |
| `origin` | `owner` \| `area` \| `advisor` | Quem propôs. Só o dono ativa. |
| `end_reason` | `met` \| `missed` \| `declined` \| `superseded` \| `dropped` | Por que acabou. Sugestão recusada é `declined`, nunca apagada. |
| `starts_on`, `ends_on` | data | Vigência. `improve` exige `ends_on` (o prazo da meta). |
| `parent` | FK para `Guideline` | Desdobramento. A filha diz qual medida da mãe realiza (`parent_measure`). |
| `scope_level` | `house` \| `area` \| `person` | Casa, setor, pessoa. **App não é nível**: app é onde a diretriz aparece, e quem responde por uma meta é uma área ou uma pessoa. |
| `area` | as audiências do `OperatorAlert` (`production`, `orders`, `finance`, `operations`) | O setor dono da meta (vazio na casa). |
| `assignee` | FK `User`, só em `person` | De quem é a meta individual. Quem a vê: a pessoa, o gerente da loja dela e o dono (decisão 5, §8). |
| `owner` | FK `User` | Quem responde pela diretriz e faz a revisão. |
| `window` | JSON | Dias da semana e horário em que a meta vale (`{"weekdays": [1..6], "from": "11:00", "to": "14:00"}`). |
| `collection_refs`, `skus`, `channel_refs` | listas de ref | O recorte de produto e de canal. Reusa as coleções do offerman (`folhados`, `salgados` já existem na taxonomia do Cardápio 2027; a do almoço nasce como coleção). |
| `indicator` | JSON | Qual leitura do B.I. mede a meta (§5): `{"metric": "unavailable_minutes", "per": "day"}`. Vocabulário fechado, validado pela mesma gramática do explorador. |
| `target_comparator`, `target_value`, `target_unit` | texto, decimal, texto | O número: "≤ 0 minutos", "≥ 3 opções", "≥ 40 almoços". **Unidade em dinheiro (ou indicador da família de dinheiro) torna a diretriz, a leitura e o cartão só do dono, sem exceção** (decisão 6): a regra é derivada do indicador, não um campo que alguém possa desmarcar. |
| `baseline_value`, `baseline_note` | decimal, texto | A linha de base **medida e gravada antes** (Conselho §2), com a janela e a fonte. |
| `measures` | JSON | As medidas: `[{"ref", "text", "area"}]`. A que tem número vira filha. |
| `nudge` | JSON | A medida que o sistema executa sozinho: o aviso ao operador (§6). |
| `evidence` | JSON | O que justificou a diretriz (da Anaïs ou da análise do dono): números, janelas, fontes. |
| `advisor_report` | FK `BIScenarioReport` | A rodada da Anaïs que a propôs, para reproduzir o que ela viu. |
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

### 4.4 A Constituição: o andar de cima (`DEV-2026-147`)

O que instrui a inteligência a propor diretrizes, e o que nenhuma diretriz pode contrariar.

**`HouseConstitution`** é a versão inteira (`version`, `status` rascunho, vigente ou substituída,
`decided_at`, `decided_by`, `notes`). Muda por versão nova, aprovada pelo dono, como a v2 manda
para regra da casa: nunca edição silenciosa de uma cláusula vigente. Uma só vigente por
implantação.

**`HouseClause`** é uma linha:

| Campo | Para quê |
|---|---|
| `ref` | Identificador estável entre versões (`C-FIM-SIMPLES`, `C-ALMOCO-UMA-PESSOA`). Diretriz, Anaïs e Concierge citam pelo `ref`. |
| `kind` | `value` (valor que direciona) · `non_negotiable` (inegociável) · `major_objective` (objetivo maior, de longo prazo) · `decision_criterion` (critério de decisão, como os filtros do Conselho). |
| `statement` | O enunciado curto, que se entende sem explicação (regra de nomenclatura). |
| `rationale` | O porquê, em poucas linhas. |
| `applies_to` | Onde vale: domínios (`catalog`, `production`, `sales`, `service`, `people`, `finance`, `brand`) e, quando estreita, as superfícies do `surfaces/registry.json` e a Concierge. Vazio é a casa inteira. |
| `precedent` | O caso que a firmou, com data (a jurisprudência do Conselho: "moagem própria reprovada, 07/2026"). |
| `examples` | Exemplos que são testes, como na v2 §9.1: casos que a cumprem e casos que a violam. É o que deixa a cláusula inteligível para a IA e conferível por pessoa. |
| `typed_rule` | Opcional: a tradução da cláusula para uma regra que o código confere (uma precondição, um teto, uma proibição), com o seu teste. Só cláusula com `typed_rule` pode barrar algo automaticamente. |
| `order` | A ordem de leitura; em conflito, o inegociável vence o objetivo, que vence o critério. |

**Por que tabulada e não um texto corrido.** Uma tabela com tipo, alcance e exemplo se cita, se
versiona, se confere e se traduz por domínio; um texto corrido só se lê inteiro. É a mesma razão
das regras da casa da Concierge (`house_rules.py`) e do perfil de implantação do framework.

**Como cada andar usa a Constituição.**

1. **A Anaïs** lê a Constituição da casa vigente inteira como a instrução macro do que observar e do
   que nunca propor. Toda proposta cita as cláusulas que serve; proposta que contraria uma
   cláusula `non_negotiable` é descartada antes de chegar ao dono (§9).
2. **A diretriz** cita as cláusulas que serve (`Guideline.clauses`). Na revisão, o dono vê as
   diretrizes agrupadas por cláusula: cláusula sem diretriz é um objetivo esquecido; diretriz sem
   cláusula não ativa.
3. **A Concierge** obedece por dado, não por prosa. O framework (`packages/conversational-commerce`,
   só stdlib, K38) não importa o shop e não muda: o perfil de implantação dele já tem as
   `lines` (cada uma com dono, data e estado proposta, em validação, aprovada) e o
   `house_rules_ref`. O adaptador da Nice (`shopman/storefront/concierge/profile.py`) monta essas
   linhas a partir das cláusulas cujo `applies_to` inclui a Concierge **e** que têm `typed_rule`,
   e grava em `house_rules_ref` a versão da Constituição. Cláusula sem tradução tipada não vale
   para a Concierge e aparece como "sem efeito na Concierge", nunca como texto enviado ao modelo:
   a cláusula pétrea 2 ("a língua só nas bordas") e a 7 ("o modelo não redige") proíbem esse
   atalho. Isso entra depois da reconstrução da Concierge (`CONCIERGE-RECONSTRUCAO-PLANO.md`),
   não antes.
4. **Outras superfícies** leem a cláusula pelo mesmo `applies_to` quando houver consumidor real
   (seam de leitura só com consumidor, CLAUDE.md §5). Nenhuma nasce antecipada.

**Fonte e espelho (decisão 4).** O sistema é a fonte; o Notion vira espelho. Para a primeira
versão, a carga inicial vem do Notion (o Conselho Estratégico: princípio reitor, mapa de
necessidades, os sete filtros, a regra de nomenclatura, a jurisprudência) e das onze cláusulas
pétreas da Concierge (`docs/research/2026-11-30-concierge-clausulas-petreas.md`, só as que são
da casa e não do framework). Quem monta o rascunho é a engenharia, e o dono aprova cláusula a
cláusula (decisão 8: "1, claro!"; "eu decido, você faz, eu só autorizo"); aprovada, a versão
vira vigente. Depois disso, quem muda é o sistema, e o Notion recebe a cópia.

**O espelho, em dois tempos (decisão 10: "2 já, mas podemos planejar 1 ok").** Agora: a cada
versão aprovada, o agente da engenharia reescreve a página da Constituição no Notion pelo
conector, e a página diz a versão e a data de que é cópia. Fase posterior (F6): o próprio sistema
reescreve a página a cada aprovação, com uma chave de integração do Notion no cofre. A chave não
se pede agora; só quando a F6 for aberta.

**Configuração do tenant.** A Constituição é dado da loja (Tenant = config + dados + marca, zero
código; ADR-042), editada no Admin/Unfold, versionada no banco. Nenhuma cláusula da Nelson mora em
código.

**Horizonte: onboarding.** Num tenant novo, formular a Constituição é o primeiro passo, antes de
qualquer diretriz. Fica registrado como horizonte; a tela de onboarding não é desenhada aqui.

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
| `AiInvocation`, `AiSpendDay`, `ai_governor` | Toda chamada de IA medida; teto por dia na loja e **por função** (`Shop.ai_limits["purposes"]`); 80% avisa, 100% para. | Trava de custo da Anaïs | Um propósito novo `strategy` em `shopman/shop/ai.py::PURPOSES`. |
| `BIScenarioReport` | "O B.I. propõe, versionado; nunca executa": guarda o que a IA viu (com hash), o que devolveu, quem pediu, com que modelo. | A rodada da Anaïs | Um foco novo (`guidelines`) em vez de um pipeline novo. |

## 6. Onde a diretriz aparece

1. **B.I., tela "Diretrizes"** (bi-nuxt, por uma projection registrada): a lista das ativas com a
   leitura de hoje e da semana, a árvore do desdobramento, o histórico de versões e a fila de
   **revisão** (manter, ajustar como nova versão, encerrar). As propostas da Anaïs ficam numa
   área só do dono.
2. **Central** (hub-nuxt): um cartão por diretriz ativa visível ao público da tela, com o estado
   do dia ("Folhado: 0 min de vitrine vazia até agora"; "Almoço: mediana 8 min, 22 pedidos").
   A área vê as metas em minutos e unidades; **meta em R$ é só do dono, em toda tela, sem
   exceção** (decisão 6: "segurança absoluta sobre valores"). A projection nem monta o cartão em
   dinheiro para quem não é o dono, e há teste de que o gerente não o recebe.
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

1. **Nada de ranking nem placar público.** A meta da pessoa aparece para ela, para o **gerente da
   loja dela** e para o dono (decisão 5: "gerente da loja vê do pessoal da loja, apenas"). O
   escopo é a loja: hoje a `Shop` é singleton e cada implantação é uma loja, então o gerente de
   uma loja nunca enxerga a equipe de outra por construção; se um dia uma implantação tiver mais de
   uma loja, a regra já está escrita por loja e o teste a protege. Nenhuma tela lista pessoas por
   desempenho nem compara uma com outra (a mesma família de regra do caixa às cegas e do "Gerente
   vê o valor de um registro, nunca o agregado"); o gerente vê a meta de cada pessoa, uma por vez,
   e meta individual em R$ continua só do dono.
2. **Só o que a pessoa controla** (métrica de entrada, Deming e North Star): "repor o folhado
   quando o aviso chega" sim; "vender mais" não.
3. **Desdobrada de uma diretriz de área**, com medida própria e combinada com a pessoa (o catchball).

Nota: o resumo da coordenação citava que o Conselho prefere "prêmio do time". Procurei no texto
do Conselho Estratégico e não achei essa regra; ela não foi usada como fonte aqui. A **métrica de
avaliação dos colaboradores** é assunto adjacente e ficou de fora deste plano (#3898).

## 9. A Anaïs, Conselheira Estratégica & Financeira (o sugeridor do B.I.)

**Quem é** (decisão 11, 02/12: "Sim, é a Anaïs! Sutilmente, será uma agente Conselheira
Estratégica & Financeira, nessa ordem, com exatamente as atribuições e características que
determinamos hoje!"). O "sugeridor" e depois "Consultor" deste plano é a **Anaïs**. O papel tem
duas partes, nesta ordem: **estratégia primeiro** (ler a Constituição da casa e o B.I., analisar,
propor diretrizes e cláusulas), **finanças depois** (o financeiro do dia a dia, com o BPO). Ela
conhece o negócio e a estratégia. Não é uma instância do framework de comércio conversacional:
aquele fala com cliente e vende; a Anaïs fala com a casa e não vende.

**Persona e tipo.** A persona (nome, tom, apresentação) é dado do tenant; o tipo é código, em
inglês. O tipo proposto é **`strategy_finance`**: diz o papel na ordem que o dono deu.
O `finance` de setembro descreve só a segunda metade e por isso sai.

**Permissões: por ferramenta, sem nível de acesso novo.** Cada ferramenta declara a sua permissão
Django.

| Ferramentas | Permissão | Quem tem |
|---|---|---|
| Estratégia e Constituição: ler a Constituição da casa, a rodada semanal, propor diretriz, propor cláusula, as perguntas do dono sobre estratégia | `backstage.use_strategy_tools` | só o dono |
| Financeiro: as ferramentas do BPO | as permissões financeiras de cada ferramenta | o dono e o grupo "BPO Financeiro" |

O BPO Financeiro conversa com a Anaïs só sobre o financeiro e não alcança nenhuma ferramenta de
estratégia, nem o que elas devolveram. A garantia é de construção e tem teste: a conversa de um
usuário só monta contexto com o que as ferramentas dele devolvem, e uma proposta, uma cláusula ou
uma rodada da Anaïs nunca aparece numa conversa do BPO. Teste de 403 em toda rota e listagem de
estratégia para qualquer usuário que não seja o dono, inclusive o Gerente.

**Também propõe cláusula** (decisão 9). Quando o quadro mostra algo que nenhuma cláusula cobre
(uma diretriz necessária sem cláusula a que servir, ou duas cláusulas que se contradizem na
prática), a Anaïs propõe a cláusula nova ou o ajuste em rascunho, com o precedente que a motivou.
Só o dono aprova, e a aprovação gera a versão seguinte da Constituição da casa.

**O que vem de setembro, e o que vale hoje.** Precedência do dono: "o que for útil das conversas
antigas de setembro, aproveitamos. Mas, em geral, as decisões de hoje devem se sobrepor." As
fontes de setembro são a página "Agentes IA: Nice, Pierre, Étienne & Anaïs" (Notion, versão de
11/03/2026, conferida) e as decisões de 14/09 relatadas pela coordenação (não estão no
repositório; não as conferi).

| De setembro | Destino | Por quê |
|---|---|---|
| Persona é dado do tenant; tipo é código em inglês | **aproveitado** | Não conflita; só o tipo muda de `finance` para `strategy_finance`. |
| Sem níveis de acesso extras; cada ferramenta declara a permissão Django | **aproveitado** | É a regra da tabela acima. |
| O grupo "BPO Financeiro" fala com a Anaïs | **aproveitado**, limitado ao financeiro | O dono pôs a estratégia só para ele. |
| Nice e Pierre não acessam a Anaïs | **aproveitado** | Não conflita; nenhum agente de operador chama ferramenta de estratégia. |
| Funções financeiras (compromissos vindos de compras, gastos recorrentes, saúde financeira, relatórios) | **aproveitado como a parte "finanças"** do papel, fora deste plano | São do financeiro; este plano cuida da parte estratégica. |
| Público "Pablo e Laís" | **substituído** | Hoje é só o dono (a Laís saiu). |
| "A única que lê o Notion" e "propõe a v0.6 do Conselho" no Notion | **substituído** | O sistema é a fonte e o Notion é espelho (decisão 4); ela lê a Constituição da casa no sistema e propõe cláusula em rascunho no sistema (decisão 9). |
| "Acesso: tudo", inclusive o Notion inteiro | **substituído** | Ela lê só a camada de leitura do B.I., a Constituição da casa e as diretrizes (abaixo). |
| Agentes como orquestração entre os apps ("o agente pensa" no lugar do código) | **fora** | Contraria a v2 (decisão no núcleo tipado; efeito por comando autorizado) e o ADR-001; a Anaïs propõe, quem decide é o dono e quem executa é o sistema. |

**O que ela lê.** A Constituição da casa vigente (seção 4.4), que é a instrução macro do que observar; a
camada de leitura do B.I. (agregados com unidade, nunca `Order` nem nome de cliente); as
diretrizes e o histórico das revisões. Tudo de dentro do sistema (decisão 4: o sistema é a fonte,
o Notion é espelho).

**Como trabalha: a IA analisa e propõe; o B.I. faz a conta** (correção do dono, 02/12: "IA não
seria para apenas para redigir... seria sobretudo para analisar").

1. **O quadro (determinístico, sem IA, custo zero).** O B.I. calcula um quadro fechado e com
   unidade: cada coleção contra o mesmo período do ano anterior, cada hora do dia por modo de
   consumo, minutos sem vender por coleção, sobra por item, o andamento de cada diretriz ativa e
   cada cláusula sem diretriz. A IA não faz aritmética sobre dado cru: ela recebe números prontos,
   cada um com id, janela e fonte. O quadro também marca o que mudou além de uma régua; se nada
   mudou e nenhuma diretriz saiu da meta, a rodada semanal termina sem chamar modelo.
2. **A análise e a proposta (LLM).** O modelo lê o quadro sob a Constituição e responde, num
   contrato JSON validado: o que está acontecendo, por que isso importa para quais cláusulas, e
   as diretrizes que ele julga **necessárias** (título, porquê, manter ou melhorar, indicador do
   vocabulário fechado, meta, medidas, cláusulas que serve). Também pode propor encerrar ou
   ajustar uma diretriz ativa. É análise de verdade, não redação: é ele quem escolhe o que propor.
3. **A conferência (determinística).** Toda proposta passa por três portões antes de chegar ao
   dono, no espírito da "resposta com prova" da v2 §4.6: (a) todo número citado aponta para um id
   do quadro e bate com ele; (b) o indicador e a unidade existem no vocabulário fechado; (c)
   nenhuma cláusula `non_negotiable` com `typed_rule` é violada. Reprovada, a proposta é guardada
   na rodada com o motivo e não aparece como sugestão. Resposta fora do contrato vira rodada
   `failed`, nunca uma diretriz inventada (o padrão do `BIScenarioReport`).
4. **Jev ou LLM, conforme o papel.** O arranjo da v1 é "só LLM" para analisar e propor, com a
   conferência determinística depois. O Jev entra onde a decisão é tipada e mensurável, e o
   primeiro candidato é conferir a proposta contra as cláusulas que **não** têm `typed_rule` ("esta
   proposta contraria C-X?", com probabilidade e confiança), no lugar de mandar a pergunta a um
   segundo LLM. Entra quando um placar provar que acerta e custa menos. Escalar para um modelo mais
   capaz só por pergunta do dono que peça, com teto próprio.

**Trava de custo (o piloto gastou cerca de US$ 1.180 em loop entre 28/10 e 11/11).** Quatro
travas, todas obrigatórias:

- propósito próprio `strategy` com teto em `Shop.ai_limits["purposes"]` (o freio já para a
  função no teto e avisa a 80%), dimensionado para **US$ 5 por mês** (decisão 3; valor estimado,
  a medir na primeira rodada). O freio hoje é por dia: o teto do dia sai do mensal, e a soma do
  mês aparece na seção IA do B.I.;
- **uma rodada por semana**, guardada no banco (se já existe rodada da semana, não roda), mais as
  perguntas que o dono fizer, cada uma com teto por pergunta;
- uma chamada de análise por rodada (o quadro inteiro de uma vez), no máximo três propostas por
  rodada, **sem novo envio automático** quando falha;
- a mesma evidência (mesmo hash) não paga duas vezes.

O gasto aparece na seção IA do B.I. (`DEV-2026-067`) como uma linha "Anaïs: estratégia". O custo por
rodada é **estimado pela tabela de preços, não medido**; a primeira rodada mede.

**O primeiro teste da Anaïs (é o critério de aceite).** Rodar com o B.I. cortado em
30/11/2026, com o Yooga importado até lá. Ela tem de achar, sozinho, os dois sinais da análise
manual de 02/12: salgados de ago–nov caindo de R$ 136 mil (2025) para R$ 86 mil (2026), e o salão
das 12h caindo 37% em fev–jun; e propor algo equivalente ao Sal da terra e ao Almoço rápido, com
esses números na evidência e citando as cláusulas certas, dentro do teto. Se os dois sinais não
estão no quadro, o quadro está errado; se estão e a análise não os vê, troca-se a instrução ou o
modelo, com o mesmo teto, e a comparação fica registrada.

## 10. Fases

| Fase | Entrega | Valor | Depende de |
|---|---|---|---|
| **F0** | Importação do Yooga de volta (o B.I. está sem venda desde 20/07) e o alarme `import_silence` ligado para ela; de-para curado nas coleções `salgados` e `folhados`. | Sem isto nenhuma diretriz tem número hoje. | Nada de código novo de diretriz. |
| **F1** (o menor passo que entrega valor) | `Guideline` + `GuidelineDay` + Admin; as quatro diretrizes cadastradas como dado, com linha de base; leitura diária do que já dá para medir (almoços por dia e R$ de salgados pelo Yooga; o resto declara "sem medição"); filtros de coleção e janela no explorador; tela "Diretrizes" no B.I., só do dono. | O dono vê, todo dia, se as diretrizes andam. | F0. |
| **F2a** | A Constituição: `HouseConstitution` + `HouseClause` + Admin; carga inicial do Notion (Conselho) e das cláusulas pétreas da casa, em rascunho; o dono aprova cláusula a cláusula; `Guideline.clauses` passa a ser exigida para ativar; espelho no Notion atualizado pelo agente, pelo conector. | A Anaïs ganha a instrução macro; as quatro diretrizes passam a dizer a que servem. | F1. |
| **F2b** | A Anaïs, parte estratégica: tipo `strategy_finance`, propósito `strategy` com teto, ferramentas com `backstage.use_strategy_tools`, teste de que nada vaza para o BPO, quadro determinístico, análise e proposta por LLM, conferência determinística, foco `guidelines` no `BIScenarioReport`, propostas como rascunho só para o dono. Aceite = o teste do §9. | O B.I. começa a analisar e propor. | F2a. |
| **F3** | Com o balcão no Shopman: cartão na Central, aviso "restam 3, asse 6", leitura por `ShelfOutage` e KDS, alarme `guideline_missed`. | A diretriz vira gesto no chão de loja. | Balcão no Shopman. |
| **F4** | Desdobramento com catchball: a área propõe a filha em rascunho, o dono ativa; meta individual com as travas do §8. | Macro e micro. | F1. |
| **F5** | A Concierge obedece à Constituição: o adaptador da Nice monta as `lines` do perfil a partir das cláusulas com `typed_rule` e `applies_to` da Concierge (§4.4). | A mesma lei da casa no atendimento. | F2a; reconstrução da Concierge. |
| **F6** | Espelho automático: o sistema reescreve a página da Constituição no Notion a cada versão aprovada, com chave de integração no cofre. | O espelho deixa de depender do agente. | F2a; a chave, pedida só quando a F6 abrir. |
| Horizonte | Onboarding de tenant novo começando pela Constituição. | | Não desenhado. |

Tesouro esquecido entra na F1 como rascunho e só vira ativa depois do parecer do contador.

## 11. Decisões do dono

### 11.1 Respondidas em 02/12/2026 (todas)

| # | Pergunta | Resposta (palavras dele) | Onde aplicada |
|---|---|---|---|
| 1 | Vocabulário | "1 sim": Diretriz (meta + medidas), manter ou melhorar, desdobramento | §3 |
| 2 | Primeiro passo | "1 já": F0 + F1 agora | §10 |
| 3 | Ritmo da Anaïs (então "Consultor") | "1": uma rodada por semana sozinho + as perguntas dele, teto de US$ 5 por mês (estimado) | §9 |
| 4 | Estratégia que a Anaïs lê | "1 (Notion é espelho, ok! Pode usar de base agora se for util, porque tem mais informações inicialmente, mas no fluxo ideal será o espelho do sistema)" | §4.4, §9 |
| 5 | Quem vê a meta individual | "2 (gerente da loja vê do pessoal da loja, apenas)" | §8 |
| 6 | Quem vê as diretrizes de área | "1 (segurança absoluta sobre valores)" | §4.1, §6 |
| 7 | Nome do andar de cima | "por falta de um melhor, Constituição diz o que é" | §3, §4.4 |
| 8 | Primeira versão da Constituição | "1, claro!": a engenharia monta o rascunho a partir do Conselho e das cláusulas pétreas; ele aprova cláusula a cláusula ("eu decido, você faz, eu só autorizo") | §4.4 |
| 9 | A Anaïs e a Constituição da casa | "1": propõe cláusula nova ou ajuste em rascunho; só o dono aprova | §9 |
| 10 | Espelho no Notion | "2 já, mas podemos planejar 1 ok": agora o agente atualiza pelo conector; o automático fica para a F6, sem pedir a chave agora | §4.4, §10 |
| 11 | O Consultor e a Anaïs | "Sim, é a Anaïs! Sutilmente, será uma agente Conselheira Estratégica & Financeira, nessa ordem, com exatamente as atribuições e características que determinamos hoje! O que for útil das conversas antigas de setembro, aproveitamos. Mas, em geral, as decisões de hoje devem se sobrepor." | §3, §9 |

E a correção do papel da IA (fala 4 do §0), aplicada no §9: a IA analisa e propõe; o B.I.
calcula.

### 11.2 Ainda com o dono (fora do desenho)

A meta de almoços e a data, o N de opções salgadas, o horário de corte do folhado e a comissão
do Diofer. Não há decisão de desenho em aberto neste plano.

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
- Internas: [v2 do comércio conversacional](../research/INTELIGENCIA-COMERCIO-CONVERSACIONAL-v2.md)
  (§0, §1.3, §4.1, §4.3, §4.6, §5.8, §9.1) e
  [cláusulas pétreas da Concierge](../research/2026-11-30-concierge-clausulas-petreas.md);
  `packages/conversational-commerce/conversational_commerce/contracts/deployment_profile.py`
  (`ProfileLine`, `house_rules_ref`); `shopman/storefront/concierge/house_rules.py`.
