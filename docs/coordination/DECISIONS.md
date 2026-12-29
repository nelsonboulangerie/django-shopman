# DECISIONS — ledger de decisões

> **O que é.** Registro append-only das decisões que governam o produto, com estado explícito.
> Existe porque a queixa medida em 2026-09-29 foi: *"algumas decisões ficaram perdidas
> silenciosamente no meio do caminho"*. A apuração mostrou que o padrão **não é esquecer** —
> é que **o registro não é a verdade**: dois planos mergeados continuavam marcados "não
> iniciado"; dois ADRs implementados continuavam "Proposto"; um inventário de riscos tinha
> 3 itens já corrigidos ainda marcados como abertos, e 9 abertos sem dono.
>
> **O que isto NÃO é.** Não é um segundo plano nem uma segunda matriz de go-live. Plano diz
> *como*; isto diz *o que foi decidido, por quem, quando, e se ainda vale*. Evidência de
> execução vive no código e nos relatórios; aqui fica só o ponteiro.

## Regras

1. **Append-only.** Entrada não se apaga. Decisão que mudou ganha nova entrada e a antiga vira
   `SUPERSEDIDA`, com o id da que a substituiu.
2. **Vocabulário fechado** — só estes estados:
   `DECIDIDA` · `EM_EXECUCAO` · `EXECUTADA` · `ADIADA` · `SUPERSEDIDA` · `BLOQUEADA`.
3. **`revisar_em` é obrigatório** enquanto o estado não for terminal (`EXECUTADA` ou
   `SUPERSEDIDA`). Decisão sem data de revisão é decisão que vai apodrecer em silêncio.
4. **Toda decisão tem dono nomeado.** "Ninguém" não é dono.
5. **`EXECUTADA` exige prova**: commit, PR ou comando com saída. Sem prova, o estado máximo é
   `EM_EXECUCAO`.
6. Ligado a `scripts/check_canonical_docs.py`, que **já roda no CI** (ver
   `GO-LIVE-ACCELERATION-PLAN-2026-09-29.md` §3, Onda 3).

---

## D-001 · Forma de pagamento padrão na loja online

- **Estado:** `DECIDIDA`
- **Dono:** Pablo (produto) · execução: frente F9
- **Data:** 2026-09-29 · **revisar_em:** 2026-10-31

**Decisão:** a casa prefere **Pix** como default, *se* for obrigatório ter um. Mas se *ter* um
default se provar problema real de UX, **abre-se mão dele** — Omotenashi em primeiro lugar.
Portanto: **default só quando foi dito** (preferência lembrada do cliente, ou
`payment.default_method` declarado e validado em config), **nunca por posição na lista**.

**Consequências obrigatórias:**
- Remover o fallback posicional `|| methods[0]?.ref` (`surfaces/storefront-nuxt/app/pages/finalizar.vue:744`).
- `is_default` passa a ser dinâmico (`shopman/storefront/presentation/checkout.py:445-452`).
- A forma escolhida deve ser **audível** no resumo, com troca em 1 clique sempre disponível.
- **Instrumentar** a escolha de forma de pagamento. Hoje não existe telemetria que distinga
  **escolha ativa** de **default aceito** — sem isso, não há como medir o conserto.

**Contexto do defeito:** o testador confirmou o checkout sem perceber que Pix estava marcado.
O rótulo "(padrão)" **não existe na tela** (`is_default` é calculado e nunca renderizado).
Incidente esclarecido pelo dono (corrigido em 2026-09-29): era o **alpha, com Pix no
`payment_mock`** e captura simulada ligada — não Efí de teste. Pedido aceito abertamente como
teste, **nenhuma cobrança real**, nenhum dano. O defeito de UX permanece.

**Consequência registrada:** a rodada de testes do alpha **depende** do botão de captura simulada.
Fechar a porta exige mover o adapter, não só apagar o botão: `mock_capture_allowed`
(`shopman/shop/services/payment.py:1891-1919`) só libera a captura quando o adapter efetivo do
método **é** o simulado. Caminho prescrito: **Pix → `payment_efi` com `EFI_SANDBOX=true`** +
`SHOPMAN_EXPOSE_MOCK_CAPTURE=false`. O botão fecha por construção e o alpha passa a ensaiar o
adapter real.

**Evidência:** `docs/reports/go-live-acceleration-20260929/06-checkout-pix-default.md`

---

## D-002 · Alterar pedido da loja online pelo operador

- **Estado:** `DECIDIDA`
- **Dono:** Pablo (produto) · execução: frente a definir
- **Data:** 2026-09-29 · **revisar_em:** 2026-10-31

**Decisão:** a semântica é **(i) cobrança pendente** — o operador cancela a cobrança aberta e
emite outra. Pedido **imediato também entra** (não só os com data).

**O que isso resolve, e o que ainda falta:**
- O mecanismo de edição **já existe** e não é exclusivo de encomenda: `Order` selado +
  `Order.data["adjustment"]`, um único escritor (`order_composition.record`) e um único
  caminho de leitura (`effective_items()`/`effective_total_q()`), regra em
  `shopman/shop/services/order_edit.py`, com estoque e cozinha reconciliados pelo mesmo
  caminho do `ORDER_PATCHED` do iFood.
- **Falta exposição**, não mecanismo — declarada fora de escopo em `ENCOMENDAS-PDV-PLAN.md:229`.
- **Falta capacidade nova em dois pontos:** cancelar cobrança digital hoje só tem porta pelo
  balcão (`counter_takeover`); e `order_edit` retorna antes de tocar em `payment` quando o
  valor não muda (`order_edit.py:413-414`). Trocar a **forma** (valor constante) é o caso que
  não existe.

**Evidência:** `docs/reports/go-live-acceleration-20260929/07-alterar-pedido-gestor.md`

---

## D-003 · Qual é a superfície de atendimento do cliente

- **Estado:** `DECIDIDA`
- **Dono:** Pablo (produto)
- **Data:** 2026-09-29 · **revisar_em:** 2026-12-31

**Decisão:** a **concierge é (será) o atendimento automatizado**; **hoje**, o atendimento é o
**PDV / aba Encomendas**, operado pela equipe.

**Consequências:**
- Para o caso real do WhatsApp (cliente pede troca de forma de pagamento), o caminho canônico
  **hoje** é **deep-link para o PDV/Encomendas**, não um editor novo no Gestor de Pedidos.
- O editor no Gestor nasce quando a concierge chegar — não antes.
- **Dinheiro não entra no fluxo remoto:** pedido da loja online **não oferece pagamento em
  dinheiro**; COD, troco e tratamento de dinheiro vivem na **encomenda anotada pelo operador**
  (PDV, aba Encomendas), que já tem sessão de caixa.

---

## D-004 · Sessão de PDV compartilhada entre dispositivos e custódia da gaveta

- **Estado:** `EM_EXECUCAO`
- **Dono:** Pablo (produto/operação) · apuração técnica: sessão em andamento
- **Data:** 2026-09-29 · **revisar_em:** 2026-10-15

**Pergunta registrada pelo dono (literal):**

> "Hoje, a mesma sessão do PDV pode ser acessada em diferentes dispositivos, por diferentes
> operadores, confere? Isso é bom, conforme a sincronia é respeitada pelo sistema. Mas se a
> sessão for a mesma, a gaveta de dinheiro é uma só, confere? (é o nosso caso.) Gostaria de
> sanar essa dúvida para que não haja brecha para má operação e fraudes."

**Por que está aqui e não numa conversa:** é pergunta sobre **dinheiro e responsabilização**.
A resposta precisa ficar em lugar durável, com evidência, porque a operação real é
**uma gaveta física** e **vários dispositivos**.

**APURADO em 2026-09-29.** Evidência:
`docs/reports/go-live-acceleration-20260929/14-sessao-pdv-multidispositivo.md` e
`15-gaveta-custodia-multidispositivo.md` (ambos com prova em runtime).

### Resposta

**1. Sim, a mesma sessão abre em vários dispositivos — nas duas leituras.**
Mesma **pessoa**: não existe "uma sessão por pessoa"; cada dispositivo que se identifica por
PIN/crachá abre a própria sessão Django, e as duas ficam vivas (provado: `unlock` 200 e
`GET /pos/` 200 nos dois, chaves distintas, nenhum derruba o outro). Mesmo **cookie**: a sessão é
cookie portador, **sem vínculo** com dispositivo, user-agent, IP ou estação — copiar o cookie para
outro cliente devolve 200. Em produção o cookie sai para `.boulangerie.com.br`, então vale em
`pdv.`/`gestor.`/`kds.`/`prod.` no mesmo navegador.

**2. O sistema não impede — detecta passivamente.** Sem limite de sessões, sem expulsão, sem alerta
em tempo real. Cada login vira `SignInEvent` (pessoa, método, estação, IP, UA) mais aviso in-app.

**3. A gaveta é do TERMINAL — nunca da sessão nem do operador.** A custódia é `cashman.Shift` com FK
para `Terminal` e `UniqueConstraint` de turno aberto por terminal
(`packages/cashman/.../models/shift.py:48-53`, `:83-87`). **`open_shift_for(operator)` não
existe.** Dois dispositivos provisionados como o **mesmo** balcão dividem **um** turno e **um**
livro: o segundo "abrir caixa" devolve **200 com o mesmo `shift_id`** e lança no turno do
primeiro, **sem aviso**. E isso é deliberado — `station_trust.provision` preserva os demais
vínculos do mesmo terminal (`shopman/backstage/station_trust.py:308-310`).

### O que protege (confiável hoje)

Turno único por terminal (constraint de banco) · `select_for_update` no livro e no fechamento ·
segundo fechamento recusado, lançamento pós-fechamento recusado, `update`/`delete` recusados ·
**sangria sempre com PIN/crachá gerencial e autoaprovação recusada** · fechamento só pela gerência ·
contagem cega por construção · o **corpo da requisição não escolhe a gaveta** (409 se divergir) ·
ambiguidade de terminal falha fechado · fechamento do dia é por **loja**, com alerta de turno
deixado aberto · limiar `bi_cash_variance` de R$ 50 em 7 dias **por gaveta**.

### Brechas (a preocupação de fraude tem fundamento)

- **G2 — o livro não registra o dispositivo.** O rastro responsabiliza **pessoa + terminal**, nunca
  dispositivo (`SignInEvent.station_ref` é o `Terminal.ref`, não o `TrustedDevice`). Dois tablets
  como `pdv-main` são **indistinguíveis** na trilha.
- **G8 — a falta de dinheiro não tem dono por desenho.** Uma gaveta, N mãos: o próprio código
  documenta isso, e o BI só nomeia operador quando o livro prova operador único.
- **G3/G4 — a trava da gaveta é verificada pelo navegador**, não pelo servidor; e o ociosidade que
  dispara a trava é medida no cliente. A trava por capability mora na **sessão**: cookie copiado
  herda a trava.
- **Hardware:** quem chuta a gaveta é o agente local na loopback de cada máquina
  (`pos_hardware.py:28`), com **o mesmo token** para os dois dispositivos. Dois dispositivos no
  mesmo terminal podem abrir **duas gavetas físicas diferentes** sob **um** registro de custódia.
- **B4 —** o X/Z aceita `terminal_ref` do query param sem validar contra a estação.
- **G7 —** a tela do PDV mostra "Lançado por / Editado por" a partir do campo `pos_authorship`, que
  **nenhum código escreve**. Promete responsabilização que não existe.
- **G8b —** `SHOPMAN_REQUIRE_ACTIVE_OPERATOR=true` está no spec e **nenhum código lê** (flag fantasma).

### Decisão pendente do dono

Se há **uma** gaveta física, as duas posturas coerentes são: **(a)** um dispositivo por terminal
(mais simples, casa com a gaveta única), ou **(b)** vários dispositivos no mesmo terminal **com
visibilidade** — aviso no provisionamento, "há N dispositivos neste balcão" na tela do caixa, e
dispositivo gravado no rastro. (b) é o caso real da loja.

**P0 recomendado (barato, pré-go-live):** gravar o id do `TrustedDevice` nos eventos de auditoria
(**zero migração** — o campo `data` JSON já existe e o `TrustedDevice` já está em mãos: é o que
torna auditoria de fraude verificável) · avisar no provisionamento quando o terminal já tem vínculo
ativo · mostrar "há N dispositivos neste balcão / caixa já aberto" na projeção do caixa · e remover
a flag fantasma do spec. Os dados para detectar **já existem** (`TrustedDevice.last_used_at` é
gravado a cada requisição) e ninguém usa: dois dispositivos ativos no mesmo balcão são detectáveis
**hoje**.

---

## Índice

| id | decisão | estado | revisar_em |
|---|---|---|---|
| D-001 | Forma de pagamento padrão na loja online | `DECIDIDA` | 2026-10-31 |
| D-002 | Alterar pedido da loja online pelo operador | `DECIDIDA` | 2026-10-31 |
| D-003 | Superfície de atendimento do cliente | `DECIDIDA` | 2026-12-31 |
| D-004 | Sessão de PDV multi-dispositivo e custódia da gaveta | `DECIDIDA` (resposta) + pendência do dono | 2026-10-15 |
| D-005 | Marketing/WhatsApp permanece ligado como está | `DECIDIDA` | 2026-10-31 |
| D-006 | Pix simulado permanece no alpha por ora | `ADIADA` | 2026-10-15 |
| D-007 | Postura de multi-dispositivo no mesmo balcão | `DECIDIDA` | 2026-12-31 |
| D-008 | Autoria por linha na comanda: implementar | `DECIDIDA` | 2026-12-31 |
| D-009 | Deploy na DO: só `create-deployment`, **nunca** `apps update` de arquivo | `DECIDIDA` | 2026-12-31 |
| D-010 | Cloudflare R2 para arquivos de usuário | `EM_EXECUCAO` | 2026-10-15 |
| D-011 | `DATABASE_CONN_MAX_AGE=0` no spec vivo (D21) | `DECIDIDA` (aplicada) | 2026-12-31 |
| D-012 | Receita: o padeiro pode fazer o que quiser (D11) | `DECIDIDA` | 2026-12-31 |
| D-013 | Receita: temperatura opcional, 92 etapas são rascunho, nota e "Fontes" (D19, D20, D24) | `DECIDIDA` | 2026-12-31 |
| D-014 | Recibo de envio crítico: reserva por e-mail e SMS só em evento crítico (D3) | `DECIDIDA` | 2026-10-31 |
| D-015 | Loja: forçar a versão nova, nunca durante pagamento (D9); trilho fora do `shell/` só se ninguém o exibe (D10) | `DECIDIDA` | 2026-10-31 |
| D-016 | Pix real se ENSAIA antes da virada; Efí, Stripe e Focus são as últimas a LIGAR | `DECIDIDA` | 2026-10-15 |
| D-018 | Triagem do Concierge aprovada (D32) | `EXECUTADA` | n/a |
| B-001 | Alpha SEM DEPLOY desde 29/09 21:31 UTC | `BLOQUEADA` | 2026-10-01 |

---

## D-007 · Vários dispositivos no mesmo balcão, com visibilidade

- **Estado:** `DECIDIDA` · **Dono:** Pablo (produto/operação) · **Data:** 2026-09-29 · **revisar_em:** 2026-12-31

**Decisão (D-004b):** com **uma** gaveta física e vários dispositivos, a postura é **(b) vários
dispositivos no mesmo terminal, com visibilidade** — não "um dispositivo por terminal".

**Consequências, todas no WP-2:**
1. Provisionar um segundo dispositivo no mesmo `Terminal.ref` **avisa e pede confirmação** — não
   recusa (recusar seria a postura (a)).
2. A tela do caixa mostra **"há N dispositivos neste balcão"** e **"caixa já aberto"**.
3. O dispositivo entra no rastro (é o WP-1, que não depende desta decisão, mas passa a ter um
   consumidor claro).
4. O Admin de terminais lista e permite revogar dispositivos (dados prontos, zero migração).

**Racional:** é a operação real da loja. A alternativa (a) tornaria o segundo tablet inútil e
exigiria reprovisionamento manual se um dispositivo morresse.

**Sequência definida:** CI primeiro (destravar `-n auto`), depois WP-3 → WP-1 → WP-4 → WP-2,
**uma sessão executora, sequencial**, um branch por WP.

---

## ✅ B-001 RESOLVIDO — 2026-09-30 18:21 UTC

**Deployment `3a3b0053-82c6-4a4a-b1c1-5e5e8c45718e` atingiu ACTIVE 29/29 às 18:21:28 UTC.**
O app voltou a deployar depois de **~21 horas** congelado.

**A correção:** devolver o bloco `databases` ao spec vivo (só `name` → os 6 campos), aplicado por
`doctl apps update --spec` com o spec obtido de `spec get`. **Diff: 2 linhas removidas, 12
adicionadas — e nada mais.** Segredos **intactos**: 31 de 31 idênticos, 167 envs com mesmo valor,
tipo, scope e ordem. Nenhum rollback necessário.

⚠️ **Contra a expectativa, o bloqueio anterior NÃO voltou.** O `release: DeployContainerExitNonZero`
(de 29/09 19:15–21:29) não reapareceu: `postgres`, `cache` **e** o job `release` passaram. **A causa
daquela falha anterior continua desconhecida** e resolveu sozinha — fica registrado como
**não explicado**, não como "corrigido".

**Efeito medido no cliente (home SSR, a queixa nº1):**

| | Antes (29–30/09) | Depois (steady state) |
|---|---|---|
| `/` (home) | 3,06–4,49 s | **0,65–1,18 s** |
| `/menu` | 3,79 s | **0,56–0,60 s** |
| `/sacola` | — | **0,31–0,78 s** |
| `/finalizar` | — | **0,38–0,87 s** |
| `/conta` | — | **0,42–0,71 s** |

**O que ainda NÃO está resolvido:** a rota **privada** `/api/v1/storefront/menu/` continua ~3,3 s
(`projection;dur=2718, availability;dur=1679, db;dur=613`). Ela não é cacheável por desenho (estado
de sessão). É a Onda 1 do `GO-LIVE-ACCELERATION-PLAN`: a disponibilidade calculada 4× por request,
o `home/` que constrói o catálogo inteiro, os índices ausentes. **O ganho de hoje veio de servir o
anônimo pela borda, não de o backend ter ficado rápido.**

**Método que valeu a pena registrar:** para inspecionar imagens do DOCR sem `docker` e sem o token
da API, use `doctl registry docker-config` + o intercâmbio de token em
`api.digitalocean.com/v2/registry/auth`.

---

## 🎯 B-001 · CAUSA RAIZ ENCONTRADA (2026-09-30 ~18:00 UTC)

**O `build` não falha ao puxar imagem. Ele falha ao CRIAR O BANCO.**

Passo que falha, texto exato: `deployment.progress.steps[0].steps[1].steps[8]`, nome
`build.components.postgres`, `message_base: "Creating database"`, componente `postgres`.
Em `859fccb3` falham **dois** passos: `postgres` **e** `cache`.

**A causa: o spec vivo perdeu o bloco `databases`.**

| | `databases` |
|---|---|
| Spec do repo (`.do/app.alpha-subdomains.yaml:1254-1266`) | `cluster_name`, `db_name`, `db_user`, `engine`, `production`, `version` |
| **Spec vivo hoje** | `- name: postgres` e `- name: cache` — **só isso** |

**Quando quebrou:** deployment `ded45b84`, **2026-09-29 21:47:34 UTC**, causa `app spec updated`
(`UPDATE_SPEC`), conta `pablondrina@gmail.com`. O mesmo update também **reordenou as variáveis de
ambiente** (`DJANGO_SECRET_KEY`, `STRIPE_*`, `EFI_*` mudaram de posição) — **é a explicação do
incidente em que as envs foram zeradas.** Foi um `apps update` com um spec que não era o vivo.

**Por que `restart` funciona e deploy novo não:** o deployment de sucesso (`9df9b42c`) tem
`cloned_from: c4fce115` — ele **copia** o deployment anterior, que ainda tinha o bloco completo.
Um deployment novo tenta provisionar o banco a partir do spec mutilado e falha.

**⚠️ Antes do `ded45b84` havia OUTRO bloqueio, ainda sem diagnóstico.** De 29/09 19:15 a 21:29, os
deployments falhavam com `release: DeployContainerExitNonZero` — o job `release` (migrate,
setup_groups, bootstrap) saindo com código diferente de zero. Consertar o bloco `databases` deve
trazer **esse** erro de volta. Ele é o próximo da fila.

**Correção:** devolver o bloco ao spec vivo. **Pela UI do console** (que trata os segredos), não por
`apps update` de arquivo — essa é a regra D-009, e foi um `apps update` que causou isto.

---

## B-001 · O alpha está sem deploy desde 29/09 21:31 UTC

### ✅ Descoberta decisiva (2026-09-30 17:20 UTC) — o `build` só falha quando precisa puxar imagem

| Causa do deployment | Passo `build` |
|---|---|
| `restarting app` (deployment `9df9b42c`) | **SUCCESS** — e o deployment ficou **ACTIVE** às 17:15:30 |
| `image tag X pushed` (todos os demais) | **ERROR 9/29** |

Isso isola o defeito: não é o app, não é o spec, não é o código. **É o caminho de puxar imagem
num deployment novo.**

**Verificado e descartado, um por um:** imagens íntegras (4 manifestos 200, blobs 307; método no
bloco abaixo) · não é transitório (10+ tentativas em 14 h) · não é cache de build
(`--force-rebuild` falha igual) · não é incidente global (status da DO: "All Systems Operational",
0 incidentes) · não é garbage collection travada (nenhuma ativa, nenhuma no histórico) · não é tag
ausente · não é credencial de criação (os deployments nascem `PENDING_BUILD` normalmente).

**Mudança de estado conseguida:** `doctl apps restart` tirou o app do estado *automated rollback*.
Hoje ele roda `9df9b42c` (causa "restarting app", ACTIVE, build e deploy SUCCESS) — mais saudável,
**mas com código antigo**: as rotas do PR #1285 dão 404 e a home não tem o `Server-Timing` do #1283.

**Caminho recomendado:** trocar as **tags mutáveis por digest imutável** pela **UI do console**, que
preserva os segredos. Digests já verificados:
`web` `sha256:9b9f67e3…` · `storefront` `sha256:9a8c6734…` · `operator-floor` `sha256:19cea762…` ·
`operator-office` `sha256:eed9460d…` (8 componentes no total).

⚠️ **NUNCA faça `doctl apps update --spec` com o spec obtido de `doctl apps spec get`.** Os valores
SECRET voltam **criptografados** (`EV[…]`) e o DO rejeita:
`secret env value must not be encrypted before app is created`. **É quase certamente a explicação
do incidente em que as variáveis de ambiente foram zeradas.** Para mexer no spec, use a UI do
console — que trata os segredos — ou forneça os valores em texto puro.

- **Estado:** `BLOQUEADA` · **Dono:** Pablo (credencial) · **revisar_em:** 2026-10-01

**O que está acontecendo.** O deployment **ATIVO** é `c4fce115`, criado em **2026-09-29 21:31:37 UTC**,
cuja causa registrada é `automated rollback after failed deployment of b991ce46`. Desde então,
**todo** deployment falhou:

```
2026-09-30 10:34 ERROR 9/29   09:43 ERROR 9/29   09:17 ERROR 9/29   07:32 ERROR 9/29
2026-09-30 04:05 ERROR 9/29   02:56 ERROR 9/29   02:29 ERROR 9/29   (+ CANCELED 0/29)
```

O passo que falha é **`build`**, com `InternalError: An internal error occurred. Contact support if
this persists.` — **erro da própria DigitalOcean, não do nosso código.** A imagem existe: a tag
`web` foi publicada às 10:33:58 e o deployment nasceu 9 s depois.

**Impacto medido (2026-09-30 11:25 UTC):** as rotas novas do cache de borda respondem **404** em
produção; `menu/` continua 3,37 s com `cf-cache-status: BYPASS`; home SSR 3,06–3,72 s. Os 10 PRs
mergeados hoje estão em `main` e **nenhum está no ar**. **Go-live é impossível enquanto isto durar.**

**Ação tentada em 2026-09-30 12:08–12:10 UTC — e o resultado importa:**

| Tentativa | Resultado |
|---|---|
| `doctl apps create-deployment` (contexto `shopman-do-app-admin`) | `a124f184` → **ERROR 9/29** |
| `doctl apps create-deployment --force-rebuild` | `ff76afbf` → **ERROR 9/29** |
| As 4 tags que o spec referencia existem no DOCR? | **Sim** — `web` (189 MB), `storefront` (79 MB), `operator-floor`, `operator-office` |

Ou seja: **não é transitório, não é cache de build, não é imagem ausente e não é credencial de
deploy.** O passo `build` falha de forma determinística com erro do provedor. **Escalar para o
suporte da DO** — os recursos do nosso lado estão esgotados.

⚠️ O contexto `default` do `doctl` **não tem token** (`access token is required`), e isso é
**deliberado**: um default com token ou lê mentira (se for cego a bancos) ou escreve sem querer (se
tiver escrita). **Default que falha alto é o default correto** — ele obriga a dizer o que se quer.
Quem tem escrita é o **`shopman-do-app-admin`** (era `shopman-spec-update`; renomeado em 30/09/2026
porque o nome antigo nomeava o comando perigoso — `apps update`). Use
`doctl --context shopman-do-app-admin`, e **apenas** `create-deployment` — nunca `apps update`
(ver D-009).

**⛔ Não é possível abrir o chamado programaticamente** (verificado em 2026-09-30):
`doctl` **não tem** subcomando de support/ticket (ausente da árvore de comandos), e
`GET`/`POST https://api.digitalocean.com/v2/support/tickets` devolve
`404 {"id":"not_found","message":"Your request could not be routed."}` — a DigitalOcean não expõe
criação de chamado na API pública. **O chamado tem de ser aberto no console**
(`cloud.digitalocean.com` → Support → Create ticket). Não perca tempo com a API.

### ❌ Pista das camadas — REFUTADA em 2026-09-30 12:40 UTC (não persiga isto)

**O que foi testado e como** (método reutilizável, sem `docker` e sem o token da API):
`doctl registry docker-config` (funciona mesmo quando não se consegue extrair o token da API) dá a
credencial do registry; o desafio `WWW-Authenticate` aponta para
`https://api.digitalocean.com/v2/registry/auth`; trocando ali por um token de pull e consultando a
API v2 do registry, lê-se o manifesto real e testa-se o blob.

**Resultado — as quatro imagens do spec estão íntegras:**

| Tag | Manifesto | Camadas | Soma real das camadas | Blob da 1a camada |
|---|---|---|---|---|
| `web` | 200 | 16 | 189.066.796 B | 307 (existe) |
| `storefront` | 200 | — | — | — |
| `operator-floor` | 200 | 12 | 71.400.223 B | 307 (existe) |
| `operator-office` | 200 | — | — | — |

`307` é redirect para o storage do blob: se o blob não existisse, seria `404`.

**Portanto: o `0 B` que o `doctl registry repository list-manifests` mostra em várias imagens é
artefato de relatório, não imagem quebrada.** `operator-floor` tem 71 MB de camadas, não zero.
**Não republicar nada por causa disso, e não citar o `0 B` no chamado** — mandaria o suporte atrás
de uma pista falsa. A causa do `build` falhar continua **desconhecida** e é do lado do provedor
ou do spec, não das imagens.

---

### 🔎 Hipótese original (mantida só como histórico) — camadas possivelmente ausentes

`doctl registry repository list-manifests shopman` mostra assimetria exata entre as imagens que
funcionam e as do caminho que falha:

| Imagem | Comprimido | Descomprimido |
|---|---|---|
| `web` | **189,08 MB** | 666,23 MB |
| `storefront` | **79,02 MB** | 199,40 MB |
| `operator-floor` | **0 B** | 195,94 MB |
| `operator-office` | **0 B** | 193 MB |
| (per-app: `purchase`, `production`, `hub`, `orders`, `marketing`) | **0 B** | 173–196 MB |

Manifesto com descomprimido conhecido e comprimido zerado é assinatura de camada que não subiu —
e o spec referencia **justamente** `operator-floor` e `operator-office`.

⚠️ **Não está provado.** A alternativa é que o DO reporte `0 B` para manifestos com camadas
deduplicadas (as imagens de operador compartilham base; `web`/`storefront` são únicas). O teste
decisivo seria ler o manifesto pelo registry v2 e conferir os blobs, e **não consegui extrair o
token do `doctl`** (0 caracteres em duas tentativas).

**Teste que decide, e é nosso:** republicar `operator-floor` e `operator-office` pelo
`deploy-images.yml` (`workflow_dispatch`, `components=operator-floor,operator-office`). Tamanho
normal + deploy passando ⇒ a causa é nossa e o suporte era desnecessário. `0 B` de novo ⇒ é do
registry/provedor e o chamado se sustenta.

**Chamado ao suporte da DO — conteúdo:** app `shopman-nelson` (id `40b86e35-bafe-4a1a-a1b0-e124d3d9fd0f`).
Todo deployment desde 2026-09-29 21:31 UTC falha no passo `build` com
`InternalError: An internal error occurred`. Deployment ativo é `c4fce115` (automated rollback).
Reproduzido manualmente às 12:08 e 12:10 UTC (deployments `a124f184` e `ff76afbf`), inclusive com
`--force-rebuild`. As imagens DOCR referenciadas pelo spec (`shopman:web`, `shopman:storefront`,
`shopman:operator-floor`, `shopman:operator-office`) existem no registry. Pedimos investigação do
motivo do `build` falhar para este app.

---

## D-009 · Deploy na DO: só `create-deployment`, nunca `apps update` de arquivo

- **Estado:** `DECIDIDA` · **Dono:** Pablo (operação) · **Data:** 2026-09-30 · **revisar_em:** 2026-12-31

**Contexto.** O dono relatou que uma tentativa parecida com um redeploy **"acabou zerando as
variáveis de ambiente lá na DO"**. A verificação encontrou a explicação e a regra que a previne.

**A distinção que importa** (conferida em `doctl apps create-deployment --help`):
- `doctl apps create-deployment <app-id>` aceita **apenas** `--force-rebuild`, `--format`,
  `--no-header`, `--wait`. **Não há flag de spec.** Ele republica a partir do spec que já está
  **no servidor**, e por isso **não pode zerar variável de ambiente**.
- **O perigo é `doctl apps update`** (e `create-deployment --upsert`), que envia um **spec
  inteiro** e **substitui a configuração viva**. O suspeito do incidente é aplicar
  `.do/app.subdomains.yaml`, que é **blueprint, não o spec vivo** — ele tem `STORE_DOMAIN` no
  lugar do domínio real (`docs/runbooks/conferir-spec-digitalocean.md:158-163`). Aplicá-lo
  trocaria cada env por placeholder ou ausência. Já houve incidente análogo registrado em
  `.do/app.alpha-subdomains.yaml` ("`alpha.` e `staging.` estão MORTOS… já aconteceu uma vez,
  por um update feito a partir de snapshot velho").

**Regra.** Para republicar: **`create-deployment`, e só.** `apps update` a partir de arquivo exige
conferir o spec vivo na hora (`doctl apps spec get`) e diff contra o arquivo antes — nunca aplicar
o blueprint.

**Backup feito antes de qualquer tentativa:** `/tmp/shopman-live-spec-ANTES-REDEPLOY-20260930-1204.yaml`
(40.666 B, 167 chaves, 8 componentes). Contém valores SECRET: **não versionar**.

**Achado colateral — drift entre o spec vivo e o versionado:** 167 chaves no vivo contra 176 no
`.do/app.alpha-subdomains.yaml`. Faltam no vivo, ao menos:
- `SHOPMAN_BFF_PROXY_SECRET` — **de segurança**: é ele que prova ao Django que o pedido veio do BFF,
  para o IP gravado ser o do cliente. Sem ele, rate limit e auditoria por IP ficam errados.
- `FOCUS_NFE_ENVIRONMENT` — ausente, então cai no default `homologacao`.

---

## D-008 · Autoria por linha na comanda: **implementar** (opção A)

- **Estado:** `DECIDIDA` · **Dono:** Pablo (produto) · **Data:** 2026-09-29 · **revisar_em:** 2026-12-31

**Decisão:** em vez de remover da tela, **implementar** a autoria por linha.

**O defeito que isso corrige:** a tela do PDV mostra "Lançado por / Editado por" em cada linha da
comanda a partir de `Session.items[i]["meta"]["pos_authorship"]`. O campo **nunca é escrito por
ninguém** — o único código que o toca é a leitura
(`shopman/backstage/api/pos_concurrency.py:70-72`), o tipo
(`surfaces/pos-nuxt/app/types/pos.ts:584`) e a renderização
(`surfaces/pos-nuxt/app/components/PosCartPanel.vue:993-1017`). Em produção é sempre vazio. Os
testes de componente passam porque alimentam a fixture à mão
(`PosCartPanel.test.ts:523`, `:571`).

**Racional do dono:** com **uma gaveta e várias mãos**, a responsabilização por linha é o que
protege — é a mesma preocupação que originou a pergunta sobre a sessão de PDV (D-004).

**Restrições de desenho (do WP-1):** um único escritor, no ponto que já é dono da identidade da
linha (`shopman/shop/services/pos_intent.py:330-386`) — **não** no decorator `tab_command`;
`created_*` imutável e `updated_*` a cada mudança; **snapshot do nome legível no momento do ato**
(`created_label`/`updated_label`), porque renomear a pessoa depois não pode reescrever a história;
identificador estável em `created_by`; chaves documentadas em `docs/reference/data-schemas.md`
antes do uso.

---

## D-005 · Marketing/WhatsApp permanece ligado como está

- **Estado:** `DECIDIDA` · **Dono:** Pablo (produto) · **Data:** 2026-09-29 · **revisar_em:** 2026-10-31

**Decisão do dono:** *"marketing via whatsapp tem suas próprias barreiras de segurança, nada
será disparado sem querer. deixa como esta."*

**Verificado — o dono está certo:** `SHOPMAN_MARKETING_WHATSAPP_MODE=open` é **teto de
elegibilidade**, não gatilho. Nada sai sem campanha **aprovada** (`marketing_approval.py`), que
recusa por `audience_degraded` e por mínimo de audiência da loja; a serialização do ADR-009
(emenda 17/09) garante uma mensagem com flow por assinante por vez, e a ausência de cache
compartilhado derruba `canary`/`open` para falha fechado
(`shopman/shop/services/manychat_marketing_safety.py:16-29`).

**Correção de registro:** o diagnóstico inicial classificou isto como "o único risco
irreversível aberto" e recomendou desligar. **Era exagero.** Nenhuma ação pendente.

---

## D-006 · Pix simulado permanece no alpha por ora

- **Estado:** `SUPERSEDIDA` (por D-031, 2026-10-10) · **Dono:** Pablo (produto) · **Data:** 2026-09-29

**Decisão do dono:** *"como ainda estamos em alpha, vou manter o pix com a simulação de
pagamento mais um pouco."*

**Consequência registrada:** enquanto durar, `SHOPMAN_EXPOSE_MOCK_CAPTURE=true` +
`SHOPMAN_ALLOW_MOCK_PAYMENT_ADAPTERS=true` com Pix em `payment_mock` mantêm, no ar, a
afordância de captura simulada. Isso é **aceitável em alpha e bloqueador em produção** — a
promoção para produção (K2 do caminho crítico) tem de mover o adapter para `payment_efi`.

**Prescrição preservada para quando a hora chegar** (não desligar só a flag, porque se perde a
capacidade de testar): **Pix → `payment_efi` com `EFI_SANDBOX=true`** +
`SHOPMAN_EXPOSE_MOCK_CAPTURE=false`. `mock_capture_allowed`
(`shopman/shop/services/payment.py:1891-1919`) exige que o adapter efetivo do método **seja** o
simulado, então o botão fecha **por construção** e o alpha passa a ensaiar o adapter real.

---

## D-010 · Cloudflare R2 para arquivos de usuário

- **Estado:** `EM_EXECUCAO` · **Dono:** Pablo (operação) · **Data:** 2026-10-01 · **revisar_em:** 2026-10-15

**Contexto.** O contêiner da DigitalOcean não tem disco persistente e o spec não declara volume
nem Spaces: arquivo salvo hoje some no próximo deploy, e a foto que o `/recipes/new` manda
evapora (`docs/reports/go-live-acceleration-20260930-diag/PENDING-DECISIONS.md`, D6). As
opções eram DO Spaces, volume, ou só links externos (este último já entrou no #1332).

**Decisão do dono:** Cloudflare R2 (fala a API do S3) para os arquivos de usuário. Não é
componente novo na DO, e respeita a regra da casa sobre custo da conta DO.

**Consequência.**
- O código está pronto e **desligado**: `SHOPMAN_MEDIA_STORAGE` vazio ou `local` mantém o disco
  de hoje; `SHOPMAN_MEDIA_STORAGE=r2` troca `STORAGES["default"]` por `S3Storage` no endpoint
  `https://<R2_ACCOUNT_ID>.r2.cloudflarestorage.com`, região `auto`.
- Envs lidas: `SHOPMAN_MEDIA_STORAGE`, `R2_ACCOUNT_ID`, `R2_BUCKET`, `R2_ACCESS_KEY_ID`,
  `R2_SECRET_ACCESS_KEY` e, opcional, `R2_URL_EXPIRE_SECONDS` (padrão 3600).
- Bucket **privado**, link assinado com validade (o R2 não tem ACL por objeto); arquivo com o
  mesmo nome não sobrescreve. Ligado sem credencial, o boot cai com `ImproperlyConfigured`
  listando o que falta, nunca volta em silêncio ao disco.
- O estático segue no WhiteNoise, sem mudança.
- Ligar no alpha pede: o dono criar bucket e token (`docs/runbooks/r2-passo-a-passo-do-dono.md`),
  colar os segredos no painel da DO, e a palavra dele para pôr a flag em `r2`.

**Prova.** PR `feat/storage-r2-desligado`; `config/settings.py:581` (`"default": media_storage()`),
`config/media_storage.py:55-103`, testes em `shopman/shop/tests/test_media_storage.py`.

---

## D-011 · `DATABASE_CONN_MAX_AGE=0` no spec vivo

- **Estado:** `DECIDIDA` (aplicada) · **Dono:** Pablo (operação) · **Data:** 2026-10-01 · **revisar_em:** 2026-12-31

**Decisão do dono:** autorizou a escrita no spec vivo para o degrau 1 do D12 (pergunta D21), com
protocolo. É exceção autorizada à D-009 (que proíbe `apps update` **de arquivo**): o update foi
feito a partir do próprio spec vivo, mudando uma linha, como no D14.

**Prova.** Drift `[OK]` antes; backup do vivo; diff de uma linha (`133c133`, `"60"` → `"0"`);
`apps update` → deployment `c4f07630` ACTIVE; 42 SECRET idênticas antes e depois (chave a chave);
`/health/live/` e `/health/ready/` 200; `connect;dur` no `shell/` (n=10) 42,5 → 37,4 ms (ruído).
Arquivos versionados seguiram no PR #1334 (mergeado), e o drift voltou a `[OK]`. Os workers
recebem o mesmo 0 e reconectam por ciclo (já chamavam `close_old_connections()`).

---

## D-012 · Receita: o padeiro pode fazer o que quiser

- **Estado:** `DECIDIDA` · **Dono:** Pablo (produto) · **Data:** 2026-10-01 · **revisar_em:** 2026-12-31

**Decisão do dono (D11):** versão publicada ou substituída volta a poder ser editada e apagada por
qualquer caminho normal, inclusive em cascata. O cofre continua guardando as versões.

**Prova.** PR #1338: as recusas do #1308 saíram de
`packages/craftsman/shopman/craftsman/models/recipe_book.py`; a impressão digital do "fora de
sincronia" fica; `restoring_recipe_versions()` saiu junto (sem trava não há o que destravar), e o
backup restaura versões (`shopman/shop/tests/test_backup.py`). Emenda no ADR-027.

---

## D-013 · Receita: temperatura opcional, rascunho das massas, nota e "Fontes"

- **Estado:** `DECIDIDA` · **Dono:** Pablo (produto) · **Data:** 2026-10-01 · **revisar_em:** 2026-12-31

**Decisão do dono.** D19: o operador só lê a etapa; temperatura é campo opcional da etapa, sem
templates; anotação na versão. D20: as 92 etapas das 11 massas são rascunho do Claude, não dado
da casa. D24: rascunho pode receber nota; avaliar de novo substitui a nota do mesmo operador;
notas, critérios e fontes entram no backup; o bloco se chama "Fontes".

**Prova.** PR #1338: `temperature_celsius` em `packages/craftsman/shopman/craftsman/recipe_steps.py:36`;
aviso no topo de `docs/reference/processo-das-massas-proposta-2026-09-05.md` e trava em
`shopman/shop/tests/test_seed_sem_processo_das_massas.py`; abas `recipe_rating_criteria` e
`recipe_version_ratings` em `shopman/backstage/backup_resources.py:125` e `:159`. "Referência" já
nomeava a faixa da literatura (`FormulaLens.vue`), por isso "Fontes"; a chave interna segue
`external_references` porque `sources` colidiria com `RecipeVersion.source`.

---

## D-014 · Recibo de envio crítico

- **Estado:** `DECIDIDA` · **Dono:** Pablo (produto) · **Data:** 2026-10-01 · **revisar_em:** 2026-10-31

**Decisão do dono (D3):** e-mail e SMS podem sair sozinhos como reserva quando o WhatsApp não
confirmar, só em evento crítico, e é preciso recibo.

**Consequência.** Aceite sem identificador do provedor deixa de ser entrega; em evento crítico a
cadeia segue para o próximo canal, inclusive depois de resposta ambígua. Críticos hoje:
`payment_link_sent` e `order_accepted` (`CRITICAL_NOTIFICATION_TEMPLATES`,
`shopman/shop/services/notification.py:49`). O operador vê o recibo no detalhe do pedido do
Gestor ("Avisos ao cliente"); crítico sem comprovante abre alerta. ManyChat e Comtele não devolvem
identificador: o `Message-ID` do e-mail é hoje o único comprovante. Explicação para operador em
`docs/reference/comprovante-de-entrega.md`.

**Prova.** PR #1339.

---

## D-015 · Loja: forçar a versão nova (D9) e o trilho de sugestão no `shell/` (D10)

- **Estado:** `DECIDIDA` · **Dono:** Pablo (produto) · **Data:** 2026-10-01 · **revisar_em:** 2026-10-31

**Decisão do dono.** D9: forçar. Versão nova aplicada na navegação e, fora de checkout, pedido e
login, aviso que bloqueia a tela; nunca durante pagamento. D10: omotenashi primeiro; o trilho sai
do `shell/` só se nenhuma tela que consome o `shell/` o exibe.

**Prova.** PR #1341 (mergeado). Rotas protegidas em
`surfaces/storefront-nuxt/app/presentation/pwaRuntime.ts:53-56` (`/finalizar`, `/pedido/<ref>`,
`/entrar`, `/a`), travadas por `tests/pwaRuntime.test.ts` e `tests/components/pwaUpdatePrompt.test.ts`.
D10: o trilho **não** saiu do `shell/`, porque a `/sacola` exibe `cart.upsell` vindo do `shell/` na
primeira pintura (`app.vue:32`, `pages/sacola.vue:302`). Pela regra do dono, parou aí (D31).

---

## D-016 · Pix real se ensaia antes da virada

- **Estado:** `DECIDIDA` · **Dono:** Pablo (produto) · **Data:** 2026-10-01 · **revisar_em:** 2026-10-15

**Decisão do dono.** Efí, Stripe e Focus são as últimas chaves a **ligar**, não as últimas a
**ensaiar**. O botão público de quitar o próprio pedido (Pix simulado, D-006) não fecha hoje, mas
o ensaio do Pix real (`payment_efi` com `EFI_SANDBOX=true` + `SHOPMAN_EXPOSE_MOCK_CAPTURE=false`,
que fecha o botão por construção) tem de acontecer ANTES da virada, junto da rotação do
`EFI_WEBHOOK_TOKEN` (D22).

**Prova.** Item no `docs/runbooks/go-live-preflight.md` §4 e regra de parada no
`docs/runbooks/go-live-cutover.md` §0 (PR #1336, mergeado).

---

## D-017 · Escopo do go-live: fora só Marketing e B.I.

- **Estado:** `SUPERSEDIDA` por D-035 (só no ponto do Concierge; o resto do escopo foi repetido lá) · **Dono:** Pablo (produto) · **Data:** 2026-10-01

**Decisão do dono.** A proposta de corte (#1336, D28), que deixava fora entrega própria, WhatsApp
conversacional, catálogos externos e media persistente, foi **recusada**. Ficam fora do go-live só
**Marketing** e **B.I.** Entra todo o resto, explicitamente a **entrega por parceiro** (TaOn/Machine,
`shopman/shop/adapters/courier_machine.py`) e o **Concierge**, com a razão do dono: "a equipe está
defasada e a triagem das mensagens será muito útil". O Concierge é a interface conversacional da loja
online (visão no `docs/plans/WHATSAPP-CONCIERGE-PLAN.md`); a triagem é proposta na D32.

**Prova.** PR #1344: `docs/plans/GO-LIVE-SCOPE-CUT-PROPOSTA.md` (decisão com custo e dependência
externa de cada frente que voltou), `docs/plans/PRODUCT-V1-SCOPE-BACKLOG.md` (regra do go-live),
`docs/plans/WHATSAPP-CONCIERGE-PLAN.md` (visão, fases, distância, checklist para ligar).

---

## D-018 · Triagem do Concierge aprovada

- **Estado:** `EXECUTADA` · **Dono:** Pablo (produto) · **Data:** 2026-10-02

**Decisão do dono.** *"aprovo a triagem"*: a proposta da D32 (opção 1, triagem completa), sem
redesenho. Toda mensagem recebe uma das 12 intenções aprovadas em 23/09
(`shopman/storefront/concierge/intent_pilot.py`, `DEFAULT_INTENTS`) e uma urgência (agora, hoje,
pode esperar). O Concierge responde sozinho horário e entrega, como funciona a casa, produto sem
alergia, status do pedido e pedido simples (fase 1: com o link da loja). Escalam sempre para uma
pessoa: pedido de pessoa, reclamação, alergia, encomenda especial e o pedido que o chat não fecha.
Vaga, parceria e fornecedor vão para a "outra mesa", no Admin, sem acordar o balcão. O operador vê
um cartão com intenção, urgência e resumo de uma ou duas linhas no sino do Gestor de pedidos.

**Prova.** PR #1347: `shopman/storefront/concierge/triage.py` (tabela, regra local, modelo
opcional, resumo), ligado no turno em `shopman/storefront/concierge/service.py` (`run_turn`),
cartão `concierge_handoff` no público de pedidos (`shopman/backstage/models/alerts.py`,
`ORDER_TYPES`) e `concierge_other_desk` na operação geral; filtro "triagem" no Admin da conversa;
system check `SHOPMAN_W022`/`SHOPMAN_W023` e `manage.py concierge_check` (`shopman/storefront/checks.py`).
Testes em `shopman/storefront/tests/test_concierge_triage.py`. Ligar continua sendo do dono, no
painel, pela sequência do `docs/plans/WHATSAPP-CONCIERGE-PLAN.md`.

**Ajuste do dono, 03/10/2026: glúten saiu da lista sensível.** A pergunta que é SÓ de glúten
(glúten, trigo como restrição, doença celíaca) a Concierge responde sozinha, porque a resposta é
categórica: a casa usa farinha de trigo em tudo o que assa e não tem nada sem glúten. A resposta é
o aviso de produção compartilhada da casa (`Shop.food_safety_notice`, o mesmo da página de cada
produto), mais os alérgenos declarados do produto citado; nenhum texto próprio da Concierge, então
o gestor edita no Admin e as duas superfícies mudam juntas. Glúten junto de outra alergia, outras
alergias, reclamação, pedido de pessoa e casa sem aviso cadastrado seguem para a equipe.
Registro em `docs/coordination/ROUNDS/OBS0310-H-concierge-gluten.md`.

**Ajuste do dono, 03/10/2026 (mesmo dia): TODAS as perguntas de alergia e alérgeno.** A Concierge
responde sozinha qualquer pergunta de alérgeno, não só glúten, pela mesma fonte única: o aviso de
produção compartilhada da casa (que cobre glúten e traços de leite, ovos, castanha-do-brasil,
castanha de caju, gergelim e pimenta-do-reino) mais os alérgenos declarados do produto citado, e
sempre termina oferecendo a equipe para alergia grave (copy `CONCIERGE_ALLERGY_TEAM_OFFER`,
editável em Copy Omotenashi; "sim" logo depois chama a equipe). "Glúten + outra alergia" agora é
respondido inteiro. Regras de segurança: nunca afirma ausência de alérgeno; produto sem alérgeno
declarado não é apresentado como seguro (a linha dele diz que vale o aviso, pode conter traços);
nada é listado como "pode comer"; alergia sem dizer a quê recebe a pergunta "a quê?" (e, se a
resposta ainda não disser, vai para a equipe); alérgeno de que nenhuma das duas fontes fala
(soja, amendoim, hoje) e restrição que não é alérgeno (vegano, diabetes) vão para a equipe, porque
responder só com o aviso deixaria deduzir uma ausência que ninguém afirmou; reação alérgica ou
pessoa passando mal é reclamação, equipe, sempre; casa sem aviso cadastrado, equipe. Código em
`shopman/storefront/concierge/allergens.py`; registro em
`docs/coordination/ROUNDS/OBS0310-I-concierge-alergenos.md`.

---

## D-019 · Botão do `link_pagamento_enviado` vai para a tela do pedido

- **Estado:** `DECIDIDA` · **Dono:** Pablo (produto) · **Data:** 2026-10-02 · **revisar_em:** 2026-10-15

**Decisão do dono.** "Se a página do pedido mostrar o link de cobrança, aplique o botão apontando para
`/pedido/{{order_ref}}`." Ela mostra: para `method == "link"` a tela trata como checkout hospedado
(`surfaces/storefront-nuxt/app/presentation/payment.ts:15-16`) e desenha "Pagar com cartão" com
`href=checkout_url` (`PaymentBlock.vue:53-62`). Motivo: a Meta exige domínio fixo com variável no fim, e
o link do Stripe termina em `#…`.

**Prova.** PR #1346 (documento dos modelos e contrato de campos); modelo enviado à Meta em 01/10 com
`https://www.nelsonboulangerie.com.br/pedido/` + `order_ref`.

---

## D-020 · `SHOPMAN_COURIER_ADAPTER` fora do arquivo do spec; interruptor pelo painel

- **Estado:** `EXECUTADA` · **Dono:** Pablo · **Data:** 2026-10-02 · **revisar_em:** —

**Decisão do dono.** Aprovado o desvio: o interruptor não entra em `.do/app.alpha-subdomains.yaml`
(aplicado sem credenciais, o `check --deploy` reprova com `SHOPMAN_E011`); um teste impede a volta. O
dono criou no painel as quatro credenciais `MACHINE_*` (SECRET) e, depois do #1348 no ar, o
`SHOPMAN_COURIER_ADAPTER`. Usuário da API: o login Gestor da empresa no painel (não há seção "Machine
API" no painel da empresa nem usuário novo). Ressalva: se a senha desse login mudar, a entrega para.
**Atualização 13/10/2026:** o dono afirma que já existe um usuário de API (integração) na TaOn; a
integração usa esse usuário, não o login Gestor. O spec do alpha guarda `MACHINE_API_USER` como
`SECRET` (não legível); a conferência é o passo 0 da corrida de prova
(`docs/runbooks/courier-machine-homologacao.md`).

**Prova.** PR #1345 (spec e drift), PR #1348 (User-Agent; sem ele a borda da Machine devolve 403 a
toda chamada); deploys `fd5c3921` e `227a0acb` ACTIVE com `/health/ready/` 200; drift `[OK]`.
Ensaio só de leitura em produção (cotação R$ 8,00, 11 min, 3,43 km; `listarWebhook` vazio): a TaOn não
tem chave de homologação e o dono vetou chamada completa (02/10).

---

## D-021 · Ensaio de restauração pelo painel, sem token temporário

- **Estado:** `EXECUTADA` · **Dono:** Pablo · **Data:** 2026-10-01 · **revisar_em:** —

**Decisão do dono.** Nada de token temporário: o fork é dele, no painel. Feito: cluster
`shopman-staging-postgres-oct-1-backup`, cerca de 7 min, 191 tabelas conferidas, 0 migração pendente;
apagado pelo dono no mesmo dia.

**Prova.** `docs/runbooks/backup-e-restore.md` §1b; item do `go-live-preflight.md` marcado.

---

## D-022 · Token do `doctl` rotacionado

- **Estado:** `EXECUTADA` · **Dono:** Pablo · **Data:** 2026-10-01 · **revisar_em:** 2026-11-25

**Decisão do dono.** O `shopman-spec-update` (vazado numa auditoria; pode reescrever o spec) foi
substituído por `shopman-do-app-admin-2026-10`, mesmos 8 escopos, e apagado. **Expira em 2 meses**:
renovar antes do fim de novembro.

**Prova.** `doctl auth init` com "Validating token... ✔"; `apps list` OK;
`check_do_spec_drift.py --context shopman-do-app-admin` → `[OK] spec_drift`; o antigo some da lista do
painel.

---

## D-023 · Textos novos de seis modelos do WhatsApp

- **Estado:** `DECIDIDA` · **Dono:** Pablo (produto) · **Data:** 2026-10-02 · **revisar_em:** 2026-10-15

**Decisão do dono.** "Aprovo pedido_em_preparo e pagamento_falhou e pontos_fidelidade como mostrou"
(os de 25/09 eram recusados pelo ManyChat por formato). E três versões sem o tom que a Meta lê como
Marketing (ela reclassificou `pedido_entregue`, `fila_vaga_disponivel` e `produto_chegou`):
`pedido_entregue_v2` ("OK"), `fila_vaga_disponivel_v2` (opção 1; "Você está na fila" é a fermata, o
"aguardando confirmação") e `produto_chegou_v2` (texto do próprio dono: "Oi, {{1}}! Você pediu para
avisar: {{2}} já está disponível."). Botões no padrão dos aprovados. Os três errados se apagam quando
os `_v2` forem aprovados; o nome `_v2` fica (o código liga evento a flow, não a nome de modelo).

**Prova.** `docs/reference/whatsapp-templates-meta.md` (corpos marcados "aprovado pelo dono em
02/10/2026"); envio no ManyChat registrado no HANDOFF.

---

## D-024 · Dependabot do grupo `python-runtime` fechado (#1340)

- **Estado:** `EXECUTADA` · **Dono:** coordenador noturno · **Data:** 2026-10-02 · **revisar_em:** —

**Decisão.** Fechar o #1340: reprova por construção. `pydantic==2.13.5` (constraints.txt:116) exige
`pydantic_core==2.46.5` exato, e `django-unfold 0.108` fura o teto deliberado `<0.108`
(pyproject.toml:36), que o gate do Admin confere contra o inventário. Os outros 11 pacotes voltam no
próximo ciclo do Dependabot. Subir o Unfold é WP própria (issue #574).

**Prova.** Run 36872235671: `ResolutionImpossible`; comentário de fechamento no #1340.

---

## D-025 · Drafts #1220 a #1223 fechados; três branches locais já no `main` apagadas

- **Estado:** `EXECUTADA` · **Dono:** coordenador noturno · **Data:** 2026-10-02 · **revisar_em:** —

**Decisão.** #1220 superado pelo #1233; #1221 e #1222 pelo #1231 (e #1246); #1223 fechado com o
conteúdo único preservado no branch remoto `codex/root-local-docs-recovery-20260928` (o
`WHATSAPP-LOGIN-UX-PLAN.md` propõe SMS principal, contra a decisão vigente de WhatsApp primário). As
branches locais `codex/storefront-focus-ruler-20260928`, `codex/wp-checkout-map-confirmation-20260928`
e `codex/pos-orders-ux-before-evidence` foram apagadas: `git cherry` deu "-" em todos os commits
(equivalentes no `main`: 1fe545b69, 5627bb6e2, d79e0eeb5, 31cbb4df9, 7cbcee349). Nenhuma branch remota
apagada. `codex/print-layouts-20260912` fica: já triada no #1120 (DANFE entrou pelo #1227; o redesign
visual espera aprovação visual do dono).

**Prova.** Comentários de fechamento nos PRs; `git cherry` registrado acima.

---

## D-026 · Drift do spec em `[FAIL]` por `SHOPMAN_COURIER_ADAPTER` é o desenho do D-020

- **Estado:** `SUPERADA` (10/10, PR #1633: a chave entrou no arquivo com o valor do vivo) · **Dono:** coordenador noturno · **Data:** 2026-10-02 · **revisar_em:** —

**Decisão.** Não declarar exceção no `check_do_spec_drift.py`. Com o interruptor ligado no painel e
fora do arquivo (D-020), o drift acusa `[FAIL]` só nessa chave, e é o que o teste exige
(`shopman/shop/tests/test_do_spec_drift_check.py:99-103`): um `apps update --spec` com o arquivo de
hoje DESLIGARIA a entrega por parceiro. O HANDOFF dizia `[OK]`, que valia antes de o dono ligar a
chave. Regra: nenhum `apps update --spec` sem repor a chave à mão.

**Prova.** `check_do_spec_drift.py --context shopman-do-app-admin` em 02/10: `[FAIL]` com uma única
divergência, `SHOPMAN_COURIER_ADAPTER` só no vivo (relatório da Frente 3 deste turno).

---

## D-027 · `npm audit` vermelho pelo `node-forge`: esperar a correção upstream

- **Estado:** `DECIDIDA` · **Dono:** coordenador noturno · **Data:** 2026-10-02 · **revisar_em:** quando sair `node-forge` > 1.4.0

**Decisão.** Não silenciar a auditoria nem criar mecanismo de exceção novo. O job "Marketing — cadeia
completa" (não está entre os 23 obrigatórios de `.github/required-status-checks.json`) fica vermelho
no passo "Audit operator-kit supply chain" até o `node-forge` publicar correção. Não há para onde
subir: a cadeia `nuxt` → `@nuxt/cli` 3.37.0 → `listhen` 1.10.1 → `node-forge` 1.4.0 já está na última
versão, e o `fixAvailable` do npm é rebaixar o Nuxt de major (proibido em
`docs/plans/NUXT-45-MIGRATION-PLAN.md:343`).

**Prova.** Run 36944715176 (PR #1358): 7 high, todas GHSA-86w9-cpqp-85rv (`<= 1.4.0`,
`first_patched_version: None` na API de advisories); `npm view node-forge versions` termina em 1.4.0.

**Reconfirmada em 2026-10-02 pelo dono, com o risco medido.** Nada mudou no upstream (`node-forge` 1.4.0,
`listhen` 1.10.1, `@nuxt/cli` 3.37.0 e `nuxt` 4.5.2 seguem os últimos; `overrides` não tem para onde
apontar). O pacote não chega ao ar: `npm run build` do Marketing gera um `.output` sem `node-forge` nem
`listhen`, e `surfaces/Dockerfile.operator-group` copia só o `.output` de cada app para a imagem. O alerta
vive no servidor de desenvolvimento local. A alternativa de auditar só o que vai ao ar (exceção com
prazo, ou auditoria do `.output`) foi oferecida e recusada: o vermelho fica até sair o 1.4.1.

---

## D-028 · Jev aprovado no comparador de intenções (D36)

- **Estado:** `DECIDIDA` · **Dono:** Pablo · **Data:** 2026-10-02 · **revisar_em:** quando se discutir o Jev fora do comparador

**Decisão.** O texto redigido das mensagens dos clientes pode ir ao Jev (TypeSafe) no comparador de
intenções do Concierge. Foi o dono quem quis: pôs a `JEV_API_KEY` e o `typesafe` na
`SHOPMAN_INTENT_PILOT_PROVIDERS_APPROVED` no painel e rodou o teste. Na palavra dele: o Jev teve
desempenho equivalente aos LLMs, e será mais rápido e mais barato.

**O que isto NÃO decide.** O Jev continua só no comparador. Trocar quem classifica em produção
(hoje a regra local, `triage.py`/`handoff.py`) é outra decisão, ainda não tomada.

**Prova.** Drift do spec em 02/10 (as duas chaves só no vivo); #1373 (as 44 chamadas ao Jev no
alpha, e o formato da API corrigido).


---

## D-029 · A loja vira produção no PRÓPRIO app vivo, no mesmo banco (B1)

- **Estado:** `DECIDIDA` · **Dono:** Pablo (produto) · **Data:** 2026-10-10 · **revisar_em:** 2026-10-24

**Decisão do dono** (painel de go-live, B1 = 1). A virada acontece no app `shopman-nelson`, no
cluster `shopman-staging-postgres` que ele já usa: apagar os pedidos sintéticos, carregar os dados
reais e virar as chaves. Nada de app nem de banco novo de produção. Razão: o app vivo já atende
`www.`, `api.`, `admin.` e os apps de operador, a restauração foi ensaiada nesse banco (D-021) e o
custo é zero; app novo refaria domínios, segredos e webhooks.

**Consequência.** O `.do/app.subdomains.yaml` deixa de ser caminho de virada: os bancos que ele
anexa (`shopman-headless-postgres`, `shopman-headless-cache`) não existem, e ficam anotados no
próprio arquivo como referência morta. O nome `staging` do cluster é só nome; o ambiente é decidido
pelas chaves do spec (`SHOPMAN_ENVIRONMENT` e as demais do delta do dia D).

**Prova.** `doctl databases list` em 10/10 (só `shopman-staging-postgres` e
`shopman-staging-cache`); matriz `docs/plans/GO-LIVE-READINESS-PLAN.md` e
`docs/runbooks/go-live-cutover.md` §0a, no PR desta frente (`claude/golive-matriz-em-dia`).

---

## D-030 · Sem data fixa: vira quando a matriz fechar (B2)

- **Estado:** `DECIDIDA` · **Dono:** Pablo (produto) · **Data:** 2026-10-10 · **revisar_em:** 2026-10-24

**Decisão do dono** (B2 = 2). Não há data alvo. A virada acontece quando todas as linhas aplicáveis
da matriz canônica estiverem `VERIFICADO` ou `N/A`, nos degraus do runbook de cutover (canário
autorizado, GO limitado, expansão por nova decisão). A recomendação de data fixa com canário de um
foi recusada.

**Prova.** Linha "Data e degraus da virada" da matriz, no PR desta frente.

---

## D-031 · Ensaiar o Pix real (Efí sandbox) no app vivo já nesta semana (B3)

- **Estado:** `DECIDIDA` · **Dono:** Pablo (produto) · **Data:** 2026-10-10 · **revisar_em:** 2026-10-17

**Decisão do dono** (B3 = 1). Executa a D-016 agora: Pix em `payment_efi` com `EFI_SANDBOX=true` e
`SHOPMAN_EXPOSE_MOCK_CAPTURE=false` (o botão público de simular pagamento fecha por construção), um
Pix de sandbox cobrado, webhook recebido, pedido pago pelo caminho real. Junto: rotacionar o
`EFI_WEBHOOK_TOKEN`. Outra frente executa. Supersede a D-006 (manter o Pix simulado mais um pouco).

**Prova.** A preencher pela frente que executar (deployment, run do smoke e o pedido pago).

---

## D-032 · Sessão curta com o dono nesta semana (B4)

- **Estado:** `DECIDIDA` · **Dono:** Pablo (operação) · **Data:** 2026-10-10 · **revisar_em:** 2026-10-17

**Decisão do dono** (B4 = 1). Uns 20 minutos, no Chrome dele, nesta semana: trocar a senha do admin
e criar o PIN; cadastrar o 2FA (só depois disso `SHOPMAN_ADMIN_REQUIRE_2FA` pode ligar, senão o
Admin tranca); um login de cliente na loja (fecha o smoke de alertas de login, #1251); um login por
SMS para provar a chave nova da Comtele.

**Prova.** A preencher depois da sessão.

---

## D-033 · Bucket R2: sim, mas não agora (B8)

- **Estado:** `ADIADA` · **Dono:** Pablo (operação) · **Data:** 2026-10-10 · **revisar_em:** 2027-01-15

**Decisão do dono** (B8). O bucket e o token do R2 (D-010, `docs/runbooks/r2-passo-a-passo-do-dono.md`)
serão criados, mas não agora; fica com ele. Até lá, sem `R2_*` no spec, arquivo enviado pelo usuário
continua sumindo no próximo deploy, e a linha "Arquivos de usuário (R2)" da matriz segue
`BLOQUEADO`.

**Prova.** `doctl apps spec get` em 10/10: nenhuma variável `R2_*`.

**Revisão de 26/12/2026** (a de 24/10 venceu sem ser feita). Segue adiada e não segura a abertura do
PDV. O que mudou:
- nenhum arquivo se perdeu: nenhum registro do alpha aponta para o disco do servidor;
- sem o bucket, o envio de foto é recusado na hora, e a tela diz que ela não foi guardada (DEV-2026-1688);
- com o bucket, a foto pública ganha endereço fixo na loja, que não vence, e o bucket segue fechado
  (DEV-2026-1691). Provado com um bucket simulado.

Falta só o gesto do dono: criar o bucket e a chave (passos no runbook). Custo conferido em 26/12: grátis
até 10 GB por mês.

---

## D-034 · Arquivar é o estado indefinido dos cadastros

- **Estado:** `EM_EXECUCAO` · **Dono:** Pablo (produto) · **Data:** 2026-10-19 · **revisar_em:** ao concluir a ordem ARQUIVAR

**Decisão do dono.** `is_active=False` se chama **Arquivar** em todo o sistema; o gesto é
Arquivar/Desarquivar e o estado é Arquivado. O registro arquivado sai das listagens padrão e só
aparece quando o filtro explícito de arquivados é pedido. Para produto, arquivar não altera
`is_published` nem `is_sellable`, mas impede venda e exposição enquanto durar o arquivamento;
desarquivar devolve os dois estados exatamente como estavam. `offerman.Product` recebe
`is_active`, e `craftsman.RecipeBook.is_archived` será alinhado para `is_active`.

**Prova.** Execução iniciada no PR #1945, Frente A da ordem arquivada em
`docs/coordination/ORDERS/2026-10-19-arquivar.md`.

---

## D-035 · Escopo do go-live: o Concierge pode ficar para depois

- **Estado:** `DECIDIDA` · **Dono:** Pablo (produto) · **Data:** 2026-11-10 · **revisar_em:** 2026-11-24

**Decisão do dono.** Perguntado se o Concierge entra no go-live (D-017) ou vem depois (premissa
da auditoria do reset arquitetural), respondeu: *"Pode ser depois."* O Concierge deixa de ser
linha que segura a tag `go-live-v1`. O resto do escopo da D-017 segue igual: ficam fora
**Marketing**, **B.I.** e agora o **Concierge**; entram iFood, entrega por parceiro
(TaOn/Machine) e fiscal.

**O que isto não muda.** O código do Concierge fica no `main` como está, e o modo `assist`
liberado para um contato (D-018) não é desligado por esta decisão. O ManyChat continua no
go-live como canal de OTP e de avisos, que usam o mesmo resolvedor
(`packages/guestman/shopman/guestman/contrib/manychat/resolver.py`).

**Fonte.** `docs/reports/2026-11-10-auditoria-reset-arquitetural.md`, seção 16 (decisões do dono).

---

## D-036 · Trocar kernel por sistema externo: propriedade desejável, sem prazo

- **Estado:** `DECIDIDA` · **Dono:** Pablo (produto) · **Data:** 2026-11-10 · **revisar_em:** quando existir um segundo provider real contratado para estoque, pedido, caixa ou pagamento

**Decisão do dono.** Substituir um kernel de `packages/*` por ERP, planilha ou outro sistema é
propriedade que o desenho quer preservar, **sem prazo**. Não é objetivo datado.

**Consequência.** Não nasce Protocol na frente de estoque, pedido, caixa ou pagamento enquanto
não houver segunda implementação real (ADR-001). O que se faz agora é o pré-requisito de
qualquer troca futura: toda escrita em model de kernel passa pelos services do kernel
(fachada fechada, garantida por lint) e as garantias viram suíte de contrato em Postgres.
Ports de borda (pagamento, fiscal, entregador, notificação, catálogo) e os pontos em que o
kernel chama para fora seguem como estão.

**Fonte.** `docs/reports/2026-11-10-auditoria-reset-arquitetural.md`, seções 7 e 17.

---

## D-037 · `FiscalDocument` nasce antes da primeira NFC-e real

- **Estado:** `DECIDIDA` · **Dono:** Pablo (produto) · execução: engenharia · **Data:** 2026-11-10 · **revisar_em:** 2026-11-24

**Decisão do dono.** *"Antes, claro."* O documento fiscal ganha tabela própria no `fiscalman`
como registro de autoridade antes da tag `go-live-v1`. Hoje ele são chaves `nfce_*` em
`Order.data` (`shopman/shop/handlers/fiscal.py`), e o `fiscalman` não tem model.

**Por quê.** Antes da tag não há backfill: os pedidos do ambiente vivo são sintéticos e são
apagados na virada (D-029). Depois da tag seria backfill de nota fiscal real, em produção e
sem ensaio (ADR-043).

**Fonte.** `docs/reports/2026-11-10-auditoria-reset-arquitetural.md`, seções 5 e 12 (item 11).

---

## D-038 · Reparos estruturais que seguram a tag: só três, pelo menor tempo

- **Estado:** `DECIDIDA` · **Dono:** Pablo (produto), que delegou o corte à coordenação da auditoria · **Data:** 2026-11-10 · **revisar_em:** 2026-11-24

**Decisão.** O dono quer o go-live *"no menor tempo possível"* e delegou a escolha do que
bloqueia. Entram na [matriz canônica](../plans/GO-LIVE-READINESS-PLAN.md) como linhas que
seguram a tag só os três reparos que não se recuperam depois dela:

1. **Pacote de dias** (até 5 dias): recibo de compra com idempotência permanente, catracas de
   nascimento, reserva com validade no lugar do lock de sessão do ManyChat, fidelidade e
   fechamento lendo o total vigente, timeout na captura Stripe, remoção dos três ports mortos.
2. **`FiscalDocument`** (D-037).
3. **Carimbo dos fatos, só as colunas:** ator tipado, dispositivo, correlação e causa em
   `OrderEvent`, `Move`, `PaymentTransaction`, `WorkOrderEvent` e `Directive`, anuláveis e
   sem trocar leitores.

**Não seguram a tag** e entram se der tempo: os 12 pontos que gravam `Order.data` sem trava,
o índice das decisões que vivem em comentário e a suíte dos 8 cenários de dinheiro e estoque.
Risco aceito: esses 12 pontos entram em produção como estão; a perda provável é de evidência
no JSON, não de dinheiro, e isso é leitura de código, não foi reproduzido.

**Fora antes da tag:** mudança de `app_label` ou de permissão, movimento de símbolo que teste
intercepta por caminho, `lock_timeout` global, corte do histórico de migrations.

**Fonte.** `docs/reports/2026-11-10-auditoria-reset-arquitetural.md`, seções 12 a 14 e 16.

---

## D-039 · ID3A: DeepSeek por padrão, tetos de gasto e freio antes da tag

- **Estado:** `DECIDIDA` · **Dono:** Pablo (produto) · **Data:** 2026-11-12 · **revisar_em:** 2026-12-12

**Decisão do dono**, respondendo às cinco perguntas do [ID3A-PLAN](../plans/ID3A-PLAN.md) (#2311):

1. *"A princípio, Deepseek. Mas deve ser flexível, via configuração pelo Admin!"* A DeepSeek é o
   provedor padrão de dado público e do texto redigido do Suporte. A troca por tarefa é
   configuração (Admin → Conexões de IA e rotas), nunca código. Mensagem de cliente não vai à
   DeepSeek sem nova decisão.
2. Tetos aprovados: US$ 3/dia por loja, US$ 0,50/dia na triagem do Suporte, US$ 1/dia no resumo,
   teto de código de US$ 20/dia.
3. A chave nova entra pelo Admin (Conexões de IA); não há chave utilizável hoje.
4. Gabarito (decidido pela recomendação, delegado): a triagem do gerente é o rótulo; até 150
   chamados redigidos ficam no banco da loja por 12 meses para reteste.
5. O medidor e freio da porta de IA (E1) entra **antes** da tag `go-live-v1`, sem segurá-la.

**Fonte.** Conversa de 12/11/2026; PR #2311.

---

## D-040 · Concierge: leitura por Jev e DeepSeek, pedido na conversa e o que fica de fora

- **Estado:** `DECIDIDA` · **Dono:** Pablo (produto) · **Data:** 2026-11-16 · **revisar_em:** 2026-12-16

**Decisão do dono**, respondendo às perguntas do
[CONCIERGE-PLANO-DE-ACAO](../plans/completed/CONCIERGE-PLANO-DE-ACAO.md) (#2486, DEV-2026-027):

1. Sem chave da Anthropic para a Concierge: *"Pretendo associar JEV a algum outro modelo mais
   barato, como DeepSeek v4 Pro."* A leitura das mensagens passa a ser Jev mais DeepSeek.
2. A mensagem do cliente, **já redigida** (sem documento, telefone, e-mail, endereço, cartão nem
   detalhe de saúde), pode ir à DeepSeek e ao Jev, com as duas declaradas em `/privacidade`, e
   uma rodada de placar de até US$ 2 está autorizada: *"OK"*. **Isto muda o item 1 da D-039**,
   que dizia "mensagem de cliente não vai à DeepSeek sem nova decisão": esta é a nova decisão. O
   cofre de pseudônimos (E10 do ID3A) deixa de ser pré-requisito da Concierge.
3. A IA não reescreve a resposta da casa: *"Não deve reescrever (a não ser que essa necessidade
   seja 'provada')."*
4. No lugar do "vale para todo mundo": *"Melhor seria dar opção de 'Converter/promover a tópico
   das perguntas frequentes (FAQ)', com sugestão por IA para generalizar."* O rascunho só vale
   depois de publicado no Admin.
5. Prazos do "não sei, vou verificar": 10 e 30 minutos, *"configurável via admin"*.
6. Pedido na conversa: *"idealmente, quero que a Concierge consiga montar o pedido do cliente NA
   CONVERSA, interagindo com dados reais, via projections ou o que seja."* Entra no plano como
   pacotes próprios, depois que as respostas estiverem com clientes.
7. Abertura: um grupo de até 20 contatos escolhidos por ele, por uma semana, depois todos.

8. Responder o cliente depois de 24 horas: *"Quero a mensagem"*. A casa submete à Meta uma
   mensagem aprovada para avisar que a equipe respondeu; o texto passa pelo dono antes de ir.

**O que isto NÃO decide.** A troca do "sim" por uma confirmação com código no resumo do pedido,
que o pacote da autoridade de compra vai propor: se mudar o que o cliente digita, volta ao dono
com a frase. E o texto da mensagem aprovada, que ele aprova antes da submissão.

**Fonte.** Conversa de 16/11/2026; PR #2486.

**Adendo de 21/11/2026 · contexto no Jev.** Perguntado se o Jev pode ler a mensagem com o
contexto da conversa, o dono respondeu: *"desde que seguro perante LGPD, sim."* As condições,
fixadas pela coordenação no mesmo dia, e cumpridas em `triage.house_line`:

- vai **só a última fala da casa** (nada do histórico além dela), pelo mesmo redator da fala do
  cliente (`redact_observation_text`: nome, telefone, e-mail, documento, endereço, código de
  pedido longo), e ainda sem o código curto do pedido ("pedido W29") e sem valores em reais;
- vai ao Jev (TypeSafe), no estado do pedido, para entender a mensagem; a DeepSeek continua
  recebendo o que já recebia;
- a frase de `/privacidade` diz isso (`privacy_inventory.AI_USES`, propósito `decision`).

O ref do produto em foco, que as condições permitiam, não foi mandado: o ganho medido não pediu.

**Adendo de 24/11/2026 · uma leitura por turno; uma segunda chamada só para verificar conflito.** O
desenho da leitura com contexto ([ADR-051](../decisions/adr-051-leitura-com-contexto.md)), aprovado
pelo dono em 24/11 depois do ensaio no ar, põe um verificador com o contexto da conversa nos turnos em
que a leitura não responde à pergunta no ar nem muda de assunto, ou em que o Jev e a IA discordam. A
coordenação confirmou no mesmo dia: *"max_model_calls=2 na Nice (leitor 1 + verificador só em
conflito). É o desenho que o dono aprovou, e ele disse que o custo está confortável."* A regra da P04
passa a ser: **uma leitura pela IA por turno; uma segunda chamada só para verificar conflito**
(`profile.MODEL_CALLS_PER_TURN` = 1 e `ADJUDICATIONS_PER_TURN` = 1). O gasto segue pelo freio da casa.

## D-041 · PDV: encomenda acima do plano, sem plano, a pagar na retirada e o que a Caixa vê

- **Estado:** `DECIDIDA` · **Dono:** Pablo (produto) · **Data:** 2026-11-16 · **revisar_em:** 2026-12-16

**Decisão do dono**, respondendo às perguntas do
[EXCELENCIA-PDV-PLANO](../plans/EXCELENCIA-PDV-PLANO.md) (#2557, DEV-2026-028):

1. Encomenda acima da fornada planejada da data: *"2"*. Bloqueia acima do plano e só o gerente
   libera.
2. Encomenda para data ainda sem plano de produção, liberar no PDV como pedido à Produção:
   *"Sim"*.
3. Encomenda de outro dia "a pagar na retirada", sem sinal: *"2. KISS"*. A opção some; vale a
   regra de 28/08, "encomenda cobra antes".
4. A Caixa vê o faturamento do dia e as somas de encomendas: *"Não, por óbvio! Porque a
   pergunta, se temos contagem de fechamento do Caixa às cegas?!!?"* Decorre da D-004 e não
   precisava de pergunta.
5. "Nova venda" cai direto na grade da próxima comanda livre: *"Sim"*.

Na mesma conversa, sobre o diálogo "Receber e entregar" da aba Encomendas: *"precisamos dessa
janela para dizer forma de pagamento/troco etc??? Já não temos mecanismo pra isso??? Porque
duplicaríamos???"* O recebimento do saldo passa a usar a tela de Pagamento do PDV (WP-E5).

**O que isto NÃO decide.** O teto a partir do qual o gerente libera a encomenda acima do plano
(hoje: qualquer excedente), e como a Produção responde ao pedido de data sem plano (fronteira
F2, #2559).

**Fonte.** Conversa de 16/11/2026; PR #2557.

## D-042 · Produção: lote que rende menos, data sem lote, falta de insumo, etapas e o "Separado"

- **Estado:** `DECIDIDA` · **Dono:** Pablo (produto) · **Data:** 2026-11-23 · **revisar_em:** 2026-12-23

**Decisão do dono**, respondendo às perguntas do
[EXCELENCIA-PRODUCAO-PLANO](../plans/EXCELENCIA-PRODUCAO-PLANO.md) (#3367, DEV-2026-079). Para
as quatro primeiras ele disse *"No mais, aceito as sugestões"*, e todas ficaram como o plano
recomendava:

1. O lote que rendeu menos que o encomendado **fecha com o número verdadeiro**, o pão entra no
   estoque e as encomendas que ficaram sem pão vão para "Promessa em risco" no Gestor (WP-F06).
2. Encomenda para data sem lote (o que a D-041 deixou em aberto): **a Produção só planeja**. O
   pedido aparece no Planejamento da data com "Planejar N", e quem fala com o cliente é o
   Gestor (WP-F13).
3. O lote com falta de insumo **fecha com a autorização da Gerente ou do Dono**, escolhidos da
   lista e assinando com o próprio PIN (WP-F11).
4. As etapas da receita no lote aberto (#2385) **não serão feitas**. Vale a decisão de 16/09:
   etapa não é fluxo obrigatório, e o timer é ferramenta livre.
5. O "Separado" da Preparação **é gravado no servidor e vale para a bancada inteira** (WP-F09):
   *"Sim, óbvio! No servidor, sempre! Não precisava nem ter perguntado!"*

**A regra que o item 5 deixa.** Estado de trabalho que mais de uma pessoa ou dispositivo divide
(marca de conferência, progresso, "já feito") mora no servidor. Guardar esse estado no
`localStorage` do dispositivo é defeito, e não se pergunta ao dono. O `localStorage` fica só
para preferência de quem está diante da tela (filtro, aba lembrada, seção recolhida).

**Fonte.** Conversa de 23/11/2026; PR #3367.

## D-043 · Concierge: item indisponível diz "indisponível" e oferece UMA alternativa relevante

- **Estado:** `DECIDIDA` · **Dono:** Pablo (produto) · **Data:** 2026-11-30 · **revisar_em:** 2026-12-30

**Decisão do dono**, respondendo à pergunta da [meta-revisão](../research/2026-11-30-concierge-meta-revisao.md)
(DEV-2026-103). Quando o cliente pergunta "tem X?" e X está indisponível, a resposta diz que
está indisponível (sem motivo) e **oferece uma alternativa relevante**: *"Preferiria dar uma
sugestão, pra mim era óbvio. Omotenashi. Na vida real, é melhor tentar oferecer algo
(relevante, claro) do que simplesmente dizer 'não tem'."*

**Vale sobre a v2** (dono, 30/11: "a regra de hoje (D-043) vale sobre a v2!"): supera a
ressalva do experimento X5 da [v2](../research/INTELIGENCIA-COMERCIO-CONVERSACIONAL-v2.md) (11.5,
"para o cliente é só Indisponível") e a cláusula 5 das
[cláusulas pétreas](../research/2026-11-30-concierge-clausulas-petreas.md). O substituto
relevante é o comportamento padrão, não experimento. A v2 traz a nota de supersessão.

Uma primeira transmissão desta resposta chegou invertida ("só indisponível, sem alternativa");
o dono corrigiu na mesma conversa. Vale esta.

**Como fica no framework.**
1. **Relevante** quer dizer da mesma função do item pedido: pão por pão, nunca bebida por pão
   (o suco do replay de 30/11). Quem escolhe é o motor de substitutos, com portão de natureza e
   sabor e a regra da casa lida inteira (#3766). Sem alternativa relevante à venda agora, a
   resposta é só "indisponível": oferecer algo irrelevante é pior que não oferecer.
2. **Uma** alternativa, a melhor, e no máximo uma iniciativa não pedida por conversa
   (v2 §4.1). Recusa do cliente vale até ele mudar de ideia.
3. É o movimento `recommend`, elegível quando o item pedido está indisponível: o pedido do
   cliente é a necessidade declarada que o substituto atende (v2 §4.3, substituto (i)). O
   contrato da resposta (#3777) já aceita a iniciativa quando `recommend` é elegível; nenhum
   outro caminho oferece produto.
4. A próxima fornada continua só quando o cliente pergunta quando (decisão de 30/11, #3755).

**Fonte.** Conversa de 30/11/2026.

## D-044 · PDV: a diferença do caixa é só do dono, e o teto da tolerância cai para R$ 10

- **Estado:** `DECIDIDA` · **Dono:** Pablo (produto) · **Data:** 2026-11-30 · **revisar_em:** 2026-12-30

**Decisão do dono**, respondendo à #3759 (WP-E11, #3765, DEV-2026-102), trazida pela coordenação:

> "Fechamento às cegas, no nosso caso, é transparente APENAS para o dono OK. Gerente não vê,
> não confere. [...] Só o dono vê esse tipo de coisa, por enquanto. Deve ser configuravel,
> flexivel.. um dia poderemos alterar essa regra"

E, sobre a tolerância, depois de reabrir a questão e comparar com a régua de 04/10: *"0,5%,
teto R$ 10"*.

1. **Quem vê.** A diferença de cada turno fechado e o veredito da tolerância aparecem juntos, e
   só para o dono (`cashman.audit_shift`). A gerente não vê e não confere, nem depois de fechar.
   É configuração da loja no Admin (`Shop.defaults["pos"]["cash_difference_audience"]`, "Quem vê
   a diferença do caixa"): padrão "Só o dono"; a outra opção abre para quem fecha o dia. Soma,
   período e ranking seguem só com o dono, qualquer que seja a escolha.
2. **Tolerância.** Fica a régua de 04/10 (`Shop.defaults["pos"]["cash_tolerance"]`, em centavos):
   0,5% do dinheiro do dia, com piso de R$ 2 (`min_q = 200`). **O teto padrão cai de R$ 20 para
   R$ 10** (`max_q = 1000`). Os três números seguem editáveis no Admin.
3. **Aprender o desvio saudável.** Não agora: issue `ficou-de-fora` #3785 (lembrando que hoje as
   moedas não são contadas).

**Atualiza** a decisão de 04/10/2026 (teto de R$ 20) e substitui a instrução de 30/11 de que a
gerente veria a diferença (#3783, fechado sem merge).

**Fonte.** Conversa de 30/11/2026, trazida pela coordenação.

## D-045 · Concierge: o caminho antigo sai inteiro, sem sombra

- **Estado:** `DECIDIDA` · **Dono:** Pablo (produto) · **Data:** 2026-11-30 · **revisar_em:** 2026-12-30

**Decisão do dono**, respondendo à pergunta do [plano da reconstrução](../plans/completed/CONCIERGE-RECONSTRUCAO-PLANO.md)
(1 ou 2: corte direto ou uma semana em sombra): *"Sim, óbvio! Só o novo!!!!!!!! Nada de velho,
nada de confusão, nada de gambiarra!!!"*

Quando o motor do framework passar na bateria e nos cartões, o caminho antigo da Nice é
desligado de uma vez e o código dele é apagado (O7). Não há período em sombra nem queda para o
caminho antigo.

**Emendada em 29/12/2026** pela [ADR-054](../decisions/adr-054-emenda-constituicao-da-concierge.md):
quem atende no lugar do caminho antigo é o turno novo, não o motor do framework. O "só o novo"
continua.

**Fonte.** Conversa de 30/11/2026, pela coordenação.

## D-046 · Concierge: "tem X?" com X à venda confirma e oferece o próximo passo natural

- **Estado:** `DECIDIDA` · **Dono:** Pablo (produto) · **Data:** 2026-11-30 · **revisar_em:** 2026-12-30

**Decisão do dono**, respondendo à pergunta do plano da reconstrução (com preço, ou só "tem"):
*"No mundo real, a resposta mais adequada seria algo como 'Tem sim, você gostaria de quantos?'
ou 'Tem, sim, quer que eu reserve (um) pra você?' ... É tranquilo dizer o preço também, mas só
quis demonstrar que o gesto natural seria esse."*

A resposta confirma ("Tem, sim") e oferece o próximo passo natural sobre **o item pedido**:
quantos quer, ou reservar. O preço pode vir junto. Não é iniciativa comercial de outro produto
(a regra de uma iniciativa por conversa vale para alternativa e complemento, não para o passo
seguinte do que o cliente pediu). O experimento X4 da v2 ("oferecer para separar") vira
comportamento padrão.

**Fonte.** Conversa de 30/11/2026, pela coordenação.

## D-047 · Concierge: para o cliente é SEMPRE "não está disponível agora"

- **Estado:** `DECIDIDA` · **Dono:** Pablo (produto) · **Data:** 2026-12-02 · **revisar_em:** 2027-01-02

**Decisão do dono** (02/12/2026, depois do teste ao vivo com o Chausson oculto): *"para o cliente é
SEMPRE 'não está disponível agora', não importa o motivo! Já tinha solicitado isso, mas se perdeu..."*

O item da casa que não se vende agora (não cabe hoje, esgotado, pausado, oculto no cadastro, fora do
canal) tem UMA frase ao cliente: "“X” não está disponível agora.", sem motivo e sem preço, e a UMA
alternativa da mesma função (D-043) vale para qualquer motivo. "Não temos “X” no cardápio." fica só
para o que a casa não tem (nem arquivado). A regra R2 da Concierge conserta qualquer outra forma
(esgotado, acabou, indisponível, fora de venda). Substitui o "só Indisponível" da v2 11.5 como
palavra. Trava: `shopman/storefront/tests/test_concierge_nao_disponivel_agora.py`.

**Fonte.** Repassada pela sessão que conduz o teste com o dono, 02/12/2026 (DEV-2026-156).
