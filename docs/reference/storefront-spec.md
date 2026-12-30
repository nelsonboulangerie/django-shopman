# Storefront — SPEC (engenharia reversa do estado atual)

> **Vocabulário fechado da loja:** em [`suite-vocabulary.md`](suite-vocabulary.md) §5. A loja
> tem voz própria — diz **sacola** (nunca carrinho), **fornada** e **aparelho**, e nenhum
> desses três é o que as superfícies de operador dizem.

> **Como ler.** Esta spec foi escrita **a partir do código** (não do desejado): descreve o que o
> storefront **de fato entrega hoje**, no estado headless (Django sem páginas de cliente; loja Nuxt
> no apex). A revisão às avessas que a originou já foi **executada**: a seção final
> (**Estado da revisão**) registra o que foi resolvido (WP-1..11) e o que de fato resta em aberto.
>
> Data: 2026-06-18. Base: `main` (WP-1..11 + WP-9/WP-10 mergeados, `5a2a0ed7`; deployado no staging).
> Os WPs e decisões estão em [`STOREFRONT-GAPS-ACTION-PLAN.md`](../plans/completed/STOREFRONT-GAPS-ACTION-PLAN.md).

---

## 0. Arquitetura (o contrato físico)

- **Desacoplado por domínio.** A loja de cliente é o **Nuxt** (`surfaces/storefront-nuxt/`),
  servida no **apex** (`/`). O **Django é headless**: serve só `/api/v1/*` (+ `/admin/` + webhooks +
  `/api/v1/backstage/`). Não há **nenhuma** página HTML de cliente no Django.
- **BFF é a ponte.** O servidor Nuxt (`server/api/v1/[...path].ts`, `server/api/auth/[...path].ts`,
  `server/utils/djangoProxy.ts`) proxia o navegador → Django por baixo. O browser só fala com o
  próprio host. O BFF: seta `origin`/`referer` = host do Django (CSRF passa) e repassa o `Set-Cookie`
  **host-only** para o host da loja → **a sessão do cliente nasce no domínio da loja**, sem CORS.
- **1 knob de domínio:** `SHOPMAN_STOREFRONT_BASE_URL` (apex) é a fonte única de todos os links de
  cliente que o Django gera (notificações, magic link). `shopman/shop/services/storefront_links.py`.
- **Topologia (staging validado):** apex→loja, `api.`→Django, `admin.`→admin/operador, `pos.`→PDV.

---

## 1. Superfícies & fluxos de cliente (Nuxt)

Páginas em `surfaces/storefront-nuxt/app/pages/`. Cada uma é server-driven (consome
projeções do Django via BFF).

| Rota | O que o cliente faz | API principal |
|---|---|---|
| `/` (index) | Home: hero, vitrine (6 itens), "como funciona", CTA WhatsApp, banner de pedido ativo, gancho de recompra do último pedido | `GET /api/v1/storefront/home/` |
| `/menu` | Catálogo: seções com pills sticky (scroll-spy), badge happy hour, contagem por seção | `GET /api/v1/storefront/menu/` (+ `/menu/<collection>/`) |
| busca (overlay `SearchOverlay`, sem rota própria) | Busca + filtros (chips dietéticos/categóricos), abre por cima do início, do cardápio e da coleção; filtro leva a `/menu?filtro=` | reusa `/storefront/menu/` (filtra client-side) |
| `/product/[sku]` | PDP: galeria, preço (com riscado), disponibilidade, badges, acordeões (combo/ingredientes/nutricional/conservação), "veja também", add-to-cart sticky no mobile, JSON-LD | `GET /api/v1/storefront/products/<sku>/` |
| `/cart` | Carrinho: linhas, descontos, progresso de mínimo, upsell, **estados de hold** (aguardando confirmação → pronto p/ confirmar, countdown), alerta de estoque com substitutos | `GET /api/v1/storefront/cart/`; `PUT /api/v1/cart/skus/<sku>/`; cupom `POST/DELETE /api/v1/cart/coupon/` |
| `/checkout` | Checkout multi-step: contato → retirada/entrega → endereço (Google Places + taxa por distância, "a X km") → data/hora (slots) → pagamento (método, cupom, loyalty, presente, observações) → revisão | `GET /api/v1/storefront/checkout/`; `PATCH /api/v1/checkout/draft/` (zona); `PATCH /api/v1/checkout/loyalty/`; `POST /api/v1/checkout/` (commit) |
| `/pedido/[ref]/pagamento` | Gate de pagamento: PIX (QR + copia-e-cola + countdown ancorado em `server_now_iso`) ou cartão (redirect seguro); polling 8s | `GET /api/v1/payment/<ref>/` + `/status/`; ações via `POST` (apiPath) |
| `/tracking/[ref]` | Acompanhamento: promessa (título/msg/deadline), timeline, resumo, fulfillment (retirada/entrega+rastreio), ações (recompra, pagar, cancelar, avaliar, suporte); polling 30s | `GET /api/v1/tracking/<ref>/`; ações `POST /api/v1/orders/<ref>/{cancel,rate,reorder}/` |
| `/account` | Hub: card de loyalty (tier/pontos/carimbos), último pedido (acompanhar/refazer), navegação, logout | `GET /api/v1/account/summary/` |
| `/account/pedidos` | Histórico filtrável (todos/ativos/anteriores) + recompra | `GET /api/v1/account/orders/?filter=` |
| `/account/enderecos` | CRUD de endereços (criar/editar via AddressPicker, default, excluir) | `GET/POST /api/v1/account/addresses/`, `PATCH/DELETE/POST /api/v1/account/addresses/<id>/` |
| `/account/perfil` | Nome/sobrenome/email/aniversário (telefone read-only) | `GET/PATCH /api/v1/account/profile/` |
| `/account/preferencias` | Preferências alimentares + canais de notificação (toggles) | `POST /api/v1/account/preferences/{food,notifications}/` |
| `/account/seguranca` | Dispositivos confiáveis (revogar 1/todos), exportar dados, excluir conta | `GET/DELETE /api/v1/account/devices/…`, `POST /api/v1/account/export/`, `POST /api/v1/account/delete/` |
| `/login` | Auth sem senha: telefone → OTP (WhatsApp/SMS) → (nome, se novo); device-trust 30d | `POST /api/auth/{device-check,request-code,verify-code,trust-device}/` |
| `/a` | Bridge de magic link: lê `?t=`, troca por sessão, navega ao destino derivado | `POST /api/auth/access/` |

**Composables-chave:** `useCartState` (qty/cupom otimista), `useShopSession` (identidade/estado),
`useReorder` (recompra + conflito), `useShopmanApiPath` / `useShopmanCsrfHeaders` (BFF + CSRF).

**Capacidades entregues:** navegar/buscar → PDP → carrinho (com holds vivos) → checkout
retirada/entrega → pagar PIX/cartão → acompanhar → recompra; login OTP/WhatsApp/device-trust/magic-link;
conta completa (perfil/endereços/preferências/dispositivos/LGPD export+delete); presente; cupom;
loyalty; SEO (robots/sitemap domain-aware, JSON-LD na PDP).

---

## 2. Contrato da API (Django, consumido pelo BFF)

Base `/api/v1/`. `AllowAny` + cookie de sessão; mutações usam `SessionAuthentication` + CSRF.
GETs de storefront fazem `ensure_csrf_cookie` (estabelecem sessão+token).

**Descoberta (read):** `storefront/home/`, `storefront/menu/[<collection>/]`,
`storefront/products/<sku>/`, `storefront/cart/`, `storefront/checkout/` — cada um devolve a projeção
+ o carrinho. Catálogo público: `catalog/products/` (filtros collection/search/available, paginado),
`catalog/products/<sku>/`, `catalog/collections/`, `availability/<sku>/` (cache 10s).
**Site público:** `storefront/site/` devolve o que busca e cartão de link precisam (títulos e
descrições por página, códigos de verificação, dados do negócio para o JSON-LD `LocalBusiness`) e
a FAQ pública. Editável em Admin → Busca e compartilhamento; campo vazio cai no texto derivado da
marca (`presentation/site.py`).

**Carrinho:** `PUT /api/v1/cart/skus/<sku>/` (set qty absoluta; qty ∈ [0,999], trava de digitação, validado no serializer
antes da lógica; 409 com `available_qty`+substitutos+ações em falta de estoque; 120/m), `cart/coupon/`
(POST/DELETE). *(O endpoint legado `cart/items/` foi removido — limpeza total.)*

**Checkout:** `POST /api/v1/checkout/` (commit; 3/m; valida calendário, slot, endereço, zona, presente,
loyalty), `PATCH /api/v1/checkout/draft/` (cotação de zona antes do commit), `PATCH /api/v1/checkout/loyalty/`.

**Pagamento:** `GET payment/<ref>/` (projeção; redireciona p/ tracking se terminal/sem ação),
`GET payment/<ref>/status/` (polling), `POST payment/<ref>/mock-confirm/` (**só DEBUG**).

**Tracking/pedido:** `GET tracking/<ref>/` (acesso por dono/sessão/grant), `POST orders/<ref>/cancel/`,
`POST orders/<ref>/rate/`, `POST orders/<ref>/reorder/` (409 com modal de conflito se carrinho tem itens),
`GET orders/<ref>/conversation/` (projeção WhatsApp/ManyChat).

**Auth:** `auth/session/`, `auth/request-code/` (5/m), `auth/device-check/` (10/m), `auth/verify-code/`
(10/m), `auth/trust-device/`, `auth/access/` (magic link, 10/m), `auth/logout/`. Bridge ManyChat:
`POST /api/auth/access/create/` (doorman, API-key) — emite o link da loja `…/a?t=`.

**Conta (autenticada):** `account/profile/`, `account/addresses/…`, `account/summary/`,
`account/orders/[active/]`, `account/preferences/{food,notifications}/`, `account/devices/…`,
`account/export/`, `account/delete/`. **Geocode:** `POST geocode/reverse/` (sem expor chave; 30/m) e `POST geocode/cep/` (o endereço de um CEP; 30/m).

---

## 3. Read-models & o contrato `Action`

Camada dupla (ADR-012): **projeção de dados** (surface-agnostic, em `shopman/shop/projections/`) →
**presentation** (copy/moeda/tom renderizados, em `shopman/storefront/presentation/`). O Nuxt consome
a presentation via `projection_data()`.

**`Action` é o contrato canônico de toda afordância** (`shop/projections/types.py`):
`ref, kind ("link"|"mutation"|"external"|"copy"), label (pt-BR), priority, enabled, reason, href,
method, payload_schema, idempotency ("required"|"recommended"|"none"), confirmation, value`. O Nuxt renderiza
por `kind` (link→navega; mutation→POST com schema+confirm; external→nova aba; copy→clipboard). `value` é o
texto que a ação `copy` copia (o copia-e-cola do Pix em `copy_pix`): a conversa, que não tem clipboard,
entrega esse texto em mensagem própria, nunca um link com o rótulo da cópia (OC-05).

**Máquinas de estado de promessa** (emitem `Action` + tom + deadline): **pagamento**
(`payment_status.py`: pix_*/card_*/paid/expired/cancelled/intent_error) e **tracking**
(`order_tracking.py`). Copy resolvida via `OmotenashiCopy`/catálogo (`projections/copy.py`).

Read-models por tela: home, catalog, product_detail, cart, checkout, payment, order_tracking,
order_confirmation, account (profile/loyalty), order_history, shop/shop_status, reorder (conflito).

---

## 4. Regras de negócio (o que o sistema enforça)

- **Commit do checkout:** `api/views.py` (`CheckoutView`) → `shop/services/checkout.py:process()` → `CommitService`
  (idempotente). Propaga chaves explícitas de `session.data`→`order.data` (customer, fulfillment_type,
  delivery_address[_structured], saved_address_id, delivery_date/time_slot, payment, loyalty, gift…).
  Pedido nasce `status=new`.
- **Fulfillment:** pickup (slot obrigatório, sem mínimo) vs delivery (endereço obrigatório, mínimo do
  canal, taxa resolvida pelo `DeliveryFeeModifier`).
- **Taxa de entrega (WP-11):** motor = **faixa de DISTÂNCIA** (`DeliveryDistanceBand`, admin) — haversine
  `Shop.lat/lng`→endereço (lat/lng do `delivery_address_structured`). `DeliveryZone` (CEP/bairro) é a
  camada de **exceção** (`mode`): `override` (taxa fixa que sobrepõe a distância) ou `exclude` (bloqueia).
  Ordem: exclude → override → faixa → fora-da-área (`delivery_zone_error`, bloqueia o commit via
  `DeliveryZoneRule`). `delivery_distance_km` é gravado p/ o cliente ver "a X km" no checkout/tracking.
  Frete grátis acima de `free_delivery_above_q`; frete é **campo dedicado** (`delivery_fee_q`→`vFrete`
  na NF-e), nunca OrderItem.
- **Alérgenos/dieta (WP-7):** derivam da **Recipe/BOM** (`aggregate_dietary_from_recipe`, espelha a
  nutrição), não são digitados no produto. Aviso dietético (badge) só com conflito claro vs uma
  preferência ativa do cliente — nunca por ausência de dado.
- **Disponibilidade & holds:** `availability.reserve()` cria hold pendente por `(session_key, sku)`,
  TTL ~30min (hold normal). **Planned hold (*fermata* — nome conceitual interno):** produção sob
  demanda → `metadata.planned=True` e **`expires_at=None` — indefinido por definição**: o hold NÃO
  expira por tempo; só muda quando o operador sinaliza o planejado como realizado (ou uma confirmação
  negativa). Estados `is_awaiting_confirmation`→`is_ready_for_confirmation`. Web: `check_on_commit=False`
  (confia nos holds); POS/marketplace re-verifica.
- **Horários de retirada:** a grade é a de `shop/services/fulfillment_window` (a mesma da entrega, da
  concierge e do PDV), e a DATA decide qual. **Hoje** → as meias horas do expediente que ainda dão (agora
  + `DELIVERY_SLOT_LEAD_MINUTES` até o fechamento); sem nenhuma sobrando, hoje não tem horário e a tela
  manda escolher outra data. **Encomenda** → os turnos de `Shop.defaults["pickup_slots"]` que cabem no
  expediente do dia. A prontidão (`product_readiness`: declarada em `ready_from` e/ou mediana do
  `WorkOrder.finished_at`; histórico e arredondamento em `Shop.defaults["pickup_slot_config"]`, 30d e 30min por padrão, valendo para toda superfície) risca as janelas que começam antes de o item ficar
  pronto, com o produto e a hora no motivo. O que falta ou não serve para fechar (recebimento
  que o canal oferece, dia, hora, endereço, documento, pagamento, quem recebe o presente) é de `shop/policies/checkout_requirements`,
  na retirada e na entrega: hora em branco, fora da grade do dia ou antes da prontidão é recusada. Preorder:
  `today ≤ data ≤ today+max_preorder_days`, fora de `closed_dates`.
- **Pagamento:** timing `at_commit`/`post_commit`/`external` por `ChannelConfig`. PIX (QR+copia-cola,
  `expires_at`) / cartão (intent + captura na confirmação). Expiry → cancela + libera holds.
- **Confirmação — otimista vs pessimista por CANAL:** `immediate`/`auto_confirm`/`auto_cancel`/`manual`
  via `ChannelConfig` (não é global). **Storefront = otimista** (auto-confirma se o operador não cancelar
  no prazo — Directive `confirmation.timeout`, resolvido quando o cliente abre o pedido); canais como
  **iFood são pessimistas** (exigem confirmação ativa do operador). A postura é config do canal.
- **Recompra:** `add_reorder_items()` refaz **qualquer pedido acessível** (`POST /orders/<ref>/reorder/`,
  botão "Refazer" por pedido no histórico) — re-resolve SKU publicado/vendável, pula indisponíveis,
  conflito append/replace se o carrinho tem itens. O **último pedido é a opção PADRÃO** de recompra (o
  atalho do home, `last_reorder_context()`, `min_days`); o histórico permite escolher qualquer outro.
- **Cupom/loyalty:** cupom valida `Coupon` ativo+disponível+promo vigente → `session.data["coupon_code"]`;
  loyalty `redeem_points_q` em `session.data["loyalty"]`; ambos re-rodam os modifiers de preço. Earn
  pós-conclusão (1 ponto/R$1, no handler).
- **Presente:** delivery exige recipient (nome+telefone); pickup opcional; `gift_hide_values`.

---

## 5. Auth & cross-cutting

- **OTP:** request-code (HMAC, nunca plaintext; TTL ~10min; entrega WhatsApp via ManyChat → SMS → email)
  → verify-code → sessão Django (bridge doorman→Guestman). O código raw só é
  visível em sender explícito de desenvolvimento, nunca no contrato HTTP.
- **Device trust:** cookie HttpOnly (HMAC), 30d; `device-check` pula OTP.
- **Magic link:** link da LOJA `…/a?t=<token>` (sem `next` na query — destino derivado da metadata
  server-side → zero open-redirect); `POST /api/auth/access/` troca token→sessão (cookie host-only via
  BFF), concede acesso ao pedido (`order_ref` na metadata), redireciona (tracking/payment/account).
  Bridge ManyChat (`access/create/`, doorman Core) emite o link via `DOORMAN.ACCESS_LINK_ENTRY_URL`.
- **Welcome gate:** **client-side no Nuxt** (flag `requires_welcome` no payload de sessão + passo
  "welcome" no `/login`). *(O `WelcomeGateMiddleware` do Django foi REMOVIDO no headless.)*
  É **só o nome**: `requires_welcome == welcome_asks_name` (nome vazio/importado sujo). Título "Como
  podemos te chamar?", o campo e "Continuar" (`PATCH account/profile/`); "Deixar para depois" segue
  sem gravar. O access link (`/a`) só desvia por `/entrar?welcome=1` quando o nome falta.
- **Convite de novidades (sheet):** a pergunta "avisos pelo WhatsApp?" **não é passo do login** —
  é o `MarketingPromptSheet` (bottom sheet, montado uma vez no shell), dirigido por
  `useShopSession.welcomeAsksMarketing` (nunca respondida: sem linha de consentimento whatsapp e sem
  `Customer.metadata.marketing_prompt_answered_at`). A fonte principal é a **home**
  (`omotenashi.marketing_prompt_pending`, toda visita — cobre quem entra pelo aparelho reconhecido sem
  passar pelo login; anônimo = false; falha fechado); o `welcome_asks_marketing` do payload de sessão
  também alimenta. Nenhuma resposta tardia reabre o que foi respondido nesta sessão de navegador.
  Sobe ~600 ms depois de a página montar, só autenticado, **nunca** em `/entrar`, `/a`,
  `/finalizar/**` e `/pedido/**`; uma vez por sessão de navegador (`sessionStorage`), mesmo se a
  resposta falhar. **Um convite por página** (`useShopInvite`): se o convite de instalar o app
  (`PwaInstallInvite`) está aberto ou abriu nesta página, o de novidades espera a próxima navegação, e
  vice-versa. Copy fixa (três linhas + chave + fechar):
  "Saber das fornadas antes de todo mundo?" / chave "Avisos pelo WhatsApp" (nasce desligada, SÓ
  consentimento — sem data de nascimento, sem frase de idade) / "Mude quando quiser em Preferências.".
  LIGAR = `POST account/marketing-prompt/ {whatsapp: true}` na hora, fecha e toast "Combinado. Você vai
  saber primeiro."; FECHAR sem ligar (X, arrastar, tocar fora, Esc) = `{whatsapp: false}` — só o
  carimbo, **nunca** opt-out — e a pergunta não volta. O rótulo da chave + a linha miúda são a
  evidência gravada (`MARKETING_PROMPT_DISCLOSURE`, v3). Depois disso a chave continua em Conta ›
  Preferências.
- **Declaração de maioridade no login:** a nota ao lado do botão de entrar — "Ao continuar, você confirma
  que é maior de idade e aceita os Termos de uso." (frase fixa em `presentation/auth.ts`, link para
  `/termos`; nunca "18"/"anos"/"adulto") — aparece em todo caminho de entrada com tela (telefone/código,
  aparelho reconhecido, access link `/a`). Toda autenticação bem-sucedida (`verify-code`, `device-check`,
  `auth/access`, `passkey/login`) carimba `Customer.metadata.adult_declaration`
  (`account.record_adult_declaration`, versão `login-terms-pt-BR-v1`, idempotente: a primeira fica). É a
  prova de maioridade que o marketing direto lê (`marketing_age.is_proved_adult`); aniversário que prova
  menor vence. Quem já tem conta ganha a declaração no próximo login. Precedente: o "Avise-me" já prova
  maioridade por aceite específico, sem data.
- **Omotenashi:** copy única por 6 momentos (QUANDO) × 4 audiências (QUEM: anon/new/returning/vip),
  cascata `OmotenashiCopy` (admin) → `OMOTENASHI_DEFAULTS`. Alimenta home/menu/checkout/etc.
- **SEO:** `server/routes/robots.txt.ts` (bloqueia só /api/) + `sitemap.xml.ts` (home/menu/produtos,
  domain-aware). Rotas privadas (/conta /finalizar /sacola /entrar /pedido) respondem
  `X-Robots-Tag: noindex` — o robots.txt não as esconde, senão o Google nunca lê o noindex
  (`server/utils/indexingPolicy.ts`). JSON-LD Product+Breadcrumb na PDP. Como a /api/ é fechada ao robô, o que
  a pessoa vê sai no HTML do servidor: na visita anônima, o BFF antecipa o produto e as sugestões ("Você também
  pode gostar", com os links para os outros produtos) em paralelo (`server/plugins/ssrRead.ts`, DEV-2026-1462).
- **Notificações:** assíncronas via Directive → entrega síncrona em cadeia (manychat→sms→email);
  templates "ativos" exigem canal; links nas mensagens são magic links da loja. `origin_channel`
  (via `?channel=` ou metadata do AccessLink) roteia a notificação de volta ao canal de entrada.
- **Models do storefront:** `Promotion` (desconto auto, segmentos/aniversário/validade/mínimo),
  `Coupon` (código + limite de uso), `DeliveryDistanceBand` (faixa de distância → taxa, motor de frete),
  `DeliveryZone` (CEP/bairro, `mode` override/exclude — exceção ao motor de distância),
  `StockAlertSubscription` ("me avise"), `CustomerFavorite` (favoritos).

---

## 6. Estado da revisão (resolvido / em aberto)

> A revisão às avessas foi **executada**. Abaixo: o que foi resolvido (com o WP/commit), o que ainda
> está em aberto (com o porquê), e as limpezas. Detalhe e decisões em
> [`STOREFRONT-GAPS-ACTION-PLAN.md`](../plans/completed/STOREFRONT-GAPS-ACTION-PLAN.md).

### ✅ Resolvido (loja)
- **WP-1 — Checkout persiste endereço/cliente/defaults.** Os 3 efeitos pós-commit
  (`ensure_customer`/`persist_new_address`/`save_defaults`) entraram em `checkout.process()` (fonte única).
- **WP-2 — Disponibilidade: pausado ≠ esgotado.** Flags `is_paused`/`is_notifiable` nas projeções + UX.
- **WP-3 — "Me avise quando voltar".** `StockAlertSubscription` + `StockNotifyButton`; no web, o cadastro usa a identidade autenticada e o telefone canônico da conta. A tela preserva página e produto durante a entrada e pede confirmação explícita ao voltar.
- **WP-4 — Favoritos.** `CustomerFavorite` + coração (PDP) + coleção "Seus favoritos".
  **Favoritar um esgotado anota o aviso** (Pablo, 17/09): se o produto é notificável (mesma régua
  `pause_and_notifiability` do sino no card e na PDP), o cliente tem opt-in de WhatsApp verificado
  e maioridade provada (`is_proved_adult`), o favorito cria a `StockAlertSubscription` do SKU, com a
  base própria `favorite-sold-out-whatsapp-opt-in-pt-BR-v1`. Sem essa base, é só favorito e o card
  segue oferecendo "Me avise". Aviso que já existiu (ativo, pausado ou cancelado) não é criado de
  novo nem retomado; desfavoritar não cancela aviso. `POST/DELETE /api/v1/account/favorites/<sku>/`
  devolvem `is_notify_subscribed` e `stock_alert_noted`; falha de leitura (disponibilidade,
  consentimento, inscrição) salva o favorito, não cria aviso e é relatada em `logger.warning`.
- **WP-5 — Preferência alimentar.** Aviso dietético (badge) + filtro "só compatível"; conservador.
- **WP-6 — "Talvez você também goste".** cross_sell via `related_products` (já existia).
- **WP-7 — Alérgenos/dieta via Recipe/BOM.** Derivados da receita (`aggregate_dietary_from_recipe`),
  não digitados; ADR-008 destravado.
- **WP-8 — Gate browser-QA Omotenashi** (loja Nuxt + operador Django) de volta no CI (workflow dedicado).
- **WP-9 — e2e Playwright + locust** reescritos contra a loja Nuxt + API (cliente→Nuxt, operador→Django,
  POS pulado/fase C). `scripts/run_storefront_e2e.sh` + `make storefront-e2e`.
- **WP-11 — Entrega (slices 1+2).** Taxa por faixa de distância (motor) + zona override/exclude (exceção);
  frete = campo dedicado→`vFrete`; "a X km" explícito no checkout/tracking. Ver §4.
- **Copy Omotenashi — saudável + guardada.** Cruzamento confirmou **0 chaves usadas-mas-não-definidas**
  (todas as 38 chaves literais `.title/.text` ∈ `OMOTENASHI_DEFAULTS`, todos os call-sites com fallback).
  Novo teste `test_omotenashi_copy_keys.py` trava a invariante; o antigo `lint_omotenashi_copy.py`
  (varria templates Django de cliente, removidos no headless) foi **aposentado** (+ hooks/targets).
- **Re-verificado (2026-06-18) — já estavam implementados** (a revisão original os flagou por engano):
  **reorder de pedido escolhido** (botão "Refazer" por pedido em `/account/pedidos` → `POST /orders/<ref>/reorder/`
  com conflito append/replace; o `last_reorder_context` é só o atalho do home) e **precedência do label de
  endereço** (`savedAddressDisplayLabel`: `other`+custom → custom; senão o label).

### ⏳ Em aberto (com o porquê)
- **WP-11 slice 3 — teleporte de endereço.** Utilitário local Python que preenche o form do serviço de
  entrega (sem API; clipboard fallback). **Bloqueado:** pendente URL + campos do serviço (Pablo).
- **Assinatura / pedido recorrente** — não existe na superfície. Feature futura.
- **Gift card / créditos (carteira pré-paga)** — não existe. Feature futura. (≠ **"presente"**, que JÁ
  está implementado: backend GIFT-UX + visual no checkout — destinatário/mensagem/ocultar valores.)
- **Cartão depende de webhook** (PCI SAQ A) — gate faz polling; confirmar UX se o webhook atrasar.
- **`mock-confirm` é DEBUG-only** — staging usa adapter mock com auto-confirm (`SHOPMAN_MOCK_PIX_AUTO_CONFIRM`);
  sem atalho manual de PIX em `DEBUG=false`. Provável intencional.
- **Loyalty — tier sem cor** (decisão de design, não bug): o card é **neutro por intenção** (cor só no
  ícone/selos via `text-primary`); tier aparece só como texto. Dar accent por tier (bronze/prata/ouro)
  é escolha de design — vai contra o neutro-first. Aguarda decisão do Pablo, não é débito.
- **Loyalty não é admin-configurável "elegantemente"** (melhoria futura): o **earn rate é hardcoded**
  (`1 ponto/R$1` em `shop/handlers/loyalty.py`); os **tier thresholds** são via `settings.GUESTMAN_LOYALTY`
  (env/código, **não** admin); `stamps_target` é campo por-conta. Caminho limpo: mover earn rate +
  thresholds + stamps p/ `Shop.defaults` dataclass-driven (como `pickup_slots`), editável no admin.
- **AccessLink `audience` aplicada na troca (OC-09):** o `/a` troca só as audiências da loja
  (`web_general`, `web_checkout`, `web_account`; `shop/services/access.STORE_ENTRY_AUDIENCES`) e recusa
  as outras sem gastar o token. A API S2S (`api/auth/access/create/`, `shop/views/access_link.py`)
  recusa audiência fora da loja e prazo acima de 24 h (`S2S_LINK_MAX_TTL_MINUTES`). O destino continua
  vindo da metadata; a audiência diz só qual porta o link abre.
- **Agendamento de cleanups** — o comando `auth_cleanup` (purga device-trust + access links + códigos)
  existe; falta rodá-lo periodicamente. É **infra compartilhada** (nenhum cleanup —`cleanup_stale_planning`,
  `cleanup_stale_sessions`, etc.— está agendado; DO App Platform não tem cron no spec). Resolver junto.

### ✅ Limpezas (WP-10)
- **`.do/app.yaml`** (staging path-routed) **removido** — staging/prod usam subdomínios
  (`.do/app.alpha-subdomains.yaml` / `.do/app.subdomains.yaml`); docs reconciliados.
- **`_sse_emitters`** emite canais de cliente (`stock-`/`order-`) sem assinante junto com os do operador
  (`backstage-*`) — **decidido MANTER**: estão entrelaçados; o emit de cliente é no-op inofensivo e
  remover arrisca quebrar o operador.

### Produção (próximo passo, não é gap)
- **Cutover no apex real** ainda não feito (staging-first). Falta pagamentos reais + secrets + desligar
  debug OTP; o apex hoje aponta p/ a landing `nb-site`. Trilha headless
  ([`DJANGO-HEADLESS-PLAN.md`](../plans/completed/DJANGO-HEADLESS-PLAN.md)).

---

## 7. Referências

- Nuxt loja: `surfaces/storefront-nuxt/` (`app/pages/`, `server/utils/djangoProxy.ts`).
- API Django: `shopman/storefront/api/` (urls + views).
- Read-models: `shopman/storefront/presentation/` + `shopman/shop/projections/`.
- Regras: `shopman/storefront/services/`, `shopman/storefront/intents/`, `shopman/shop/services/`,
  `shopman/shop/lifecycle.py`.
- Auth: `shopman/storefront/api/auth.py`, `shopman/storefront/identity.py`, `shopman/shop/services/access*.py`,
  `packages/doorman/`.
- Links de cliente / cutover: `shopman/shop/services/storefront_links.py`,
  `do../plans/completed/DJANGO-HEADLESS-PLAN.md`, `.do/app.alpha-subdomains.yaml`.
