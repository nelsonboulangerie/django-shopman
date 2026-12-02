# Omotenashi-first e Kaizen-first: as invariantes

**Status:** canônico. Lei: [Constituição §0](../constitution.md#0-princípios-do-produto),
emendada pela [ADR-053](../decisions/adr-053-emenda-omotenashi-first-e-kaizen-first.md).
**Compromisso:** DEV-2026-148 (issue #3905).

> "Não tente aplicar esses dois conceitos como 'roupas' no sistema, como máscaras, como
> capas, como cascas!!!! Eles precisam estar em tudo, em todas as linhas de código."
> (o dono, 02/12/2026)

Um princípio só existe se consegue dizer **não** a uma mudança. Por isso cada princípio aqui
é um punhado de invariantes, e cada invariante tem quatro coisas: o enunciado, a trava que a
confere, o modo de falha que ela impede e um exemplo do próprio repositório. Invariante sem
trava de máquina diz qual é a trava humana e por que a máquina ainda não alcança; essa lista
é dívida declarada, não licença.

As duas perguntas que toda mudança responde, antes de qualquer outra:

1. **Omotenashi:** a pessoa que está ali, naquele momento, entende na hora, sabe o que fazer
   e nunca fica sem saída?
2. **Kaizen:** o que este gesto gerou vira fato que alimenta uma decisão melhor, ou se perde?

O B.I. é o motor; o Kaizen é o objetivo. Fato que ninguém lê não é Kaizen, é arquivo. Leitura
sem fato confiável por baixo não é B.I., é palpite.

---

## Omotenashi-first

> Quem está diante do sistema (cliente, operador, gerente, dono) entende na hora, sem parar
> para pensar, sabe o que fazer a seguir e nunca é pego de surpresa nem deixado sem saída.

### O1. Toda recusa diz o que aconteceu e o que resolve

**Enunciado.** Resposta de erro das APIs fala o dialeto `{detail, field, errors}`
([errors.md](errors.md)): `detail` sempre, em português, dizendo o que não aconteceu. Recusa
de negócio com nome leva `error.code`; quando existe saída, `recovery` diz qual. Texto de
exceção, inglês de framework e código cru nunca chegam a uma pessoa.

**Trava.** `scripts/check_refusal_has_detail.py` (AST): `Response`/`JsonResponse` com status
de erro e corpo literal sem `detail` reprova. O `EXCEPTION_HANDLER`
(`shopman/shop/api_errors.py`) cobre o caminho do serializer. Nos apps Nuxt, o erro chega à
tela por `httpErrorMessage`/`errorDetail` (operator-kit).

**Modo de falha.** O operador vê `{"error": "invalid"}` ou "Request failed with status 400",
não sabe se o gesto aconteceu e repete, ou desiste.

**Exemplo.** `shopman/shop/services/pos_intent.py`: `invalid_customer_tax_id` sai com
`detail`, `focus` e `recovery` ("Corrija o documento ou remova para emitir sem CPF.").

### O2. Todo aviso traz a ação que o resolve, e vive enquanto a causa viver

**Enunciado.** Aviso de tela de cor `warning` ou `error` traz a ação (link ou gesto) que
resolve a causa, ou declara que não há gesto possível e por quê. Aviso que pode ser fechado
volta enquanto a causa durar. Todo tipo de `OperatorAlert` tem dono (`audience`) e caminho de
resolução.

**Trava.** `surfaces/operator-kit/tests/guardrails.alertHasAction.test.ts`: `NuxtAlert`/`UAlert`
de cor `warning`/`error` sem ação reprova, contra a dívida medida (`KNOWN_DEBT`, só encolhe);
onde a saída está fora do aviso (o próprio formulário) ou não existe, o aviso declara logo
acima: `<!-- O2: o próprio formulário -->`. A irmã `guardrails.alertActions.test.ts` cuida da
cor da ação. O WP-OK-O2 leva a regra ao tipo (`OperatorScreenAlert` com `action` ou
`noAction`) e ao backend (todo tipo de `OperatorAlert` com destino em `_ALERT_HOMES`).

**Modo de falha.** "Algo deu errado" sem botão: a pessoa sabe que há problema e não sabe
onde ele se resolve, então ou ignora ou liga para alguém.

**Exemplo.** O `alerts` do `OperatorPageHeader` (topo, cor semântica, X que volta) e
`preorder_unpaid`, cujo aviso oferece "Abrir Pagamento".

### O3. Nenhum fluxo termina em beco sem saída

**Enunciado.** Todo estado vazio, terminal ou de falha de um fluxo mostra o próximo passo
possível: refazer, voltar, avisar quando houver, falar com alguém. "Indisponível" vem com uma
alternativa relevante ou com "Avise-me". Página de erro tem caminho de volta.

**Trava.** Humana nesta onda: o passo "estado mais pobre" de
[omotenashi-copy.md §2](omotenashi-copy.md#2-o-teste-de-uma-frase) na revisão. A de máquina
é do WP-OK-O2: hoje o `OperatorScreenState` aceita `state="error"` sem `@retry` (botão
inerte) e `state="empty"` sem saída; o WP torna a saída obrigatória no kit e põe o guardrail
`screenStateExit`. O `error.vue` do kit já é travado (`errorPage.guardrails.test.ts`).

**Modo de falha.** O cliente chega a "Esgotado" e fecha a aba; a venda perdida nem vira
número (ver K3).

**Exemplo.** "Avise-me" é assinatura persistente com ocorrências
([ADR-039](../decisions/adr-039-persistent-stock-alert-occurrences.md)).

### O4. O sistema não pergunta o que já sabe

**Enunciado.** Dado que o sistema já tem (cliente, endereço, CPF, preferência, o último
gesto, a regra da casa) aparece preenchido ou é aplicado e comunicado, nunca perguntado de
novo. Decisão que uma regra já toma se comunica, não se pergunta.

**Trava.** Humana nesta onda: checklist da revisão de superfície
([surface-excellence-review-framework.md](surface-excellence-review-framework.md)). A trava
de máquina possível é por fluxo (teste de que o campo nasce preenchido), e cada WP de
correção a escreve para o seu fluxo.

**Modo de falha.** A Concierge pergunta "Aplico o desconto?" quando a regra já aplica; o
balcão pede o CPF que o cadastro tem.

**Exemplo.** O desconto se comunica antes da instrução de pagamento, nunca se pergunta
(#3896).

### O5. A língua da tela é inequívoca

**Enunciado.** Primeiro inequívoca, depois curta. Os oito defeitos D1 a D8 e os vocabulários
fechados de [omotenashi-copy.md](omotenashi-copy.md) e
[suite-vocabulary.md](suite-vocabulary.md).

**Trava.** Já existe: `test_vocabulario_de_tela.py`, `guardrails.vocabulary.test.ts`,
`noEmDash`, `jargon`, `copyNeverTruncates` (mapa de guardas §6).

**Modo de falha.** A frase admite duas leituras e o leitor escolhe a errada sem saber.

**Exemplo.** "Saída de caixa", nunca "sangria", na tela.

### O6. Repetir não dobra, e o irreversível avisa antes

**Enunciado.** Gesto que mexe em dinheiro, estoque ou pedido é idempotente: a pessoa pode
tentar de novo sem medo, e a resposta diz que já tinha acontecido. O que não tem desfazer
pede cerimônia proporcional à consequência
([ADR-031](../decisions/adr-031-marketing-ceremony-proportional-to-consequence.md) a
[ADR-033](../decisions/adr-033-marketing-typed-phrase-follows-the-irreversible.md)).

**Trava.** Testes de idempotência por gesto (`Idempotency-Key`, `replayed: true`) nos
gestos de dinheiro do PDV, da loja e na corrida; o duplo toque estático é travado pelo
`guardrails.pendingAction.test.ts`. O plano lista os gestos que ainda trocam de chave.

**Modo de falha.** A rede engasga, o operador toca de novo, o cliente paga duas vezes.

**Exemplo.** A corrida de vários pedidos: repetir a chave devolve o mesmo resultado com
`replayed: true` ([errors.md](errors.md)).

---

## Kaizen-first

> Todo gesto deixa um fato que alimenta uma decisão melhor. Nada do que o sistema vê se
> perde, toda regra se calibra pelo que se mediu, e o B.I. fecha o ciclo: fato, leitura,
> decisão, regra, fato.

### K1. Todo fato tem quem, quando e onde

**Enunciado.** Modelo classificado como **fato** no [catálogo de fatos](fact-catalog.json)
registra quem (`*_by`/`actor_ref`), quando (`*_at` e, na operação, o dia operacional) e, se
nasce de um dispositivo, de onde. É o envelope da
[ADR-045](../decisions/adr-045-envelope-de-fato-operacional.md).

**Trava.** `shopman/shop/tests/test_kaizen_fact_catalog.py`: todo modelo do `shopman.*` está
classificado no catálogo (modelo novo sem classe reprova); fato sem campo de ator ou de tempo
reprova, contra a baseline do próprio catálogo (cada entrada aponta o WP que conserta).

**Modo de falha.** O B.I. sabe que o estoque caiu 12 e não sabe quem baixou, de qual balcão,
em qual turno: o número existe e não ensina nada.

**Exemplo.** O livro do Cashman: cada lançamento tem turno, operador e hora
([ADR-022](../decisions/adr-022-cashman-ledger.md)).

### K2. Nada se perde

**Enunciado.** Nenhuma falha é engolida em silêncio; nenhum fato é reescrito (correção é
novo lançamento, C11); nenhum fato é apagado, exceto pela obrigação legal de exclusão do
titular, que deixa o rastro de que apagou.

**Trava.** `check_silent_swallow.py` e `check_ledger_immutability.py` (já existem). Lacuna
medida: `OrderEvent`, `SessionEvent` e `WorkOrderEvent` não têm guarda de runtime e o
`LoyaltyTransaction` está fora da lista de ledgers; o WP-OK-K2 fecha as duas.

**Modo de falha.** `except: pass` no authorize do Pix: dinheiro entrando sem rastro
([silencio-inventario.md](silencio-inventario.md)).

**Exemplo.** `create_operator_alert` com tipo nomeado para cada falha que antes morria em
`logger.debug`.

### K3. Todo "não" vira dado

**Enunciado.** Recusa, indisponibilidade, desistência, cancelamento e decisão do operador
que contraria o sistema (desconto manual, ajuste de estoque, troca de preço, cancelamento)
gravam o motivo **estruturado** (escolha fechada, não só texto livre), com quem e quando. É a
demanda perdida e o atrito que o B.I. precisa para melhorar a operação.

**Trava.** Humana nesta onda, com a lista medida no
[plano](../plans/OMOTENASHI-KAIZEN-PLANO.md) (§2 K3). O WP-OK-K3a acrescenta ao catálogo o
`reason_field` dos fatos de recusa e o teste passa a exigir `choices` nele.

**Modo de falha.** O cliente tenta comprar o que acabou, a loja diz "esgotado" e o B.I.
nunca sabe que houve procura: a fornada de amanhã repete o erro de hoje.

**Exemplo.** `ShelfOutage` com `OutageReason` (por que faltou, de quando a quando, em qual
canal).

### K4. Regra configurável tem calibração antes de valer e história depois

**Enunciado.** Modelo classificado como **regra** no catálogo guarda a história de cada
mudança (quem, quando, de quanto para quanto) e o porquê (`history_change_reason`). A
calibração (o que se espera da regra e como se vai medir) é declarada antes de ela valer,
no mesmo método da Constituição da casa.

**Trava.** Teste do catálogo: regra sem `HistoricalRecords` reprova, contra a dívida
declarada. O porquê obrigatório na mudança é do WP-OK-K4 (formulário do Admin e cockpit).

**Modo de falha.** O desconto da hora mudou de 10% para 15%, as vendas caíram, e ninguém
sabe quando mudou nem por quê: não há como aprender com a mudança.

**Exemplo.** `RuleConfig` (`shopman/shop/models/rules.py`) e `Product` com
`HistoricalRecords`.

### K5. Todo fato tem leitor, e todo número tem fonte

**Enunciado.** Fato do catálogo declara quem o lê (projection, B.I., alarme, Anaïs). Fato
sem leitor é dado morto: ou ganha leitor, ou o sistema para de gravá-lo. Número do B.I. cita
o fato de origem ([ADR-021](../decisions/adr-021-bi-cross-suite-read-layer.md)).

**Trava.** Teste do catálogo: fato sem `readers` reprova, contra a baseline; o leitor
declarado precisa existir como módulo.

**Modo de falha.** A casa grava 30 tipos de evento e o B.I. olha 6; os outros 24 custam
banco e não ensinam nada.

**Exemplo.** `ShelfOutage` lido pela projection da falta no cardápio
(`MenuOutageProjection`) e pelo B.I. de ruptura.

### K6. O ciclo fecha

**Enunciado.** Aviso registra quem viu, quem resolveu e quando; alarme do B.I. registra
quando disparou e se alguém agiu. Uma regra que dispara e ninguém olha é medida, não
ignorada: vira número de "aviso sem dono".

**Trava.** Humana nesta onda. `OperatorAlert` já tem `acknowledged_by/at` e `resolved_at`
e o disparo do B.I. vira `BIAlertEvent`, mas nada lê o ciclo; o WP-OK-K5K6 escreve o B.I.
de avisos e o teste do catálogo de avisos.

**Modo de falha.** O mesmo aviso dispara todo dia por um mês, ninguém age, e a casa não
sabe se o aviso é inútil ou se a equipe não o vê.

**Exemplo.** `OperatorAlert` (`shopman/backstage/models/alerts.py`).

---

## O que este documento não decide

- **Copy palavra a palavra:** é de [omotenashi-copy.md](omotenashi-copy.md).
- **A Constituição da casa** (diretrizes, metas, a Anaïs, o método do Conselho): é do
  tenant, no plano das diretrizes do B.I. (PRs #3899 a #3906). Ela consome os
  fatos que o K1 a K6 garantem; não os define.
- **A ordem do conserto:** é do [laudo e plano](../plans/OMOTENASHI-KAIZEN-PLANO.md).
