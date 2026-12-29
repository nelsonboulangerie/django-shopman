# DIRETRIZES-NO-BI: as diretrizes comerciais vivendo no Shopman

> **Status: 📐 plano, sem código; decisões 1 a 19 e 21 (a numeração pulou a 20), o limite de metas, os nomes de
> P-11, P-12 e M-06, a data da virada do horário (15/12/2026) e os números das quatro
> diretrizes e de Salgados de volta, as pétreas e a página de aprovação da Constituição da casa
> RESPONDIDOS em 02/12/2026 (§11.1). Volta ao dono: as interseções do P-01, M-07, M-08, M-14 e M-16
> (§11.2). Revisado pela revisão adversarial de 02/12/2026 (24 achados).** O rascunho v1 da Constituição da casa,
> reconstruído do Conselho, mora em [CONSTITUICAO-DA-CASA-RASCUNHO-V1](CONSTITUICAO-DA-CASA-RASCUNHO-V1.md).
> Compromissos `DEV-2026-146` (diretrizes), `DEV-2026-147` (a Constituição da casa, seção 4.4, agora
> com o método do Conselho Estratégico), `DEV-2026-148` (os princípios do produto, seção 4.5),
> `DEV-2026-150` (o horário novo, ter a sáb das 9h às 17h, seção 4.3.1) e `DEV-2026-152` (o canal
> de conversa com a Anaïs, seção 9.1). F0 + F1
> aprovadas ("1 já"). Base auditada:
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
6. Sobre o método (02/12): "Nossos criterios de decisão estratégica, que desenvolvemos um tempo
   atrás... Tinha uma bela discussão a respeito!!! Tem algo de lá que enriqueceria a questão da
   Constituição aqui??? Veja com atenção, recupere princípios e referências usadas à época, etc.
   É sério, e deve ser muito bem feito desde o princípio!"
7. Sobre reconstruir o Conselho: "Aproveite para aprimorar tudo que tinhamos desenvolvido à época!
   Desconstrua tudo sem dó, para reconstruir melhor! A melhor hora é agora! Simples, robusto e
   elegante!!! 'Constituição > Princípio > Método > Jurisprudência' parece interessante como
   estrutura..."
8. Sobre o horário: "ja em janeiro deveremos alterar os horarios da loja para ter-sáb das 9h às
   17h ok! Isso afeta as regras!" E depois, a data: "Vamos virar oficialmente dia 15 de dezembro
   (prazo legal é dia 16)".
9. Sobre o rascunho v1 da Constituição da casa: "fique a vontade! A hora de modelar bem a coisa
   toda é agora! Sem dó!!!"; e a pergunta que virou o caminho da tensão (M-20 do rascunho):
   "Eventualmente teriam casos que correriam o percurso 'todo' ao ponto de eventualmente sugerir
   reavaliação de uma clausula superior/anterior?"
10. Sobre a Anaïs (`DEV-2026-152`): "precisamos definir o padrão de interação com Anaïs... Chat?
    CLI inicialmente ou o que? Claro que ela em si deve ser agnóstica."

O primeiro caso de uso são as quatro diretrizes de 2027 (Notion, "Diretrizes 2027", versão 1 de
02/12/2026): **Almoço rápido**, **Folhado infinito**, **Tesouro esquecido** e **Sal da terra**.

## 1. Em um fôlego

Três andares. No topo, a **Constituição**: as cláusulas que a casa não negocia (valores,
inegociáveis, objetivos maiores, critérios de decisão), tabuladas, versionadas, legíveis por
pessoa e por IA. Dela derivam as **Diretrizes**, e de cada diretriz, as **metas e medidas**. A
Constituição traz o **método** do Conselho Estratégico: decide-se sobre a **necessidade** que a
diretriz serve, com a calibração declarada **antes** de medir, pelos filtros **em ordem**, e
veredito só se revisa com **fato novo**.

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
| **Conselho Estratégico** (Notion, v0.5; o método inteiro) | Princípio reitor com testes e modos de falha; a **necessidade** como objeto da decisão; **a calibração se declara ANTES**; filtros em ordem estrita; passos curtos com métrica de corte antes; Rito de Saída; Cláusula do Fato Novo; o Filtro 7 (hoje o Investimento de marca a fundo perdido); capacidade agregada; "toda avaliação deve ser capaz de dizer não". | A forma inteira da Constituição da casa (seção 4.4): três títulos, o mapa, a jurisprudência, a Anaïs adversarial. |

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
| **Cláusula** | `HouseClause` | A unidade em que o Princípio e o Método se escrevem, como o artigo numa constituição: tipo, enunciado curto, onde se aplica, teste, falha. |
| **Cláusula pétrea** | `HouseClause.entrenched` | Propriedade, não tipo: a cláusula que só muda por emenda declarada do dono, nunca na revisão normal nem por proposta da Anaïs. |
| **Veredito** | `HouseVerdict` | A unidade da Jurisprudência: uma decisão do dono, com a razão dominante, a calibração e as cláusulas que aplicou. Só fato novo o revisa. |
| **Tensão** | `HouseVerdict.tensions` | O caso que esbarra numa cláusula que os fatos põem em dúvida. Registra-se no veredito e o dono escolhe a saída: versão nova, emenda, exceção declarada ou ajuste do caso (rascunho, M-20). |
| **Diretriz** | `Guideline` | O que a casa decidiu perseguir: uma meta com as suas medidas. |
| **Meta** | campos `target_*` da `Guideline` | Objetivo + valor + prazo: o indicador, o número e, se for de melhorar, a data. |
| **Meta de manter** | `kind="maintain"` | Um padrão que vale todo dia, sem prazo (Folhado infinito). |
| **Meta de melhorar** | `kind="improve"` | Um salto com prazo, medido contra a linha de base (+10 almoços por dia). |
| **Medida** | `measures` (lista) | O que se faz para atingir a meta ("aviso das 10h30 no App Mkt"). |
| **Desdobramento** | `parent` | A medida de cima que tem número vira a meta de uma diretriz de baixo. |
| **Leitura do dia** | `GuidelineDay` | Cumpriu, não cumpriu ou sem medição, com o valor e a origem. |
| **Revisão** | `review_*` | O dono olha a diretriz no ritmo combinado: manter, ajustar (nova versão) ou encerrar. |
| **Anaïs** (persona do tenant; decisão 11) | propósito de IA `strategy` e permissão `backstage.use_strategy_tools` (sem tipo em código ainda, §9) | A Conselheira Estratégica & Financeira: lê o B.I. e a Constituição da casa e propõe diretrizes e cláusulas. |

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

Moram em `shopman/backstage/models/guideline.py` e `constitution.py` (Constituição da casa, mapa de
necessidades e jurisprudência), ao lado de `BIAlertRule`, `DailySalesFact` e
`BIScenarioReport`. O B.I. é backstage; o Core não muda (nenhuma das peças abaixo precisa de
campo em `packages/`). É dado de loja editado no Admin/Unfold, não `settings` nem env (ADR-042).

### 4.1 `Guideline`

| Campo | Tipo | Para quê |
|---|---|---|
| `ref`, `title`, `why` | slug, texto | Nome que entrega o conceito ("Folhado infinito") e o porquê, com o número que o motivou. |
| `kind` | `maintain` \| `improve` | Meta de manter ou de melhorar. |
| `clauses` | M2M `HouseClause` | As cláusulas que a diretriz serve (seção 4.4). Obrigatória para ativar: diretriz que não serve a nenhuma cláusula é sinal de que falta cláusula, ou de que a diretriz não deveria existir. |
| `needs` | M2M `HouseNeed` | As necessidades que ela serve (seção 4.4.2). Obrigatória para ativar: o Teste da Ausência ("que necessidade fica órfã?") vale para a diretriz. |
| `status` | `draft` \| `active` \| `ending` \| `ended` | Rascunho (do dono, da área ou da Anaïs), ativa, anunciada para sair (o Rito de Saída), encerrada. |
| `origin` | `owner` \| `area` \| `advisor` | Quem propôs. Só o dono ativa. |
| `end_reason` | `met` \| `missed` \| `declined` \| `superseded` \| `dropped` | Por que acabou. Sugestão recusada é `declined`, nunca apagada. |
| `starts_on`, `ends_on` | data | Vigência. `improve` exige `ends_on` (o prazo da meta). |
| `parent` | FK para `Guideline` | Desdobramento. A filha diz qual medida da mãe realiza (`parent_measure`). |
| `scope_level` | `house` \| `area` \| `person` | Casa, setor, pessoa. **App não é nível**: app é onde a diretriz aparece, e quem responde por uma meta é uma área ou uma pessoa. |
| `area` | as audiências do `OperatorAlert` (`production`, `orders`, `finance`, `operations`) | O setor dono da meta (vazio na casa). |
| `assignee` | FK `User`, só em `person` | De quem é a meta individual. Quem a vê: a pessoa, quem tem `backstage.view_team_guidelines` (o grupo Gerente) e o dono (decisão 5, §8). |
| `owner` | FK `User` | Quem responde pela diretriz e faz a revisão. |
| `window` | JSON | Quando a meta vale, **relativo ao expediente de cada dia** (seção 4.3.1): os dias em que a loja abriu e, no dia, hora fixa só quando a regra é fixa (`"from": "11:00"`) ou âncora no expediente daquele dia (`{"anchor": "close", "offset_minutes": -60}`), lido do `DayContext`, nunca da grade de hoje. Nunca dia da semana nem hora de expediente gravados na diretriz. |
| `collection_refs`, `skus`, `channel_refs` | listas de ref | O recorte de produto e de canal. Reusa as coleções do offerman (`folhados`, `salgados` já existem na taxonomia do Cardápio 2027; a do almoço nasce como coleção). |
| `indicator` | JSON | Qual leitura do B.I. mede a meta (§5): `{"metric": "hours_without_stock", "per": "day"}`. Vocabulário fechado, validado pela mesma gramática do explorador (as métricas são as dele: `hours_without_stock`, `unavailable_hours`, `orders`…). |
| `target_comparator`, `target_value`, `target_unit` | texto, decimal, texto | O número que não é dinheiro: "≤ 0 minutos", "≥ 3 opções", "≥ 40 almoços". |
| `target_q` | inteiro (centavos) | **Dinheiro mora só aqui**, em centavos inteiros, como em todo o Shopman. Indicador da família de dinheiro torna a diretriz, a leitura e o cartão só do dono, sem exceção (decisão 6): a regra é derivada do indicador, não um campo que alguém possa desmarcar. |
| `baseline_value`, `baseline_q`, `baseline_note`, `baseline_days` | decimal, centavos, texto, lista de datas | A linha de base **medida e gravada antes**, com a janela, a fonte e **os dias usados** (os dias em que a loja abriu, pelo `DayContext`). Guardar os dias impede que a troca da grade reescreva a base. |
| `calibration` | JSON | A calibração declarada antes de ativar (seção 4.4.3): linha de base, meta, janela, a folga do início (quando houver), a amostra mínima do dia e, na de melhorar, a métrica de corte. Congelada ao ativar: depois disso, meta e calibração são só leitura, inclusive no Admin. |
| `measures` | JSON | As medidas: `[{"ref", "text", "area", "load_minutes_day"}]`. A que tem número vira filha; a carga estimada entra na soma por área (capacidade agregada, seção 4.4.4). O `text` chega à área, por isso **não aceita valor em dinheiro** (validação ao salvar, com teste). |
| `brand_investment`, `brand_limit` | booleano, JSON | Investimento de marca a fundo perdido: a diretriz que vale pela marca, e não se paga, é declarada assim e tem limite próprio (`{"hours_month", "money_q"}`; o dinheiro só o dono vê). |
| `exit` | JSON | O Rito de Saída (seção 4.4.5): data, o que acontece com cada medida, quem é avisado, a sucessora. Exigido para passar a `ending`. |
| `verdict` | FK `HouseVerdict` | A decisão do dono que a ativou, recusou ou encerrou, com a razão dominante e a calibração (seção 4.4.6). |
| `nudge` | JSON | A medida que o sistema executa sozinho: o aviso ao operador (§6). |
| `evidence` | JSON | O que justificou a diretriz (da Anaïs ou da análise do dono): números, janelas, fontes. |
| `advisor_round` | FK `StrategyRound` | A rodada da Anaïs que a propôs, para reproduzir o que ela viu (§9). |
| `supersedes` | FK para `Guideline` | Versão. Diretriz ativa não tem meta editável: mudar indicador, valor, prazo, recorte, `window`, `nudge` ou a carga de uma medida (`measures[].load_minutes_day`) cria a próxima versão e encerra a anterior como `superseded`. Texto (`title`, `why`, `measures[].text`) se edita livremente. |
| `review_every_days`, `last_reviewed_at` | inteiro, data | O ritmo do PDCA (padrão sete dias). |
| `decided_by`, `decided_at` | FK `User`, data | Quem ativou ou recusou, e quando. Ativar é permissão própria (`backstage.activate_guideline`), que só o dono tem; quem só tem `change_guideline` edita o rascunho e não ativa. |

**Histórico.** `Guideline`, `HouseConstitution`, `HouseClause` e `HouseNeed` levam
`HistoricalRecords`, como o `RuleConfig` (`shopman/shop/models/rules.py`): toda edição, de quem e
quando, inclusive a de quem é superusuário.

**O que quem não é o dono recebe.** A projection de diretriz para a área e para o Gerente monta uma
**lista fechada** de campos: `ref`, `title`, `kind`, o nome do indicador, `target_comparator`,
`target_value`, `target_unit`, `starts_on`, `ends_on`, `measures[].text` e a leitura do dia
(`result`, `value`). Nunca `why`, `evidence`, `baseline_note`, `calibration`, `brand_limit`, a
rodada da Anaïs, nem campo `_q`; diretriz com indicador de dinheiro nem aparece. Teste com o Sal
da terra: o `why` dele nasce da queda do faturamento de salgados, e o cartão do Gerente chega sem
ela.

Chaves novas de JSON (`window`, `indicator`, `calibration`, `measures`, `brand_limit` com `money_q`, `nudge`,
`exit`, `evidence`, e as de `HouseVerdict` e `HouseClause`) entram antes em
`docs/reference/data-schemas.md` (regra 6.3).

### 4.2 `GuidelineDay` (a leitura do dia)

Uma linha por diretriz ativa por dia **em que a loja abriu** (pelo `DayContext` daquele dia):
`value` (ou `value_q`, se é dinheiro), `target_value` daquele dia, `result` (`met` \| `missed` \|
`no_data`), `source` (`shopman`, `yooga`, `manual`), `sample_size`, `coverage_note` ("balcão no
Yooga: vitrine não medida") e `final_at`.

- **Enquanto o período está aberto, recalcula-se** do dado de baixo, como o `DailySalesFact`.
- **Quando o período fecha, a leitura vira final** (`final_at`): o dia, na de manter; o prazo, na
  de melhorar. Daí em diante nada a reescreve: nem o `ingest_yooga --rebuild`, nem a curadoria do
  de-para, nem o dia nativo que vence o histórico. Dado que muda depois aparece na revisão como
  nota, nunca como leitura nova. É o que torna a M-04 (calibração antes) verdade no sistema, e não
  só disciplina.
- **Amostra mínima.** Abaixo da amostra declarada na calibração, a leitura é `no_data` (exemplo:
  o preparo do almoço num dia com menos de 20 pedidos; o percentil 90 de sete pedidos é ruído).
- **A leitura manual nunca é recalculada.** `source="manual"` existe porque o próprio Notion
  decidiu que o tempo do almoço se mede "por amostra registrada à mão" até o KDS entrar no balcão;
  a amostra entra com quem registrou, e o recálculo só toca as linhas que não são manuais.
- **Meta de pessoa é dado pessoal de colaborador.** A `GuidelineDay` de diretriz `person` tem base
  legal e prazo de guarda declarados antes da F4 (proposta de partida: execução do contrato de
  trabalho, LGPD art. 7º, V, e guarda de 12 meses depois do fim da meta, com expurgo), e nunca vai
  ao quadro da Anaïs (§8).

### 4.3 As quatro diretrizes de 2027 modeladas

Números aprovados pelo dono em 02/12/2026 (relayados pela coordenação). Toda hora abaixo que
depende do expediente é **relativa ao calendário vivo** (seção 4.3.1), nunca hora fixa.

| Diretriz | Nível | Tipo | Meta | Medidas (as com número viram filhas) |
|---|---|---|---|---|
| **Almoço rápido** | casa | melhorar, em dois passos curtos | **vendas por dia na janela 11h a 14h, todas as vendas da janela** (o mesmo recorte da linha de base; a coleção `almoco` é medida, não recorte), média das últimas 4 semanas, só nos dias em que a loja abriu (`DayContext`). Linha de base de referência: **~30 por dia, 7 delas no salão** (fev–jun 2026, Yooga, seg a sáb, medido); **remedida só de ter a sáb** antes de ativar, porque desde 15/12 a segunda não abre. **Passo 1: +5 por dia até 31/01/2027. Passo 2: +10 por dia até 31/03/2027.** O passo 2 é **diretriz nova**, que só nasce depois que o passo 1 termina `met` (M-08: cumpriu, vira o padrão; não cumpriu, sai pelo Rito); o passo 1 fica no histórico com o seu resultado. | cardápio curto (coleção `almoco`); aviso diário ~10h30 no App Mkt; **serviço em até 10 min** (filha) |
| ↳ Serviço do almoço | área `production` | manter | do pedido ao pronto **≤ 10 min em 9 de cada 10 pedidos** (percentil 90) na janela, itens da coleção `almoco`, pelo KDS; **amostra mínima de 20 pedidos no dia**, abaixo dela "sem medição" | o almoço cabe em uma pessoa (Filtro 4) |
| **Folhado infinito** | casa | manter | 0 minuto de **vitrine vazia** (`hours_without_stock`: estoque físico, canal balcão) por SKU da coleção `folhados` **que está no plano de produção do dia**, de **abertura + a folga declarada na calibração** (a primeira fornada não sai às 9h) até a **última fornada = fechamento − 1h30** do expediente do dia | "quando restarem 3, asse 6" (nudge da filha). **Revisão em 4 semanas pela sobra medida** (`leftover`). |
| ↳ Reposição do folhado | área `production` | manter | mesma meta, por item | nudge: `{"at_most": 3, "bake": 6, "until": {"anchor": "close", "offset_minutes": -90}}`, com exceção por SKU |
| **Sal da terra** | casa | manter | **≥ 3 opções salgadas à venda da abertura até fechamento − 1h, sempre com o Hot Dog Vienna e ao menos um folhado salgado** entre elas; medido pelo **estoque físico** (a leitura de `hours_without_stock`), não pelo `ShelfOutage`, que conta como disponível a fornada planejada com vaga (§5) | aumentar a oferta primeiro. **Em 4 semanas o B.I. revê o número por horário.** |
| ↳ Salgados de volta | casa | melhorar | faturamento de salgados por mês contra o mesmo mês do ano anterior: **recuperar metade da queda até 30/06/2027** (o dono, 02/12). A queda de ago–nov e o valor da meta estão medidos, no B.I. do dono | só o dono vê (é dinheiro; regra do Gerente) |
| **Tesouro esquecido** | casa | melhorar, **piloto ajustável** | **unidades recuperadas por dia**: o que sai na rota e é vendido, de uma sobra que iria para o lixo. Linha de base, medida antes: o que o "Ontem" já recupera no balcão e o que vai para o lixo depois dele. A rota leva só o que sobra **depois** do Ontem, e a venda do Ontem no balcão é guarda (não pode cair). Em dinheiro, só o dono vê. | rota pela lista do WhatsApp. **Calibração declarada antes (o dono, 02/12):** preço da rota a 50% do **preço cheio do balcão**, como piloto ajustável. **A parte de quem faz a rota não é campo da diretriz nem deste documento:** é remuneração, mora no contrato com quem faz a rota (meta separada de remuneração, §2 e §8); o número está com o dono. **Espera o parecer do contador** (a parte de quem faz a rota e a NFC-e) antes de virar ativa. |

**A conta do Tesouro esquecido, declarada antes de medir.** Com a rota a 50% do preço cheio do
balcão, a casa recupera, de cada item vendido na rota, o preço da rota menos a parte de quem a faz
(a "fração recuperada", calculada com o número do contrato, só na tela do dono). Só cobre o custo direto dos itens cujo custo cabe nessa fração; acima disso, cada unidade vendida na rota
ainda dá prejuízo sobre o custo direto, embora menor que o do lixo (que é o custo inteiro). A
comparação honesta não é só com o lixo: é com o que o Ontem já recuperaria no balcão, e por isso a
rota leva apenas a sobra depois do Ontem. A fração é estimativa; o custo real por item vem das fichas técnicas (custo por SKU do
Craftsman/Stockman), e a F1 mede, por item que sai na rota, o custo direto contra a fração recuperada. A tela
separa os itens em "cobre o custo" e "reduz a perda" e não chama de lucro o que é perda menor. Ser
piloto ajustável quer dizer: o preço da rota e a parte do contrato são calibração gravada antes; mudá-los é versão nova da
diretriz, com o motivo (seção 4.4.3), nunca edição silenciosa.

#### 4.3.1 Horário relativo ao calendário vivo (`DEV-2026-150`)

O horário da loja vai mudar: hoje é **seg a sáb, 9h às 18h**; a partir de **terça, 15/12/2026**,
**ter a sáb, 9h às 17h**. Uma regra com hora fixa ("até as 16h") quebraria na virada e mentiria em feriado. Por
isso nenhuma diretriz guarda hora do expediente: a `window` e o `nudge` se escrevem **relativos ao
expediente**, pela regra do dono de que dado dinâmico sai da fonte viva.

**Mas a grade não tem vigência.** `Shop.opening_hours` é a grade de hoje; lida para um dia passado,
ela reescreve o passado (depois de 14/12, a segunda de ontem pareceria fechada, e a linha de base
perderia as segundas). Por isso há duas fontes, cada uma no seu tempo:

- **o dia de hoje e o futuro** (o aviso que dispara agora, o `nudge`) leem o calendário vivo
  (`Shop.opening_hours` + `closed_dates` + turnos, pelo `business_calendar`);
- **todo dia passado** (a leitura do dia, a linha de base, a revisão) lê o **`DayContext`** daquele
  dia: `open_minutes`, `opens_at` e `closes_at`, carimbados no próprio dia. Dia aberto é
  `open_minutes > 0`.

**Defeito no main hoje, a corrigir antes de 14/12 (issue #3925).** O `stamp_day` sobrescreve o dia
já carimbado, e o `stamp_recent_days` (diário, pelo `maintenance_worker`) recarimba os últimos 7
dias com a grade do momento: na troca de 14/12, a semana anterior ficaria com a grade nova, e o
B.I. que já existe (que lê o carimbo) mentiria. A correção é do `stamp_day`, não deste plano.

**Feriado, dia curto e turno.** Feriado não fecha a loja sozinho (`holiday_calendar`): 25/12 e
01/01 caem numa sexta; se a loja não abrir, o fechamento entra em `closed_dates` e o `DayContext`
o registra, e o dia não gera leitura. Num dia curto, a janela fixa (11h a 14h) se corta pelo
expediente do dia. Com turnos (`business_calendar.shifts_for`), "fechamento" é o fim do último
turno do dia.

| Regra | Escrita | Até seg 14/12 (seg a sáb, 9h às 18h) | Desde ter 15/12/2026 (ter a sáb, 9h às 17h) |
|---|---|---|---|
| Última fornada do folhado | fechamento − 1h30 | 16h30 | 15h30 |
| Sal da terra vale até | fechamento − 1h | 17h | 16h |
| Janela do almoço | 11h a 14h, fixa, porque cabe no expediente de qualquer jeito | 11h a 14h | 11h a 14h |
| Dias medidos | os dias em que a loja abriu (`DayContext`) | seg a sáb | ter a sáb: **a segunda some das medidas** |

A `window` aceita âncora: `{"from": {"anchor": "open"}, "to": {"anchor": "close",
"offset_minutes": -60}}`; hora fixa só quando a regra é de fato fixa (`"from": "11:00"`). Dia
fechado não gera `GuidelineDay` (não é "sem medição", é dia que não existe para a meta), e a linha
de base compara só dias abertos, com a lista deles gravada (`baseline_days`). Uma janela relativa que, num dia de
horário curto, termina antes de começar, não gera leitura naquele dia e o log diz por quê.

**A data da virada: terça, 15/12/2026** (o dono, 02/12: "Vamos virar oficialmente dia 15 de
dezembro (prazo legal é dia 16)"). A segunda, 14/12, é o último dia no horário velho; desde a
terça, o último folhado sai às 15h30 e o Sal da terra vale até as 16h. O horário está decidido, sem
condição prévia. A virada é um gesto só, com três partes, feito na noite de 14/12, depois do
fechamento:

1. **Trocar a grade da `Shop.opening_hours`** no Admin (segunda fechada; ter a sáb, 9h às 17h). A
   loja online segue sozinha: o Storefront lê a grade (`storefront/presentation`, cabeçalho e
   rodapé, o estado "aberto/fechado", a janela de retirada e o JSON-LD `openingHoursSpecification`
   do site). As diretrizes seguem sozinhas pelas âncoras acima.
2. **iFood: não segue sozinho hoje.** O código manda a grade para o iFood (`ifood_merchant.sync_store`,
   disparado ao salvar o horário no Admin), mas atrás de `IFOOD_MERCHANT_SYNC` e do módulo Merchant,
   que estava **não homologado** (403) no plano `IFOOD-MODULOS-OPCIONAIS-HOMOLOGACAO.md`
   (`DEV-2026-044`); não conferi o estado de hoje do chamado. Enquanto não homologar, o horário do
   iFood se troca à mão no Portal do Parceiro, no mesmo dia.
3. **Google: não segue.** O Shopman só publica posts no Perfil da Empresa
   (`marketing_delivery_google.py`, `localPosts`); o horário do perfil não é escrito pelo sistema.
   O JSON-LD do site muda sozinho, mas o horário que aparece no Maps e na busca se troca à mão no
   Perfil da Empresa, no mesmo dia. Escrever o horário do perfil pelo sistema seria frente nova
   (a mesma API, outro recurso), fora deste plano.

### 4.4 A Constituição: o andar de cima (`DEV-2026-147`)

O que instrui a inteligência a propor diretrizes, e o que nenhuma diretriz pode contrariar.

**O pedido do dono, aqui (02/12):** trazer do Conselho Estratégico o **método**, não só o
conteúdo. "Não é que não possamos mudar o que definimos como criterios de decisão estrategica la,
mas a forma como foi feito, o que considera, é absolutamente enriquecedor e merece entrar na
discussão desde já." Fontes lidas por inteiro (Notion): *Conselho Estratégico, Parâmetros de
Decisão* (v0.5, de 24/07, com vereditos até 10/10/2026) e as vizinhas em Planejamento
Estratégico: a própria página (missão, crenças, públicos), *Kissaten & a Casa de Chás* (as leis
de Apenas ser, sem anunciar que é), *Reestruturação, Mapa de Decisões* e *Identidade Sonora*. O que segue é o método
traduzido para dado; o conteúdo entra como carga inicial, cláusula a cláusula (decisão 8).

#### 4.4.1 Três títulos, como uma constituição de verdade

O Conselho já tem a forma: um princípio que fica acima de tudo, um método que se aplica sempre do
mesmo jeito e uma jurisprudência que se acumula. A Constituição da casa copia essa forma, com o
nome que o dono aprovou: **Constituição > Princípio > Método > Jurisprudência**. O conteúdo não é
cópia: o rascunho v1 ([CONSTITUICAO-DA-CASA-RASCUNHO-V1](CONSTITUICAO-DA-CASA-RASCUNHO-V1.md))
reconstrói o Conselho v0.5 parte por parte ("Desconstrua tudo sem dó, para reconstruir melhor!"),
dizendo o que ficou, o que mudou, o que caiu e por quê.

| Título | O que é | De onde vem a carga inicial | Muda como |
|---|---|---|---|
| **I. Princípio e identidade** (o que a casa é) | O princípio reitor e a identidade, com os testes que os tornam capazes de reprovar. | Conselho (princípio reitor, a cláusula da despensa natural); Planejamento (missão, crenças, públicos); Kissaten (Apenas ser, sem anunciar que é, Bússola). | Raramente, por versão nova. |
| **II. Método** (como a casa decide) | O objeto da decisão, a calibração, os filtros em ordem, as regras de entrada e de saída, as referências aceitas e as rejeitadas. | Conselho (Mapa de Necessidades, calibração, os sete filtros, mecanismos, Fato Novo, Rito de Saída). | Por versão nova, quando um filtro muda de **substância**. |
| **III. Jurisprudência** (o que a casa já decidiu) | Os vereditos, que são precedentes: veredito, razão dominante, calibração usada, condições, o que o reverteria. | Os vereditos do Conselho (moagem, equipamentos, Coffee Cola, fila de espera, servidor local e os demais). | Cresce a cada decisão; um veredito só se revisa por fato novo. |

Em conflito, o título de cima vence: o princípio vence o método, e nenhum veredito vale contra o
princípio. Dentro de uma parte, a cláusula pétrea vence a comum. A Jurisprudência é feita de
vereditos, não de cláusulas, e cada veredito cita as cláusulas que aplicou.

**Título I, o que entra (o dono respondeu cláusula a cláusula em 02/12; rascunho, seção 6):**

- **Omotenashi e Kaizen** (P-00, pétreo, aprovado em 02/12), acima de todas as cláusulas: o dono os
  quer em tudo, não só na elegância. É o mesmo par dos princípios do produto (seção 4.5), agora
  para a casa.
- **Simples, Robusto, Elegante**, cada um com os testes e os **modos de falha** do Conselho, porque
  é isso que deixa a cláusula dizer não. *Simples* é a experiência de quem usa ("deve ser
  ridiculamente fácil para o operador"), mesmo quando fazer dá trabalho; explica-se num fôlego;
  cada parte tem função nomeável; falha para o **simplório** (compressão que amputa) e para o **barroco** (complexidade
  por vaidade ou medo de decidir). *Robusto*: o comportamento sob estresse (verga sem quebrar), cobertura (o
  máximo de necessidades reais com o mínimo de elementos, sem redundância e sem lacuna) e
  independência do autor (o que só uma cabeça domina é ponto único de falha); robustez madura é
  **estrutura fixa com calibração móvel**. *Elegante*: a ética que se vê na forma e no trato; "nunca
  vantagem tirada"; força mínima, com respeito; o teste final é a pessoa sair "sem jamais
  suspeitar que alguém quis levar vantagem". É uma das formas do omotenashi, não ele inteiro.
- **A identidade**: *Bom, Bonito e Justo; sem pressa e sem culpa*; Shinise e shokunin ("rosto
  discreto, voz orgulhosa"); a casa brasileira, com a forma da tríade França (o refinamento),
  Japão (a contenção) e Alsácia (o calor) (P-10, opção "ambas").
- **Apenas ser, sem anunciar que é**, com as três leis: a influência
  japonesa e francesa aparece no método, nunca no estereótipo de ingrediente; a casa não entra em moda no auge; e **"apenas ser, não falar que se é"** (o
  posicionamento é bússola interna, nunca slogan). A terceira lei vale para a copy, o Storefront
  e a Concierge.
- **Comida de verdade, com prazer**, com a **cláusula anti-fitness**: o teste é a despensa, não o
  nome do processo (ingrediente de cozinha passa; aditivo que só existe em fábrica reprova), e a
  casa nunca faz "versão fit", "proteica" ou "zero".
- **Os públicos**: o primário, e os **descrentes**, que não são o público da casa (vítimas do FAST e
  do FIT), com a ressalva do próprio dono: dieta restritiva real de saúde não é descrença.
- **A Bússola**: bebida > lanche > pão, por margem e esforço, nunca por receita por unidade. Muda
  a ordem em que as respostas são projetadas e recebem o tempo do dono, não a identidade.

Fica de fora da carga, de propósito: os "Valores" que o próprio dono riscou na página de
Planejamento ("Paciência, tradição, autenticidade, qualidade sem compromissos"); e o que o
Conselho marca como proposta ainda não promovida entra no rascunho **como proposta**, sinalizada:
a cláusula da despensa natural, hoje Comida de verdade ("proposta: incremento para v0.6"), a Regra
do para-levar ("candidata a nota de escopo") e o "Filtro dos 80", hoje Prazer de fazer aos 80
("Isto ainda me dará prazer de fazer aos 70 a 80 anos?", que já
aparece usado dentro do Filtro 4 em vereditos de julho, mas cuja promoção a filtro formal o
próprio Kissaten deixou "a avaliar"). Na aprovação cláusula a cláusula, o dono diz se cada uma
entra.

#### 4.4.2 O objeto da decisão é a necessidade, não o item

É o mecanismo central do Conselho, e ele mesmo o generaliza para iniciativas: "que necessidade
fica órfã? Se nenhuma, não deveria existir". Por isso a Constituição da casa ganha o **Mapa de
Necessidades** como dado, e a diretriz passa a citar a necessidade que serve.

**`HouseNeed`** (uma linha do mapa):

| Campo | Para quê |
|---|---|
| `ref`, `who_when` | A pessoa e o momento, nomeáveis ("quem almoça rápido em dia de semana, 11h a 14h"; "a criança no sábado à tarde"). Necessidade sem pessoa e momento não entra. |
| `roles` | Pelo menos um dos três papéis: `identity` (é quem somos), `funnel` (topo de funil: traz quem ainda não quer a âncora), `economic` (motor econômico: paga as contas). Os papéis justificam a necessidade, não o item; **papéis diferentes não criam necessidades diferentes** (refinamento de 24/07). |
| `responses` | As respostas da casa: coleções e SKUs do offerman. Uma resposta por necessidade: duas é redundância, nenhuma é lacuna. |
| `status` | `draft` \| `active` \| `retired`. |

A **diretriz** liga-se ao mapa por `Guideline.needs` (seção 4.1), obrigatório para ativar, como
`clauses`. O **Teste da Ausência** vale para ela: "se esta diretriz sumir amanhã, que necessidade
fica órfã?". Se nenhuma, ela não ativa. A tela de revisão mostra, lado a lado, as necessidades
sem diretriz (lacuna) e as necessidades com duas diretrizes que puxam para lados opostos
(redundância ou conflito).

O mapa ainda não está nomeado: é o segundo item do backlog do próprio Conselho ("Nomear o mapa
de necessidades da casa: lista explícita, pessoa + momento por necessidade"). Pela decisão 8, a
engenharia monta o rascunho a partir do Cardápio 2027 e das jurisprudências, e o dono aprova.
Para as quatro diretrizes de 2027, a proposta de partida é:

| Diretriz | Necessidade que serve (aprovada em 02/12/2026) | Papéis |
|---|---|---|
| Almoço rápido | quem almoça rápido em dia de semana, 11h a 14h | `economic`, `funnel` |
| Folhado infinito | quem vem à tarde pelo folhado e não pode encontrar a vitrine vazia | `identity`, `economic` |
| Sal da terra | quem quer um salgado em qualquer hora do expediente | `economic` |
| Tesouro esquecido | quem compraria o pão de ontem, com desconto, longe do balcão (a rota) | `economic` |

#### 4.4.3 Estrutura invariante, calibração declarada antes

A **estrutura** (o mapa, os filtros, a forma da diretriz) não se negocia. O que se modula é a
**calibração**: o corte, a lógica entre critérios, a severidade conforme o momento. A trava
inegociável do Conselho entra inteira: **a calibração se declara antes de extrair o resultado e
fica registrada junto com a decisão; ajustar o corte depois de ver quem morre é fabricar o
resultado.**

No sistema, isso vira três regras de construção:

1. A diretriz grava, ao ativar, a **calibração** (`Guideline.calibration`): a linha de base, a meta,
   a janela e, na meta de melhorar, a **métrica de corte** dos passos curtos ("+5 almoços por dia
   até 31/01/2027, ou a diretriz se encerra como `missed`"). Ativa, ela não se edita; muda por
   versão nova, com o motivo (seção 4.1).
2. A rodada da Anaïs grava, **antes** de montar o quadro, as réguas que vai usar (o que conta como
   "mudou", os recortes, as janelas), na própria rodada (`StrategyRound`, §9). A conferência recusa uma
   rodada cujas réguas não estavam gravadas antes do quadro.
3. O veredito grava a calibração usada (`HouseVerdict.calibration`, seção 4.4.6), no formato do
   Conselho: escopo, papel mínimo, lógica (E ou OU), corte, desempate.

#### 4.4.4 Os filtros, em ordem estrita

O Título II traz os filtros como cláusulas `decision_criterion`, uma por filtro, com `order` (no
rascunho, M-05.1 a M-05.6), na forma que o dono aprovou em 02/12 (decisões 14, 15 e 16; rascunho
M-05 e M-06): **seis filtros**.
(1) aderência ao Princípio, como gradiente, julgada pela execução e nunca pelo rótulo ("isso ainda
faz sentido em 2040?"); (2) gargalo correto; (3) fazer ou comprar ("o mercado falha ou eu só
quero fazer?"); (4) operação humana, com a equipe real e o **Prazer de fazer aos 80**
(sustentável por décadas: prazer e peso para o mestre); (5) disciplina financeira, com os
limiares de dívida e de serviço da dívida (os números moram na carga, no banco, só do dono) e o
crescer por densidade, não por metragem; (6) ponto único de
falha e conformidade. O antigo sétimo filtro deixou de ser filtro: no filtro 5, a ideia passa se
**se paga**, ou se é **investimento de marca a fundo perdido**, declarado assim e com limite de
dinheiro e de horas. Passou do limite, volta ao dono.

**Reprovou em um, para ali**: nota alta num filtro posterior não compensa a reprovação anterior. E
a ordem completa de uma proposta é: primeiro o **mapa** (que necessidade serve; Teste da
Ausência), depois os filtros, que o Conselho reserva para o que "exige investimento estrutural,
capital ou tempo relevante". Uma diretriz que só reorganiza o que já existe (o aviso "restam 3,
asse 6") passa pelo mapa e pelo Filtro 4; uma que pede máquina, obra ou contratação atravessa os
seis.

O Filtro 5 tem limiares numéricos e ganha `typed_rule` (a conferência determinística o aplica). Os
demais são julgamento: quem os aplica é a análise da Anaïs, e a conferência verifica a **forma**
(respondeu filtro por filtro, na ordem, parou no primeiro que reprovou, citou o número do quadro
que sustenta cada resposta).

**O Investimento de marca a fundo perdido vira campo** (o antigo Filtro 7; nome do dono, 02/12).
Uma diretriz que vale pela marca e não se paga é permitida, mas **declarada assim**
(`Guideline.brand_investment`) e com **limite próprio** (`brand_limit`: horas e dinheiro; o
limite em dinheiro é só do dono, decisão 6). Passou do limite, volta ao dono. "Autoengano é o
inimigo." Precedentes: Identidade Sonora (sem receita orçada) e o corte das bebidas prontas
(declarado assim, porque o ganho, medido, no B.I. do dono, não paga a decisão; a coerência com
Comida de verdade paga). Aprovado pelo dono em 02/12 (decisão 15): não é filtro, é a segunda forma de passar no
filtro financeiro.

**Restrição de capacidade agregada.** O Conselho a acrescentou em 17/07 porque "nada auditava a
carga agregada sobre a equipe": o mapa é aprovado como sistema, e a soma das respostas ativas tem
de caber na equipe real. Vale igual para o conjunto das diretrizes vigentes. Cada medida declara a
carga estimada (`measures[].load_minutes_day`, por área); a tela de ativação mostra a soma por área
contra a capacidade declarada; e a Constituição da casa traz uma cláusula tipada com o limite de
metas de **melhorar** ativas ao mesmo tempo: **1 por área, no máximo 3 na casa**, a calibração
inicial que o dono aprovou em 02/12 ("avaliar depois"), revista na primeira releitura trimestral.
Passar do limite exige encerrar outra ou declarar a exceção. Com Almoço rápido, Salgados de volta
e Tesouro esquecido, a casa fica no limite: uma quarta meta de melhorar pede encerrar uma delas. Os minutos são estimativa até existir a
tabela SKU × minutos de mão de obra (pendência do próprio Conselho); a tela diz "estimado". A
válvula preferencial do Conselho vale aqui também: **rotação em vaga fixa** multiplica variedade
sem multiplicar carga.

A proposta de estimativa sem apontamentos, para retomar a pendência de carga por área, está em [BI · Economia operacional, F2 e F3](BI-ECONOMIA-OPERACIONAL.md) (DEV-2026-1802, #6129). A tabela de minutos e a autonomia são hipóteses a validar.

#### 4.4.5 A entrada tem métrica antes; a saída tem rito

- **Passos curtos** (小步快跑, um dos mecanismos importados): a meta de melhorar entra como tiragem
  limitada, com a métrica de corte declarada antes (seção 4.4.3). Cumpriu, vira padrão a manter
  (seção 2); não cumpriu no prazo, encerra como `missed`, sem prorrogação silenciosa.
- **Rito de Saída.** "A elegância é mais testada na morte de um item do que no lançamento." Uma
  diretriz não some: passa por `ending` (anunciada) antes de `ended`. O rito (`Guideline.exit`)
  diz a data, o que acontece com cada medida (o aviso desliga, o cartão sai da Central), quem é
  avisado (a área; e, se a medida tocava o cliente, o que o cliente vê) e, na meta cumprida, a
  diretriz de manter que a sucede. Quem a cumpria ouve o porquê.

#### 4.4.6 A jurisprudência e a Cláusula do Fato Novo

**`HouseVerdict`** (uma linha por decisão do dono sobre uma proposta, de diretriz, de cláusula ou
de qualquer assunto que passe pelo Conselho):

| Campo | Para quê |
|---|---|
| `ref`, `subject`, `decided_on` | O que se decidiu e quando. |
| `outcome` | `approved` \| `approved_with_conditions` \| `rejected` \| `kept` \| `parked` (estacionado, não reprovado). |
| `dominant_reason` | A razão dominante, em uma frase (o filtro que decidiu, ou a necessidade). |
| `calibration` | A calibração usada, declarada antes (seção 4.4.3). |
| `conditions`, `falsifiable_by` | As condições, e o que derrubaria o veredito, que é também o fato novo que o reverteria ("sell-through abaixo de 80% em 3 semanas"). Um campo só para as duas perguntas do Conselho (rascunho M-11). |
| `cites` | As cláusulas e os vereditos anteriores que pesaram (precedentes). |
| `revises`, `new_fact` | Se revisa outro veredito: qual, e **o fato novo** que o permite. Vazio só quando o dono revê sem fato novo, e então o histórico mostra "revisto sem fato novo" (decisão 12). |
| `tensions` | JSON: as cláusulas em tensão com o caso, cada uma com a saída escolhida (`version`, `amendment`, `exception`, `adjust`). Vazio na maioria dos vereditos. |
| `exception` | JSON, só na saída `exception`: a **exceção declarada**, com campos próprios: `scope` (o que fica de fora da cláusula), `limit` (até onde) e `review_on` (quando volta ao dono). Não é a M-06: investimento de marca a fundo perdido é a forma de passar no filtro financeiro sem se pagar; exceção é o caso que fica fora de uma cláusula. |
| `needs`, `guideline`, `clause` | A que necessidade, diretriz ou cláusula o veredito se refere. |

Append-only, como o `BIScenarioReport`. A diretriz aprovada ou recusada aponta para o seu
veredito; o "porquê" mora num lugar só.

**A Cláusula do Fato Novo** entra no Título II tal como o Conselho a escreveu: "todo veredito é
revisável mediante fato novo sobre execução ou dado, e somente mediante fato novo. Insistência,
pressão ou humor não movem veredito." Ela mata o dogmatismo (Coffee Cola e queijo quente,
condenados pelo rótulo e revertidos pela execução) e a pendulação. No sistema:

1. A Anaïs **não repropõe** o que foi recusado sem um fato novo: a conferência casa a proposta com
   os vereditos `rejected` e `parked` pela necessidade, pelo recorte e pelo indicador, e recusa a
   que não traz `new_fact` (um número do quadro que não existia na data do veredito, ou uma
   mudança de execução).
2. Toda proposta **cita os precedentes** que considerou, marcados como o Mapa de Decisões da
   Reestruturação já faz: ⚖️ já tem veredito; 🆕 é fato novo e pede diligência.
3. Quando o próprio dono quer rever um veredito, o sistema pede o fato novo por escrito e o
   registra, **sem impedir** (decisão 12, 02/12): a revisão sem fato novo passa, e o histórico
   mostra "revisto sem fato novo". A palavra é de quem decide; a memória é do sistema.

**O caminho da tensão** (resposta à pergunta 9 do §0; cláusula M-20 do rascunho). O fato novo
revisa veredito, nunca cláusula. Mas um caso pode atravessar o método inteiro e esbarrar numa
cláusula que os próprios fatos põem em dúvida. Aí ninguém passa por cima da cláusula: o veredito
registra a **tensão** (`tensions`), e o dono escolhe uma de quatro saídas.

1. **Versão nova**, se a cláusula é comum: a Anaïs propõe a redação em rascunho.
2. **Emenda declarada**, se é pétrea: a Anaïs só aponta a tensão.
3. **Exceção declarada**: a cláusula fica intacta, e o veredito escreve a exceção nos campos
   próprios (`exception`: escopo, limite, data de revisão). Não vale como precedente: a
   conferência recusa proposta que a cite para abrir outra.
4. **Ajuste do caso**: muda a execução, ou o item sai pelo Rito.

Toda tensão aberta volta na releitura trimestral até ter saída. O primeiro caso real é a Coffee
Cola (decisão 19): exceção declarada contra a P-12 (escopo: só sob pedido, sem lote programado),
sem mudar a Constituição.

A carga inicial do Título III são os vereditos do Conselho, como já foram decididos (não se
reaprova o que o dono já decidiu): moagem própria, equipamentos próprios, Identidade Sonora,
enxugamento do mix, Coffee Cola, queijo quente, catálogo 40 → 28–30, princípio da equipe real,
seis heróis, equipe 8 em 5x2, linha de forma, casting dos individuais, kouglof, sodas, purin,
sorvete, cereja, Regra do para-levar, corte das bebidas prontas, fila de espera e servidor local.
Dois deles já moram no código do Shopman e mostram o caminho de volta, do veredito ao sistema: a
fila de espera ("generosidade onde é barata, firmeza onde é cara": encomenda cobra antes, fornada
do dia não cobra a vaga) e o servidor local (viável só como "balcão que não para").

#### 4.4.7 Capaz de dizer não

"Toda avaliação deve ser capaz de dizer não; um framework que só aprova não é framework." Isso
vira comportamento da Anaïs (seção 9) e uma medida de saúde do próprio método:

- a Anaïs **tenta derrubar a própria proposta antes de mostrá-la**: cada proposta traz a
  `refutation` (o argumento mais forte contra, o filtro que poderia reprová-la e o que a
  falsificaria). Crítica antes de elogio. "Robustez só se prova adversarialmente";
- uma rodada sem proposta é resultado válido, e "encerrar esta diretriz" é uma proposta tão
  legítima quanto criar outra;
- a seção de revisão mostra quantas propostas a conferência e o dono recusaram. Um método em que
  tudo passa está quebrado, e o número diz isso.
- vale também para as diretrizes que o **dono** escreve (decisão 13, "Sim, claro."): uma vez, ao
  ativar, a Anaïs devolve a refutação e o filtro que poderia reprová-la, dentro do limite de custo.
  Não impede a ativação; fica registrada no veredito.

#### 4.4.8 As referências e o que foi rejeitado

O Título II registra a **linha editorial** do Conselho, "predictive history + game theory, sem
romantismo", e os mecanismos importados de fora, com o seu status: integração vertical seletiva
(BYD: verticalizar só onde o mercado falha), **operação orientada a dados** (Luckin: o mix decidido
por números antes do gosto; é a semente do Kaizen-first, seção 4.5), passos curtos (小步快跑) e guanxi
(dois ou três fornecedores-âncora). E o **rejeitado explicitamente**, hoje dentro da M-16
reescrita, "Crescer para durar" (pétrea depois que o dono aprovar a redação): a casa precisa crescer
e criar riqueza, e recusa o crescimento que ameaça a durabilidade: dívida para capacidade
especulativa (o Conselho dizia "alavancagem"; "no Brasil-Selic é servidão voluntária"),
escala-ou-morte e guerra de preço deflacionária. A Anaïs nunca propõe diretriz que dependa de um
deles.

#### 4.4.9 A forma da cláusula e a manutenção

**`HouseConstitution`** é a versão inteira (`version`, `status` rascunho, vigente ou substituída,
`decided_at`, `decided_by`, `notes`). Uma só vigente por implantação.

**`HouseClause`** é uma linha:

| Campo | Para quê |
|---|---|
| `ref` | Identificador estável entre versões, a numeração do rascunho (`P-02`, `P-11`, `M-05.4`). Diretriz, veredito, Anaïs e Concierge citam pelo `ref`. |
| `title_part` | `principle` (Título I) \| `method` (Título II). A jurisprudência mora no `HouseVerdict`. |
| `kind` | `value` (valor que direciona) e `major_objective` (objetivo maior, de longo prazo), no Princípio · `decision_criterion` (critério de decisão, como os filtros), no Método. |
| `entrenched` | Pétrea. Muda só por emenda declarada do dono (ato à parte, com motivo escrito); a Anaïs nunca propõe mudá-la e a releitura periódica não a toca. O dono as decidiu em 02/12, nas duas partes: P-00, P-05 a P-09, P-11 e P-12; M-01, M-04, M-10 e M-16 (rascunho, seção 6). |
| `statement` | O enunciado curto, que se entende sem explicação. |
| `rationale` | O porquê, em poucas linhas. |
| `tests`, `failure_modes` | Os testes que a fazem dizer não, e os modos de falha dos dois lados (o simplório e o barroco). |
| `applies_to` | Onde vale: domínios (`catalog`, `production`, `sales`, `service`, `people`, `finance`, `brand`) e, quando estreita, as superfícies do `surfaces/registry.json` e a Concierge. Vazio é a casa inteira. |
| `examples` | Exemplos que são testes, como na v2 §9.1: casos que a cumprem e casos que a violam. |
| `typed_rule` | Opcional: a tradução para uma regra que o código confere (uma precondição, um limite, uma proibição), com o seu teste. Só cláusula com `typed_rule` barra algo automaticamente. |
| `order` | A ordem de leitura e de aplicação (a dos filtros é estrita). |

**Manutenção**, pela regra do próprio Conselho ("versão incrementa quando um filtro muda de
substância, não de redação"):

- **Substância** gera versão nova, aprovada pelo dono: cláusula nova ou retirada, ou mudança de
  `kind`, `title_part`, `applies_to`, `typed_rule` ou `order`. Na **pétrea**, substância só por
  emenda declarada.
- **Redação** (`statement`, `rationale`, `examples`) também passa pelo dono, mas fica no histórico
  da mesma versão, sem incrementá-la.
- **Backlog de refinamento**: as cláusulas em rascunho e as perguntas abertas do método ficam numa
  lista da Constituição, como o §6 do Conselho (que entra na carga inicial: a cadência de revisão
  do mapa, os princípios de precificação, a métrica de densidade, os limiares de retorno por
  categoria).
- **Regra de nomenclatura** para o `ref` e o `statement`: "clareza vence beleza, e beleza só
  desempata"; jargão vale quando é o termo que melhor entrega. A auditoria do Conselho por si
  mesmo (17/07) reprovou "Linhagem" e "Teste da Saudade" por isso; a Anaïs aplica a mesma régua
  às cláusulas que propõe.

**Por que tabulada e não um texto corrido.** Uma tabela com tipo, alcance, teste e exemplo se
cita, se versiona, se confere e se traduz por domínio; um texto corrido só se lê inteiro. É a mesma
razão das regras da casa da Concierge (`house_rules.py`) e do perfil de implantação do framework.
O próprio dono já usa essa forma fora daqui: a *Constituição Sonora* da Identidade Sonora ("define
uma vez, muda raramente") é uma base fixa que cada álbum e cada faixa calibram, e nasceu das
condições de um veredito do Conselho.

#### 4.4.10 Como cada andar usa a Constituição da casa

1. **A Anaïs** lê a versão vigente inteira, mais o mapa e a jurisprudência, como a instrução macro
   do que observar e do que nunca propor, e aplica o método na ordem: necessidade, filtros,
   refutação, precedentes (seção 9).
2. **A diretriz** cita as cláusulas e as necessidades que serve (`clauses`, `needs`). Na revisão, o
   dono vê as diretrizes agrupadas por cláusula e por necessidade: cláusula ou necessidade sem
   diretriz é objetivo esquecido; diretriz sem nenhuma das duas não ativa.
3. **A Concierge** obedece por regra tipada, não por prosa. O framework
   (`packages/conversational-commerce`, só stdlib, K38) não muda, e nada muda de sentido nele: o
   perfil de implantação lê as `lines` por id fixo (`catalog/preconditions.py`, `read_line`), e o
   `house_rules_ref` é o caminho das regras da casa da Nice em código
   (`shopman.storefront.concierge.house_rules.RULES`). Por isso a cláusula com `typed_rule` e
   `applies_to` da Concierge entra **do lado do shop**, como uma regra da casa da Nice em
   `house_rules.py`, com o teste dela e citando o `ref` da cláusula: a regra é código (o próprio
   `house_rules.py` explica por quê: regra de segurança precisa de versão, revisão e teste antes de
   valer), e o conteúdo que ela confere (por exemplo, a lista do que a P-11 proíbe declarar) é dado
   da Constituição. Cláusula sem tradução tipada não vale para a Concierge e aparece como "sem
   efeito na Concierge", nunca como texto enviado ao modelo: a cláusula pétrea 2 ("a língua só nas bordas") e a 7 ("o modelo não redige"; mudou em 29/12/2026, ver a nota no fim deste item) proíbem
   esse atalho. A terceira lei de Apenas ser, sem anunciar que é (P-11) é a candidata natural (uma lista de declarações que a
   Concierge nunca faz sobre a casa). Isso entra depois do turno novo da Concierge,
   não antes. Nota: desde a [ADR-054](../decisions/adr-054-emenda-constituicao-da-concierge.md) a IA
   escreve e é revisada; a razão dada pela cláusula 7 se relê quando este item for retomado.
4. **Outras superfícies** leem a cláusula pelo mesmo `applies_to` quando houver consumidor real
   (seam de leitura só com consumidor, CLAUDE.md §5). Nenhuma nasce antecipada.

**Fonte e espelho (decisão 4).** O sistema é a fonte; o Notion vira espelho. A carga inicial vem
do Notion (o Conselho e as vizinhas acima) e das onze cláusulas pétreas da Concierge
(`docs/research/2026-11-30-concierge-clausulas-petreas.md`, só as que são da casa e não do
framework). A engenharia monta o rascunho; o dono aprova cláusula a cláusula (decisão 8); os
vereditos entram como já foram decididos. Aprovada, a versão vira vigente, e daí em diante quem
muda é o sistema, e o Notion recebe a cópia.

**O espelho, em dois tempos (decisão 10: "2 já, mas podemos planejar 1 ok").** Agora: a cada
versão aprovada, o agente da engenharia reescreve a página da Constituição no Notion pelo
conector, e a página diz a versão e a data de que é cópia. Fase posterior (F6): o próprio sistema
reescreve a página a cada aprovação, com uma chave de integração do Notion no cofre. A chave não
se pede agora; só quando a F6 for aberta.

**Configuração do tenant.** A Constituição da casa, o mapa e a jurisprudência são dado da loja
(Tenant = config + dados + marca, zero código; ADR-042), editados no Admin/Unfold, versionados no
banco. Nenhuma cláusula da Nelson mora em código.

**Horizonte: onboarding.** Num tenant novo, formular a Constituição é o primeiro passo, antes de
qualquer diretriz: o Título I e o Título II se escrevem com o dono; o Título III nasce vazio e
cresce. Fica registrado como horizonte; a tela de onboarding não é desenhada aqui.

### 4.5 Horizonte: os princípios do produto (`DEV-2026-148`)

A Constituição da casa é do tenant. O produto tem a sua: a *Constituição da Suite Shopman*
(`docs/constitution.md`). Em 02/12 o dono declarou os dois princípios que devem ficar no topo
dela:

> "Os grandes diferenciais do nosso sistema estão se consolidando como, primeiramente,
> Omotenashi-first, e agora, como BI-first! Absolutamente TUDO serve a alimentar o sistema para
> melhores tomadas de decisão, tudo! Nada é desperdiçado! ... TEM POTENCIAL ABSOLUTAMENTE REAL DE
> SE TORNAR UM PRODUTO!!! ... Omotenashi-first e BI-first (tem nome melhor?) devem ser princípios
> norteadores do projeto Django Shopman permeando absolutamente TUDO, desde o principio, de ponta
> a ponta, sem falhar em lugar algum."

Este plano é, ele mesmo, um caso dos dois: a diretriz serve a pessoa que está no chão de loja
(omotenashi: o aviso certo na hora certa, sem constranger) e transforma cada venda, cada vitrine
vazia e cada sobra em leitura que alimenta a próxima decisão. A semente do segundo já
estava no Conselho em julho: "operação orientada a dados (Luckin): mix decidido por números antes
do gosto", marcada "em construção".

**O nome: Kaizen-first** (o dono, 02/12, respondendo ao "tem nome melhor?"): "BI é o motor e
alimenta o sistema Kaizen, que no fim das contas, é o real objetivo. Além de casar com a ideia do
Omotenashi". O B.I. não é o fim; é o motor da melhoria contínua, e as diretrizes deste plano são
exatamente isso: a meta de melhorar que, cumprida, vira o padrão a manter (seção 2). Os dois
princípios, então, são **Omotenashi-first** e **Kaizen-first**.

O que fica fora deste plano, e com quem:

- **A emenda dos dois princípios no topo da Constituição da Suite** (um ADR que a declare, pela
  regra da própria `docs/constitution.md`) e a revisão séria do sistema contra eles são da frente
  "Omotenashi-first e Kaizen-first em todo o sistema", issue #3905. Este plano não as duplica e
  não edita o `CLAUDE.md`.

## 5. Os indicadores que já existem no main (conferidos, um a um)

| Peça (arquivo) | O que mede de fato | Serve a | O que falta |
|---|---|---|---|
| `ShelfOutage` (`backstage/models/shelf_outage.py`) | De que hora a que hora um SKU ficou **sem poder ser pedido**, por canal, com o motivo (esgotado ou pausado). Aberto por evento de estoque/reserva (`services/shelf_outages.observe`) e por reconciliação periódica. Fornada planejada com vaga conta como disponível (`_is_offerable`, pela promessa), então ele **não mede vitrine vazia**. | A pergunta "não ter o que oferecer" (`unavailable_hours`); não as diretrizes da vitrine | Nada para elas. A vitrine é o estoque físico, a linha do explorador abaixo. |
| `KDSTicket` (`backstage/models/kds.py`) | `created_at`, `started_at`, `completed_at`, `cancelled_at` por estação. A projection `bi_delivery_timing` já calcula o preparo real (início no KDS até `Order.ready_at`) por SKU e hora. | Almoço rápido (10 min) | "Do pedido à entrega" pede `Order.created_at` até o pronto, recortado pela coleção `almoco` e pela janela. É uma métrica nova sobre dado que existe. |
| `BIAlertRule` + `BIAlertEvent` (`backstage/models/bi_alerts.py`) | Cinco métricas enumeradas, parâmetros explícitos, cooldown obrigatório, dispara `OperatorAlert`. `import_silence` é exatamente o alarme que falta ligar para o Yooga. | Aviso de "diretriz não cumprida ontem" (fase 3) e a F0 | Nada para a F1. Na F3, uma métrica `guideline_missed` (a leitura de ontem falhou), com o mesmo cooldown. |
| `DailySalesFact` (`daily_sales.py`) | Faturamento e vendas por dia, conciliado (o dia nativo vence o histórico). | Contexto e linha de base | Não tem produto nem hora: as metas por coleção leem o explorador, não esta série. |
| `HistoricalSale` + `HistoricalSaleItem` (`historical_sale.py`) | Venda do Yooga com hora, itens, SKU pelo de-para, categoria crua. `modality`/mesa do Yooga não são confiáveis; o modo de consumo é inferido (regra "âncora de bebida"). | Almoço rápido (contagem 11h–14h), Salgados de volta (faturamento de salgados, só do dono) | **Dados só até 20/07/2026** (medido 28/11): a importação parou. O de-para precisa estar curado para as coleções `salgados` e `folhados` (o alarme `curation_pending` mede isso). |
| Explorador (`projections/bi_explore.py`) | Gramática fechada métrica × dimensão: `orders`, `qty_sold`, `revenue`, `unavailable_hours`, `hours_without_stock`, `leftover`, `room_*`, por `hour`, `sku`, `channel`, `weekday`… `hours_without_stock` é o **estoque físico**: do esgotamento ao fim do expediente. | O **vocabulário** do `indicator`; `hours_without_stock` mede a vitrine do Folhado infinito e do Sal da terra | Hoje não aceita **filtro** (coleção, janela de horário, canal), e o `hours_without_stock` lê o expediente da grade de hoje (`selling_hours_for`), não o do `DayContext` daquele dia. O caminho é estender a gramática com filtros e com o expediente do dia, não criar outro motor. |
| Coleções do offerman | `folhados`, `salgados` (taxonomia do Cardápio 2027, no seed). | Recorte de produto | Coleção `almoco` não existe. Conferir no alpha que as coleções reais são as do seed. Folhado salgado está nas duas, de propósito. |
| "Ontem" | Não é um campo: é a linha de **lote** do dia anterior, com desconto, só no balcão (`shop/policies/promise_expiry_margin.py`, `services/cart.py`). | Tesouro esquecido: a linha de base é o que o Ontem já recupera | Uma rota é um canal novo (config, sem código) e depende do parecer fiscal. A métrica `leftover` já existe. |
| `OperatorAlert` | O bus de avisos com reconhecimento, por audiência. O tipo `stock_low` ("Estoque baixo", público Produção) **existe e nada o emite hoje** (conferido). | O aviso "restam 3, asse 6" | O emissor (§6). |
| `AiInvocation`, `AiSpendDay`, `ai_governor` | Toda chamada de IA medida; limite por dia na loja e **por função** (`Shop.ai_limits["purposes"]`); 80% avisa, 100% para. | Trava de custo da Anaïs | Um propósito novo `strategy` em `shopman/shop/ai.py::PURPOSES`, e um **limite mensal** da função (a soma dos `AiSpendDay` do mês): o freio de hoje é só diário (§9). |
| `BIScenarioReport` | "O B.I. propõe, versionado; nunca executa": guarda o que a IA viu (com hash), o que devolveu, quem pediu, com que modelo. | O **molde** da rodada da Anaïs, não a tabela | Um foco novo ali vazaria a estratégia: o `GET` de `/bi/scenarios` lista todo relatório sem filtro de foco (`projections/bi_scenarios.py`), o `POST` aceita qualquer foco com `backstage.view_bi` (`api/bi.py`), e o Admin o mostra a quem tem `view_biscenarioreport`. A Anaïs ganha modelos próprios (§9). |

## 6. Onde a diretriz aparece

1. **B.I., tela "Diretrizes"** (bi-nuxt, por uma projection registrada): a lista das ativas com a
   leitura de hoje e da semana, a árvore do desdobramento, o histórico de versões e a fila de
   **revisão** (manter, ajustar como nova versão, encerrar). As propostas da Anaïs ficam numa
   área só do dono.
2. **Central** (hub-nuxt): um cartão por diretriz ativa visível ao público da tela, com o estado
   do dia ("Folhado: 0 min de vitrine vazia até agora"; "Almoço: mediana 8 min, 22 pedidos").
   A área vê as metas em minutos e unidades; **meta em dinheiro é só do dono, em toda tela, sem
   exceção** (decisão 6: "segurança absoluta sobre valores"). A projection nem monta o cartão em
   dinheiro para quem não é o dono, e há teste de que o gerente não o recebe.
3. **Aviso no momento certo** pelo bus do `OperatorAlert`, sem canal novo. O nudge da diretriz de
   reposição pendura no mesmo observador que já abre o `ShelfOutage` (evento de estoque): item da
   coleção, dentro da janela, com estoque físico ≤ `at_most`, emite `stock_low` para a Produção:
   "Restam 3 Folhados de frango. Asse 6." Um aviso aberto por SKU; depois do horário de corte, nada.
   Conferir a copy pelo omotenashi antes do PR. O alarme `guideline_missed` de diretriz em
   dinheiro **não passa pelo bus**: as audiências do `OperatorAlert` são Produção, Pedidos,
   Financeiro e Operação, e nenhuma é só do dono. Ele chega ao dono pela tela "Diretrizes" e pelo
   Web Push do B.I. (categoria `report`, que leva só o título).
4. **Admin/Unfold**: cadastro e edição (é backstage novo, nasce no Admin, regra 8).

## 7. Limite honesto: o que funciona em cada momento

O balcão ainda vende pelo Yooga. Enquanto for assim, o estoque do Shopman não baixa na venda de
balcão, então o estoque físico, o `ShelfOutage` e o KDS **não descrevem a vitrine nem o tempo do
balcão**.

| Diretriz | Hoje (balcão no Yooga) | Com o balcão no Shopman |
|---|---|---|
| Almoço rápido: almoços por dia | Mede, **se a importação do Yooga voltar** (hoje parada desde 20/07) | Mede ao vivo |
| Almoço rápido: 10 min | Leitura manual (amostra) ou "sem medição" | KDS, ao vivo |
| Folhado infinito | "Sem medição" (aviso "restam 3" não funciona: o estoque não baixa) | Estoque físico (`hours_without_stock`) + aviso à Produção |
| Sal da terra: opções por hora | "Sem medição" | Estoque físico |
| Salgados de volta (dinheiro, só do dono) | Mede, se a importação voltar e o de-para estiver curado | Mede ao vivo |
| Tesouro esquecido | Espera o contador e o canal da rota | `leftover` + canal da rota |

A tela diz "sem medição" e o porquê. Um zero nessas linhas seria mentira.

## 8. Meta por colaborador

O dono decidiu que pode existir e que não precisa constranger. O desenho segue três travas, que
vêm das fontes do §2 e da jurisprudência trabalhista (o TST e os TRTs não condenam a meta em si;
condenam a exposição: ranking com nomes, comparação pública, cobrança vexatória):

1. **Nada de ranking nem placar público.** A meta da pessoa aparece para ela, para quem tem
   **`backstage.view_team_guidelines`** (o grupo Gerente) e para o dono (decisão 5: "gerente da
   loja vê do pessoal da loja, apenas"). Hoje a `Shop` é singleton e cada implantação é uma loja,
   então o gerente vê a equipe da implantação dele. **Mais de uma loja por implantação pediria a
   loja na diretriz e a relação entre usuário e loja, que não existem**; este plano não promete
   isso. Nenhuma tela lista pessoas por desempenho nem compara uma com outra (a mesma família de
   regra do caixa às cegas e do "Gerente vê o valor de um registro, nunca o agregado"): o gerente
   escolhe a pessoa numa lista de nomes em ordem alfabética, sem resultado ao lado, e abre a meta
   dela. Meta individual em dinheiro continua só do dono.
2. **Só o que a pessoa controla** (métrica de entrada, Deming e North Star): "repor o folhado
   quando o aviso chega" sim; "vender mais" não.
3. **Desdobrada de uma diretriz de área**, com medida própria e combinada com a pessoa (o catchball).
4. **A Anaïs não vê pessoa.** O quadro dela exclui toda diretriz `person`, e as leituras de área
   entram sem nome. Nenhum dado pessoal de colaborador vai ao modelo, a mesma regra do
   `BIScenarioReport` ("nunca dado pessoal").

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

**Persona, e nada de tipo em código agora.** A persona (nome, tom, apresentação) é dado do
tenant. Não há no Shopman um registro de tipos de agente, e a parte financeira não tem código;
então o que entra agora é só o que tem consumidor: o propósito de IA `strategy` e a permissão
`backstage.use_strategy_tools`. O tipo (com o nome em inglês dele), o grupo do BPO e as
permissões financeiras nascem quando o financeiro tiver código, com a mesma regra: cada
ferramenta declara a sua permissão, e a conversa de um usuário só monta contexto com o que as
ferramentas dele devolvem.

**Só o dono, de verdade.** Todas as rotas e listagens de estratégia exigem
`backstage.use_strategy_tools`. O `has_perm` do Django devolve tudo ao superusuário, e o Shopman
tem superusuário de suporte (`api/operations.py`); o `can_view_bi` tem esse atalho
(`backstage/permissions.py`). A estratégia não o herda: confere a permissão **atribuída** ao
usuário ou a um grupo dele, sem o atalho. Testes: superusuário sem a permissão recebe 403; o
Gerente recebe 403; o dono recebe 200.

**Também propõe cláusula** (decisão 9). Quando o quadro mostra algo que nenhuma cláusula cobre
(uma diretriz necessária sem cláusula a que servir, ou duas cláusulas que se contradizem na
prática), a Anaïs propõe a cláusula nova ou o ajuste em rascunho, com o precedente que a motivou.
Cláusula pétrea ela não propõe mudar: aponta a tensão, e só o dono emenda.
Só o dono aprova, e a aprovação gera a versão seguinte da Constituição da casa. A cláusula que ela
propõe passa pela regra de nomenclatura do Conselho (clareza vence beleza) e diz se é substância
ou redação (seção 4.4.9).

**O que vem de setembro, e o que vale hoje.** Precedência do dono: "o que for útil das conversas
antigas de setembro, aproveitamos. Mas, em geral, as decisões de hoje devem se sobrepor." As
fontes de setembro são a página "Agentes IA: Nice, Pierre, Étienne & Anaïs" (Notion, versão de
11/03/2026, conferida) e as decisões de 14/09 relatadas pela coordenação (não estão no
repositório; não as conferi).

| De setembro | Destino | Por quê |
|---|---|---|
| Persona é dado do tenant; tipo é código em inglês | **aproveitado** na regra | O tipo em código espera o financeiro (acima). |
| Sem níveis de acesso extras; cada ferramenta declara a permissão Django | **aproveitado** | É a regra da tabela acima. |
| O grupo do BPO Financeiro fala com a Anaïs | **adiado** | O grupo não existe no código; nasce com o financeiro, limitado a ele. O dono pôs a estratégia só para ele. |
| Nice e Pierre não acessam a Anaïs | **aproveitado** | Não conflita; nenhum agente de operador chama ferramenta de estratégia. |
| Funções financeiras (compromissos vindos de compras, gastos recorrentes, saúde financeira, relatórios) | **aproveitado como a parte "finanças"** do papel, fora deste plano | São do financeiro; este plano cuida da parte estratégica. |
| O público de setembro (duas pessoas) | **substituído** | Hoje é só o dono. |
| "A única que lê o Notion" e "propõe a v0.6 do Conselho" no Notion | **substituído** | O sistema é a fonte e o Notion é espelho (decisão 4); ela lê a Constituição da casa no sistema e propõe cláusula em rascunho no sistema (decisão 9). |
| "Acesso: tudo", inclusive o Notion inteiro | **substituído** | Ela lê só a camada de leitura do B.I., a Constituição da casa e as diretrizes (abaixo). |
| Agentes como orquestração entre os apps ("o agente pensa" no lugar do código) | **fora** | Contraria a v2 (decisão no núcleo tipado; efeito por comando autorizado) e o ADR-001; a Anaïs propõe, quem decide é o dono e quem executa é o sistema. |

**O embasamento do dono.** Na conversa com o dono, e só nela, a Anaïs usa também *O Almanaque de
Naval Ravikant* (julgamento, conhecimento específico, alavancagem de código e de conteúdo, jogos
longos com gente de longo prazo), que o dono pediu "mais para mim mesmo, pra Anais me ajudar".
Nunca vira regra para a equipe nem aparece numa diretriz (rascunho v1, M-17).

**O que ela lê.** A Constituição da casa vigente (seção 4.4), que é a instrução macro do que
observar, com o mapa de necessidades e a jurisprudência; a camada de leitura do B.I. (agregados com unidade, nunca `Order` nem nome de cliente); as
diretrizes e o histórico das revisões, **sem nenhuma diretriz de pessoa** (§8). Tudo de dentro do sistema (decisão 4: o sistema é a fonte,
o Notion é espelho).

**Como trabalha: a IA analisa e propõe; o B.I. faz a conta** (correção do dono, 02/12: "IA não
seria para apenas para redigir... seria sobretudo para analisar").

0. **A calibração, antes (determinístico).** A rodada grava as réguas que vai usar (o que conta
   como "mudou", os recortes, as janelas) antes de montar o quadro. É a trava do Conselho:
   calibrar depois de ver o resultado é fabricar o resultado (seção 4.4.3).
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
   E aplica o **método da Constituição da casa, na ordem**, dentro do mesmo contrato: (a) a
   **necessidade** que a proposta serve, do mapa, com o Teste da Ausência; (b) os **filtros em
   ordem**, parando no primeiro que reprova, quando a proposta pede investimento ou tempo
   relevante; (c) a **refutação**: o argumento mais forte contra a própria proposta e o que a
   falsificaria, escrito antes do argumento a favor (crítica antes de elogio); (d) os
   **precedentes** considerados, marcados ⚖️ (já tem veredito) ou 🆕 (fato novo); (e) a declaração de
   **investimento de marca a fundo perdido**, com limite, quando a proposta vale pela marca e não
   se paga; (f) a carga estimada de cada
   medida. Zero proposta é resposta válida.
3. **A conferência (determinística).** Toda proposta passa por estes portões antes de chegar ao
   dono, no espírito da "resposta com prova" da v2 §4.6: (a) todo número citado aponta para um id
   do quadro e bate com ele; (b) o indicador e a unidade existem no vocabulário fechado; (c)
   nenhuma cláusula com `typed_rule` é violada (inclusive as pétreas do rejeitado
   explicitamente: alavancagem, escala-ou-morte, guerra de preço); (d) a proposta cita uma
   necessidade do mapa e traz a refutação; (e) os filtros foram respondidos na ordem e pararam no
   primeiro que reprovou; (f) **Cláusula do Fato Novo**: proposta que casa com um veredito
   `rejected` ou `parked` (mesma necessidade, recorte e indicador) só passa com `new_fact`; (g) a
   soma da carga das diretrizes ativas mais a proposta cabe no limite por área, ou a proposta diz
   qual diretriz sai. Reprovada, a proposta é guardada
   na rodada com o motivo e não aparece como sugestão. Resposta fora do contrato vira rodada
   `failed`, nunca uma diretriz inventada (o padrão do `BIScenarioReport`).
4. **Jev ou LLM, conforme o papel.** O arranjo da v1 é "só LLM" para analisar e propor, com a
   conferência determinística depois. O Jev entra onde a decisão é tipada e mensurável, e o
   primeiro candidato é conferir a proposta contra as cláusulas que **não** têm `typed_rule` ("esta
   proposta contraria C-X?", com probabilidade e confiança), no lugar de mandar a pergunta a um
   segundo LLM. Entra quando um placar provar que acerta e custa menos. Escalar para um modelo mais
   capaz só por pergunta do dono que peça, com limite próprio.

**Trava de custo (o piloto gastou cerca de US$ 1.180 em loop entre 28/10 e 11/11).** Quatro
travas, todas obrigatórias:

- propósito próprio `strategy` com **limite mensal de US$ 5** (decisão 3; valor estimado, a medir
  na primeira rodada). O freio de hoje (`ai_governor`) é **só diário**, por loja e por função, e um
  limite diário de 5/30 recusaria a própria rodada. A F2b soma os `AiSpendDay` do mês da função
  `strategy` (no `shopman/shop`, onde o freio mora), para ao chegar no limite do mês e avisa a 80%;
- **uma rodada por semana**, guardada no banco (se já existe rodada **concluída** da semana, não
  roda), mais as perguntas que o dono fizer, cada uma com limite por pergunta. Rodada que o freio
  recusa (o limite do dia da loja, que a Concierge também gasta, ou o do mês) **não conta**: tenta
  de novo no dia seguinte, e o B.I. diz "rodada adiada pelo limite";
- uma chamada de análise por rodada (o quadro inteiro de uma vez), no máximo três propostas por
  rodada, **sem novo envio automático** quando falha;
- a mesma evidência (mesmo hash) não paga duas vezes.

O gasto aparece na seção IA do B.I. (`DEV-2026-067`) como uma linha "Anaïs: estratégia". O custo por
rodada é **estimado pela tabela de preços, não medido**; a primeira rodada mede.

**O primeiro teste da Anaïs (é o critério de aceite).** Rodar com o B.I. cortado em
30/11/2026, com o Yooga importado até lá. Ela tem de achar, sozinha, os dois sinais da análise
manual de 02/12 (a queda do faturamento de salgados em ago–nov contra 2025 e a queda do salão das
12h em fev–jun, os dois medidos, no B.I. do dono), com esses números na evidência, **e citar as
cláusulas certas**, dentro do limite. Como Sal da terra e Almoço rápido já estarão cadastradas na
F1, a regra de redundância recusaria propô-las de novo: o critério é achar os dois sinais, citar
as cláusulas e ligá-los às diretrizes que já os atacam, não repropô-las. Se os dois sinais não
estão no quadro, o quadro está errado; se estão e a análise não os vê, troca-se a instrução ou o
modelo, com o mesmo limite, e a comparação fica registrada.

### 9.1 O canal: como o dono conversa com a Anaïs (decisão 21, `DEV-2026-152`)

**Ao planejar a rodada e a pergunta do dono**, incluir o [diário semanal da operação](BI-ECONOMIA-OPERACIONAL.md#diário-semanal-com-a-anaïs)
(DEV-2026-1809, [#6129](https://github.com/nelsonboulangerie/django-shopman/issues/6129)).
Proposta de conversa privada e opcional pelo mesmo canal. O dono pode acrescentar o que os dados
não mostram, conferir inferências e retomar um teste na semana seguinte. Preservar a distinção
entre fato medido, relato, hipótese e resultado. O silêncio da rodada automática não impede um relato do dono.

O dono: "precisamos definir o padrão de interação com Anaïs... Chat? CLI inicialmente ou o que?
Claro que ela em si deve ser agnóstica."

**O núcleo é agnóstico; o canal é só a porta.** É o mesmo desenho da Nice. A Anaïs é um serviço
do backstage com duas entradas:

- **a rodada da semana**, que roda sozinha;
- **a pergunta do dono**, que recebe o texto e devolve a resposta conferida.

Nenhuma das duas sabe por onde a conversa chegou. **A costura é a API do backstage**: um endpoint
para perguntar, um para ler a rodada e um para listar as trocas, todos com
`backstage.use_strategy_tools`, ou seja, só o dono. Perguntar é **assíncrono**: o endpoint grava a
troca e devolve o id na hora; a análise roda em segundo plano por `Directive` (ADR-003), e a porta
lê a resposta pelo id. Nenhuma requisição espera o modelo. Rodadas e trocas moram em modelos
próprios (`StrategyRound`, `StrategyExchange`), no molde append-only do `BIScenarioReport` (o que
a IA viu, com hash; o que devolveu; o modelo; o custo), e fora dele (§5). Toda porta é cliente desse endpoint, então
nenhuma precisa de interface de canal (`Protocol`): a regra da casa (ADR-001) só abriria essa
costura com duas implementações reais por trás, e aqui as portas ficam na frente.

**A decisão do dono (21, 02/12/2026):** "ótimo. Podemos começar tranquilamente como CLI até
arredondar tudo." A primeira porta é uma **CLI no Mac dele**, enquanto o desenho amadurece; o
**chat no app do B.I.** vem depois, como a porta definitiva.

**O que já existe no main (conferido):**

| Peça | Onde | Serve para |
|---|---|---|
| Web Push com assinatura por pessoa e por app, inclusive o B.I. | `shopman/shop/models/push_subscription.py` (`PushSurface.BI`, categoria `report`); entrega por `Directive` em `shopman/shop/handlers/notification_push.py`; convite e permissão no `operator-kit` (`useWebPush`, `OperatorPushInvite`) | Avisar no celular que a rodada da semana saiu, já na fase da CLI. A categoria `report` já é tratada como sensível: a notificação leva só o título, sem o corpo. |
| Credencial revogável no Admin, para o que não é navegador | a do agente do balcão (`PrintAgentCredential`, backstage, `tools/pos-counter-agent`) | O molde da credencial da CLI: **modelo próprio do backstage** (hash, usuário, expiração, último uso, revogação). Não o `TrustedDevice` do Doorman: ele não tem sujeito de operador e não dá permissão nenhuma, e usá-lo pediria mudar o Core. A API do backstage hoje só aceita sessão de navegador (`SessionAuthentication` em `config/settings.py`). |
| O app do B.I., instalável no celular (PWA do `operator-kit`), com o login do dono | `surfaces/bi-nuxt` (já tem a página de rodadas, `scenarios.vue`, sobre o `BIScenarioReport`) | Morada do chat, na fase seguinte. |
| `Conversation`, `ConversationBinding`, `ConversationMessage` | `shopman/shop/models/concierge.py` | São da Concierge e têm a forma da venda: telefone, cliente, sacola, orçamento, passagem para atendimento humano. **O padrão serve** (a conversa lógica separada do endereço de transporte); **a tabela não**: nada disso faz sentido numa conversa do dono com a conselheira. |

Não há servidor MCP nem CLI de IA no Shopman hoje.

**As portas.** O custo de IA é o mesmo em todas: o limite de US$ 5 por mês da decisão 3, porque a
análise roda sempre no servidor. O que muda é o custo de construir e o risco.

| Porta | O dono usa como | Custo de construir (estimado) | Risco |
|---|---|---|---|
| **1. CLI no Mac do dono** (decidida, primeira) | No terminal do Mac: pergunta, lê a rodada da semana, vê o histórico. O aviso da rodada pode chegar pelo Web Push do celular | Baixo a médio: o endpoint (que o chat também usa), a credencial pessoal (modelo próprio do backstage, revogável no Admin, guardada no Porta-Chaves do Mac, com último uso para auditoria), aceita **só** nas views de estratégia, e um cliente pequeno em `tools/`, onde moram os outros agentes locais. Testes: 401 dessa credencial em qualquer outra rota; 403 de qualquer outra credencial na estratégia | Baixo: a análise, o freio de custo e a conferência ficam no servidor; o Mac só guarda a credencial, que se revoga se ele se perder |
| **2. Chat no app do B.I.** (a porta definitiva, depois) | No celular, com o login dele: a rodada chega por notificação; ele abre, lê e pergunta ali | Médio: uma página no `bi-nuxt` sobre o mesmo endpoint, com sessão de navegador; testes de permissão | Baixo, pelo mesmo motivo |
| `manage.py` no servidor | Não usa: só roda onde há terminal com acesso ao banco de produção | Baixo: horas | Serve só como **bancada de teste** da engenharia (o primeiro teste da Anaïs, critério de aceite do §9) |
| Servidor MCP (de dentro dos apps do Claude) | No app do Claude, como uma conversa comum | Alto: um servidor MCP remoto exposto pelo Shopman, autenticação OAuth, auditoria de cada chamada | Alto: a análise passa a acontecer no modelo do app do Claude, fora do contrato e da conferência da Anaïs; o gasto sai da conta do dono no Claude, e o freio do Shopman não o vê; e o dado de estratégia ganha uma porta pública nova. Fica fora, salvo pedido dele |

## 10. Fases

| Fase | Entrega | Valor | Depende de |
|---|---|---|---|
| **F0** | Importação do Yooga de volta (o B.I. está sem venda desde 20/07) e o alarme `import_silence` ligado para ela; de-para curado nas coleções `salgados` e `folhados`. Hoje o Yooga entra por planilha exportada à mão e carregada por `ingest_yooga --file`: quem exporta é o **agente da engenharia, toda segunda, junto com o bom-dia** (o dono, 02/12), e o `import_silence` cobra o atraso. | Sem isto nenhuma diretriz tem número hoje. | Nada de código novo de diretriz. |
| **F1** (o menor passo que entrega valor) | `Guideline` + `GuidelineDay` + Admin; as quatro diretrizes cadastradas como dado, com linha de base; leitura diária do que já dá para medir (almoços por dia pelo Yooga, e o faturamento de salgados para o dono; o resto declara "sem medição"); filtros de coleção e janela no explorador; tela "Diretrizes" no B.I., só do dono. | O dono vê, todo dia, se as diretrizes andam. | F0. |
| **F2a** | A Constituição da casa com o método do Conselho: `HouseConstitution` + `HouseClause` (Títulos I e II) + `HouseNeed` (o mapa) + `HouseVerdict` (a jurisprudência) + Admin; carga inicial do Notion (Conselho e vizinhas) e das cláusulas pétreas da casa, em rascunho; o dono aprova cláusula a cláusula e o mapa; os vereditos entram como já decididos; `Guideline.clauses` e `Guideline.needs` passam a ser exigidas para ativar; calibração congelada, Rito de Saída e limite de capacidade por área valendo; espelho no Notion atualizado pelo agente, pelo conector. | A Anaïs ganha a instrução macro e o método; as quatro diretrizes passam a dizer a que necessidade e a que cláusula servem. | F1. |
| **F2b** | A Anaïs, parte estratégica: propósito `strategy` com limite mensal, ferramentas com `backstage.use_strategy_tools` sem o atalho do superusuário (testes de 403 para o superusuário sem a permissão e para o Gerente), calibração gravada antes, quadro determinístico sem pessoa, análise e proposta por LLM com o método na ordem (necessidade, filtros, refutação, precedentes), conferência determinística com o Fato Novo, `StrategyRound` e `StrategyExchange` próprios, propostas como rascunho só para o dono. A primeira porta: o endpoint do backstage e a CLI no Mac do dono, com credencial pessoal revogável (§9.1). Aceite = o teste do §9. | O B.I. começa a analisar e propor. | F2a. |
| **F2c** | A porta definitiva: o chat da Anaïs no app do B.I., numa tela só do dono, sobre o mesmo endpoint da CLI; a rodada da semana abre ali pela notificação. A CLI continua valendo. | O dono conversa com ela no celular. | F2b, e o dono dizer que o desenho "arredondou". |
| **F3** | Com o balcão no Shopman: cartão na Central, aviso "restam 3, asse 6", leitura pelo estoque físico e pelo KDS, alarme `guideline_missed` (o de dinheiro, só ao dono, §6). | A diretriz vira gesto no chão de loja. | Balcão no Shopman. |
| **F4** | Desdobramento com catchball: a área propõe a filha em rascunho, o dono ativa; meta individual com as travas do §8. | Macro e micro. | F1. |
| **F5** | A Concierge obedece à Constituição: cada cláusula com `typed_rule` e `applies_to` da Concierge vira regra da casa da Nice em `house_rules.py`, com teste, lendo o conteúdo da cláusula; o framework e o `house_rules_ref` não mudam (§4.4.10). | A mesma lei da casa no atendimento. | F2a; reconstrução da Concierge. |
| **F6** | Espelho automático: o sistema reescreve a página da Constituição no Notion a cada versão aprovada, com chave de integração no cofre. | O espelho deixa de depender do agente. | F2a; a chave, pedida só quando a F6 abrir. |
| Horizonte | Onboarding de tenant novo começando pela Constituição. | | Não desenhado. |

Tesouro esquecido entra na F1 como rascunho e só vira ativa depois do parecer do contador.

**Quem dispara o quê.** A leitura diária das diretrizes é uma tarefa do `maintenance_worker`,
logo depois do `stamp_business_days` (que carimba o dia), no laço que já roda as tarefas diárias;
fechar a leitura (`final_at`) é a mesma tarefa. A rodada semanal da Anaïs é outra tarefa desse
laço, com a guarda "já existe rodada concluída da semana". A pergunta do dono vira `Directive`. O
espelho no Notion, até a F6, é do agente da engenharia, a cada versão aprovada.

**Como se desfaz uma fase.** Toda fase é aditiva: modelos novos, dados e tarefas. Desfazer é
desligar a tarefa e voltar as diretrizes a rascunho, sem apagar leitura nem veredito; as migrações
têm volta. Nenhuma fase muda tabela que já existe.

## 11. Decisões do dono

### 11.1 Respondidas em 02/12/2026

| # | Pergunta | Resposta (palavras dele) | Onde aplicada |
|---|---|---|---|
| 1 | Vocabulário | "1 sim": Diretriz (meta + medidas), manter ou melhorar, desdobramento | §3 |
| 2 | Primeiro passo | "1 já": F0 + F1 agora | §10 |
| 3 | Ritmo da Anaïs (então "Consultor") | "1": uma rodada por semana sozinho + as perguntas dele, limite de US$ 5 por mês (estimado) | §9 |
| 4 | Estratégia que a Anaïs lê | "1 (Notion é espelho, ok! Pode usar de base agora se for util, porque tem mais informações inicialmente, mas no fluxo ideal será o espelho do sistema)" | §4.4, §9 |
| 5 | Quem vê a meta individual | "2 (gerente da loja vê do pessoal da loja, apenas)" | §8 |
| 6 | Quem vê as diretrizes de área | "1 (segurança absoluta sobre valores)" | §4.1, §6 |
| 7 | Nome do andar de cima | "por falta de um melhor, Constituição diz o que é" | §3, §4.4 |
| 8 | Primeira versão da Constituição | "1, claro!": a engenharia monta o rascunho a partir do Conselho e das cláusulas pétreas; ele aprova cláusula a cláusula ("eu decido, você faz, eu só autorizo") | §4.4 |
| 9 | A Anaïs e a Constituição da casa | "1": propõe cláusula nova ou ajuste em rascunho; só o dono aprova | §9 |
| 10 | Espelho no Notion | "2 já, mas podemos planejar 1 ok": agora o agente atualiza pelo conector; o automático fica para a F6, sem pedir a chave agora | §4.4, §10 |
| 11 | O Consultor e a Anaïs | "Sim, é a Anaïs! Sutilmente, será uma agente Conselheira Estratégica & Financeira, nessa ordem, com exatamente as atribuições e características que determinamos hoje! O que for útil das conversas antigas de setembro, aproveitamos. Mas, em geral, as decisões de hoje devem se sobrepor." | §3, §9 |
| 13 | A Anaïs tenta derrubar as diretrizes do dono? | "Sim, claro.": uma vez, ao ativar, dentro do limite | §4.4.7, §9 |
| Limite | Metas de melhorar ativas ao mesmo tempo | Aceita a recomendação (1 por área, no máximo 3 na casa), "avaliar depois": calibração inicial, revista na primeira releitura trimestral | §4.4.4; rascunho M-07 |
| 14 | A ordem dos filtros (aderência primeiro) | Sim. E a pergunta dele, que virou o caminho da tensão: "Eventualmente teriam casos que correriam o percurso 'todo' ao ponto de eventualmente sugerir reavaliação de uma clausula superior/anterior?" | §4.4.6; rascunho M-05 e M-20 |
| 17 | A precificação vira regra | "blz, vamos ver" | rascunho M-14 |
| 18 | Revisão trimestral com a Anaïs | ok | rascunho M-18 |
| Pétrea | A pétrea como propriedade (`entrenched`), nas duas partes | "fique a vontade! A hora de modelar bem a coisa toda é agora! Sem dó!!!" | §3, §4.4; rascunho §0 |
| 19 | Coffee Cola | "pode continuar em regime de exceção, por demanda, sem alterar nada na constituição. Tudo bem?": a Constituição não muda; exceção declarada, com campos próprios (escopo: só sob pedido; limite; data de revisão), separada da M-06, e a tensão com a P-12 no veredito | rascunho J-25 e M-20 |

| 12 | Rever veredito pelo próprio dono | Opção 1: registra sem impedir; "revisto sem fato novo" fica visível no histórico | §4.4.6; rascunho M-10 |
| 15 | O antigo Filtro 7 deixa de ser filtro | Opção 1: no filtro financeiro, a ideia passa se se paga, ou se é investimento de marca a fundo perdido, declarado assim e com limite; passou do limite, volta ao dono. Os relatórios a mostram à parte | §4.4.4; rascunho M-05 e M-06 |
| 16 | O Filtro dos 80 entra no filtro de operação humana | Sim, com o nome **Prazer de fazer aos 80** e a explicação "sustentável por décadas" ("'Sustentável por décadas' ok. 'Prazer de fazer aos 80 anos' também é bom"). O teste é prazer e peso para o mestre; trabalho todo dia, com ajuda, pode passar ("Cabe a maquina de soft serve... Limpa-la pode precisar de mais ajuda, mas se ainda der prazer de fazer e nao for tão pesado, é algo que poderia passar, sim...") | rascunho M-05; o J-19 deixa de citá-lo como razão |
| 21 | Por onde o dono conversa com a Anaïs | "ótimo. Podemos começar tranquilamente como CLI até arredondar tudo.": primeiro a CLI no Mac dele; o chat no app do B.I. depois, como a porta definitiva | §9.1, §10 (F2b, F2c) |
| Nomes | P-11, P-12 e M-06 | **Apenas ser, sem anunciar que é** (P-11), **Comida de verdade, com prazer** (P-12) e **Investimento de marca a fundo perdido** (M-06) | rascunho P-11, P-12, M-06; §4.4 |
| Tesouro | A base do preço da rota | O preço cheio do balcão (o dono deu o exemplo em reais; a parte de quem faz a rota fica no contrato) | §4.3 |
| Salgados | Quanto e até quando | Recuperar metade da queda até 30/06/2027 | §4.3 |
| Yooga | Quem exporta, e quando | O agente, toda segunda, junto com o bom-dia | §10 (F0) |
| Aprovação | A página de aprovação da Constituição da casa (44 itens) | Aprovadas como estão: P-05 a P-13, M-01 a M-04, M-06, M-09 a M-13, M-15, M-17 a M-20 e as quatro necessidades; P-10 na opção "ambas". Pétreas: P-05 a P-09, P-11, P-12, M-01, M-04, M-10, e a M-16 depois da reescrita. Reescrever: P-01 a P-04, M-05, M-07, M-08, M-14 e M-16, e propor como Omotenashi e Kaizen ficam acima das cláusulas. Jurisprudência confirmada, com J-07 pendente, J-12 em análise e J-14 no Natal de 2027 | rascunho, seção 6 |
| Aprovação, 2ª rodada | As reescritas | P-00 aprovado como pétrea; P-02, P-03, P-04, M-05, M-07 e "semântica importa" na M-12 aprovados; M-16 aprovada e pétrea; P-01 aprovado com uma mudança: "falta declarar onde a robustez encontra a elegância e a simplicidade, que tal? proponha"; M-08 aprovado na versão "nem burocrática, nem seca"; M-14 se chama "O minuto faz o preço, a venda confere"; as interseções do P-01 aprovadas; a linha "Robusto e elegante" virou "graça sob pressão: elegância que só existe quando tudo dá certo é sorte, não elegância" (genérica e elegante em si, como ele pediu) | rascunho P-01, M-08, M-14 e seção 6 |
| Virada | A data do horário novo | "Vamos virar oficialmente dia 15 de dezembro (prazo legal é dia 16)": terça, 15/12/2026, sem condição prévia | §4.3.1 |

E a correção do papel da IA (fala 4 do §0), aplicada no §9: a IA analisa e propõe; o B.I.
calcula. E o pedido do método (fala 6 do §0), aplicado na seção 4.4 inteira e no §9.

### 11.2 Ainda com o dono

1. **O resto da redação reescrita da Constituição da casa** (rascunho, seção 6): as interseções
   do P-01 (proposta nova, pedida por ele), M-07, M-08, o nome da M-14 (três propostas) e a M-16,
   "Crescer para durar", que vira pétrea quando ele a aprovar. A segunda rodada já aprovou o P-00
   (pétreo), P-02, P-03, P-04, M-05 e "semântica importa" na M-12.
2. **J-12 (Ciabatta × Italiano Rústico)**: em análise, com o fato novo dele; a coordenação mede no
   B.I. e leva a ele.

### 11.3 Números

**Aprovados em 02/12/2026** (aplicados na seção 4.3): Almoço rápido +5 por dia até 31/01/2027 e +10
até 31/03/2027, preparo ≤ 10 min em 9 de cada 10; Sal da terra ≥ 3 opções salgadas até
fechamento − 1h, sempre com o Hot Dog Vienna e um folhado, revisão em 4 semanas; Folhado infinito
"restam 3, assa 6" até a última fornada, revisão em 4 semanas; Salgados de volta: recuperar metade da queda até 30/06/2027;
Tesouro esquecido a 50% do preço cheio do balcão, a parte de quem faz a rota no contrato (fora da diretriz), piloto ajustável, depois do
contador. O nome do segundo princípio:
Kaizen-first (seção 4.5).

O limite de metas de melhorar e a data da virada do horário (terça, 15/12/2026, seção 4.3.1) foram
decididos em 02/12 (seção 11.1). O que segue em aberto está na seção 11.2.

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
- Conselho Estratégico, Parâmetros de Decisão (Notion, v0.5 de 24/07/2026, com vereditos até
  10/10/2026; lido inteiro em 02/12/2026: princípio reitor, Mapa de Necessidades, calibração, os
  sete filtros, mecanismos e rejeitados, jurisprudência com a Cláusula do Fato Novo, backlog,
  regra de manutenção, a cláusula da despensa natural); Diretrizes 2027 (Notion, versão 1, 02/12/2026).
- Vizinhas em Planejamento Estratégico (Notion, lidas em 02/12/2026): a própria página (missão,
  sistema de crenças, públicos e descrentes); *Kissaten & a Casa de Chás* (a Bússola, as três
  leis de Apenas ser, sem anunciar que é, a tríade, o filtro candidato "aos 70 a 80 anos"); *Reestruturação, Mapa
  de Decisões* (sequência obrigatória, ⚖️ × 🆕, dados que destravam decisões); *Identidade
  Sonora* (a Constituição Sonora como base fixa calibrada por álbum).
- Internas: [v2 do comércio conversacional](../research/INTELIGENCIA-COMERCIO-CONVERSACIONAL-v2.md)
  (§0, §1.3, §4.1, §4.3, §4.6, §5.8, §9.1) e
  [cláusulas pétreas da Concierge](../research/2026-11-30-concierge-clausulas-petreas.md);
  `packages/conversational-commerce/conversational_commerce/contracts/deployment_profile.py`
  (`ProfileLine`, `house_rules_ref`); `shopman/storefront/concierge/house_rules.py`.
