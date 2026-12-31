# Data Schemas — JSONField Reference

> Inventário completo de chaves usadas nos JSONFields do Core e App.
> **Regra**: toda nova chave deve ser documentada aqui antes de ser usada.
> Ver também: [CLAUDE.md](../../CLAUDE.md) § "Core é Sagrado".

---

## Session.data

Unidade mutável pré-commit (carrinho). Populado pelo App (views, CartService, handlers).
O Core não impõe schema — a governança é por convenção documentada aqui.

### Chaves de negócio (populadas por views/services)

| Chave | Tipo | Escrito por | Lido por | Descrição |
|-------|------|-------------|----------|-----------|
| `customer` | `dict` | CheckoutView, POS, API (`set_data`), iFood webhook | CommitService, handlers | Dados do cliente: `{name, phone, notes, ref, price_tier, price_tiers, cpf, address}`. `price_tiers` é a LISTA de refs dos grupos do cliente (relação N:N, `Customer.price_tiers`); `price_tier` é o grupo PRIMÁRIO (maior `priority`) e sobrevive só como leitura de tela/PDV. O motor de desconto casa `customer_segments` contra QUALQUER ref da lista: vale a melhor vantagem por tipo, sem acumular. ⚠️ **`phone` preenchido não quer dizer que dá para falar com o cliente.** No pedido do iFood ele é um RELÉ de voz: o 0800 da central mais o `phone_localizer` que quem liga digita para cair na pessoa (`services/ifood_orders._map_customer`). Serve para o operador ligar à mão; não serve para WhatsApp, SMS nem aviso automático. Quem precisa do telefone COMO CONTATO pergunta a `services/notification.customer_contact_phone(order)`, que devolve `""` no relé — o sinal é o `phone_localizer` e, quando a plataforma o omite, a declaração do canal (`notifications.customer_phone = "relay"`). O localizador VENCE: `phone_localizer_expiration` (ISO, do `localizerExpiration` do iFood) diz até quando a central repassa a ligação. A tela de detalhe mostra o relé como "Central 0800… · Código …" e o "Ligar pela central" disca os dois (`tel:<0800>,<código>`); sem WhatsApp, e sem ligação quando o código venceu (`backstage/projections/order_queue._relay_contact`). **Identidade no iFood**, também de `_map_customer`: `ifood_customer_id` (o `customer.id` — identificador do CLIENTE, e a chave de identidade de `shop/services/customer._handle_ifood`; até 19/09/2026 a estratégia usava o id do PEDIDO e criava um `Customer` por compra), `orders_count_on_merchant` (pedidos anteriores desta pessoa NESTA loja pela contagem do iFood; `None` = o iFood não informou, que é diferente de `0` = primeira compra) e `segmentation` (a Super-Segmentação do iFood — ⚠️ **dado confidencial pela documentação deles: não vai para o cliente nem para terceiros**; fica no snapshot para leitura interna) |
| `fulfillment_type` | `string` | CheckoutView, POS, API, iFood webhook | CommitService, MinimumOrderValidator | `"pickup"` ou `"delivery"` |
| `delivery_address` | `string` | CheckoutView, API, iFood webhook | CommitService, CustomerIdentificationHandler | Endereço formatado (texto livre) |
| `pos.sales_mode` | `string` | PDV intent/save | PDV projection e `_mark_tab_committed` | `counter` (retirada imediata, sem data/janela) ou `order` (cadastro ativo selecionado + data + recebimento explícito antes dos itens; o servidor cobra nessa ordem, a mesma do assistente do PDV). Draft sem itens pode completar o funil. Registros antigos inferem pelo recebimento/data/janela. Copiado para `Order.data.pos.sales_mode` pelo carimbo POS existente. |
| `pos.counter_service` | `string` | PDV intent/save (`counter_service`, #3193) | Cozinha (`kds.counter_service_label`: "Consumir aqui" / "Para levar" no card e na via impressa, no lugar de "Retirada") e reabertura da comanda | `here` (consumir aqui) ou `to_go` (para levar), os dois chips do balcão; vazio na encomenda e na venda anterior a isto. Copiado para `Order.data.pos.counter_service` pelo mesmo carimbo POS. |
| `delivery_date` | `string` | CheckoutView; concierge (`set_fulfillment`); loja no "Adicionar" do dia escolhido (`shop.services.cart._apply_chosen_date`, OC-33 B1) | CommitService; `cart._cart_date` (a reserva cai nela quando a sacola não tem reserva datada) | ISO date (`YYYY-MM-DD`). Se futuro, indica encomenda. No PDV, data explícita (inclusive hoje) ou janela exige cliente identificado; vazio sem janela é venda imediata. Na loja (OC-33 B1), o "Para quando?" do cardápio manda o dia com o `PUT cart/skus/<sku>/` ou o `POST cart/lines/` (campo `date`): dia futuro grava aqui, antes da reserva, depois da régua da data (`preorder_dates.date_refusal`); hoje APAGA a chave (cardápio de sempre, X13); sacola com reserva de outro dia recusa com `cart_date_mismatch`. Só o acréscimo leva o dia: tirar da sacola nunca depende dele. O "Trocar" (`PUT cart/day/`, `shop.services.cart.change_cart_day`) regrava a chave junto com TODAS as reservas, num comando só: ou a sacola inteira passa para o dia novo, ou nada muda (item que não dá volta nomeado, 409 `cart_day_change_refused`; `without` segue sem ele). |
| `delivery_time_slot` | `string` | CheckoutView · PDV | CommitService | **Dois vocabulários na mesma chave, e a DATA decide qual.** Encomenda (data futura, loja e PDV) → ref do slot canônico de `Shop.defaults["pickup_slots"]` (`"slot-09"`, `"slot-12"`, `"slot-15"`; label via `shop.services.fulfillment_window.canonical_slots`). Venda para HOJE (PDV, e retirada pela loja e pela concierge) → janela de meia hora do expediente, onde o ref É o par de horas (`"14:00-14:30"`) e por isso se lê sozinho num pedido antigo. Quem escolhe a grade é `fulfillment_window._grid_for`; quem lê deve tolerar as duas formas. **Na ENTREGA pela loja e pela concierge** (decisão do dono, 14/10/2026) o cliente escolhe na grade de `fulfillment_window.delivery_windows_for` (meia hora hoje, turno na encomenda) e o commit recusa o que não está nela (`delivery_window_error`: janela que já passou ou que a grade não oferece; em branco segue "a combinar"). ⚠️ Ficou assim porque encomenda é TURNO ("a partir das 12h", promessa de fornada) e a entrega de hoje é JANELA (o combinado com o entregador) — são compromissos diferentes, e unificá-los perderia um dos dois. |
| `delivery_time_said` | `dict` | concierge (`effect_site._set_fulfillment`); conversa nova (`conversation/acting.py::_Change._hour` e `_only`) | resumo dos termos da conversa (`commerce_read._fulfillment_conditions`); conversa nova (`conversation/reading.py::said_hour`: recibo, mesa da IA e observação da cozinha) | A hora que o cliente DISSE na conversa, com o dia e a janela que ela escolheu: `{time: "16:00", date: "2026-11-25", slot: "slot-15"}`. Só a fala: a janela (`delivery_time_slot`) continua sendo o que se grava e o que a casa promete. O resumo ecoa a hora ("às 16h") enquanto `date` e `slot` forem os da sessão; janela trocada depois (site, PDV) deixa a hora para trás, sem limpeza. Na conversa nova, `date` e `slot` vazios são a hora dita antes do dia: ela espera, e vira janela quando o dia vier; e `time` vazio, com `date` e `slot`, é a janela que a casa pôs por ser a única que serve: ninguém a disse, e ela se refaz ou sai quando a sacola muda. Não passa ao pedido; se a janela não diz a hora exata, a casa a escreve em `order_notes` ("O cliente disse que vem às 10h30."). |
| `order_notes` | `string` | CheckoutView, iFood webhook | CommitService, KDS ticket (`customer_note`) | Observações do pedido escritas pelo **cliente** no checkout. Exibida no ticket do KDS (nota do cliente). Vale só para este pedido: não vira padrão da conta, e quem abre o pedido só pelo link do aviso não a vê. Distinta da `kitchen_note` (nota do operador) |
| `origin_channel` | `string` | CartService, POS, iFood webhook | CommitService, hooks.py | Canal de origem: `"web"`, `"whatsapp"`, `"ifood"`, `"pos"`, `"instagram"` |
| `concierge` | `dict` | `storefront.concierge.tools` (sessão aberta pelo concierge de WhatsApp) · `storefront.conversation` (sacola que a conversa abre, traz ou fecha) | Admin da conversa, diagnóstico · `conversation/closing.py` (acha o pedido feito nesta conversa) | `{conversation_id}`: a `Conversation` que abriu ou fechou esta sacola. Só presente em sessões do canal `whatsapp` criadas pelo concierge; acompanha `origin_channel = "whatsapp"`. Ver [Concierge de WhatsApp](#concierge-de-whatsapp) |
| `experience` | `dict` | `storefront.cart.CartService` (toda escrita da sacola: `add_item`, `update_qty`, `remove_item`) e o login com a sacola aberta (`reprice_cart_on_login`), por `shop/services/sessions.assign_experience` | CommitService → `Order.data` | **De qual versão da loja a sacola veio** (OC-22, R4 do release). `{<ref do experimento>: {variant, generation}}`, um item por experimento LIGADO da superfície `storefront` que vale nesta instância, com a variante que `shop/services/experience.resolve` deu ao cliente nesta escrita. Experimento vencido (`remove_after`) ou de outro ambiente não entra. **Ausente = nenhum experimento valendo**, que é diferente de `{"para-quando": {"variant": "a", ...}}` (estava no experimento e viu o padrão): a métrica de pedido separa "sem experimento" de "braço A". Regravada a cada escrita (o experimento desligado some da chave). Sem PII: só ref, variante e geração; a coorte e o motivo nunca são gravados. Nunca escrita num GET |
| `coupon_code` | `string` | CartService.apply_coupon | CouponModifier, CartService.get_cart_summary | Código do cupom aplicado (uppercase) |
| `outside_business_hours` | `bool` | BusinessHoursRule (validation) | CheckoutView, CommitService | `True` se pedido feito fora do horário. Não bloqueia checkout — apenas flag informativa |
| `delivery_address_structured` | `dict` | CheckoutView (`set_data`) · `shop/services/ifood_ingest.py` · concierge do WhatsApp (`set_fulfillment`, montado por `storefront/concierge/address.py`) | CommitService · `backstage/projections/order_queue._delivery_address` · `backstage/services/receipt_escpos._delivery_lines` | Endereço estruturado do Google Places: `{route, street_number, complement, neighborhood, city, state_code, postal_code, place_id, formatted_address, delivery_instructions, is_verified, latitude, longitude}`. **Do concierge do WhatsApp** o endereço é montado na conversa (decisão do dono, 25/09/2026): pela localização (pin → `geocoding.reverse_geocode`, sem o `street_number` do Google, que é interpolado), pelo texto (`geocoding.forward_geocode_structured`) e pelas partes que o cliente diz depois; `formatted_address` é recomposto das partes, `is_verified` é `false`, e `coordinates_source` (`"pin"` \| `"geocoded"` \| `"saved"`) diz de onde veio a coordenada da taxa (o pin não se move quando o cliente corrige a rua; `"saved"` = endereço do cadastro aceito na conversa, que entra com o `formatted_address` e o `is_verified` do cadastro). `complement: ""` gravado = o cliente respondeu que não tem; ausente = ainda não perguntado. **Do iFood vêm só três**: `complement`, `delivery_instructions` (o `reference` do cliente — é o que as duas telas de despacho imprimem sob "Referência:") e `postal_code`; o endereço formatado NÃO é repetido aqui, porque ele já é `delivery_address` e dois donos do mesmo texto divergem. Ausente no pedido iFood cujo endereço não traz nenhum dos três |
| `payment` | `dict` | CheckoutView (`set_data`), POS, API | CommitService, hooks, handlers | **Obrigatório no commit** (decisão do dono, 06/11/2026): sem `method` conhecido o commit recusa com `payment_method_missing` (`field: "payment_method"`), e `account` só passa para cliente com `Customer.metadata.house_account` (`house_account_not_allowed`); régua em `shop/policies/order_payment.py`, aplicada pelo validador `shop.payment_method`. Dados de pagamento iniciais: `{method}` (+ `change_for_q` em centavos quando dinheiro **na entrega** e o cliente pediu troco). Enriquecido por handlers pós-commit (intent_ref, status, etc.) |
| `delivery_fee_q` | `int \| null` | DeliveryFeeModifier (via `session.save`) | CommitService, CartService, tracking view | Taxa de entrega efetiva em centavos. 0 = grátis (faixa/zona grátis ou subtotal ≥ `rules.free_delivery_above_q`). `null` ou ausente = não calculada para este endereço, e a entrega não fecha. Resolvida por **faixa de distância** (`DeliveryDistanceBand`, motor) com **zona** (`DeliveryZone` modo `override`) como exceção. Só presente quando `fulfillment_type == "delivery"` e há cobertura. Reavaliada a cada passagem dos modifiers (depende do subtotal). Mapeável a `vFrete` na NF-e; o modificador mantém a linha sintética `__DELIVERY_FEE__` para o total canônico de Order/Payman (projeções comerciais a separam dos produtos). Conferido no código atual; não somar a taxa novamente ao total |
| `delivery_fee_override_q` | `int \| null` | POS (`build_session_ops`) | `pos._resolve_delivery_fee` | A **exceção** de taxa que o operador do balcão assumiu para esta entrega (combinado de porta, cortesia), em centavos. `null`/ausente = sem exceção, e a taxa é a que o motor resolve pelo endereço — nunca leia ausência como zero. Existe porque no PDV a taxa deixou de ser digitada: o campo livre era um segundo dono do preço, e duas vendas do mesmo endereço saíam diferentes conforme quem estava no caixa. Fica gravada ao lado da `delivery_fee_q` que ela produziu, para o rascunho retomado não voltar à tabela da loja em silêncio |
| `pos.delivery_fee_agreed` | `{fee_q: int, by: str, at: iso, out_of_area: bool}` | POS (`_append_delivery_ops`), junto com `delivery_fee_override_q` | `modifiers.operator_agreed_delivery_fee_q` (o `DeliveryFeeModifier` e o `DeliveryZoneRule` aceitam a taxa combinada); copiado para `Order.data.pos.delivery_fee_agreed` pelo carimbo POS | **Quem** combinou a taxa à mão e **quando**. `out_of_area: true` = o endereço está fora da área de entrega e a entrega só fechou por esta exceção (P1-6 dos cenários de pedido). Sem esta assinatura, `delivery_fee_override_q` solto na sessão não desliga a área |
| `delivery_zone_error` | `bool` | DeliveryFeeModifier (via `session.save`) | DeliveryZoneRule validator | `True` quando o endereço está fora da área: sem faixa de distância que o cubra, ou zona `exclude` casada. Bloqueia commit |
| `delivery_distance_km` | `float` | DeliveryFeeModifier (via `session.save`) | checkout/tracking (transparência) | Distância loja→endereço em km (1 casa), quando calculável (lat/lng presentes). Exibida ao cliente p/ justificar a taxa. Ausente quando não há coordenada |
| `saved_address_id` | `int \| null` | checkout da loja (`api/views.py`) · concierge do WhatsApp (`set_fulfillment` com `use_saved_address`) | CommitService → `Order.data` · `checkout.persist_new_address` / `save_defaults` | `CustomerAddress.pk` do endereço do cadastro escolhido, sempre do próprio cliente. Presente = o pedido vai para esse endereço INTEIRO (não cadastra cópia). O concierge grava `null` quando o endereço é trocado ou completado na conversa, ou na retirada |
| `delivery_address_id` | `int` | `web/views/checkout.py` | `checkout_defaults.py` | FK para `CustomerAddress.pk`. Usada para inferir defaults na sessão. **Não propagada ao Order.data** — somente em Session.data |
| `stock_check_unavailable` | `list[dict]` | `lifecycle._check_availability` (via `check_on_commit`) | — | SKUs rejeitados por indisponibilidade durante check pré-commit. Cada entry: `{sku, error_code}`. Presente quando pedido é cancelado por `auto_reject_unavailable` |
| `manual_discount` | `dict` | POS `pos_close` view | `ModifyService` (via `set_data`) | Desconto manual do operador **no PEDIDO**: `{type, value, discount_q, reason}`. `type`: `"percent"` ou `"fixed"`; em `fixed`, `value` está em REAIS e `discount_q` em centavos |
| `items[].line_id` | `string` | cliente (PDV) → `pos_intent._items` → `build_session_ops` (`add_line`) | `Session._normalize_items`, ledger de fire do KDS, projection do tab | A IDENTIDADE durável da linha, **gerada pelo cliente** ao criar a linha (`L-` + 8 chars) e devolvida em todo save. É ela — nunca o SKU — que diz qual linha é qual: duas linhas do MESMO SKU são legítimas (o segundo chá, pedido depois de o primeiro ir para a cozinha) e não são fundidas por ninguém. Ausente, o kernel gera; REPETIDA no mesmo payload é recusada (`duplicate_line_id`), porque duas linhas com o mesmo id colapsariam numa só no `_persist_items`. Preservada no remove+readd do save e do fechamento, e é por isso que o pedido committado não re-dispara para a cozinha |
| `items[].meta.manual_discount` | `dict` | POS `build_session_ops` | `DiscountModifier._calc_manual`, projection do tab | Desconto manual do operador **numa LINHA**: `{type, value, reason, approved_by?}`. Mesma convenção do de pedido — `type` `"percent"` (0–100) ou `"fixed"` (REAIS). ⚠️ Em `fixed` o valor é **POR UNIDADE**: é assim que ele compete com o desconto automático no "maior desconto ganha", que mede tudo por unidade contra a etiqueta. Rateio de um valor pela linha inteira é do desconto de PEDIDO, que não disputa linha com ninguém. A review do PDV não calcula: lê o que o motor aplicou (`pos._stamp_engine_manual_discounts`, A3-1) |
| `items[].meta._split_of` | `string` | `discount_spread.spread_order_discount(split=True)` (via `DiscountModifier`) | `SplitLineMergeModifier` (ordem 8), `cart.update_qty/remove_item(whole_product=True)`, `merged_for_display` (projeções da sacola e do acompanhamento), `_cart_qty_by_sku` | A linha é a parte que o rateio do desconto de pedido de valor fixo partiu da linha cuja `line_id` está aqui (#3240): quando sobra centavo que nenhuma linha comporta, `remaining` unidades levam um centavo a mais de desconto, e o total fecha exato (3 Croissants, cupom de R$ 5,00: 2 a R$ 11,33 e 1 a R$ 11,34). A `line_id` da parte é `<origem>~r`. No próximo preço as unidades voltam à origem antes do `pricing.item`, e o rateio parte de novo só se ainda couber. Na tela da loja (sacola, revisão, acompanhamento: `merged_for_display`) a parte aparece junto da origem, porque o cupom de pedido tem linha própria e a linha fica a preço de lista; pedido, NFC-e, Gestor e KDS veem as duas linhas. O PDV (`origin_channel == "pos"`) não parte (#3327) |
| `items[].meta.notes` | `string` | PDV (`pos.build_session_ops`, campo "Obs." da linha) · loja (`PUT /api/v1/cart/lines/<line_id>/notes/` → `shop/services/cart.set_line_notes`, pela linha: o mesmo SKU pode ter duas linhas com escolhas diferentes, até 280 caracteres como o PDV, numa linha só; vazio apaga a chave) | `kds._order_to_lines` → ticket do KDS (`items[].notes`) → `backstage/projections/kds` (card da cozinha e card da Saída) · sacola da loja (`CartItemProjection.notes`) | **Observação de UM item para a cozinha** ("sem gergelim", "bem assado"). Distinta de `order_notes` (o pedido inteiro). ⚠️ **Texto pessoal**: a cerca de sessão anonimizada recusa gravar (`ModifyService._assert_line_meta_is_allowed`), a exclusão de conta apaga (`account._scrub_item_meta`) e a exportação de dados inclui (`account_export.ITEM_META_QUERY_PATHS`). A loja grava pelo op `replace_sku` com o mesmo SKU, que troca o `meta` mantendo `line_id` e quantidade |
| `items[].meta.options` | `list[dict]` | loja (`POST /api/v1/cart/lines/` → `shop/services/cart.add_item(options=)`), PDV (`pos._resolve_payload_options` em `build_session_ops`), edição de encomenda (`order_edit.add_new`), recompra/transferência da concierge (revalidam pelo `{group, ref}`) · iFood (`ifood_orders._map_options`, sem `ref`) | `ItemPricingModifier` (preço = produto + opções relidas pelo `ref`, só `pricing_policy=internal`), `kds._build_routable_items` (observação = `product_options.kitchen_note`), sacola (`options_summary`, `has_options`), comanda do PDV e `pos_edit_session.cart_payload` (`options` sem `consumes`) | **Escolhas no produto** (Fase 1, dono 02/10/2026): `[{group, group_label, ref, name, qty, unit_price_q, consumes}]`, resolvidas por `shop/product_options.resolve_selection` a partir do cadastro (`Product.metadata.option_groups`); o cliente só manda `{group, ref}`. `consumes` é CONGELADO na linha (o que a opção gasta) e é o que a venda baixa: `shop/services/made_to_order` (ADR-040) tira `qty do insumo × qty da opção × qty da linha` na mesma directive da ficha, convertido para a unidade-base do insumo quando a grafia difere na mesma dimensão (`g` → `kg`). Opção sem `ref` (iFood) não baixa. Linha igual = mesmo SKU + mesma `product_options.signature`. O nome da linha leva o resumo (`"Croque Monsieur (+ Ovo frito)"`), e é ele que sai na NFC-e: uma linha só, preço unitário = produto + opções. O resumo da cozinha é derivado, nunca gravado em `meta.notes`. Opção sem `ref` (iFood) é ignorada pelo preço (externo) e pela cozinha (a nota do iFood já a traz). Não é texto pessoal. |
| `items[].meta.catalog_link` | `dict` | **só iFood**, direto em `OrderItem.meta` e `Order.snapshot.items` (não passa por Session): `shop/services/ifood_item_sku.resolve_items`, chamado por `ifood_ingest.normalize_items` (ingestão e releitura do `ORDER_PATCHED`) | `stock._alert_unknown_sku` (frase do aviso), suporte e B.I. (de onde o SKU saiu) | **De qual código do iFood saiu o SKU da linha** (#2326, 13/11/2026). `{source, remote_sku, remote_item_id}`. `remote_sku` é o `externalCode` do item (ou o id, quando o iFood não mandou código); `remote_item_id` é o `id` do item no cardápio deles. `source`: `"binding"` (o `CatalogBinding` confirmado do canal e da conta, casado pelo `resource_id` ou pelo `external_product_ref`, deu o SKU da casa), `"external_code"` (o `externalCode` já é um `Product.sku`), `"unbound"` (nenhum dos dois: a linha fica com o código do iFood e o aviso `stock_unknown_sku` sai na reserva) e `"ambiguous"` (vínculos levam o mesmo item a produtos diferentes: não se desempata, fica como `unbound` e o aviso diz que há mais de um produto ligado). O vínculo vence o `externalCode`: é decisão humana registrada. O pedido nunca é recusado por isso |
| `items[].meta.weighed` | `dict` | POS `build_session_ops` (a partir de `shop/services/weighed_sale.apply_to_payload`) | projection do tab (`_tab_payload_weighed`), prévia do tab | **Venda por peso** (`Product.unit == "kg"`; o mesmo preço do catálogo é o preço DO QUILO): o que o operador tinha em mãos e o que isso virou. `{entry, weight_g, price_per_kg_q, total_q, label_q?, by}`. `entry`: `"label"` (digitou o valor da etiqueta; o peso é o MAIOR em gramas cujo valor não passa dela) ou `"weight"` (digitou o peso — só com `Shop.defaults.pos.weighed_weight_entry`). `qty` da linha = `weight_g / 1000` (kg, 3 casas); `unit_price_q` = preço do quilo. ⚠️ **Registro, não preço**: o kernel reprecifica a linha pelo catálogo a cada passagem. Produto por peso sem preço do quilo não vende (`price_missing`). `by` é o username de quem digitou |
| `items[].meta.pos_authorship` | `dict` | **um escritor só**: `shop/services/pos_intent.stamp_line_authorship`, chamado por `pos._replace_session_ops` (salvar, fechar e editar encomenda passam todos por ele); `build_session_ops` só copia | `backstage/api/pos_concurrency.tab_command` (`line_authors` na resposta), projection do tab (`build_open_tab`, `authorship` por item), PDV (`PosCartPanel`, "Lançado por / Editado por") | **Quem lançou e quem editou a linha da comanda.** `{created_by, created_label, created_at, updated_by?, updated_label?, updated_at?}`. `*_by` é o `User.pk` do operador, como texto: identificador ESTÁVEL, que sobrevive a renomear a pessoa. `*_label` é o nome legível (`get_full_name()` ou o username) **congelado no ato**, nunca derivado na leitura: renomear alguém depois não reescreve quem era. `*_at` é ISO 8601. `created_*` é gravado uma vez, quando a linha nasce, e nunca muda; `updated_*` a cada mudança do que o operador controla (SKU, quantidade, observação, desconto de linha, entrada de peso). Reprecificação pelo catálogo não é edição de ninguém. Linha que já existia sem carimbo não ganha `created_*` inventado. O cliente não escreve: o parser do intent copia campo a campo e descarta o que vier com esse nome. Sem operador identificado (username sem `User`), o save é recusado (`operator_unidentified`) |
| `tab_ref` | `string` | POS tab service | POS tab service, projections | Referência canônica da comanda. Aceita texto curto alfanumérico; referências numéricas de até 8 dígitos continuam normalizadas com zeros. Ex: `"00001007"`, `"MESA ANA"` |
| `tab_display` | `string` | POS tab service | POS UI, Order.data | Rótulo curto para operador. Em numéricos, remove zeros à esquerda; em texto, preserva o rótulo informado. Ex: `"1007"`, `"mesa ana"` |
| `tab_number` | `string` | `shop/services/pos.rename_pos_tab` (no primeiro renomear) | `build_open_tab` (`tab_number`) → barra de contexto do PDV | O número original da comanda ("1007") quando ela foi renomeada ("Mesa 6"): a barra mostra o nome grande e "#1007" pequeno. Ausente numa comanda nunca renomeada (vale o `tab_ref`) |
| `view_link_rev` | `int` | `shop/services/order_view_link.revoke` (só ao revogar; ausente = 0) | `order_view_link.capability`/`verify` (selo do link do aviso), `customer_orders._capability_session_can_access_order` (revalida a cada leitura) | A revisão do link do pedido que o aviso leva (`/pedido/<ref>~<selo>`, DEV-2026-093, atualização da D5/X6 em 25/11/2026). O selo é `HMAC(SECRET_KEY, "order-view", ref, view_link_rev)`, truncado a 128 bits em base64url, sem estado no banco. Revogar é somar 1: todo link já enviado deixa de abrir na hora, inclusive no navegador que já tinha trocado o selo (a sessão guarda a revisão da troca em `shopman_order_capability_refs`). Validade: pedido aberto e mais 7 dias depois de entregue, concluído, cancelado ou devolvido. O selo abre SÓ este pedido: não loga, não abre conta, sacola, histórico nem tempo real |
| `seating_spot_ref` | `string` | `shop/services/pos.set_pos_tab_seating` (via `POST pos/tabs/rename/` com a chave `seating_spot_ref`) e `move_pos_tab_lines` (o Transferir para uma mesa LIVRE abre a comanda nova já nela; `POST pos/tabs/move-lines/` com `seating_spot_ref`, dono M=1, 13/10/2026) | `build_open_tab`, `POSTabProjection`, `projections/seating.open_tabs_by_spot` (mesa ocupada no Salão), `_mark_tab_committed` → `Order.data` | **Vínculo OPCIONAL comanda × mesa** (dono, 04/10/2026): o `ref` do `SeatingSpot` escolhido com um toque ao dar nome à comanda. Ausente = comanda sem mesa (balcão, ou ninguém escolheu); uma mesa tem no máximo uma comanda aberta |
| `kitchen_released_at` | `string` (ISO datetime) | `lifecycle.activate_preorder` (`_stamp_kitchen_released`, o despertador tocou ou `release_preorder_now` antecipou) | `lifecycle.awaits_kitchen_release` (encomenda liberada não espera mais); `backstage/projections/bi_preorder_kitchen` (B.I., Produção › Encomendas na Cozinha: espera da chegada ao "Iniciar" e preparo do "Iniciar" ao "Pronto", por pedido) | Quando a encomenda saiu da espera e entrou no fluxo do dia: tickets na Cozinha (se houver item de cozinha) e baixa. Escrito uma vez. Ausente em pedido do dia (vai à Cozinha no aceite) |
| `transferred_from` | `dict` | `shop/services/pos.move_pos_tab_lines` (comanda NOVA criada pelo Transferir) · `shop/services/session_transfer.accept` (sacola recriada noutro canal, OC-15) | `build_open_tab` (selo "Transf. da #13"), CommitService → `Order.data` | **De onde a sacola veio.** Duas formas, e quem as separa é a chave que só uma tem. **Sacola entre canais** (OC-15): `{channel_ref, session_key, rev, at, by}`, o canal e a chave da sessão de origem, a revisão que foi transferida, quando e quem aceitou; sem `tab_ref`/`tab_display`, então os leitores da comanda (`transferred_from_label`, `_transferred_from_view`) não mostram selo nenhum; as diferenças ficam no recibo da origem (`transfer_receipt`). **O rastro da comanda** (dono, T1=1, 13/10/2026): `{tab_ref, tab_display, session_key, at, by}` da comanda de onde os itens saíram. Só na comanda criada pela transferência (o destino que já existia não ganha rastro). Nada por item. O evento vai ao log da sessão: `lines_transferred_out` na origem e `lines_transferred_in` no destino (`SessionEvent`, payload `{from_tab_ref, to_tab_ref, new_tab, items: [{sku, name, qty}]}`) |
| `transferred_to` | `dict` | `shop/services/session_transfer.accept` (na sessão de ORIGEM, que fica `abandoned` no mesmo gesto) | quem lê a sacola pausada para dizer onde ela está (a Nice e a loja, OC-17/OC-18) | `{channel_ref, session_key, at}`: para onde a sacola foi. Só na origem de uma transferência aceita; a origem nunca vira pedido, então não vai ao `Order.data` |
| `transfer_receipt` | `dict` | `shop/services/session_transfer.accept` (na ORIGEM) | `session_transfer.accept` (o reenvio do mesmo aceite devolve este recibo em vez de transferir de novo, X4) | O recibo da transferência: `{offer_id, source_channel, source_key, rev, dest_channel, dest_session_key, accepted_by, actor, at, source_total_q, dest_total_q, differences, carried_lines, carried_units, merged}`. `carried_lines`/`carried_units` dizem o que entrou no destino (linhas e unidades, `"3"` ou `"1.5"` com item de peso; a loja diz "Entraram 3 itens da sacola do WhatsApp."); `merged` é verdadeiro quando os itens entraram numa sacola que o destino já tinha. `offer_id` identifica a oferta (canal, chave e revisão da origem e o canal de destino); `accepted_by` é o `customer_ref` de quem aceitou; os totais são `sum(line_total_q)` antes e depois. `differences` lista, `[{kind, ...}]`, o que não chegou igual: `price_changed` `{sku, name, from_q, to_q}` (preço unitário do canal de destino), `qty_reduced` `{sku, name, from_qty, to_qty}`, `unavailable` `{sku, name, qty}`, `fulfillment_not_available` `{fulfillment_type}`, `payment_not_available` `{method}`, `coupon_not_applied` `{code, reason}` (o `reason` é o código da porta do cupom, ex. `coupon_wrong_channel`) e `details_not_carried` `{fields}` (sacola anônima: endereço e presente não viajam para a conta de quem aceitou). Não vai ao `Order.data` |
| `pos_operator` | `string` | POS tab service | POS projections, Order.data | Username do operador que tocou o POS tab por último (abrir em outra estação reescreve) |
| `pos_opened_by` | `string` | POS tab service (só na criação da conta: `open_pos_tab`, `reserve_next_free_pos_tab`) | Quadro do PDV ("Aberta às 14:05 por Fran") | Username de quem pôs a comanda em uso; nunca reescrito (#2443) |
| `pos.reservation_request_id` | `string` | `reserve_next_free_pos_tab` (o `client_request_id` da "Próxima livre") | a própria reserva: a mesma chamada repetida devolve a comanda já reservada | Chave da tentativa que reservou a comanda (#2443). Vai com o bloco `pos` para `Order.data.pos`, sem leitor lá. |
| `last_touched_at` | `string` | POS tab service | POS projections | Timestamp ISO da última interação operacional |
| `pos_edit` | `dict` | `shop/services/pos_edit_session.open_edit_session` (API `POST pos/preorders/<ref>/edit-session/`), regravado pelo autosave (`pos._save_edit_session`) | `pos_edit_session.is_edit_session` (recusa de `fire_pos_tab` e `close_sale`), `build_open_tab` (`edit_of`, `tab_display` "Encomenda <ref>") | **A comanda virtual da edição de encomenda** — a tela de venda em modo edição (WP-E6). `{order_ref, base_revision, started_by, started_at}`: de qual pedido é a edição e a revisão `edit` que ele tinha ao abrir (reabrir com o pedido igual retoma; com o pedido mudado, abandona e refaz). A sessão tem `handle_type="pos_edit"`, `handle_ref=<ref do pedido>`, `pricing_policy="external"` (o item que já estava mostra o preço VENDIDO) e **nunca** `tab_ref`: não aparece no quadro nem cria `POSTab`. Não dispara cozinha nem vira venda; o gesto dela é "Salvar alterações" (`order_edit`), e "Descartar" a abandona |
| `fired_lines` | `list[str]` | POS `fire_pos_tab` (`session.save`); refeito nas duas comandas por `pos._carry_kitchen_state` ao transferir/separar/juntar | `_tab_payload` (flag `fired` por item) | Marker UI de quais `line_id` da comanda já foram disparados à cozinha (KDS). Mirror do ledger autoritativo (tickets KDS por `session_key`, que sobrevive ao commit); escrito direto, sem re-pricing. Disparo progressivo curso-a-curso. **Não propagado ao Order.data** — o ledger pós-commit são os próprios `KDSTicket` |
| `fired_qty` | `dict[str, int]` | POS `fire_pos_tab` (`session.save`); passa ao destino com o `line_id` novo em `pos._carry_kitchen_state` | `_tab_payload` (`fired_qty` por item) | QUANTAS unidades de cada `line_id` foram à cozinha, escrito no disparo. O `fired_lines` acima já responde "foi?" (a linha vai INTEIRA — não existe meia-linha); este número responde a outra pergunta: a linha enviada **encolheu** depois? Reduzir de 3 para 2 algo que a cozinha já está fazendo é a SOBRA que o balcão precisa ver antes de fechar. Gravado só para a linha que o ledger confirmou; apagado por `line_id` no unfire. No unfire PARCIAL (`cancel_fired_pos_tab_lines(quantities=…)`, a conta diminuiu uma linha enviada; decisão do dono 10/10/2026) passa a valer o que sobrou na cozinha. **Não propagado ao Order.data** |
| `kds_inherited_lines` | `list[str]` | `shop/services/pos_offline_sale.py` (`reopen_tab_with_leftovers`), `pos._commit_sale_session`, `pos._carry_kitchen_state` (a linha herdada que muda de comanda segue herdada, com o `line_id` novo) | `adapters/kds.fired_line_ids_for_session` (soma ao ledger) | `line_id` que já estão na cozinha num ticket de OUTRA sessão (a comanda antiga, fechada pela venda sem conexão) e passaram para esta: contam como já enviados, para não voltarem ao KDS nem no Enviar nem no commit. Lido pela `session_key`, que o pedido herda: **não propagado ao Order.data** |
| `fiscal` | `dict` | POS checkout · checkout da loja (`storefront/api/views.CheckoutView`, entrega E retirada; sempre gravada, `{}` quando não há CPF) · concierge (`set_fulfillment`, `tax_id`) | Order.data · `DeliveryFiscalIdentityRule` (commit) | Preferências fiscais capturadas no checkout: `{issue_document, tax_id}`. ⚠️ Entrega a domicílio cuja NFC-e vai sair (`fiscal.emission_expected`) não entra com `tax_id` inválido nem sem endereço estruturado completo (`shop/services/delivery_fiscal_identity.py`). Sem `tax_id` a entrega ENTRA e a nota sai presencial, consumidor não identificado (`services.fiscal.delivery_issues_as_presential`; decisão do dono, 13/10/2026, que substitui a de 24/09, quando o CPF era exigido). ⚠️ `fiscal.tax_id` é o CPF PEDIDO nesta nota, não identidade: nunca vira `customer.document` sozinho (pode ser o do marido, o da empresa) — só com a ordem explícita `save_receipt_tax_id` no payload do intent (PDV) ou `save_fiscal_tax_id` no checkout da loja (a pessoa respondeu "guardar no seu cadastro?"; a ordem não é persistida). Na loja (decisões do dono, 25/09/2026): na RETIRADA o `tax_id` é o "CPF na nota?" do balcão, opcional; guardar só preenche cadastro SEM documento — igual ao do cadastro só usa, diferente vale só para a nota, e documento de OUTRA conta nunca vira identidade nem é revelado: a resposta do checkout não diz nada sobre o guardar (é a mesma, byte a byte, tenha gravado ou não; o desfecho fica só no log do servidor, sem dado pessoal), e o documento fica como preferência da nota (`Customer.metadata.note_tax_id`) para a próxima visita também não denunciar a diferença (`shop/services/customer_tax_id.save_to_customer`; decisão do dono, 25/09/2026). Na próxima vez a loja LÊ `customer.document`, sem ele o `Customer.metadata.note_tax_id`, ou, sem os dois, o `fiscal.tax_id` do último pedido de entrega do mesmo `customer_ref` e pré-preenche o campo, só para a própria pessoa (`shop/projections/delivery_fiscal.delivery_tax_id_prefill`) |
| `receipt` | `dict` | POS checkout | Order.data, NFCeEmitHandler (e-mail da nota) | Preferência de comprovante: `{channels: [print\|email], email}` — canais MULTI: imprimir E enviar não competem; lista vazia = sem comprovante. ⚠️ `receipt.email` é fato DA VENDA e NUNCA vira `customer.email` sozinho (pode ser o do contador, o do marido); só com a ordem explícita `save_receipt_contact` no payload do intent — que não é persistida, é decisão de quem fecha |
| `is_gift` | `bool` | CheckoutView, API (`set_data`) | CommitService, KDS/Saída | `True` quando o pedido é presente (entrega para terceiro). Só presente quando é presente. Ver [GIFT-UX-PLAN](../plans/completed/GIFT-UX-PLAN.md) |
| `recipient` | `dict` | CheckoutView, API (`set_data`) | CommitService, KDS/Saída | Destinatário do presente: `{name, phone}`. **Não** é identidade (não vira Customer) nem sobrescreve o comprador. Integridade garantida por `shop.policies.gift.build_gift_data` (nunca parcial). **Obrigatório só na ENTREGA**; em retirada ("embalar para presente") é opcional/omitido |
| `gift_message` | `string` | CheckoutView, API (`set_data`) | CommitService | Mensagem do presente para o destinatário. **Separada** de `order_notes` (operacional/cozinha). Opcional; só presente quando informada |
| `gift_hide_values` | `bool` | CheckoutView, API (`set_data`) | CommitService, vias/etiqueta, KDS | `True` para tirar os preços dos papéis da casa (etiqueta, vias, cartão). A NFC-e sai sempre com os valores, e com cobrança na porta o valor a cobrar continua no papel (`order_documents._values_are_hidden`). Só presente quando `True` (ausência = mostrar valores) |
| `preorder_over_plan` | `dict` | PDV (`shop/services/pos.build_session_ops`, só quando a encomenda passa do plano da data e o gerente VERIFICADO assinou, D-041) | `shop/services/stock.over_plan_approved_skus` / `plan_locked_skus` (a reserva); chega selado em `Order.snapshot["data"]["preorder_over_plan"]` (NÃO é copiado para `Order.data`) | A liberação da encomenda acima do plano: `{reason: "preorder_over_plan", lines: [{date, sku, requested_qty, planned_qty, unclaimed_qty}], approved_by, approved_at, note}` (quantidades como texto decimal). `note` é o motivo que o gerente escreveu no diálogo "Autorizar a venda" (texto livre, opcional, uma linha de até 200 caracteres; `""` quando ele não escreveu), lido do carimbo assinado e nunca do corpo da venda (#3688); a "Promessa em risco" do Gestor (`backstage/projections/order_promise.read_for`) diz quem liberou e esse motivo no item que passou do plano. O plano da data é o teto da venda (dono, 28/11/2026, DEV-2026-099): com lote planejado para a data, o que passa dele só vira demanda sem lote na reserva para o SKU e a data liberados aqui; sem ela, o portão de commit (loja, WhatsApp, remarcação) recusa (`insufficient_supply`). Venda já consumada fora do portão (PDV, iFood) segue registrando demanda: recusar cancelaria uma venda real, e o PDV já trava antes, no gerente. Data sem lote não passa por aqui (pedido à Produção, D2) |
| `legal` | `dict` | CheckoutView do storefront (`presentation.legal.order_legal_snapshot`, via `set_data`) | ninguém edita; chega selado em `Order.snapshot["data"]["legal"]` (NÃO é copiado para `Order.data`) | Quais Termos e Privacidade valiam quando o pedido foi feito: `{version: "AAAA-MM-DD", archived: bool, privacy_url, terms_url, privacy_sha256?, terms_sha256?}`. URL = cópia permanente em `/documentos-legais/<privacidade\|termos>/<versão>.html` (append-only, `scripts/check_legal_archive.py`). Os `*_sha256` só existem com `archived: true` — a versão é arquivada depois do deploy, porque a lista de operadores depende do ambiente. Sem PII |
| `customer_rating` | `dict` | `OrderRateView` (storefront tracking) | `OrderAdmin` (coluna + detalhe), dashboard do Admin (média móvel + comentários), alerta `low_rating` (nota ≤2) | Avaliação do pedido pelo cliente: `{rating, comment, submitted_at, source}`. Só presente após o cliente avaliar. Loop fechado (RATING-LOOP-PLAN): a loja lê a nota no Admin e é avisada em nota baixa. **Ouvidoria** (27/10/2026, `shop/services/customer_contact.py`): nota até 3 oferece "Quero falar com o responsável"; aceito, vira o evento `customer_contact_requested` `{rating}` + aviso `orders`, fechado pelo "Resolvido" do Gestor (evento `customer_contact_resolved` `{note}`). A mesma ouvidoria abre sem nota quando o cliente quer cancelar com o preparo já começado (06/11/2026, `policies/customer_cancellation.py`): evento `customer_contact_requested` `{origin: "cancellation"}`. O comentário NÃO é copiado para evento nem aviso: mora só aqui, e a exclusão de conta apaga `comment` (a nota fica). O convite para avaliar no Google (`search.google.com/local/writereview?placeid=` do `Shop.place_id`) aparece para TODA nota. Ver [[project_customer_rating_intent]] |

#### Origem da coordenada do endereço

`delivery_address_structured.coordinates_source` usa vocabulário fechado:
`"pin"` (ponto confirmado no mapa/localização), `"geocoded"` (geometria da
sugestão aceita sem movimento) ou `"saved"` (endereço já salvo escolhido). No
checkout web o ponto confirmado é persistido exatamente; o reverse geocode só
descreve esse ponto e nunca o troca pelo centroide do provedor. `accuracy`,
histórico de movimentos, consulta, CEP e permissão não são persistidos nem entram
na telemetria do fluxo. A conferência opcional endereço × localização usa
`accuracy` e timestamp somente em memória; seu resultado também não entra em
`Session.data`, `Order.data`, perfil ou storage do navegador. Só uma nova seleção
explicitamente confirmada segue pelo contrato existente.

### Chaves de sistema (geridas pelo Core)

| Chave | Tipo | Escrito por | Lido por | Descrição |
|-------|------|-------------|----------|-----------|
| `checks` | `dict` | WriteCheckResultService, ModifyService (reset) | CommitService, StockReleaseHandler, CheckoutView | Resultados de checks: `{check_code: {rev, at, result}}` |
| `issues` | `list[dict]` | WriteCheckResultService, ModifyService (reset) | CommitService, ResolveIssueService, admin, CheckoutView | Issues de validação: `[{id, code, source, blocking, message, data}]` |

### Paths permitidos via `set_data` (OpSerializer)

O `ModifyService` aceita operações `set_data` nas seguintes paths:
`customer`, `delivery`, `payment`, `notes`, `meta`, `extra`, `custom`, `tags`,
`discounts`, `fees`, `tip`, `coupon`, `source`, `operator`, `table`, `tab`,
`fulfillment_type`, `delivery_address`, `delivery_address_structured`,
`delivery_date`, `delivery_time_slot`, `order_notes`,
`is_gift`, `recipient`, `gift_message`, `gift_hide_values`.

Paths **proibidas** (geridas pelo sistema): `checks`, `issues`, `state`, `status`,
`rev`, `session_key`, `channel`, `items`, `pricing`, `pricing_trace`, `__`.

### Exemplo completo

```json
{
  "customer": {"name": "João Silva", "phone": "5543999990001", "notes": "Alergia a nozes"},
  "fulfillment_type": "delivery",
  "delivery_address": "Rua das Flores 123 - Centro - Londrina",
  "delivery_date": "2026-04-01",
  "delivery_time_slot": "slot-09",        // encomenda; hoje no PDV vira "14:00-14:30"
  "order_notes": "Sem cebola",
  "origin_channel": "whatsapp",
  "coupon_code": "WELCOME10",
  "checks": {
    "stock": {
      "rev": 3,
      "at": "2026-03-30T10:00:00Z",
      "result": {
        "holds": [{"hold_id": "H-1", "expires_at": "2026-03-30T10:30:00Z"}]
      }
    }
  },
  "issues": []
}
```

### Decisão em sombra do framework conversacional

`ConversationalDecision` e `ConversationalOutcome` (`shopman/shop/models/conversational.py`, N5 do
[plano do adaptador da Nice](../plans/COMERCIO-CONVERSACIONAL-ADAPTADOR-NICE-PLANO.md)) não são JSON de
sessão: são tabelas só de acréscimo. O campo `document` da decisão é o `DecisionRecord` do framework
(`packages/conversational-commerce/spec/01-contracts.md`), e o resultado segue o `OutcomeEvent` de lá. A forma
mora no contrato do framework e não se redefine aqui. O armazenamento do framework (N8) usa outras
três tabelas, também só de documentos do contrato: `ConversationalEpisode` (o `Episode` vigente,
uma linha por episódio, com comparar e gravar), `ConversationalRecord` (cada registro gravado no
episódio, só acréscimo, com a identidade do evento única) e `ConversationalWork` (a caixa de
saída, gravada na mesma transação do estado). Nenhuma chave nova em `Session.data`, `Order.data` ou
`Directive.payload`.

### Concierge de WhatsApp

O concierge ([plano](../plans/WHATSAPP-CONCIERGE-PLAN.md), [ADR-026](../decisions/adr-026-concierge-lingua-do-modelo-dinheiro-do-codigo.md))
guarda a conversa em **modelos próprios**, não em JSON de sessão: `Conversation`
(uma por assinante do ManyChat: telefone, `customer_ref`, `session_key` da sacola,
orçamento vigente `quote`, estado, contadores de turno e tokens) e
`ConversationMessage` (a transcrição em blocos no formato da API do modelo), em
`shopman/shop/models/concierge.py`. Na `Session` do pedido ele escreve estas chaves,
pelas ferramentas em `shopman/storefront/concierge/tools.py` (e o desconto, por `discount.py`):

| Chave | Valor | Para quê |
|---|---|---|
| `origin_channel` | `"whatsapp"` | o pedido é roteado como qualquer pedido de WhatsApp (notificação, Gestor) |
| `concierge` | `{"conversation_id": <Conversation.pk>}` | ligar a sacola/pedido à transcrição no Admin e achar o pedido feito nesta conversa (`conversation/closing.py`), que abre a quem está nela sem provar o número |
| `concierge_discount` | `{coupon_code, discount_q, max_percent, conversation_id, at}` | o desconto que a Concierge concedeu nesta sacola (dono, 03/10/2026; `storefront/concierge/discount.py`). Presente = já concedido: é o "uma vez por pedido". `coupon_code` é o cupom `CONCIERGE-…` de uso único que entrou em `coupon_code` pelo caminho do cupom do site; `discount_q` é o que o modifier de fato aplicou; `max_percent` é o teto vigente na hora (texto decimal); `at` em ISO 8601. Não é copiada para o pedido: a origem do desconto no pedido é o cupom (`Order.snapshot.pricing.coupon`) e o evento `concierge_discount` |

O `quote_token` que prende a confirmação ao orçamento vive em `Conversation.quote`, não
na sessão: mudou a sacola, o token muda, e `place_order` recusa o antigo.

Contrato conversacional v2 (ativação pendente de gates): Conversation identifica
provider + account + transport_channel + subject opaco; account legado permanece
`legacy_unverified`. `turn_fence`/`claim_until` são claim e posse; `last_order_ref`
é referência ao owner Order; `handoff_sync_state` é evidência do espelho remoto.
Message.envelope guarda version, event_id íntegro, account_id/provider/canal,
subject, autenticação, timestamps, correlation_ref e payload_hash; saída guarda
turn_fence, content_hash, quote_token/disclosure apresentados e code técnico.
`consumed_by` liga entrada ao fence que persistiu seu resultado, sem inferir
consumo por posição. `transport_state` distingue legacy/prepared/executing/accepted/
not_applied/unknown; `delivered` legado não comprova receipt do fornecedor.
A retenção continua sob G04; hashes não promovem identidade/consentimento.

`Conversation.quote` v2 contém token, `code` (o código curto da confirmação sem identificador,
ADR-050: nunca repete o do resumo anterior da conversa, #3291), session_key, customer_ref/phone vinculados,
snapshot factual, revision de Session, payment_method selecionado, total_q completo,
lines_total_q, issued_at e validity=`session_open_and_current_policy`. Sem TTL comercial inventado: Session aberta, holds, preço, data/slot são revalidados; G05 decide eventual validade adicional. Não concede autorização: Message de revisão aceita pelo
provider + nova entrada verificada são a evidência; replay usa IdempotencyKey.
A passagem da sacola da conversa para a loja é a oferta de `shop/services/session_transfer.offer`
(OC-15), que viaja em `AccessLink.metadata["cart_transfer"]`: `{offer_id, source_channel, source_key,
rev, total_q, dest_channel, customer_ref, actor, at, items_only}` (`customer_ref` é o dono da sacola na hora da
oferta, vazio na sacola anônima; `items_only` é o convite pela autoridade de sacola, OC-18/#3529, que
leva só itens, quantidades e a data e o horário da fornada, e vem com `AccessLink.metadata["cart_only"] = true`:
a troca gasta o link sem abrir sessão e a sacola chega sem dono). Oferecer não toca a origem nem a conversa; quem transfere é
`session_transfer.accept`, na troca do link (`storefront/api/auth.exchange_access_token`), e o recibo
fica na origem (`Session.data["transfer_receipt"]`). `cart_session_key` no mesmo metadado é outra
coisa: a sacola da loja que segue dentro da própria loja (login pelo código NB, travessia do navegador
embutido), adotada no mesmo canal pelo mesmo `accept`, sem recriar linha.

O caminho inverso, da loja para a conversa (OC-16, C02), é a mesma oferta guardada no estado do
código `NB-` (`doorman.link_state`, uso único, TTL do código) sob a chave
`conversation_cart_transfer` (`session_transfer.offer_to_conversation`, chamado por "Continuar pelo
WhatsApp", `POST /api/v1/cart/continue-in-conversation/`). A chave é outra de propósito: se a
mensagem cair no fluxo de login, o access link a carrega e a troca do link a ignora. Quem aceita é a
Nice (`concierge/cart_arrival.py` → `tools.receive_site_cart` → `session_transfer.accept`), e a
conversa guarda a última oferta aceita em `Conversation.flags["cart_arrival"]` = `{code, offer}`
(`offer` = a mesma `as_metadata()`): o mesmo código outra vez pede o aceite de novo e recebe o recibo
gravado (X4), nunca soma de novo. **Destino com sacola com itens** (decisão do dono, 24/11/2026,
que muda o §4.5 do plano): os itens que chegam ENTRAM nela, de forma explícita (quem aceita tocou em
trazer); o mesmo item soma a quantidade pelo `cart_service` (estoque e limites do destino), e o que não
coube vira diferença. A sacola que recebe guarda o que já tinha escolhido (data, recebimento, endereço,
cupom; só se completa o que faltava) e ganha `transferred_from`. Não há pergunta "qual fica", nem no site
nem na Nice.

Triagem (D32, 02/10/2026; `shopman/storefront/concierge/triage.py`): cada entrada do turno
ganha `ConversationMessage.envelope["triage"]` e a conversa guarda a última em
`Conversation.flags["triage"]`, ambos `{intent, urgency, destination, summary, source,
escalated_by, answered_by}` (a da conversa também `message_ids`, as entradas que ela cobriu, e `at`, ISO 8601). `intent` é uma das 12 referências de
`intent_pilot.DEFAULT_INTENTS`; `urgency` é `now`/`today`/`can_wait`; `destination` é
`answer` (o bot responde), `team` (equipe, cartão no sino do Gestor) ou `other_desk` (vaga,
parceria, fornecedor: Admin, sem acordar o balcão); `source` é `rules`,
`jev` (o Jev, com `CONCIERGE_TRIAGE_WITH_MODEL` ligado), `intents` (a leitura em partes), `default`, `failures` ou `verification` (o "vou verificar" sem resposta no segundo prazo); `escalated_by` é vazio, `order_not_closed`, `no_useful_answer`, `allergy_offer_accepted` ("sim" à oferta da equipe para alergia grave), `verification_timeout` (a pergunta à equipe passou do segundo prazo sem resposta, `intent=human`, `destination=team`) ou `cancel_order` (pedido de cancelamento que o cliente não poderia fazer pelo site, regra da casa R4, `intent=order`, `destination=team`); `answered_by` é vazio, `allergy_notice` (pergunta de alérgeno respondida com o aviso de produção compartilhada da casa e os alérgenos declarados do produto citado), `allergy_ask_which` (alergia sem dizer a quê: a Concierge pergunta) ou `allergy_notice_after_ask` (a resposta a essa pergunta, respondida), com `intent=allergy` e `destination=answer` (dono, 03/10/2026, `concierge/allergens.py`), `self_cancel` (pedido de cancelamento que o próprio cliente poderia fazer pelo site: a Concierge pergunta; `intent=order`, `destination=answer`) `cancel_answer` (o "sim" ou "não" à pergunta de cancelamento) ou `identity` (pergunta de quem atende, "com quem eu falo?", "é robô?": a frase fixa da R8, `intent=house_info`, `destination=answer`, sem consultar o Jev).

Cancelamento pela Concierge (dono, 03/10/2026; `shopman/storefront/concierge/cancellation.py`):
a pergunta de confirmação fica em `Conversation.flags["pending_cancel"]` = `{order_ref, asked_at,
request}` (`asked_at` ISO 8601; vale 30 minutos; `request` é a fala do cliente, até 300 caracteres).
Só o "sim" no turno seguinte cancela; qualquer outra fala apaga a chave. O cancelamento passa por
`customer_orders.cancel(order, actor="concierge")`, a mesma régua do site (`can_cancel`), e grava
`Order.data["cancelled_by"] = "concierge"`, o evento `concierge_cancelled` (ator `concierge`,
`payload = {note: "Cancelado pela Concierge a pedido do cliente: \"<fala>\"", conversation_id}`) e
uma nota na conversa (`ConversationMessage` `kind=note`).
Alteração do pedido pela Concierge (OC-11, Etapa III omnicanal, 24/11/2026;
`shopman/storefront/concierge/order_amendment.py`, ferramenta `amend_order`): o que está no ar fica em
`Conversation.flags["pending_amendment"]` = `{stage, kind, order_ref, at, options?, request?, token?, code?, reissues_pix?}` (`reissues_pix`: a prévia troca o Pix aberto pelo valor novo, e a confirmação pergunta antes ao gateway se ele já foi pago).
`kind` ∈ `reschedule_order`, `remove_item`, `change_address`; `stage` é `ask` (falta o que mudar: o horário,
o item ou o endereço; `options` são as escolhas numeradas mostradas, `[{n, ref?, name}]`), `confirm` (a prévia
saiu com o código; `request` é o que o cliente pediu, `{kind, day?, minutes?, time_text?, pick?, item?, qty?,
address?, structured?}`, com `structured` = o endereço montado na prévia, aplicado igual na confirmação; `token`
é o hash da prévia do `order_edit.plan` e `code` os quatro dígitos dele, ADR-050) ou `applied` (aplicada; o
mesmo código de novo responde "já está feita" e não aplica outra vez, X4). `at` ISO 8601; vale 30 minutos.
Outra fala apaga a chave, e a volta da equipe também. A confirmação recalcula a prévia sob a trava do pedido:
`token` diferente (o pedido mudou, X5) não aplica, e a prévia nova sai com outro `code`. A alteração passa por
`order_edit.edit(source="concierge:amend", actor="concierge", notify_customer=False)` e grava uma nota na
conversa (`ConversationMessage` `kind=note`, "Pedido alterado pela Concierge a pedido do cliente").
Avisos de pedido na conversa (OC-10, Etapa III omnicanal, 23/11/2026; `shopman/shop/services/notification.py`,
`_note_in_conversation`): aviso de pedido ENTREGUE pelo WhatsApp (backend `manychat` ou `whatsapp`) a um
contato que tem conversa (o assinante é o `subject` de um vínculo, ou o telefone é o `Conversation.phone`;
a conversa mais recente que não está encerrada) vira uma nota na transcrição: `kind=note`, `role=assistant`,
`text` = o aviso como a casa o monta (o mesmo do envio em texto livre; sem o código Pix quando saiu pelo
template aprovado, que não o leva) e `envelope` = `{version: 3, kind: "order_notice", order_ref, template,
backend, approved_template}` (`template` é o nome qualificado, ex. `order_ready_pickup`; `approved_template`
é `true` quando saiu pelo template da Meta). A hora é o `created_at`. Só grava: nada é reenviado, e falha ao
gravar não falha o aviso. Lida por `concierge/tools.py` (`_pix_sent_at`): na consulta do pedido que aguarda
pagamento, a nota (ou a resposta da Concierge já enviada) que traz o código Pix VIGENTE vira "Já te mandei o
código Pix por aqui às 14h12."
`Conversation.summary` recebe o resumo de uma ou duas linhas (redigido) a cada turno. O
filtro "triagem" do Admin lê `flags__triage__destination`.
Intenções no plural (OBS0310-Q, 03/10/2026; `shopman/storefront/concierge/intents.py`): o único
caminho do turno desde o WP-08 (19/11/2026), sem chave de liga e desliga. A triagem ganha `jev_scores` = `{ref: probabilidade}` que o Jev deu
neste turno (as 12 intenções e `multiple_parts`, a pergunta "a mensagem traz mais de uma coisa?",
feita só com a chave ligada; vazio sem Jev). Com parte sensível no turno, a triagem gravada é a do
turno inteiro: `source=intents`, `intent` a primeira parte de equipe (cancelamento grava
`intent=order`, `escalated_by=cancel_order`), `summary` com cada parte numerada e o que houve com ela
(`respondida`, `com a equipe`, `suspenso, a equipe fecha`). Alergia respondida pelo aviso da casa
dentro de uma mensagem com várias partes grava `source=intents` e o `answered_by` de sempre.
Sombra do Jev (D-028, 02/10/2026; `intent_pilot.shadow_triage`): mensagem de entrada ganha
`ConversationMessage.envelope["triage_shadow"]` = `{rules, rules_source, jev, jev_scores, latency_ms,
model, at}`: `rules`/`rules_source` como `triage.classify_rules`; `jev` é a intenção mais provável
acima de 0,5 (vazio se nenhuma); `jev_scores` é `{ref: probabilidade}` das 12; `latency_ms`
inteiro; `at` ISO 8601. Escrita só pelo ciclo do piloto, lida por `shadow_report`. Não muda a
decisão; vence com a mensagem (retenção da observação).
Leitura do turno pelo motor (02/12/2026; `turn_framework._record_reading`): cada mensagem de entrada lida
ganha `ConversationMessage.envelope["reader"]` = `{path, gate, acts, alternatives, fallbacks, moves,
templates}`. `path`: `ia` (a IA da rota `intents` leu), `portao` (o Jev ou outro caminho sem IA decidiu) ou
`regra_local:<motivo>` (a IA não leu e valeu a regra local; motivo = a classe do erro, `AIBudgetExceeded`/
`AIDisabled` do freio, `resposta_ilegivel`, `sem_conexao`); `gate`: o ato do portão do Jev (vazio sem ele);
`acts`: `[{act, fields}]` lidos (os campos podem trazer o trecho dito, `mention`); `alternatives`: as
outras leituras (o portão que discordou); `fallbacks`: as quedas do motor (`conference:*`,
`reference_failed:*`); `moves` e `templates`: o que o motor escolheu e disse. Escrita só pelo turno vivo;
diagnóstico, não muda a decisão; vence com a mensagem.
Régua da Concierge (OBS0310-K, fatia 1 do `docs/plans/CONCIERGE-ARQUITETURA-ALVO.md`;
`shopman/storefront/concierge/metrics.py`): o PRIMEIRO bloco de resposta de cada turno (`kind=reply`,
inclusive o aviso de handoff `purpose=handoff_ack`) grava em `ConversationMessage.usage` =
`{version: 1, layer, triage: {classifier, source}, calls: [...], input_tokens, output_tokens,
cache_read_input_tokens, cache_creation_input_tokens, cost_usd, latency_ms: {...}, unpriced_models?}`.
Os outros blocos do mesmo turno ficam com `usage = {}` (um registro por turno, sem contar duas vezes).
`layer` é quem respondeu: `framework` (o turno do motor), `media`, `turn_limit`, `context` (a porta da
casa, sem modelo: a entrada no site, a sacola da loja pelo código NB), `team` (o motor não respondeu e a equipe assumiu),
`handoff` (uma porta da casa chamou a equipe) ou `house_rule` (regra da casa: frase fixa de R7/R8, ou resposta segurada que virou handoff). `triage.classifier` é `jev` (registros anteriores ao WP-08 podem ter `anthropic`, `agent` e `agent_handoff`); `source` como
`envelope["triage"]`. `calls` tem uma linha por (etapa, modelo): `{stage: intents|jev, model,
provider: anthropic|typesafe, calls, input_tokens, output_tokens, cache_read_input_tokens,
cache_creation_input_tokens, cost_usd}`; os totais somam as linhas. `cost_usd` é estimativa em US$ pela
tabela de `shop/services/ai_pricing.py` (leitura de cache a 0,1 e escrita a 1,25 do preço de entrada;
Jev a US$ 0,042/M de entrada), `null` quando algum modelo está fora da tabela (listado em
`unpriced_models`). `latency_ms` em milissegundos inteiros: `total` (da ÚLTIMA entrada do turno até a
resposta gravada, inclui a espera `dispatch_delay_seconds` e a fila), `turn` (o processamento no worker),
e por etapa, quando houve, pelo relógio (chamadas ao mesmo tempo contam uma vez): `triage` (inclui o Jev da triagem), `jev`, `intents` (a leitura em partes).
Registros anteriores ao WP-08 trazem também `agent`, `model` e `tools` (o laço do agente). Os contadores da
`Conversation` (`input_tokens`, `output_tokens`, `cache_read_tokens`) eram do modelo da resposta e
param no WP-08, que apagou o laço; o gasto do turno mora só aqui. Desde o corte da Concierge (O7, 02/12/2026, D-045) o turno é só o do motor: `layer=framework`; as
camadas `intents`, `context` da memória, `courtesy`, `error` e `usage.intents` eram do turno antigo, apagado.
Registros anteriores a 03/10/2026 têm `usage = {}`.
Regras da casa (OBS0310-M, fatia F3 do `docs/plans/CONCIERGE-ARQUITETURA-ALVO-V2.md`;
`shopman/storefront/concierge/house_rules.py`): toda resposta (`kind=reply`, inclusive
`purpose=handoff_ack`) grava `ConversationMessage.envelope["house_rules"]` = `{version, held,
repaired, recorded, violations, replaced?}`. `version` é a versão da tabela (inteiro); `held`,
`repaired`, `recorded` são listas ordenadas de ids de regra (`R1`…`R14`) pelo efeito: `held`
(segurada; só aparece aqui quando escapou até a última trava, e vai também para o log
`concierge.house_rule_unenforced`), `repaired` (palavra consertada, a resposta saiu) e `recorded`
(só medida, hoje a forma R11 da resposta da casa). `violations` é `[{rule, effect, found}]`, com
`found` cortado em 80 caracteres (o que R13 acha vira `[dado pessoal omitido]`). As violações consertadas no turno vão no primeiro bloco.
`replaced` só existe no aviso de handoff que substituiu uma resposta segurada em `run_turn`: é o
mesmo formato, da resposta que não saiu (sem o texto dela). Nesse caso `Conversation.handoff_reason`
começa com `Regra da casa: R<n> <título>`. Registros anteriores a 03/10/2026 não têm a chave.
Devolução da equipe à Concierge (OC-13, Etapa III omnicanal, 23/11/2026; `service.return_to_concierge`,
atrás de `SHOPMAN_CONCIERGE["human_return_enabled"]`): a nota `kind=note` "Voltou para o concierge." tem
`envelope` = `{version: 3, kind: "returned_from_team", turn_fence, domain, revoked_inbound_ids, reason?}`.
`reason` só existe quando a volta não foi gesto de ninguém: `team_inactive` (`handoff_deadlines`, #3583) é o
prazo `confirmation.concierge_handoff_return_minutes` sem atividade da equipe, e o texto da nota diz o prazo.

`Conversation.flags["inbound_sweep"]` (`concierge/inbound_sweep.py`) = `{checked_at, pending_key, last_key,
reingested_at, returned_at, team_round, team_text, mute}`: o estado da varredura do que o ManyChat recebeu e não chegou
aqui. `mute` é `true` enquanto o aviso do contato que só entra pela varredura está aberto (#3958).

`Conversation.flags["handoff_team_at"]` (ISO; #3583, `concierge/handoff_deadlines.py`, `TEAM_AT_FLAG`): o último
Visto ou resolução do cartão `concierge_handoff`, guardado quando a mensagem nova do cliente reabre o cartão (a
reabertura apaga o Visto). É atividade da equipe para os prazos do handoff; só vale se for posterior ao
`handoff_at` da conversa, então a de um handoff antigo não conta. Lido por `handoff_deadlines.team_since`.
O aviso no bolso do dono é o alerta pessoal `concierge_handoff_waiting` (`shop/services/concierge_handoff_alerts.py`;
categoria `order`, severidade `critical`, para cada superusuário ativo), `source_ref = "conversation:<pk>"` e
`source_version` = a primeira mensagem do cliente depois da última atividade da equipe: um por espera, o da espera
nova substitui o anterior, e some quando a conversa sai da equipe ou o cartão é pego depois da mensagem.
`domain` é o que a Concierge releu na hora: `{session_key, cart: [{sku, qty}], open_order: {ref, status}
| null, notices: [{order_ref, template, at}]}`, com `notices` = as notas de aviso de pedido
(`envelope.kind = "order_notice"`, OC-10) gravadas desde que a equipe assumiu (`handoff_at`).
`revoked_inbound_ids` são as entradas do cliente ainda sem turno na hora da devolução: foram lidas e
respondidas pela equipe no Live Chat (o ManyChat não entrega ao Shopman o que a equipe escreve, D6),
ganham `consumed_by` = o `turn_fence` da devolução e a Concierge não as executa de novo (N19). Lista
vazia na volta sozinha do "vou verificar" vencido (#2836), em que ninguém da equipe assumiu e a
mensagem nova é respondida. A devolução também apaga `flags["pending_cancel"]`: um "sim" depois da
volta nunca cancela pedido (C08).
"Vou verificar" (WP-05, bloco 4 de `docs/plans/CONCIERGE-ARQUITETURA-ALVO-V2.md`;
`shopman/storefront/concierge/verification.py`): a parte de consulta (produto, horário ou entrega,
como funciona a casa) sem fato vira pergunta à equipe, e a conversa segue com a Concierge.

`Conversation.flags["engine"]` (`concierge/service.py`, `is_kernel`) = `"kernel"` na conversa que nasceu na Concierge nova
(`storefront/conversation/shell.py`). Ausente, quem atende é a antiga. Marca de nascença: ninguém a troca depois.

`ConversationMessage.envelope` da resposta da Concierge nova (`storefront/conversation/shelf.py`), além das chaves v3 do
envio: `read` é a mensagem inteira como a IA a lê, na última parte (`""` nas outras); `ask` é o id da pergunta da loja que
fecha a mensagem, ou `""`; `record`, na última parte, é o registro do turno `{at, steps, acts, cut, reasons, failures}`:
o que a IA pediu e disse, `[vaga, estado]` de cada mudança, as frases que a conferência tirou, por que a frase da casa
entrou e o tipo de cada erro fora da loja. O texto dos blocos da loja não entra no registro. `ask_kind` é o tipo dessa
pergunta (`consent`, `sealed:tax_id`, `sealed:location`). Na mensagem da pessoa, `receipt` = `[state, text, read, topic]` é o
que a loja respondeu ao documento ou ao cartão que veio nela: o texto fica guardado já sem o número.

`Conversation.flags["receipts"]` (`storefront/conversation/acting.py`) = `[[slot, text, read, topic], …]`, os 20 últimos:
o recibo de cada mudança que a conversa fez na sacola, gravado na mesma transação da mudança. A mesma vaga (`slot`)
devolve o mesmo recibo e não muda de novo. Recusa não entra. A rua do endereço salvo não entra: o recibo diz o apelido.

`Conversation.flags["avoids"]` (`storefront/conversation/reading.py`, `avoided`) =
`[{about, whose, words, at}, …]`: o que a pessoa avisou que evita. `about` é o alérgeno ou a restrição; `whose` é `""`
para ela mesma, ou como ela chama a outra pessoa (`"meu filho"`); `words` é o trecho da mensagem dela, literal, ou `""`
se o trecho não está em nenhuma mensagem dela desde o último silêncio de 24 horas; `at` é a hora (ISO). Um aviso por par
`about` e `whose`. Deixa de valer depois de 24 horas de silêncio. Fica mesmo que o resto do pedido seja recusado. Não vai
para a conta. Na exportação da conta sai só o aviso sobre a própria pessoa (`whose` vazio).

`Conversation.flags["asks"]` (`storefront/conversation/closing.py`) = `{n, open, later, told}`: o que a loja perguntou nesta
conversa. `n` é quantas perguntas já tiveram resposta (entra no id da pergunta, que nunca se repete); `open` é
`[kind, of, more, at, rev]` ou `null`, a pergunta que a pessoa pediu (`cancel`, `document`, `untell`), de qual pedido, o
que ela traz, a hora (ISO) e a revisão da sacola: deixa de valer em 30 minutos ou se a sacola muda; `later` é a marca do
resumo que a pessoa deixou para depois, ou `""`; `told` é `{session_key ou order_ref: avisos}`, com os avisos no formato
de `avoids`, os que já estão escritos na observação de cada sacola ou pedido (até 10 pedidos). O número do CPF ou CNPJ nunca entra aqui.

`Conversation.flags["verification"]` = `{v: 1, id, status, opened_at, fence, questions, promise,
nudge_due_at, handoff_due_at, nudged_at, alert_pk, closed_at?, closed_by?, answer?, reply?, delivered_at?}`, UMA por
conversa (dúvida nova enquanto espera entra na mesma). `id` é hexadecimal de 12 caracteres; o cartão
é o `alert_pk` (sem marcador na mensagem: ela é só o que a equipe lê, e o cartão se resolve pelo
`pk`); `status` é `open`, `answered` (a resposta da
equipe saiu ao cliente), `stored` (WP-16: a equipe respondeu fora da janela de 24 horas, saiu o modelo
aprovado `concierge_answer_ready` e `reply` guarda a frase pronta; a próxima mensagem do cliente a recebe,
uma vez só, e o status vira `answered` com `delivered_at`), `taken_over` (alguém assumiu a conversa: handoff), `handed_off` (o segundo prazo
passou sem resposta, ou a conversa já estava com a equipe: `concierge_verification_sweep`, WP-06) ou
`returned` (com `returned_at`: depois do `handed_off`, o cliente escreveu de novo e a conversa voltou sozinha
à Concierge, dono 20/11/2026, #2836; a `taken_over` nunca volta sozinha); `fence` é o
`turn_fence` do turno que abriu (gravada na mesma transação da resposta: turno revogado não grava);
`questions` = `[{text, product, at}]`, até 5, `text` a fala do cliente REDIGIDA (`triage._redacted`,
até 160 caracteres); `promise` = `{kind, minutes, when}`, com `kind` em `now` ("em até 10 minutos"),
`later` (a casa fechada ou fechando: "até amanhã às 7h10", `when` de
`business_calendar.format_deadline`) ou `no_promise` (o segundo prazo passaria da janela de 24 horas:
nenhuma verificação é gravada, e a Concierge diz quando a equipe volta); `nudge_due_at` e
`handoff_due_at` são ISO 8601, os dois prazos do `ChannelConfig.confirmation` contados pelo calendário
da casa; `nudged_at` é ISO 8601 do primeiro prazo, gravado ANTES do aviso ao cliente (o aviso sai uma vez
só, mesmo que o envio falhe); o cartão nasce com `respond_by` = `nudge_due_at`, o prazo prometido ao cliente e o único que quem opera vê (vencido, fica na tela: `alert_specs`, `own_deadline_stays`; a severidade segue `warning`);
no segundo, a triagem do handoff grava `source=verification`, `escalated_by=verification_timeout`, `intent=human`;
`alert_pk` é o `OperatorAlert` `concierge_verify` (sino do Gestor de pedidos, público `orders`);
`closed_at` ISO 8601, `closed_by` quem respondeu ou assumiu (usuário do Gestor) e `answer` o texto da
equipe. A resposta da equipe sai como `kind=reply` com `envelope["purpose"]=reply`
pelo envio fora do turno (`service.send_out_of_turn`), com a prova de janela da última entrada; o aviso
de quem assume, com `purpose=handoff_ack`.
Message de aceite de disponibilidade liga `subscription_ref` e
`disclosure_message_id` à StockAlertSubscription canônica; disclosure contém SKU,
texto, versão/token apresentados. Não replica estado de consentimento.
Saídas em blocos registram `depends_on` (Message precedente), `inbound_max_id`,
`purpose` (reply/handoff_ack), e eventual `previous_fence`/`explicit_retry`.
A revisão/disclosure só é oferecida no último bloco aceito da cadeia completa;
`preceding_block_pending` impede Pix/CTA sem contexto. Retry explícito é gate G03,
proibido para unknown e para contexto/revisão alterados.

Directive usa tópico versionado `concierge.turn.v2` na mesma fila Orderman e
payload `{conversation_id, contract_version: 2}`. Worker anterior desconhece esse
tópico e não executa envelope novo. Não publicar flow v2 em ingresso antigo.

---

## Order.data

Pedido canônico (selado). Populado pelo CommitService (cópia de Session.data) e por handlers pós-commit.

### Chaves copiadas de Session.data (CommitService._do_commit)

A lista de chaves propagadas está explícita em `commit.py`, método `_do_commit()`:

```python
for key in (
    "customer", "customer_ref", "fulfillment_type", "delivery_address",
    "save_as_default", "saved_address_id", "address_label",
    "delivery_address_structured", "delivery_date",
    "delivery_time_slot", "order_notes",
    "origin_channel", "payment", "loyalty", "fiscal", "receipt",
    "delivery_fee_q", "delivery_distance_km",
    "is_gift", "recipient", "gift_message", "gift_hide_values",
    "transferred_from",
    "experience",
):
```

> `is_gift` / `recipient` / `gift_message` — presente (entrega para terceiro),
> ver [GIFT-UX-PLAN](../plans/completed/GIFT-UX-PLAN.md). Só presentes quando o pedido é
> presente; a integridade (recipient nunca parcial) é garantida na escrita por
> `shopman.shop.policies.gift.build_gift_data`.

**Para adicionar uma nova chave ao fluxo Session→Order, adicione-a nessa lista.**

### Chaves adicionadas por modifiers pré-commit (Session.data → Order.data)

| Chave | Tipo | Escrito por | Descrição |
|-------|------|-------------|-----------|
| `delivery_fee_q` | `int` | DeliveryFeeModifier | Taxa de entrega em centavos. 0 = grátis |

### Chaves computadas pelo CommitService

| Chave | Tipo | Descrição |
|-------|------|-----------|
| `is_preorder` | `bool` | Encomenda: feita ANTES do dia combinado. Gravado no commit (`delivery_date > dia da venda`), na entrada do iFood agendado (`ifood_ingest`, a mesma conta) e no reagendamento (`reschedule`: feita antes do NOVO dia, então a encomenda de ontem trazida para hoje continua encomenda, #3163). Quem pergunta "é encomenda?" não lê a chave à mão: usa a régua única `shop.services.order_helpers.is_preorder` (no pedido, esta chave; na sessão, as datas). "A data é depois de hoje?" é outra pergunta: `order_helpers.is_for_a_later_day` |

### Chaves adicionadas por handlers pós-commit

| Chave | Tipo | Escrito por | Lido por | Descrição |
|-------|------|-------------|----------|-----------|
| `seating_spot_ref` | `string` | `shop/services/pos._mark_tab_committed` (da `Session.data`) | B.I. (lotação real por mesa: pedido × `SeatingSpot.ref`, com `seats` vigente no dia) | A mesa da comanda que virou o pedido, quando o operador vinculou uma (opcional). Ausente na venda sem mesa |
| `transferred_from` | `dict` | CommitService (da `Session.data`) | `projections/order_queue.transferred_from_label` (linha "Transferida da comanda #13" no detalhe do pedido, Gestor e PDV) | O rastro da comanda do PDV que nasceu de uma transferência: `{tab_ref, tab_display, session_key, at, by}`; ou, na sacola que veio de outro canal (OC-15), `{channel_ref, session_key, rev, at, by}`, que não ganha linha de comanda. Ausente no resto |
| `experience` | `dict` | CommitService (da `Session.data`) | Métricas de pedido do experimento de versão da loja (§7.4 do plano da Etapa II: conversão, cancelamento, falha de pagamento, pedido recuperado, por braço), lidas do banco, sem rastreador | `{<ref>: {variant, generation}}`: as versões da loja que o cliente via na última escrita da sacola. Mesma forma de `Session.data.experience`. Ausente = o pedido não veio de nenhum experimento (canal que não é a loja, ou nenhum experimento ligado) |
| `payment` | `dict` | CommitService (propaga `{method}` de Session.data), `payment.initiate()`, webhooks | Muitos (ver abaixo) | Dados de pagamento. Contrato: `{intent_ref, method}`. Todo pedido nasce com `method` (não existe pedido sem forma de pagamento; o seed se confere no fim). Status de pagamento vive em Payman — nunca duplicado aqui. Ver detalhamento abaixo. |
| `customer_ref` | `string` | CustomerIdentificationHandler | CheckoutInferDefaultsHandler | Ref do Customer criado/encontrado |
| `fulfillment_created` | `bool` | FulfillmentCreateHandler | FulfillmentCreateHandler (idempotência) | Flag: Fulfillment object criado |
| `cancellation_reason` | `string` | PixTimeoutHandler, PaymentTimeoutHandler, ConfirmationTimeoutHandler, OrderCancelView, GestorOrderRejectView, `lifecycle._check_availability`/`_verify_holds`, `pos_sale_recovery.release_charge_not_created` | hooks._on_cancelled, `fiscal.cancel` (justificativa) | Motivo (auditoria): `"pix_timeout"`, `"card_timeout"`, `"confirmation_timeout"`, `"customer_requested"`, `"auto_reject_unavailable"`, `"auto_reject_oos"`, `"payment_switched_at_counter"` (o "Receber de outra forma" do PDV, `pos_sale_recovery.COUNTER_SWITCH_REASON`: o balcão trocou o meio de pagamento com o cliente na frente, e `_on_cancelled` não manda `order_cancelled`), o rótulo do motivo escolhido pelo operador (cancelar) ou o texto da recusa / a descrição do iFood. **Pode conter código de máquina — nunca exibir ao cliente.** |
| `cancellation_reason_key` | `string` | `cancellation.cancel` (sempre: a do operador, ou a derivada do código de máquina por `cancel_reasons.reason_key_for`) | `lifecycle._on_cancelled`, `notification._status_note`, `order_tracking` | Chave estável do motivo, da lista única `shopman/shop/services/cancel_reasons.py`: `out_of_stock`, `cannot_deliver`, `high_demand`, `duplicate_order`, `customer_request`, `payment_not_confirmed`, `store_closing`, `other` (dono, 07/11/2026: uma lista só para recusar e cancelar, nada configurável no Admin). O cliente lê o **texto revisado da chave** na notificação `order_cancelled` (`{status_note}`) e na página do pedido (lá, `other` e Pix vencido não mostram motivo). Obrigatória no cancelar e no recusar do operador (`OrderCancelView`, `OrderRejectView`, erro `{detail, field: "reason_key", errors}`), em qualquer canal; o aviso `order_rejected` também leva o texto revisado dela, e a observação livre vai para `cancellation_internal_note`. No iFood, `customer_request` e `payment_not_confirmed` não são oferecidos (`cancel_reasons.IFOOD_HIDDEN_KEYS`) e o `cancellationCode` sai da chave por `ifood_callbacks.DEFAULT_REASON_CODES` (fixo no código), gravado em `ifood_cancellation_code`. Automáticos: prazo de pagamento vencido (`payment.timeout`) grava `pix_expired` no Pix e `payment_deadline_passed` nos outros meios (só do sistema; `pix_timeout` → `pix_expired`, `payment_timeout`/`card_timeout` → `payment_deadline_passed`): a frase diz que nada foi cobrado e como pedir de novo, e é o ÚNICO aviso do vencimento (P1-9); `customer_requested` → `customer_request`; `confirmation_timeout` → `store_did_not_confirm` (só do sistema, fora da lista do operador: "Não conseguimos confirmar seu pedido dentro do prazo."); a recusa automática do commit por item que falta (`auto_reject_unavailable`, de `lifecycle._check_availability`, e `auto_reject_oos`, de `_verify_holds`) grava `out_of_stock` como o operador, pela mesma `cancellation.cancel` (no iFood real, o pedido de cancelamento sai com o código desse motivo; DEV-2026-215); o resto → `other`. Fora das duas listas: `not_picked_up` ("Não retirado", WP-G11), gravada só por `no_show.mark_not_picked_up`; a chave e o texto dela moram em `shopman/shop/policies/no_show_reason.py`, e o texto ganha a frase do dinheiro a partir de `no_show` |
| `cancellation_internal_note` | `string` | `operator_orders.cancel_order` (via OrderCancelView `internal_note`) | auditoria (histórico do pedido) | Observação livre do operador no cancelar. **Interna: nunca vai ao cliente** (nem na notificação, nem na página do pedido). Ausente quando o operador não escreveu nada |
| `rejected_by` | `string` | GestorOrderRejectView | — | Username do operador que rejeitou |
| `card_authorization_expired_at` | `string` | `services/card_authorization.expire` (Directive `payment.card_authorization_watch`) | auditoria | ISO datetime em que o pedido foi cancelado porque a autorização do cartão (captura manual) venceu no Stripe sem aceite. Vem com `cancellation_reason="card_authorization_expired"` e `cancellation_note` (o motivo que o cliente lê). Nada foi cobrado: o intent fica `cancelled` no Payman |
| `reschedule_history` | `list[dict]` | `shop.services.reschedule.reschedule` (API `POST orders/<ref>/reschedule/`), sob lock do pedido | trilha/auditoria; histórico do pedido (evento `order_rescheduled`) | Cada troca da data/janela combinada, na ordem: `{from_date, from_slot, to_date, to_slot, actor, at, reason}` — datas ISO (`from_date` pode ser `""` quando não havia data), janelas no formato de `delivery_time_slot` (`""` = a combinar), `at` ISO datetime, `reason` texto do operador (pode ser `""`). Append-only; o reagendamento também reescreve `delivery_date`, `delivery_time_slot` e `is_preorder` (recalculado contra hoje). Reenviar a MESMA data/janela não acrescenta linha (idempotente) |
| _(edição da encomenda)_ | — | `shop.services.order_edit.edit` (API `POST orders/<ref>/edit/`, prévia em `POST orders/<ref>/edit/preview/`), sob lock do pedido, numa transação | todos os leitores de pedido | **Não cria chave nova de estado**: reescreve as que já existem. `adjustment` (itens/total, acima); `order_notes` (a observação do cliente; vazia ⇒ removida); retirada ↔ entrega: `fulfillment_type`, `delivery_address`, `delivery_address_structured`, `delivery_fee_q`, `delivery_fee_override_q`, `delivery_distance_km` (removidas quando vira retirada), `fiscal.tax_id` (o CPF/CNPJ da nota, opcional; informado, tem de ser válido, régua de 13/10); `payment` segue a invariante do valor final: `amount_q` vira o total novo, a linha recebida pelo meio que devolve encolhe junto, a linha pendente única passa a valer o saldo, e o pagamento digital já capturado vira linha `received` explícita (+ a pendente do saldo, `collection: "on_delivery"`, `method: "mixed"`) quando sobra saldo a receber. A data/janela vai pelo `services.reschedule` (acrescenta `reschedule_history`, `reason: "edição da encomenda"`, sem aviso próprio). Trilha: evento `order_edited` no OrderEvent (`source` = `pos:edit` no balcão, `concierge:add` quando a Concierge acrescenta a pedido do cliente, com `actor: "concierge"`; o Gestor mostra "Itens acrescentados pela Concierge a pedido do cliente"; `concierge:amend` quando a Concierge troca a data ou o horário, tira um item ou troca o endereço a pedido do cliente (OC-11), e o Gestor mostra "Pedido alterado pela Concierge a pedido do cliente") `{source, revision, previous_total_q, total_q, diff, settlement: {kind, amount_q, method}, customer_note, notes?, fulfillment?, delivery_fee?, schedule?, approved_by?}` — `settlement.kind` ∈ `none`, `collect`, `refund_gateway`, `refund_cash`, `refund_card_machine`, `new_pix` (Pix aberto e nada pago, só com `reissue_open_pix=True`, o caminho da Concierge: o Pix aberto é cancelado no gateway por último, com pedido e pagamentos travados, e `payment.initiate` abre um novo pelo total novo; `payment` perde `intent_ref`, `idempotency_key`, `qr_code`, `copy_paste`, `expires_at`, `checkout_url` e `error` da cobrança antiga e segue `method: "pix"`; pago no meio ou cancelamento recusado no gateway, a edição inteira volta com `pix_paid_meanwhile` ou `open_pix_not_cancelled`; decisão do dono de 24/11/2026, OC-11). Estorno registrado na maquininha: evento `card_machine_refund_recorded` `{amount_q, reason, approved_by}` (quem registrou é o `actor` do evento, e a hora é a do evento; `reason` ∈ `cancelled`, `returned`, `partial_return`, `reduced`). O mesmo gesto fecha a pendência de venda paga na maquininha **cancelada ou devolvida** (toda ou em parte): `payment.refund` não estorna crédito/débito/externo nem pix/cartão atestados no balcão; a pendência é derivada (`payment.pending_card_machine_refunds`, `card_machine_refund_due`), o aviso `card_machine_refund_due` vai ao Gestor e só o "Estornei na maquininha" grava o `REFUND` no Payman (P0-2, 13/10/2026). Dinheiro: venda cancelada ou devolvida (toda ou em parte; `overpaid_q` desconta os `returns`) fica em `payment.pending_cash_refunds` até o "Devolvi em dinheiro" (`payment.refund_cash`, turno aberto + PIN), que grava Payman, a linha `refund` do turno e o evento `cash_refund_recorded` `{amount_q, reason, approved_by, shift_id}` (quem é o `actor`, a hora é a do evento). Na venda mista, o dinheiro devolve primeiro e a maquininha fica só com o resto |
| `kitchen_note` | `string` | OrderNotesView (`operator_orders.save_kitchen_note`) | OperatorOrderProjection (`kitchen_note`), KDS ticket (`kitchen_note`) | Nota da cozinha escrita pelo operador no gestor (atalhos `KitchenNoteTag` do Admin, filtrados pelos produtos do pedido, anexados + texto livre). **Exibida no ticket do KDS** para a produção. Distinta da `order_notes` (nota do cliente, do checkout) e dos `operator_comment` do histórico |
| `volumes` | `int` | OrderVolumesView (`operator_orders.save_volumes`), o mesmo gesto "Declarar volumes" (− N +, Gravar) em três lugares: o ⋯ e a etiqueta do cartão do Gestor, a coluna/posto Saída do Gestor e o detalhe do ticket na estação da Cozinha (KDS, também no Histórico de hoje enquanto o pedido está na casa). Porta: quem opera o quadro (`HasOrderBoardAccess`: `shop.manage_orders` ou `backstage.operate_kds`) | OrderCardProjection (`volumes`: "N volumes" no cartão e na Fila) · KDSTicketProjection (`volumes`, com `volumes_order_ref`/`volumes_revision` para declarar da estação) · `order_ticket.ticket_bytes` (com N > 1 sai uma Via Pedido por volume, cada uma com "Volume k de N") | Quantos volumes (sacolas, caixas) o pedido leva, **declarado** por quem embalou, onde estiver (dono, 04/10/2026). 1 a 99; zero apaga a chave e o cartão volta a contar itens. Não existe volume deduzido (dos itens, das estações ou da embalagem): sem declaração a chave não existe. Evento `volumes_declared` no histórico com `{volumes, actor, surface}`: `actor` = quem declarou (username), `surface` ∈ `orders` (cartão do Gestor, padrão), `exit` (Saída do Gestor), `kds` (estação da Cozinha). O "pronto há N min" NÃO mora aqui: vem do log de eventos (última entrada em READY; `Order.ready_at` guarda só a primeira) |
| `volume_check` | `{total: int, checked: {"<k>": {at, by}}, wrong?: [{order_ref, k, n, at, by}]}` | `shop.services.volume_check.check_volume` (API `POST orders/volume-check/`, o leitor do posto Saída do Gestor bipando o QR de conferência da Via Pedido) | OrderCardProjection (`volumes_checked`, `volumes_to_check`, `volume_check_label`) · `volume_check.alert_if_unchecked` no `advance_order` (despacho/conclusão) | A conferência das sacolas no despacho (P1-13 dos cenários de pedido). `total` = o total que valia na bipada (o declarado em `volumes`, ou 1); se `volumes` muda, a conferência velha deixa de valer. `checked` = os volumes bipados, com hora e quem. `wrong` = sacolas de OUTRO pedido bipadas enquanto este era conferido (as 20 mais recentes), também no evento `volume_check_wrong_bag` `{scanned_order_ref, k, n}`. Cada bipada nova emite `volume_checked` `{k, n, checked}`. O QR (`VP-<REF>-<k>-<n>-<assinatura>`, HMAC) sai em toda Via Pedido. Nunca segura a saída: despacho/conclusão com a conferência começada e incompleta cria o alerta `dispatch_unchecked_volumes` |
| `kds_started` | `dict[str, dict]` | `shop.services.kds._record_ticket_start` (primeiro "Iniciar preparo" do ticket na estação) | KDSTicketProjection (`started_by` = o primeiro nome da conta, `started_at_display`: "iniciado por Rafael às 21:56" no card e no detalhe do ticket) | Quem iniciou cada ticket do KDS e quando: `{"<ticket_pk>": {at, by}}` (`at` ISO, `by` = username). Só o PRIMEIRO início conta (replay e recall não sobrescrevem). Ticket de comanda ainda sem pedido (Session) não registra aqui; o marco que vale para TODO ticket, com ou sem pedido, é `KDSTicket.started_at`/`started_by`/`open_tickets_at_start` (campos do ticket, gravados no mesmo primeiro início: o ticket sobrevive ao commit pelo `session_key`), e é de lá que o B.I. mede o preparo real (`bi_delivery_timing`). Lido também pelo Histórico de hoje da estação (`GET kds/<ref>/history/`, "iniciado 21:42 Rafael" e o tempo de preparo). O Pronto desfeito NÃO mora aqui: fica no próprio ticket, `KDSTicket.reopenings` = `[{completed_at, completed_by, completed_via, undone_at, undone_by}]` (datas ISO, logins), gravado por `KDSTicket.undo_completion` nas duas portas que reabrem (a estação e o desfazer do pronto automático do Gestor), porque o ticket de comanda também se reabre e a Session não leva o registro ao pedido. A ciência do cancelamento grava quem em `KDSTicket.acknowledged_by` |
| `assignment` | `dict` | OrderAssignView (operator_orders.assign_order) | OrderCardProjection (`assigned_operator`) | Operador que assumiu o pedido ("estou atendendo"): `{operator_id, operator_name, at}`. Removido por OrderUnassignView |
| `returns` | `list[dict]` | ReturnService | ReturnHandler; `payment.overpaid_q` e o B.I. (`backstage/bi/sources/orderman`), pelos leitores únicos `handlers.returns.returned_total_q` e `returned_by_line` | Histórico de devoluções (ver detalhamento). A devolução parcial deixa o pedido `completed`: o B.I. tira o valor e as linhas devolvidas do faturamento, do ticket e do ranking no dia da venda |
| `no_show` | `dict` | `shop.services.no_show.mark_not_picked_up` (API `POST orders/<ref>/no-show/`), sob lock do pedido, ANTES da transição a `cancelled` | `stock.revert_fulfilled` (`no_show.stock_plan`), `payment.retained_q`/`refund_ceiling_q`, `policies/no_show_reason.customer_text` (por `cancel_reasons.customer_text`), conciliação (`financial_reconciliation`), prévia do Gestor | Pedido de retirada pronto que o cliente não veio buscar (WP-G11): o destino de cada linha e do dinheiro. Só existe em pedido cancelado com `cancellation_reason_key = "not_picked_up"` (ver detalhamento) |
| _(estorno tentado de novo)_ | — | `backstage.services.refund_retry.retry` (API `POST orders/<ref>/refund-retry/`, WP-G13), sob lock do pedido e das cobranças, sempre após `validate_manager_override` | `order_pending` (a linha "Estorno não saiu" da faixa do detalhe), `order_queue._build_timeline`, o próprio `refund_retry` (a base e a chave da tentativa seguinte) | **Não cria chave em `Order.data`**: a tentativa é o evento `payment.refund_retry` no OrderEvent, um por cobrança pedida ao gateway: `{intent_ref, method, amount_q, approved_by, outcome, error_code, message, gateway_message, gateway_key}`. Quem tentou é o `actor` do evento, e a hora é a do evento; `approved_by` é o `username` verificado do Gerente que assinou. `outcome` ∈ `refunded` (o gateway confirmou; o mesmo gesto grava o `payment.refunded` de todo estorno), `refused` (o gateway disse não; a tentativa seguinte leva outra chave), `unconfirmed` (o gateway não respondeu: a tentativa seguinte da MESMA cobrança, com o mesmo valor, reapresenta `gateway_key`, para o gateway devolver a mesma devolução) e `unrecorded` (o dinheiro saiu e o livro não gravou: bloqueia novas tentativas até o suporte acertar). `message` é a frase do BALCÃO para a tentativa que não saiu (`refund_retry.counter_message`: "O Pix não aceitou o estorno. Nada foi devolvido ao cliente. Chame o suporte."; vazio quando saiu), e é ela que a faixa e a linha do tempo mostram; `gateway_message` é o que o gateway respondeu, na língua do Admin, guardado só para o suporte e o log; `gateway_key` é a chave de idempotência enviada ao gateway (`order-refund-retry:<ref>:<intent>:<resumo da chave da intenção>`, por `refund_retry.fresh_gateway_key`). Só existe para pedido em "Estorno não saiu": o cancelado (`payment.cancelled_money` em `refund_requested` com o aviso `payment_refund_failed` aberto) e, desde a #2727, o que falhou fora dele com o aviso aberto (a devolução registrada, a encomenda editada que ficou mais barata, o pagamento digital que chegou depois de o balcão receber). O valor é o de `payment.gateway_refund_owed_q`: no cancelado, o que falta voltar, limitado por `payment.refund_ceiling_q` no "não retirado"; fora dele, `payment.overpaid_q` mais o pagamento que chegou depois do balcão (`counter_takeover.late_payment_of_takeover`), descontado o que a gaveta e a maquininha devolvem. A primeira tentativa de uma cobrança reapresenta a chave do estorno automático que pode ter saído sem resposta (a directive `payment.refund` que esgotou, ou `counter_takeover.late_refund_key`). A transação do Payman leva o motivo `Estorno no Gestor por <ator>, autorizado por <gerente>` |
| _(estorno de UM pedido no Gestor)_ | — | `backstage.services.order_refund.refund` (API `POST orders/<ref>/refund/`, #2727 item 5), sob lock do pedido e das cobranças, só com `backstage.refund_single_order` | `order_queue._build_timeline`, o próprio `order_refund` (a base e a chave da tentativa seguinte) | **Não cria chave em `Order.data`**: a tentativa é o evento `payment.order_refund` no OrderEvent: `{intent_ref, method, amount_q, outcome, error_code, message, gateway_message, gateway_key}`. Quem estornou é o `actor` do evento. `outcome` e `message` seguem a régua do `payment.refund_retry` (`refunded`, `refused`, `unconfirmed`, `unrecorded`; a frase do balcão por `refund_retry.counter_message`). `gateway_key` é `order-refund-gestor:<ref>:<intent>:<resumo da chave da intenção>` (`order_refund.fresh_gateway_key`); a tentativa seguinte à `unconfirmed`, com o mesmo valor, reapresenta a mesma chave. O que sai também grava o `payment.refunded` de todo estorno. Uma cobrança só: o pedido com duas cobranças online com dinheiro não tem o gesto. A transação do Payman leva o motivo `Estorno no Gestor por <ator>` |
| `waitlist` | `dict` | `services.waitlist` (`open_window`, `confirm`, `release`) | `waitlist.state_for`, projections de acompanhamento e do board | Fila de espera (WP-P2E). Contrato: `{state, sku, qty, opened_at, deadline, confirmed_at, released_at, release_reason}`. ⚠️ O estado `fermata` **não** é gravado aqui — ele é DERIVADO do hold planejado indefinido, para não haver duas verdades sobre "ainda estou esperando a fornada". Ver detalhamento abaixo |
| _(a nota fiscal)_ | — | `shopman.fiscalman.services` (chamado por `NFCeEmitHandler` e `NFCeCancelHandler`) | os handlers fiscais (idempotência da emissão e do cancelamento) | **A autoridade da nota é o `fiscalman.FiscalDocument`** (D-037, #3428), uma linha por `(kind, reference)`, com `reference` = `Order.ref`. A linha nasce `pending` ANTES do POST ao provedor; a autorização (ou a adoção por consulta) completa a MESMA linha, e o cancelamento grava ao lado, sem tocar chave e protocolo. Quem lê a nota a lê do documento, por `shopman.shop.services.fiscal.note(order)` (e `prefetch_notes` em lote); **nenhuma chave da nota mora em `Order.data`** (#3448). Pedidos antigos ganharam o documento pela migração `shop 0150`. As chaves `nfce_*` abaixo não são da nota: são do envio por e-mail e da pendência de estorno |
| `nfce_return_notes` | `list[dict]` | `services.fiscal.open_return_note` (chamado por `fiscal.cancel`, por `NFCeCancelHandler` quando a fila executa depois da janela e pela devolução parcial em `ReturnHandler`) | `services.fiscal.open_return_note` (idempotência) | **Pendências "nota de estorno"** (P1-12, 14/10/2026): a NFC-e autorizada que não pode mais ser cancelada, porque a mercadoria saiu (`returned`, ou pedido vivo fora de `GOODS_NOT_DISPATCHED`), o prazo do art. 35 passou (30 min da Autorização de Uso) ou a devolução é parcial. Uma entrada por origem: `{source, reason, opened_at}`. `source` = `"order"` (a venda inteira desfeita) ou `"return:<i>"` (a devolução parcial `returns[i]`); `reason` ∈ `window_closed`, `goods_dispatched`, `partial_return`; `opened_at` ISO datetime. Cada entrada abre o aviso `fiscal_return_note_due` no Gestor com o roteiro para o contador (pedido, chave da NFC-e, itens e valores devolvidos, motivo). O sistema **não emite** a nota de estorno: com a pendência aberta, `fiscal.cancel` não tenta cancelar. Sem a hora da autorização e com a mercadoria na casa, o prazo não se mede e a tentativa de cancelar segue como antes |
| `fiscal_note_message` | `dict` | `services/notification._fiscal_note_carriage` (ao montar mensagem de status) e `send_fiscal_note_unless_carried` (nota autorizada), sempre sob lock do pedido | os mesmos | Qual mensagem leva o link da NFC-e de pedido da LOJA ONLINE — uma nota, no máximo uma menção por pedido (decisão do dono, 25/09/2026). `{sent_in?, last_sent_without?}`: `sent_in` = a mensagem que reservou a menção (`order_ready_pickup`, `order_ready_delivery`, `order_dispatched`, `order_delivered` ou `fiscal_note_ready`; o retry da mesma mensagem leva o link de novo, nenhuma outra leva); `last_sent_without` = a ÚLTIMA mensagem que levaria a nota (`order_ready_pickup` na retirada, `order_delivered` na entrega) saiu sem ela, e é isso que libera o aviso avulso `fiscal_note_ready` quando a nota autorizar depois. Ausente = nada decidido ainda |
| `nfce_email_sent_at` | `string` | NFCeEmitHandler (`_send_receipt_email`) | NFCeEmitHandler (idempotência do envio) | ISO datetime de quando o Focus aceitou enviar a nota por e-mail. Só entra quando o provedor aceitou; reenvio manual (Últimas vendas do PDV) não depende dele |
| `fiscal_contingency` | `dict` | `services.fiscal_contingency.mark_pending` (chamado por `NFCeEmitHandler._record` quando o provedor devolve a nota em contingência ainda não efetivada) | `NFCeContingencyCheckHandler` (`fiscal.confirm_contingency`), `services.fiscal_contingency` | **NFC-e em contingência sem autorização da SEFAZ** (DEV-2026-1270): `{since}`, ISO datetime de quando a nota foi gravada em contingência. Existe enquanto a Focus devolve `contingencia_offline: true` e `contingencia_offline_efetivada: false` para a referência do pedido (o adapter traduz isso em `FiscalDocumentResult.status == "contingency"`, com `success=True`: a chave existe e a bobina sai como contingência, DEV-2026-1243). A conferência consulta pela mesma ref de 15 em 15 min por ~25 h; efetivou, a chave sai (`settle`) e o aviso `fiscal_contingency_unconfirmed` fecha. Sem efetivar até o corte do dia da emissão (`Shop.defaults["fiscal"]["contingency_cutoff"]`, padrão 20h), ou com a consulta dizendo que a nota não foi autorizada, o aviso crítico abre com o prazo de 24 h da emissão (SEFAZ-PR). Recusada, a chave fica: a nota não vale e quem regulariza é o contador. Não guarda nada da nota: a nota mora no `FiscalDocument` |
| `receipt_printed_at` | `string` | `POSSaleReceiptEscposView` (`_stamp_first_print`) | `POSSaleReceiptEscposView` (decisão de 2ª via) | ISO datetime da PRIMEIRA composição do recibo não fiscal (`receipt-escpos`). Presente ⇒ toda composição seguinte sai carimbada "2a VIA". Marca na composição, não na confirmação do papel |
| `danfe_printed_at` | `string` | `POSDanfeEscposView` (`_stamp_first_print`); `order_danfe.enqueue_auto_print` (a DANFE da entrega que o servidor manda sozinha pelo relay, sob lock) e `order_danfe.print_on_demand` (botão do card do Gestor) | `POSDanfeEscposView` (decisão de REIMPRESSÃO); `order_danfe.danfe_state` (a DANFE da entrega sai sozinha só enquanto a chave está vazia); `order_danfe._paper_may_exist` | ISO datetime da PRIMEIRA composição da DANFE em bobina, no PDV ou no Gestor: um carimbo só para o mesmo papel, e é ele que impede a automática de sair duas vezes. No Gestor a reimpressão também olha os `PrintJob` do pedido (`kind=order_danfe`): trabalho que o agente recusou, que expirou na fila ou que foi cancelado nunca virou papel, e a composição seguinte não sai REIMPRESSÃO |
| `counter_print` | `object` | `POSDanfeEscposView`/`POSSaleReceiptEscposView` (`pos_print_outcome.mark_requested`) · `POSPrintOutcomeView` (`pos_print_outcome.record`) | `pos_print_outcome.record` (o alerta fecha quando todo papel do pedido está `printed` ou `sent`) · `pos_print_outcome.sweep_unanswered` (papel `requested` sem resposta em 2 min vira `failed` e alerta) | O papel do balcão do pedido, por documento (`danfe`, `receipt`): `{status, detail, at, terminal_ref}`. `status` é `requested` (bytes compostos para o balcão, falta a tela contar o fim), `printed` (a impressora confirmou o papel pelo status ESC/POS), `sent` (o agente entregou os bytes à fila, sem confirmação) ou `failed` (não saiu; `detail`, até 200 caracteres, diz o motivo). `failed` abre `OperatorAlert` `pos_print_failed` |
| `ticket_printed_at` | `string` | `OrderTicketEscposView` · `OrderTicketBatchEscposView` (`_stamp_first_print`) | as duas views (decisão de 2ª via) · `backstage/projections/preorders` (`ticket_printed` do card e do detalhe: o filtro "Falta imprimir" e o sinal da impressora na tela das Encomendas) | ISO datetime da PRIMEIRA composição da **Via Pedido** do pedido remoto (`ticket-escpos`). Mesma semântica de `receipt_printed_at`, e o lote carimba pedido a pedido: reimprimir a semana devolve as vias já impressas marcadas "2a VIA", para o painel não ganhar cópia que passa por original. ⚠️ O carimbo é da COMPOSIÇÃO (o servidor entregou os bytes), não da confirmação do agente: se a bobina falhar depois, a via conta como impressa e a próxima sai "2a VIA" — a mesma régua do recibo |
| `retention_receipt_printed_at` | `string` | `OrderRetentionReceiptEscposView` (`_stamp_first_print`) | a view (decisão de 2ª via) · `backstage/projections/order_queue` (`retention_receipt_printed` do detalhe: o menu diz "Reimprimir" e o fim do "Não retirado" não imprime de novo) | ISO datetime da PRIMEIRA composição do **recibo do valor retido** de uma encomenda não retirada (`retention-receipt-escpos`, #3538). Mesma régua de `receipt_printed_at`. O recibo lê `no_show` (`no_show.retention_receipt`) e só existe com dinheiro retido pela loja |
| `courier_ticket_printed_at` | `string` | `CourierTicketEscposView` (`_stamp_first_print`) | `CourierTicketEscposView` (decisão de 2ª via) | ISO datetime da PRIMEIRA composição da **via do entregador** (`courier-ticket-escpos`). Carimbo PRÓPRIO, separado de `ticket_printed_at`: são dois papéis com destinatários diferentes, e a ficha já ter ido para o painel não faz da primeira via do entregador uma segunda |
| `fiscal.tax_id` | `string` | POS checkout ("CPF na nota") · checkout da loja na entrega (`fiscal_tax_id` do payload, só dígitos) · concierge `set_fulfillment(tax_id)` | `on_request_or_tax_id`, `_fiscal_customer` (payload da emissão), `DeliveryFiscalIdentityRule` (porta do pedido de entrega) | CPF/CNPJ **pedido NESTA venda** ("CPF na nota"). ⚠️ Nunca ler `customer.tax_id` para fins fiscais: aquele é cadastro/CRM — usá-lo tornava o CPF compulsório para cliente identificado |
| `fiscal.issue_override` | `dict` | `backstage.services.orders.emit_fiscal_on_demand` (Últimas vendas do PDV, `POST pos/orders/<ref>/emit-fiscal/`, sempre após `validate_manager_override`) | `shop.services.fiscal.emission_resolver` (passa por cima da regra), `fiscal.issue_override` | Emissão AVULSA da NFC-e que a regra da casa não emitiu: `{approved_by, requested_by, at}` — `approved_by` é o username do gerente VERIFICADO pelo desafio (crachá ou PIN), `requested_by` o ator do PDV, `at` ISO datetime. Presente ⇒ `emission_resolver` diz sim para ESTE pedido. Escritor único; gravada na mesma transação da Directive (sem Directive, a chave não fica). Evento `fiscal_issue_override` no OrderEvent. Só vale para venda sem nota em andamento (`fiscal_state == not_expected`), do dia de operação da venda, ou até `pos.late_fiscal_emission_days` dias depois (Shop.defaults) e com pagamento capturado quando a cobrança exige. ⚠️ A nota sai com a data e a hora da emissão, não da venda |
| `availability_decision` | `dict` | `lifecycle.approve_with_adjustments()`, `lifecycle.approve_order()`, `lifecycle.reject_order()` | `lifecycle.has_availability_approval()`, `lifecycle.ensure_confirmable()`, `services/stock.py` | Decisão do operador sobre disponibilidade: `{approved: bool, decisions: [{sku, original_qty, approved_qty, action}], decided_at, decided_by}`. Guard para confirmação. No commit sem portão de estoque (PDV, marketplace), `lifecycle._on_commit` grava `decisions` a partir das reservas (`stock.availability_decisions_from_holds`): `available_qty` é o que tem lastro, `demand_qty` o que ficou como demanda sem fornada, e `reason_code: "demand_over_plan"` quando há demanda (#2559) |
| `cancelled_by` | `string` | `services/cancellation.py` | `hooks._on_cancelled` | Identificador de quem cancelou: `"customer.self_cancel"` (o cliente, pelo site), `"concierge"` (a Concierge, a pedido do cliente, pela mesma régua do site) ou `"operator:<username>"`; a recusa automática do commit grava `"auto_reject_unavailable"` ou `"auto_reject_oos"` |
| `session_key` | `string` | hooks._on_cancelled | hooks._on_cancelled | Chave de sessão original (referência para release holds) |
| `hold_ids` | `list[dict]` | `StockService.hold(order)` | `StockService.fulfill(order)`, `StockService.release(order)`, `backstage/projections/order_promise.read_for` (Gestor, "Promessa em risco": a saúde de cada reserva, só leitura) | Holds do Stockman adotados no commit. Cada entry rastreada: `{sku, hold_id, qty}`. SKU sem ledger usa exclusivamente `{sku, hold_id: null, qty: 0, is_tracked: false}`. Um SKU pode ter várias entries: a reserva é uma por saldo. Na encomenda acima do plano da data (#2685), as primeiras entries são o que a fornada da data cobre (reserva presa ao saldo) e a última é o resto, como demanda sem fornada (`Hold.quant` nulo). |
| `hold_gaps` | `list[dict]` | `StockService.hold(order)` (caminho brando: o que não coube em reserva nenhuma, o mesmo momento do aviso `stock_hold_gap`) e `StockService.reconcile_to_items` (a edição tenta de novo e reescreve) | `backstage/projections/order_promise.read_for` (Gestor, "Promessa em risco": o item que o pedido nunca conseguiu reservar, causa `never_held` para hoje, régua do lote da data para outro dia; só leitura) | O que o pedido pediu e o estoque não reservou, por COMPONENTE (o combo já expandido na reserva, então a leitura não abre catálogo). Cada entry: `{sku, qty, target_date}`, com `target_date` ISO ou `""` sem data (vale o dia combinado do pedido, e sem ele, hoje). Escrito no mesmo save que `hold_ids`; ausente quando nada falta. A baixa que falhou com a reserva existente (`fulfill_failed`) não entra: a reserva existe. #2721 |
| `adjustment` | `dict` | `shop/services/order_composition.record()`, pelo caminho único `shop/services/order_edit.apply_final_items` — chamado pelo iFood (`ifood_events._apply_patch`, `ORDER_PATCHED`, `source: "ifood:ORDER_PATCHED"`) e pela edição da encomenda no balcão (`order_edit.edit`, API `POST orders/<ref>/edit/`, `source: "pos:edit"`, `event_id: "pos-edit:<ref>:<revision>"`) e pela Concierge acrescentando itens a pedido do cliente (`concierge/order_addition.apply` → `order_edit.edit(source="concierge:add")`, `event_id: "concierge-edit:<ref>:<revision>"`, só aumento de itens) ou alterando o pedido a pedido do cliente (`concierge/order_amendment.confirm` → `order_edit.edit(source="concierge:amend")`, `event_id: "concierge-amend:<ref>:<revision>"`, OC-11) | **TODO consumidor de item ou total de pedido**, via `shop/services/order_composition`: `kds._order_to_lines`, `stock.revert`/`reconcile_to_items`, `fiscal._build_fiscal_items`, `views/fiscal_danfe`, `handlers/returns`, `projections/order_tracking`, `backstage/projections/order_queue`, `backstage/projections/kds`, `backstage/services/receipt_escpos`, `backstage/services/closing`, `backstage/bi/sources/orderman` | **O pedido depois de o cliente alterá-lo.** `{source, event_id, revision, applied_at, items, total_q, sealed_total_q}`. Existe porque `Order.total_q` e `Order.snapshot` são `SEALED_FIELDS`: o estado novo não tem onde ser escrito por cima, então vive ao lado. ⚠️ **`items` é a lista FINAL, absoluta** (relida com `ifood_orders.fetch_order`), nunca um delta — um ajuste novo SUBSTITUI o anterior, e `revision` conta quantas vezes o pedido mudou. `total_q` é o total que a fonte paga (o `orderAmount` do iFood; na edição do balcão, o total vigente mais a diferença das linhas que mudaram — nenhuma regra promocional é reavaliada). Na edição, item novo ganha `line_id` `E<revision>-<n>` e `meta.added_by` = a origem (`"pos:edit"` ou `"concierge:add"`); a peça vendida por peso que entra na edição é uma linha por peça, com quantidade em kg e `meta.weighed` no mesmo formato da venda (`{entry, weight_g, price_per_kg_q, total_q, label_q?}`, `weighed_sale.WeighedLine.as_meta`), e a peça que já estava não muda de peso; a taxa de entrega é a linha `__DELIVERY_FEE__` (`meta.type = "delivery_fee"`, `line_id` `E<revision>-FEE` quando nasce na edição); `sealed_total_q` guarda o `Order.total_q` original, que é o que permite dizer "era X, virou Y". ⚠️ **Ninguém soma isto por conta própria**: quem lê item ou total de pedido chama `order_composition.effective_items()` / `effective_total_q()`, porque duas telas somando cada uma do seu jeito é divergência garantida entre o que a cozinha faz e o que o B.I. fatura |
| `stock_ceded_holds` | `list[dict]` | `StockService.hold(order)` (caminho otimista, venda consumada fora: `payment.timing == "external"`, data de hoje) | operador/auditoria | Reservas de CARRINHO que cederam a esta venda quando o livre não bastava (`adapters/stock.reserve_ceding_cart_holds`). Cada entry: `{sku, hold_id, reference, qty, ceded_qty, remainder_hold_id}` — `reference` é a sessão que perdeu, `ceded_qty` o que esta venda levou, `remainder_hold_id` a reserva nova com o troco devolvido à sacola (ou `null`). O hold cedido carrega `metadata.ceded_to = "order:<ref>"`. Ausente quando nada cedeu. Reserva de pedido (`order:`) nunca aparece aqui |
| `lifecycle` | `dict` | `lifecycle.dispatch()` via `_mark_phase_complete` | `sweep_stuck_orders`, `LifecyclePhaseHandler`, `phase_complete()` | Conclusão do handler de fase, `{on_commit: "done", on_accepted: "done", on_paid: "done", on_preparing: "done", on_ready: "done", on_dispatched: "done", on_delivered: "done", on_completed: "done", on_cancelled: "done", on_returned: "done"}`; apenas fases efetivamente retornadas com sucesso. Não prova conclusão remota dos filhos. Chaves históricas desconhecidas são preservadas. preparing/ready/dispatched/delivered/completed/returned ganham Directive no commit da transição; falha do marcador mantém a tarefa recuperável. Estado avançado não cria marcador por inferência. |
| `loyalty` | `dict` | `LoyaltyRedeemModifier` (via `CommitService`) | `services/loyalty.py` (redeem), `LoyaltyRedeemHandler` | Resgate de pontos: `{redeem_points_q: int, applied_discount_q: int}`. `redeem_points_q` = pedido pelo cliente; `applied_discount_q` = desconto efetivamente aplicado (clampado ao subtotal) — é o valor DEBITADO. Propagada Session→Order na lista do `_do_commit()` |
| `awaiting_wo_refs` | `list[string]` | `shop.handlers.production_order_sync` | Backstage pedidos/producao projections | Refs de WorkOrders que cobrem itens produzidos do pedido. Contextual, derivável e limpável em void. |
| `pos_committed_at` | `string` | `shop/services/pos.py` (`_mark_tab_committed`) | — | Timestamp ISO de quando a comanda foi finalizada no POS |
| `client_request_id` | `string` | `shop/services/pos.py` (`_mark_tab_committed`) | `_existing_sale_by_client_request_id` (dedupe) | Chave de idempotência do checkout direto POS. Espelhada em `pos.client_request_id` |
| `pos` | `dict` | `shop/services/pos.py` (`_mark_tab_committed`, `close_sale`) | POS projections | Contexto POS selado no Order: `{terminal_ref, client_request_id, direct_checkout, intent_version, customer_memory_action, sales_mode, offline, offline_duplicates, drawer_gate}`. `drawer_gate` (DEV-2026-1528, intent `drawer_gate`, só em terminal `can_kick`) = `{lock, reading, cause, age_ms}`, como a tela leu a gaveta ao liberar a venda: `lock` é o estado da trava pela sonda (`armed`, `off`, `pending`, `not_applicable`), `reading` = `open` \| `closed` \| `unknown`, `cause` = `read_closed` (lida fechada), `closed_after_block` (fechou depois do bloqueio), `manager_override`, `sensor_lost`, `no_answer` ou `pulse_unseen` (sensor cego, `drawer_sensor_blind`), uma causa de `drawer_lock_off` (trava desligada) ou `not_checked` (a tela não leu a gaveta para esta venda, por exemplo depois de recarregar), e `age_ms` é o tempo entre a leitura e o fechamento, como veio (inteiro não negativo, sem teto). Vocabulário fechado, numa fonte só (`shop/services/pos_drawer.py`, que também guarda as causas de `drawer_lock_off` e `drawer_sensor_blind`): fora dele, cada campo vira `unknown`, inclusive `age_ms`; nunca recusa a venda (`normalize_drawer_gate`). Vai para a linha `sale` do livro (`payload.drawer`). `offline` = `{captured_at, prices_at, priced_at?, pricing?, tab?}` só na venda que o PDV fez SEM CONEXÃO e enviou depois pela fila local (intent `offline_captured_at`/`offline_prices_at`, `close_sale`; WP-PDV-SEM-CONEXAO §3.3, `shop/services/pos_offline_sale.py`): `captured_at` (ISO 8601 com fuso) é a hora em que o balcão cobrou e `prices_at` a da leitura de preços que a tela usou. `priced_at` existe quando a venda passou nas travas (sem desconto, sem taxa, sem entrega, sem encomenda, dinheiro/maquininha) e a hora é plausível (não no futuro, não mais velha que 24 h nem que o turno aberto; `prices_at`, quando vem, também: não no futuro, não depois de `captured_at`, não de antes do turno aberto, sem turno não mais velha que 24 h; implausível, a venda segue a régua de sempre): o kernel a precificou NESSA hora (`ctx["priced_at"]`, `modifiers.pricing_now`). `pricing` = `{priced_at, charged_total_q, server_total_q, difference_q, review_required?, review_lines?, operator?, acknowledged_by?, acknowledged_at?}` só quando, mesmo assim, a conta do servidor divergiu do cobrado: vale o cobrado (a sessão é regravada com os preços cobrados, política `external`, sem modifiers de desconto) e `difference_q = charged − server` (positivo: cobrou acima do preço daquela hora). `review_required: true` ("a conferir", dono 03/11/2026) quando o cobrado não se explica pelo catálogo da hora de `prices_at` nem da de `priced_at`, lido do histórico de preços (`ctx["catalog_as_of"]`, `CatalogService.unit_prices(as_of=)`; `pos_offline_sale.explain_charge`): `review_lines` = `[{sku, name, qty, charged_unit_price_q, charged_line_total_q, catalog_unit_price_q, catalog_line_total_q}]` (catálogo da hora da cobrança; `null` quando as linhas não se alinham), `operator` quem cobrou. O turno com venda a conferir só fecha com o gerente (`close_cash_shift`, `validate_manager_override`), que assina cada pedido em `acknowledged_by`/`acknowledged_at`. `tab` = `{outcome, tab_ref, tab_display, left_open?, adjusted?, already_paid?, already_paid_q?, paid_order_ref?}` quando a comanda mudou em outro dispositivo durante a queda: `outcome` `lines_left_open` (fechou só as linhas cobradas, por `line_id`; `left_open` = `[{line_id, sku, name, qty}]` seguem numa comanda aberta com o mesmo número), `already_paid` (a comanda já estava paga no pedido `paid_order_ref`; `already_paid` = `[{line_id, sku, name, qty, amount_q}]` não viraram pedido de novo, `already_paid_q` é o que foi cobrado em dobro) ou `tab_cleared` (comanda limpa no outro dispositivo: entrou como balcão). `adjusted` = `[{line_id, sku, name, qty, kind, charged_qty, tab_qty?}]`, `kind` `removed_elsewhere` \| `qty_changed_elsewhere`: vale o cobrado, só registro (sem acerto de quantidade). `offline_duplicates` = `[{client_request_id, captured_at, charged_total_q, lines, payment_methods, terminal_ref, shift_id, operator, tab_ref, tab_display}]` no pedido JÁ PAGO quando uma venda guardada cobrou de novo TODAS as linhas dele: nenhum pedido novo nasce (o reenvio devolve este pedido). Cada ajuste vira um `OperatorAlert` `pos_offline_sale_adjusted` (Gestor) e uma frase no relatório do caixa (`ShiftReadingProjection.offline_notes`). **Não há `cash_shift_id`**: a atribuição da venda ao turno é a linha `sale` no livro do `cashman` (ADR-022), nunca etiqueta no pedido |
| `external_order_code` | `string` | `shop/services/ifood_ingest.py` | — | Código do pedido no marketplace iFood. Duplicado em `ifood.order_code` |
| `merchant_id` | `string` | `shop/services/ifood_ingest.py` | — | ID do merchant na iFood. Duplicado em `ifood.merchant_id` |
| `ifood` | `dict` | `shop/services/ifood_ingest.py` · `shop/services/ifood_events.py` | `backstage/projections/ifood.py` · `backstage/projections/order_queue.py` · `shop/policies/ifood_concluded.remote_answer` (a resposta única sobre o fim: cancelou, concluiu, deve resposta ou nada) · `receipt_escpos` | Contexto do iFood (só em pedidos ingeridos via `ifood_ingest`). **Da ingestão:** `order_code`, `merchant_id`, `created_at`, `display_id` (o número que cliente, portal e suporte falam), `is_test`, `order_timing`, `schedule`, `totals`, `payments`, `benefits`, `additional_fees` (lista `{type, value_q, description, liabilities}` do `additionalFees` do pedido: as taxas que o iFood cobra do cliente além de itens e entrega, como pedido mínimo; `totals.additional_fees_q` é só a soma. O detalhe do Gestor usa as duas para explicar por que o total passa dos itens, em `backstage/projections/ifood.total_lines`), `delivered_by`, `pickup_code`, `takeout_at` (ISO UTC de `takeout.takeoutDateTime`: quando o cliente vem buscar o pedido de retirada; `""` quando não veio; sem fuso fica como veio e a tela não o lê. No imediato vira "Retirada às 19:40" no card e "Retirada prevista" no detalhe; no agendado quem fala é a janela de `schedule`), `ref_from_display_id` (bool — o `Order.ref` adotou o `display_id` como sufixo; `false` quando o número estava ocupado no dia ou não veio, e aí o card exibe o `display_id` à parte), `confirm_by` (ISO — quando o iFood cancela se ninguém confirmar: `createdAt` deles + `confirmation.external_sla_minutes` do canal; ausente com SLA 0). **Fatos de status vindos do iFood** (`{event_id, observed_at}`, gravados uma vez, pelo primeiro evento): `remote_confirmed` (CFM), `remote_dispatched` (DSP), `remote_concluded` (CON). **`recommended_preparation_start`** (de `ifood_events._record_preparation_recommendation`): a sugestão de início do preparo que o Preparo Inteligente do iFood manda no evento `RECOMMENDED_PREPARATION_START`, `{event_id, observed_at, created_at, metadata}` (`created_at` é o `createdAt` do evento; `metadata` vai como veio, sem chave de telefone, e `{}` quando não veio). A mais recente pelo instante do `createdAt` vence (comparado como data, não como texto); o mesmo `event_id` não regrava. Leitor: `backstage/projections/ifood.operation_summary`, que no agendado mostra "Preparo sugerido pelo iFood: <data> às <hora>" com a primeira data com fuso entre os valores do `metadata` (o formato dele não está documentado aqui; sem data legível, nada aparece). É fato, não regra: o preparo daqui segue abrindo pelo `schedule.preparation_start_at` (`preparationStartDateTime`), que a documentação do iFood manda respeitar quando for mais restritivo. Pedido que ainda não existe aqui deixa o evento sem ACK, e o iFood reentrega (o mesmo trato da `logistics`). **`remote_cancelled`** (de `ifood_events._process_cancellation`, gravado uma vez pelo primeiro CAN): `{event_id, observed_at, origin, code, reason, metadata}`, a origem (`CONSUMER`, `IFOOD`, `RESTAURANT`…), o código e o motivo como o iFood mandou, mais o `metadata` cru do evento. É dele que sai o `cancellation_reason` do pedido ("Cancelado no iFood por o cliente: …"); sem nada no `metadata`, a frase segue "Cancelamento confirmado pelo iFood". Um CAN que não pode ser aplicado (pedido já pronto ou saído aqui) grava o fato e cria o `OperatorAlert` `ifood_cancelled_not_applied`. Fato remoto parado no pedido é aplicado pelo `reconcile_ifood_orders` (maintenance-worker) até 3 h depois de observado; mais velho, vira `ifood_order_behind` e o operador encerra. Com `remote_concluded`, cancelar e recusar pelo operador saem recusados de antemão (`cancellation.ifood_concluded_refusal`: "O iFood já concluiu este pedido às HH:MM. Não dá mais para cancelar.", com a hora de `observed_at`), e as ações vêm desligadas com essa frase. ⚠️ O fato é gravado e o evento recebe ACK **mesmo quando o pedido local ainda não chegou ao ponto** — ACK é "armazenei", não "apliquei" (doc do polling; o Firefly Audit pune evento sem ACK). A aplicação local acontece depois, em `ifood_events.reconcile_remote`, chamada a cada transição pelo receiver do `order_changed`; ela nunca inventa preparo nem pula a custódia do entregador, e nenhum aviso sai ao iFood para etapa que um fato já cobre. **`patches`** (`list[dict]`, de `ifood_events._process_patch`) — o cliente ALTEROU o pedido depois de confirmado (`ORDER_PATCHED`). Lista acumulável, um registro por evento: `{event_id, change_type, items, old_total_q, new_total_q, observed_at, order_status, local_total_q, fiscal_authorized, reconciled}`. ⚠️ `reconciled` diz se a loja acompanhou: `True` significa que `order.data["adjustment"]` foi gravado e estoque e cozinha foram reconciliados; `False` significa que **o pedido local segue com os itens e o total originais**. Reconciliado, o registro guarda também `previous_financials` (`{totals, payments, benefits, payment_status}` de antes): `ifood.totals`, `ifood.payments` e `ifood.benefits` são REGRAVADOS com o pedido relido, porque é deles que a nota tira a base da casa e o Gestor o saldo; o `payment` (status, `collection`/`tenders`/`change_for_q` do dinheiro na porta) é refeito pela mesma leitura da ingestão enquanto nenhum tender foi liquidado. Junto vem `reconciliation` — o resumo `{revision, total_q, previous_total_q, diff, stock, kds}` quando reconciliou, ou `"blocked:<motivo>"` quando não: `test_order` (homologação não faz a padaria trabalhar), `fiscal_authorized` (a NFC-e já saiu e corrigir é decisão fiscal), `terminal` (pedido encerrado) e `fetch_failed` (a releitura no iFood falhou). Com a mercadoria já despachada o ajuste vale mas o estoque não se desfaz: `stock: {"skipped": "goods_left"}`. `items` é o DELTA do iFood (só os itens afetados), não a lista final; `old_total_q`/`new_total_q` são centavos do `oldTotal`/`newTotal` deles, e `None` quando o campo não veio (ausente ≠ zero). `fiscal_authorized` marca que a NFC-e já saiu, e aí corrigir é decisão fiscal — o sistema avisa e para. **`handshakes`** (`dict` por id da disputa, de `shop/services/ifood_handshake.persist_event`): as negociações da Plataforma de Negociação do iFood (o cliente pede cancelamento ou reembolso, às vezes depois da entrega). Cada registro: `{state, raw, received_at, settlements, response?, closed?, last_event_id}`; `raw` é o evento deles (com `expiresAt` e `timeoutAction`, o que o iFood faz sozinho se a loja não responder), `response` é a decisão do operador, `{id, decision, path, body, actor, requested_at, result?, sent_at?}`: `decision` é `accept`, `reject` ou `alternative` (contraproposta), e `path` é o fim da URL do POST em `disputes/{disputeId}/` (`accept`, `reject` ou `alternatives/{alternativeId}`), validado sob o lock. A contraproposta só sai para uma das `raw.alternatives` (`[{id, type, metadata}]`) de tipo conhecido: `REFUND`/`BENEFIT` com `body` `{type, metadata: {amount: {value: "<centavos>", currency: "BRL"}}}`, 0 < valor ≤ `metadata.maxAmount.value`; `ADDITIONAL_TIME` com `body` `{type, metadata: {additionalTimeInMinutes, additionalTimeReason}}`, ambos das listas `allowedsAdditionalTime*` deles. Tipo desconhecido é recusado, nunca adivinhado. A resposta do cliente chega como HSS `ALTERNATIVE_REPLIED` (estado `awaiting_customer`) e depois `ACCEPTED`/`REJECTED`/`EXPIRED`, às vezes com `selectedDisputeAlternative`, que o aviso do Gestor resume ("mais 20 minutos", "reembolso de R$ 5,00"), `received_at` (ISO) é quando a loja ficou sabendo e é de onde a Fila do Gestor conta o tempo. `handshake_pending` (bool) diz se há negociação não encerrada (`state` fora de `settled` e `order_cancelled`). Enquanto há uma aberta, existe um `OperatorAlert` `ifood_negotiation_open` com `respond_by` = o prazo deles (`ifood_handshake.sync_alert`). Quando o iFood cancela o pedido (`CAN`) com a negociação ainda sem o resultado dele (qualquer `state` fora de `settled`: aberta, `queued`, `sending`, `sent`, `unknown`, `expired`, `awaiting_customer`), `ifood_handshake.close_for_cancelled_order` passa o `state` a `order_cancelled` e grava `closed` = `{reason: "order_cancelled", event_id, at, state_before}` (`state_before` é o estado em que ela estava; ausente nos registros de antes da DEV-2026-1183); os avisos fecham com o fato `order_cancelled`, e a resposta que estava na fila não sai mais. A negociação que chega (HSD) depois do `CAN` (`remote_cancelled` já gravado) é registrada e nasce `order_cancelled`, sem aviso. O HSS que chegar depois segue registrado e leva o `state` a `settled`, com o `closed` mantido. Com a resposta do operador em `unknown` (envio sem confirmação) ou `expired` (prazo vencido antes do envio), existe um `OperatorAlert` `ifood_negotiation_response_unconfirmed` por negociação, que fecha quando o iFood manda o resultado dela (HSS) ou cancela o pedido (`CAN`). DEV-2026-1171, DEV-2026-1183. **Aceite que não chegou ao iFood (P1-3): NÃO há chave.** O estado (`pending` / `failed` / `sent` / `confirmed`) é derivado em `shop/services/ifood_accept_sync.state_for` de duas evidências que já existem: os fatos `remote_*` acima e a Directive do aceite (`ifood.status_callback`, `dedupe_key` `ifood.status_callback:<ref>:accepted`, a mais recente). Gravar uma cópia no pedido criaria uma terceira verdade para sair de sincronia. Com `failed`, o card e o detalhe mantêm `confirm_by` contando fora de `new`, existe o `OperatorAlert` `ifood_accept_not_delivered` (`respond_by` = `confirm_by`) e a ação `ifood-accept-retry` reabre a mesma Directive |
| `ifood_cancellation_request` | `dict` | `shop/services/ifood_cancellation.py` (`enqueue_locked`, `record_result`, `refuse_locked`) · `shop/services/ifood_events.py` | `ifood_cancellation.is_pending` · `lifecycle` · `operator_orders` · `backstage/projections/ifood.cancellation_notice` | O cancelamento que a LOJA pediu ao iFood (só o CAN dele cancela). `{id, state, requested_at, actor, reason, code, context, retryable, updated_at, last_error}`. `state`: `queued` → `sent` (o iFood respondeu 202) → `confirmed` (o CAN chegou). Pendente (`is_pending`) em `queued`, `sent` e `error` com `retryable`: o pedido fica TRAVADO (não aceita nem avança). `error` sem `retryable` = o iFood recusou no envio (4xx). `refused` = o iFood recusou depois, pelo evento `CANCELLATION_REQUEST_FAILED`: o pedido destrava e ganha `refused_at`, `refusal_reason` (o motivo deles, ou vazio), `refusal_event_id` e `refusal_metadata` (o `metadata` cru do evento). `superseded` = o CON chegou antes (`resolution=order_concluded`). Recusado (no envio ou por evento) abre o `OperatorAlert` `ifood_cancellation_refused`. Envio que esgotou as tentativas sem resposta (`record_not_delivered`, no `on_terminal_failure` do handler) vira `error` SEM `retryable`: o pedido destrava e abre o `OperatorAlert` `ifood_cancellation_not_delivered` (antes ficava `error`/`retryable` para sempre, travado). Pedir de novo grava um pedido NOVO por cima |
| `courier` | `dict` | `CourierDispatchHandler`, `services/courier.apply_status` | `_courier_block` (projection do gestor), webhook Machine (lookup por `data__courier__ride_ref`), notificação (`courier_tracking_url`), página do pedido (ação `track_courier` da promessa `dispatched`, só link http(s), casado com a parada do pedido e com a corrida não encerrada) | Corrida de entrega na logística externa (Machine). Ver detalhamento abaixo |
| `courier_reminder` | `dict` | `backstage.services.courier_reminder.dismiss` (POST `orders/<ref>/courier-reminder-dismiss/`, o "Dispensar" do aviso) | `courier_reminder.courier_reminder` (cartão do Gestor `courier_reminder` e `courier.reminder` no detalhe) | `{dismissed_at, dismissed_by}`: o lembrete TEMPORÁRIO de chamar o entregador foi dispensado, para todos os dispositivos (evento `courier_reminder_dismissed`). O lembrete em si não é gravado: é lido a cada leitura (entrega da casa em `preparing` ou `ready`, sem corrida viva nem chamada em curso, central configurada; depois de uma corrida N/C ele volta 2 min depois do fim dela, mesmo dispensado antes, com `stage = retry`) e vale a partir de início do preparo + `Shop.defaults.delivery.courier_reminder.minutes` (padrão 10; `enabled` padrão ligado; Admin → Pedido e entrega). Início do preparo = primeiro marco disponível: `kds_started` → `preparing_at` → `accepted_at` → `created_at` (a comanda não paga não grava `kds_started`). Sai inteiro quando a chamada antecipada existir (`docs/plans/WP-ENTREGADOR-CHAMADA-ANTECIPADA.md`) |
| `dispatch` | `dict` | `operator_orders.advance_order`, `mark_equipment_returned` | Custódia e projeções do Gestor | `equipment` conserva tipos legados (ex. `card_machine`); `equipment_out_at/by`, `equipment_back_at/by` são trilha. Novo `device_ref` (UUID string) e `device_label` registram qual dispositivo foi levado, sem inferir históricos. `trip_ref` (ref do pedido que abriu a saída) existe só nos pedidos que saíram JUNTO com outro: a saída é o pedido-âncora mais os que apontam para ele, e o pedido de cartão que entra numa saída com maquininha grava o mesmo `device_ref` sem reserva nova (o vínculo `DeliveryDevice.current_order` fica com quem a reservou). `collector: "courier_partner"` + `collector_at`: o pedido saiu pela coleta da TaOn (status `E`, `advance_order(partner_collects=True)`, decisão do dono 13/10/2026) sem troco da gaveta nem maquininha registrados no Gestor; fato externo não inventa custódia (a trava `guard_dispatch` aceita esse despacho sem reserva). `custody_at/by`: a custódia da TaOn foi registrada NA CHAMADA ("Chamar entregador", `operator_orders.record_partner_custody`, decisão do dono E4=1): troco da gaveta (`courier_out`) e/ou maquininha (`equipment`, `device_ref`) pelas mesmas peças do despacho do Gestor, com `collector: "courier_partner"` já gravado; a coleta depois não lança nada, e a chamada repetida sem a custódia ter voltado não lança de novo. Na corrida da TaOn com várias paradas (`backstage.services.orders.courier_group_dispatch`) a custódia grava `trip_ref` = o pedido da primeira escolha (a corrida é uma saída) e a maquininha é uma só: o primeiro pedido de cartão a reserva, os outros gravam o mesmo `device_ref`; `trip_ref` sai junto com a custódia quando ela volta. `custody_returns` (lista de `{at, by, reason, change_q, equipment, device_label}`): a corrida terminou sem coleta (`N`, `C`, pedido cancelado antes do `E`) e `operator_orders.return_partner_custody` devolveu o troco (`courier_in` com `payload.custody_return = true`, que anula o `courier_out` em `courier_change_by_order` e na conciliação) e a maquininha (`mark_equipment_returned`); as chaves da custódia saem do `dispatch` e a chamada seguinte registra do zero. "Chamar de novo" mantém a custódia (a nova chamada sai no mesmo gesto). `courier_back_at/by`: "Entregador voltou" fechou a saída (`operator_orders.courier_returned`: entregue, acerto com troco integral, maquininha devolvida, concluído). Maquininha na rua além de `Shop.defaults.delivery.card_machine_alert_minutes` (default 120; 0 desliga) vira alerta `card_machine_overdue` (`check_card_machines_out`, no ciclo do `maintenance_worker`). Disponibilidade individual vem exclusivamente de `backstage.DeliveryDevice.current_order` (vínculo exclusivo), alterado na mesma transação do despacho/devolução. Pagamento é independente. |
| `auto_ready` | `dict` | `kds.on_all_tickets_done` → `order_undo.record_auto_ready` (antes da transição a READY); some em `order_undo.undo_auto_ready` e no recall do ticket (`kds.reopen_ticket`) | `order_undo.ready_hold`, `lifecycle.enqueue_phase`, `LifecyclePhaseHandler`, `order_queue._undo_projection` | O pronto automático da Cozinha (SUITE-UX §5.1). `{token, at, undo_until, ticket_ids, actor, via}`: `token` (hex) identifica ESTE pronto; `at`/`undo_until` ISO; `ticket_ids` = o ticket cuja baixa fechou o pedido (o desfazer o reabre); `via` = a porta do toque que fechou a última estação (`station` · `exit` · `pos` · `scanner`, de `KDSTicket.COMPLETED_VIA_*`; `item_removed` = o item que faltava saiu do pedido, e `ticket_ids` é o último Pronto), para o Gestor dizer quem marcou o pronto. Enquanto `undo_until` não vence, a fase `on_ready` (aviso de pronto, nota da sacola, corrida) fica agendada para `undo_until` com `hold_token`; desfeito, vira no-op. O `readyToPickup` do iFood sai na hora (o card diz "iFood já avisado"). Só fora do balcão e com `fulfillment.ready_undo_seconds > 0`. Fica no pedido depois da janela (o card diz "Pronto pela Cozinha", ou "Pronto marcado na Saída/no PDV/pelo leitor" conforme `via`). |
| `pending_handoff` | `dict` | `operator_orders.advance_order(undo_window=True)` → `order_undo.request_handoff`; some no commit (`order_undo.commit_handoff`), no desfazer (`undo_handoff`) ou na recusa da gravação | `order_undo`, `HandoffCommitHandler`, `operational_actions`, projeções do Gestor e da Saída | Entregar/Despachar tocado no Gestor ou na Saída e ainda não gravado. `{token, from_status, to_status, requested_at, commit_at, actor, change_out_q, cash_shift_id, equipment, trip_ref}`: os argumentos do toque, reaplicados por `advance_order(handoff_token=token)` quando `commit_at` vence (directive `order.handoff_commit`). Até lá o status não muda e nada sai da casa. Recusa na gravação (turno fechado, maquininha tomada) apaga o registro e cria alerta `handoff_refused`. Entra na revisão `advance`. |
| `made_to_order_consumption` | `dict` | `shop/services/made_to_order.consume` (directive `stock.consume_made_to_order`) e `.settle_cancellation` (directive `stock.settle_made_to_order_cancellation`) | auditoria, B.I. (margem do feito na hora, F4 do WP-BAIXA-DE-INSUMO-NA-VENDA) | O insumo que a venda do item feito na hora baixou (ADR-040): `{consumed_at, lines: [{sku, qty, recipe_ref, items: [{sku, unit, needed, issued}]} | {sku, qty, option: {group, ref, name}, items: [...]}], shortfalls?: [{sku, unit, sold_sku, option?, needed, issued, short}], cancellation?: {settled_at, returned: {sku: qty}, wasted: {sku: qty}}}` (quantidades em string Decimal, na unidade da ficha; a linha com `option` é o adicional escolhido, uma por opção de cada item, na unidade-base do insumo; `shortfalls[].option` = nome do adicional). **Rastro, não guarda**: a idempotência mora no recibo permanente das duas directives e no ledger (`Move.metadata.source` = `sale`/`sale_cancel` com o `order_ref`), então uma regravação do `data` por outra fase nunca faz a baixa rodar duas vezes. Ausente em pedido sem item de ficha vigente "Na hora" (`Recipe.production_mode`) e sem adicional com `consumes` |

### courier — detalhamento

Corrida de entrega via logística externa (Machine/Gaudium). Escrito pelo
`CourierDispatchHandler` (abertura) e por `services/courier.apply_status`
(funil único de status: webhook + polling convergem nele). Status usa a letra
crua da Machine (`D` distribuindo, `G` aguardando aceite, `P` pendente, `A`
aceita, `S` em espera, `E` em andamento, `F` finalizada, `N` não atendida,
`C` cancelada, `U` agrupada); labels pt-BR só na projection.

```jsonc
"courier": {
  "provider": "machine",
  "service": "taon",               // o serviço de entrega da corrida (`DeliveryService.ref`), gravado quando ela abre: o padrão do Admin (DEV-2026-030, M1). Quem fala com ele é `services/delivery_services.courier_backend(block)`; corrida sem a chave (aberta antes) segue com a central configurada
  // Corrida dos entregadores da casa (DEV-2026-030, M2; `services/own_fleet`): `provider` = "own_fleet", `service` = "casa",
  // `ride_ref` = "CASA-…", as mesmas letras internas (A designada, E saiu,
  // F entregue, C cancelada), `driver` = {name, phone, vehicle_model} do cadastro, `courier_ref` = o `Courier.ref`,
  // `estimate.value_q` = o valor da tabela (vira `final_value_q` na entrega), `note` = a observação da casa para o
  // entregador, escrita no "Quem leva" e mostrada na página do link (até 200 caracteres; M3c, #2899),
  // `slip_printed_at` = ISO da PRIMEIRA via impressa da rota com o QR do link (`house_route_slip`; a seguinte sai "2a VIA"; #2406) e
  // "problems": [{"kind": "no_answer", "at": "iso", "by": "courier:diego", "payment": "card"}]  // a folha "Problema" do link
  "ride_ref": "184532",            // corrida ATIVA (string); some quando N/C arquiva. A TaOn o chama `id_mch`: o nome dela vive só na porta (`adapters/courier_machine.py` e o webhook); a migração `shop.0129` renomeou o que estava gravado (M1b-a, #2552)
  "status": "E",                   // letra Machine crua
  "called_at": "iso",              // a PRIMEIRA chamada pedida (courier.request_dispatch), antes da central responder
  "called_by": "operator:ana",     // quem pediu (ator do request_dispatch); encerra o lembrete do Gestor
  "ride_number": 2,                // o número da corrida, 1 a 26, gravado na chamada (courier.next_ride_number, sob trava): na tela é a LETRA (courier.ride_letter: 1 é A, 26 é Z) e a cor (repete a cada 6). O número em si nunca se escreve para o operador. O que a tela mostrava vale se continuar livre; senão, o menor livre entre as corridas vivas. Igual em todos os pedidos da corrida. Seção Entregas do Gestor
  "requested_at": "2026-07-07T18:02:11-03:00",
  "dispatched_at": null,           // setado no primeiro E (coleta)
  "finished_at": null,             // setado no F
  "driver": {"name": "", "phone": "", "vehicle_plate": "", "vehicle_model": "", "vehicle_color": ""},  // a partir de A; a leitura da corrida atualiza (cor só pela listagem)
  "tracking_url": "",              // link de rastreio da parada DESTE pedido (a partir de A); vai no aviso de saída e no botão "Acompanhar o entregador" da página do pedido. Só é gravado com o casamento provado (`courier.link_for_order`); lê-se por `courier.proven_tracking`, nunca direto
  "confirmation_code": "",         // código de confirmação da mesma parada; gravado e lido junto com o link
  "tracking_match": "id",          // a prova do casamento do link com a parada: "id" (a entrada da TaOn nomeia o pedido por `id_externo`/`numero_pedido`, nos links ou na parada da listagem v1) | "stop" (pelo `stop_id` gravado, ou pelo `id` da parada que a listagem v1 da TaOn nomeia com a ref no `numero_pedido`, #4564) | "single" (corrida de um pedido só) | "position" (uma entrada por parada, na ordem de `ride_orders`, tamanhos iguais). Sem esta chave o link e o código são tratados como ausentes (falha fechada); sai no arquivamento e, com o link e o código, quando a TaOn junta a corrida a outra ou desfaz a juntada (`courier.record_grouped`, #5379; `courier.record_ungrouped`, #5384)
  "stop_id": "",                   // id da parada deste pedido na TaOn (`parada_id`); hoje só LIDO pelo casamento do link. Quem grava é a entrega por parada (#2428)
  "estimate": {"value_q": 1250, "minutes": 18.0, "km": 4.2, "with_return": true},  // custo interno (centavos); `with_return` = cotada com `com_retorno`, o mesmo `retorno` que a abertura pede (`courier.needs_return`: cobrança na porta ou maquininha da casa)
  //   corrida com várias paradas: a chamada grava no pedido que a abriu a cotação da ROTA inteira, com
  //   `"stops": ["REF-1", "REF-2"]` (as paradas na ordem do percurso). O custo que a tela e o B.I. afirmam para a
  //   corrida juntada só usa uma cotação cujas `stops` são as paradas dela (J13): a cotação sozinha de antes de juntar nunca vale
  "final_value_q": null,           // finished.final_value convertido p/ centavos (corrida com várias paradas: o valor da corrida inteira, repetido em cada pedido)
  "ride_orders": ["WEB-A47", "WEB-A51"],  // só na corrida com várias paradas: os pedidos dela na ordem das paradas; a leitura (`courier.sync`) roda no primeiro e aplica a todos; sai no arquivamento
  "grouped_into": "802562401",     // a corrida da TaOn que absorveu esta (letra U): o id vem da recusa 97 da leitura (`solicitacao_agrupadora_id`). O `ride_ref` não muda (custódia e histórico são dele); a batida e o aviso da agrupadora passam a valer para o pedido (`courier.record_grouped`). Sai quando a própria corrida volta a responder (`courier.record_ungrouped`) e no arquivamento (vai para a tentativa, e a agrupadora retomada a retoma)
  "grouped_orders": ["WEB-A52"],   // na agrupadora: os pedidos que a TaOn juntou nesta corrida. Com ele (ou com `grouped_into`) o link só vale casado pela parada (`tracking_match` "id" ou "stop") e a chegada ao cliente não se atribui; sai no arquivamento
  "door_charge": {"cash_q": 5800, "change_for_q": 10000, "card_q": 0},  // cobrança na porta registrada na coleta (E); a mesma régua da observação da corrida (`courier.door_charge`)
  "door_charge_note": "Pedido A47 · Cobrar R$ 58,00 em dinheiro · troco para R$ 100,00",  // a observação que FOI à TaOn na abertura (recibo `dispatch_attempt.note`); a TaOn não altera corrida aberta, e `courier.charge_outdated` compara com a de agora para o aviso "O pedido mudou depois da chamada" (Gestor e PDV); sai no arquivamento
  "last_event_at": "iso",
  "last_source": "webhook",        // "webhook" | "poll" | "dispatch" | "operator:<nome>"
  "status_at": {"D": "iso", "A": "iso", "S": "iso", "E": "iso"},  // 1ª vez de cada letra (D na abertura); o B.I. mede daqui a chegada do entregador. Na desistência (`reopens`) o `A`/`S` de quem saiu sai daqui, e o próximo aceite grava a própria hora
  "last_provider_at": "iso",       // `datetime` do último aviso do WEBHOOK aplicado (`apply_status`/`record_reopen`); aviso mais velho que este chegou fora de ordem e é recusado (`courier_status_ignored`). A leitura (poll) não lê nem grava. Sai no arquivamento
  "reopens": [                     // desistências do entregador na MESMA corrida (`courier.record_reopen`: webhook `C` com `will_reopen`; ou `apply_status` quando uma aceita volta a procurar antes da coleta). A corrida NÃO é arquivada: mantém `ride_ref`, volta a `D`, perde `driver` e o andamento dele. Enquanto o status for D/G/P, a última entrada é a frase da tela (`courier.reopen_view`: "Diego desistiu às 14:32. A TaOn já procura outro."). Vai com a corrida para `attempts` no arquivamento
    {"at": "iso",                  // quando (o `datetime` do aviso; sem ele, a hora em que chegou)
     "driver": "Diego",            // o nome de quem saiu ("" quando o aceite dele nunca chegou aqui)
     "source": "webhook",          // "webhook" | "poll"
     "reason": "withdrew",         // "withdrew" (desistiu) | "transfer" (webhook `T`: a TaOn está trocando o entregador; a tela diz "A TaOn está trocando de entregador", nunca falha)
     "accepted_at": "iso"}         // o `status_at.A` dele, quando havia (para o B.I.)
  ],
  "attempts": [                    // corridas anteriores (N/C ou canceladas p/ re-despacho); sem `ended_at`: a segunda corrida que abriu para o mesmo pedido e que uma pessoa precisa cancelar
    {"ride_ref": "184501", "status": "N", "requested_at": "iso", "status_at": {"D": "iso", "N": "iso"}, "ended_at": "iso",
     "final_value_q": 1200,        // só quando a TaOn fechou valor (inclusive taxa de cancelamento): o B.I. soma o custo daqui
     "estimate": {...},            // da corrida que terminou (F) ou da N/C que pode ser retomada; cotação para quando falta o valor final
     "ride_orders": ["NB-A", "NB-B"],  // só da corrida com várias paradas
     "reopens": [...]}             // só quando houve desistência nela (mesmo formato de `courier.reopens`)
  ],
  "error": {"message": "...", "at": "iso"},  // falha terminal do despacho; limpo no re-despacho
  "progress": {                    // andamento lido da central (`courier.apply_snapshot`); só chaves com valor; sai no arquivamento
    "accepted_at": "iso",          // aceite (details.progress.accepted_at / listagem data_hora_aceite_utc)
    "pickup_eta_at": "iso",        // aceite + accept_eta_seconds: o "tempo até o local de coleta" da TaOn
    "pickup_eta_minutes": 7,       // accept_eta_seconds em minutos, no aceite
    "pickup_km": 1.8,              // distância do entregador até a loja no aceite
    "near_pickup_at": "iso",       // arrival_at_surroundings (arredores da loja) ou webhook AN antes do E (`courier.record_pickup_event`)
    "arrived_pickup_at": "iso",    // chegou à loja: details.pickup_arrival, listagem data_hora_chegada_local_utc, webhook AP antes do E, ou AW (quem espera, chegou)
    "waited_pickup_at": "iso",     // webhook AW antes do E: a TaOn avisa que a espera na loja passou do combinado; a tela do Gestor vira aviso
    "picked_up_at": "iso",         // start_trip / data_hora_inicio (coleta, do lado da central)
    "trip_minutes": 9.0,           // estimated_duration_minutes (viagem loja → cliente)
    "trip_km": 3.4,                // traveled_distance_km (v2, quando existe); senão estimated_distance_km (v1)
    "arrived_dropoff_at": "iso",   // webhook AP depois do E (chegou ao cliente)
    "finished_at": "iso", "cancelled_at": "iso", "cancelled_reason": ""
  },
  "sync": {                        // a leitura da corrida está falhando (`courier.record_sync_failure`); sai na primeira leitura boa
    "failing_since": "iso",        // primeira batida que falhou: a tela diz "sem notícias da TaOn desde HH:MM"
    "last_error": "...",           // a recusa de cada via (ex.: "[67] O usuário informado não pode realizar essa operação.")
    "alerted_at": "iso"            // virou aviso `integration_failed` (marcador "corrida <ride_ref>") após `SYNC_ALERT_AFTER` batidas
  }
}
```

A projeção do Gestor (`_courier_block`) entrega o andamento já resolvido por
`courier.progress_view(block)`: `pickup_eta_at`, `near_pickup_at` e `waited_pickup_at` (só em A/S), `arrived_pickup_at`,
`picked_up_at`, `delivery_eta_at` (coleta, ou chegada prevista à loja, + viagem; sem a
viagem da central, a da cotação), `arrived_dropoff_at` e `sync_since`. Instantes ISO: a
tela conta os minutos com o relógio dela. As contagens de falha seguidas moram no cache
(`courier:sync_failures:<ride_ref>`), para a revisão do pedido não girar a cada batida.

A foto do entregador NUNCA vai para o pedido (dado pessoal, endereço assinado): o
endereço dela (`photo_url` do aviso de aceite) mora em `courier:photo_url:<ride_ref>` e a
foto baixada em `courier:photo:<ride_ref>`, só no cache, apagados no fim da corrida (F, N,
C, desistência ou troca) e com teto de 6 h (`courier.DRIVER_PHOTO_SECONDS`). A tela a
pede por `deliveries/<ride_ref>/driver-photo/`, que responde 404 com a corrida encerrada e
sempre `Cache-Control: no-store`.

### waitlist — detalhamento

A fila é uma compra em DUAS fases. A reserva não cobra nada e não corre
relógio; a confirmação, sim.

```json
"waitlist": {
  "state": "confirming",          // fermata | confirming | confirmed | released
  "sku": "PAO-FRANCES",           // o SKU que espera a fornada
  "qty": "2",                     // quantidade reservada (string decimal)
  "opened_at": "iso",             // quando a fornada saiu e a janela abriu
  "deadline": "iso",              // só em confirming — prazo do cliente
  "confirmed_at": "iso",          // só em confirmed
  "released_at": "iso",           // só em released
  "release_reason": "confirmation_timeout"
}
```

| Estado | De onde vem | O que significa |
|--------|-------------|-----------------|
| `fermata` | **derivado**: hold com `metadata.planned` e `expires_at IS NULL` | Reservado, esperando a fornada. Sem prazo, sem cobrança: o commit não cria o Pix/cartão nem com `payment.timing=at_commit`, e a conferência de pagamento da tela também não (`policies/waitlist_charge.charge_waits_for_the_queue`, #2730) |
| `confirming` | `waitlist.open_window` (sinal de materialização) | A fornada saiu; o cliente tem `deadline` para confirmar |
| `confirmed` | `waitlist.confirm` (cliente, via `POST /api/v1/orders/{ref}/waitlist-confirm/`) | Vaga garantida; a cobrança acontece aqui (`charge_at=confirmation`) |
| `released` | `waitlist.release` (timeout via `sweep_waitlist_windows`, ou recusa) | Saiu da fila; hold liberado, cliente avisado, `OperatorAlert` no Gestor |

**Encomenda e pedido pago não são fila** (laudo de 09/11/2026): o hold da encomenda
também nasce com `metadata.planned`, mas `waitlist.is_outside_the_queue` (`is_preorder`
gravado no commit, ou pagamento capturado cobrindo o pedido) devolve `none` em `state_for`,
impede `open_window` de chamar o cliente e faz `release`/`sweep_expired` recusarem soltar
a reserva. Os desfechos `confirmed`/`released` já gravados continuam lidos.

Liberação **nunca é silenciosa**: cliente (`waitlist_released`) e loja
(`OperatorAlert type="waitlist_released"`) são avisados, e com
`release_policy=serve_next` a vaga vai ao próximo da fila (FCFS) na hora.

Configuração em `ChannelConfig.waitlist` — ver [business-rules.md §4.3.1](../business-rules.md).

### Chaves seed-only para QA adversarial

Estas chaves só devem ser escritas por seed/dados demo. Elas existem para
exercitar jornadas de seguranca, confiabilidade e atendimento, sem virar
contrato de negocio em producao.

| Chave | Tipo | Escrito por | Lido por | Descrição |
|-------|------|-------------|----------|-----------|
| `edge_case` | `string` | Nelson seed | QA manual/automatizado, relatorios de auditoria | Marcador deterministico de cenario adversarial. Ex: `"low_attention_payment_pending"`, `"low_attention_payment_expired"`, `"marketplace_stale_confirmation"` |


### Chaves lidas por views (convenience — fallback para vazio)

| Chave | Tipo | Lido por | Descrição |
|-------|------|----------|-----------|
| `customer_name` | `string` | — | **Não usar.** Views agora lêem `customer.name` canônico com fallback para `order.handle_ref`. Reservado para canais legados que achatam o nome |
| `delivery_method` | `string` | pedidos._enrich_order, kds._enrich_order, PedidoAdvanceView | **Não escrito pela checkout padrão.** Falls back para `""`. Previsto para canais que usam `delivery_method` em vez de `fulfillment_type` |
| `customer_phone` | `string` | NotificationHandler._resolve_recipient | **Não escrito diretamente.** Fallback quando `customer.phone` não encontrado |

### payment — detalhamento

**Contrato**: `{intent_ref, method}` são as chaves canônicas. Status de pagamento vive
em Payman (`PaymentService`) — nunca duplicado em `order.data`. Demais chaves são
dados de display (UI) ou audit (rastreabilidade).

```json
{
  "method": "pix",
  "intent_ref": "INT-abc123",
  "idempotency_key": "order-payment:ORD-001:pix:2500:...",
  "amount_q": 2500,
  "qr_code": "data:image/png;base64,...",
  "copy_paste": "00020126...",
  "expires_at": "2026-03-30T10:15:00Z",
  "e2e_id": "E123456789",
  "pix_receipts": {"E123456789": 2500},
  "paid_amount_q": 2500,
  "captured_at": "2026-03-30T10:12:00Z",
  "client_secret": "pi_xxx_secret_yyy",
  "transaction_id": "TXN-001",
  "error": "Gateway timeout (truncado a 200 chars)"
}
```

Classificações: **canonical** = fonte de verdade para decisões; **display** = dados de UI, nunca usado para lógica; **audit** = rastreabilidade; **idempotency** = flag de deduplicação.

**Status de pagamento NÃO está aqui** — consulte sempre `payment_svc.get_payment_status(order)` (canonical source: Payman).

**Invariante de canal — quem escreve `payment` escreve o valor FINAL.** O documento
fiscal deriva o desconto do que está aqui: o adapter NFC-e calcula
`valor_desconto = produtos + frete − pagamento`. Um `payment` defasado (menor que
`order.total_q` depois de uma edição pós-pagamento) não vira erro — vira um
**desconto que não houve** dentro de um XML válido, subdeclarando a venda. O PDV
já sela isso em `_reconcile_order_payment_to_total` (`shop/services/pos.py`) e
todo canal novo (ManyChat, iFood direto) herda a mesma disciplina. Guarda:
`shop/services/fiscal._payment_below_total` recusa emitir e levanta o alerta
`fiscal_payment_mismatch` em vez de mandar o documento errado.


| Sub-chave | Tipo | Classe | Escrito por | Lido por | Descrição |
|-----------|------|--------|-------------|----------|-----------|
| `method` | `string` | **canonical** | CheckoutView → CommitService; POS (`shop/services/pos.py`) | lifecycle, views, handlers | `"pix"`, `"cash"`, `"credit"`, `"debit"`, `"link"`, `"card"`, `"external"`; `"mixed"` quando o PDV recebe em mais de um meio (ver `tenders`). ⚠️ **`credit`/`debit` são do BALCÃO** — a maquininha é física, os dois liquidam sem gateway (`PaymentIntent.METHODS_WITHOUT_GATEWAY`). **`link`** é o pedido remoto anotado no PDV: sem maquininha, COM gateway, o intent nasce `pending` e o webhook captura. **`card` é da LOJA ONLINE** (o gateway sabe a bandeira) e do histórico: continua aceito e legível, mas o PDV não o oferece mais. Nada de backfill — as leituras convivem |
| `intent_ref` | `string` | **canonical** | `payment.initiate()` | `payment_svc.get_payment_status`, PaymentStatusView, reconciliação financeira | Ref do intent no Payman. Pix/cartão: intent do gateway. `cash`/`external` **com `collection == "terminal"`** (venda do PDV): intent capturado no ato (`PaymentService.settle`, `gateway=""`), gravado depois do total selado (ADR-022). Sem `collection` (loja online) ou `on_delivery` (COD): ausente até o acerto (`settle_delivery_cash` grava). Venda **mista** do PDV não tem `intent_ref` no topo: cada `tenders[].intent_ref` aponta o intent do seu método (pix/cartão dentro de mista nascem `asserted_at_terminal` no `gateway_data`). `account` ("em conta", só cliente com `Customer.metadata.house_account`): intent nasce **autorizado** (= deve; `PaymentService.charge_to_account`, `gateway_data.customer_ref`) e vira capturado no acerto (`gateway_data.settled_with/settled_by`); saldo devedor = Σ autorizados (derivado) |
| `idempotency_key` | `string` | idempotency | `payment.initiate()` | adapters Payman/gateway | Chave da tentativa de pagamento para retry seguro; não é status e não libera fluxo operacional |
| `amount_q` | `int` | **canonical** | `payment.initiate()`, POS (`_reconcile_order_payment_to_total`) | PaymentView, templates, emissão de NFC-e (`shop/services/fiscal`) | Valor em centavos. **Tem de ser o valor final da venda** (ver invariante acima): a NFC-e deriva o desconto dele. Em venda mista quem manda é a soma dos `tenders` |
| `qr_code` | `string` | display | `payment.initiate()` | PaymentView template | QR code image (data URI) — PIX only |
| `copy_paste` | `string` | display | `payment.initiate()` | PaymentView template | Brcode PIX copia-e-cola — PIX only |
| `expires_at` | `string` | display | `payment.initiate()` | PaymentStatusView (expiração), PDV (`_pos_payment_response` → "Pague até …"), acompanhamento (`promise.deadline_at`), `payment.timeout` (agendamento) | ISO datetime (tz-aware) de vencimento da cobrança — o QR do **Pix** e o **link de pagamento**. No link é UM relógio escrito nos dois lados: o mesmo instante vai ao Stripe (`Session.create(expires_at=...)`) e ao `PaymentIntent.expires_at`; vale `min(agora + payment.link_timeout_minutes do canal, corte do atendimento)` preso à régua do Stripe (30 min–24 h) — ver `docs/guides/payments.md`. Vencido, a Directive `payment.timeout` pergunta ao gateway e cancela (`payment_expired`); a reconciliação diária acusa o que escapar (`expired_payment_link`) |
| `client_secret` | `string` | display | `payment.initiate()` | PaymentView template | Stripe PaymentIntent secret — card only |
| `e2e_id` | `string` | audit + idempotency | `EfiPixWebhookView` | EfiPixWebhookView (deduplicação), `payment_efi.refund` | End-to-end ID da transação PIX |
| `pix_receipts` | `object` | audit + idempotency | `confirm_pix` | `confirm_pix` (soma dos recebimentos) | Um Pix por chave (`e2e_id`, ou `txid:<txid>` quando o chamador não tem e2e) → centavos. Existe para que dois Pix parciais SOMEM até cobrir a cobrança sem que a reapresentação do mesmo Pix conte duas vezes |
| `paid_amount_q` | `int` | audit | `confirm_pix` | `confirm_pix` (suficiência do recebido) | Total recebido em Pix para o pedido = soma de `pix_receipts`. **Não é prova de pagamento**: quem diz se a venda está paga é o Payman |
| `captured_at` | `string` | audit + idempotency | `confirm_pix` / `payment.capture()` / POS | `confirm_pix` (guard de re-dispatch do `on_paid`) | ISO datetime da captura SUFICIENTE (só gravado quando o valor capturado cobre `total_q`; pagamento parcial não grava) |
| `transaction_id` | `string` | audit | `payment.capture()` | — | Transaction ID do adapter pós-capture |
| `card_funding` | `string` | fiscal | `payment.capture()` (adapter Stripe, `latest_charge.payment_method_details.card.funding`) | emissão de NFC-e (`fiscal_focusnfe._payment_code`) | `credit` \| `debit` \| `prepaid` \| `unknown` — como o cliente pagou o cartão no Checkout da Stripe (loja e link). Decide o tPag 03/04; ausente → 99 outros |
| `confirmation_mode` / `provider_environment` / `is_test_confirmation` | `string` / `string` / `bool` | financial provenance | `payment._persist_intent` e as capturas (`confirm_pix`, `settle_from_gateway`), copiando do `gateway_data` do intent — nunca do webhook | fechamento (`closing._payment_method_totals`), livro do turno (`cash_session`), B.I. (`bi/sources/orderman`), conciliação, Gestor ("Pagamento simulado, sem dinheiro"), porta fiscal (`fiscal.simulated_payment_blocks_emission`) | Marca gravada pelo ADAPTER no intent antes de qualquer confirmação (`payment_provenance.provenance_stamp`). `provider_simulated` = nenhum real entrou: Efí homologação (`sandbox`), Stripe em chave de teste (`test`) e o simulador local `payment_mock` (`local_mock`, inclusive o botão "Simular pagamento"). `provider_live` = dinheiro de verdade. Ausente = legado, conta como real. Simulado sai de toda receita pela MESMA régua; NFC-e de produção nunca sai para ele (homologação sai) |
| `gateway_checked_at` | `string` | throttle | `payment.reconcile_with_gateway_if_due()` | o próprio (janela mínima entre perguntas) | ISO datetime da última pergunta ao gateway pelo estado deste pagamento. Existe para o acompanhamento poder reconciliar em toda leitura sem transformar cada refresh do cliente numa chamada ao provedor (`GATEWAY_RECHECK_SECONDS`). **Não é status**: quem diz se a venda está paga é o Payman |
| `marked_paid_by` | `string` | legacy audit | endpoint removido | leitura histórica apenas | Campo legado de versões antigas; não é status de pagamento, não deve liberar fluxo operacional e não existe mais como ação de operador |
| `error` | `string` | audit | `payment.initiate()` | — | Mensagem de erro se create_intent falhou (max 200 chars) |
| `checkout_url` | `string` | display | `payment.initiate()` (métodos hospedados: `card`, `link`) | resultado da venda no PDV (`_pos_payment_response`), aviso `payment_link_sent` (`notification._build_context` → `{checkout_url}`) | URL da sessão hospedada (Stripe Checkout) que o cliente abre para pagar. Distinta do `payment_url` do aviso, que é o acompanhamento |
| `last_decline` | `dict` | display | `payment.record_card_decline()`, chamado pelo webhook `payment_intent.payment_failed` (`adapters/payment_stripe`) e pela conferência com o gateway (`settle_from_gateway`, quando o Stripe responde `declined`) | `projections/order_tracking._build_promise` (degrau `payment_card_declined`) | `{code, at}`: a última recusa do cartão (código do Stripe, ou `"declined"` quando veio da conferência; ISO datetime). Existe para o acompanhamento dizer "O cartão não foi aprovado" em vez de repetir o convite para pagar. **Não é status**: a autorização posterior (`payment_authorized`) passa na frente na cascata |
| `switched_from_card` | `dict` | audit | `payment.switch_declined_card_to_pix()` (ação `pay_with_pix` do acompanhamento, `POST /api/v1/orders/<ref>/payment/switch-to-pix/`) | idempotência da troca (segundo toque devolve o pedido já em Pix) | `{intent_ref, at}`: a cobrança do cartão recusado que o cliente trocou por Pix (já cancelada no gateway antes de o Pix nascer) e quando. O Gestor lê o mesmo fato no evento `payment_switched_to_pix` da linha do tempo |
| `capture_failure` | `dict` | display | `payment._capture_once` (captura do cartão autorizado recusada no aceite; apagada na captura seguinte que passar) | `payment.capture_failure()` → `projections/order_tracking._build_promise` (degrau `payment_capture_failed`), `display_status_key`/`_payment_info` (`card_capture_failed`), Gestor (`order_queue`: pílula, bloqueio e aviso "Cobrança recusada"), `cancel_reasons.reason_key_of` ("Pagamento não confirmado" vira `card_capture_failed`) | `{code, at, intent_ref}`: a cobrança do cartão autorizado não passou. Só vale para o `intent_ref` atual e enquanto não há `transaction_id`. Existe para o cliente e o Gestor dizerem a mesma coisa (beta 06/11) em vez de "Cartão autorizado" ao lado de "Aguardando pagamento". O fato também vai ao histórico como evento `payment.capture_failed` |
| `repayment` | `dict` | **canonical** | `payment.request_new_payment_after_capture_failure` (a captura do cartão falhou depois do aceite, a autorização velha foi anulada no gateway e uma cobrança nova nasceu) | `payment.awaiting_repayment()` → acompanhamento (`payment_card_ready` com `repayment`: "A cobrança no cartão falhou"), Gestor (`order_queue`: "Aguardando novo pagamento" na pílula e no bloqueio) | `{after_intent_ref, requested_at, deadline_at, pix_allowed}`. `deadline_at` é o prazo único do novo pagamento (trocar para Pix em `payment.switch_repayment_to_pix`, pela ação `pay_with_pix` do acompanhamento, não estica o relógio); `pix_allowed` diz se o canal aceita Pix, e decide a ação na tela e o modelo `pagamento_cartao_falhou` no WhatsApp. Decisão do dono (07/11/2026): o pedido fica aceito e em espera (o avanço barra por `PAYMENT_NOT_CAPTURED`, a cozinha não recebe nada), o cliente paga de novo, o `payment.timeout` da cobrança nova cancela no prazo e o `on_paid` retoma do aceite. Vale enquanto o `intent_ref` atual é outro que `after_intent_ref` e não há `transaction_id` |
| `hold_release_failed_at` | `string` | display | `lifecycle._alert_if_card_authorization_held` (cancelado com o cartão ainda `authorized`: a anulação no Stripe falhou) | `cancel_reasons.reason_key_of` (`card_capture_failed` vira `card_capture_failed_hold_pending`) | ISO datetime. Existe para o aviso de cancelamento não dizer que a reserva foi desfeita quando ela segue no cartão: o cliente lê que a loja vai liberar, e o Gestor recebe o alerta crítico `card_authorization_release_failed` |
| `collection` | `string` | **canonical** | POS (`shop/services/pos.py`), checkout da loja (`storefront/intents/checkout.py`, `storefront/api/views.py`), ingest do iFood (`shop/services/ifood_ingest.py`) | POS, cash service, `shop/services/payment_gate.py`, filipeta (`backstage/services/receipt_escpos.order_ticket`) | `"terminal"` (recebido no balcão) ou `"on_delivery"` (recebido na entrega). O checkout da loja carimba `on_delivery` em **dinheiro + entrega**: é o que faz o Gestor oferecer o acerto (`settle_delivery_cash`) e o que distingue, no `payment_gate`, "combinado receber na porta" de "não pagou". ⚠️ O **iFood** carimba `on_delivery` com TRÊS portas fechadas por falta de prova (`_collection_on_delivery`): é entrega, o iFood disse que a **loja** entrega (`delivered_by == "MERCHANT"` — com entregador do iFood quem recebe é o iFood) e a forma pendente tem ref na casa. Fora disso o pedido segue apenas "pagamento pendente", que é o que o Gestor já detalha em `backstage/projections/ifood.payment_summary`. No Gestor, "Entregador voltou" e "Acertar entrega" valem para esse pedido quando as linhas são dinheiro, débito ou crédito e somam o que o iFood diz que falta (`payment.registers_at_door`, #6027); fora disso o detalhe diz o motivo. O topo segue `external`. No PDV, a retirada do iFood com saldo pendente ganha o "Receber e entregar" (#2345): dinheiro ou cartão entram no livro (`cod_settled`) e o Pix fica no portal do iFood |
| `tenders` | `list[dict]` | **canonical** | POS (`shop/services/pos.py`), acerto de entrega, ingest do iFood (`shop/services/ifood_ingest.py`) | POS, leitura X/Z, reconciliação, filipeta | Linhas do pagamento: `{method, amount_q, collection, status, terminal_ref?, received_at?, reference?, intent_ref?, pix_confirmed?, pix_confirmed_by?, pix_confirmed_at?}`. **`pix_confirmed`/`pix_confirmed_by`/`pix_confirmed_at`** (P1-7, 13/10/2026): o gesto "Recebi o Pix" do Pix numa venda MISTA do PDV, que não passa pelo provedor. A tela manda só `pix_confirmed: true` (`pos_intent._tenders` aceita só na linha de Pix); quem e quando o servidor carimba em `build_session_ops` (operador da venda, hora do servidor). Sem o gesto o fechamento recusa (`pix_mixed_unconfirmed`); o intent atestado leva os mesmos dois carimbos no `gateway_data`. **No saldo da encomenda** (#2916) o mesmo gesto vale no acerto do balcão (`operator_orders.settle_delivery_cash`, "Receber e entregar"): o Pix atestado entra só ao lado de dinheiro ou cartão (Pix sozinho é o `counter_pix`, com QR); o servidor carimba `pix_confirmed_by` (quem recebeu) e `pix_confirmed_at`, grava a linha sem o `pix_confirmed` da tela, e o intent nasce `asserted_at_terminal`. `intent_ref` é o intent do Payman daquele método (um por método; venda mista tem um por linha de método). **Sem `cash_shift_id`**: turno é lançamento no livro do `cashman`. ⚠️ **É a linha, não o método do topo, que diz se há dinheiro na porta** (`operator_orders.cash_due_on_delivery_q`): no pedido do marketplace o topo é `external` — o iFood é que precifica e concilia — e a parcela em espécie só existe aqui. O iFood grava uma linha por forma pendente, sempre `{collection: "on_delivery", status: "pending"}` |
| `cash_received_q` | `int` | **canonical** | POS (`shop/services/pos.py`) | fechamento de caixa, B.I. de troco | Soma das linhas em espécie recebidas no terminal. É o que identifica venda em dinheiro num pagamento misto, em que `method` vira `"mixed"` |
| `house_account_over_limit` | `dict` | **canonical** | POS (`shop/services/pos.build_session_ops`, só quando a venda em conta passou do limite e o gerente VERIFICADO assinou) | auditoria da conta na casa | `{balance_q, limit_q, charge_q, over_q, approved_by}`: o saldo devedor antes da venda, o limite do cliente (`Customer.metadata.house_account_limit_q`), o que a venda pôs na conta, quanto passou do limite e quem autorizou (decisão do dono, 14/10/2026). Ausente = a venda coube no limite, ou o cliente não tem limite |
| `tendered_q` | `int` | measurement | POS (`shop/services/pos.py`) | B.I. de troco | Quanto o cliente entregou em espécie. **Ausente quando o operador não digitou** — ausência de medição, nunca "pagou justo" |
| `change_q` | `int` | measurement | POS (`shop/services/pos.py`) | POS (revisão), B.I. de troco | Troco devolvido, em centavos. Escrito junto com `tendered_q`. É a única fonte de troco do sistema: `HistoricalSale` (export externo) **não tem troco**, e por isso a previsão de necessidade de troco lê só pedido nativo |
| `cod_settled_at` / `cod_settled_by` | `string` | audit | `operator_orders.settle_delivery_cash` | acerto (guard de repetição), gestor | Quando e quem confirmou dinheiro/cartão/misto da entrega. Somente a parcela cash gera `cod_settled` no `cashman`; cartão e Pix atestado (#2916) permanecem no Payman. Devolução do dispositivo é independente |
| `counter_takeover` | `dict` | audit + guard | `counter_takeover.take_over_pending_digital_charge` (PDV, "Receber e entregar" da encomenda) | `operator_orders.collects_at_handoff` (passa a receber no balcão), `settle_delivery_cash` (exige a forma escolhida no balcão), guardas de aviso de cobrança (`notification.payment_notice_refusal`/`payment_link_resend_refusal` → `payment_taken_over_at_counter`), corrida tardia (`pix_confirmation._confirm_pix_on_dead_charge`, `payment_stripe._late_after_counter_takeover`) | A cobrança digital pendente (Pix da Efí, link/Checkout do Stripe) foi cancelada porque o cliente pagou no balcão: `{from_method, cancelled_intent_ref, at, actor, remote_expires_at?}`. Gravado só DEPOIS de o provedor cancelar a cobrança e o intent ficar `cancelled` no Payman (`remote_expires_at` só quando o provedor não tem verbo de cancelar e a cobrança morre no vencimento). O dinheiro/cartão do balcão entra pelo acerto canônico (`tenders`, `cod_settled` no livro), e `method` passa a ser o do balcão. Pagamento digital que chegar depois para `cancelled_intent_ref` é registrado num intent próprio (`gateway_data.booked_by = "pix_confirmation"` ou `"counter_takeover"`, `superseded_intent_ref`) e estornado no MESMO meio, com alerta `payment_after_cancel` |
| `counter_takeover_intent` | `dict` | recovery + arbitration | `counter_takeover.take_over_pending_digital_charge` | webhooks Pix/Stripe e retry da mesma tentativa | Intenção transitória e durável gravada **antes** do cancelamento remoto: `{from_method, cancelled_intent_ref, started_at, actor, attempt_id, state?, online_paid_at?}`. Se o webhook chega antes da baixa local, grava `state = online_paid` e o pagamento online vence; se chega depois, reconhece a cobrança cancelada e estorna. Na conclusão ela é promovida atomicamente a `counter_takeover`; apó crash, retry com o mesmo `attempt_id` retoma sem nova decisão implícita. |
| `counter_pix` | `dict` | **canonical** + guard | `counter_pix.start` (PDV, "Receber e entregar" da encomenda com Pix, `POST /api/v1/backstage/pos/preorders/<ref>/pix/`, #2897) | `counter_pix.governs` → `payment._adapter_config` (o Pix do balcão vence no prazo do Pix de balcão, nunca no do link da encomenda), `PaymentTimeoutHandler` (Pix do balcão vencido NÃO cancela a encomenda), `projections/preorders._hand_over` (o QR vivo volta à tela e o aviso diz "Pix gerado no balcão") | O saldo da encomenda cobrado em Pix no balcão: `{at, actor, terminal_ref, amount_q, intent_ref, adopted, from: {method, collection, tenders}}`. `intent_ref` é o Pix que esta marca governa; vale só enquanto for o `payment.intent_ref` do pedido. `adopted: true` quando o balcão aproveitou o Pix online do cliente, ainda vivo e do mesmo valor, em vez de criar outro (nunca duas cobranças). `from` guarda a forma combinada antes do Pix. Receber em dinheiro ou cartão depois disso passa pelo `counter_takeover` de sempre, que cancela este Pix antes. **Encomenda com parte paga** (#2917): `amount_q` é o SALDO, e é o valor que o `payment.initiate` cobra (`payment._charge_amount_q` → `counter_pix.charge_amount_q`); as linhas recebidas de `tenders` ficam, cada uma com o seu `intent_ref` (o intent capturado que só morava em `payment.intent_ref` vira linha `received`), e o Pix entra como a linha pendente do saldo, para o Payman seguir somando o que já entrou |
| `counter_takeover_history` | `list[dict]` | audit + guard | `counter_pix.start` (quando o balcão gera um Pix novo num pedido que já tinha `counter_takeover`) | `counter_takeover.cancelled_by_takeover` (o pagamento que cair depois numa cobrança assumida, de qualquer rodada, é estornado no mesmo meio) | Os `counter_takeover` das rodadas anteriores, na ordem em que aconteceram. O registro vivo continua em `counter_takeover` |
| `change_for_q` | `int` | **canonical** | checkout da loja (`storefront/api/views.py`, `intents/checkout.py`) PDV (`shop/services/pos.py`, soma das cédulas informadas no mesmo teclado de pagamento) e ingest do iFood (`shop/services/ifood_ingest.py`, do `cash.changeFor` da forma pendente): dinheiro **na entrega** e o cliente disse com quanto paga | `operator_orders.change_out_suggested_q` (despacho: sugestão `change_for − parcela em dinheiro`, que vira `courier_out` no livro do caixa), projection do gestor (`change_for_q`/`change_label` no card), filipeta (`Troco para` e valor a levar, somente cobrança na entrega pendente) | Com quanto o cliente vai pagar a parcela em dinheiro na porta, em centavos; inclusive em pagamento misto. Era dado morto até o WP-9 do CASHMAN-PLAN: hoje o despacho pergunta quanto o entregador leva e o acerto quanto voltou |

### returns — detalhamento

```json
[
  {
    "timestamp": "2026-04-01T14:30:00Z",
    "actor": "operador@loja.com",
    "approved_by": "gerente",
    "reason": "Cliente insatisfeito",
    "type": "partial",
    "items": [
      {"line_id": "L1", "sku": "CROIS-01", "qty": 2, "refund_q": 1500}
    ],
    "refund_total_q": 1500,
    "stock_receipt_version": 1,
    "stock_processed": true,
    "refund_processed": true
  }
]
```

Quem registra é o Gestor (`POST /api/v1/backstage/orders/<ref>/return/`, prévia em
`GET .../return/preview/`), sempre com o PIN de um Gerente escolhido da lista:
`approved_by` é o `username` verificado de quem assinou (vazio nos registros anteriores
a 17/11/2026). A quantidade de uma linha nunca passa do que ainda não voltou nas
devoluções anteriores (`handlers.returns.returned_qty_by_line`). `type` é `total` quando nada mais fica
com o cliente, somando as devoluções anteriores (10 devolvidos em 3 e depois 7: a segunda é `total` e o pedido
vira `returned`). Com alguma devolução `partial` no pedido, a pendência da nota de estorno é uma por devolução
(`return:<i>`), nunca a da venda inteira (`order`) por cima.

`stock_receipt_version=1` identifica devoluções criadas pelo protocolo com recibo local
atômico. `stock_processed` é gravado pelo ReturnHandler na mesma transação dos Moves,
sob lock do Order, para todos os itens exatos daquele índice. `refund_processed` continua
indicando conclusão do processamento automatizado; não comprova devolução de dinheiro
físico (fonte: cashman/Payman). Falha explícita de estorno não marca processamento concluído.
O estorno que não voltou mas já tem dono (`ReturnService.process_refund` devolve
`refund.success=false` com `reason` ∈ `gateway_refused`, aviso do sino e "Tentar o estorno
de novo" no Gestor; `gateway_unconfirmed`, a directive `payment.refund` retenta;
`pending_counter_refund`, gaveta ou maquininha nas listas do PDV) encerra a etapa com
`refund_processed=true`, porque repetir a devolução não devolve nada. O **evento**
`refund_processed` do pedido (linha do tempo do Gestor e da loja) é outra coisa: só nasce
com dinheiro que o Payman registrou como devolvido naquela chamada, e o `amount_q` dele é
esse valor medido (#2727).
Registro legado já `refund_processed=true` é preservado, sem novo recebimento. Registro
legado incompleto sem versão fica pendente de inventário/autorização: um Move antigo pode
já existir, e não é seguro receber outra vez. A fase returned delega estoque/estorno ao
ReturnHandler quando existe registro de devolução; não recebe todos os itens novamente.

### no_show — detalhamento

```json
{
  "at": "2026-11-18T19:05:00-03:00",
  "actor": "operador@loja.com",
  "approved_by": "gerente",
  "lines": [
    {"line_id": "L1", "sku": "CROIS-01", "name": "Croissant", "qty": "2", "destiny": "restock", "reason": "", "value_q": 1870},
    {"line_id": "L2", "sku": "CAFE-ESP", "name": "Espresso", "qty": "1", "destiny": "loss", "reason": "made_to_order", "value_q": 900}
  ],
  "paid_q": 2770,
  "refund_q": 1870,
  "retained_q": 900
}
```

Regra numa frase: **o dinheiro segue o produto**. Quem registra é o Gestor
(`POST /api/v1/backstage/orders/<ref>/no-show/`, prévia em `GET .../no-show/preview/`),
sempre com o PIN de um Gerente: `approved_by` é o `username` verificado de quem assinou.
O bloco é gravado antes da transição, junto de `cancellation_reason = "not_picked_up"` e
`cancellation_reason_key = "not_picked_up"`; o `on_cancelled` do lifecycle não muda, e os
services que ele chama leem o bloco.

| Chave | Tipo | Descrição |
|-------|------|-----------|
| `at` | `string` (ISO datetime) | Quando o gesto foi feito |
| `actor` | `string` | Quem operava a tela |
| `approved_by` | `string` | O Gerente que assinou (PIN ou crachá) |
| `lines[].destiny` | `"restock"` \| `"loss"` | `restock`: a linha volta à venda, no MESMO lote de onde saiu, e o cliente recebe `value_q`. `loss`: vira perda de estoque com motivo, e a loja retém `retained_q` dela. Decidido pelo servidor (`no_show.decide_destiny`) |
| `lines[].reason` | `string` | Por que é perda: `made_to_order` (ficha vigente "Na hora"), `no_stock` (sem reserva de estoque baixada: não há o que devolver ao balcão), `lot_expired` (o lote venceu na hora do gesto). Vazio em `restock` |
| `lines[].qty` | `string` (decimal) | A quantidade da linha |
| `lines[].line_id`, `lines[].combo` | `string`, `dict` | O combo vira uma linha por componente (#2697): `line_id` é `"<linha>:<sku>"`, o destino é o de cada componente e `value_q` é a parte do valor do combo rateada pelo preço de tabela vezes a quantidade (o resíduo no último). `combo` = `{line_id, sku, name}` do combo de onde o componente veio; ausente na linha que não é combo |
| `lines[].value_q` | `int` | O valor da linha: `unit_price_q × qty` sobre `order_composition.effective_items` (o mesmo cálculo da devolução) |
| `lines[].produced` | `bool` | A casa produz o SKU (ficha ativa). A revenda (`false`) volta inteira mesmo quando vira perda (DEV-2026-089) |
| `lines[].retained_q` | `int` | O que a loja retém da linha: `retention.percent` de `value_q`, arredondado ao centavo, SÓ em linha `loss` e `produced` (`no_show.line_retained_q`); zero no resto. O recibo do valor retido mostra a conta por linha ("40% de R$ 30,00") |
| `retention` | `dict` | A regra que valeu no gesto, copiada de `Shop.defaults["no_show"]["retention"]`: `{percent, decided_at, provisional}` (40, "2026-11-24", `true` desde a decisão do dono de 24/11/2026). Sem regra na loja (ou acima do teto dos Termos, `TERMS_RETENTION_CAP_PERCENT`), o gesto recusa e o bloco não nasce |
| `paid_q` | `int` | O que estava capturado na hora do gesto (`payment.captured_balance_q`) |
| `refund_q` | `int` | `paid_q − retained_q`: volta ao cliente pelo meio em que entrou (gateway estorna sozinho; dinheiro e maquininha ficam pendentes no PDV) |
| `retained_q` | `int` | Soma de `lines[].retained_q`, limitada a `paid_q`: fica com a loja. É a régua de `payment.retained_q`: num cancelado com este bloco, o devolvível é `capturado − retido`, e a conciliação aceita saldo capturado igual ao retido |
| `from_account_q`, `money_q`, `debt_left_q`, `kept_q` | `int` | Venda MISTA, parte na conta da casa e parte em outra forma (#3151): a DÍVIDA sai primeiro (decisão da coordenação, 21/11/2026). Do devolvível, `from_account_q` sai da conta e só `money_q` volta em dinheiro; do retido, `debt_left_q` continua na conta e `kept_q` fica com a loja (`no_show.account_split`). Ausentes fora da venda mista |
| `on_account` | `bool` | Venda SÓ na conta da casa (#2697): `paid_q` é a dívida em aberto do pedido (`payment.open_account_debt_q`), `refund_q` sai da conta (`payment.reduce_account_debt`, evento `account_debt_reduced`) e `retained_q` continua devido. A conta já acertada e a venda que mistura a conta com outra forma não passam pelo gesto |

Pedido não pago: `paid_q = refund_q = retained_q = 0`. A validade do lote é lida de
`Batch.expiry_date` (pelo `Quant.batch`); sem lote com validade, do `shelf_life_days` do
produto contado do dia do saldo; sem nenhum dos dois, a linha é `restock`. O insumo da linha
feita na hora é acertado por `made_to_order.settle_cancellation`, não por este bloco.

### Exemplo completo (Order.data)

```json
{
  "customer": {"name": "João Silva", "phone": "5543999990001"},
  "fulfillment_type": "delivery",
  "delivery_address": "Rua das Flores 123",
  "delivery_address_structured": {
    "route": "Rua das Flores",
    "street_number": "123",
    "neighborhood": "Centro",
    "city": "Londrina",
    "state_code": "PR",
    "postal_code": "86020-000",
    "formatted_address": "Rua das Flores 123, Centro, Londrina - PR",
    "latitude": -23.31,
    "longitude": -51.16,
    "is_verified": true
  },
  "delivery_date": "2026-04-02",
  "delivery_time_slot": "slot-09",
  "order_notes": "Sem cebola",
  "origin_channel": "web",
  "is_preorder": true,
  "payment": {
    "method": "pix",
    "intent_ref": "INT-abc123",
    "idempotency_key": "order-payment:WEB-010426-ABCD:pix:2500:...",
    "amount_q": 2500,
    "e2e_id": "E123456789",
    "paid_amount_q": 2500
  },
  "customer_ref": "CUST-001",
  "fulfillment_created": true,
  "session_key": "sk_abc123"
}
```

---

## orderman.SessionEvent.payload — chave transversal

O vocabulário de cada `type` pertence a quem emite (`Session.emit_event`). Uma chave vale para todos:

| Chave | Tipo | Quem escreve | Descrição |
|-------|------|-------------|-----------|
| `station_device_id` | `str` (UUID) | `Session.emit_event`, sozinho, via `shopman.utils.acting_device` | O `TrustedDevice.pk` da estação que agiu, o MESMO de `SignInEvent.data` e `cashman.Entry.payload`. O que o chamador puser nessa chave é descartado. Ausente fora de estação. Não entra no export de conta do cliente (`account_export` lê lista fechada de campos) |

---

## guestman.Customer.metadata["phone_confirmation"] — o pedido de confirmação do telefone

Decisão do dono D4 (23/11/2026, OC-08): o telefone que a equipe grava (PDV, ficha do
Gestor, pedido anotado por telefone) só resolve para a conta depois que o titular confirma
(o toque no WhatsApp, ou o código certo do SMS desde a decisão D de 24/11/2026). Quem
grava chama `shop/services/phone_confirmation.request_on_commit`; depois do commit, se o
contato continua sem prova, sai o aviso `phone_confirmation_requested` pelo WhatsApp, e o
pedido fica registrado aqui. A CONFIRMAÇÃO não mora nesta chave: é o `ContactPoint`
verificado (`is_verified`, `verification_method = channel_asserted`, gravado pelo vínculo
do ManyChat quando o próprio número escreve para a loja, ou `otp_sms`, gravado no aceite do
código certo do SMS).

| Chave | Tipo | Descrição |
|-------|------|-----------|
| `contact_id` | `str` (UUID) | O `ContactPoint.pk` do número pedido. O número em si não é copiado para cá |
| `state` | `str` | `sent` (o provedor aceitou), `awaiting_template` (o modelo `confirmar_numero` da Meta não está ligado: nada saiu, de propósito) ou `not_sent` (modelo ligado, envio falhou) |
| `requested_at` | `str` (ISO 8601) | Quando o pedido foi feito |
| `error` | `str` | Só em `not_sent`: o erro do registro de notificações, até 120 caracteres, sem contato |

Gravado por `queryset.update`, sem mexer no `updated_at`: ele é a revisão que o Gestor
confere antes de salvar a ficha. Um pedido novo substitui o anterior.

---

## craftsman.WorkOrderEvent.payload["context"] — evento FINISHED

Escrito por `shopman/backstage/services/production.py::apply_finish`.

| Chave | Tipo | Descrição |
|-------|------|-----------|
| `committed_order_refs` | `list[str]` | Pedidos que dependiam do lote no momento do fechamento |
| `production_outcome` | `dict` | Só na perda total: `{kind: "total_loss", saleable_qty: "0", loss_qty}` |
| `yield_deviation` | `dict` | Só quando o total difere do previsto: `{kind, anchor_qty, reported_qty, saleable_qty, deviation_qty, confirmed, reason, actor}`. `kind` é `yield_overshoot` (saiu mais) ou `yield_shortfall` (rendeu menos; a diferença não é perda nem estoque, beta 05/11/2026). Sempre com o motivo do operador |

---

## `fact_context`: o carimbo dos fatos (D-038)

Mesma chave, mesmo formato, em `OrderEvent.payload`, `Directive.payload`, `WorkOrderEvent.payload` e
`Move.metadata`. Escrita só por `shopman/shop/fact_context.py`, na criação da linha: o que o chamador puser nela é
descartado. A `PaymentTransaction` não tem JSON, e os mesmos campos moram em `shop.PaymentTransactionContext`.

| Chave | Tipo | Descrição |
|-------|------|-----------|
| `actor_ref` | `str` | `user:<pk>` da pessoa da equipe logada, ou `customer` para todo gesto pela API da loja, com ou sem login (sem dizer qual: o pedido já diz). Ausente em webhook e no link do entregador |
| `device_ref` | `str` (UUID) | O `TrustedDevice.pk` da estação, o mesmo valor de `station_device_id`. Ausente fora de estação |
| `correlation_id` | `str` | Um por requisição. O que a fila fizer depois herda o da `Directive` |
| `causation_ref` | `str` | `directive:<pk>`, só no que um handler da fila gravou. Aí não há pessoa nem dispositivo |

A chave inteira falta quando ninguém declarou contexto: comando, seed, rotina, e tudo o que é anterior a ela.

---

## Order.snapshot

Snapshot selado do pedido no momento da criação. **Imutável** — nunca editado após o commit.
Escrito uma única vez por `CommitService._do_commit()`.

| Chave | Tipo | Lido por | Descrição |
|-------|------|----------|-----------|
| `items` | `list[dict]` | hooks._build_directive_payload (stock.hold), customers.OrderingOrderHistoryBackend | Itens da sessão: `[{line_id, sku, name, qty, unit_price_q, line_total_q, meta}]`. Campos extras no topo da linha NÃO sobrevivem ao `Session._normalize_items` (whitelist) — flag contextual de linha vive em `meta` |
| `data` | `dict` | handlers/customer.py (fallback), hooks (stock.commit holds) | Cópia integral de `session.data` no momento do commit — inclui `legal` (versão/URL/SHA-256 dos documentos legais vigentes; ver Session.data) |
| `pricing` | `dict` | customers.OrderingOrderHistoryBackend | Pricing da sessão: `{total_q, subtotal_q, discount_q, ...}` |
| `rev` | `int` | hooks._build_directive_payload (stock.hold) | Revisão da sessão no commit |
| `seed` | `string` | seed | QA/auditoria | Marcador de origem para dados demo. Não usado em lógica de negócio |
| `seed_namespace` | `string` | seed | QA/auditoria | Grupo deterministico do seed, ex: `"security_reliability_edges"` |
| `seed_key` | `string` | seed | seed idempotente, QA/auditoria | Chave unica do cenario seed para evitar duplicacao em reruns |

### `pricing.discount` — desconto por linha, tipo e economia do grupo

O mesmo bloco vive em `Session.pricing` durante o rascunho e é selado em
`Order.snapshot["pricing"]` no commit (`shop/modifiers.py`, `DiscountModifier`).
É a transparência que a comanda, a sacola e o comprovante leem.

| Chave | Tipo | Descrição |
|-------|------|-----------|
| `total_discount_q` | `int` | Soma do desconto (centavos) de todos os registros `items`. |
| `items[]` | `list[dict]` | Um registro por desconto vencedor: `{line_id, sku, type, name, original_price_q, discount_q, qty, discount_kind?, fulfillment_types?, birthday?}`. `type` `"promotion"` | `"coupon"` | `"manual"`; `discount_kind` (equipe/parceiro/...) só quando o desconto veio do PRÓPRIO grupo do cliente (promoção `grupo-<ref>`); `fulfillment_types` presente quando a promoção é restrita a canal de entrega/retirada (ex.: `["pickup"]`); `birthday: true` quando o desconto veio de promoção ou cupom de aniversário (`birthday_only`): é por ele que o próximo pedido do dia sabe que o aniversário já foi celebrado (vale uma vez por ano, `promotions.birthday_benefit_available`). |
| `savings` | `dict` ou ausente | A economia DO GRUPO consolidada para a mensagem ao cliente: `{amount_q, group, kind, message}` (presente só quando `amount_q > 0`). `message` já vem renderizada do `PriceTier.metadata.savings_message` ou do copy `CHECKOUT_GROUP_SAVINGS`. O comprovante e o checkout leem daqui, do snapshot imutável do pedido. |

### `pricing.coupon` — o cupom da sacola e, sem desconto, o motivo

Escrito pelo `DiscountModifier` (`shop/modifiers.py`) a cada reprice quando há
`Session.data.coupon_code`; selado em `Order.snapshot["pricing"]` no commit. O lifecycle
(`_record_coupon_use`) só gasta um uso do cupom quando `discount_q > 0`: cupom que ficou na
sacola sem descontar não consome `max_uses`.

| Chave | Tipo | Descrição |
|-------|------|-----------|
| `code` | `str` | O código do cupom. |
| `discount_q` | `int` | O desconto que o cupom REALMENTE aplicou (centavos). |
| `reason` | `str` ou ausente | Só com `discount_q == 0` (beta 06/11): por que o cupom não descontou. `unavailable` (vencido, esgotado ou fora do canal) · `customer` (segmento, grupo ou aniversário) · `fulfillment` (forma de recebimento) · `minimum` (pedido mínimo) · `items` (nenhuma linha no alvo de SKU/coleção) · `already_discounted` (as linhas do alvo já têm desconto igual ou maior; o maior ganha, sem somar). A decisão é de `policies/promotion.coupon_zero_reason` (sobre `promotion_unmet_condition`). |
| `missing_q` | `int` ou ausente | Com `reason == "minimum"`: quanto falta para o pedido mínimo (centavos). |
| `fulfillment_types` | `list[str]` ou ausente | Com `reason == "fulfillment"`: onde o cupom vale (ex.: `["delivery"]`). |

A sacola do Storefront (`GET /api/v1/storefront/cart/`) entrega esses campos como
`coupon_zero_reason`, `coupon_missing_q`, `coupon_missing_display` e
`coupon_fulfillment_types` (vazios quando o cupom descontou), e o checkout escreve a frase
a partir deles (`checkoutFlow.couponZeroDescription`), ex. "Faltam R$ 11,30 para usar este
cupom.".

### Exemplo completo

```json
{
  "items": [
    {
      "line_id": "L1",
      "sku": "CROIS-01",
      "name": "Croissant Clássico",
      "qty": 2,
      "unit_price_q": 750,
      "line_total_q": 1500,
      "meta": {}
    }
  ],
  "data": {
    "customer": {"name": "João Silva", "phone": "5543999990001"},
    "fulfillment_type": "pickup",
    "origin_channel": "web",
    "checks": {"stock": {"rev": 1, "at": "...", "result": {"holds": []}}},
    "issues": []
  },
  "pricing": {
    "subtotal_q": 1500,
    "discount_q": 0,
    "total_q": 1500
  },
  "rev": 1
}
```

---

## Directive.payload

Payload da tarefa assíncrona. Schema varia por `topic`.

### Chaves comuns (presentes na maioria dos directives)

| Chave | Tipo | Presente em | Escrito por | Descrição |
|-------|------|-------------|-------------|-----------|
| `order_ref` | `string` | Todos exceto admin checks | hooks._build_directive_payload | Ref do pedido |
| `channel_ref` | `string` | stock.*, payment.capture | hooks._build_directive_payload | Ref do canal |
| `session_key` | `string` | stock.*, payment.capture, admin checks | hooks._build_directive_payload | Chave da sessão original |
| `origin_channel` | `string` | Directives gerados por hooks | hooks._build_directive_payload | Canal de origem (informativo) |
| `worker_only` | `bool` | `stock.consume_made_to_order` | `shop/directives.create_persistently_deduped` (`worker_only=True`) | Só o `directive-worker` executa: o despacho do Core no request devolve a directive à fila, sem contar tentativa (`directives.return_to_worker`). Ausente = roda logo depois do commit, onde nasceu |

### Payloads por topic

#### `stock.hold`

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `order_ref` | `string` | hooks | StockHoldHandler |
| `channel_ref` | `string` | hooks | StockHoldHandler |
| `session_key` | `string` | hooks | StockHoldHandler |
| `rev` | `int` | hooks | StockHoldHandler (stale check) |
| `items` | `list[dict]` | hooks | StockHoldHandler |

Write-back: `holds` (list de hold objects do backend)

#### `stock.commit`

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `order_ref` | `string` | hooks | StockCommitHandler |
| `channel_ref` | `string` | hooks | StockCommitHandler |
| `holds` | `list[dict]` | hooks (from snapshot checks) | StockCommitHandler |

#### `confirmation.timeout`

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `order_ref` | `string` | hooks._on_order_created | ConfirmationTimeoutHandler |
| `expires_at` | `string` | hooks._on_order_created | ConfirmationTimeoutHandler |
| `timeout_minutes` | `int` | `lifecycle._schedule_confirmation_timeout` | `order_queue._confirmation_deadlines` → `order_attention.acceptance_timer_goal`: o prazo que o timer conta (5 no pedido do dia, 60 na encomenda da loja online), gravado na hora de agendar. A meta do pedido novo no Gestor sai daqui, e o "desde" é `expires_at` menos esse prazo |
| `action` | `string` | `lifecycle._schedule_confirmation_timeout` | ConfirmationTimeoutHandler: `"confirm"` (`auto_confirm`) ou `"cancel"` (`auto_cancel`). No `cancel` o pedido ainda `new` sai por `cancellation.cancel` com `cancellation_reason="confirmation_timeout"` (chave `store_did_not_confirm`): o dinheiro volta (Pix estornado, cartão anulado no Stripe) |

#### `order.stale_new_alert`

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `order_ref` | `string` | `lifecycle._handle_confirmation` (`manual`), `lifecycle._schedule_stale_alert_before_deadline` (`auto_cancel`) | StaleNewOrderAlertHandler |
| `alert_at` | `string` (ISO) | idem | StaleNewOrderAlertHandler |
| `deadline_at` | `string` (ISO) | `lifecycle._schedule_stale_alert_before_deadline` | StaleNewOrderAlertHandler: o aviso diz até quando aceitar e que, vencido, o pedido é cancelado e o pagamento devolvido, e grava o mesmo prazo em `OperatorAlert.respond_by` (o título da janela conta até a mesma hora). Só no `auto_cancel`; o `alert_at` fica a 1/3 do prazo do pedido e anda junto quando o prazo é reagendado |

Além do `OperatorAlert` da tela, o handler cria o alerta pessoal
`order_stale_awaiting_acceptance` (categoria `order`, severidade `critical`: Web Push
com `Urgency: high`, que vibra e fica na tela até alguém tocar) para quem tem
`shop.manage_orders`. No canal `manual` com `confirmation.external_sla_minutes` (iFood),
o pedido novo já nasce com o alerta pessoal `order_new_awaiting_acceptance`, com o prazo
de `data.ifood.confirm_by` no título; o lembrete de pedido parado o substitui. Os dois
somem quando o pedido sai de `new` (`lifecycle.dispatch` → `order_acceptance_alerts.resolve`,
e a leitura do sino reconcilia). Issue #2324. Quando o iFood cancela o pedido (`CAN`), os
dois fecham com `order_cancelled` e nasce o alerta pessoal `order_cancelled_by_marketplace`
(mesma categoria e severidade), com o motivo de `data.ifood.remote_cancelled.reason` no
título; não nasce quando a própria loja pediu o cancelamento (`ifood_cancellation` pendente)
e expira pela leitura do sino depois de `CANCELLED_NOTICE_TTL` (12 h). DEV-2026-1154, #5100.

Quando o cliente pede o cancelamento na Plataforma de Negociação do iFood
(`HANDSHAKE_DISPUTE`), além do `OperatorAlert` `ifood_negotiation_open` da tela,
nasce o alerta pessoal `ifood_negotiation_open` (mesma categoria e severidade)
para quem tem `shop.manage_orders`, com o prazo de `raw.expiresAt` no título e em
`expires_at`. Ele fecha quando o operador responde, o iFood decide (HSS), o
prazo vence ou o iFood cancela o pedido (`CAN`, fato `order_cancelled`), e a
leitura do sino reconcilia. Uma negociação nova no mesmo pedido abre aviso novo.
DEV-2026-1164, #5099; DEV-2026-1171.

#### `stock.consume_made_to_order` e `stock.settle_made_to_order_cancellation`

A baixa de insumo do item feito na hora (ADR-040). A primeira nasce em
`stock.fulfill` (o mesmo ponto em que o pedido baixa o próprio SKU), só quando o
pedido tem item cuja ficha vigente é "Na hora" (`Recipe.production_mode`) ou linha com
adicional cujo `consumes` declara insumo (`items[].meta.options`); a segunda
nasce no `on_cancelled`, só quando a primeira nasceu. As duas por
`create_persistently_deduped` com `dedupe_key = order_ref` e recibo permanente
(`IdempotencyKey` nos scopes `stock:made_to_order_consumption` e
`stock:made_to_order_cancellation`): uma vez na vida do pedido.

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `order_ref` | `string` | `services/made_to_order.schedule_consumption` · `.schedule_cancellation_settlement` | `MadeToOrderConsumeHandler` · `MadeToOrderCancellationHandler` |
| `channel_ref` | `string` | idem | auditoria |

#### `preorder.activate`

Despertador da encomenda (pedido com `delivery_date` futura): o lifecycle adia
KDS e baixa e agenda esta directive com `available_at` na hora em que o card
chega à Cozinha (`lifecycle.preorder_activation_at` → `kitchen_release_at`):
**hora combinada − tempo de preparo − antecedência** (decisão do dono,
09/11/2026), nunca antes de 00:05 do dia; sem hora combinada, a abertura da
loja no dia; sem expediente declarado, 00:05. Preparo e antecedência vêm de
`Shop.defaults["preorder_kitchen"]`. A ativação cria os tickets e baixa, mas
**não** põe o pedido em preparo, em canal nenhum: ele fica Aceito até o
"Iniciar" do posto (ou do Gestor, que antes libera a encomenda com
`lifecycle.release_preorder_now`; a entrega no balcão faz o mesmo).
Dedupe: `preorder.activate:{order_ref}`.

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `order_ref` | `string` | lifecycle._schedule_preorder_activation | PreorderActivateHandler |
| `channel_ref` | `string` | lifecycle._schedule_preorder_activation | PreorderActivateHandler |
| `delivery_date` | `string` (ISO) | lifecycle._schedule_preorder_activation, `services.reschedule` (ao mover), PreorderActivateHandler (ao re-enfileirar) | auditoria |

Reagendar (`services.reschedule`) **move** a directive viva (edita `available_at` e
`delivery_date`), nunca cria uma segunda; trocar só a janela também move (a hora
depende dela), e reagendar para hoje move para a hora do dia (passada a hora,
ativa já). Se o despertador toca antes da hora, o `PreorderActivateHandler`
re-enfileira a própria directive para a hora certa.

#### `pix.generate`

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `order_ref` | `string` | hooks | PixGenerateHandler |
| `amount_q` | `int` | hooks | PixGenerateHandler |
| `pix_timeout_minutes` | `int` | `services.payment._adapter_config` (`ChannelConfig.payment.timeout_minutes`, ou o prazo do link na encomenda do PDV) | adapters de Pix (`payment_efi`, `payment_mock`): obrigatório, sem default |

Write-back: spawns `pix.timeout` e `notification.send` (reminder)

#### `pix.timeout`

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `order_ref` | `string` | PixGenerateHandler | PixTimeoutHandler |
| `intent_ref` | `string` | PixGenerateHandler | PixTimeoutHandler |
| `expires_at` | `string` | PixGenerateHandler | PixTimeoutHandler |

#### `mock_pix.confirm`

Só dev/staging: o adapter `payment_mock` agenda a confirmação do PIX que nunca
vai chegar de gateway nenhum. Nasce apenas com `mock_pix_auto_confirm=True`, e
o handler recusa (`DirectiveTerminalError`) se a chave vier diferente — a
autoconfirmação é opt-in explícito, nunca inferida.

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `order_ref` | `string` | `adapters.payment_mock` | MockPixConfirmHandler |
| `txid` | `string` | `adapters.payment_mock` | MockPixConfirmHandler → `confirm_pix` |
| `e2e_id` | `string` | `adapters.payment_mock` | MockPixConfirmHandler → `confirm_pix` |
| `amount` | `string` | `adapters.payment_mock` | MockPixConfirmHandler → `confirm_pix` |
| `mock_pix_auto_confirm` | `bool` | `adapters.payment_mock` | MockPixConfirmHandler (recusa se ≠ `True`) |

> `amount` é decimal em reais como string (`"12.50"`), não centavos — é o
> formato de fio do gateway, convertido por `_amount_to_q`. **Chamava-se
> `valor`**: o nome era da API da Efí e vazou para um payload nosso, que só o
> nosso handler lê. Renomeada junto com o resto do caminho de pagamento; o
> `valor` sobrevive apenas onde é contrato da Efí de verdade
> (`pix_item["valor"]`, `{"valor": {"original": …}}`).

#### `payment.capture`

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `order_ref` | `string` | hooks / web view | PaymentCaptureHandler |
| `intent_ref` | `string` | hooks / web view | PaymentCaptureHandler |
| `amount_q` | `int` | hooks / web view | PaymentCaptureHandler |
| `session_key` | `string` | hooks (opcional) | PaymentCaptureHandler (fallback lookup) |
| `channel_ref` | `string` | hooks (opcional) | PaymentCaptureHandler (fallback lookup) |
| `method` | `string` | web view (opcional) | PaymentCaptureHandler |

Write-back: `transaction_id` (string)

#### `payment.timeout`

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `order_ref` | `string` | hooks | PaymentTimeoutHandler |
| `intent_ref` | `string` | hooks | PaymentTimeoutHandler |
| `expires_at` | `string` | hooks | PaymentTimeoutHandler |
| `method` | `string` | hooks | PaymentTimeoutHandler (default `"card"`) |
| `reason` | `string` | `pos_sale_recovery.hold_until_charge_deadline` (no claim de cada tentativa do Pix sozinho do PDV, antes do gateway) , `payment._record_initiate_error` (pedido da Loja ou da Concierge cuja cobrança falhou) e `rearm_charge_deadlines` (varredura `sweep_pos_charge_deadlines`) | PaymentTimeoutHandler e o prazo do "Tentar novamente" no acompanhamento. Só `"charge_not_created"`: o prazo do estoque do pedido cuja cobrança não nasceu (`intent_ref` vazio, `dedupe_key = payment.timeout:<pedido>:charge_not_created`, prazo = o do QR, `pix_timeout_minutes` de `payment._adapter_config`). Com QR no pedido, o handler a descarta (vale a directive do QR); com cobrança `pending` no Payman dentro do `expires_at`, reagenda para ele; sem nenhuma das duas, cancela a venda que nada cobrou e solta o estoque |

#### `payment.card_authorization_watch`

Vigia do cartão da loja online autorizado (captura manual) e ainda sem aceite
(`services/card_authorization`, `handlers/card_authorization`). Agendada uma vez por
intent (`dedupe_key = card-authorization:<pedido>:<intent>`) quando a autorização chega
(webhook do Stripe ou a conciliação que pergunta ao gateway) com o pedido em `new`. O
prazo é o `capture_before` do Stripe quando gravado em `PaymentIntent.gateway_data`;
senão `authorized_at + 7 dias`. Paradas: 1 h depois da autorização (`stuck`, aviso
`card_authorization_expiring` warning), 24 h antes do vencimento (`last_call`, o mesmo
tipo em `error` com `respond_by` = prazo) e no vencimento (`expire`: o Stripe confirma
`canceled` ⇒ intent `cancelled`, pedido cancelado sem cobrança, cliente avisado, alerta
crítico `card_authorization_expired`; ainda `requires_capture` ⇒ pergunta de novo em 1 h).

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `order_ref` | `string` | `card_authorization.watch` | CardAuthorizationWatchHandler |
| `intent_ref` | `string` | `card_authorization.watch` | CardAuthorizationWatchHandler (outro intent no pedido ⇒ noop) |
| `expires_at` | `string` | `card_authorization.watch` / handler (reagendamento) | auditoria (o handler relê o prazo do intent a cada parada) |
| `stage` | `string` | `card_authorization.watch` / handler | CardAuthorizationWatchHandler: `stuck` → `last_call` → `expire` |

#### `payment.refund`

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `order_ref` | `string` | hooks.on_payment_confirmed | PaymentRefundHandler |
| `intent_ref` | `string` | hooks.on_payment_confirmed | PaymentRefundHandler |
| `amount_q` | `int` | hooks.on_payment_confirmed | PaymentRefundHandler |
| `reason` | `string` | hooks.on_payment_confirmed | PaymentRefundHandler |

Write-back: `refund_id` (string)

#### `production.late_check`

Heartbeat auto-reagendável de alertas de produção (WP-PE0). Payload **vazio** —
é um singleton por loja, não referencia pedido. Armado por
`ensure_late_check_scheduled()` em qualquer `production_changed` (e pelo seed);
o handler roda `check_late_started_orders()` + `check_forgotten_planned_orders()`
e reenfileira a si mesmo em `production.alerts.late_check_cadence_minutes`
(0 = desligado), zerando `attempts`. Duplicatas colapsam mantendo a mais antiga.

#### `production.short_lot`
O aviso do lote curto (#5649), de `on_production_finished` na transação do fechamento; `dedupe_key = production.short_lot:<fornada>` (ou `<sku>:<dia>`); handler idempotente; o heartbeat `production.late_check` repesca a fornada curta sem tarefa. Payload: `{work_order_ref: str, sku: str, date: "AAAA-MM-DD"}`.

#### `kds.ticket_late`

Despertador de UM ticket da Cozinha (`shop/handlers/kds_alerts.py`), criado quando o
ticket nasce, com `available_at` = criação + `KDSInstance.target_time_minutes`. Payload:
`{ticket_pk: int}`. Ao rodar, se o ticket ainda está aberto na estação, avisa quem
cadastra as estações (`backstage.change_kdsinstance`) com o alerta pessoal
`kds_ticket_late` (categoria `kitchen`, push que vibra); ticket que já saiu não avisa
ninguém. O aviso some sozinho quando o ticket sai (pronto, cancelado).

#### `card.create`

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `order_ref` | `string` | hooks | CardCreateHandler |
| `amount_q` | `int` | hooks | CardCreateHandler |

Write-back: `intent_ref` (string)

#### `notification.send` (order notification)

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `order_ref` | `string` | hooks, handlers | NotificationSendHandler |
| `template` | `string` | hooks (pipeline `topic:template`), handlers | NotificationSendHandler (default `"generic"`) |
| `origin_channel` | `string` | hooks | NotificationSendHandler (informativo) |
| `reason` | `string` | handlers (cancelamento) | NotificationSendHandler._build_context |
| `amount_q` | `int` | PixGenerateHandler (reminder) | NotificationSendHandler (informativo) |
| `copy_paste` | `string` | PixGenerateHandler (reminder) | Template (não handler) |
| `tracking` | `dict` | FulfillmentUpdateHandler | Template (não handler) |
| `context` | `dict` | CommitService (preorder reminder), `services.reschedule.schedule_preorder_reminder` (lembrete recriado com a data nova) | Template (não handler) |
| `status_note` | `string` | `services.order_edit` (aviso `order_updated`); `services.payment._notify_refund` (aviso `payment_refunded`); `services.customer_notice` ("Avisar o cliente", WP-G07: `order_delayed` com a nova previsão "hoje, às 16h30", `order_item_missing` com o que vai faltar "Focaccia (2 unidades)", `order_reschedule_needed` com a data combinada) | `notification._build_context` → `{status_note}` | A frase montada NO GESTO da edição (o que mudou, o total novo e o destino da diferença, sem ponto final): quando o aviso sai, o "antes" não está mais no pedido. No estorno: por onde o dinheiro volta e que pode demorar conforme o banco (`notification.refund_arrival_note`) |
| `refund_amount_q` | `int` | `services.payment._notify_refund` (aviso `payment_refunded`) | `notification._build_context` → `{refund_amount_display}` | O valor DESTE estorno (devolução parcial devolve só uma parte). Ausente ⇒ o total do pedido |
| `refund_method` | `string` | `services.payment._notify_refund` (aviso `payment_refunded`) | informativo | O meio do intent estornado (`pix`, `card`) |

`notification_delivery` é a evidência na própria Directive: `status` (`started`,
`unknown`, `accepted`, `skipped`, `failed`), `recorded_at` ISO, e opcionais
`backend`, `recipient_fingerprint` (SHA-256 truncado, sem contato), `message_id`
(somente ID real devolvido pelo adaptador), `reason`, `error`. Comprovante de
entrega (D3, 01/10/2026; ver [comprovante-de-entrega.md](comprovante-de-entrega.md)):
`proof` em todo `accepted` (`receipt` = o provedor devolveu identificador e há
`message_id`; `no_receipt` = só "ok", sem identificador), `critical: true` nos avisos
de `CRITICAL_NOTIFICATION_TEMPLATES` (`payment_link_sent`, `order_accepted`) e
`attempts` (lista, um item por salto da cadeia: `backend`, `outcome` =
`receipt`/`no_receipt`/`unknown`/`failed`, `recorded_at`, `recipient_fingerprint`,
`message_id?`, `error?`). Em aviso crítico, `no_receipt` e `unknown` NÃO encerram a
cadeia dentro da mesma execução: o próximo canal é tentado, e o fim sem comprovante
fica `accepted` + `no_receipt` e alerta o operador (`notification_failed`). Lido
pelo detalhe do pedido no Gestor (`backstage/projections/notification_receipts.py`
→ `notification_receipts`) e pelos avisos do link no PDV e no Gestor
(`pos_payment_delivery`, `order_queue.payment_link_notice`). `started` é
persistido antes de chamar o transporte, fora da transação. Entre execuções,
`started`/`unknown` não autorizam replay externo; um aceite posterior é monotônico.
`failed` novo contém `outcome: not_applied`; falha histórica sem essa prova não
se torna segura por idade. Worker antigo não entende o fence: rollout requer
drenagem/parada dos consumidores antigos e rollback não pode reativá-los sobre
essas Directives sem reconciliação autorizada (G03/G07).
A `dedupe_key` é `notification.send:<ref>:<template>`, e ganha `:<ocorrência>` (`notification.send(..., occurrence=)`) nos avisos que se repetem legitimamente no mesmo pedido: `order_rescheduled` (uma por troca de data), `order_updated` (uma por edição), os três do "Avisar o cliente" (`order_delayed`, `order_item_missing`, `order_reschedule_needed`: um por toque do Caixa, `services.customer_notice`) e `payment_refunded` (uma por estorno: a ocorrência é a chave de idempotência do estorno, então o retry do mesmo estorno não avisa duas vezes). O `payment_refunded` só sai do estorno feito pelo GATEWAY (Pix/cartão online); estorno sem gateway (maquininha, cobrança externa, Pix atestado no balcão) não avisa.
`skipped` com `reason: "rescheduled"` é o lembrete de véspera (`preorder_reminder`)
que um reagendamento substituiu: a directive fecha `done` sem envio e outra nasce com a
data nova (`services.reschedule`).

Templates de notificação: `"order_confirmed"`, `"order_cancelled"`, `"order_cancelled_by_customer"`,
`"order_rejected"`, `"order_processing"`, `"order_ready"`, `"order_dispatched"`, `"order_delivered"`,
`"payment_confirmed"`, `"payment_link_sent"`, `"payment.reminder"`,
`"preorder_reminder"`, `"production_cancelled"`, `"fiscal_note_ready"`, `"generic"`.

`fiscal_note_ready`: NFC-e autorizada de pedido da LOJA ONLINE (`SHOPMAN_STOREFRONT_CHANNEL_REF`), e só como REDE (decisão do dono, 25/09/2026: menos mensagens). O link vai dentro da mensagem de status que sai quando a nota já existe (`order_ready_*`, `order_dispatched`, `order_delivered`: contexto `fiscal_note_url`/`fiscal_note_suffix`, acrescentado no fim do texto do Admin que não tiver o marcador). O avulso é agendado por `handlers/fiscal.NFCeEmitHandler._after_authorized` → `services/notification.send_fiscal_note_unless_carried` só quando a última mensagem que levaria a nota já saiu sem ela ou não vai mais sair; mensagem que sai por flow do ManyChat (texto fixo) não leva o link. Na prática: retirada recebe o avulso (a nota nasce na conclusão); entrega que cobra na porta recebe a nota no "entregue" (ou no "saiu"). Controle em `Order.data.fiscal_note_message`. O contexto do avulso leva `danfe_url` e `fiscal_test_note`. Balcão e marketplace não recebem nem um nem outro.

#### `notification.send` (system notification)

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `event` | `string` | stock alerts, _stock_receivers | NotificationSendHandler |
| `context` | `dict` | stock alerts, _stock_receivers | NotificationSendHandler |

Valores de `event`: `"stock.alert.triggered"`, `"system"`, `"operator_critical"`.

O `operator_critical` é o e-mail do aviso crítico (`services/critical_alerts.enqueue`, entregue por
`critical_alerts.deliver`). Além de `event` e `context`, o payload leva:

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `recipient` | `string` | `critical_alerts.enqueue` (`SHOPMAN_ALERT_EMAIL`) | `critical_alerts.deliver` |
| `backends` | `list[string]` | `critical_alerts.enqueue` (sempre `["email"]`) | evidência |
| `alert_id` | `int` | `critical_alerts.enqueue` | `critical_alerts.deliver_now` (acha a Directive do aviso); `critical_alerts.deliver` (completa o texto pelo aviso quando o `context` não tem as chaves de hoje, ou as tem vazias) |
| `critical_delivery` | `string` | `critical_alerts.deliver` (`started`, `accepted`, `unknown`, `rejected`, `skipped`: sem aviso a que apontar na hora da entrega) | `critical_alerts.deliver` (cerca de entrega desconhecida) |
| `critical_skip_reason` | `string` | `critical_alerts.deliver`, junto com `skipped` (`alert_deleted`, `no_alert_id`) | evidência |

O `context` dele só leva vocabulário do sistema; a mensagem do aviso nunca entra (pode trazer erro de
provedor ou dado de cliente, e fica no Admin). O texto do `operator_critical` não se edita no Admin: o
`db_template` não lê o banco para os `CODE_ONLY_EVENTS`.

| Chave | Tipo | O que é |
|-------|------|---------|
| `alert_type` | `string` | código do tipo; `deliver_pending` filtra por ele, e ele não vai ao texto |
| `order_ref` | `string` | pedido (ou lote) do aviso, quando há |
| `what` | `string` | o que parou: o nome do tipo em `OperatorAlert.TYPE_CHOICES` ("Webhook falhou"); `"Alerta sem nome"` para tipo fora do catálogo |
| `since` | `string` | desde quando: o `created_at` do aviso, "07/12 às 14h32" |
| `order_line` | `string` | `"\nPedido: <ref>."` ou vazio |
| `place` | `string` | onde resolver: "Admin", o nome curto do app ("Gestor", "Produção") ou o host de fora |
| `step` | `string` | `"<rótulo>: <endereço>"`, do mesmo mapa do botão do aviso (`projections/alerts.alert_email_home`); sem endereço, a frase que manda procurar no Admin |

#### `notification.push`

Segunda perna assíncrona de uma `UserNotification`; o SSE continua sendo emitido
separadamente. A chave persistente é `push:<notification_id>:v<notification_version>`
no scope `notification:push`.

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `notification_id` | `int` | `user_notifications.push_user_notification` | `NotificationPushHandler` |
| `notification_version` | `int` | `user_notifications.push_user_notification` | evidência/dedupe; o handler relê o registro canônico |

O payload enviado ao relé contém somente o ponteiro e a apresentação mínima:
`schema_version`, `notification_id`, `category`, `severity`, `title`, `body`,
`action_url`, `tag` e `badge_count`. Categorias financeiras ou sensíveis
(`order`, `purchase`, `report`, `sign_in`) saem sem `body`; e-mail, telefone,
documento e valor são redigidos nas demais. `action_url` aponta somente para um
caminho relativo ou para a origem HTTPS canônica da surface da categoria, sempre
sem query string. TTL: 1 hora para operação, 24 horas para relatório.

#### `fiscal.emit_nfce`

No reprocessamento de uma directive falha, o payload é reconstruído dos dados
atuais de Order pelo mesmo `fiscal.build_emission_payload` da emissão inicial.
A referência e as tentativas são preservadas; pedido com chave autorizada não
é reconstruído. `OrderEvent(type="fiscal_requeued").payload.previous_error`
preserva o motivo anterior antes de limpar `Directive.last_error` para retry.


| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `order_ref` | `string` | hooks | NFCeEmitHandler |
| `items` | `list[dict]` | hooks | NFCeEmitHandler |
| `payment` | `dict` | hooks | NFCeEmitHandler |
| `customer` | `dict` | hooks (opcional) | NFCeEmitHandler |
| `additional_info` | `string` | hooks (opcional) | NFCeEmitHandler |
| `delivery` | `dict` ou `null` | fiscal.build_emission_payload | NFCeEmitHandler → adapter |
| `intermediary` | `dict` (ausente na venda direta) | fiscal.build_emission_payload | NFCeEmitHandler → adapter |
| `emitter_answer` | `string` (só na directive recusada) | NFCeEmitHandler (`_refuse`, ao encerrar a emissão como `failed`) | Gestor, linha "NFC-e não autorizada" (`backstage/projections/order_pending.fiscal_failure_reason`) | A resposta do emissor na recusa, sem o prefixo do log. Some no reprocesso, que reconstrói o payload. Transiente que esgota as tentativas e erro interno não a gravam |

Cada linha de `items` leva `gtin` (`str`): o GTIN confiável do produto
(`fiscal._trusted_gtin`, regra na linha `gtin_source` de `Product.metadata`) ou
`""`. O adapter Focus escreve o mesmo valor em `codigo_barras_comercial` (cEAN) e
`codigo_barras_tributavel` (cEANTrib); vazio vira o literal `"SEM GTIN"`.
Rejeição da SEFAZ por GTIN zera o `gtin` do item culpado (o do `[nItem:N]`, ou
todos que levavam GTIN) e o payload da directive é regravado assim antes do
reenvio com a mesma referência — ver `gtin_nf_rejected` em `Product.metadata`.

`delivery={"address": delivery_address_structured}` indica entrega a domicílio,
inclusive frete zero; `null` indica retirada. Dado insuficiente impede emitir,
sem substituir por operação presencial ou retirar o frete dos valores.

⚠️ **Uma exceção: entrega SEM documento, em todo canal** (decisão do dono,
13/10/2026, praxe do delivery; substitui a de 24/09, que valia só para canal
intermediado; confirmação do contador pendente): entrega **sem**
`fiscal.tax_id` sai com `delivery=null` — NFC-e presencial (`indPres=1`),
consumidor não identificado, sem endereço, `modalidade_frete=9`, sem
transportador (`services.fiscal.delivery_issues_as_presential`). Se a entrega
foi da casa, a taxa vai como linha `sku="__OTHER_EXPENSE__"`
(`meta.type="other_expense"`) e o adapter a declara em `valor_outras_despesas`
(vOutro, W15/I17a), para o total bater com o pagamento: no canal próprio a
linha `__DELIVERY_FEE__` do carrinho é trocada por ela; no intermediado ela
nasce do detalhamento financeiro. Se foi a plataforma, a taxa fica fora.
Documento informado e inválido não entra na exceção (recusa ruidosa). Com
documento, a nota de entrega (`indPres=4`) de sempre.

⚠️ **Fonte da verdade das regras de NFC-e: NT + XSD, nunca o MOC 7.00 em PDF.**
O PDF que o CONFAZ publica (Anexo I, nov/2020) é o último MOC consolidado e
está defasado em pelo menos três pontos que tocam este payload: traz a B25b-20
antiga (`indPres<>1 e 4`, sem o `5` que a NT 2025.002-RTC v1.51 acrescentou),
marca as regras YB só para o modelo 55 (a NT 2020.006 **v1.10** as estendeu ao
65) e dá `idCadIntTran` com tamanho `60` quando o XSD vigente exige `2-60`.
Quem programar pelo PDF erra nos três. O que está vivo é o **MOC Online** da
SEFAZ-PR e as Notas Técnicas do Portal da NF-e.

`intermediary={"cnpj", "id_cad_int_tran"}` identifica o intermediador da
transação quando a venda veio de plataforma de terceiro (Ajuste SINIEF 22/20).
A chave **não existe** na venda direta da casa, e também não existe quando o
canal é intermediado mas a configuração está incompleta — nesse caso a emissão
segue e o alerta `fiscal_intermediary_not_declared` grita. Quem declara o canal
como intermediado é `settings.SHOPMAN_FISCAL_INTERMEDIARIES`; o mesmo ajuste
corrige a BASE da nota (`payment.amount_q` sem a receita da plataforma, e sem o
frete de quem não entregou) — motor em `shopman.shop.fiscal_intermediary`.
⚠️ Nada disso altera `Order.total_q`, que continua sendo o total do pedido.

#### `fiscal.cancel_nfce`

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `order_ref` | `string` | hooks | NFCeCancelHandler |
| `reason` | `string` | `services.fiscal.cancel` (a justificativa em português, de `cancellation_justification`; o adapter a põe em 15 a 255 caracteres) | NFCeCancelHandler |

#### `fiscal.confirm_contingency`

Uma viva por pedido (`dedupe_key` = `fiscal.confirm_contingency:<order_ref>`), criada por
`services.fiscal_contingency.mark_pending`. Régua própria (`NFCeContingencyCheckHandler.retry_delays_seconds`):
1, 5 e 10 min, depois de 15 em 15 min por pouco mais de 25 h.

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `order_ref` | `string` | `fiscal_contingency.mark_pending` | NFCeContingencyCheckHandler (consulta `query_status` pela mesma referência) |

#### `return.process`

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `order_ref` | `string` | ReturnService | ReturnHandler |
| `items` | `list[dict]` | ReturnService | ReturnHandler |
| `refund_total_q` | `int` | ReturnService | ReturnHandler |
| `return_index` | `int` | ReturnService | ReturnHandler (default 0) |

#### `fulfillment.create`

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `order_ref` | `string` | hooks | FulfillmentCreateHandler |
| `channel_ref` | `string` | hooks | FulfillmentCreateHandler |

#### `order.handoff_commit`

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `order_ref` | `string` | `order_undo.request_handoff` | HandoffCommitHandler |
| `token` | `string` | `order_undo.request_handoff` | HandoffCommitHandler (só grava se bater com `Order.data.pending_handoff.token`) |

`available_at` = fim da janela de desfazer (`fulfillment.handoff_undo_seconds`).
Dedupe `order.handoff_commit:{order_ref}:{token}`.

#### `fulfillment.update`

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `order_ref` | `string` | hooks | FulfillmentUpdateHandler |
| `fulfillment_id` | `string` | hooks | FulfillmentUpdateHandler |
| `new_status` | `string` | hooks | FulfillmentUpdateHandler |
| `tracking_code` | `string` | hooks (opcional) | FulfillmentUpdateHandler |
| `carrier` | `string` | hooks (opcional) | FulfillmentUpdateHandler |

#### `courier.dispatch`

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `order_ref` | `string` | `courier.request_dispatch` | CourierDispatchHandler |
| `channel_ref` | `string` | `courier.request_dispatch` | — (auditoria) |
| `actor` | `string` | `courier.request_dispatch` (`lifecycle.on_ready` ou `operator:<nome>`) | CourierDispatchHandler (auditoria no evento) |
| `order_refs` | `list[string]` | `courier.request_group_dispatch` (só na corrida com várias paradas; `order_ref` é o primeiro) | CourierDispatchHandler (abre UMA corrida, uma parada por pedido) |
| `ride_members` | `dict[string, true]` | `courier.request_group_dispatch` | `courier.dispatch_task_filter` (acha a tarefa de qualquer pedido da corrida; chave consultável em SQLite e Postgres) |

Write-back em `Order.data["courier"]` (ver detalhamento). `dedupe_key` =
`courier.dispatch:{order_ref}:{tentativa}` (corrida com várias paradas:
`courier.dispatch:{primeiro}:{tentativa}:{demais refs com +}`).

`dispatch_attempt` (recibo da tentativa, escrito pelo handler): `state` ∈ `started`,
`checking`, `unknown`, `accepted`, `not_applied`, `inert`, `released`, `deferred`. `checking`: não se sabe se
abriu, e a mesma tarefa procura a corrida na lista da TaOn (`checks` conta as vezes; só diz que não
abriu depois de `courier.call_in_flight_seconds`). `provider_response` é a resposta que não
abriu a corrida, sem credencial e sem dado do cliente (`courier_machine.read_answer`). `started`/`checking`/`unknown`/`accepted`
sem vínculo travam outra chamada (`courier.unresolved_dispatch`). `deferred` é a espera
do limite de chamadas da TaOn (HTTP 429 com `Retry-After`): a TaOn não abriu nada, o
recibo sai de `started`, a MESMA tarefa volta à fila pelo prazo pedido (teto de 300 s; na hora, se a chamada
perdeu o prazo de sair, `courier.CALL_STARTS_WITHIN_SECONDS`) e
tenta de novo do zero, sem falha na tela; `deferrals` conta as esperas, e depois de
`courier_dispatch.MAX_RATE_LIMIT_DEFERRALS` (5) vira falha terminal com aviso. `released` é o gesto
"Chamar de novo" do Gestor (`courier.release_unresolved_dispatch`): quem conferiu na
central libera a chamada sem resposta da TaOn, com `released_from`, `released_by`,
`released_at`, e uma chamada nova é enfileirada no mesmo gesto; a tentativa liberada
nunca mais chama a TaOn. Trilha: evento `courier_dispatch_released`
`{directive_id, previous_state}`.

#### `courier.cancel`

Usa a fila Directive existente. O cancelamento é da CORRIDA, não de um pedido.
Payload: `order_ref` (o primeiro pedido da corrida), `order_refs` (todos os pedidos
que a carregam, lidos na solicitação: o `C` vale para cada um), `channel_ref`,
`actor`, `courier_ref` (corrida observada), `reason_id` (o motivo que o operador
escolheu, inteiro da lista de depois do aceite, ou null) e `intent`
(`operator` ou `order_cancelled`). Dedupe vivo: `courier.cancel:{courier_ref}`
(uma solicitação por corrida, venha de qual pedido vier). Enfileirar não confirma
cancelamento.

O `motivo_id` enviado à central não é configuração: sai da letra da corrida, lida
da central antes do POST (`courier_machine.cancel_reason_for`): 10 em D/T/P/G;
depois do aceite (A/S), o `reason_id` escolhido, ou 12 (`operator`) ou 33
(`order_cancelled`). Erro 102 da central (motivo da fase errada) relê a letra e
reenvia uma vez.

`cancel_attempt` registra `state` (`started`, `unknown`, `accepted`, `refused`,
`not_applied`), `updated_at`, no início `started_at`, e ao fim `letter` (a letra
lida), `reasons` (os motivos enviados, na ordem) ou `refusal` (o texto da recusa).
`refused` é a recusa definitiva da central: a corrida segue aberta, e o handler
abre o aviso crítico "A TaOn não cancelou a corrida B. Cancele pela central da
TaOn." e emite o SSE `cancel_failed`. `not_applied` é "nada foi enviado" (a
corrida mudou, foi coletada, ou não há adapter). A tela lê tudo por
`courier.cancel_state(order)` (`pending` · `unknown` · `failed`), a mesma fonte
no Painel do pedido (`courier.cancel_state`) e na seção Entregas
(`DeliveryRideProjection.cancel_state`).

O handler grava started antes da rede,
accepted antes da adoção local. Replay accepted só reaplica o fato à mesma corrida;
started/unknown nunca repete o POST. Worker antigo sem handler deve ficar suspenso
para esse tópico; rollback preserva tarefa/recibo e bloqueia novos cancelamentos
até um recuperador compatível. Consulta externa/homologação de unknown depende G03.

#### `courier.sync`

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `order_ref` | `string` | CourierDispatchHandler / CourierSyncHandler (reagenda) | CourierSyncHandler |

Heartbeat de polling da corrida (fallback do webhook Machine). Cada batida lê a
corrida inteira (`adapter.read_ride`: `/v1/request/{id}`, depois `/solicitacao?id=`,
depois `/solicitacaoStatus`; a via que responder é lembrada no cache) e aplica por
`courier.apply_snapshot`. Auto-reagendável a cada `Shop.defaults.delivery.courier_poll_seconds`
(default 60; `0` desliga). Morre em status terminal (F/N/C) ou com a corrida mais velha
que `courier.MAX_POLL_HOURS` (6 h). O webhook de status agenda uma batida imediata
(`delay_seconds=0`), inclusive quando o aviso é repetição. Leitura que falha grava
`courier.sync` e vira aviso. Leitura limitada pela TaOn (HTTP 429) não é falha: não
grava `courier.sync`, não conta para o aviso e a próxima batida espera o `Retry-After`
(sem tentar as outras vias de leitura enquanto isso). A leitura só conclui `C`
(cancelada) quando a letra lida é `C`: `cancellation[]`/`cancelled_at` guarda a
desistência de um entregador, e a corrida segue viva.

#### `loyalty.earn`

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `order_ref` | `string` | hooks | LoyaltyEarnHandler |

#### `loyalty.revoke`

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `order_ref` | `string` | `services/loyalty.py` (revoke, via `_on_cancelled`/`_on_returned`, e pela devolução parcial em `ReturnService.initiate_return`) | LoyaltyRevokeHandler |
| `reason` | `string` | idem | LoyaltyRevokeHandler (`cancelled` \| `returned` \| `partial_return`, só para a descrição da transação) |
| `return_index` | `int` (opcional) | `ReturnService.initiate_return` (devolução parcial) | LoyaltyRevokeHandler |

Estorna exatamente o que a transação `earn` do pedido creditou (transação
`adjust` negativa com a mesma `reference="order:{ref}"`), menos o que as
devoluções parciais já tiraram. Se o earn nunca creditou, é no-op; se o earn
ainda está na fila, re-agenda (transient) até o earn assentar.
`dedupe_key` = `loyalty.revoke:{order_ref}`. Com `return_index` (`returns[i]`): sai
`earn × refund_total_q ÷ total_q`, para baixo e até o saldo, numa `adjust`
`reference="order:{ref}:return:{i}"`; `dedupe_key` = `loyalty.revoke:{order_ref}:return:{i}`.

#### `loyalty.restore`

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `order_ref` | `string` | `services/loyalty.py` (restore, via `_on_cancelled`/`_on_returned`) | LoyaltyRestoreHandler |
| `reason` | `string` | idem | LoyaltyRestoreHandler (`cancelled` \| `returned`, só para a descrição da transação) |

Devolve exatamente o que a transação `redeem` do pedido debitou (transação
`adjust` positiva com `reference="order:{ref}:restore"` — reference própria
para não colidir com a dedupe do `loyalty.revoke`, que grava `adjust` na
reference original). Se o redeem nunca debitou, é no-op; se o redeem ainda
está na fila, re-agenda (transient) até o redeem assentar.
`dedupe_key` = `loyalty.restore:{order_ref}`.

#### `checkout.infer_defaults`

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `order_ref` | `string` | hooks | CheckoutInferDefaultsHandler |

#### `accounting.create_payable`

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `reference` | `string` | externo (opcional) | PurchaseToPayableHandler |
| `description` | `string` | externo | PurchaseToPayableHandler |
| `amount_q` | `int` | externo | PurchaseToPayableHandler |
| `due_date` | `string` | externo | PurchaseToPayableHandler |
| `category` | `string` | externo | PurchaseToPayableHandler |
| `supplier_name` | `string` | externo (opcional) | PurchaseToPayableHandler |
| `notes` | `string` | externo (opcional) | PurchaseToPayableHandler |

Write-back: `entry_id` (string)

#### `campaign.occur`

A ocasião de uma campanha agendada. A vassoura (`arm_scheduled_campaigns`, no ciclo de
manutenção) **arma** a directive com `available_at` no minuto exato; quem **dispara** é o
`process_directives --watch` (~2s). É por isso que uma relâmpago das 17h30 sai às 17h30 e
não às 17h34, sem broker nenhum e sem mexer em threshold da [ADR-003](../decisions/adr-003-directives-sem-celery.md).

Dedupe: `campaign:{campaign_id}:{YYYYMMDDTHHMM}` — a chave é da **ocasião**, não da
campanha, então a relâmpago de amanhã também sai.

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `campaign_id` | `int` | campaign_service.arm_scheduled | CampaignOccurrenceHandler |
| `occurrence_key` | `string` | campaign_service.arm_scheduled | CampaignOccurrenceHandler |

⚠️ O `occurrence_key` também vai para `Announcement.occurrence_key`, que tem UNIQUE
**parcial** (só quando não vazio). São dois pares de olhos contra a mesma falha: mensagem
em dobro chega ao cliente e não tem desfazer. Anúncio de evento fica com a chave vazia de
propósito — duas fornadas do mesmo pão são dois anúncios legítimos.

#### `announcement.notify` (onda legada, sem `outbox_ref`)

Uma onda de WhatsApp de um anúncio. Payload com `outbox_ref` segue o ledger durável;
sem ele, `AnnouncementNotifyHandler` resolve a audiência na hora e envia por pessoa.

Dedupe: `announcement:{id}:wa:{wave}`; reenvio de ocupados:
`announcement:{id}:wa:{wave}:busy:{directive_pk}`.

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `announcement_id` | `int` | campaign_service._queue_notify | AnnouncementNotifyHandler |
| `wave` | `string` | campaign_service._queue_notify | AnnouncementNotifyHandler |
| `wave_keys` | `list[string]` | campaign_service._queue_notify | audience.select_wave |
| `sku` | `string` | campaign_service._queue_notify | (evidência) |
| `waves_expected` | `int` | campaign_service._queue_notify | _record_wave |
| `only_customer_refs` | `list[string]` | handlers.campaign._requeue_busy_recipients | AnnouncementNotifyHandler |

`only_customer_refs` existe só na directive de reenvio: são os `customer_ref` que o
ManyChat devolveu como `subscriber_busy` (outra mensagem com flow assentando). A
directive nasce com `available_at` depois da janela
`SHOPMAN_MANYCHAT_FLOW_SETTLE_SECONDS` e a onda é filtrada a esses refs — nunca
telefone, e quem já recebeu não recebe de novo.

`Announcement.trigger_context["exclusive_price_tiers"]` (`list[string]`, refs de
`PriceTier`): os grupos que o anúncio HERDOU da campanha exclusiva apagada. Escrito por
`campaign_exclusivity.forget_campaign` (a API de exclusão e o `pre_delete` de `Campaign`
chamam), antes de a FK `rule` virar nula; lido por `campaign_exclusivity.for_announcement`
(contagem do envio, planejamento, ondas e aprovação). Sem a herança, a onda que ainda
faltava saía para o público das regras inteiro.

#### `ifood.merchant_sync`

Grava no iFood a grade semanal (`PUT opening-hours`) e as interrupções do calendário.
Uma viva por vez (`dedupe_key` fixo = o topic). Só existe com `IFOOD_MERCHANT_SYNC` ligado.

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `reason` | `string` | `shop/services/ifood_merchant.enqueue_sync` (`shop_saved`, `check`) | log (informativo) |

#### `incident.act`

O acionador de remédio de um alerta (`shopman/backstage/incidents/act.py`). Nasce quando
um `OperatorAlert` de tipo com remédio é criado, e também pela repescagem do
`act_on_incidents`. Planeja, aciona o gesto do domínio e se reagenda (sem gastar
tentativa) para esperar o retry do domínio ou para conferir o resultado. Uma viva por
alerta: `dedupe_key` = `incident.act:<alert_id>`.

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `alert_id` | `int` | `backstage/incidents/act.enqueue` | IncidentActHandler |
| `action_id` | `int` | IncidentActHandler (depois de acionar) | IncidentActHandler (conferência) |

#### `manychat.contact_retry`

O cliente que o ManyChat não confirmou (`Customer.metadata["manychat_resolution_pending"]`) tenta de
novo, 2 minutos depois do aviso que não achou contato. Uma na fila por cliente (`dedupe_key` =
`manychat.contact_retry:<customer_ref>`) e no máximo uma por dia, contado pela hora em que ela roda
(`started_at`, no fuso da loja). Só o anúncio de campanha não agenda. Regra em `shopman/shop/services/manychat_retry.py`.

| Chave | Tipo | Descrição |
|-------|------|-----------|
| `customer_ref` | `str` | A ref do cliente. O telefone não é copiado para cá |

#### `flow_watch.maintenance_worker`

Vigia perpétuo do `maintenance_worker` (DEV-2026-265, `shop/handlers/flow_watch.py`). Payload
**vazio**: uma viva por loja. Armado por `flow_watch.ensure_maintenance_watch()` no comando
`check_stopped_flows` (ciclo do `maintenance_worker`), com `available_at` = agora + 5 min. Roda
no `process_directives`: confere o batimento do `maintenance_worker` contra
`Shop.defaults["flow_watch"]["maintenance_worker_minutes"]` e, sempre, volta à fila
(`status = queued`, `attempts = 0`, `available_at` = agora + 5 min). Duplicata (outra viva com
`pk` menor) conclui sem conferir.

#### `ifood.merchant_interruption`

Cria ou retira no iFood a pausa pedida pelo gestor. O estado a aplicar é o da linha
`IFoodInterruption` no momento do handler (travada), não o do payload.

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `interruption_pk` | `int` | `shop/services/ifood_merchant._enqueue_interruption` | `IFoodMerchantInterruptionHandler` |
| `state` | `string` | idem (estado no momento do pedido; compõe o `dedupe_key`) | informativo |

#### `intent_pilot.measure`

"Medir agora" do Admin (Placar das intenções): mede o placar fora do relógio semanal
(`maybe_measure(force=True)`) no worker, nunca na requisição. Uma viva por vez
(`dedupe_key` fixo = o topic); nasce com `available_at` 2 s à frente para o dispatcher
por signal não rodá-la inline. Falha é terminal (sem retry: repetir pagaria as chamadas
de novo).

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `requested_by` | `string` | `storefront/concierge/intent_pilot.enqueue_measurement` (username de quem clicou) | `IntentPilotMeasureHandler` (log) |

#### `continuum.catalog_structure.refresh`

Reconstrução da cabeça do snapshot público do cardápio (Continuum 0.2). A escrita no
catálogo marca a cabeça como suja e enfileira esta directive no `on_commit`
(`storefront/continuum.mark_catalog_structure_dirty`); o GET do snapshot e o shadow do
menu só leem. Uma viva por canal (`dedupe_key` = `continuum.catalog_structure.refresh:<canal>`),
nascendo 1 s à frente para a rajada de escritas cair no dedupe e a reconstrução rodar no
worker, não inline. Com o Continuum desligado (`catalog_snapshot_enabled` e
`catalog_shadow_enabled` falsos), não nasce. A rede é o `refresh_catalog_structure` do
`maintenance_worker`.

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `channel_ref` | `string` | `storefront/continuum.request_refresh` | `CatalogStructureRefreshHandler` |

---

## Channel.config

Configuração do canal. Schema formal via `ChannelConfig` dataclass em `shopman/shop/config.py`.

### Cascata de configuração

```
ChannelConfig.defaults() ← Shop.defaults ← Channel.config
```

O método `ChannelConfig.for_channel(channel_or_ref)` faz o merge profundo (deep_merge).
Chave ausente no override = herda. Chave presente (mesmo None) = sobreescreve.

### 0. Chaves de topo (fora dos aspectos)

| Campo | Tipo | Default | Descrição |
|-------|------|---------|-----------|
| `order_ref_prefix` | `string` | — (ausente = ref do canal em maiúsculas) | Prefixo do ref de pedido gerado no commit (ex.: `"NB"` → `NB-260901-M63`). Escreve: seed/Admin. Lê: `CommitService._do_commit` via config resolvida. Decisão do dono 01/09: pedido da loja online carrega a marca, não o meio. |
| `ifood_catalog.category_map` | `{collection_ref: category_uuid}` | `{}` | Categoria do iFood em que cada coleção da casa aparece. A categoria nasce de uma coleção ("Criar no iFood com este nome", DEV-2026-044) ou é escolhida entre as que já existem. Escreve: `ifood_catalog_categories.set_collection_category` (Gestor, Canais > iFood > Catálogo). Lê: `catalog_projection_ifood._resolve_category_id`. |
| `ifood_catalog.default_category_ref` | `string` | — | Categoria de quem não tem coleção mapeada. Lê: o mesmo resolvedor. |

### 1. Confirmation — como o pedido é aceito?

| Campo | Tipo | Default | Descrição |
|-------|------|---------|-----------|
| `mode` | `string` | `"immediate"` | `"immediate"` (auto-confirma), `"auto_confirm"` (auto-confirma após timeout), `"auto_cancel"` (cancela após timeout), `"manual"` (aguarda) |
| `timeout_minutes` | `int` | `5` | Timeout para modes auto_confirm/auto_cancel, em minutos de loja aberta (começa na abertura quando a loja está fechada; o que não cabe até o fechamento continua na abertura seguinte: `business_calendar.next_operational_deadline`). Loja online: 5 (emenda de 09/11/2026 à ADR-036) |
| `preorder_timeout_minutes` | `int \| null` | `null` | Prazo LONGO de aceite (encomenda com data combinada posterior a hoje, e pedido que chega com a casa fechada) nos modes auto_confirm/auto_cancel; sem chave, vale o `timeout_minutes`. Recusado em outro modo e quando não é inteiro > 0. Loja online: 60. Lido por `lifecycle.acceptance_timeout_minutes` (prazo e meta do pedido novo no Gestor) |
| `stale_new_alert_minutes` | `int` | `0` | Opt-in para `mode="manual"`: após X minutos em NEW sem decisão, dispara `OperatorAlert("stale_new_order")`. Recusado no `auto_cancel`: lá o aviso sai a 1/3 do prazo de aceite do próprio pedido (`lifecycle.STALE_ALERT_FRACTION_OF_DEADLINE`) e diz até quando. No iFood tem de ser MENOR que `external_sla_minutes`, senão o alerta toca com o pedido já cancelado (estava 20 contra 8 até 19/09/2026) |
| `external_sla_minutes` | `int` | `0` | Prazo que o MARKETPLACE impõe para confirmar, contado do `createdAt` dele. Vencido, quem cancela é o marketplace. Gravado no pedido como `ifood.confirm_by` e contado no card. `0` = sem SLA externo (todo canal da casa). iFood: 8 (documentado; medido a 8min10s em 19/09/2026) |
| `concierge_verify_nudge_minutes` | `int` | `10` | "Vou verificar" da Concierge (WP-05; dono, 16/11/2026: "Sim. Configurável via admin."): o PRIMEIRO prazo, em minutos de loja aberta (`business_calendar.next_operational_deadline`), que a Concierge promete ao cliente ("te respondo por aqui em até 10 minutos"; com a casa fechada, "até amanhã às 7h10") e no qual o cartão `concierge_verify` sobe a urgente e o cliente recebe um aviso (WP-06). Inteiro > 0 e menor que o segundo. Vale o do canal da Concierge (`whatsapp`) ou o de `Shop.defaults` |
| `concierge_verify_handoff_minutes` | `int` | `30` | O SEGUNDO prazo do "vou verificar", em minutos de loja aberta: sem resposta da equipe até ele, a conversa vai para a equipe (WP-06). É também o teto da promessa: se ele passa da janela de 24 horas do WhatsApp, nada é prometido. Inteiro > 0 e maior que o primeiro |
| `concierge_handoff_escalate_minutes` | `int` | `10` | Conversa da Concierge com a equipe (handoff; dono, 24/11/2026: "X 10 min · Y 2 h (no horário da loja)", #3583): o cliente escreveu e, em tantos minutos de loja aberta (`business_calendar.next_operational_deadline`), ninguém da equipe reconheceu nem resolveu o cartão `concierge_handoff`. O aviso vai também ao bolso do dono: alerta pessoal `concierge_handoff_waiting` (Web Push crítico) para cada superusuário ativo, um por espera. Conta da primeira mensagem do cliente depois da última atividade da equipe. Inteiro > 0 e menor que o seguinte. Lido por `concierge.handoff_deadlines.sweep` (`maintenance_worker`) |
| `concierge_handoff_return_minutes` | `int` | `120` | O prazo máximo do handoff sem atividade da equipe, em minutos de loja aberta, contado do maior entre `Conversation.handoff_at` e o último Visto ou resolução do cartão `concierge_handoff`: vencido, a conversa volta sozinha à Concierge pelo mesmo `service.return_to_concierge` do Admin (zera `concierge_handoff` no ManyChat e só grava com o aceite), com a nota `returned_from_team` dizendo o porquê. O que o cliente escreveu antes da volta não é reexecutado. Inteiro > 0 e maior que o anterior |

Lido por: `hooks._on_order_created`, `ConfirmationTimeoutHandler`, `confirmation.py` helpers, `CheckoutView`, `TrackingView`.

### 2. Payment — como o cliente paga?

| Campo | Tipo | Default | Descrição |
|-------|------|---------|-----------|
| `method` | `string \| list[str]` | `"counter"` | `"counter"`, `"pix"`, `"card"`, `"external"`, ou lista |
| `timeout_minutes` | `int` | `10` | Prazo do Pix: vira `pix_timeout_minutes` do adapter (validade do QR na Efí) e o pedido não pago cancela no vencimento. Só vale para Pix; o seed põe 10 nos canais `web` e `whatsapp`. Exceção: o Pix de pedido do PDV que o cliente não leva agora (encomenda, entrega, data futura; `order_helpers.is_counter_takeaway` falso) vence no prazo do link, o de `link_timeout_minutes` abaixo (P2-26). Deve ser > 0 quando há Pix |
| `link_timeout_minutes` | `int` | `120` | Janela do **link de pagamento** (pedido remoto do PDV), contada da venda. É o teto: o link vence em `min(agora + janela, corte do atendimento)` — início da janela combinada ou fechamento da loja no dia do compromisso (`shop/services/payment_deadline`) — preso à régua do Stripe (30 min–24 h). Deve ser > 0 |

Property: `available_methods` → sempre retorna lista.

Lido por: `hooks._build_directive_payload`, `hooks._maybe_schedule_card_timeout`, `confirmation.py` helpers, `CheckoutView._get_payment_methods`.

### 3. Stock — comportamento de reserva de estoque

| Campo | Tipo | Default | Descrição |
|-------|------|---------|-----------|
| `hold_ttl_minutes` | `int \| None` | `None` | TTL das reservas. None = sem expiração |
| `safety_margin` | `int` | `0` | Margem de segurança: unidades de cada SKU que o canal não mostra nem reserva na sacola (o hold de commit ignora). Canais remotos (`web`, `whatsapp`, `ifood`) declaram **2** no seed e pela migração `shop.0064` (decisão do dono, 22/09/2026); o PDV declara 0 |
| `planned_hold_ttl_hours` | `int` | `48` | TTL para holds planejados (fermata) |
| `allowed_positions` | `list[str] \| None` | `None` | Posições de estoque aceitas. None = todas vendáveis |
| `allow_untracked` | `bool` | `true` | SKU fora do CATÁLOGO pode entrar em pedido sem reserva (seam de integração/smoke). Canais de CLIENTE declaram `false` — typo de SKU falha limpo no gate de commit (`ValidationError(unknown_sku)`, sem pedido, sem hold). Produto que existe no catálogo mas não é rastreado pelo Stockman segue passando |
| `default_lead_time_hours` | `int` | `0` | Antecedência mínima (horas) para registrar DEMANDA (encomenda sem fornada planejada) quando o produto não declara `Product.metadata.lead_time_hours`. `0` = sem exigência. Lido por `shop/services/lead_time.py` |
| `expiry_margin_days` | `int` | `0` | Margem de validade do canal: não oferece saldo a menos de N dias do vencimento. Vale para o lote datado (`Batch.expiry_date`) e para o saldo sem lote, pela validade implícita (dia de produção + `shelf_life_days`). `0` = só o vencido fica de fora. ⚠️ Esta é a margem da venda de HOJE. Para data FUTURA a margem efetiva ganha um dia em todo canal (`policies/promise_expiry_margin.expiry_margin_for_target`, regra do dono de 18/11/2026, #2693): o que estará no último dia de validade na data não lastreia a promessa para ela, e a fornada planejada para a própria data sempre conta, como conta o lote que declara essa data de produção, mesmo fechado na véspera. Não é campo novo nem configuração: a regra é do alvo, não do canal |

Lido por: `StockHoldHandler`, `confirmation.py` helpers, `apps._validate_hold_ttl`.

### Fulfillment — preparo, saída e as metas do Gestor

Campos completos no docstring de `ChannelConfig.Fulfillment` (`timing`, `auto_sync`,
`prep_start`, `auto_ready`, `ready_undo_seconds`, `handoff_undo_seconds`, `courier`,
`equipment`, `courier_ticket`). A chave das metas:

| Campo | Tipo | Default | Descrição |
|-------|------|---------|-----------|
| `stage_goal_minutes` | `dict[str, int]` | `{"start": 5, "station": 15, "handoff": 10, "dispatch": 30, "courier_back": 45, "settle": 15}` | Meta de tempo de cada etapa do pedido no Gestor (o "meta N" do cartão e a Fila "Precisa de você"), em minutos inteiros > 0. `start` conta do aceite; `station` (estação terminar, inclusive o "Marcar pronto" à mão) do início do preparo; `handoff` do pronto (balcão); `dispatch` da CHEGADA do pedido; `courier_back` da saída; `settle` da entrega. O canal declara só as que mudam (`{"dispatch": 40}`): a cascata é por chave (`deep_merge`), e `Shop.defaults` também pode. Etapa desconhecida ou valor não inteiro recusa no `validate()`. O pedido novo não usa esta chave: o prazo dele é o de `confirmation` (`timeout_minutes`/`external_sla_minutes`), com 5 min sem prazo do canal. Padrões decididos pelo dono em 04/10/2026 (`shop/config.STAGE_GOAL_DEFAULTS`) |

Lido por: `backstage/projections/order_attention.stage_goal` (via `card_attention`, na projeção do quadro).

### 4. Pipeline — o que acontece em cada fase?

| Campo | Tipo | Default | Descrição |
|-------|------|---------|-----------|
| `on_commit` | `list[str]` | `[]` | Directives ao criar pedido |
| `on_confirmed` | `list[str]` | `[]` | Directives ao confirmar |
| `on_processing` | `list[str]` | `[]` | Directives ao iniciar preparo |
| `on_ready` | `list[str]` | `[]` | Directives ao ficar pronto |
| `on_dispatched` | `list[str]` | `[]` | Directives ao despachar |
| `on_delivered` | `list[str]` | `[]` | Directives ao entregar |
| `on_completed` | `list[str]` | `[]` | Directives ao completar |
| `on_cancelled` | `list[str]` | `[]` | Directives ao cancelar |
| `on_returned` | `list[str]` | `[]` | Directives ao devolver |
| `on_payment_confirmed` | `list[str]` | `[]` | Directives ao confirmar pagamento |

Notação: `"topic:template"` para notificações com template (ex: `"notification.send:order_confirmed"`).

Lido por: `hooks.on_order_lifecycle`, `hooks._on_order_created`, `hooks.on_payment_confirmed`.

### 5. Notifications — por onde avisamos?

| Campo | Tipo | Default | Descrição |
|-------|------|---------|-----------|
| `backend` | `string` | `"manychat"` | Backend primário: `"manychat"`, `"email"`, `"console"`, `"sms"`, `"webhook"`, `"whatsapp"`, `"none"` |
| `fallback_chain` | `list[str]` | `["sms", "email"]` | Cadeia de fallback se primário falhar |
| `routing` | `dict \| None` | `None` | Roteamento por tipo de notificação (reservado) |

Lido por: `NotificationHandler._resolve_backend_chain`, `setup._check_registered_backends`.

### 6. Rules — quais validators/modifiers ativar?

| Campo | Tipo | Default | Descrição |
|-------|------|---------|-----------|
| `validators` | `list[str]` | `[]` | Validators ativos: `"business_hours"`, `"min_order"` |
| `modifiers` | `list[str]` | `[]` | Modifiers ativos: `"shop.discount"`, `"shop.employee_discount"`, `"shop.happy_hour"` |
| `checks` | `list[str]` | `[]` | Checks obrigatórios: `"stock"` |

Lido por: `setup.py` (registro), validators, modifiers.

### 7. Lifecycle — como o pedido transita entre status?

| Campo | Tipo | Default | Descrição |
|-------|------|---------|-----------|
| `transitions` | `dict \| None` | `None` | Transições permitidas: `{status: [status, ...]}` |
| `terminal_statuses` | `list[str] \| None` | `None` | Status terminais (não transitam mais) |
| `auto_transitions` | `dict \| None` | `None` | Transições automáticas: `{"on_payment_confirm": "processing"}` |
| `auto_sync_fulfillment` | `bool` | `False` | Sync automático fulfillment → order status |

Lido por: `hooks.on_payment_confirmed`, `FulfillmentUpdateHandler`.

### Pricing — preço do canal, vitrine espelhada e desconto da Concierge

| Campo | Tipo | Default | Descrição |
|-------|------|---------|-----------|
| `policy` | `string` | `"internal"` | `"internal"` (preço do backend) ou `"external"` (marketplace) |
| `concierge_discount_max_percent` | `number` | `2.5` | Teto do desconto que a Concierge concede sozinha quando o cliente pede, em % do subtotal da sacola (aceita decimal); `0` desliga; entre 0 e 100. Configure no `Channel.config` do canal da Concierge (`whatsapp`) ou em `Shop.defaults`. O valor é calculado pelo sistema (arredondamento do total dentro do teto) e entra como cupom de uso único `CONCIERGE-…` pelas portas do cupom do site (canal, pedido mínimo, maior desconto ganha); no commit, o evento `concierge_discount` (ator `concierge`, `payload = {note, coupon_code, discount_q}`) vai para o histórico do pedido. Dono, 03/10/2026 |
| `listing_from` | `string` | `""` | Ref do canal cuja **vitrine** este canal espelha: mesmos itens, faixas, preço e flags, sempre (`shop/services/listing_mirror.py`; receivers em `shop/handlers/listing_mirror.py`). Vazio = vitrine própria. Lido cru do `Channel.config` do canal, nunca da cascata do `Shop.defaults`. No Catálogo, a vitrine espelhada não tem edição própria (a mudança é feita na fonte) e fica fora de "todos os canais". Só a vitrine espelha: regra por canal (Xepa só no balcão, promoção com canais) segue escopada pelo canal do pedido. O WhatsApp aponta para a loja online (`"web"`), P1-14, 14/10/2026 |

Lido por: `storefront/concierge/discount.py`.

### 8. Display — como um canal `display` exibe

Só faz sentido em canal com `commerce_policy=display` (menuboard/feed — ADR-018).

| Campo | Tipo | Default | Descrição |
|-------|------|---------|-----------|
| `format` | `string` | `""` | Dialeto de XML: `""` (menuboard, rota própria), `"google_merchant"`, `"meta_catalog"` |
| `collections` | `list[str]` | `[]` | Refs de Collection que compõem a curadoria (ordem de exibição = `Collection.sort_order`) |
| `prices_from` | `string` | `""` | Ref do canal transacional cujo preço é anunciado. Vazio = `Product.base_price_q` (check W008 avisa) |
| `paused_skus` | `list[str]` | `[]` | Pausa por SKU: segue à mostra neste canal, como indisponível (feed: `out_of_stock`; menuboard: item apagado) |
| `hidden_skus` | `list[str]` | `[]` | Ocultação por SKU: some deste canal sem sair da coleção (feed Google: `excluded_destination` em todos os destinos; feed Meta: `status=archived`; menuboard: fora do quadro). Vence a pausa |
| `pause_audit` | `dict[str, str]` | `{}` | Quem pausou cada SKU e quando (`"Pausado por <quem> em <data>"`), escrito pela pausa em lote do Catálogo (`backstage/services/catalog.py`) e lido pela matriz do Catálogo |
| `rotate_seconds` | `int` | `0` | Menuboard: segundos entre a troca de páginas. `0` = sem rotação; quando > 0, mínimo 5 |
| `items_per_page` | `int` | `0` | Menuboard: teto de itens por página. `0` = tudo numa página. Anda junto com `rotate_seconds`: ambos > 0 ou ambos 0 |

Lido por: `projections/menuboard.py` (`build_menuboard`), `services/display_prices.py`,
`services/display_catalog.py` (a decisão de cada item que o feed e os envios ao Google e
à Meta traduzem), `backstage/projections/feeds.py`, `backstage/services/feeds.py`.

> **Estado operacional, não configuração.** `display.paused_skus`, `display.hidden_skus`, `display.pause_audit` e `activation`
> (abaixo) são do operador: o descritor de Instância não os declara, o
> `instance_descriptor apply` não os toca e o `dump` não os exporta
> (`OPERATIONAL_STATE` em `config/instance_descriptors.py`). O dump é allowlist:
> chave de `Channel.config` fora do `ChannelConfig` (e fora desta lista de
> estado operacional) recusa o dump.

### Chaves fora do ChannelConfig schema

Estas chaves são lidas diretamente de `channel.config` como dict bruto, sem passar pelo `ChannelConfig`:

| Chave | Lido por | Descrição |
|-------|----------|-----------|
| `cutoff_hour` | CheckoutView._get_cutoff_info | Hora de corte para pedidos do dia (default 18) |
| `activation` | `shop/services/channel_switch.py` (escrito pelo toggle "Ativo" da aba Canais e por `apply_due`) | A janela do último gesto no toggle de ligar/desligar: `{is_active, before, starts_at, ends_at (null = sem prazo), at, by, approved_by, reason, auto?}`. `is_active` é o estado pedido durante a janela; `before`, o estado para onde o canal volta no fim. Início futuro = agendamento. O estado que vale agora é `channel_switch.effective_active(channel)` (relógio), e `Channel.is_active` é o carimbo que o `maintenance_worker` acerta. O histórico de gestos fica no `LogEntry` do Admin (`action: "channel.switch"`). |

### Presets

| Preset | Confirmation | Payment | Stock TTL | Notifications | Validators |
|--------|-------------|---------|-----------|---------------|------------|
| `pos()` | immediate | counter | 5 min | console | business_hours |
| `remote()` | manual (alerta 10 min) | [pix, card]/Pix 10min | 30 min | manychat | business_hours, min_order |
| `whatsapp()` | manual (alerta 10 min) | [pix, card]/Pix 10min | 30 min | whatsapp | business_hours, min_order |
| `marketplace()` | auto_cancel/5min | external | None | none | (vazio) |

---

## shop.ChannelAddonGroup / shop.ChannelAddon (complementos do iFood)

Não é JSONField: são modelos do `shop` (migração `shop.0122`), porque o Offerman só tem
produto vendável e o Core não ganha campo (DEV-2026-044). O complemento é do **item no
canal**: chaveado por `(channel, sku)`, com o SKU do listing do canal iFood (o serviço
recusa SKU fora do listing). Não copia nome, preço nem foto do produto.

| Modelo | Campos | Notas |
|---|---|---|
| `ChannelAddonGroup` | `channel`, `sku`, `ref`, `name`, `min_choices`, `max_choices`, `index`, `is_active` | Vai como `optionGroups[]` e `products[0].optionGroups[]` (min/max) no `PUT /items`. Grupo sem opção não vai. |
| `ChannelAddon` | `group`, `ref`, `name`, `price_q`, `image_url`, `index`, `is_active` | Vai como `options[]` e um `products[]` próprio (nome e foto). Preço por `PATCH /options/price`; pausa por `PATCH /options/status`. |

Identidade remota: `catalog_projection_ifood.addon_identity(merchant, sku, group_ref[, addon_ref])`,
uuid5 com bits de versão 4 (o iFood recusa outra versão em `optionIds`). `externalCode`:
`<sku>-<grupo>` e `<sku>-<grupo>-<opção>`. Escreve: `shop/services/channel_addons.py`
(tudo ou nada: só grava quando a leitura do item no iFood confirma).

## Shop.defaults

Configurações padrão da loja — camada intermediária na cascata de configuração de canais.

```
ChannelConfig.defaults() ← Shop.defaults ← Channel.config
```

O schema é idêntico ao `ChannelConfig` (ver seção `Channel.config` acima). Chaves ausentes
em `Shop.defaults` herdam os defaults de código do `ChannelConfig`. Canais que não sobrescrevem
uma chave específica herdam a da loja.

**Campo**: `Shop.defaults` (JSONField, `shopman/shop/models/shop.py`).
**Mergeado por**: `ChannelConfig.for_channel()` via `deep_merge`.

### Exemplo

```json
{
  "confirmation": {"mode": "auto_confirm", "timeout_minutes": 10},
  "stock": {"hold_ttl_minutes": 30, "safety_margin": 2},
  "notifications": {"backend": "manychat", "fallback_chain": ["sms"]},
  "rules": {"minimum_order_q": 0, "delivery_minimum_q": 2500, "free_delivery_above_q": 0}
}
```

### Endereço no Storefront — `Shop.defaults["storefront"]`

Configuração operacional editável no ShopAdmin. Ausência preserva o fluxo anterior.

| Chave | Tipo/default | Lido por | Descrição |
|---|---|---|---|
| `storefront.address_map_confirmation_enabled` | `bool`, `false` | `storefront.presentation.home`, `AddressPicker` | Kill switch da confirmação visual no mapa. |
| `storefront.hide_unavailable_by_default` | `bool`, `false` | `storefront.presentation.home` → `public_config`, `useAvailableOnly` | Padrão da casa para a chave "Mostrar só disponíveis" do cardápio e das coleções (Admin › Loja › Cardápio). Só exibição: o item indisponível segue no catálogo e na PDP. A escolha do cliente, guardada no navegador, vence o padrão. |
| `storefront.address_location_divergence.mode` | `"off" \| "measure" \| "visible"`, `off` | `address_location_config`, `AddressPicker` | `measure` classifica somente após opt-in e emite agregado; `visible` também mostra o aviso. Ambos projetam `off` se o mapa estiver desligado. |
| `storefront.address_location_divergence.threshold_m` | `int`, 500 | política TypeScript | Limite inferior conservador a partir do qual há divergência; bounds 100–10.000. |
| `storefront.address_location_divergence.max_accuracy_m` | `int`, 250 | política TypeScript | Accuracy máxima do fix; bounds 20–2.000. Acima disso o resultado é inconclusivo. |
| `storefront.address_location_divergence.maximum_age_ms` | `int`, 30.000 | Geolocation/política TypeScript | Idade máxima do fix transitório; bounds 0–300.000. |
| `storefront.address_location_divergence.policy_version` | `str`, `"v1"` | projeção/telemetria | Versão agregável da política; Admin grava a versão do código. |

Config ausente, incompleta, fora dos bounds ou com versão inválida projeta o objeto inteiro
como `off`. O fix GPS, accuracy, distância, resultado e decisão do aviso não são gravados
neste JSONField.

### Políticas de pedido/entrega — `Shop.defaults["rules"]`

Valores em centavos (`_q`). **Semântica única: `0`/ausente = regra desligada** (sem
fallback mágico). Fonte única consumida pelo aviso ao vivo (projections) e pelo
gate de commit. Editáveis tipados em Reais no ShopAdmin (`shop/admin/shop.py`).

| Chave | Aplica a | Lido por | Descrição |
|-------|----------|----------|-----------|
| `rules.minimum_order_q` | todo pedido | `build_minimum_order_progress`, `can_checkout` | Mínimo geral para finalizar. Barra de progresso + bloqueio do checkout |
| `rules.delivery_minimum_q` | só entrega | `build_delivery_minimum_progress`, `DeliveryZoneRule` (commit), POS | Mínimo só para entrega (retirada nunca tem). Aviso no passo de entrega + bloqueio do commit |
| `rules.free_delivery_above_q` | só entrega | `build_free_delivery_progress`, `DeliveryFeeModifier` | Taxa de entrega zera no/above deste valor. Reusa a barra como upsell ("faltam X para frete grátis") |

> Convivem no mesmo sub-dict `rules` que o tri-state `validators`/`modifiers`/
> `checks` do `ChannelConfig`. A seção `rules` as reconhece pelo nome
> (`SHOP_RULE_POLICY_KEYS` em `shop/config.py`, junto com `default_delivery_fee_q`)
> e não as carrega; elas são lidas direto de `shop.defaults["rules"]` por
> `shop_rule_q()`. Qualquer outra chave desconhecida num aspecto do `ChannelConfig`
> é RECUSADA com o nome dela (`ValueError` no `from_dict`, `ValidationError` no Admin).

A taxa de entrega por região segue nas **Zonas de Entrega** (`DeliveryZone`, inline
no admin). O frete grátis global é avaliado por cima da taxa da zona.

### Reposição de Compras — `Shop.defaults["purchase"]`

Política do cálculo de reposição do app Compras, fora do schema do `ChannelConfig`
(o `from_dict` lê só os aspectos declarados). Source-of-truth tipado em `shopman/shop/purchase_policy.py`
(`PurchasePolicy`, dataclass-driven), editável no ShopAdmin (página "Compras");
lida por `_purchase_policy()` em `shopman/backstage/projections/purchase.py`;
chave ausente = default. O prazo de entrega por insumo
NÃO é chave de política: é computado da mediana do histórico real (Directive
`purchase_request` → primeiro move `buy` do SKU), com fallback no
`lead_time_days` do fornecedor preferencial e piso em `min_lead_time_days`.

| Chave | Tipo | Descrição |
|-------|------|-----------|
| `purchase.consumption_window_days` | `int` | Janela do consumo médio diário lido do ledger do Stockman. Default `14` |
| `purchase.review_period_days` | `int` | Cadência de revisão de compras (dias entre pedidos). Entra no limiar de reposição e no alvo de quantidade. Default `3` |
| `purchase.safety_days` | `int` | Margem de segurança em dias de consumo. Default `2` |
| `purchase.min_lead_time_days` | `int` | Piso do prazo de entrega quando não há histórico nem cadastro. Default `1` |
| `purchase.lead_time_history_days` | `int` | Janela do histórico pedido→entrega usada na mediana. Default `120` |
| `purchase.lead_time_max_days` | `int` | Amostras acima disso são descartadas como ruído. Default `45` |
| `purchase.resale_markup_pct` | `int` (%) | Markup padrão da revenda, sobre o CUSTO: preço sugerido = custo × (1 + markup/100). 50 ⇒ ×1,5 (margem 33%); 150 ⇒ ×2,5. Sugere o preço ao ligar "Permitir revenda" no Compras (pré-preenchido, editável), arredondado para cima até o real inteiro. Default `50` (dono, 24/09/2026). Fonte: `shop/resale_markup.py` |
| `purchase.resale_markup_by_collection` | `dict[str, int]` | Markup por categoria: `{ref da coleção: %}`. A categoria é a coleção principal do produto; item que ainda não se vende usa a coleção onde "Permitir revenda" o põe (`mercearia`). Ausente = padrão. Editado no Admin (página Compras) como `mercearia: 60; frios: 80`, com o código conferido |
| `purchase.receive_position_resale` | `str` (`Position.ref`) | Onde o Compras recebe a **revenda** (SKU à venda e não produzido aqui) — e onde nascem a sobra de contagem e o saldo de abertura do seed. Tem de ser posição física **que vende** (`is_saleable`), senão a mercadoria não aparece na loja/PDV. Ausente ou inválida = `vitrine` (a primeira física que vende). Fonte: `shop/services/receiving_position.py` |
| `purchase.receive_position_material` | `str` (`Position.ref`) | Onde o Compras recebe o **insumo** (só comprável) e para onde vai o insumo **feito aqui** (ficha ativa, sem cadastro de venda) ao finalizar o lote. Posição física que **não** vende, de onde a Produção consome. Ausente ou inválida = `deposito`. Nunca a `massa` (WIP, a padrão do Stockman) — era ali que tudo caía antes |

Derivados por insumo (expostos na projection `materials`): `leadTimeDays`,
`replenishAtDays` (= lead + revisão + segurança; limiar do selo "Reposição" e
default do estoque mínimo) e `suggestedQty` (= alvo − estoque, com teto na
validade: nunca sugerir mais do que `dailyUse × shelfLifeDays`). O pedido ao
fornecedor de um clique usa `suggestedQty` como fonte única.

### Fidelidade — `Shop.defaults["loyalty"]`

Política do programa de fidelidade, fora do schema do `ChannelConfig` (o `from_dict`
lê só os aspectos declarados). Source-of-truth tipado em `shopman/shop/loyalty_config.py` (`LoyaltyConfig`,
dataclass-driven), editável no ShopAdmin (fieldset "Fidelidade"). O Core (guestman)
não depende do shop: o orquestrador (`shop/apps.py`) registra resolvers em
`guestman.contrib.loyalty.conf` que injetam estes valores.

| Chave | Tipo | Lido por | Descrição |
|-------|------|----------|-----------|
| `loyalty.points_per_real` | `int` | `LoyaltyEarnHandler` (`shop/handlers/loyalty.py`) | Pontos por R$ 1,00 gasto. `0` desliga o acúmulo. Default `1` |
| `loyalty.stamps_target` | `int` | `LoyaltyService.enroll` (via resolver) | Meta de carimbos de novas contas. Default `10` |
| `loyalty.tiers` | `list[{name, threshold}]` | `LoyaltyService._update_tier` (via resolver) | Limiares de nível por pontos acumulados. `name` ∈ {bronze, silver, gold, platinum}; bronze é o piso (`0`) |

```json
{
  "loyalty": {
    "points_per_real": 1,
    "stamps_target": 10,
    "tiers": [
      {"name": "bronze", "threshold": 0},
      {"name": "silver", "threshold": 500},
      {"name": "gold", "threshold": 2000},
      {"name": "platinum", "threshold": 5000}
    ]
  }
}
```

> Chaves ausentes herdam os defaults do dataclass (idênticos ao comportamento
> hardcoded anterior — zero regressão). Sem `Shop` ou sem bloco `loyalty`, os
> resolvers caem nos defaults do guestman.

### Ponto de venda — `Shop.defaults["pos"]`

Políticas do balcão, fora do schema do `ChannelConfig`.

| Chave | Tipo | Lido por | Descrição |
|-------|------|----------|-----------|
| `pos.discount_approval_threshold_q` | `int` (centavos) | `discount_approval_threshold_q` (`shop/services/pos.py`) | Descontos manuais **acima** deste valor exigem PIN do gerente. `0` **desliga** o teto — nenhum desconto passa a exigir aprovação por valor (a exceção de preço alterado segue exigindo, sempre). **Ausente = herda `SHOPMAN_POS_DISCOUNT_APPROVAL_THRESHOLD_Q`** (deploy). Editado em Reais no ShopAdmin. Dono único: o gate do orquestrador; a projection do backstage lê dele. |
| `pos.weighed_weight_entry` | `bool` | `weighed_sale.weight_entry_enabled` (`shop/services/weighed_sale.py`) → `POSProjection.weighed_weight_entry` | **Venda por peso: o operador pode digitar o PESO**, além do valor da etiqueta. Liga quando houver balança no balcão. Ausente/qualquer valor que não `true` = **desligado** (o padrão): o PDV só pede o valor da etiqueta, a opção "Peso" não aparece e o servidor recusa `entry: "weight"` (`weight_entry_disabled`). Por LOJA e não por terminal: é equipamento do balcão, e uma chave só evita dois PDVs discordando. |
| `pos.scale_label` | `dict` `{code_digits: int, value_digits: int, codes: {str: str}}` | `weighed_sale.scale_label_format` (`shop/services/weighed_sale.py`) → `POSProjection.scale_label` → `presentation/scaleLabel.ts` do PDV | **Como o leitor do balcão lê a etiqueta da balança** (EAN-13 de circulação restrita, prefixo `2`, #2401). Sem decisão do dono sobre o formato, vale o mais comum nas balanças etiquetadoras de padaria (Toledo, Filizola): `2 CCCC 0 VVVVVV D`, o código do produto NA BALANÇA logo depois do 2 (`code_digits`, 4 a 6, padrão 4), o **valor total da peça em centavos** nos dígitos antes do verificador (`value_digits`, 5 ou 6, padrão 6) e o que sobra entre os dois ignorado; os dois campos somam no máximo 11, e valor fora da faixa cai no padrão. `codes` liga o código da balança ao SKU do produto vendido por peso (`{"12": "QUEIJO-VT"}`; `"0012"` e `12` são o mesmo código). A etiqueta vira a MESMA linha do diálogo de peso (`meta.weighed` com `entry: "label"` e `label_q` = o valor impresso): o valor vira peso pelo preço do quilo do catálogo e o servidor recalcula. Recusa na tela, sem lançar nada: verificador errado, código sem produto ligado, SKU fora do balcão, produto que não é vendido por peso, etiqueta sem valor. Código igual ao `social.gtin` de um produto do catálogo segue a busca normal. Etiqueta por PESO embutido não é lida (só por valor). Ausente = o padrão com `codes` vazio: a etiqueta é reconhecida e recusada com "o código não está ligado a nenhum produto". **Onde se escreve** (#5251): `codes` pelo campo "Código na balança" na ficha do produto no Admin (aba Configuração, ao lado da unidade; quem tem `change_product`, como o Gerente), que recusa código que não cabe em `code_digits`, produto que não é vendido por peso e código que já é de outro produto, e grava com motivo no histórico da loja (`weighed_sale.check_scale_code` / `link_scale_code`); `code_digits` e `value_digits` na página PDV e alertas, que recusa tamanho que largaria um código ligado. |
| `pos.cash_tolerance` | `dict` `{percent: str, min_q: int, max_q: int}` | `cash_tolerance.shop_policy` (`backstage/services/cash_tolerance.py`) | **Tolerância do caixa** (decisão do dono, 04/10/2026): a diferença do fechamento que vira só registro, sem alerta. `percent` do dinheiro do dia (vendas, acertos de entrega e de conta em dinheiro do turno), preso entre `min_q` e `max_q` (centavos). Ausente ou chave ausente = **padrão do dono: `0.5`%, `200` (R$ 2), `1000` (R$ 10)** (D-044, 30/11/2026, "0,5%, teto R$ 10"; o teto era `2000`, R$ 20, desde 04/10). Valor ilegível cai no padrão, nunca desliga a régua. Editado no ShopAdmin (Ponto de venda → "Tolerância do caixa", mínima e máxima, em % e R$). Cada terminal pode sobrescrever (`Terminal.metadata["cash_tolerance"]`). O operador nunca vê o veredito: o fechamento continua cego |
| `pos.cash_difference_audience` | `str` `owner` \| `owner_and_closers` | `permissions.can_see_cash_difference` (`backstage/permissions.py`) | **Quem vê a diferença e o veredito do caixa** de cada turno fechado, no Fim do dia do PDV (decisão do dono, 30/11/2026, D-044). Ausente ou ilegível = `owner`: só quem audita o caixa (`cashman.audit_shift`, o dono). `owner_and_closers` abre também para quem fecha o dia (`backstage.perform_closing`). Soma, período e ranking seguem só com quem audita, qualquer que seja a escolha. Editado no ShopAdmin (Ponto de venda → "Quem vê a diferença do caixa") |
| `pos.late_fiscal_emission_days` | `int` (dias) | `late_emission_days` (`shop/services/fiscal.py`) | Quantos dias DEPOIS do dia da venda a emissão avulsa da NFC-e (Últimas vendas do PDV, com gerente) ainda vale. Conta por dia de operação no fuso da loja (`TIME_ZONE`), não por 24 h corridas. **`0` ou ausente = só no mesmo dia** (padrão). Valor ilegível cai no mesmo dia, nunca em "sem limite". Editado no ShopAdmin (PDV e alertas → "Emissão avulsa de NFC-e: dias depois da venda"). ⚠️ A nota sai com a data e a hora da emissão, não da venda. A lista Últimas vendas estica a janela (24 h) até o primeiro dia do prazo, para a venda não sumir antes de vencer |

### Fiscal — `Shop.defaults["fiscal"]`

| Chave | Tipo | Lido por | Descrição |
|-------|------|----------|-----------|
| `fiscal.contingency_cutoff` | `str` `"HH:MM"` | `fiscal_contingency.cutoff_time` (`shop/services/fiscal_contingency.py`) | **Corte da NFC-e em contingência** (DEV-2026-1270): a nota emitida em contingência que a SEFAZ não autorizou até este horário do MESMO dia da emissão, no fuso da loja, abre o aviso `fiscal_contingency_unconfirmed` ao gerente. Nota emitida depois do corte avisa na primeira conferência que ainda a achar pendente. **Ausente, vazio ou ilegível = `"20:00"`.** Sem tela no Admin: grava-se pelo seed ou pelo shell. |

### Sugestão de juntar corridas — `Shop.defaults["delivery"]["ride_suggestion"]`

Os parâmetros do plano das corridas (`shop/services/ride_plan.py`, P1-9 da revisão das
Entregas, frente F5): quem a casa sugere juntar numa corrida e quando a sugestão já vem
marcada. Decididos pelo dono em 16/11/2026 como palpites até o B.I. medir. Editados no
ShopAdmin (Pedido e entrega → "Sugestão de juntar corridas"). Chave ausente ou ilegível =
o padrão; nenhuma desliga o freio de preço.

| Chave | Tipo/default | Lido por | Descrição |
|---|---|---|---|
| `delivery.ride_suggestion.detour_km` | `float`, `2.5` | `ride_plan.params` → `plan_groups` | O percurso junto passa da maior perna sozinha em no máximo isto (e em no máximo 40% dela, fixo no código). |
| `delivery.ride_suggestion.saving_min_q` | `int` (centavos), `300` | `ride_plan._quote` | Economia mínima, em centavos, para a sugestão vir marcada. |
| `delivery.ride_suggestion.saving_min_percent` | `int`, `15` | `ride_plan._quote` | Economia mínima em % das corridas separadas. Vale junto com `saving_min_q` (as duas). |
| `delivery.ride_suggestion.extra_wait_minutes` | `int`, `10` | `ride_plan._fits` | O cliente que mais espera a mais espera no máximo isto. A espera a mais é estimada pelo desvio a 20 km/h mais 2 min por parada antes (fixos no código). |

Além dos parâmetros, o plano lê o **fim da janela combinada** de cada pedido
(`fulfillment_window.window_end`: o fim da meia hora de `delivery_time_slot` no dia de
`delivery_date`, ou o `ifood.schedule.delivery_end_at` do agendado; o turno da encomenda
não tem fim). O par cuja chegada estimada junta passaria desse fim, quando sozinho
chegaria a tempo, não vira sugestão (`ride_plan.breaks_a_deadline`, #2875). A chegada
usa o mesmo palpite da espera: agora, mais o percurso a 20 km/h e 2 min por parada antes.

O plano em si não é gravado: é lido a cada tela (cache de 60 s pelos pedidos e as revisões
deles) e alimenta o cartão de sugestões das Entregas (`DeliveriesProjection.ride_plan`), o
"Vai junto nesta corrida?" do sheet de chamar (o mesmo nas Entregas, no Painel e no detalhe
do pedido, que lê `DeliveriesProjection.ride_plan`, #2876) e a contagem `ride_suggestions`
do quadro.

### Marketing — `Shop.defaults["marketing"]`

Política de Marketing da loja. Source-of-truth tipado em `shopman/shop/marketing_policy.py`
(`MarketingPolicy`).

| Chave | Tipo | Lido por | Descrição |
|-------|------|----------|-----------|
| `marketing.whatsapp_minimum_audience` | `int` (≥ 1) | `resolve_marketing_policy` → `approve_command` (`shop/services/marketing_approval.py`) | Mínimo de pessoas elegíveis para aprovar campanha **geral** por WhatsApp (impede mirar uma pessoa). **Ausente = 1** (decisão do dono, 2026-09-17). Não vale no modo `canary`. Editado na página "Integrações" do ShopAdmin; em branco remove a chave. Valor gravado fora do contrato (0, negativo, texto, booleano) cai no padrão com `logger.warning`. |

### Google Merchant — `Shop.defaults["google_merchant"]`

Conta e fonte de dados do envio do catálogo ao Google pela Merchant API
(`shop/adapters/catalog_projection_google.py`, plano
`docs/plans/CATALOG-PUSH-GOOGLE-META-PLAN.md`). Dado da loja, não do deployment (ADR-042):
o segredo (JSON da service account, em base64) fica em `GOOGLE_MERCHANT_SERVICE_ACCOUNT_B64`.

| Chave | Tipo | Lido por | Descrição |
|-------|------|----------|-----------|
| `google_merchant.account_id` | `string` | `catalog_projection_google._get_config` | Id da conta do Merchant Center. Ausente = envio inerte |
| `google_merchant.data_source_id` | `string` | idem | Id da fonte de dados primária do tipo API. Ausente = envio inerte |
| `google_merchant.content_language` | `string` | idem | ISO 639-1 dos produtos. Ausente = `pt` |
| `google_merchant.feed_label` | `string` | idem | Rótulo do feed na conta. Ausente = `BR` |
| `google_merchant.store_code` | `string` | idem → `build_local_inventory` | Código da loja no Perfil da Empresa. Com ele, cada item visível ganha o estoque da loja física com retirada grátis no mesmo dia (`localInventories:insert`). Ausente = só o produto online |
| `google_merchant.registration` | `dict` | `ShopIntegrationsAdmin.google_merchant_display` | `{gcp_ids, at}`: o último registro bem-sucedido do projeto do Google Cloud na conta (ação "Registrar o envio no Google", `catalog_projection_google.register_gcp`). Só leitura da tela; o envio não depende dela |

### Tabela oficial de CEST: `Shop.defaults["fiscal_sources"]`

| Chave | Tipo | Lido por | Descrição |
|-------|------|----------|-----------|
| `fiscal_sources.cest_reader_url` | `string` | `fiscal_sources.fetch_cest` | Raiz do serviço do Cloud Run que lê a página do CONFAZ (`tools/cest-reader`). Só `https://….run.app`; outro valor é recusado na tela e na leitura. Ausente = vale a última tabela que chegou, ou a do pacote. Editado em "Integrações"; em branco remove a chave |

### Capacidade dos apps de operação — `Shop.defaults["operator_capacity"]`

Limites do indicador de capacidade dos apps Nuxt de operador e do alerta
`operator_capacity_critical`. Source-of-truth tipado em
`shopman/shop/operator_capacity_policy.py` (`OperatorCapacityPolicy`); a regra mora em
`shopman/shop/services/operator_capacity.py`.

| Chave | Tipo | Lido por | Descrição |
|-------|------|----------|-----------|
| `operator_capacity.attention_percent` | `int` (1–100) | `resolve_operator_capacity_policy` → `OperatorCapacityView` → rail dos apps | Uso (maior entre memória% e CPU% do contêiner) a partir do qual o indicador fica âmbar. Não gera aviso. **Ausente = 75.** |
| `operator_capacity.critical_percent` | `int` (1–100, > atenção) | idem + `evaluate_sample` | A partir deste uso o indicador fica vermelho; acima por `sustain_minutes` nasce `OperatorAlert` crítico (dedupe por serviço). **Ausente = 90.** |
| `operator_capacity.sustain_minutes` | `int` (1–60) | `evaluate_sample` | Minutos acima do crítico antes do alerta; e abaixo da atenção antes de o sistema resolvê-lo. **Ausente = 5.** |

Editado na página "Integrações" do ShopAdmin (seção "Capacidade dos apps de operação"); em
branco remove a chave. Par invertido (atenção ≥ crítico) ou valor fora da faixa gravado por
edição crua do JSON cai no padrão com `logger.warning`.

### Fluxo que parou: `Shop.defaults["flow_watch"]`

Limiares do vigia do fluxo que parou (DEV-2026-265, `shopman/shop/services/flow_watch.py`),
lidos de `Shop.load()` a cada conferência; sem `Shop`, os padrões.

| Chave | Tipo | Lido por | Descrição |
|-------|------|----------|-----------|
| `flow_watch.webhook_open_hours` | `int` (0–8760) | `flow_watch.check_webhooks` (comando `check_stopped_flows`) | Horas de loja aberta sem entrega aceita (2xx) de um webhook de entrada até o `webhook_failed` crítico e o sino do gerente. `0` desliga todos. **Ausente = 24.** |
| `flow_watch.webhook_open_hours_by_provider` | `dict[str, int]` | idem | `{provider: horas}` que vale no lugar do de cima para aquele provedor; `0` desliga só ele. **Ausente = `{}`.** |
| `flow_watch.watchman_unknown_hours` | `int` (1–8760) | comando `check_watchman_alerts` (DEV-2026-1290) | Horas seguidas de check do perfil `alerting` sem concluir (`UNKNOWN`) até ele valer `WARN` e abrir o `watchman_check_failed` como aviso (nunca crítico). **Ausente = 6.** |
| `flow_watch.merchant_drop_pct` | `int` (1–100) | check `merchant_listings` do Watchman, perfil `alerting` (DEV-2026-1307) | Queda, em %, dos itens aprovados em Free listings no Merchant Center contra o último total aprovado lido (limitado ao total de itens na conta); item que a loja ocultou (`FREE_LISTINGS` em `excludedDestinations`) não entra na conta (#5508) a partir da qual o check reprova e a ponte abre o `watchman_check_failed`. **Ausente = 20.** |
| `flow_watch.maintenance_worker_minutes` | `int` (0–10080) | `flow_watch.check_maintenance_worker` (Directive `flow_watch.maintenance_worker`) | Minutos de relógio sem ciclo do `maintenance_worker` até o `directive_worker_stale` crítico e o sino. `0` desliga. **Ausente = 60.** |

Valor que não é inteiro (inclusive `bool`), negativo ou acima do teto vale o padrão; no
dicionário por provedor, a entrada torta é ignorada e vale `webhook_open_hours`. `flow_watch`
que não é dicionário vale como ausente; `webhook_open_hours_by_provider` que não é dicionário
vale como `{}`. Sem tela no Admin: grava-se pelo descritor, pelo seed ou pelo shell.

### Alertas de estoque — `Shop.defaults["stock_alerts"]`

| Chave | Tipo | Lido por | Descrição |
|-------|------|----------|-----------|
| `stock_alerts.cooldown_minutes` | `int` (minutos) | `get_alert_cooldown_minutes` (`stockman/contrib/alerts/conf.py`, via resolver) | Intervalo mínimo entre re-notificações do MESMO alerta de estoque baixo (anti-flood; o cooldown é por `StockAlert` = par sku+posição). **Ausente = herda `STOCKMAN_ALERT_COOLDOWN_MINUTES`** (deploy, default 60) — zero regressão. O Core não depende do shop: o orquestrador injeta um resolver em `stockman.contrib.alerts.conf`. O limiar de cada alerta (`min_quantity`) continua por-SKU no admin de Alertas. ⚠️ Desde o DEV-2026-077 o `min_quantity` é **só reposição** (o painel): o "Últimas N un." do card da Cozinha passou a ler a régua de `Shop.defaults["running_low"]`, abaixo. |

### Quando o item está acabando — `Shop.defaults["running_low"]`

Decisão do dono (23/11/2026, DEV-2026-077): o saldo aparece à vista no botão do produto do
PDV só quando o item está acabando, e "acabando" é uma porcentagem por SKU, mostrada em
unidades. A mesma régua diz o "Últimas N un." do card da Cozinha. Regra em
`shop/services/running_low.py`.

| Chave | Tipo | Lido por | Descrição |
|-------|------|----------|-----------|
| `running_low.percent` | `int` (0 a 100) | `running_low.shop_default_percent` → `running_low_skus` e `day_thresholds` (loja: `catalog_context.running_low_thresholds`; Marketing: `handlers/campaign._low_stock_threshold`; PDV: `backstage/projections/pos` → `running_low` do tile e do `?only=availability`; Cozinha: `backstage/projections/kds._add_stock_warnings`); painel do produto do Catálogo do Gestor (`running_low_default_percent`, somente leitura) | **O padrão da loja**: vale para todo SKU sem `Product.metadata["running_low_percent"]`. **Ausente ou ilegível = 20** (ilegível avisa no log e nunca desliga). O item está acabando quando `saldo ≤ ceil(porcentagem × referência)` e `saldo > 0`. **Referência** = o saldo que a tela mostra MAIS o que saiu hoje (`Move` de hoje com `kind` venda, perda e devolução, líquido): para a prateleira é o "abertura + entradas do dia" do `StockQueries.shelf_history`, e por sair do mesmo número que o tile mostra, conta a fornada de hoje ainda não finalizada (quant datado de hoje) dos dois lados. **Arredondamento para cima**: 20% de 6 pães = 2; 20% de 4 = 1 (para baixo, o pão de poucas unidades nunca avisaria). `0` = nunca avisa; `100` = sempre mostra. **A mesma régua diz o "Últimas unidades" da LOJA e o gatilho `low_stock` do Marketing** (#3376; `running_low.day_thresholds`): o limiar é `ceil(porcentagem × referência do dia do SKU)`, com referência = o saldo físico de hoje em toda posição MAIS o que saiu hoje, e o que se compara é o teto do canal (loja: depois da margem de segurança, das posições e das reservas) ou o disponível (Marketing). O canal não tem número fixo de "últimas unidades". |

### Encomenda na Cozinha — `Shop.defaults["preorder_kitchen"]`

Quando a encomenda chega à Cozinha no dia: `hora combinada − preparo −
antecedência`. Source-of-truth tipado em `shopman/shop/preorder_kitchen_policy.py`
(`PreorderKitchenPolicy`); lido por `lifecycle.kitchen_release_at`. Valor
inválido cai no padrão.

Editado no Admin em **Configurações › Pedidos e entrega › Encomenda na Cozinha**
(`ShopOrderingAdmin`, campos `defaults_preorder_kitchen_*`). O form grava as três
chaves sempre (em branco = padrão declarado), confere cada SKU de
`prep_minutes_by_sku` contra o catálogo e recusa minutos fora de 0 a 720; outras
chaves do bloco são preservadas. Na tela, o preparo por SKU se escreve como
`BAGUETE: 20; BOLO-CHOC: 90`.

| Chave | Tipo | Padrão | Descrição |
|-------|------|--------|-----------|
| `preorder_kitchen.lead_minutes` | `int` (>= 0) | `15` | Antecedência somada ao preparo |
| `preorder_kitchen.default_prep_minutes` | `int` (>= 0) | `30` | Fallback declarado: o preparo do SKU sem tempo próprio |
| `preorder_kitchen.prep_minutes_by_sku` | `dict[str, int]` | `{}` | Preparo pré-configurado por SKU. Pedido com várias linhas usa o MAIOR (as estações trabalham em paralelo) |

### Pedido não retirado — `Shop.defaults["no_show"]`

Quando o Gestor passa a oferecer "Não retirado" num pedido de retirada que ficou pronto
(WP-G11). Source-of-truth tipado em `shopman/shop/policies/no_show_policy.py`
(`NoShowPolicy`); lido por `no_show.release_gate`. Valor inválido cai no padrão.

Editado no Admin em **Configurações › Pedidos e entrega › Pedido não retirado**
(`ShopOrderingAdmin`, campos `defaults_no_show_*`). O form grava as três chaves sempre (em
branco = padrão declarado) e recusa minutos fora de 0 a 1440; outras chaves do bloco são
preservadas.

| Chave | Tipo | Padrão | Descrição |
|-------|------|--------|-----------|
| `no_show.tolerance_minutes` | `int` (>= 0) | `60` | Pedido NÃO pago libera em `hora combinada + tolerância`; sem hora combinada, em `ready_at + tolerância` |
| `no_show.cutoff_minutes_before_close` | `int` (>= 0) | `0` | Pedido PAGO libera no corte do dia combinado: o fechamento da loja naquele dia (`business_calendar.selling_hours_for`) menos estes minutos. Dia combinado já passado: liberado. Dia sem expediente declarado: vale a régua do não pago |
| `no_show.paid_waits_cutoff` | `bool` | `true` | `false`: o pago segue a mesma régua do não pago |
| `no_show.retention` | `dict` | **sem padrão** | Quanto a loja retém dos itens FEITOS para a encomenda não retirada: `{"percent": 40, "decided_at": "2026-11-24", "provisional": true}` (DEV-2026-089, decisão do dono; gravado pela `shop.0141` e pelo seed). A revenda e o que volta à venda voltam inteiros. Sem a regra, ou com `percent` fora de 0 a 100 ou acima do teto dos Termos (`TERMS_RETENTION_CAP_PERCENT`, 40), o gesto do não retirado recusa com o motivo |

### Produção — `Shop.defaults["production"]`

Contrato único de configuração de produção, fora do schema do `ChannelConfig`
(produção é da loja, não do canal). Source-of-truth tipado em
`shopman/shop/production_config.py` (`ProductionConfig`, dataclass-driven, mesma
mecânica do `LoyaltyConfig`): defaults sensatos, `deep_merge` com
`Shop.defaults["production"]`, validação que acusa cedo no `load()`.

| Chave | Tipo | Lido por | Descrição |
|-------|------|----------|-----------|
| `production.suggestion.seasons` | `dict[str, list[int]]` | `production.suggest_for()` (`shop/services/production.py`) | Estações → meses (1-12). O mês da data-alvo resolve a estação; a lista filtra o histórico de demanda do `craft.suggest()`. Vazio = sem filtro sazonal. |
| `production.suggestion.season_min_samples` | `int` (>= 0) | `production.suggest_for()` | Dias-amostra da estação corrente, na janela do histórico, abaixo dos quais a ficha usa o histórico da **estação anterior** (começo de estação). O `basis` marca a troca com `season_fallback=True`, `season` = estação anterior, `current_season` e `current_season_samples`. Default `3`; `0` desliga. |
| `production.suggestion.high_demand_multiplier` | `string` (Decimal) | `production.suggest_for()` | Multiplicador aplicado em sexta/sábado (ex: `"1.2"`). Ausente = desligado. |
| `production.suggestion.safety_stock_percent` | `string` (Decimal) | `production.suggest_for()` | Margem sobre (demanda média + committed), ex: `"0.20"`. **Ausente = herda `CRAFTSMAN["SAFETY_STOCK_PERCENT"]`** (deploy, default 0.20). |
| `production.alerts.low_yield_threshold` | `string` (Decimal 0-1) | `maybe_create_low_yield_alert` (`shop/handlers/production_alerts.py`) | Yield (finished/started) abaixo disto → `OperatorAlert production_low_yield`. Default `"0.80"`. |
| `production.alerts.default_max_started_minutes` | `int` | `production_alerts`, projections de produção | Janela padrão de WO em andamento antes de "atrasada". `Recipe.meta["max_started_minutes"]` sobrescreve por receita. Default `240`. |
| `production.alerts.late_check_cadence_minutes` | `int` | `ProductionLateCheckHandler` | Cadência do heartbeat `production.late_check`. `0` = desligado. Default `15`. |
| `production.notifications.enabled` | `bool` | `production_alerts._notify_operator` | Liga o par alerta+notificação: além do `OperatorAlert` (sempre criado), o alerta enfileira `notification.send` de sistema (operador, email→console, retry). Default `false` — opt-in contra ruído. |
| `production.notifications.severities` | `list[string]` | `production_alerts._notify_operator` | Severidades que notificam quando `enabled`: subconjunto de `info\|warning\|error\|critical`. Default `["error"]` (só falta de insumo); ampliar para `["error", "warning"]` cobre atraso/yield/esquecimento. |
| `production.order_match` | `string` | `production_order_sync._match_strategy` | Estratégia de vínculo pedido confirmado → WorkOrder: `first_planned` (default) \| `earliest_target` \| `manual`. Nas duas primeiras, havendo lote aberto da data do pedido, só ele leva a encomenda (dono, 18/11/2026, #2679); sem lote da data, a estratégia escolhe entre os de data anterior. |

> Editáveis no ShopAdmin (estações, multiplicador e margem no fieldset de
> produção). CLI (`suggest_production`), projections do backstage e matriz do
> Produção resolvem a sugestão pelo MESMO caminho (`suggest_for`) — nunca chame
> `craft.suggest()`/`formula suggest()` direto de uma superfície.

---

## Shop.ai_routes

Qual IA cada função usa. **Lido por**: `shopman/shop/ai.py` (`resolve`). **Editado em**: Integrações (`shopman/shop/admin/ai_routes.py`).
Chave por função (`ai.PURPOSES`) ou `default`; a função sem rota própria usa a `default` inteira.

| Chave | Tipo | O que é |
|---|---|---|
| `connection` | string | `ref` da conexão de IA (`AIConnection`) |
| `model` | string | Modelo; ausente, o da conexão |
| `thinking` | object | Modo de raciocínio, como o provedor o escreve (`{"type": "disabled"}`); ausente, o padrão dele |
| `voice` | string | Só em `conversation`: como a Concierge nova fala com o cliente. Vazia ou ausente, ela não atende (`storefront/conversation/shell.py`). Não é a `Shop.brand_voice`, que é de quem escreve catálogo e anúncio |

## Shop.integrations

Seleção de adapters por tipo. Sobreescreve `settings.py` sem exigir redeploy.

**Campo**: `Shop.integrations` (JSONField, `shopman/shop/models/shop.py`).
**Lido por**: `shopman.shop.adapters.get_adapter()`.

### Schema

```json
{
  "payment": {
    "pix":  "<módulo Python>",
    "card": "<módulo Python>"
  },
  "notification": {
    "default": "<módulo Python>"
  },
  "fiscal": "<módulo Python>",
  "manychat": {
    "live_chat_account": "<conta do ManyChat, ex.: fb486126>"
  },
  "google_routes": {
    "enabled": true,
    "calls_per_day": 100,
    "reroute_meters": 80
  }
}
```

`google_routes` não é adapter: é o freio da manobra da tela "Dirigindo" do entregador da
casa, pelo Routes API do Google (#2509, `shop/services/route_guide.py`). `enabled: false`
desliga na hora; `calls_per_day` é o teto de chamadas por dia (padrão 100, nunca acima de
1.000 sem mudança no código); `reroute_meters` é o desvio da linha que pede rota nova (padrão
80, mínimo 30). Uma chamada na saída e outra só no desvio, nunca por tempo. Cada chamada,
inclusive a recusada pelo teto, vira uma linha de `PaidApiCall` (DEV-2026-067). No teto, sem
chave ou com erro, a página do entregador volta à linha reta e ao "Abrir no Waze" (ADR-042:
nunca por env).

`manychat.live_chat_account` não é adapter: é a conta (página) do ManyChat da loja, o trecho
de `https://app.manychat.com/<conta>/chat/<subscriber_id>`. Editado no Admin em Integrações
("Conta do ManyChat (Live Chat)"), validado como `^[A-Za-z0-9_-]+$`. Com ela, o aviso de
handoff da Concierge traz "Responder no Live Chat" (`projections/alerts.live_chat_href`, com
o `subject` do vínculo ManyChat da conversa); sem ela, só "Abrir conversa" (ADR-042: nunca
por env).

Adapters aceitos por tipo:

| Tipo | Chaves | Adapters disponíveis |
|------|--------|----------------------|
| `payment` | `pix`, `card`, `external` | `payment_efi`, `payment_stripe` |
| `notification` | `default`, por backend | `notification_manychat`, `notification_console` |
| `fiscal` | (string) | `fiscal_nfce` |

### Prioridade de resolução

`Shop.integrations` → `settings.SHOPMAN_*_ADAPTERS` → defaults de código.

---

## guestman.PriceTier.metadata

O grupo comercial do cliente (`PriceTier`) já carrega a tabela de preço em
`listing_ref` e o desconto do grupo numa `Promotion` derivada (`grupo-<ref>`).
Estas chaves são o que o grupo ganha ALÉM do preço: classificação do desconto
para o B.I., arredondamento do preço final e o texto da economia. Contexto
comercial, sem campo novo no Core (decisão do dono, 14/10/2026).

**Campo**: `PriceTier.metadata` (JSONField, `shopman/guestman/models/price_tier.py`).

| Chave | Tipo | Escrito por | Lido por | Descrição |
|-------|------|-------------|----------|-----------|
| `discount_kind` | `str` | **Admin** (campo "Tipo do desconto" no form do grupo, `shop/admin/price_tier.py`) | `shop/modifiers.py` (grava em `pricing.discount.items[].discount_kind`) e o B.I. | Classificação do desconto do grupo para medir desconto por tipo (`equipe`, `parceiro`, ...). Texto livre, curto, sem acento obrigatório; vazio = desconhecido. Só o desconto do PRÓPRIO grupo (a promoção `grupo-<ref>`) recebe o tipo; promoção de segmento avulsa não. |
| `rounding` | `int` (centavos) | **Admin** (campo "Arredondar o preço final") | `shop/modifiers.py` | Passo do arredondamento do preço UNITÁRIO final do desconto do grupo, em centavos. `50` = arredonda para o R$ 0,00 ou R$ 0,50 mais próximo (sobe ou desce até R$ 0,25). `0` desliga. Ausente = `50` (regra da casa, decisão do dono 14/10/2026). Só vale no desconto percentual do grupo; o valor fixo de pedido não tem preço unitário a arredondar. |
| `savings_message` | `str` | **Admin** (campo "Mensagem de economia" no form do grupo) | `shop/modifiers.py` (renderiza em `pricing.discount.savings.message`) → checkout e comprovante | Texto que o cliente lê quando economizou pelo grupo, com os marcadores `{amount}` (R$ formatado) e `{group}` (nome do grupo). Ex: `"Hoje você economizou {amount} por ser {group}"`. Vazio cai no copy global `CHECKOUT_GROUP_SAVINGS`. |

---

## guestman.PriceTierAdvantage.config

Vantagem TIPADA de um grupo comercial, além do desconto (que vive na `Promotion`
`grupo-<ref>`) e da lista de preço (que vive em `PriceTier.listing_ref`). Uma linha por
tipo de vantagem (`UniqueConstraint(tier, kind)`), com prioridade para desempatar entre os
grupos do MESMO cliente. Cliente em mais de um grupo: vale a melhor por tipo, sem acumular
(decisão do dono, 14/10/2026).

**Campo**: `PriceTierAdvantage.config` (JSONField, `shopman/guestman/models/advantage.py`).

| `kind` | Chaves de `config` | Lido por | Descrição |
|--------|--------------------|----------|-----------|
| `free_shipping` | `min_order_q` (`int`, centavos) | `shop/modifiers.resolve_delivery_fee_waiver` (loja e PDV, terceira política do frete grátis, `reason: "group"`) e `shop/projections/cart.build_free_delivery_progress` (barra "faltam R$ X") | Pedido a partir do qual a entrega é grátis para o membro. `0` = sempre. Cliente em dois grupos com frete grátis: vale o de MENOR mínimo. A base é a mesma do limiar da loja (mercadoria, sem o cupom). |
| `exclusive_collections` | `collection_refs` (`list[str]`) | `shop/policies/exclusive_collections.collection_access` via `shop/projections/exclusive_collections` (uma consulta) → cardápio do storefront (`build_catalog`, página da coleção, home), snapshot público e `/api/v1/catalog/` | Coleções do Offerman que só o membro identificado enxerga. Quem não é do grupo (anônimo incluído) não vê a coleção nem o produto que só existe nela; o produto que também está numa coleção comum continua por ela. Cliente em dois grupos enxerga as coleções dos dois (não competem). A página do produto que só existe em coleção escondida é 404 (link direto incluído, `CollectionAccess.hides_product`), e a sacola (`CartService.add_item`) e o checkout recusam o item com 403 `error_code=group_exclusive` (`ReserveRefusal.GROUP_EXCLUSIVE`, dialeto `{detail, field, errors}` + `skus`). |
| `exclusive_notifications` | `campaign_refs` (`list[str]`, cada item `campaign:<Campaign.pk>`, a identidade que o Marketing já usa nos comprovantes) | `shop/services/campaign_exclusivity.for_campaign` → `shop/services/audience.resolve(campaign_id=...)` (contagem, disparo) e `resolve(announcement=...)` via `for_announcement` (aprovação, planejamento e envio das ondas) e projeção da campanha (`exclusive_price_tiers`) | Campanhas EXCLUSIVAS do grupo. Campanha que aparece aqui em algum grupo só alcança membros dos grupos que a declaram, qualquer que seja o público escolhido (quem sai conta em `excluded_by_reason.outside_exclusive_groups`). Vantagem com `is_active=false` tira os membros DAQUELE grupo e a campanha continua exclusiva: nunca vira campanha para todos. Apagar a campanha não abre a porta: os anúncios dela herdam os grupos (`Announcement.trigger_context["exclusive_price_tiers"]`) antes da referência sair daqui. Exclusiva só sai por mensagem direta: o CRUD e a aprovação recusam postagem pública. |

`priority` (`int`) desempata tipos iguais entre grupos do mesmo cliente; `is_active`
desliga a vantagem sem apagar. O resolvedor canônico é
`shop/services/promotions.best_group_advantage(tier_refs, kind, ...)`, que trata também
`discount` (melhor `Promotion` dos grupos) e `price_list` (melhor `listing_ref`).

**Quem escreve**: o Gestor (`shopman/backstage/services/customer_groups.py` → `PriceTierAdvantage`
via `shop/services/customer_groups.sync_group_advantages`) é o dono de `priority`, `is_active` e
das chaves de `free_shipping` e `exclusive_collections`. `campaign_refs` é do Marketing: quem
escreve é `shop/services/campaign_exclusivity.set_exclusive_tiers`, chamado pelo CRUD de campanha
(`exclusive_price_tiers` em `POST/PATCH marketing/rules/`; apagar a campanha retira a referência).
Ele acrescenta ou retira SÓ a referência daquela campanha; grupo escolhido sem a vantagem ganha a
linha ligada, e linha existente mantém `is_active`/`priority`, que são do Gestor. O Gestor aceita
a chave, mas não a oferece na tela, e chave AUSENTE no payload não é tocada, para que editar o
frete não apague o que outro dono escreveu. O `kind`/`priority`/`is_active` aparece na
projection como `CustomerGroupAdvantageProjection`, e a lista de grupos do cliente como
`CustomerPriceTierProjection` (`shopman/backstage/projections/customer_groups.py` e `customers.py`).

⚠️ O CSV do Admin (`guestman/contrib/admin_unfold/admin.py`, ação `export_selected_csv`) ainda
exporta UMA coluna `price_tier` = o grupo PRIMÁRIO. Expor a lista lá é mudança de `packages/`,
fora da onda 5b.

---
## Customer.metadata

Extensao do cadastro de cliente para contexto operacional e demos. Dados que
alteram autorizacao, cobranca ou identidade devem viver em campos/modelos
proprios, nao aqui.

**Campo**: `Customer.metadata` (JSONField, `shopman/guestman/models/customer.py`).

| Chave | Tipo | Escrito por | Lido por | Descrição |
|-------|------|-------------|----------|-----------|
| `preferences` | `string \| dict` | cadastro/importacao | atendimento, segmentacao | Preferencias gerais do cliente, ex: restricoes alimentares |
| `birthday` | `string` | cadastro/importacao legado | atendimento, segmentacao | Data de aniversario em registros legados. Preferir campo `Customer.birthday` |
| `seed_persona` | `string` | seed | QA/auditoria | Persona operacional deterministica. Ex: `"low_attention"` |
| `qa_notes` | `list[string]` | seed | QA/auditoria | Observacoes de teste para simular baixa atencao, recuperacao e suporte |
| `house_account` | `bool` | **Admin** (checkbox "Conta na casa" no form do cliente, `guestman/contrib/admin_unfold`) | `shop/services/house_account.is_eligible` (porteiro da venda "em conta" no PDV), projection do PDV (`customer lookup.house_account`) | O cliente pode comprar em conta e acertar por período (WP-10 do CASHMAN-PLAN). Desligado por padrão; não se divulga. Ausente = `false` |
| `house_account_limit_q` | `int` (centavos) | **Admin** (campo "Limite da conta (R$)" na seção Segmentação do form do cliente, `guestman/contrib/admin_unfold`) | `shop/services/house_account.limit_q`/`over_limit` → `shop/services/pos` (motivo `house_account_over_limit` na review e no fechamento) | Limite OPCIONAL da conta na casa (decisão do dono, 14/10/2026). Ausente = sem limite, e nada muda. Com limite, a venda "em conta" que levaria o saldo acima dele pede o PIN do gerente no PDV (não é recusada); a tela mostra saldo atual, limite e quanto passa. Exatamente no limite ainda cabe. Vive no `metadata` ao lado de `house_account`, sem campo novo no Core: é config por cliente, lida por um serviço só e nunca filtrada em consulta |
| `team_operator_id` | `int` (pk do `User` do operador) | **Admin** (campo "É da equipe" na seção Equipe do form do cliente, composto pelo orquestrador em `backstage/admin/customer_team.py`, sem tocar o `guestman`) | `shop/services/experience.operator_customer_refs` (coorte `internal` dos experimentos de versão da loja, R4 do release) | Liga a conta de cliente da loja (que entra pelo telefone) à pessoa da equipe que ela é (decisão do dono, 24/11/2026, opção 1 da #3437). A ligação só vale enquanto o operador estiver **ativo**: `User.is_active` e `is_staff` com ao menos um grupo (persona RBAC). Operador desligado (inativo, sem `is_staff` ou sem grupo) sai da coorte sozinho, sem ninguém editar o cliente; a marca fica gravada e volta a valer se ele voltar. Ausente = cliente comum, que NUNCA entra na coorte interna (D2). Não é autorização nem preço: o desconto de funcionário continua sendo o grupo Equipe |
| `note_tax_id` | `string` (dígitos) | `shop/services/customer_tax_id.save_to_customer` (a pessoa respondeu "guardar no seu cadastro?" na loja, o cadastro não tinha documento, e o documento já é de OUTRO cadastro) | `shop/projections/delivery_fiscal.delivery_tax_id_prefill` (pré-preenche a nota com origem `document`, e o checkout não repete a pergunta) | O documento que a pessoa pediu para guardar e que a loja não pode pôr em `customer.document` porque é de outra conta. **Não é identidade**: só a nota dela. Existe para a loja não revelar a outra conta (PR #553): sem ele, a próxima visita (pergunta de guardar de volta, origem "último pedido") denunciaria que o documento não entrou. Decisão do dono, 25/09/2026 |
| `manychat_name_raw` | `dict` | `guestman/contrib/manychat/service.ManychatService` (`_create_customer`/`_update_customer`, o ponto único de escrita do login por WhatsApp e do webhook do ManyChat), só quando o nome que chegou preencheu `first_name` ou `last_name` | auditoria/reparo (nenhum leitor automático) | `{first_name, last_name}` exatamente como o ManyChat mandou, ANTES da divisão. Contato de WhatsApp chega com o nome de perfil inteiro em `first_name` e `last_name` vazio; a entrada divide pela regra da casa (`shopman.utils.names.split_full_name`, primeiro token é o nome) e guarda o original aqui, porque a divisão é palpite ("Ana Maria Silva" vira Ana / Maria Silva). `last_name` explícito do provedor é confiado como veio; campo já preenchido nunca é sobrescrito |
| `fiscal_prefs` | `dict` | `shop/services/pos._remember_fiscal_prefs` (quando cliente identificado OPTA na venda) | POS lookup projection (`fiscal_prefs`) → pré-marca o checkout | `{cpf_na_nota: bool, email_receipt: bool}` — o cliente optou uma vez, a próxima venda vem pré-marcada (editável). Só grava opt-IN; desmarcar numa venda não apaga ("hoje não" ≠ "nunca mais"). Esquecer é gesto de cadastro (Admin) |
| `marketing_prompt_answered_at` | `string` (ISO 8601 com fuso) | `shop/services/account.answer_marketing_prompt` (via `POST /api/v1/account/marketing-prompt/`, o sheet de novidades da loja) | `projections/customer_context.marketing_prompt_pending` → `welcome_asks_marketing` no payload de sessão (`/api/v1/auth/session/`) e `omotenashi.marketing_prompt_pending` na home | A pergunta "avisos pelo WhatsApp?" foi feita e respondida UMA vez, num bottom sheet na página em que a pessoa cai depois de entrar (não é passo do login). Carimbo só; a resposta "sim" (ligar a chave) vira `CommunicationConsent` whatsapp `opted_in` (só nesse canal). Fechar o sheet sem ligar grava SÓ o carimbo — **nunca** `opted_out`, porque opt-out gravado cala até o recado do próprio pedido naquele canal (`services/notification.py`). Uma linha de consentimento whatsapp (qualquer status) também conta como "respondido". Idempotente: o primeiro carimbo fica |
| `adult_declaration` | `dict` | `shop/services/account.record_adult_declaration` (toda autenticação bem-sucedida do storefront — `verify-code`, `device-check`, `auth/access`, `passkey/login` — via `storefront/api/auth._declare_adult`) | `shop/services/marketing_age.declares_adult`/`is_proved_adult` → resolvedor de audiência, materialização do snapshot, claim do worker e boundary do provider do Marketing (`age_not_declared`/`recipient_age_not_verified` quando falta) | `{at: ISO 8601 com fuso, terms_version: "login-terms-pt-BR-v1", source: "storefront_login", ip_address?: string}` — `ip_address` vem de `auth.client_ip`; carimbo feito pela loja antes de o `SHOPMAN_BFF_PROXY_SECRET` estar no ambiente guarda o IP de SAÍDA do BFF (no alpha, `147.182.186.185`), não o do cliente, e não é reescrito — a pessoa leu "Ao continuar, você confirma que é maior de idade e aceita os Termos de uso." e entrou. É a prova de maioridade para marketing direto (a loja NÃO pede data de nascimento); `Customer.birthday` que prova menor vence a declaração. Idempotente: a PRIMEIRA fica; já carimbado, o login não toca o banco. Só vale sob versão listada em `marketing_age.ADULT_DECLARING_TERMS_VERSIONS` — mudou a frase da entrada, sobe a versão nos dois lados |

---

## Product.metadata (chaves do orquestrador)

Contexto de venda/operacao do produto fora do schema estrutural do Offerman
(o proprio Offerman documenta `fiscal`, `allergens`, `dietary_info` etc.).

**Campo**: `Product.metadata` (JSONField, `shopman/offerman/models/product.py`).

| Chave | Tipo | Escrito por | Lido por | Descrição |
|-------|------|-------------|----------|-----------|
| `lead_time_hours` | `int` | seed/admin (Offerman) | `shop/services/lead_time.py` (checkout do storefront + gate de demanda em `shop/services/stock.hold`) | Antecedência mínima (horas) para registrar DEMANDA (encomenda para data sem fornada planejada). Sobrescreve `ChannelConfig.stock.default_lead_time_hours`. Não bloqueia encomenda com Quant planejado da data nem venda imediata do estoque físico de hoje. |
| `made_to_order` | `bool` | seed/admin (Offerman: switch "Preparado na hora"; catálogo do operador) | `shop/projections/cart.py` → selo da sacola e da revisão | Promessa da casa: o item é **finalizado no momento de servir** (gratinado, montado, extraído). Vale mesmo quando ele sai da vitrine — é sobre o acabamento, não sobre a hora em que a massa foi feita. ⚠️ **Eixo próprio, e de propósito.** O selo já foi deduzido de `availability_policy == "demand_ok"`, que é conferência de ESTOQUE ("aprova a venda mesmo sem saldo"): no cardápio da casa as duas coincidem (café, salgados de vitrine), mas a coincidência não é contrato — marcar um pão como `demand_ok` por razão de estoque dava a ele o selo, e apertar o croque para `stock_only` tirava o selo, calado. Independente da fila de espera: um croque que espera a fornada de amanhã carrega os dois (o selo diz o que É, a fila diz quando vem). |
| `ready_from` | `str` `"HH:MM"` | seed/admin (Offerman: campo "Pronto a partir de"; catálogo do operador) | `shop/services/product_readiness.py` → prontidão do SKU → janelas oferecidas na loja e no PDV | A que horas este produto fica pronto num dia normal. É a porta para a casa DIZER o que ela já sabe ("a baguete de tradição só sai depois do meio-dia") e é o que impede prometer esse pão para as 9h. ⚠️ **Piso, não teto.** As outras fontes são a mediana do término das WorkOrders recentes e, quando quem pergunta informa o dia (`day` em `ready_times_for`), o término REAL do lote fechado daquele dia; quando existem, vence a **mais tarde** — um pão declarado para as 10h que há um mês sai às 11h30 não pode ser prometido para as 10h só porque o cadastro diz isso, e o lote que saiu hoje às 15h vence a declaração de 12h. Ausente = deduzir do histórico; e histórico ausente É o caso perigoso, porque antes desta chave ele liberava qualquer horário. Hora ilegível é recusada na porta (Admin e Gestor), nunca guardada — cadastro torto viraria "ninguém respondeu". |
| `ingredients_checked` | `{text, recipe_text, alerted?}` | `nutrition_from_recipe.mark_ingredients_checked`, ao salvar o produto e por `manage.py check_ingredient_text_gaps` | o mesmo comando | O texto de ingredientes escrito à mão e o que a ficha dizia, na última vez em que foram vistos juntos. Se a ficha passa a dizer outra coisa e o texto não mudou, abre o aviso `ingredients_text_outdated`. `alerted: true` diz que a pessoa já foi avisada desse par, e segura o aviso aberto; editar o texto grava um par novo, sem a marca. Só em produto com `auto_filled = false`. |
| `allergens_may_contain` | `list[str]` | seed e `backstage.0121` (a soja de todo assado); admin (backstage: campo "Pode conter", ao lado de Alérgenos, `shopman/backstage/admin/may_contain.py`), por `shop/services/attributes.set_may_contain` | `attributes.may_contain` → `catalog_context.label_attributes_by_sku` → cardápio (`dietary_may_contain`), PDP (`may_contain_notice`) e a resposta de alergia da Concierge (`commerce_read.safety`) | **O que o produto pode conter pelo contato na produção, sem ser ingrediente** (ex.: `["soja"]`, a fôrma untada com óleo de soja). Mesmo vocabulário do atributo `alergenos`. Contém vence: o que está em `alergenos` não se repete na leitura. Ausente = ninguém informou, que não quer dizer "sem risco". |
| `choice_group` | `str` | admin (Offerman: campo "Cartão de escolha", aba Publicação e venda); seed (os chás da casa) | `shop/projections/catalog_context.choice_group` → `choice_group` do item do cardápio (`storefront/presentation/catalog`, também na estrutura do continuum) e do tile do PDV (`backstage/projections/pos`) | **Nome do cartão que reúne produtos parecidos** (ex.: "Chás da casa", decisão do dono em 02/10/2026, D34 opção 1). Produtos com o MESMO nome viram um cartão só na loja e no PDV, que abre a escolha entre eles; cada escolha continua sendo o próprio SKU (preço, estoque, ficha, NFC-e e KDS não mudam). O nome é a identidade do grupo: espaços repetidos são normalizados na leitura e no Admin. Quem agrupa é a superfície (a projeção manda os itens inteiros, cada um com a própria disponibilidade); o cartão só diz "Indisponível" quando todas as opções estão. Ausente/vazio = o produto aparece sozinho. ⚠️ Nada no código conhece "chá": o grupo é dado. |
| `choice_group_label` | `str` | admin (backstage: aba Escolhas, campo "O que se escolhe no cartão"); seed ("Sabor" nos chás da casa) | `catalog_context.choice_group_label` → `choice_group_label` do item do cardápio, do continuum e do tile do PDV | **O que se escolhe no Cartão de escolha** (ex.: "Sabor"): o título da escolha na folha da loja e no diálogo do PDV. Ausente/vazio = sem título. |
| `option_groups` | `list[dict]` | admin (backstage: aba Escolhas, `shopman/backstage/admin/product_options.py`, validado por `product_options.validate_definition`); seed (Frappé: Sabor; Croque Monsieur: Adicionais) | `shop/product_options.parse` (tolerante) → `catalog_context.option_groups` (formato público, SEM `consumes`) no cardápio, PDP, continuum e tile do PDV; `catalog_context.option_labels` (o alérgeno e a dieta de cada opção, pelo `Material` dos SKUs de `consumes`; opção sem insumo ou insumo sem `allergens` = não informado) no cardápio, PDP e sacola; `resolve_selection` na venda; `ItemPricingModifier` | **Escolhas no produto** (Fase 1, dono 02/10/2026): `[{ref, label, min, max, options: [{ref, label, price_q, available, consumes: [{sku, qty (texto decimal), unit}]}]}]`. `min` = escolhas obrigatórias (0 = opcional), `max` = teto; `price_q` é o acréscimo em centavos; `available: false` = fora hoje; `consumes.sku` existe no cadastro (`ComposedSkuValidator`) e `unit` é uma das unidades das fichas (`RECIPE_ITEM_UNIT_VALUES`), na mesma dimensão da unidade-base do insumo. Na venda vira `items[].meta.options`. Sem migração. |
| `gallery` | `list[str]` URLs | seed/admin (Offerman) | `storefront/presentation/product_detail._gallery` → `gallery` da PDP (carrossel com swipe, setas e pontos) | Fotos **adicionais** do produto, URLs absolutas na casa das imagens (`public/img/products/` do storefront). A foto **principal** continua sendo `Product.image_url` — ela abre o carrossel; promover uma foto da galeria = copiar a URL dela para `image_url`; não existe flag de principal aqui, de propósito (uma pergunta, um dono). Lista ausente/malformada = PDP de foto única, sem carrossel. |
| `social` | `dict` (`brand`, `gtin`, `mpn`, `condition`, `google_product_category`, …) | Catálogo do Gestor (painel do produto: Marca, GTIN, Código do fabricante) — schema em `offerman/contrib/social/schema.py` | `shop/views/product_feed.py` (feed Google/Meta) · `shop/projections/catalog_context.commercial_identity` → `brand`/`gtin`/`mpn`/`item_condition` da PDP → JSON-LD `Product` da loja | Identidade comercial do produto. **Uma fonte para o feed e para a página**: o que o Google lê no feed e na landing page tem de concordar. ⚠️ Vazio = não informado; nem o feed nem a PDP completam com a marca da loja, porque a casa também revende (geleia St. Dalfour). |
| `enrichment` | `dict` | Rascunho: recebimento com NF-e de mercadoria de revenda (`backstage/services/purchase.py::_suggest_catalog_from_invoice` → `shop/services/product_enrichment.suggest_from_invoice`) e `manage.py fetch_product_enrichment` (Cosmos + Open Food Facts). Aceite: ação de detalhe **Revisar sugestão do GTIN** na ficha do produto no Admin (`backstage/admin/product_enrichment.py` → `product_enrichment.accept_fields`) | só o diálogo de aceite; **a loja NUNCA lê este bloco** | Sugestão de catálogo para item de REVENDA, **por campo**. Forma: `{gtin, fetched_at, sources[], fields{}, accepted{}, reference_photo?, allergens_unmapped?, notes[]}`. `fields[campo] = {value, source, fetched_at, source_ref?, detail?, alternatives?[]}` — campos possíveis: `gtin`, `name`, `brand`, `ncm`, `cest`, `fiscal_unit`, `net_weight_g`, `ingredients_text`, `allergens`, `nutrition` (por porção, convertida do valor por 100 g do OFF; sem porção declarada não há tabela). `source` ∈ `nfe` (declaração fiscal do fornecedor; `source_ref` = chave de acesso) · `cosmos` · `openfoodfacts`, **nesta ordem de autoridade**: por campo fica a fonte mais forte, e a que perde e diverge vai para `alternatives` (NCM da Cosmos ≠ NCM da nota fica visível). **A NF-e também confere o cadastro fiscal** (`shop/services/invoice_fiscal_check.check_invoice_fiscal`, no recebimento): quando o NCM ou o CEST da nota diverge de `metadata.fiscal` (ou o cadastro não tem), o `detail` do campo sugerido diz o porquê ("NCM diverge: o cadastro diz X, a nota diz Y."); a divergência de ICMS-ST (CST 60/CSOSN 500, ou CST/CSOSN de ST com `vICMSST`/`vICMSSTRet` > 0, contra o perfil que emite com CSOSN 500) não tem campo no rascunho e vira só o `OperatorAlert` `purchase_invoice_fiscal_divergence`, que também sai para NCM/CEST. Nada disso altera `metadata.fiscal`. `accepted[campo] = {value, source, fetched_at, accepted_by, accepted_at, source_ref?, replaced?}` — o campo aceito sai de `fields`; `replaced` guarda o valor que foi substituído. Destinos do aceite: `gtin`/`brand` → `metadata.social`; `ncm`/`cest`/`fiscal_unit` → `metadata.fiscal` (`cest` em qualquer perfil: é identificação da mercadoria, não tributação); `name`/`unit_weight_g`/`ingredients_text`/`nutrition_facts` → colunas do produto; `allergens` → `metadata.allergens` + `dietary_auto_filled=False`. ⚠️ **Aceite campo a campo; valor preenchido à mão nunca é sobrescrito** sem o interruptor "substituir" daquele campo. ⚠️ **Alérgeno vazio na fonte = "não curado", jamais "não contém"**: lista vazia nunca vira campo aceitável, vira nota (medido em 05/09/2026: 93% dos produtos do OFF sem alérgeno marcado TINHAM ingredientes). `allergens_unmapped` guarda o que o OFF trouxe e a lista da casa não tem (aipo, molusco, tremoço) — nunca descartado em silêncio. ⚠️ **Foto de terceiro nunca vira `image_url`**: fica em `reference_photo = {url, source, license, attribution, fetched_at}` (OFF = CC BY-SA 3.0; Cosmos = sem licença de uso declarada). A vitrine usa foto da casa. `notes[]` fala da BUSCA, não do produto: quando ninguém conhece o GTIN, "Nenhuma das fontes consultadas tem este GTIN; só a embalagem confirma", com quem foi consultado e quem ficou de fora (ex.: Cosmos sem `SHOPMAN_COSMOS_TOKEN`). A autoridade é o rótulo físico; isto é rascunho. |
| `gtin_source` | `str` | `manage.py apply_grocery_catalog` (campo `gtin_source` da tabela) | quem cura o catálogo (leitura humana; nenhum código decide por ela) | **De onde veio o GTIN, quando NÃO foi da NF-e.** Três formas: `"web, a confirmar na embalagem"` (duas fontes públicas ou mais concordando, ninguém leu o código no produto — ⚠️ fontes podem errar juntas) e `"embalagem, dono, <data>"` (lido na embalagem: a fonte que decide), e `"embalagem, <usuário>, <data>"`, gravado pelo Catálogo do Gestor quando alguém corrige um GTIN que a SEFAZ recusou. Ausente = o GTIN veio da NF-e de compra. ⚠️ **Decide o GTIN da NFC-e** (`shop/services/fiscal._trusted_gtin` → `codigo_barras_comercial`/`codigo_barras_tributavel` da Focus): a SEFAZ confere o GTIN no Cadastro Centralizado (rejeições 890/894), então só vai para a nota GTIN com dígito verificador válido e `gtin_source` ausente ou que NÃO comece com `"web"`. GTIN da web sai `"SEM GTIN"` até alguém ler a embalagem. Produto com `gtin_nf_rejected` também sai `"SEM GTIN"`, qualquer que seja a fonte. |
| `gtin_nf_rejected` | `dict` `{at, code, reason, gtin, order_ref}` | `shop/services/fiscal.mark_gtin_rejected`, chamado por `shop/handlers/fiscal.NFCeEmitHandler._reemit_without_rejected_gtin` quando a SEFAZ rejeita a NFC-e por GTIN (`fiscal.SEFAZ_GTIN_REJECTION_CODES`: 611, 612, 882, 884–887, 890–897) | `shop/services/fiscal._trusted_gtin` (presente = a nota sai `"SEM GTIN"`) | **A SEFAZ já recusou o GTIN deste produto numa nota.** Decisão do dono (24/09/2026): o GTIN nunca trava a venda — a nota que tomou a rejeição é reemitida na hora com `"SEM GTIN"`, o produto ganha esta marca e nasce um alerta `fiscal_gtin_rejected`. `at` = ISO-8601 da rejeição; `code` = cStat da SEFAZ (`"890"`); `reason` = `mensagem_sefaz` (até 500 caracteres); `gtin` = o código recusado; `order_ref` = o pedido da nota; `confirmed_at`/`confirmed_by` = quem tocou em **"Manter sem GTIN na nota"** no Catálogo do Gestor e quando (a marca fica e a nota segue sem GTIN). ⚠️ **Só sai à mão, pelo Catálogo do Gestor** (`backstage/services/catalog._settle_rejected_gtin`): salvar um `social.gtin` DIFERENTE do recusado apaga a chave e grava `gtin_source = "embalagem, <usuário>, <data>"`; salvar o mesmo código não apaga. Os dois gestos fecham o alerta daquele produto (um alerta por produto, marcador terminado em `:sku=<SKU>`). O detalhe do produto expõe a marca em `gtin_rejected`. |
| `kit` | `bool` | `manage.py apply_grocery_catalog` (caixas presente, tabela `GIFT_BOXES`; o `seed` chama a mesma função) | `apply_grocery_catalog._apply_gift_box` (portão da venda) · leitura humana no catálogo | **O produto é um kit montado na casa** (caixa presente: pães e, às vezes, geleia, antepasto, suco, vinho — decisão do dono, 24/09/2026), com **preço próprio** no catálogo (montagem, embalagem especial). A composição mora em `offerman.ProductComponent` (`parent` = o kit), não aqui. Na NFC-e o kit sai **aberto** (`shop/services/fiscal._kit_lines`), a partir do preço cheio da linha (`meta._list_q`, senão `unit_price_q`, × qty): **(a) ágio** — preço do kit > soma avulsa (`base_price_q × qty` de cada item) e o kit declara a embalagem (`kit_packaging`): cada item sai pelo preço avulso e a DIFERENÇA sai na linha da embalagem; **(b) desconto** — soma avulsa ≥ preço do kit, ou kit sem embalagem: **sem linha de caixa**, o preço do kit é rateado entre os itens proporcional ao avulso (rateio igual se todos forem zero). O desconto da venda sobre o kit (cobrado `line_total_q` < preço cheio) rateia entre TODAS as linhas, embalagem inclusa; resto de centavos na última linha — a soma fecha o total cobrado. Montagem é serviço embutido no valor da mercadoria: no Simples a caixa é venda de mercadoria e NFC-e não tem ISS. Cada linha leva fiscal e GTIN do componente e `meta.kit = {sku, name, qty}` da linha de origem. A abertura vale para qualquer produto com componentes, inclusive os pacotes de N unidades do mesmo pão (`BRBB2` sai como "2 × Brioche Burger Bun"). **Kit sem mercadoria na composição (só a caixa) não vende**: `is_sellable=False` no produto e na listagem até o dono definir (o comando não religa; é passo do gestor). Ausente = produto comum. |
| `kit_packaging` | `bool` | `manage.py apply_grocery_catalog` (`_ensure_packaging`: `<SKU>-EMB`, "Caixa Presente <nome> (embalagem)") | `shop/services/fiscal._kit_lines` (recebe o ágio) | **A caixa física do kit**, componente declarado dele e **item de estoque limitado** (dono, 24/09): cadastro de compra do mesmo SKU (`buyman.Material`, entra pelo Compras como embalagem), saldo em unidades, `availability_policy=stock_only`. Entra na disponibilidade do kit como qualquer componente (kit disponível = mínimo dos componentes; componente não precisa estar listado — `availability._dentro_do_kit` só perdoa a ausência na listagem) e na reserva/baixa da venda: **sem caixa, kit indisponível**. Nasce com saldo ZERO na `vitrine` (sem nenhum `Quant` o Stockman a trataria como não rastreada, sempre disponível); o seed recebe 10 de cada. **Não vendável avulsa**: sem listagem em canal nenhum; `is_sellable` fica ligado porque é a chave que o Stockman lê (desligado, a caixa contaria como pausada e derrubaria o kit). `base_price_q=0`: o valor dela na nota é a diferença. Fiscal: perfil `standard` (sem ST; a embalagem é da casa), sem GTIN, NCM por material, configurável por kit (`GiftBox.packaging_ncm`): **4819.20.00** caixa dobrável de papel/cartão não ondulado (padrão), 4819.10.00 papel/cartão ondulado, 4602.19.00 cesta de vime. |
| `derived_from` | `dict` | `shop.services.derived_provenance` (via as três derivações e `record_manual_audit`) | `backstage.projections.product_promise`, `shop.services.unit_weight_from_recipe` (sentinela de escrita) | **De qual versão da ficha veio cada coisa que o catálogo mostra** (WP-FICHA-DE-PRODUTO-E-PROMESSA bloco C). Um carimbo por fato — `nutrition`, `dietary`, `unit_weight` — no formato `{source, recipe_ref, version_ref, by, at}`. Ver a tabela abaixo. |
| `running_low_percent` | `int` (0 a 100) | Catálogo do Gestor (painel do produto: "Avisar que está acabando (%)", `backstage/services/catalog._apply_labelling`; vazio apaga, fora de 0 a 100 é recusado) | `shop/services/running_low.percents_for` → botão do produto do PDV e card da Cozinha | **A porcentagem PRÓPRIA do SKU que diz quando ele está acabando** (DEV-2026-077). Ausente = o padrão da loja, `Shop.defaults["running_low"]["percent"]` (regra, referência e arredondamento descritos lá). Existe porque há pães de que a casa faz poucas unidades: um mesmo número fixo seria "sempre" para um e "última bandeja" para outro. |
| `remote_paused_by_rule` | `list[str]` (refs de listagem) | `shop/services/sku_records.withdraw_from_remote_channels` (Catálogo do Gestor ao marcar "Vendido por peso"; `sync_sale_listings` quando o item perde a venda remota) | `shop/services/sku_records.restore_remote_channels` (ao desmarcar "Vendido por peso") | **Os canais remotos que a regra pausou e que voltam quando ela deixa de valer** (beta 05/11/2026, GES-02). A regra "por peso é só no balcão" (`sells_remotely`) PAUSA o `ListingItem` da Loja online, do iFood e do WhatsApp (`is_published=False`, `is_sellable=False`), nunca apaga: o preço por canal e a decisão de publicar são da gerente. Só entram os canais que estavam vendendo; o que já estava pausado à mão continua pausado na volta. Ausente = nada a religar. |
| `concierge_default_for` | `list[str]` | `manage.py concierge_keywords --write`, a partir de `default_for` na proposta aprovada (`storefront/concierge/keywords_proposal.json`); o `seed` chama o mesmo comando | `storefront/concierge/intents._house_default` (dentro de `read_cart_item`: o leitor da Nice e a sacola do caminho de hoje) | **O nome curto que, dito SOZINHO, quer dizer este produto** entre os vários que o levam. Decisão do dono, 30/11/2026: "baguete" é a Baguette de Tradition (`["baguete"]` no TRADI). Vale só quando o que o cliente disse é exatamente o nome curto (comparado como se ouve: "baguetes" também); com o que distingue ("baguete de gergelim", "mini baguete") vale o que ele disse. Mais de um produto com a mesma marca entre os achados = nenhum escolhido (a Nice pergunta qual). O resumo antes de fechar mostra o nome inteiro, para o cliente corrigir. |

### `Product.metadata["derived_from"][<fato>]`

Os fatos são `nutrition` (tabela nutricional + lista de ingredientes),
`dietary` (alérgenos + dieta) e `unit_weight` (peso da peça).

| Chave | Tipo | Descrição |
|-------|------|-----------|
| `source` | `string` | `recipe` = o sistema derivou da ficha \| `manual` = alguém conferiu à mão e assinou. Fato com valor publicado e **sem carimbo nenhum** é reportado como origem não registrada (`needs_audit`), nunca como derivado. |
| `recipe_ref` | `string` | `Recipe.ref` de onde veio. Vazio em produto sem ficha ativa. |
| `version_ref` | `string` | `Recipe.meta["version_ref"]` no momento do carimbo. **Vencido é comparação exata** contra o `version_ref` atual da ficha: sem limiar, sem tolerância, sem data. `""` = ficha nunca publicada pelo inventário; ali a defasagem é indetectável e a leitura marca `is_versioned=False` em vez de mostrar "em dia". |
| `by` | `string` | Quem assinou a conferência manual. Vazio em `source="recipe"` (não há autor humano). Conferência manual **sempre** tem autor — `record_manual_audit` recusa assinatura vazia, porque conferência anônima é indistinguível de nenhuma conferência. |
| `at` | `string` (ISO) | Quando o carimbo foi escrito: a derivação, em `recipe`; a conferência, em `manual`. |
| `note` | `string` | Só em `manual`, opcional: o que quem assinou quis dizer do número ("Peso garantido; sai em média 550 g."). A Promessa o mostra. |
| `value` | escalar | Só em `unit_weight`: o número que a derivação deixou no campo. Campo diferente disto = alguém editou depois, e a edição vence — sem esta chave, corrigir o peso no Admin seria revertido calado no próximo save da ficha. Fatos compostos (`nutrition`, `dietary`) não a usam: eles têm o próprio sentinela dentro do valor (`auto_filled` / `dietary_auto_filled`). |

⚠️ **O carimbo de `unit_weight` é o sentinela de escrita do peso.** `unit_weight_g`
só é (re)gravado quando o campo está vazio ou o carimbo diz `source="recipe"`.
Peso com valor e sem carimbo é peso que alguém digitou — hoje é todo o catálogo —
e ele nunca é sobrescrito: a divergência aparece na leitura da promessa
(`expected_value` / `diverges`), que é o oposto de mudar calado o número que o
cliente lê.

---

## Collection.metadata

Apresentação padrão da categoria, consumida pelas superfícies (card de produto
sem foto e chips de categoria).

**Campo**: `Collection.metadata` (JSONField, `shopman/offerman/models/collection.py`).

| Chave | Tipo | Escrito por | Lido por | Descrição |
|-------|------|-------------|----------|-----------|
| `color` | `str` hex | seed/admin (Offerman) | projections de catálogo → superfícies Nuxt | Cor da categoria na paleta NB do brand sheet. Fundo do card-fallback de produto sem foto; tints derivam na superfície (`color-mix`). |
| `icon` | `str` | seed/admin (Offerman) | projections de catálogo → superfícies Nuxt | Nome de ícone Lucide (set que as superfícies já carregam via `@nuxt/icon`). Ícone genérico do card-fallback, acima do SKU. |

---

## buyman.Material.metadata

Perfil do insumo (nutrição TACO/USDA por 100 g, alergênicos, `diet`,
`density_g_per_ml` para líquidos — escritos pelo seed a partir de
`INGREDIENT_PROFILES`) mais o vínculo comercial:

| Chave | Tipo | Escrito por | Lido por | Descrição |
|-------|------|-------------|----------|-----------|
| `supplier` | `str` ref | seed/admin (Buyman) | telas de compra/custo | Fornecedor preferencial (`Supplier.ref`) — dado real do dono (26/08). Preço NÃO mora aqui: custo por par é `SupplierMaterialCost`, aguardando a revisão de preços. |
| `brand` | `str` | seed/admin (Buyman) | telas de compra | Marca praticada (ex.: "Foricher", "President"). |
| `label` | `str` | seed · migração `backstage.0132` | `material_profiles_for` (`backstage/services/recipe_book.py`), para o `RecipeItem.meta.label` de linha nova | Nome que o **cliente** lê no texto de ingredientes, quando não é o nome interno: a Anaconda é "Farinha de trigo premium" na casa e "Farinha de trigo" no rótulo. Ausente: vale `Material.name`. |
| `label_before` | `str` | migração `backstage.0132` | o reverse da mesma migração | Marca de que o `label` acima veio da migração. Sempre `""`: antes não havia. |
| `gtin` | `str` | aceite humano do rascunho de enriquecimento/admin (Buyman) | `shop/services/sku_records.start_selling` · `shop/adapters/purchase_invoice_nfe._material_by_catalog_gtin` | Código de barras da embalagem do **material**, não da oferta/custo do fornecedor. O Material é a identidade comprável; marca ou embalagem diferente é outro SKU. Vai para `Product.metadata.social.gtin` quando o item passa a ser vendido ("Permitir revenda"), e casa a linha da NF-e sem de-para (sugestão pelo código, junto com o `social.gtin` do produto do mesmo SKU). |
| `ncm` | `str` | admin (Buyman) | `shop/services/sku_records.start_selling` | NCM da nota do fornecedor. Vira `Product.metadata.fiscal` (perfil `standard`) ao ligar a venda. |
| `cest` | `str` 7 dígitos | aceite humano do rascunho | curadoria/auditoria do item comprado | Identificação CEST declarada pela fonte. Não muda perfil tributário e não é aplicada automaticamente. |
| `fiscal_unit` | `str` | aceite humano do rascunho | curadoria/auditoria do item comprado | Unidade tributável declarada na NF-e. Não altera `Material.unit` nem conversão de compra. |
| `net_weight_g` | `int > 0` | aceite humano do rascunho | curadoria do item comprado | Peso líquido declarado pela fonte, informativo. Não cria `MaterialConversion`. |
| `ingredients_text` | `str` | aceite humano do rascunho | curadoria do perfil do insumo | Ingredientes declarados pela fonte, preservados para conferência do rótulo. |
| `allergens` | `list[str]` | seed/admin · aceite humano do rascunho | `dietary_from_recipe` (sobrepõe o snapshot da linha por campo) · publicação de ficha | Alérgenos que o insumo contém. Aceitar reabre a derivação dos produtos cujas fichas usam o material, inclusive em subficha; a receita não é reescrita e uma folha sem `diet` continua bloqueando toda a derivação. Vazio da fonte nunca é aceito como “não contém”. |
| `allergens_note` | `str` | seed · migração `backstage.0125` | quem confere o rótulo | Por que o alérgeno está declarado sem prova do rótulo (ex.: soja dos chocolates, por precaução). Sai quando o rótulo for lido. |
| `nutrition` | `dict` | seed/admin · aceite humano do rascunho | publicação de ficha/curadoria | Perfil nutricional do insumo; o rascunho preserva fonte e aceite antes de gravar. |
| `enrichment` | `dict` | recebimento com NF-e · `manage.py fetch_material_enrichment --stage` | ação **Revisar sugestão do GTIN** na ficha do Material · `manage.py audit_material_enrichment` | Rascunho por campo com a mesma forma e proveniência de `Product.metadata.enrichment`: `{gtin, fetched_at, sources[], fields{}, accepted{}, reference_photo?, allergens_unmapped?, notes[]}`. A NF-e prepara GTIN/NCM/CEST/unidade; Cosmos e Open Food Facts completam o rascunho. Nada altera o Material sem aceite humano campo a campo; valor existente exige “substituir”. Foto de terceiro permanece apenas `reference_photo`. |
| `image_url` | `str` URL | admin (Buyman) | `shop/services/sku_records.start_selling` | Foto de referência. Com ela o item entra também nos canais remotos; sem ela, só no PDV. |
| `opens_into` | `{sku: str, quantity: str decimal, shelf_life_days?: int}` | Compras → painel do item → "Quando aberto, vira" (`backstage/services/purchase.set_opening`) · `manage.py apply_grocery_catalog` (tabela `OPENINGS`) | `shop/services/package_opening.py` (fechamento da fornada e guardrail de insumo) | **A embalagem se abre em outro insumo.** O tablete de manteiga 200 g (`un`, que também se revende) abre em `quantity` (0.200) do insumo `sku` (`MANTEIGA-COM-SAL`, `kg`), que é o que a ficha usa. A produção abre UMA embalagem por vez, só quando o aberto não basta, e nunca da vitrine. `shelf_life_days` = validade depois de aberta (vira lote do aberto, sem passar da validade da embalagem). O aberto não tem cadastro de venda: a revenda nunca o vende. |
| `alt_suppliers` | `list[str]` | seed/admin (Buyman) | telas de compra | Fornecedores alternativos (ex.: Anaconda para as farinhas Embramex). |
| `uncounted` | `true` | Admin do insumo (Buyman), seed, `shop/0160` | Só por `is_uncounted` e `uncounted_material_skus` (`shop/services/receiving_position.py`): conta do lote, `InventoryAvailabilityBackend` (ajuste, sugestão aceita, abrir, fechar), sugestão do dia, Preparação, venda do feito na hora, custo, sugestão de compra, painel do Compras, Contagem e prontidão | **A casa não compra nem conta este insumo** (a água do filtro, o levain líquido). Não falta, não sai do estoque, não se sugere comprar e custa zero, com custo declarado e não lacuna. Ausente ou outro valor: insumo comum. As linhas `requirement` do lote seguem com ele. |
| `supplier_note` | `str` | seed | telas de compra | Nota quando não há fornecedor (ex.: "produção própria (jambon blanc da casa)"). |

### Escopo `purchase` — reposição e solicitação

Lidas por `_purchase_meta()` em `shopman/backstage/projections/purchase.py`, que
achata `metadata` com `metadata["purchase"]` (a forma aninhada vence).

| Chave | Tipo | Escrito por | Lido por | Descrição |
|-------|------|-------------|----------|-----------|
| `purchase.category` | `str` | seed/admin | projection do Compras (aba Base, Contagem) | Agrupador da tela. Ausente = "Insumos". |
| `purchase.min_stock` | `str` decimal | `set_min_stock` (`backstage/services/purchase.py`), seed/admin | `_material_projection` | **Estoque mínimo declarado.** Sem ele o alvo de reposição cai para `daily_use * replenish_at`, que é **zero quando não há consumo medido** — e aí `suggestedQty` é zero para sempre e o insumo nunca vira pedido. Declarar o mínimo é o que destrava o insumo sem histórico de produção. Apagar a chave (não gravar `0`) devolve o insumo ao cálculo por consumo. Aceita `minStock` na leitura, por compatibilidade de entrada. |
| `purchase.eans` | `list[str]` (GTIN-8/12/13/14, dígito verificador conferido) | `_learn_material_eans` em `confirm_receipt` (`backstage/services/purchase.py`): o EAN lido na embalagem (`scannedEan` da linha, "Ler EAN") e os da nota (`invoiceEan`, `invoicePackageEan`) de toda linha confirmada | `_material_projection` (`eans`); "Ler EAN" do Receber (`presentation/scanning.ts`) | **Os códigos de barras que já chegaram com este insumo e foram conferidos.** Só acrescenta (sem duplicar, na ordem em que apareceram); quem confirma o item é a fonte. É o que permite à câmera do recebimento achar o item da caixa sem a nota dizer. |
| `purchase.request_status` | `str` | `send_purchase_request` | projection (`purchaseRequestStatuses`) | Só `sent` ("Aguardando entrega"): pedido em aberto, e enquanto ele existe o insumo não é pedido de novo (409 `purchase_request_open`). Ausente = `review`. Não há model de solicitação: o estado mora aqui. **Encerrado** pelo recebimento do insumo (`confirm_receipt`) ou por `cancel_purchase_request`, que apagam TODAS as chaves `purchase.request_*` — pedido encerrado não deixa resto no metadata; o despacho segue registrado na directive `notification.send`. |
| `purchase.request_status_at` | `str` ISO 8601 | `send_purchase_request` | auditoria | Quando o pedido foi enviado. |
| `purchase.internal_requests` | `list[{work_order_ref: str, quantity: str decimal, unit: str, product: str, requested_by: str username, requested_by_name: str, requested_at: str ISO, status: "open"\|"ordered"\|"received", status_at: str ISO}]` | `request_purchase_from_production` (`backstage/services/purchase.py`), pelo "Solicitar ao Compras" da falta de insumo na Produção (`POST /api/v1/backstage/production/purchase-request/`); `send_purchase_request` (`open`→`ordered`); `cancel_purchase_request` (`ordered`→`open`); recebimento (`confirm_receipt`, `open`/`ordered`→`received`) | `_internal_requests` em `backstage/projections/purchase.py` (`Material.internalRequests` e piso de `suggestedQty`); `_purchase_status` da Central (`projections/hub_queue.py`) | **Solicitação de compra interna** (decisão do dono, 26/11/2026; #3664): quem não opera o Compras não pede ao fornecedor, deixa aqui o que faltou para um lote. Uma por (insumo, lote) enquanto `open`: pedir de novo atualiza quantidade e autor. No lote avulso recusado não há lote (`work_order_ref: ""`), e é uma por (insumo, produto). `quantity` é a falta medida pela recusa (a bruta, na unidade do estoque), assinada pelo servidor; o cliente não a escolhe. Enquanto `open` ou `ordered` (até o insumo chegar), o insumo fica no "Comprar" com pelo menos essa quantidade, e com o pedido enviado aparece "Aguardando entrega"; só enquanto `open` aparece a linha "Diofer pediu às 14h05: falta 300 g para o lote de Brioche." (primeiro nome). Escrita sempre com `select_for_update` no `Material` (dois tablets pedindo ao mesmo tempo não se apagam; o envio e o recebimento também travam a linha). Não começa com `request_`, então o encerramento do pedido não a apaga; guarda as 10 últimas `received` para auditoria. |
| `purchase.request_ref` | `str` | `_queue_supplier_purchase_request` | auditoria | Ref da solicitação despachada ao fornecedor. |
| `purchase.request_supplier_ref` | `str` ref | `_queue_supplier_purchase_request` | auditoria | Fornecedor que recebeu o pedido (`Supplier.ref`). |
| `purchase.request_channel` | `str` | `_queue_supplier_purchase_request` | auditoria | Canal do despacho (`email`/`sms`/`whatsapp`/`console`). |
| `purchase.request_recipient` | `str` | `_queue_supplier_purchase_request` | auditoria | Endereço/telefone que recebeu. |
| `purchase.request_contact_name` | `str` | `_queue_supplier_purchase_request` | auditoria | Nome da pessoa (`SupplierContact`) a quem o pedido foi endereçado. Vazio = caiu na central da empresa, e a mensagem cumprimentou a casa, não uma pessoa. |
| `purchase.cost_origin` | `{<supplier.ref>: {kind: "invoice" \| "quote" \| "typed", date: str ISO, cost_q: int, invoice_key?: str, source?: str}}` | Compras: recebimento, custo avulso e tabela do fornecedor (`services/purchase._remember_cost_origin`); `manage.py apply_grocery_catalog` (tabela `SUPPLIER_COSTS`, só onde falta) | tela de custos do Compras (`projections/purchase.cost_origins`) | **De onde veio e de quando é o preço** gravado em `SupplierMaterialCost`, um por fornecedor. `cost_q` é o valor a que a origem se refere: diferente do custo atual, a tela diz que a origem é de outro preço. `date` traz só `AAAA-MM` quando a nota não disse o dia. O mesmo resumo vai para o `history_change_reason` do custo. |
| `purchase.request_dedupe_key` | `str` | `_queue_supplier_purchase_request` | `create_deduped` | Chave de idempotência da directive de notificação; inclui o `cost_q` para que mudança de preço gere novo pedido. |

---

## Regras de Governança

1. **Toda nova chave** em qualquer JSONField deve ser adicionada a este documento antes do merge.
2. **CommitService** é o único caminho Session.data → Order.data. A lista de chaves é explícita em `_do_commit()`.
3. **Handlers** escrevem apenas nas chaves documentadas na sua seção.
4. **Nenhum handler lê chave de outro handler** sem contrato documentado aqui.
5. **Nome da chave**: snake_case, descritivo, sem prefixo redundante (ex: `origin_channel`, não `session_origin_channel`).
6. **Tipo**: consistente. Valores monetários sempre `_q` (int centavos). Datas sempre ISO string.
7. **CommitService propaga exatamente estas chaves**: `customer`, `fulfillment_type`, `delivery_address`, `delivery_address_structured`, `delivery_date`, `delivery_time_slot`, `order_notes`, `origin_channel`, `payment`, `delivery_fee_q`. Mais `is_preorder` (computado).
8. **Order.snapshot é imutável**. Nunca editar após o commit. Contém `items`, `data`, `pricing`, `rev`.
9. **Directive.payload varia por topic**. Cada handler documenta as chaves que lê e escreve na sua seção acima.
10. **Channel.config usa ChannelConfig dataclass**. Chaves fora do schema devem ser documentadas na seção "Chaves fora do ChannelConfig schema".

---

## WorkOrderItem.meta (linha `consumption`)

| Chave | Tipo | Escrito por | Lido por | Descrição |
|-------|------|-------------|----------|-----------|
| `from_preparos` | `dict[sku, string Decimal]` | `shop/services/production_needs.py`, pelo `consumed` do `finish_work_order` | `backstage.services.production` (pergunta "é a mesma massa?") | Quanto da linha entrou pela ficha de cada preparo que não estava em estoque (`{"MASSA-CAMPAGNE": "2100.000", "LEVAIN": "100.000"}`). Conta a cadeia inteira: os valores não se somam. Ausente quando nada se desdobrou. |

## WorkOrder.meta

Contexto operacional de produção mantido fora do core Craftsman.

| Chave | Tipo | Escrito por | Lido por | Descrição |
|-------|------|-------------|----------|-----------|
| `committed_order_refs` | `list[string]` | `shop.handlers.production_order_sync` | Backstage produção/pedidos projections | Pedidos que comprometem quantidade do SKU produzido por esta WorkOrder. Espelho operacional de `Order.data.awaiting_wo_refs`; a métrica de produção é a soma de itens, não a contagem de pedidos. |
| `steps_progress` | `int` | Ninguém no backstage (o escritor `CraftExecution.advance_step` segue no Core, sem chamador de superfície desde a decisão de 16/09/2026: a aba Produção tem uma ação só, Continuar) | Ninguém | Ponteiro manual de passo, 1-based. Legado em ordens antigas; não é lido por projection. |
| ~~`quality`~~ | — | **REMOVIDA (ADR-017, 2026-08-13)** | — | A qualidade da fornada não é mais armazenada: é DERIVADA das linhas de OUTPUT (`WorkOrderItem.quality_grade_ref`, colunas reais, não meta). Consumidores usam `shop.services.quality.derived_quality/output_partition`. Hierarquia = `QualityGrade.rank` (catálogo). A migração `shop/0014` traduziu os dados antigos (pt→en). |
| ~~`batch_ref`/`batch_quantity`/`expiry_date`~~ | — | **REMOVIDAS (ADR-017 §5, 2026-08-13)** | — | O lote sai da LINHA de OUTPUT (`WorkOrderItem.batch_ref`), um `Batch` por linha — a fórmula no meta só admitia um lote por ordem. Validade vive em `Batch.expiry_date`; grupo com desconto congela `Batch.nonconformity_percent`/`_reason`. |
| `formula_basis` | `dict` | `backstage.services.production.plan_basis`, via `planning_meta` do `apply_planned` (WP-F17); gravado por `set_planned_quantity` | projeção do card (`suggested_qty`), "Por quê" do Planejamento, B.I. | O porquê do ÚLTIMO plano do lote, em todo plano (manual ou como sugerido): `date`, `output_sku`, `recipe_ref`, `planned_quantity`, `source` (`manual`/`suggested`), `suggested_quantity` (`""` sem sugestão na data) e, com sugestão, `projected` + `committed` + `margin` (= `suggested_quantity`), `confidence`, `sample_size`, `as_suggested`. Só texto JSON (nada de `Decimal`/`date` cru). O histórico (append) é o dos eventos: cada plano leva o seu em `WorkOrderEvent.payload.attempt.planning_meta.formula_basis`. Lote planejado antes do WP-F17 pode ter o formato antigo (basis cru da fórmula com `accepted_quantity`, só no caminho sugerido). |
| `consolidated_work_order_refs` | `list[string]` | `set_planned_quantity` | auditoria | Refs de WOs planned duplicadas consolidadas nesta. |
| `_recipe_snapshot` | `dict` | Core (`CraftPlanning.plan`) | Core (`finish`), B.I. | BOM congelada no plan — **gerida pelo Core, nunca editar**. Carrega `version_ref` (`"<ref>@<n>"`, copiado de `Recipe.meta["version_ref"]`, vazio para ficha nunca publicada pelo inventário) para o B.I. cruzar fornada × versão da receita (ADR-027). Lido por versão em `backstage/services/closing.aggregate_by_version` (fechamento: `DayClosing.data["production_by_version"]`; inventário: `RecipeEntryDetailProjection.usage`). |
| `another_dough_confirmed` | `dict` | `backstage.services.production` (`apply_start`, `apply_finish`, lote avulso) | a própria pergunta (uma vez por lote); fato para o B.I. da Produção | Quem disse "é outra massa" quando os insumos deste preparo já tinham saído com um lote fechado nas últimas 24 h: `{lots: [ref], items: [{sku, quantity, unit}], action: "start" \| "finish" \| "quick_finish", by, at}`. `items` é o que já tinha saído, somado por insumo. Ausente quando ninguém perguntou. |
| `stock_consumed_at` | `string` (ISO 8601) | `craftsman/contrib/stockman/handlers` (`_handle_finished`), `config/.../seed.py` | `sweep_unrealized_production` | Instante em que a perna de INSUMO do ledger fechou. Ausente numa WO `finished` = o consumo não rodou. O `seed` grava `FINISHED` direto no banco (sem passar pelo handler) e por isso **carimba os dois na mão** — sem o carimbo o sweeper reconsumia a história inteira. |
| `stock_realized_at` | `string` (ISO 8601) | `craftsman/contrib/stockman/handlers` (`_handle_finished`), `config/.../seed.py` | `sweep_unrealized_production` | Instante em que a perna de OUTPUT do ledger fechou (realize + write-off de rendimento). Ausente numa WO `finished` = a fornada não entrou no estoque. |
| `cost_snapshot` | `dict` | `shop/handlers/production_cost.py` (receiver de `production_changed`, `action=finished`; conta em `shop/adapters/cost.work_order_cost_snapshot`) e, quando o receiver falhou, a rede de segurança `_ensure_cost_frozen` do finish (`shop/services/production.py`, roda também no replay idempotente) | B.I. (margem por fornada) | **Custo congelado** da fornada (ADR-023 §3): gravado UMA vez no `finish`, nunca reescrito (nem por correção de qualidade, nem por preço novo no Compras). Chaves: `frozen_at` (ISO 8601); `total_q` (int centavos, soma dos `cost_q` das linhas, ou `null` se houver lacuna); `unit_cost_q` (int, `total_q` ÷ `output_quantity` arredondado meio para cima, ou `null`); `output_quantity` (string decimal, soma das linhas OUTPUT); `lines` (lista por linha CONSUMPTION do ledger: `sku`, `quantity` e `unit` como consumidos, e `unit_cost` (string decimal, centavos por `unit`) + `cost_q` (int, a linha arredondada ao centavo, meio para cima), OU `gap` com o motivo); `gaps` (lista de motivos, vazia quando completo). ⚠️ Lacuna nunca vira zero: `total_q` fica `null`. Fornada anterior a 11/11/2026 não tem a chave (sem custo retroativo). |
| `unfinished_alerted_at` | `string` (ISO 8601) | `shop/handlers/production_alerts.py` (`check_unfinished_started_orders`) | idem (guarda de idempotência) | Carimbo do alerta `production_unfinished`: WO `started` com `target_date` vencida alerta UMA vez por WO (o operador decide: concluir tarde ou void) — dedup por janela re-alertaria todo turno até alguém agir. |

> **Escrever a perna e carimbar o marcador acontecem sob a MESMA trava**
> (`_leg_lock`, `select_for_update` na WorkOrder), e o carimbo vem ANTES da
> escrita, na mesma transação. Ler o marcador fora da trava é atalho, nunca
> decisão: dois fechamentos simultâneos com a mesma chave de idempotência
> passavam pela janela entre o COMMIT da WorkOrder e o carimbo e creditavam a
> vitrine em dobro.
>
> **Os dois marcadores acima são o guarda do sweeper, não decoração.**
> `_handle_finished` **não é idempotente** — o `realize` credita o `actual`
> cheio, independente do saldo planejado, então re-executar sem consultar o
> marcador credita a vitrine **em dobro**. São dois (e não um) porque a falha
> típica é parcial: o insumo baixa antes do `try` do output, então re-rodar o
> handler inteiro consumiria o insumo duas vezes para consertar a vitrine uma.
> A migração `craftsman/0005` carimbou o histórico como já realizado, para o
> primeiro ciclo do sweeper não reprocessar tudo que existia antes deles.

## Recipe.meta

| Chave | Tipo | Escrito por | Lido por | Descrição |
|-------|------|-------------|----------|-----------|
| ~~`steps`~~ | — | **REMOVIDA (30/09/2026)** | — | Esta linha descrevia passos com `target_seconds` "lidos pelo KDS de produção", e nada disso existia: nenhum código escrevia `meta["steps"]`, o KDS não lê receita, e o único leitor (`build_recipe_snapshot`) só copiava. As etapas moram no campo `Recipe.steps` (seção abaixo); o snapshot da fornada lê só dele. |
| `max_started_minutes` | `int` | seed/admin de receitas | alertas/KDS produção | Tempo alvo total para WO em produção antes de atraso. Ausente = `production.alerts.default_max_started_minutes`. |
| `capacity_per_day` | `int` | seed/admin de receitas | dashboard/relatórios | Capacidade diária nominal da receita. |
| `production_lifecycle` | `string` | admin de receitas (contrib Unfold, campo provider-driven) | `dispatch_production` (`shop/production_lifecycle.py`) | Variante de lifecycle do orquestrador: `standard` (default, chave omitida) \| `forecast` \| `subcontract` (ADR-007). O campo só existe porque `CRAFTSMAN["PRODUCTION_LIFECYCLE_PROVIDER"]` aponta para `production_lifecycle_choices()` do orquestrador — pacote standalone não o renderiza. |
| `requires_batch_tracking` | `bool` | admin de receitas (contrib Unfold) | `backstage.services.production` | Cria lote ao concluir a produção. |
| `shelf_life_days` | `int` | admin de receitas (contrib Unfold) | `backstage.services.production` | Validade do lote produzido, em dias. |
| `output_unit` | `string` | seed (pré-preparo), `publish_version` (inventário) | `Recipe._validate_mass_balance` | Unidade declarada da saída quando o SKU não está no catálogo (ADR-024 §R4: declarar, nunca deduzir). Liga o invariante de massa da ficha. |
| `version_ref` | `string` | `craftsman.services.recipe_book.publish_version` | projections do inventário (`execution_in_sync`), `CraftPlanning.plan` (copia para o snapshot da WO) | `"<entry.ref>@<n>"`: a `RecipeVersion` que escreveu esta ficha por último (ADR-027). Ausente = ficha nunca publicada pelo inventário (só seed/Admin). |
| `mixer_loss_g` | `Decimal` (string) | seed/admin de receitas | `craftsman.services.yield_margin.mixer_loss_g_for` (via `craft.needs(..., yield_margin=True)`) | Filme de massa que fica na bacia da masseira, em gramas — **fixa por fornada**, não por peça. Ausente = `CRAFTSMAN["MIXER_LOSS_G"]` (150 g, **estimativa não auditada**). ⚠️ Chute cadastrado com prazo: o passo seguinte é o sistema aprender a perda real por ficha a partir do ledger (produzido menos consumido). Só entra na lista de separação; **nunca** no consumo do ledger. |
| `bake_loss_pct` | `Decimal` (string ou número) | ficha (Admin/inventário) | `shop.services.unit_weight_from_recipe` | Perda de forno desta ficha, em % da massa crua. Ausente = padrão da casa (`ProductionConfig.weight.default_bake_loss_pct`, hoje 12), que sai rotulado `house_default` — **estimativa nunca auditada**: o número de 12% nunca passou pela balança com a peça pronta, e não pode virar verdade silenciosa na tela. Fora de `[0, 100)` é ignorado e cai no padrão. |
| `bake_loss_source` | `string` | ficha (Admin/inventário) | idem | Espécie do número acima: `estimated` (default quando `bake_loss_pct` existe) \| `weighed`. **Só `weighed` com `bake_loss_weighed_by` E `bake_loss_weighed_at` conta como conferido** — declaração sem assinatura falha fechado e continua sendo estimativa. |
| `bake_loss_weighed_by` | `string` | ficha (Admin/inventário) | idem | Quem pesou a peça pronta. Sem ele, `weighed` não vale como conferido. |
| `bake_loss_weighed_at` | `string` (data ISO) | ficha (Admin/inventário) | idem | Quando pesou. Idem. |
| `weight_slack_pct` | `Decimal` (string ou número) | ficha (Admin/inventário) | idem | Folga de segurança sobre o assado esperado, em %. Ausente = `ProductionConfig.weight.default_slack_pct` (hoje 5). É o que faz o anunciado ser **piso**: `anunciado = ⌊assado esperado × (1 − folga)⌋`, sempre para baixo. Fora de `[0, 100)` cai no padrão. |
| ~~`made_to_order`~~ | — | **REMOVIDA (20/10/2026, `shop.0104`)** | — | A marca "ficha montada na venda" numa ficha INATIVA sobrepunha "arquivada" com "montada na venda". O modo de produção virou campo do Core, `Recipe.production_mode` (`batch` "Em lote" \| `made_to_order` "Na hora"), e `is_active` voltou a ser só vigente × arquivada. Ver ADR-040, "Modo de produção". ⚠️ Não confundir com `Product.metadata["made_to_order"]`, que é a PROMESSA ao cliente ("Preparado na hora" na sacola) e continua |
| ~~`made_to_order_marked_by`~~ | — | **REMOVIDA (20/10/2026, `shop.0104`)** | — | Proveniência da marca acima, escrita pela `shop.0102`. A `shop.0104` apaga as duas chaves de toda ficha |

## Recipe.steps / RecipeVersion.steps

Campos (não `meta`), `JSONField` de lista. Forma única, definida em
`packages/craftsman/shopman/craftsman/recipe_steps.py` (`normalize_steps`) e aplicada pelo
`clean()` das duas tabelas e no `save()` (o `Recipe.save` chama `full_clean`; o
`RecipeVersion.save` normaliza as etapas). O cofre (`import_backup`) passa pelo mesmo funil, então
backup anterior à migração restaura na forma nova. A migração `craftsman/0015`
reescreveu o que estava gravado como texto.

```
[{"name": str, "instructions"?: str, "target_seconds"?: int, "temperature_celsius"?: int | float, "note"?: str}]
```

| Chave | Tipo | Descrição |
|-------|------|-----------|
| `name` | `string` (obrigatório) | Nome da etapa: "Mistura", "Fermentação", "Forno". |
| `instructions` | `string` | O modo de fazer da etapa. Ausente quando vazio. |
| `target_seconds` | `int` > 0 | Tempo alvo da etapa, em segundos. Ausente quando não informado. **Não é o `target_seconds` do KDS** (`projections/kds.py`, SLA do chamado): mesmo nome, outro conceito. |
| `temperature_celsius` | `int` ou `float` (uma casa decimal) | Temperatura da etapa em °C (forno, massa, câmara), D19 de 01/10/2026. Opcional: só na receita que precisa. Número, nunca texto; `24.0` grava `24`; mais de uma casa decimal é recusado. Ausente quando não informada. Nenhum valor vem do rascunho `processo-das-massas-proposta-2026-09-05.md` (D20, trava em `shop/tests/test_seed_sem_processo_das_massas.py`). |
| `note` | `string` | Anotação prática da etapa. Ausente quando vazia. |

Texto puro na entrada é atalho aceito (`"Mistura"` → `{"name": "Mistura"}`); chave fora das
cinco, nome vazio, tempo que não seja inteiro positivo, temperatura que não seja número ou texto que não seja texto é recusado
apontando a etapa ("Etapa 2: ...").

- **Escrito por:** `publish_version` (copia `RecipeVersion.steps` → `Recipe.steps`, é o escritor
  da ficha pela ADR-027); a API do inventário (`backstage.services.recipe_book._steps`); o
  textarea "Etapas" do Admin, que edita só os nomes e preserva instruções, tempo, temperatura e anotação da
  etapa de mesmo nome (`recipe_steps.steps_from_names`); o seed (lista de nomes, normalizada pelo
  `clean`).
- **Lido por:** as telas do inventário de receitas no app de Produção (`/recipes/<ref>`,
  `/recipes/<ref>/edit`), via `RecipeStepProjection`; `build_recipe_snapshot`, que copia
  `Recipe.steps` para `WorkOrder.meta["_recipe_snapshot"]["production"]["steps"]`, onde **ninguém
  lê** (ordens planejadas antes da `craftsman/0015` guardam a lista de textos); e
  `data_readiness/operational.py` (só conta: `missing_steps`).
- ⚠️ **Nenhuma tela de execução lê as etapas.** KDS, Preparação (ticket de pesagem), etiqueta e
  board não mostram o modo de fazer, e `target_seconds` não liga temporizador nenhum. Levar as
  etapas ao chão de fábrica é decisão do dono, ainda aberta.

## RecipeItem.meta

| Chave | Tipo | Escrito por | Lido por | Descrição |
|-------|------|-------------|----------|-----------|
| `allergens`, `diet` | ver `craftsman/dietary.py` | seed (`INGREDIENT_PROFILES`), admin (contrib Unfold) | `shop.services.dietary_from_recipe` | Perfil dietético do insumo (ADR-008). **Preservado** pelo `publish_version` quando o SKU continua na ficha. |
| `nutrition` | `dict` | idem | `shop.services.nutrition_from_recipe` | Tabela nutricional por 100 g do insumo. Idem: preservado ao publicar. |
| `label_before` | `str` | migração `backstage.0132` | o reverse da mesma migração | O `label` que a linha tinha antes da troca de 26/12/2026 (`""` se não tinha). Só existe na linha que a migração trocou. |
| `density_g_per_ml` | `Decimal` (string) | seed/admin | `Recipe._validate_mass_balance`, nutrição, `percentages.item_grams` | Ponte volume → massa do insumo (ADR-024). |
| `role` | `string` | `publish_version` | projections do inventário | Só em item **opcional** de massa velha: `"old_dough"`. O item aponta para o próprio `output_sku` da ficha e fica fora do consumo (`is_optional=True` já é excluído do BOM). |
| `cap_pct` | `int` | `publish_version` | projections do inventário, pesagem da Preparação (`build_production_weighing` → `ticket.old_dough`), WP de saldo de massa velha | Teto de massa velha na fórmula inteira ("até X%"). A leitura do saldo do dia é WP posterior. |
| `note` | `string` | `publish_version` (de `formula.items[].note`, via `percentages._bom_items`) | Ninguém ainda | Anotação prática do ingrediente escrita na fórmula ("a farinha do bairro pede 2% mais água"). Diferente de alérgenos e nutrição, **não** é preservada da ficha anterior: a versão publicada decide se ela existe. Duas linhas do mesmo insumo somadas numa só levam as duas notas, separadas por `; `. Ausente quando a fórmula não tem nota. |

## RecipeEntry.meta

A receita do inventário (a linhagem): o que é da receita inteira, e não de uma versão, mora aqui.

| Chave | Tipo | Escrito por | Lido por | Descrição |
|-------|------|-------------|----------|-----------|
| `external_references` | `list[{title, url?, note?}]` | `backstage.services.recipe_book.patch_entry` (`PATCH recipes/<ref>/` com a lista inteira; forma em `backstage.services.recipe_external_references.validate`) | `RecipeEntryDetailProjection.external_references` (via `recipe_external_references.read`) | Fontes (D6, 01/10/2026; na tela, bloco "Fontes", D24): livro + página, vídeo, artigo. A chave segue `external_references`: `sources` colidiria com `RecipeVersion.source` (como a versão foi capturada), e na tela "Referência" é a faixa da literatura. `title` obrigatório (até 200); `url` só `http`/`https` com host (até 500); `note` até 500; no máximo 30 por receita. Chave vazia não se grava; lista vazia apaga a chave. Da receita, não da versão: a fonte vale para todas as versões. Viaja no cofre dentro do `meta` da aba `recipe_entries`. A leitura descarta link fora da forma (gravado à mão pelo Admin). Anexo de arquivo não mora aqui. |

A nota 0 a 5 por critério (D7) **não** mora em JSON: é registro próprio
(`backstage.RecipeVersionRating` + `RecipeVersionRatingScore`, critérios em
`backstage.RecipeRatingCriterion`), apontando para a versão (rascunho incluído, D24) por
`entry_ref` + `version_number`. Apagar a versão apaga as notas dela
(`recipe_ratings.forget_deleted_version`). Critérios e avaliações entram no cofre (D24): abas
`recipe_rating_criteria` (chave `name`) e `recipe_version_ratings` (chave `entry_ref` +
`version_number` + `operator_ref`, com a coluna `scores` = `{"<nome do critério>": nota}`).

## RecipeVersion.meta

Estas chaves nascem na publicação (ou no bootstrap). Versão publicada ou substituída se edita e
se apaga como qualquer registro (D11, dono, 01/10/2026: "o padeiro pode fazer o que quiser"); a
`execution_digest` não é trava, é a régua do "fora de sincronia" entre a versão e a ficha.

| Chave | Tipo | Escrito por | Lido por | Descrição |
|-------|------|-------------|----------|-----------|
| `published_by` | `string` | `craftsman.services.recipe_book.publish_version` | linha do tempo do inventário | Quem publicou (o `actor`). |
| `review` | `{by, by_name, at, formula_digest}` | `backstage.services.recipe_review.confirm` ("Está certa", `POST recipes/<ref>/versions/<n>/review/`, pede `shop.manage_production`) | `recipe_review.review_of` → cartão e versão do inventário (`review_status`/`review_label`), fila `/recipes/review`, filtro `unreviewed=1` | **Conferência por alguém da casa** (WP-RECEITAS-DA-CASA F1, 19/10/2026). `by` = username (obrigatório: conferência anônima é recusada), `by_name` = nome para a tela, `at` = ISO. `formula_digest` = sha256 de fórmula + rendimento + etapas no momento da assinatura: se a versão publicada for editada depois (D11), o estado vira `changed` ("Mudou depois da conferência") em vez de seguir "conferida". Só a versão em uso (`entry.current_version`, publicada) se confere. Ausente = não conferida. A **procedência** não é chave nova: sai de `source.kind` (`manual`/`import` = da casa, `note`/`photo` = do caderno, `ficha`/vazio = do cadastro inicial, escrito por agente). |
| `execution_digest` | `string` (sha256 hex) | `publish_version` (da ficha que acabou de escrever), `bootstrap_entry_from_recipe` (da ficha lida) | `craftsman.services.recipe_book.execution_in_sync` → `RecipeEntryDetailProjection.execution_in_sync` | Impressão digital do que a ficha manda produzir (`execution_digest`: `output_sku`, `batch_size`, `steps` (etapa só com `name` entra como o nome, para a digital anterior à `craftsman/0015` seguir valendo) e itens `input_sku`/`quantity`/`unit`/`is_optional`, sem ordem). Fica de fora o que se edita à mão por direito: nome, `Recipe.meta` e `RecipeItem.meta`. Ausente = versão publicada antes de 30/09/2026: a sincronia fala só pelo `version_ref` até a próxima publicação. |

## RecipeVersion.formula / .origin / .source

Schema completo em [RECIPE-INVENTORY-PLAN §3](../plans/completed/RECIPE-INVENTORY-PLAN.md). Resumo:
`formula = {anchor: {kind: flour|total|ingredient, sku?}, basis_g, standardized, items: [{sku, name,
role, quantity, unit, note?, grams_per_unit?, density_g_per_ml?}], parts: [{sku, entry_ref, kind:
preferment|autolyse|soaker|old_dough, flour_pct?, quantity?, unit?, cap_pct?}]}`. `origin` é a
receita **como foi informada** (imutável). `source = {kind: manual|note|photo|ficha|import,
text?, language?, image_name?, model?, recipe_ref?, copied_from?}` — `recipe_ref` é a ficha de
origem no bootstrap (`kind=ficha`); `copied_from` é o `"<ref>@<n>"` da versão copiada quando a
API cria uma versão com `from_version` (`backstage.services.recipe_book`). Validação:
`craftsman.models.recipe_book.validate_formula`.

## DayClosing.data

Registros antigos podem ser uma lista simples de snapshots. Registros novos usam envelope:

```json
{
  "items": [
    {"sku": "SKU", "qty_reported": 1, "qty_applied": 1, "qty_discrepancy": 0, "qty_remaining": 0, "qty_d1": 0, "qty_loss": 0}
  ],
  "production_summary": {
    "recipe-ref": {"recipe_ref": "recipe-ref", "output_sku": "SKU", "planned": 10, "finished": 9, "loss": 1}
  },
  "reconciliation_errors": [
    {"sku": "SKU", "sold": 12, "available": 10, "deficit": 2}
  ]
}
```

| Chave | Tipo | Escrito por | Lido por | Descrição |
|-------|------|-------------|----------|-----------|
| `items` | `list[dict]` | `services/closing.py::perform_day_closing` | template fechamento | Snapshot por SKU, com a fração, de modo que `qty_before` (o saldo na vitrine ao fechar) = `qty_kept` (contado e fica) + `qty_remaining` (não contado, segue no estoque) + `qty_expired` + `qty_nonconforming`; `qty_kept + qty_remaining` é o saldo que ficou. `qty_reported` e `qty_applied` são peças inteiras. `reserved`: `[{order_ref, qty}]`, o preso por reserva em lote que vence ou não é conforme, que não é baixado; `order_ref` vazio é reserva sem pedido. Registros anteriores a 24/12/2026 não têm `qty_before` nem `reserved`, e neles a conta é só de inteiros. |
| `nothing_to_count` | `bool` | `services/closing.py::perform_day_closing` | `projections/closing.py` | `true` quando o dia fechou sem item de vitrine nem insumo da casa vencido (vendeu tudo, feriado). Quem e quando são `closed_by` e `closed_at`. Registro de antes da mudança não tem a chave. |
| `expired_materials` | `list[dict]` | `services/closing.py::_write_off_expired_materials` | `projections/closing.py::_expired_materials` | O insumo da casa vencido fora da vitrine, fora de `items` porque é em grama: `{sku, name, unit, qty_reported, qty_before, qty_expired, qty_remaining, reserved}`. `qty_reported` é o que quem fechou digitou (`null` sem resposta); só sai (`qty_expired`) o digitado, limitado ao que não está reservado. Registro de antes da mudança não tem a chave. |
| `production_summary` | `dict[str, dict]` | `services/closing.py::_production_summary` | template fechamento, projection | Agregado de WOs do dia por receita: `{recipe_ref: {recipe_ref, output_sku, planned, finished, loss}}`. |
| `production_by_version` | `dict` | `services/closing.py::production_summary_by_version` | auditoria (a leitura viva é `projections/recipe_book.build_recipe_usage`, que lê as `WorkOrder`) | O mesmo dia agrupado por **versão da receita** (`WorkOrder.meta["_recipe_snapshot"]["version_ref"]`), ao lado de `production_summary`, que não muda: `{caveats: [code], rows: [{recipe_ref, version_ref, versioned, output_sku, batches, executed, planned, finished, loss, quality?}]}`. `batches` = ordens do dia; `executed` = concluídas; `planned`/`finished`/`loss` com a mesma conta do resumo por receita (a soma das linhas de uma receita bate com a linha dela lá). Fornada sem carimbo (ficha nunca publicada pelo inventário, ou planejada antes da publicação) sai na linha `version_ref: ""`, `versioned: false` da sua receita e **nunca** é somada a uma versão. `caveats` viaja no dado: `loss_is_residual` (a perda é `(iniciado ou planejado) − concluído`, resíduo contábil, não medida) e `unversioned_not_attributed`. Registros anteriores a 30/09/2026 não têm a chave. |
| `pending_production` | `list[dict]` | `services/closing.py::_pending_production_snapshot` | auditoria | WOs ainda abertas (planned/started, `target_date <= data do fechamento`) no momento do fechamento: `{ref, output_sku, recipe_ref, status, quantity, target_date}`. Produção aberta IMPEDE o fechamento (decisão do dono, 05/11/2026), salvo a liberação de `pending_production_release`. |
| `pending_production_release` | `dict \| None` | `services/closing.py::_authorize_production_release` | auditoria | A liberação do fechamento com produção aberta: `{approved_by, approved_by_id, requested_by, reason, at, work_orders}` (quem autorizou com PIN ou crachá, quem pediu, por quê, quando em ISO e quais ordens). `None` quando não havia produção aberta. |
| `cash_shift_summary` | `dict` | `services/closing.py::_cash_shift_summary` | template fechamento, projection, **B.I.** (`projections/bi_cash.py` lê `payment_method_totals` — ADR-021) | Turnos de caixa do dia (fechados/abertos/totais). |
| `reconciliation_errors` | `list[dict]` | `services/closing.py::_reconciliation_errors` | projection (`ReconciliationError.from_dict`) | Discrepâncias detectadas: SKUs vendidos além do que estoque + produção poderiam suprir. Schema: `{sku, sold, available, deficit}` (a projection converte para `ReconciliationError(sku, sold_qty, available_qty, deficit_qty)` na leitura). |
| `financial_reconciliation` | `dict` | `services/financial_reconciliation.py::persist_financial_reconciliation` (comando `reconcile_financial_day`) | auditoria, runbook de pagamento divergente | Resumo do dia (`FinancialReconciliationReport.as_dict()` sem `issues`): `date`, `generated_at`, `order_count`, `intent_count`, `transaction_count`, `order_gross_q`, `captured_q`, `refunded_q`, `chargeback_q`, `net_q`, `by_method`, `by_gateway`, `issue_counts`, **`cash_ledger`** (cruzamento Payman × livro-caixa, WP-7 do CASHMAN-PLAN: `{payman_captured_q, payman_refunded_q, payman_net_q, ledger_sale_q, ledger_cod_settled_q, ledger_refund_q, ledger_net_q, difference_q}`; `difference_q = payman_net_q − ledger_net_q`, zero quando o dinheiro em espécie bate nos dois livros), `day_closing_id`, `persisted`, `alert_created`. |
| `financial_reconciliation_errors` | `list[dict]` | idem | auditoria, runbook | Só as issues `error`/`critical` (`FinancialReconciliationIssue.as_dict()`): `{code, severity, message, order_ref?, intent_ref?, context?}`. Códigos: `day_closing_missing`, `digital_order_missing_intent`, `order_data_intent_not_found`, `intent_amount_mismatch` (soma dos intents liquidados do pedido × total; um intent por MÉTODO na venda mista), `multiple_captured_intents_for_order` (mesmo método duas vezes), `intent_without_order`, `intent_currency_mismatch`, `captured_intent_without_capture_transaction`, `open_intent_has_capture`, `refund_exceeds_capture`, `capture_exceeds_intent_amount`, `paid_order_not_confirmed`, `terminal_order_with_captured_balance`, `fulfilled_digital_order_underpaid`, `terminal_intent_has_capture`, `cash_ledger_mismatch` (`context`: `payman_cash_q`, `ledger_cash_q`, `difference_q`, `order_count`, `orders` — até 10 refs de pedido que divergem). |

---

## payman.PaymentIntent.gateway_data

Contexto do intent no gateway (`packages/payman`, `PaymentIntent.gateway_data`). É o
JSONField que evita coluna nova para dado contextual de pagamento. **O livro continua
sendo `PaymentTransaction`** — nada aqui é fonte de valor financeiro; o que este dict
guarda é o "de onde veio" e o "o que está em curso".

| Chave | Tipo | Escrito por | Lido por | Descrição |
|-------|------|-------------|----------|-----------|
| `checkout_url`, `checkout_session_id` | `str` | `adapters/payment_stripe.py::create_intent` | storefront (redirect do cartão) | URL hospedada do Stripe Checkout e id da sessão. O `gateway_id` promove de `cs_…` para `pi_…` quando `checkout.session.completed` chega. |
| `location`, `client_secret` | `str` | `adapters/payment_efi.py::create_intent` | storefront (QR do Pix) | Endereço do QR e payload copia-e-cola da cobrança Efí. |
| `e2e_id` | `str` | `services/pix_confirmation.py::confirm_pix` | conciliação, suporte | Identificador ponta-a-ponta do Pix que pagou. |
| `efi_status` | `str` | `adapters/payment_efi.py::capture` | suporte | Último status bruto da cobrança na Efí (ex.: `CONCLUIDA`). |
| `collection` | `str` | `services/payment.py`, `services/operator_orders.py` | reconciliação financeira, livro-caixa | `terminal` (liquidado no balcão, ADR-022) ou `on_delivery` (COD, acertado na entrega — inclusive na loja online, cujo checkout de dinheiro + entrega passou a carimbar a marca). |
| `terminal_ref` | `str` | idem | reconciliação, PDV | Terminal onde o dinheiro foi recebido. |
| `asserted_at_terminal` | `bool` | `PaymentService.settle` (via `services/payment.py::settle_terminal_tenders`) | reconciliação, estorno | `True` quando um método COM gateway (pix, cartão) foi **atestado por gente** no balcão — QR estático, maquininha avulsa numa venda mista. Distingue "capturado pelo gateway" de "afirmado pelo operador", e é o que faz o estorno saber que não há gateway para chamar. |
| `pix_confirmed_by`, `pix_confirmed_at` | `str` | `services/payment.py::settle_terminal_tenders` (de `order.data.payment.tenders[]`) | reconciliação, estorno, auditoria | Quem atestou o Pix da venda mista e quando (gesto "Recebi o Pix", P1-7). Só em intent de Pix `asserted_at_terminal`. |
| `settled_with`, `settled_by`, `customer_ref` | `str` | `services/house_account.py` | acerto de conta, livro-caixa | Como e por quem a conta em aberto foi acertada, e de qual cliente ela é. |
| `smoke` | `bool` | `services/gateway_smoke.py` | smoke de gateway | Intent de teste de fumaça; nunca é venda. |
| `capture_before` | `int` (epoch) ou `str` ISO | ninguém hoje (reservado ao Stripe: `charge.payment_method_details.card.capture_before`) | `services/card_authorization.intent_expires_at` | Até quando a autorização de cartão com captura manual vale. Presente, vence a janela padrão; ausente, o prazo é `authorized_at + 7 dias` (`AUTHORIZATION_WINDOW`). O `checkout.session.completed` não traz a cobrança, e buscar a cobrança só para isto seria uma chamada a mais por pedido. |
| **`disputes`** | `dict[str, dict]` | `adapters/payment_stripe.py::handle_dispute_event` | operador (alerta `payment_disputed`), suporte | **Disputas em curso e encerradas, por id do gateway** (`du_…`). Só o desfecho `lost` vira `PaymentTransaction(CHARGEBACK)`; o resto é risco, não livro. Cada valor: `{status, amount_q, currency, reason, charge_id, evidence_due_by, funds_withdrawn, funds_reinstated, last_event, updated_at}`. `status` é o do Stripe (`warning_*`, `needs_response`, `under_review`, `won`, `lost`, `prevented`) e é **grudento quando terminal** — evento fora de ordem não reabre disputa encerrada. Pix não popula: a Efí não publica evento de MED (ver docstring de `shopman/shop/webhooks/efi.py`). |

| `booked_by`, `reason`, `superseded_intent_ref`, `superseded_status` | `str` | `services/pix_confirmation.py::_book_pix_outside_charge`, `services/counter_takeover.py` | Gestor (`order_queue._money_outside_the_charge_label`: "R$ 22,00 recebido e estornado"), estorno | Pagamento que caiu numa cobrança já encerrada e foi registrado num intent à parte. `booked_by` ∈ `pix_confirmation`, `counter_takeover`. Com o pedido vivo, sai o alerta `pix_on_closed_charge` (público `orders`), resolvido sozinho quando o pedido é cancelado ou devolvido e o estorno sai (`alert_resolution.RESOLVED_BY_REFUND`). |

### OrderEvent de dinheiro (`payment.*`)

O histórico do pedido (Gestor, PDV, acompanhamento) conta o dinheiro em três fatos, com
o mesmo payload `{method, amount_q, intent_ref}`:

| `type` | Escrito por | Rótulo no Gestor |
|--------|-------------|------------------|
| `payment.authorized` | `services/payment.py::_record_gateway_authorization` | "Cartão autorizado (ainda não cobrado)" |
| `payment.captured` | `services/payment.py::_capture_once` (cartão no aceite), `services/pix_confirmation.py` (Pix na cobrança, e o Pix registrado à parte com `outside_charge: true`), `settle_from_gateway`, `mock_confirm` | "Pagamento recebido" / "Pix recebido numa cobrança já encerrada" |
| `payment.refunded` | `services/payment.py::_refund_intent` (estorno que o sistema fez) | "Pagamento estornado" |

Todo `payment.*` gravado pelo código tem rótulo em `order_queue._EVENT_LABELS` (trava em
`backstage/tests/test_beta_r3_gestor_pagamento.py`).

---

## fiscalman.FiscalTableVersion.changes

Escritor único: `shopman.fiscalman.table_versions` (`ingest_ncm`, `ingest_cest`). O que a versão mudou em relação à que valia quando ela
foi lida pela primeira vez: `{added, gone, changed}`, três listas de códigos (`string`; NCM de 2 a 8 dígitos, CEST de 7). `changed` é texto ou vigência.

## backstage.PrintJob.document — etiquetas internas de produção

Documento congelado antes de qualquer transporte. O hash, a reimpressão e a
prévia do navegador usam exatamente este snapshot; cadastro vivo nunca altera
uma via já emitida.

| Chave | Tipo | Descrição |
|-------|------|-----------|
| `contract_version` | `int` | `2` para o contrato que separa finalidade e escopo legal. |
| `mode` | `blind\|explicit` | Adapter legado: pesagem por ingrediente ou identificação do preparo. |
| `purpose` | `internal_weighing\|internal_preparation` | Finalidade de negócio explícita; nunca consumidor. |
| `legal_scope` | `internal_only_not_for_sale` | Impede reutilização silenciosa como rótulo de venda. |
| `date_basis` | `planned_production_date` | A data vem do dia selecionado; mudança de dia exige descartar/reemitir. |
| `tickets[].ingredients[].target_display` | `str` | Alvo operacional já arredondado pelo servidor para a precisão da balança. |
| `tickets[].ingredients[].annotation` | `str` | Ajuda canônica pronta para separação (`(≈ 7 un.)`); contagens discretas são inteiras e arredondadas para cima, grandezas contínuas mantêm a fração; vazio sem conversão segura. |
| `tickets[].expiry_display` | `str` | Só na identificação interna; calculada por ficha → cadastro do SKU. Nunca D+1 implícito. |
| `tickets[].validity_source` | `recipe\|catalog` | Proveniência congelada da validade. |

No modo `blind`, cada ticket físico contém exatamente um ingrediente e não
serializa receita/SKU de saída. No modo `explicit`, o documento não serializa
ingredientes nem alvos individuais; ele declara **uso interno**. Um rótulo
comercial futuro é outro contrato (ADR-028).

### `kind=drawer_pulse` — o pulso da gaveta pedido pelo tablet

Escrito por `backstage/services/drawer_pulse._create_job`, na mesma transação da
linha `drawer_open` do livro (`via=relay`). Os bytes são `ESC p m t1 t2`
(`receipt_escpos.drawer_kick`, com o pino e o pulso do `CashDrawerConfig` do
terminal); o agente do terminal os entrega à fila da impressora do Balcão sem
saber que é gaveta. Vale `drawer_pulse.PULSE_WINDOW` (30 s): pulso que chegasse
depois abriria a gaveta sem ninguém na frente, então expira.

| Chave | Tipo | Descrição |
|-------|------|-----------|
| `purpose` | `drawer_pulse` | Finalidade do trabalho. |
| `drawer_purpose` | `sale\|no_sale` | O porquê da abertura (o mesmo do livro). |
| `order_ref` | `str` | A venda, quando `sale`. |
| `terminal` | `str` | `ref` do terminal da gaveta. |
| `pulse` | `{pin, on_ms, off_ms}` | O pulso composto, em ms. |
| `entry_id` | `int` | A linha `drawer_open` que autorizou o pulso; a resposta do agente vira uma nota filha dela. |

### `kind=kitchen_ticket` — a Via Cozinha do posto sem tela

Escrito por `backstage/services/kitchen_ticket_print._create_job`, um por
ticket do KDS por momento. Lido pelo alerta (`kitchen_print_failed`) para achar
o ticket. ⚠️ Não existe carimbo em `Order.data` para a Via Cozinha: o papel é
por TICKET (um pedido tem um ticket por posto por disparo, e a comanda aberta
nem tem Order), e o "já saiu" é a série do trabalho —
`series_ref = kitchen_ticket_print.series_ref_for(ticket, moment)`, única com a
via 1.

| Chave | Tipo | Descrição |
|-------|------|-----------|
| `purpose` | `kitchen_ticket` | Finalidade do papel. |
| `kds_ticket` | `int` | PK do `KDSTicket` impresso. |
| `kds_instance` | `str` | `ref` da estação. |
| `session_key` | `str` | A venda do ticket (comanda ou pedido). |
| `moment` | `fired\|cancelled` | `fired` = o papel do pedido; `cancelled` = o papel CANCELADO dos itens retirados. |
| `items` | `list[dict]` | Os itens do ticket no instante do papel (`{sku, name, qty, notes, line_id}`). |
| `reprint` | `bool` | Sempre `false` hoje: não há gesto de reimpressão. |

---

## backstage.KDSInstance.config

| Chave | Tipo | Descrição |
|-------|------|-----------|
| `on_print` | `str` | O que a estação sem tela faz com o ticket quando a Via Cozinha sai. Único valor: `keep` (o ticket segue como está). **Decidido pelo dono (26/09/2026): imprimir não dá baixa** — quem conclui é a Saída ("Pronto" no chip da estação), o PDV (card do ticket) ou o leitor de código da bancada (QR do papel). Lida por `kitchen_ticket_print.on_print_behavior`. |

As demais chaves citadas no `help_text` do campo (`text_size`, `dark_mode`,
`refresh_interval`) não têm leitor no código hoje.

---

## ShelfOutage.metadata (backstage)

| Chave | Tipo | Quem grava | Quem lê |
|---|---|---|---|
| `not_for_sale` | `true` | `services/shelf_outages.py::reconcile_outages`, no período pausado de SKU sem cadastro de venda, nem hoje nem no histórico do `Product` (#5905) | `projections/bi_explore.py::_outage_rows`, que não conta o período |

## Workstation.metadata (backstage)

Preferências do POSTO de trabalho (`shopman/backstage/models/workstation.py`). O posto é o
que a estação confiável nomeia (`doorman.TrustedDevice.subject_id = Workstation.ref`); o
posto Caixa tem o mesmo ref do seu `Terminal`, e é só por ele que se chega à gaveta. A
configuração do caixa (hardware, `station`, coleções do PDV) continua em `Terminal.metadata`;
aqui fica só o que é do posto, valha ele com caixa ou sem.

| Chave | Tipo | Escrito por | Lido por | Descrição |
|-------|------|-------------|----------|-----------|
| `gestor_board` | `dict` | Gestor (`PUT /api/v1/backstage/orders/board-layout/`) | Gestor (`GET` do mesmo endpoint) | A arrumação das colunas do quadro do Gestor NESTE posto: quais estão recolhidas e a largura das abertas. Ver abaixo. |
| `offline_queue` | `dict` | PDV (`POST /api/v1/backstage/pos/offline-queue/`, DEV-2026-298) | Fechamento do caixa (`backstage/services/pos.py::close_pendencies`) | Não é preferência: é o que cada dispositivo do posto Caixa ainda guarda sem enviar (venda feita sem conexão). Ver abaixo. |

### gestor_board: as colunas do Gestor neste posto

Escrito e lido só por `shopman/backstage/services/order_board_layout.py`, pelo endpoint
`orders/board-layout/` (permissão `shop.manage_orders`, a mesma de ler o quadro). O posto é o
`Workstation` da estação confiável da requisição (`station_trust.station_ref`): sem estação, a leitura volta
`columns: null` e a gravação é recusada com 409, e a tela abre com as três colunas. SUITE-UX
§16 e lei L7: o tablet do passe fica só com a Saída, e trocar de navegador não desfaz isso.

| Chave | Tipo | Descrição |
|-------|------|-----------|
| `columns` | `dict` | Uma entrada por zona do quadro, sempre as três: `intake` (Entrada), `prep` (Preparo), `expedition` (Saída). Cada uma é `{open: bool, weight: float}`: `open=false` é a faixa recolhida; `weight` é a fração da largura entre as abertas (1 = parte igual, faixa 0,25 a 4). Pelo menos uma aberta: o servidor recusa a arrumação com todas recolhidas. Guardado inválido lê como ausente. |

Nada disto é dado de seed. Nenhum cadastro edita esta chave (é do posto, arrumada na própria
tela), e a gravação trava a linha para não apagar as outras chaves por corrida.

### offline_queue: as vendas guardadas nos dispositivos do caixa

Escrito e lido só por `shopman/backstage/services/pos_offline_queue.py` (DEV-2026-298, #3758). Cada
dispositivo do posto Caixa (`doorman.TrustedDevice` de estação com `subject_id` igual ao ref do
posto) manda a fila dele, inteira, pelo `POST /api/v1/backstage/pos/offline-queue/` sempre que ela
muda e a conexão deixa; o servidor troca a entrada daquele dispositivo pela lista nova, se ela for mais nova. O fechamento
do caixa lê a lista e nomeia cada venda pelo dispositivo, como a comanda que foi à cozinha
(`close_pendencies`, chave `offline:<TrustedDevice.pk>:<id>`). A venda que já virou pedido (o `client_request_id` dela
em `Order.data`) e a de dispositivo que deixou de valer não aparecem.

| Chave | Tipo | Descrição |
|-------|------|-----------|
| `<TrustedDevice.pk>` | `dict` | Uma entrada por dispositivo, `{reported_at, revision, sales}`. Lista vazia guarda `sales: []`: a `revision` precisa ficar. |
| `reported_at` | `str` | ISO 8601 com fuso, a hora do servidor ao gravar. |
| `revision` | `int` | A ordem dos envios do dispositivo (só cresce). Envio com `revision` menor ou igual à guardada não muda nada: a lista velha que chega atrasada não apaga a nova. |
| `sales` | `list[dict]` | Até 100 vendas, na ordem que o dispositivo mandou, sem `id` repetido. Cada uma `{id, total_q, captured_at, status}`: `id` é o `client_request_id` da venda (texto de 1 a 120 caracteres); `total_q` o total cobrado em centavos (inteiro, zero ou mais); `captured_at` a hora da cobrança (ISO 8601 com fuso); `status` `pending` (ainda não enviada) ou `conflict` (o servidor recusou e ela espera alguém resolver no dispositivo). |

Nada disto é dado de seed, e nenhum cadastro edita esta chave. A gravação trava a linha do posto,
como a do `gestor_board`, para não apagar as outras chaves por corrida.

---

## backstage.PrintAgentCredential.update_state — o agente do balcão se atualiza sozinho

Escrito por `print_jobs.agent_update_state` a cada `claim` (#5618); lido pelo Watchman (`CounterAgentBuildCheck`) e pelo Admin.

| Chave | Tipo | Descrição |
|-------|------|-----------|
| `expected` | `str` | O build que o servidor entrega (`projections/pos_agent.agent_source_build`, sha256[:8] do `counter_agent.py`). |
| `behind_since` | `str\|null` | ISO 8601 do relógio do servidor: a primeira busca em que `last_build` diferia de `expected`. `null` quando batem. É dele que o Watchman mede o prazo (2 h). |
| `self_update` | `bool` | O agente mandou o relato da atualização (`update` na telemetria): ele se atualiza sozinho. Falso no agente anterior ao #5618. |
| `last_attempt` | `dict` | A última troca que o agente contou: `{from_build, to_build, result, reason, at}`; `result` é `ok`, `failed` ou `trying`; `reason` diz por que falhou (até 240 caracteres); `at` é ISO 8601 UTC do relógio do balcão. Fica a anterior quando o agente não manda outra. |
| `autostart` | `dict` | O início automático que o agente Windows conferiu no boot (#5735): `{mode, reason, checked_at}`; `mode` é `task` (tarefa agendada), `startup` (pasta Inicializar) ou `none` (nenhum: o agente não volta sozinho ao reiniciar, e a sonda `counter_agent_build` avisa). Só vem do agente que leu `accepts` na release; fica o último quando não vem. |

---

## cashman.Terminal.metadata

Configuração por terminal do PDV (`packages/cashman`, `Terminal.metadata`). Escrita pelo
Admin do backstage (`shopman/backstage/admin/terminal.py`, que registra por cima do contrib do
pacote porque hardware é da superfície) e pelo `seed`; lida por
`shopman/backstage/services/pos_terminal.py::runtime_profile`, que devolve o
`TerminalRuntimeProfile` consumido pela projection do POS e pelo badge de saúde no Admin, e por
`pos_hardware.py::CashDrawerConfig.from_terminal`.

| Chave | Tipo | Escrito por | Lido por | Descrição |
|-------|------|-------------|----------|-----------|
| `default_fulfillment_type` | `str` | Admin | projection POS | `pickup` (default) ou `delivery`. Qualquer outro valor cai em `pickup`. |
| `favorite_collection_refs` | `list[str]` | Admin | projection POS | Até 9 coleções fixadas na tela de venda. Aceita o alias legado `favorite_collections`. |
| `auto_lock_seconds` | `int` | Admin | projection POS | Inatividade DO DISPOSITIVO (nenhum app de operador tocado no navegador) até o cadeado do operador — relógio `shopman_operator_activity` do operator-kit. Default 60. |
| `default_float_q` | `int` | Admin | projection POS (`cash_runtime.default_float_q`) | Fundo de troco sugerido na abertura guiada do caixa, em centavos. Escolha FIXA do gestor; 0/ausente = sem sugestão. ⚠️ Nunca derivado do contado/esperado de turnos (regime de contagem cega). |
| `hardware` | `dict` | Admin, `seed` | `runtime_profile` | Periféricos declarados. Ver abaixo. |
| `cash_tolerance` | `dict` `{percent?: str, min_q?: int, max_q?: int}` | Admin (seção "Tolerância do caixa") | `cash_tolerance.policy_for` | A tolerância do caixa DESTE terminal, por cima da da loja (`Shop.defaults["pos"]["cash_tolerance"]`), chave a chave: chave ausente = vale a da loja. Mesmas regras de leitura (valor ilegível mantém o de baixo; teto abaixo do piso vira o piso) |
| `station` | `dict` | Admin | `backstage/station_trust.py`, `services/print_jobs.py` | Que ESPÉCIE de estação é este dispositivo, em nome de quem ela age, e para onde vão as etiquetas que ela pede. Ver abaixo. |

⚠️ **Nada disto é dado de seed, e o `seed --flush` não custa nenhum.** O flush precisa apagar
`Terminal` (o turno pendura ali por FK), então ele fotografa a config por `ref` e
`_restore_terminal_config` devolve depois que a fase dinâmica recria o terminal — o mesmo
idioma que `_relink_bi_aliases` usa para a curadoria de de-paras. A loja vence em tudo que
declarou; o `seed` só preenche lacuna, e no `hardware` isso é por periférico (a impressora
cadastrada não é sobrescrita, mas a gaveta do seed entra se não havia nenhuma). Terminal que
o seed não recria — qualquer `ref` fora do `pdv-main` do `Terminal.default()` — volta pela
mesma via.

### station — atendida ou autônoma

Lido por `shopman/backstage/station_trust.py` (`station_mode`, `station_operator`) e, através
dele, pelo gate de permissão do backstage. Ausente = **atendida**.

| Chave | Tipo | Descrição |
|-------|------|-----------|
| `mode` | `str` | `attended` (default) ou `autonomous`. Qualquer outro valor cai em `attended`. **Escrito no Admin do terminal**, seção "Identificação desta estação". |
| `operator` | `str` | Só para `autonomous`: o `username` da conta em cujo nome o dispositivo age. **Escrito no Admin**, numa lista fechada com as contas que `station_trust.eligible_station_operators()` aceita (ativa, `is_staff`, **nunca** superusuária) — a mesma pergunta que o gate faz, nunca texto livre. Conta que saiu do ar continua aparecendo marcada e barra o salvamento até o gestor repontar. Voltar o modo para `attended` APAGA a chave: conta com poder permanente esquecida num dispositivo físico é arma carregada. |
| `print_target_ref` | `str` | Terminal físico que recebe as etiquetas pedidas nesta estação. Ausente: o servidor usa a própria estação quando ela tem a capacidade ou deduz o único destino de preparação disponível. O tablet nunca recebe endereço ou segredo do agente. **Escrito no Admin do terminal** (seção "Destino das etiquetas desta estação"), numa lista fechada com os terminais que `print_jobs.preparation_destinations()` aceita — nunca texto livre, porque ref inventada viraria recusa só na hora de imprimir. Destino que saiu do ar continua aparecendo marcado e barra o salvamento até o gestor repontar. |
| `prints_delivery_danfe` | `bool` | `true` = a impressora deste terminal recebe a DANFE das entregas, que o servidor manda sozinha pelo relay quando a nota autoriza (`backstage/services/order_danfe.danfe_destination`). Exige credencial ativa do agente de impressão (`PrintAgentCredential`). **Escrito no Admin do terminal** ("Imprime a DANFE das entregas", na seção do agente local); marcar um terminal desmarca os outros. Ausente em todos: a DANFE vai para o `pdv-main` se ele tiver agente pareado, ou para a única impressora com agente da loja. |

**Atendida** é o balcão: tem gente na frente, e não faz nada sem PIN ou crachá.
**Autônoma** é o totem: não há quem digite PIN, então ele age em nome próprio, com uma conta
que é dele. O que essa conta pode fazer são as permissões que a loja lhe conceder — não há
conjunto embutido no código, e o gate a trata como trata qualquer operador.

⚠️ **Tudo aqui falha fechado, e por motivo vivido.** Modo escrito errado, conta ausente,
conta inativa ou fora da casa → o dispositivo volta a ser uma estação atendida, pedindo PIN.
E conta **superusuária é recusada com log de erro**: `is_superuser` curto-circuita `has_perm`,
então um totem assim ignoraria qualquer conjunto mínimo — que é literalmente o buraco que a
D1 Parte B fechou, só que com um dispositivo no lugar do `admin`.

⛔ **A estação autônoma só age na superfície de PRODUÇÃO**, e isso é controle de segurança,
não escopo de produto. O cookie de confiança é nomeado por terminal, mas o domínio dele é
`.boulangerie.com.br` inteiro (`SHOPMAN_OPERATOR_COOKIE_DOMAIN`): o mesmo painel de parede,
aberto em `pdv.boulangerie.com.br`, leva a confiança junto. Sem o corte, a conta do painel
viraria operador no balcão — a forma exata do buraco de 20/08. O discriminador é o **prefixo
de rota** (`station_trust.PRODUCTION_API_PREFIX`, `/api/v1/backstage/production/`): a mesma
string que o roteador do Django usou para escolher a view, e a única que o cliente não pode
afirmar sobre si (Host, Referer e cabeçalho de BFF são todos do cliente). Superfície não
reconhecida = atendida = pede PIN.

Por isso a antessala do painel mora em `production/session/` (`api-backstage-production-session`),
e não na compartilhada `operator/session/`: se a compartilhada resolvesse a conta do painel, o
PDV com o mesmo cookie leria "destravado" com o nome dele e a pessoa perderia a tela de PIN.
O app do Produção aponta para lá por `runtimeConfig.public.operatorSessionPath`.

⚠️ **Não existe campo genérico de superfície, e não é esquecimento.** Cada superfície a mais é
uma conta com poder permanente num dispositivo físico: estender pede revisão de segurança própria,
com o dono, não uma constante a mais. KDS tem gente na frente (a decisão de 17/09 é trava por
ociosidade + sessão deslizante, o caminho *atendido*); o PDV mexe em dinheiro.

### hardware — periféricos declarados

Um dict por periférico: `printer`, `cash_drawer`, `scanner`, `payment_terminal`, `customer_display`.

**Ausência não é defeito.** Periférico não declarado vale `absent` ("não instalado"), não `warning` —
um balcão sem display do cliente está completo do jeito que a loja montou. Alerta que nunca apaga é
alerta que ninguém lê.

| Chave | Tipo | Aplica a | Descrição |
|-------|------|----------|-----------|
| `enabled` | `bool` | todos | `false` → `absent` ("desligado"). Ausente = ligado. |
| `adapter` | `str` | `scanner`, `payment_terminal`, `customer_display` | Nome do adapter. Presente → `ready`; declarado sem adapter → `warning`. ⚠️ **A `cash_drawer` tem vocabulário fechado próprio** (`manual`/`agent`, em `pos_hardware.CASH_DRAWER_ADAPTERS`) e responde pelo `_cash_drawer_health`. A `printer` **não usa mais esta chave**: era texto livre, ninguém a lia para decidir nada, e quem responde por ela é o `device_agent` (ver abaixo). Valor antigo no JSON sobrevive e é ignorado. |
| `model` | `str` | todos | Informativo (ex.: `epson-tm-t20`). Não afeta saúde, ninguém lê, e nem o Admin nem o `seed` escrevem — só sobrevive onde já existia. |
| `roll_width_mm` | `int` | `printer` | Largura do rolo em mm (40–120). É o que a loja sabe: o papel que ela compra. Vira `--pos-roll-width` no print CSS do PDV via projection. Ausente → o default do CSS (80mm) manda. |
| `print_width_mm` | `int` | `printer` | Largura que o cabeçote alcança, em mm. **Só é necessária para rolo fora dos dois padrões** (80mm→72mm, 58mm→48mm), porque a área imprimível não é proporcional à largura do papel e chutar imprime fora do alcance. |
| `columns` | `int` | `printer` | Colunas ESC/POS aferidas para o recibo do PDV. O perfil de etiqueta deriva suas próprias colunas da área útil; não reutiliza este número. |
| `cut_mode` | `str` | `printer` | `partial` ou `none`, segundo a guilhotina instalada. |
| `label_width_mm` | `int` | `printer` | Largura física da etiqueta de preparação (40–120). Padrão pré-go-live: **60 mm**. Configurável no Admin do terminal. |
| `label_height_mm` | `int` | `printer` | Altura física da etiqueta de preparação (20–200). Padrão pré-go-live: **40 mm**. |
| `label_print_width_mm` | `int` | `printer` | Área útil horizontal da etiqueta. Ausente → largura menos 4 mm de margem por lado; 60 mm → 52 mm úteis → 34 colunas ESC/POS Fonte A. |
| `label_cut_mode` | `str` | `printer` | `none` para mídia adesiva com separação própria; `partial` somente quando a impressora/guilhotina exigir. |
| `role` | `str` | `printer` | Capacidade operacional. Neste incremento, `preparation` habilita etiquetas de preparação e pesagem. |

O nome da fila CUPS/Windows **não mora neste JSON**: ele é um fato da máquina e
fica no `agent.json` local. O servidor recebe a fila observada somente como
telemetria de cada tentativa. Assim uma troca de driver no PC não cria uma
segunda configuração divergente no Admin.

⚠️ **Declaração inválida não cai calada para o default.** Geometria de recibo ou
de etiqueta fora da faixa, ou área útil maior que a mídia, vira indisponibilidade
com o motivo. Config ignorada em silêncio é pior que config ausente: a loja
acha que configurou.

⚠️ **A saúde da `printer` sai do `device_agent`, não de um rótulo.** Declarada e
ligada, com geometria válida, ela ainda depende da ponte local do dispositivo
para existir: `warning` enquanto o agente não estiver declarado, ligado e com
token; `ready` quando estiver
(`shopman/backstage/services/pos_terminal.py::_printer_health`). Era um texto
livre em `adapter` que acendia o verde, e ele ficava verde num balcão em que o
PDV recusava imprimir.

A margem é derivada, nunca declarada: `ceil((roll_width_mm - print_width_mm) / 2)`. Um rolo de 80mm
dá 4mm por lado; um de 58mm dá **5mm**, não 4 — daí ela não ser um segundo botão para alguém errar.

### hardware.device_agent — ponte local compartilhada

| Chave | Tipo | Descrição |
|-------|------|-----------|
| `enabled` | `bool` | Liga a ponte local deste dispositivo. |
| `agent_url` | `str` | URL em loopback, normalmente `http://127.0.0.1:47811`. Nunca é endereço LAN/público. |
| `token` | `str` | Segredo por terminal gerado/rotacionado no Admin e enviado somente às projeções autenticadas da estação. |

`/print`, `/health`, `/kick` e demais funções físicas são capacidades do
dispositivo, não de um app Nuxt. O cliente comum mora no `operator-kit`; cada
superfície usa somente as operações do seu domínio. O instalador inclui na
allowlist CORS as origens internas explicitamente enumeradas (PDV, Gestor, KDS,
Produção, Marketing, BI e Compras) e as mescla em reinstalações; Loja pública
não entra por acidente. O processo continua escutando apenas na loopback e
exigindo token. Configurações antigas que ainda
guardam URL/token em `hardware.cash_drawer` são lidas como compatibilidade e
migram ao próximo salvamento no Admin.

**Impressora e gaveta são capacidades INDEPENDENTES, e a projeção do PDV as
entrega separadas.** `POSProjection.device_agent` (`{can_print, reason,
agent_url, token}`) responde pela bobina; `POSProjection.cash_drawer`
(`{can_kick, …}`) responde pela gaveta. Pendurar impressão no `can_kick` deixa
mudo o balcão que tem impressora e abre a gaveta com a chave — combinação que o
próprio Admin produz.

---

## cashman.Entry.payload

O livro-caixa do turno (`packages/cashman`, ADR-022) é **append-only**: uma
linha por acontecimento na gaveta, com `amount_q` **assinado** (efeito no
saldo; zero quando não mexe em dinheiro), `kind`, `operator`, `approved_by`
(segunda assinatura), `order_ref`, `payment_ref` (intent do `payman`),
`parent` (o lançamento que este responde/corrige), `reason`, e este `payload`
com o específico de cada tipo. Esperado, contado e diferença **não têm
coluna**: são `Σ` do livro (`services.expected_before_count/counted/difference`).

⚠️ O valor de venda, sangria e suprimento é o próprio `amount_q`; o payload
**não** repete valor. Guarda de imutabilidade igual à do `stockman.Move`
(`update()`/`delete()` levantam); imutabilidade real no banco não é prometida.

⚠️ **`station_device_id` vale para TODO `kind`** e não é escrito por chamador nenhum: os três escritores do livro (`ledger.record`, e `float_in`/`count` em `shifts.open_shift`/`close_shift`) carimbam sozinhos, via `shopman.utils.acting_device`, o dispositivo que a requisição declarou (`backstage.middleware.ActingDeviceMiddleware` → `station_trust.station_device_id`, o `TrustedDevice.pk`). O que o chamador puser nessa chave é descartado. Ausente quando nenhum dispositivo agiu: worker, comando, seed, ou requisição fora de uma estação. É o mesmo identificador de `SignInEvent.data.station_device_id`, e é o que dá dono a uma falta na gaveta quando dois tablets dividem o turno. Não sai em projeção: o X/Z e a antesala leem chaves nomeadas do payload, nunca ele inteiro.

⚠️ **Um pedido entra uma vez por turno, por tipo.** `UniqueConstraint` parcial em
`(shift, order_ref)` para `sale` e para `cod_settled` (`order_ref` vazio fica de
fora: não há pedido a que amarrar). Dois submits do mesmo fechamento — retry de
rede do PDV — dobrariam o esperado do turno, e um `exists()` antes do insert é
TOCTOU. Quem chama recebe `CashError("DUPLICATE_ENTRY")`, não `IntegrityError`.

| `kind` | `amount_q` | `parent` | payload | Escrito por |
|--------|-----------|----------|---------|-------------|
| `float_in` | > 0 | — | — | `services.open_shift` |
| `sale` | ≥ 0 (efeito em dinheiro; 0 para pix/cartão/external e para entrega paga na porta) | — | `{method, collection, intents: {method: intent_ref}, received_q?, change_q?, drawer?}` | `shop/services/pos.py::_settle_pos_sale` (uma linha por venda; `payment_ref` = intent do dinheiro, ou o único intent). `drawer` (DEV-2026-1528) = `{lock, reading, cause, age_ms}`, o fato da gaveta que liberou a venda, copiado de `Order.data.pos.drawer_gate`: só na venda de balcão com gaveta por software (`can_kick`). A venda com dinheiro na gaveta (`amount_q > 0`) num terminal que hoje é `can_kick` (`pos_hardware.CashDrawerConfig` do `Shift.terminal`), sem `drawer` ou com `reading` `open` ou `unknown`, vira `OperatorAlert` `pos_cash_sale_drawer_unproven` (`backstage/services/cash_drawer_gate.py`, comando `sweep_cash_drawer_gates` no ciclo do `maintenance_worker`; só as últimas 24 h e nunca antes de 23/12/2026 10h de Brasília): um por caixa e falta para sempre, identificado no `technical_detail` (`cash_shift=<id>;drawer=<missing\|open\|unknown>;`), com a primeira venda, a hora, o operador e o gesto; não grava no livro e não fecha sozinho |
| `cod_settled` | > 0 | — | `{settled_by}` | `shop/services/operator_orders.py::settle_delivery_cash` (turno de quem RECEBEU; `payment_ref` = intent cash com `gateway_data.collection = on_delivery`) |
| `note` (cartão e Pix no acerto) | 0 | — | `{event: "handoff_noncash", settled_by, intents: {"<método>:<n>": ref}}` | `settle_delivery_cash`, na mesma transação: o que a porta ou a retirada recebeu fora do dinheiro, no turno de quem RECEBEU (`order_ref`). Não mexe na gaveta; lido por `cash_session.is_receipt` no relatório do turno e no esperado de `cash_noncash` |
| `account_settled` | > 0 | — | `{customer_ref, settled_by}` | `shop/services/house_account.py::settle_account` em DINHEIRO: uma linha por intent `account` capturado (`order_ref` + `payment_ref`), no turno de quem recebeu, na mesma transação da captura. Acerto por pix/cartão/external não mexe na gaveta: no Payman, `gateway_data.settled_with`; no livro, a nota `handoff_noncash` com `customer_ref` (a linha de baixo) |
| `note` (o mesmo, no acerto da conta da casa) | 0 | — | `{event: "handoff_noncash", customer_ref, settled_by, intents: {"<método>:<n>": ref}}` | `shop/services/house_account.py::settle_account` com o caixa aberto, na mesma transação da captura; "outro" (`external`) não grava. O `customer_ref` a distingue da porta e da retirada (`cash_session.is_account_settlement`). Muda a regra de 07/11/2026, que deixava o acerto fora do dinheiro sem conferência no fim do turno: por decisão do dono (28/12/2026) o cartão e o Pix entram no valor esperado de `cash_noncash`, pelo `settled_with` do intent. Não soma nas vendas do relatório do turno: a venda já contou no turno que a fez. O PIN do gerente continua |
| `courier_out` | < 0 | — | `{change_for_q, suggested_q, dispatched_by}` | `shop/services/operator_orders.py::advance_order` no despacho da entrega em dinheiro: o troco que o entregador leva da gaveta, no turno de quem despacha (sem segunda assinatura: é rotina do despacho). Obrigatório dizer o valor (zero vale) quando o pedido pede troco; sem turno aberto não leva. Não é pagamento: fica fora do cruzamento Payman × livro |
| `courier_in` | ≥ 0 | `courier_out` (só se do mesmo turno; senão `order_ref` + `payload.courier_out_id` ligam) | `{courier_out_id, settled_by}` | `settle_delivery_cash`: o troco que VOLTOU com o entregador, na mesma transação do `cod_settled`; obrigatório quando saiu troco (zero = usou tudo). `courier_out` sem `courier_in` é o alerta `courier_change_unsettled` da reconciliação |
| `refund` | < 0 | `sale` original (só se do mesmo turno; senão `order_ref` liga) | `{intents_refunded}` (motivo em `reason`) | `shop/services/payment.py::refund_cash`: o gesto físico de devolver, com turno aberto de quem devolve, gravando Payman (`REFUND` nos intents cash) e esta linha na MESMA transação. Chamado pelo cancel do PDV dentro da janela (cliente na frente) e por `POST pos/cash/refund/<order_ref>/` (PIN de gerente) para vendas canceladas pelo gestor. **Cancelar não é devolver**: o estorno automático do cancel (`payment.refund`) NÃO toca em dinheiro; a pendência é derivada (`payment.pending_cash_refunds`: pedido cancelado/devolvido × saldo capturado do intent cash), nunca tabela |
| `cash_in` | > 0 | — | — (motivo em `reason`) | suprimento: `backstage/services/pos.py::register_cash_movement` |
| `cash_out` | < 0 (exige `approved_by`) | — | — (motivo em `reason`) | sangria: idem (PIN de gerente, `cashman.adjust_shift`) |
| `count` | contado − esperado | — | `{counted_q, notes}` | `services.close_shift`. Quem contou é `Entry.operator`. ⚠️ `supervisory` foi ESCRITO até 21/08/2026 e ainda aparece em lançamentos antigos (o livro é imutável); parou de ser escrito quando a custódia passou a ser da gaveta — turno sem dono não tem substituto, e a gerente fechar o caixa que outra pessoa abriu virou o caso normal |
| `cash_in`/`cash_out` (fundo corrigido) | ± (a diferença; exige PIN de gerente nos dois sentidos) | `float_in` (vazio quando o caixa abriu sem fundo) | `{event: "float_correction", previous_q, corrected_q, reason}` (`reason` é o motivo como o operador disse) (o `reason` da linha diz tudo, porque é só ele que o Admin do `cashman` mostra: "Correção do fundo: de R$ X para R$ Y. <motivo>") | o fundo digitado errado, só antes da primeira venda e de qualquer entrada ou saída: `backstage/services/cash_float.py::correct` (`POST pos/cash/float-correction/`). É FUNDO, não movimento: quem lê o livro pergunta a `cash_float.is_movement` e `cash_float.float_q`, nunca ao `kind` (`test_leitores_do_livro.py`) |
| `count_correction` | ± (exige `approved_by`) | `count` | — (motivo em `reason`) | `services.correct_count`, chamado pelo Fim do dia do PDV (`POST closing/count-correction/`, `backstage/services/closing.py::correct_shift_count`, permissão `backstage.perform_closing` + PIN de gerente `cashman.adjust_shift`): quem fecha o dia diz o valor RECONTADO e o serviço grava `recontado − contado` com o turno travado; repetir o mesmo valor é recusa, e a resposta não diz diferença nem veredito |
| `drawer_open` | 0 | — | `{purpose: sale\|no_sale, via: local\|relay, pulse_job?}` (motivo em `reason`; a venda em `order_ref`) | **toda abertura pedida por um operador**, pelo dono único `backstage/services/drawer_pulse.py::open_drawer` (`POST pos/cash/drawer-open/`, permissão `cashman.operate_pos`). `operator` é quem está no dispositivo que pediu (o PIN do tablet, não quem está logado no PC do Balcão); o dispositivo é o `station_device_id`. `purpose=sale` exige `order_ref` cujo dinheiro entrou NESTA gaveta (linha `sale`/`cod_settled` com valor); `purpose=no_sale` exige `reason` (o `record` cobra os dois, `CashError("INVALID_PAYLOAD")`). `via=local`: o navegador do Balcão chuta pelo agente da própria máquina depois do `ok`; `via=relay`: o tablet pediu e o servidor pôs o pulso na fila do relay do terminal (`PrintJob kind=drawer_pulse`, ref em `pulse_job`). Linha antiga sem `purpose` é abertura sem venda. O B.I. (`bi_cash`) conta como "abertura sem venda" só o que não é `purpose=sale` |
| `note` (resposta ao pulso) | 0 | `drawer_open` | `{event: "drawer_pulse_result", status: sent\|failed\|expired\|uncertain, job, detail}` | a resposta final do agente ao pulso pedido pelo relay, uma nota por abertura: `drawer_pulse._close_in_ledger`, no ACK do agente (`print_jobs.acknowledge_job`) ou quando a tela lê o pulso vencido (`GET pos/cash/drawer-pulse/<ref>/`). O relatório do turno no Admin mostra a frase ao lado da abertura |
| `note` (tolerância) | 0 | — | `{event: "cash_tolerance", within, difference_q, tolerance_q, cash_received_q, policy: {percent, min_q, max_q}, alert_id?}` | o veredito da tolerância, gravado DEPOIS do fechamento cego por `backstage/services/cash_tolerance.py` (ouvindo `shift_closed`; refeito a cada `count_correction`, e vale a última nota). Congela a régua do dia. Lido pelo relatório do turno (`cashman.audit_shift`) e pelo Fim do dia do PDV (`build_day_closing`, `cash_review[].verdict`), este só para quem a loja deixa ver (`pos.cash_difference_audience`); o operador nunca vê. Fora da tolerância sai junto um `OperatorAlert` `cash_out_of_tolerance` (público `finance`), e `alert_id` guarda o `pk` dele. Refeito o veredito depois de uma `count_correction` (#5280), os alertas dos vereditos anteriores (`alert_id`, ou, na nota de antes dele, o primeiro do mesmo tipo e caixa no minuto seguinte à nota) se resolvem (`resolve_alert_pk`) e só nasce outro se a contagem corrigida segue fora |
| `note` (cartão e Pix misto) | 0 | — (na correção: a `noncash_count` que valia) | `{event: "noncash_count", card_reports_q: [int], methods: {card\|pix: {expected_q, counted_q, difference_q, tolerance_q, within}}, policy: {percent, min_q, max_q}, alert_id?}` | a conferência às cegas do que não é dinheiro (#5257, decisão do dono de 16/12/2026): no fechamento do turno, a gerência digita o total do relatório de cada maquininha (`card_reports_q`, uma por maquininha; `card.counted_q` é a soma) e o Pix da venda mista (`pix.counted_q`). Gravada por `backstage/services/cash_noncash.py::record_count` na MESMA transação do `count` (`close_cash_shift`), só quando a tela manda `noncash_count`. `expected_q` sai do Payman pelos intents das vendas do turno: cartão = `card`/`credit`/`debit`; Pix = só o atestado no balcão (`gateway_data.asserted_at_terminal`), porque o Pix pelo QR já é confirmado pela Efí. `tolerance_q` é a régua do dinheiro (`cash_tolerance.policy_for`) aplicada ao esperado do meio. Lida pelo Fim do dia do PDV (`cash_review[].noncash`): contado para quem fecha, esperado, diferença e veredito só para quem a loja deixa ver (`pos.cash_difference_audience`). Fora da tolerância sai junto um `OperatorAlert` `noncash_out_of_tolerance` (público `finance`), e `alert_id` guarda o `pk` dele. **Correção** (#5278): no Fim do dia, `closing.correct_shift_count` (`POST closing/count-correction/` com `noncash_count`, PIN de gerente, `cashman.adjust_shift`) grava OUTRA nota com o mesmo schema, `parent` = a nota que valia, `reason` = o motivo, `approved_by` = o gerente; esperado e veredito se refazem, o alerta do `alert_id` da nota corrigida se resolve (`resolve_alert_pk`) e, se ainda fora, nasce outro. Nada se apaga: vale a última nota |
| `drawer_unlock` | 0 (exige `approved_by`) | — | `{drawer_raw, outcome, duration_ms}` | **EXCEÇÃO** da trava da gaveta: `backstage/services/pos.py::unlock_drawer` (`POST pos/cash/drawer-unlock/`, PIN de gerente). ⚠️ Desde 29/08 a trava é DURA e quem libera é o mundo físico — o bloqueio cai quando o sensor diz que a gaveta fechou. Este caminho existe só para gaveta emperrada aberta ou sensor morto; `outcome` (`manager_override` \| `sensor_lost`) é o que separa a emergência da rotina no B.I., e `duration_ms` é quanto tempo a gaveta ficou aberta |
| `note` (bloqueio) | 0 | — | `{event: "drawer_blocked", outcome, duration_ms, drawer_raw}` | o bloqueio por gaveta aberta terminou: `record_drawer_block` (`POST pos/cash/drawer-block/`). `outcome` = `closed` (o operador fechou — caminho normal) \| `dismissed` (desistiu da venda pelo X, ou saiu da tela com a trava de pé) \| `sensor_lost` \| `manager_override`. É esta linha que torna a duração real mensurável: no desenho antigo o PIN cortava a medição no meio |
| `note` (busca da saída) | 0 | — | `{event: "drawer_unlock_attempt", outcome}` | alguém ABRIU a tela de PIN da trava: `record_unlock_attempt` (`POST pos/cash/drawer-unlock-attempt/`). `outcome` = `opened` \| `abandoned` (Esc de volta) \| `denied` (PIN recusado). A tela de trava **não mostra** a saída de emergência — mostrá-la ensinaria o bypass —, e por isso quem a procura é sinal: registrar só o destrave bem-sucedido apagaria justamente quem tenta e desiste |
| `note` (esquecida) | 0 | — | `{event: "drawer_left_open", minutes}` | gaveta aberta ENTRE vendas além do limiar: `report_drawer_left_open` (`POST pos/cash/drawer-left-open/`). A trava só age quando alguém tenta vender; isto cobre a hora morta. Limiar em `Shop.defaults["pos"]["drawer_idle_alert_minutes"]` (default 3; `0` desliga). Sai junto um `OperatorAlert` `pos_drawer_left_open` |
| `change_requested` | 0 | — | `{amount_q, denominations: [int], note, alert_id?}` | `alert_id` vincula o alerta operacional ao pedido para resolver ao atender/cancelar; pedido de troco: `backstage/services/pos.py::request_change`. `amount_q` inteiro > 0 e `denominations` lista de centavos positivos são exigidos pelo próprio `record` (`CashError("INVALID_PAYLOAD")`); QUAIS valores valem é da superfície (ver abaixo) |
| `change_served` | 0 (exige `approved_by`) | `change_requested` | — | `serve_change_request` (PIN de gerente, `cashman.adjust_shift`) |
| `change_cancelled` | 0 | `change_requested` | — | `cancel_change_request` |
| `receipt_result` | 0 | `cash_out`/`cash_in` | `{status: printed\|sent\|failed\|skipped, detail, reprint, job_id, paper_reason}` | comprovante: `record_receipt_result` (só o navegador do balcão sabe se imprimiu). `printed` = a impressora confirmou o papel; `sent` = entregue à fila sem confirmação de papel (#5652). Toda resposta acrescenta um filho (a segunda via que falhou também); a leitura é `receipt_status_for`, o estado mais forte entre os filhos (printed > sent > failed > skipped, no empate o primeiro), usada pela conferência no Admin e pelo fechamento. `reprint` (bool) = segunda via; `job_id` = o trabalho na fila do agente; `paper_reason` = por que o papel ficou sem confirmação (só em `sent`). Lançamento sem NENHUM filho 2 min depois de `at` (só as últimas 24 h) vira `OperatorAlert` `cash_receipt_unanswered`, um por lançamento para sempre, identificado pelo id do lançamento no `technical_detail` (`cash_entry=<id>;`) (`backstage/services/cash_paper.py`, passo rápido `sweep_cash_receipts`); a varredura revalida antes de gravar e qualquer resultado o fecha, também o que chega enquanto o alerta nasce; a varredura não grava no livro. O título do trabalho de impressão leva o id do lançamento (`comprovante:<sangria\|suprimento>:<id>`). A lista de status é fonte única em `cashman.Entry.RECEIPT_STATUSES`, exigida pelo `record`; o backstage valida antes só para a mensagem |
| `note` | 0 | — | `{text}` | anotação gerencial em turno fechado |
| `note` (sensor cego) | 0 | — | `{event: "drawer_sensor_blind", cause, detail, alert_id}` | a trava da gaveta caiu numa estação que TINHA medição: `backstage/services/pos.py::report_drawer_blind` (`POST pos/cash/drawer-blind/`). `cause` (DEV-2026-1526; linha antiga sem a chave é `no_answer`) = `no_answer` (a leitura da gaveta falhou ou passou do prazo com a trava armada; também na hora morta) \| `pulse_unseen` (o sistema abriu a gaveta e, na releitura logo depois, o sensor não leu aberta: a trava está mentindo, e a tela avisa no cabeçalho até a próxima abertura lida como aberta). A trava falha aberta de propósito (fila de cliente nunca para por sensor ruim), e por isso o aviso existe — sem ele, puxar o cabo da gaveta desligava a proteção para sempre, em silêncio. Sai junto um `OperatorAlert` `pos_drawer_sensor_blind`, e `alert_id` é o pk dele (DEV-2026-1585; linha antiga não tem a chave): com `cause` `no_answer`, o próximo lançamento do mesmo terminal que prova a leitura (venda com `drawer.lock` `armed` e `drawer.reading` lida, ou `drawer_blocked` com `outcome` `closed`) fecha esse aviso (`services/pos.py::on_entry_closes_drawer_blind`). O agente distingue os dois "não sei" por `calibrated`: estação que nunca mediu não é sensor cego (é `drawer_lock_off`, abaixo) |
| `note` (trava desligada) | 0 | — | `{event: "drawer_lock_off", cause, detail}` | a venda começou num balcão que abre a gaveta por software e cuja trava NÃO está armada: `backstage/services/pos.py::report_drawer_lock_off` (`POST pos/cash/drawer-lock-off/`, DEV-2026-1486). `cause` = `never_measured` (a estação nunca mediu a gaveta) \| `agent_outdated` (o build do agente difere do `agent_build` da Projection do PDV) \| `agent_unreachable` (a sonda `/health` não alcançou o agente) \| `sensor_mute` (o agente tentou medir sozinho nas aberturas pelo sistema e o sensor não respondeu ou não mudou: `drawer_lock.unreadable`/`unchanged` do `/health`, DEV-2026-1493). Uma linha por turno e causa (a tela pode repetir). Sai junto um `OperatorAlert` `pos_drawer_lock_off` com o gesto que resolve |

**Linhas nascidas do backfill** (`backstage/0030_cashman_backfill_and_cut`, WP-5 do CASHMAN-PLAN;
o caixa legado `CashShift`/`CashMovement`/`POSTerminal` entrou no livro uma vez e sumiu): levam
`payload.legacy = true` (`sale`, `cod_settled`, `drawer_open`) ou chaves `legacy_*`:
`sale.payload.source` (`method`/`tenders`/`cash_received`; `intents` vazio, `payment_ref` vazio),
`cod_settled.payload.settled_by`, `cash_out`/`cash_in` com `{legacy_movement_id, created_by, approved_by}`
(nomes como o legado guardava; `approved_by` FK só quando o usuário ainda existe),
`change_requested` com `{legacy_ref, legacy_kind}` (denominações vazias: o legado não tinha),
`count.payload.legacy = {shift_id, expected_q, difference_q, reproduced_expected_q, booked_q, divergent}`
(o `count` é `contado − Σ do livro`; `divergent` quando o algoritmo copiado do `close()` não reproduz o
`expected_q` gravado, tipicamente pedido cancelado depois do fechamento) e
`note.payload = {legacy_shift_id, legacy_status: "open", balance_q}` para turno legado que ainda
estava aberto no corte (fechado sem contagem).

⚠️ As linhas do backfill nascem de `Entry.objects.create` dentro da migração, não do
`services.record`, e por isso não passam pela validação de payload acima (o
`change_requested` legado, por exemplo, não tem `amount_q`). É de propósito: a guarda
existe para o que se escreve de hoje em diante; o passado entrou como estava.

O estado do pedido de troco é **dobrado** do livro (`services.change_requests`):
`pending` → `served`/`cancelled` pela primeira resolução com `parent` apontando
para o pedido; só `pending` chega à tela do PDV (`cash_runtime.pending_change_requests`,
cujo `ref` é o `id` da linha `change_requested` — é por ele que a tela atende e cancela).

### `change_requested.denominations`

As cédulas e moedas pedidas, **em centavos, do maior para o menor**. Lista vazia
é um pedido completo — "me traz R$ 100" basta, e o gerente resolve com o que
houver no cofre; a lista só refina ("R$ 100 em notas de 5 e moedas de 0,50").

Os valores aceitos são a lista canônica em
`backstage/services/pos.py::CHANGE_DENOMINATIONS` — `2000, 1000, 500, 200`
(cédula) e `100, 50, 25, 10, 5` (moeda). Um valor fora dela é recusado no
service: um pedido de R$ 0,03 não é um pedido, é um dedo errado, e viajaria
calado até o balcão. R$ 50, R$ 100 e R$ 200 existem e **não** estão na lista —
ninguém pede troco em nota grande, é o oposto do problema.

⚠️ A tela recebe a lista pela projection (`capabilities.cash_management.change_denominations`)
em vez de repetir os números em TypeScript. Duas listas viram uma divergência no
dia em que uma moeda sair de circulação, e o pedido passaria a falar de um
dinheiro que não existe.

⚠️ **A troca é NET ZERO.** Saem R$ 50, entram 5×R$ 10 — o total da gaveta não muda.
Atender um pedido tem `amount_q = 0` por construção (CheckConstraint do pacote). Lançar
isso com valor faria o esperado cair por um dinheiro que nunca saiu, e o turno fecharia
com falta fantasma (foi o defeito desfeito no PR #178).

## HistoricalSale.metadata

O que o export externo traz e nenhuma coluna de `HistoricalSale` guarda
(BI-DATA-FOUNDATION-PLAN, P0). Escrito **só** pelo importador da fonte
(`shopman/backstage/bi/ingest/yooga.py::SaleRow.metadata`); a reimportação de um
export posterior **completa chaves ausentes e nunca sobrescreve** as presentes.
Chave ausente = o export não trouxe; nunca se grava vazio.

| Chave | Tipo | Fonte (coluna) | Lido por | Descrição |
|-------|------|----------------|----------|-----------|
| `nfce_id` | `int` | Yooga `nfce_id` | ninguém ainda (fonte NFC-e futura, P5) | Id da NFC-e autorizada no sistema antigo. Só quando ≠ 0. |
| `phone_hash` | `str` (sha256 hex) | Yooga `telefone` | join futuro com `guestman` (perfis) | Hash do E.164 obtido por `shopman.utils.phone.normalize_phone` — o mesmo normalizador do guestman, para o join bater. ⚠️ Pseudonimização, não anonimato: o espaço de números é pequeno; protege da leitura casual, não de força bruta. **Nunca o número em claro.** |
| `phone_last4` | `str` | Yooga `telefone` | conferência humana | Últimos 4 dígitos do E.164. |
| `neighborhood` | `str` | Yooga `bairro` | B.I. (entregas por bairro; futuro) | Texto cru. |
| `address` | `str` | Yooga `endereco` | B.I. (geocodificação; futuro) | Texto cru, até 500 caracteres. |
| `payment_fee_q` | `int` (centavos) | Yooga `taxa_pagamento` | B.I. ("taxa de cartão por mês", catálogo §4) | Só quando ≠ 0. |
| `note` | `str` | Yooga `observacao` | auditoria | Observação da venda, até 500 caracteres. |

A proveniência da linha (arquivo, hash, quando, quantas) não mora aqui: mora em
`HistoricalSale.batch` → `ImportBatch`.

## ImportBatch — identidade e proveniência

Um lote concluído é identificado por `(source, file_sha256, purpose, parser_version)`.
Isso separa o artefato físico da finalidade autorizada e permite que um parser corrigido
reprocesse a mesma evidência sem fingir que é o mesmo tratamento.

| Campo | Contrato |
|-------|----------|
| `purpose` | Destino permitido, por exemplo `historical_sales`; nunca inferido apenas por `source`. |
| `artifact_ref` | Referência opaca na landing (`sha256:…` no Yooga); nunca caminho pessoal, segredo ou URL assinada. |
| `schema_version` / `parser_version` | Versões explícitas da forma esperada e da transformação aplicada. |
| `mode` | `dry_run` ou `apply`; lote Yooga persistido é sempre `apply`. |
| `started_at` / `finished_at` | Janela real da execução, separada de `imported_at`. |
| `counts` | Agregados sanitizados da execução. Valores de linha e PII são proibidos. |
| `report_ref` | Referência opaca para relatório externo sanitizado, quando houver. |

Os campos legados (`rows_read`, `sales_created`, `sales_skipped`, `sales_completed`,
`items_created`) continuam durante a migração dos consumidores. O importador Yooga também
espelha essas contagens em `counts`; erros persistidos e logs removem valores de célula.


## BIAlertRule.last_reading

O que a última avaliação de um alarme do B.I. viu (`shopman/backstage/bi/alerts.py::Reading`).
Sobrescrito a cada ciclo do `evaluate_bi_alerts`; o disparo propriamente dito é `BIAlertEvent`.

| Chave | Tipo | Descrição |
|-------|------|-----------|
| `value` | `float \| null` | O medido (dias desde o último lote; faturamento de ontem em centavos). `null` = a regra não opinou. |
| `baseline` | `float \| null` | O esperado (cadência em dias; média do mesmo dia da semana em centavos). |
| `fired` | `bool` | Passou da régua nesta avaliação (independe do cooldown). |
| `message` | `str` | A frase que foi (ou seria) para o operador, em pt-BR. |
| `variance_shifts` | `list[int]` | Só na quebra de caixa: os turnos da janela que fecharam com diferença. Turno que não estava na leitura anterior é diferença nova. Ausente nas outras métricas. |


## BIScenarioReport.inputs / .scenarios

`inputs` é o que a IA viu numa rodada (`shopman/backstage/bi/scenarios.py::gather_inputs`): só
agregados da camada de leitura, com unidade no nome (`_q` = centavos), e o `inputs_hash` (sha256
do JSON ordenado) para reproduzir a pergunta. Chaves por foco: `sales` → `totals`,
`previous_period`, `days[]`, `by_channel[]`, `top_products[]`, `orders_by_weekday_mon_first`,
`orders_by_hour`, `next_week_forecast`; `production` → `days[]`, `oven_time_by_recipe[]`,
`soldout_days_by_sku`, `leftover_by_sku`, `unavailable_hours_by_sku`. **Nunca** pedido, cliente
ou apuração de caixa.

`scenarios` é a resposta validada (`ScenarioPayload`): `[{title, proposal, basis[], unknowns[]}]`.
Resposta fora do contrato não entra aqui: o relatório nasce `failed` com `error` e `raw_text`.


## buyman.Supplier.metadata

Preferências de compra do fornecedor, sob o escopo `purchase` (as chaves de
contato/rota — `order_channel`, `order_email`, `lead_time_days` etc. — são lidas
por `backstage/services/purchase.py` e pela projection; entram pelo Admin, sem
escritor no código).

### `purchase.invoice_product_map`

O de-para aprendido entre o item da NF-e do fornecedor e o insumo da casa.

```json
{
  "purchase": {
    "invoice_product_map": {
      "<cProd da NF>": {"materialSku": "FARINHA-T65", "conversionLabel": "saco 25 kg"},
      "<cProd de revenda>": {"materialSku": "CHA-INTUICAO-KANFA-P50", "conversionLabel": ""}
    }
  }
}
```

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `invoice_product_map.<cProd>` | `{materialSku: str, conversionLabel: str}` | `backstage/services/purchase.py::confirm_receipt` (toda linha de entrada com NF confirmada com insumo definido e `invoiceProductCode` presente); `shop/services/sku_records.py::carry_purchase_links` troca o `materialSku` quando o SKU é renomeado | `shop/adapters/purchase_invoice_nfe.py` (scan da NF: resolve `materialSku` e a conversão pelo `label`) |

- Toda linha aponta para um **cadastro de compra** (`buyman.Material`) —
  inclusive a mercadoria de revenda: a coisa comprada que também se vende tem
  cadastro de compra e de venda com **o mesmo SKU**, e o mesmo estoque (ver
  `shop/services/sku_namespace.py`). A antiga forma `{productSku: …}` foi
  reescrita para `materialSku` pela migração `shop.0073`.
- A chave do mapa é o `cProd` do item na NF (o adapter também tenta EAN e
  nome, mas o confirm grava só por `cProd`). `conversionLabel` vazio = linha
  confirmada sem conversão.
- O adapter aceita aliases legados (`nfe_product_map`, `invoiceProducts`,
  `nfeProducts`, no escopo `purchase` ou na raiz — `INVOICE_PRODUCT_MAP_KEYS`)
  e valores string (`"<cProd>": "<sku>"`); o aprendizado semeia o mapa novo a
  partir do primeiro alias que o scan resolveria, para não sombrear mapa
  manual, e grava sempre no caminho canônico acima.
- Entrada divergente (mesmo `cProd` apontando para outro insumo) é
  substituída — a confirmação do operador é a verdade mais fresca — com
  `warning` estruturado `purchase.invoice_product_map_overwrite`.

### `purchase.receipt_volume_counts`

A contagem de volumes na doca, por NF ainda não confirmada (o operador conta os
volumes antes de conferir item a item; a contagem sobrevive à troca de dispositivo).

```json
{
  "purchase": {
    "receipt_volume_counts": {
      "<chave da NF, 44 dígitos>": {"counted": 12, "counted_by": "ana", "counted_at": "2026-10-04T09:12:00-03:00"}
    }
  }
}
```

| Chave | Tipo | Escrito por | Lido por |
|-------|------|-------------|----------|
| `receipt_volume_counts.<chave>` | `{counted: int, counted_by: str, counted_at: ISO str}` | `backstage/services/purchase.py::save_receipt_volumes` (`POST purchase/receipts/volumes/`) | `counted_receipt_volumes` (scan da NF e `ActiveReceiptProjection.volumesCounted`) |

- O fornecedor é o do CNPJ embutido na chave da NF; sem fornecedor cadastrado, a
  gravação recusa com `supplier_not_found`.
- A entrada sai do mapa quando a NF é confirmada ou quando o operador desfaz a contagem
  (`forget_receipt_volumes`).

O lado do insumo (`buyman.Material.metadata`) tem as chaves de leitura do mesmo
scan (`invoice_codes`, `gtins` e afins em `MATERIAL_CODE_KEYS`) e o estado do
pedido de reposição (`purchase.request_*`, escrito por
`send_purchase_request` e apagado no recebimento ou no cancelamento).

### `stockman.Move.metadata` — o recebimento de Compras

Escrito por `backstage/services/purchase.py::confirm_receipt`, que repassa tudo
como `**metadata` para `stock.receive`. São chaves **planas** de procedência —
quem confirmou, de qual NF, com que preço — mais **uma** estruturada:

| Chave | Tipo | O que é |
|-------|------|---------|
| `purchase_supplier_ref` · `purchase_supplier_name` | `str` | fornecedor da entrada (o `ref` é lido por `projections/purchase.py::_last_delivery_map`) |
| `purchase_receipt_mode` | `"invoice" \| "manual"` | com ou sem documento fiscal |
| `purchase_invoice_access_key` | `str` | chave de 44 dígitos da NF-e (vazio no modo manual) |
| `purchase_receipt_ref` | `str` | identidade do recebimento: a chave da NF, ou `MANUAL-<digest>` de fornecedor, dia, observação e linhas. É o que `confirm_receipt` consulta para recusar a mesma entrada de novo (`_receipt_in_ledger`); a trava na `IdempotencyKey` é efêmera |
| `purchase_receipt_note` · `purchase_line_note` | `str` | ressalva geral e ocorrência da linha |
| `purchase_line_id` · `purchase_material_sku` | `str` | rastro da linha do rascunho |
| `opened_from_sku` · `opened_from_batch` | `str` | abertura de embalagem (`shop/services/package_opening.open_package`): de que SKU/lote fechado veio o aberto. Movimento `make`, par da saída de 1 un da embalagem |
| `purchase_qty` · `purchase_base_qty` | `str` (Decimal) | quantidade **na unidade de compra** e **na unidade-base** — é o par que prova a conversão |
| `purchase_total_cost_q` · `purchase_unit_cost_q` | `int` (centavos) | valor da linha e custo da unidade de preço: a embalagem da conversão ou, sem conversão, o kg do insumo em g e o litro do insumo em ml (o mesmo contrato de `SupplierMaterialCost.cost_q`) |
| `purchase_cost_parts` | `{product: int, discount?: int, tax_relief?: int, freight?: int, insurance?: int, other?: int, ipi?: int, st?: int, fcp_st?: int, taxes?: int}` (centavos, desconto negativo) | por que `purchase_total_cost_q` difere do preço do produto na nota (#5974). Ausente quando a nota só cobra o produto ou quando o recebedor corrigiu o valor |
| `converted_via` | `{label: str, factor: str, approximate: bool}` | **a ponte que a quantidade atravessou** — ver abaixo |
| `purchase_line_attested_by` | `"line_check" \| "volume_count"` | como a linha foi assinada: o ok dela, ou a contagem de volumes do recebimento por exceção (UX-C1). Quem contou é o `Move.user` |
| `purchase_volumes_counted` · `purchase_volumes_expected` | `int` | só com `volume_count`: quantos volumes o recebedor contou na doca e quantos deviam ser |

`converted_via` só existe quando houve conversão: entrada na própria unidade-base
não carimba nada, porque não houve ponte, e uma chave com `null` fingiria que
houve. As três subchaves viajam **num objeto só** de propósito — rótulo sem fator
não deixa refazer a conta, e fator sem o `approximate` não diz se a conta era
exata. É o carimbo da Fase 5 do
[UNIT-CONVERSION-PLAN](../plans/completed/UNIT-CONVERSION-PLAN.md), e existe para uma
pergunta poder ser feita depois: *este saldo foi medido ou foi convertido?*
(ADR-024, R3). `projections/purchase.py::_approximate_stock_skus` lê
`converted_via.approximate` para pôr o `≈` no saldo.


### `stockman.Move.metadata` — a conta da entrega de uma reserva (#2724)

Escrito pelo Stockman (`services/holds.py::delivery_entry`): no `fulfill`, nas
duas pernas que levam a entrega com o lote (`planning.realize` e
`StockPlanning.carry_deliveries`) e, pelo orquestrador, na devolução de um
pedido cancelado cuja baixa ainda está em saldo de produção
(`shop/adapters/stock.py::return_fulfilled_hold`). Uma chave só, estruturada:

| Chave | Tipo | O que é |
|-------|------|---------|
| `delivery` | `{hold_id: str, entry: str}` | o lançamento na conta da entrega da reserva `hold_id` (`"hold:N"`, o formato do Stockman) |

`entry` diz qual lançamento é:

| `entry` | Sinal | Quem escreve | O que é |
|---------|-------|--------------|---------|
| `fulfilled` | `-` | `StockHolds.fulfill` | a baixa, no quant em que a reserva estava |
| `carried_out` | `+` | `realize`, `carry_deliveries` | a entrega deixa este saldo de produção e segue com o lote |
| `carried_in` | `-` | `realize`, `carry_deliveries` | a entrega passa a pesar neste saldo (o saldo em produção, ou o lote) |
| `returned` | `+` | `return_fulfilled_hold` | pedido cancelado antes de o lote fechar: a entrega é desfeita no mesmo saldo |

**É a chave, e a única.** O líquido da conta de uma reserva num saldo de
produção é o que esse saldo ainda deve ao lote
(`planning._early_deliveries`, que filtra por `quant` e por
`metadata__delivery__hold_id__in`). O `Move.reason` (`Entrega hold:N`,
`Entrega hold:N segue com o lote`) é frase para gente e não participa: pode
ser reescrito sem mudar o estoque, e um `Move` com a frase mas sem a chave
não entra na conta. As duas subchaves viajam num objeto só porque uma sem a
outra não diz nada. Sem legado: baixa gravada antes de a chave existir não é
entrega antecipada conhecida, e não há leitura pelo texto.


### `stockman.Move.metadata` — a falta contada do insumo feito aqui (#5904)

Escrito por `shop/services/in_house_stock.py::take_out`, na saída que a Contagem do Compras
(`purchase_count.py::_take_shortage`) ou o fechamento do dia
(`closing.py::_write_off_expired_materials`, só do vencido) lança para o insumo com ficha (ou
massa velha) e sem cadastro de venda. O que sai do vencido é `WASTE`; o que sai do que ainda
valia é `ADJUST`. Quem baixou é o `Move.user`, o motivo é o `Move.reason` (no fechamento,
`perda_vencido:<data>`) e o lote é o do saldo. `projections/purchase.py::_daily_use_map` tira estas saídas do uso, e
`projections/bi_production.py::_stock_losses` as mostra no quadro "Perda no estoque".

| Chave | Tipo | O que é |
|-------|------|---------|
| `source` | `"in_house_count"` | a baixa é de um insumo feito aqui, pela Contagem ou pelo fechamento |
| `work_order_ref` | `str` | a fornada que fez o lote; vazio sem lote, ou quando o lote não diz uma só |
| `cost_q` | `int \| null` (centavos) | parte do `cost_snapshot` da fornada (`total_q` × quantidade ÷ realizado), gravada na hora; `null` sem custo congelado, nunca zero |


### `stockman.Move.metadata` — a baixa de insumo da venda (ADR-040)

Escrito por `shop/services/made_to_order.py` (via o argumento `metadata` de
`StockMovements.issue`, e direto no `Move` no `RETURN` do acerto, que volta ao
MESMO saldo de onde saiu). É o que separa, dentro do mesmo `kind`, a saída da
venda da saída da fornada: a fornada não grava `source`.

| Chave | Tipo | O que é |
|-------|------|---------|
| `source` | `"sale" \| "sale_cancel"` | `sale`: o `MAKE` da venda do feito na hora. `sale_cancel`: o acerto do cancelamento (`RETURN`, e o `WASTE` da perda) |
| `order_ref` | `str` | o pedido |
| `sold_sku` | `str` | o produto vendido cuja ficha (ou adicional) mandou baixar |
| `sold_qty` | `str` (Decimal) | só em `sale`: quanto do produto o pedido levou (a régua da proporção no cancelamento parcial) |
| `recipe_ref` | `str` | só em `sale` da ficha: a ficha vigente "Na hora" usada |
| `option_group` · `option_ref` | `str` | só em `sale` do adicional (`items[].meta.options`): o grupo e a opção cujo `consumes` mandou baixar; sem `recipe_ref`. O `sold_sku`/`sold_qty` é o do item que levou o adicional (a régua da ficha) |
| `line_id` · `line_qty` | `str` | só em `sale` do adicional: a linha que levou o adicional e a quantidade dela; o cancelamento acerta o adicional pelo preparo dessa linha |
| `sale_move_id` | `int` | só em `sale_cancel`: o `MAKE` de venda que este acerto desfaz |
| `outcome` | `"returned" \| "wasted"` | só em `sale_cancel`. `returned`: o item não foi preparado e o insumo voltou (`RETURN`). `wasted`: foi preparado e é perda: o par `RETURN` + `WASTE` no mesmo saldo, que não mexe no número e reclassifica a saída de consumo de venda para perda |

Leitura: consumo real de venda = `MAKE` com `source=sale` menos `RETURN` com
`source=sale_cancel`; perda do preparado e cancelado = `WASTE` com
`source=sale_cancel`.

---

## `backstage.SignInEvent.data` — o contexto do acesso

Escrito por `backstage/services/sign_in_audit.py::record`. O que é **coluna** no
model (`user`, `username`, `method`, `outcome`, `station_ref`, `ip_address`,
`created_at`) é o que se filtra; o que está aqui é o que se **lê depois de já ter
achado a linha**, e por isso não vira coluna.

| Chave | Tipo | O que é |
|-------|------|---------|
| `user_agent` | `str` (≤300) | navegador/dispositivo de quem entrou. Truncado: o cabeçalho não tem teto e não vale uma linha de 2KB por acesso |
| `path` | `str` (≤200) | a rota por onde a autenticação passou (`/admin/login/`, `/api/v1/backstage/operator/unlock/`) — separa Admin de balcão sem uma coluna a mais |
| `reason` | `str` | por que a linha é o que é: `operator_unlock_invalid` (PIN ou crachá que não bateu), `operator_pin_locked` (tentativa com o PIN já bloqueado por tentativas: fica na trilha, sem novo aviso ao dono), `badge_lost_invalid` (PIN errado no "Perdi meu crachá"), `operator_password_has_pin` (senha certa no "Entrar com senha" da trava por quem tem PIN: entra pelo PIN), `operator_password_owner_only` (senha certa no "Entrar com senha" de um posto da loja por quem não é o Dono), `operator_password_station_pin_only` (senha certa no login de operador num posto vinculado por quem não vincula postos nem é o Dono: entra pelo PIN ou pelo crachá, #2334) ou `not_me` (revogação pedida pelo dono) |
| `anomalies` | `list[str]` | os códigos que fizeram este acesso ser **destacado**: `failure`, `badge`, `unknown_station`, `outside_hours`, `burst`, `after_failure`. Vazio/ausente = acesso de rotina |
| `revoked_at` | `str` (ISO) | quando o dono clicou "não fui eu" **sobre este acesso** |
| `revoked_sign_in_event_id` | `int` | na linha `outcome=revoked`, qual acesso foi repudiado |
| `sessions_revoked` | `int` | quantas sessões caíram |
| `requested_by` | `str` | quem pediu a revogação (é sempre o dono da conta — a API recusa o resto) |
| `station_device_id` | `str` (UUID) | **qual dispositivo**: o `TrustedDevice.pk` da estação confiável que o navegador apresentou (`station_trust.station_device_id`). A coluna `station_ref` diz o BALCÃO; dois tablets no mesmo terminal dão o mesmo `station_ref` e `station_device_id` diferentes. É a MESMA chave e o MESMO valor que o livro do caixa (`cashman.Entry.payload`) e os eventos da comanda (`orderman.SessionEvent.payload`) gravam: é por ela que se cruza "quem entrou neste dispositivo" com "o que ele lançou". Ausente fora da loja e quando o navegador apresenta mais de um vínculo (a ordem dos cookies nunca escolhe) |

`anomalies` mora no JSON e não numa coluna de propósito: é resultado de uma
**regra editável** (`RuleConfig` `sign_in_highlight`), e virar coluna congelaria
no banco a resposta de ontem para uma pergunta que o gerente pode mudar hoje. O
que se filtra — método, estação, resultado — é fato, não julgamento.

A coluna `ip_address` vem de `shop/services/auth.client_ip` (rightmost
`DOORMAN_TRUSTED_PROXY_DEPTH`, um salto a mais quando o BFF apresenta o
`SHOPMAN_BFF_PROXY_SECRET`); valor que não é IP grava `NULL`. **Linhas antigas não
são reescritas:** até 17/09/2026 a trilha lia a ponta ESQUERDA do X-Forwarded-For,
escrita por quem chama (forjável), e depois disso, enquanto o segredo não estiver
nos componentes de operador, acesso feito pelos apps Nuxt grava o IP de saída do
Nitro.

Chaves ausentes quando vazias — a ausência diz "não havia", e uma chave com `""`
fingiria que houve. Ver [SIGN-IN-AUDIT-PLAN](../plans/completed/SIGN-IN-AUDIT-PLAN.md).

### `shop.UserNotification.action_data` — o payload da ação

| Chave | Quando | O que é |
|-------|--------|---------|
| `announcement_id` | categoria `campaign` | o anúncio que as ações `approve`/`reject` decidem |
| `sign_in_event_id` | categoria `sign_in` | o acesso que a ação `not_me` repudia |
| `anomalies` | categoria `sign_in` | os códigos de destaque, copiados do evento para a tela não precisar de um segundo fetch |
| `highlight` | categoria `sign_in` | `bool` — atalho de leitura para `anomalies` não vazio |

## `Product.metadata["attributes"]` — os atributos com definição

O registro é `shop.AttributeDefinition`; **a única porta é
`shopman.shop.services.attributes`** (`get`, `set`, `get_many`). Ninguém lê nem
escreve estas chaves à mão — é o registro que decide o que existe, que tipo tem
e onde o valor mora.

```json
"attributes": {
  "sabor":          {"value": "doce", "source": "ai", "reviewed": false},
  "natureza":       {"value": "comida", "source": "derived", "reviewed": false},
  "peso_unidade_g": {"source": "manual", "reviewed": true}
}
```

| Chave do registro | Tipo | O que é |
|-------------------|------|---------|
| `value` | conforme a definição | **ausente** quando o `storage` da definição aponta para outro lugar (uma coluna ou uma chave legada): duplicar o valor seria criar duas verdades |
| `source` | `manual` · `ai` · `derived` · `recipe` | de onde o valor veio. Ausente lê como `manual` — está lá e ninguém disse o contrário |
| `reviewed` | `bool` | se uma proposta da IA já foi aprovada. `manual` é revisado por definição |

### Onde cada valor mora (o `storage` da definição)

| `storage` | Atributos hoje | Valor em |
|---|---|---|
| `attributes` | `natureza`, `sabor`, `temperatura` | `metadata["attributes"][ref]["value"]` |
| `column:<campo>` | `peso_unidade_g` | a coluna `Product.unit_weight_g` — fato físico, integridade no banco |
| `metadata:<chave>` | `alergenos`, `dieta`, `porcoes` | `metadata["allergens"]`, `["dietary_info"]`, `["serves"]` |

⚠️ As três chaves com ponteiro são as **legadas**: elas já existiam e continuam
sendo escritas pelo `ProductAdminForm` do Offerman (o editor de rótulo) e pelo
`dietary_from_recipe`. Nada se moveu na F1 — mover exige tocar o Core, e isso é
o [WP-ATRIBUTOS-RENAME](../plans/completed/WP-ATRIBUTOS-RENAME-CHAVES-LEGADAS.md).

⚠️ `metadata["dietary_auto_filled"]` **continua** sendo a palavra final do
`dietary_from_recipe`, e o service de atributos não o toca. Duas fontes
escrevendo a mesma verdade é exatamente como ela diverge; unificá-lo com
`source`/`reviewed` é do WP de rename.

## Marketing — `platform_content` / `platform_variants` por plataforma

`AnnouncementTemplate.platform_variants` (o modelo), `Announcement.platform_content`
(o anúncio) e `provider_fields` do artefato selado (`MarketingContentArtifact.payload
["resolved_artifacts"][<plataforma>]`) usam o MESMO schema fechado por formato, dono
`shopman/shop/services/marketing_capabilities.py`. Chave fora do formato escolhido é
recusada (`unsupported_provider_field`); `body`, `hashtags`, `image_url` e `link` são
conteúdo, não opção de provedor.

### `google_business` — post do Google Meu Negócio

Regras e limites: `shopman/shop/services/marketing_google_post.py` (conferidos na
documentação oficial do Google em 25/09/2026).

| Chave | Tipo | Formatos | Quem escreve | Observação |
|---|---|---|---|---|
| `publication_format` | `"standard"` \| `"event"` \| `"offer"` | todos | modelo (padrão `standard`) ou revisão | vira `topicType` `STANDARD`/`EVENT`/`OFFER`; `ALERT` fica de fora |
| `call_to_action` | `"none"` \| `"book"` \| `"order"` \| `"shop"` \| `"learn_more"` \| `"sign_up"` \| `"call"` | `standard`, `event` | modelo ou revisão | ausente = `none`: **link nunca vira botão sozinho**. `order`/`shop` só com link `/produto/` ou `/oferta/`; `call` vai sem URL (telefone do perfil) |
| `event_title` | `string` | `event` (obrigatório) | revisão | |
| `event_start`, `event_end` | `"YYYY-MM-DDTHH:MM"` | `event` (obrigatório) | revisão | hora LOCAL da loja, sem fuso — é o que o Google recebe (`Date` + `TimeOfDay`) |
| `offer_title` | `string` | `offer` | **servidor**, na prévia e na aprovação | `Promotion.name` da campanha (fatos selados); o que vier do cliente é sobrescrito |
| `offer_start`, `offer_end` | `"YYYY-MM-DDTHH:MM"` | `offer` | **servidor** | `max(Promotion.valid_from, agora)` e `Promotion.valid_until`, no fuso da loja |
| `offer_terms` | `string` | `offer` (opcional) | revisão | vira `termsConditions` |

Sem cupom: promoção com cupom não pode ser anunciada pelo Marketing
(`marketing_promotion_requires_coupon`), então `couponCode` nunca sai. O link de
resgate da oferta (`redeemOnlineUrl`) é o `link` do conteúdo, que precisa ser a página
`/oferta/<ref>`. A revisão envia as chaves que escreve em `google_business` no corpo da
aprovação (`REVIEW_OPTION_KEYS` em `marketing_google_post.py`), e a prévia da revisão
monta o post pelo mesmo `with_review_options`.

---

## IdempotencyKey.response_body — intenções locais versionadas

`remote_mutations.run_idempotent_mutation(..., fingerprint=...)` usa, somente em escopos
novos de intenção local, envelope `{contract: "local-mutation-v1", fingerprint: string,
result: dict}`. O fingerprint é SHA-256 de JSON canônico incluindo versão, ator,
operação, recurso, base e inputs. `result` é a resposta original ao cliente; o envelope
não é projetado. Escopos antigos conservam seu corpo sem envelope e não podem ser
reaproveitados como escopos locais. Efeito local, eventos, enqueue e recibo compartilham
transação; respostas >=400 revertem as escritas do executor antes de registrar a recusa.
Nenhuma chamada de rede é permitida no executor local. TTL global de 24h e recibos
permanentes existentes não mudam; G08 continua pendente para qualquer nova retenção.

### Catálogo: intenção local de reprecificação (`local-mutation-v1`)

Escopo `catalog.bulk-price` + pessoa autenticada no IdempotencyKey existente. A prévia
não escreve: devolve base_revision opaca, pessoa esperada e células exatas (ListingItem,
SKU, canal, tier, preço anterior/resultante em centavos). Limite técnico provisório:
100 células somando destinos. Confirmação relê a mesma seleção/configuração sob locks,
compara revisão e grava valores absolutos, enqueue catalog.project_sku e recibo no mesmo
commit. Payload do recibo: outcome/applied, count, células aplicadas e sync_pending por
SKU/canal; não armazena texto de cliente. Replay devolve o resultado local original;
sincronização continua governada por Directive/CatalogSyncState. GET do resultado não
reexecuta preço nem consulta fornecedor. Sem nova tabela ou alteração de retenção.


### PDV: contexto da liquidação (`pos:committed-settlement:v1`)

Chave = ref do pedido; nasce com o pedido (`pos_sale_recovery.prepare`) com `state`
(`ready`, `gateway_started`, `done`, `failed`), `shift_id` e `operator_username`. A venda de
cobrança sozinha no terminal (Pix, link, cartão hospedado: `_gateway_alone`; liquidada só com o
artefato, QR ou a `checkout_url` da cobrança viva no Payman, ou com o pagamento confirmado:
`_settled_ok`) dá identidade a cada tentativa, gravada sob o lock do contexto:
`attempt_id` (string, hex), `gateway_started_at` (ISO) e, quando o próprio processo volta do
`payment.initiate`, `finished_at` (ISO) da mesma tentativa. Tentativa terminada = `finished_at`,
ou `gateway_started_at` + `PIX_FLIGHT_SECONDS` vencido; nunca o `error` sozinho. Writer e
reader: `pos_sale_recovery` (`settle`, `release_charge_not_created`). `receipt` (string, opcional):
`shift_closed_note` no `done` do link cuja URL nasceu com o turno já fechado; o recibo é a nota no
turno fechado e o alerta ao gerente, no lugar da linha `sale`. `request_fingerprint` =
sha256 de `pos:committed-settlement:v1:<ref>`: recibo permanente para
`cleanup_idempotency_keys` (`PERSISTENT_RECEIPTS`), mesmo com `--include-in-progress` (#5300).

### Directive `order.lifecycle_phase`

Extensão da fila existente para as fases preparing/ready/dispatched/delivered/completed/returned.
Payload: `order_ref` (string), `channel_ref` (string), `phase` (string em
`lifecycle.QUEUED_PHASES`). Writer: `lifecycle.enqueue_phase`, no commit da transição;
consumer: `LifecyclePhaseHandler`, pelo claim/backoff/lease do orderman.
Chave `lifecycle.phase:{order_ref}:{phase}`, scope `lifecycle:phase` em IdempotencyKey,
mesma forma de recibo permanente de `create_persistently_deduped` (`topic`, `directive_pk`).
G08 decide retenção antes de piloto; nenhum expurgo novo. `done` significa que o handler
da fase foi concluído, não que fiscal/aviso/courier filho teve aceite externo. Erro de
enqueue reverte a transição; erro depois do commit conserva tarefa. Fase incompatível
com estado atual fica failed/alerta canônico, sem executar trabalho antigo ou marcar done.
`on_delivered` pode retomar em completed: só conclui aviso idempotente/fechamento já feito.
`hold_token` (string, opcional): fase `on_ready` do pronto automático, agendada para
`Order.data.auto_ready.undo_until`; a chave ganha o sufixo `:{hold_token}` (pronto
desfeito e refeito é outra fase devida). O handler não roda se o token não for mais o de
`auto_ready` (desfeito/recall) ou se o pedido voltou ao preparo; se o pedido já saiu de
READY sem passar por `order_undo.release_ready_hold`, roda. O `readyToPickup` do iFood
(`ifood.status_callback`) NÃO é segurado: chama o entregador do iFood e precisa sair antes
do despacho dele (ver `order_undo`).
Rollback deve drenar ou manter este handler disponível enquanto houver tarefas deste topic.


### KDSTicket.items[].qty — quantidade fracionária

Writer `shop.services.kds` mantém inteiros históricos como números JSON e escreve frações
como strings decimais exatas, sem expoente. `KDSItemProjection.qty` aceita int|string;
a projeção normaliza ambos com `order_helpers.json_quantity`. Expansão de bundle multiplica
Decimal antes de serializar. Nenhum backfill/truncamento é permitido. Frontend KDS mostra
a quantidade e soma apenas para resumo visual; ledger continua sendo Order/stockman.
Unidade histórica não é inferida de Product atual; inventário/unidade continua H08/G06.

### KDSTicket.items[].sent_by — quem enviou

`shop.services.kds.fire_lines(sent_by=…)` grava o login de quem mandou o item à Cozinha
pelo PDV (`fire_pos_tab`, `operator_username`) em cada item do ticket, uma vez, quando o
ticket nasce. `kds_alerts.notify_new_ticket` lê e não avisa essa pessoa (`kds_ticket_new`),
em nenhum dispositivo dela. Ausente no envio sem operador (lifecycle do pedido): todos os
seguidores são avisados. Só o aviso muda; o quadro, o som e o SSE da estação seguem iguais.

### KDSTicket.items[].partial_cancel — o comprovante de uma diferença

`adapters.kds.unfire_session_lines(fractions=…)` (o balcão diminuiu uma linha que já estava
na cozinha; decisão do dono 10/10/2026: diminuir cancela só a diferença) apara a quantidade
do item no ticket vivo e cria um ticket `cancelled` só com a diferença, marcada
`"partial_cancel": true`. A linha continua no ledger (segue enviada). A projeção do PDV
(`_kitchen_status_by_line`) ignora esse comprovante para o selo da linha (ela não foi
cancelada, encolheu); o KDS o mostra como qualquer cancelamento, com "Recebi o cancelamento".

### KDSTicket.known_notes — as notas do pedido que a estação conhece

`{"kitchen_note": str, "customer_note": str}`: a nota para a cozinha (`Order.data.kitchen_note`)
e a observação do pedido (`order_notes`) como o card as mostrava no envio, regravadas a cada
Visto com o que a tela mostrava (`POST kds/tickets/<pk>/changes/seen/`, `seen_notes`). Nota
diferente da conhecida vira mudança `note` no card, com o alarde das outras (decisão do dono,
10/10/2026). `null` = ticket sem referência (anterior ao campo): nada se anuncia.


### courier.dispatch — recibo da tentativa externa

`Directive.payload.dispatch_attempt` é escrito pelo CourierDispatchHandler: `state`
(`started`, `unknown`, `not_applied`, `accepted`, `inert`, `deferred`), `started_at`, `updated_at`,
`fingerprint` do payload exato, `note` (a observação da parada que foi à TaOn, adotada em `courier.door_charge_note`), `notes` (`{order_ref: observação}`, uma por parada) e `stops` (os pedidos na ordem das paradas que foi à TaOn, adotada em `courier.ride_orders`) e, quando recebido, `courier_ref`. Não duplica endereço/
telefone. A tentativa started é persistida antes do POST; accepted com referência é
persistido antes da adoção local. Retry de accepted só adota o fato; started/unknown
não repete POST sem consulta confiável homologada. Sem essa consulta, alerta e detalhe do
pedido informam verificação pendente, e redispatch fica bloqueado. Não há expiração que
libere uma nova tentativa. Tentativa antiga já executada sem recibo não é reexecutada.
Recusa comprovada not_applied pode receber nova intenção após correção; Machine 2xx sem
id ou resposta ilegível é unknown. Não muda o significado do status de Order/courier.
G03 decide verificação/adopção humana; G08 retenção antes de piloto. Rollback conserva
os guards ou suspende despacho; nunca remove recibos de resultado desconhecido.

### Decisão de identidade no documento do PDV (somente intent)

`receipt_identity_choices` contém até duas decisões `{field: "tax_id" | "email",
value, customer_ref, owner_ref, choice: "receipt_only", client_request_id}`.
CPF/CNPJ normaliza para dígitos e e-mail para minúsculas sem espaços externos.
A decisão vale apenas para o mesmo valor, dono, cliente associado e venda; não
é persistida em Session/Order nem autoriza salvar/alterar cadastro. A opção
exige `save_receipt_tax_id`/`save_receipt_contact` falso. Mesmo dono já associado
por `customer_ref` dispensa pergunta. Revisão e escrita recusam a ausência de
decisão com `receipt_identity_conflict`, campo fiscal/receipt, valor e candidato.

Quando `receipt_channels` não inclui `email`, o intent zera `receipt_email` e
`save_receipt_contact`. O e-mail oculto não dispara consulta/decisão nem escrita;
`customer_email` permanece sendo o contato do cliente associado.


### POS receipt identity decisions (2026-09-12)

`receipt_identity_conflict.conflicts` includes all undecided nonempty document
fields, including new values (`candidates: []`). Unknown values require either an
exact `receipt_only` choice (`owner_ref: ""`) or an explicit legacy save opt-in.
A missing request ID never bypasses this decision. Hidden email remains ignored.

`POST /api/v1/backstage/pos/customer/resolve/` accepts optional
`fiscal_prefs: {cpf_na_nota?: bool, email_receipt?: bool}` — the customer's
DEFAULTS toggled in the POS customer modal before the record exists; they are
written to `Customer.metadata.fiscal_prefs` by the same writer as the profile
endpoint (`_merge_fiscal_prefs`, partial, after the passive `_remember_fiscal_prefs`).
A non-object value is refused with 400 `{detail, field: "fiscal_prefs"}`.

It also accepts optional
`receipt_identity_action`: `{action: "create" | "save", client_request_id,
customer_ref, target_ref, fields: [{field: "tax_id" | "email", value, owner_ref}],
tax_id_overwrite_confirmed?: boolean, tax_id_before?: string}`.
Create requires empty current/target refs and no known owners; it saves only the
explicit fields and leaves names empty. Save requires an active explicit target.
All displayed owners are checked again before writing; save skips fields owned
by a different customer without copying them. Changed ownership returns a receipt
conflict and no mutation. CPF overwrite additionally requires confirmation and
the exact prior CPF, checked under a lock on the target customer. Existing CPF
confirmation rules remain enforced. A repeated create after a lost response
returns the newly discovered owner for explicit selection, never a duplicate or
silent association. `receipt_identity_changed` asks the operator to review a
changed selected record or stale CPF confirmation.

Successful receipt SAVE stores only a SHA-256 fingerprint in
`Customer.metadata.pos.last_receipt_action`, covering operator and the entire
explicit action (sale ID, current/target refs, fields, owner snapshot and CPF
confirmation). An exact retry returns without any writes only while current
saved values and all owner mappings still match. CPF changes, owner changes,
new sale IDs or operators cannot reuse that receipt; normal guards apply.
Only the most recent successful SAVE fingerprint is retained per customer.


## KDSInstance.config

**Campo**: `KDSInstance.config` (JSONField, `shopman/backstage/models/kds.py`). Como a
estação provisionada se mostra e quem a leva no bolso (frente V6-KDS-HUB, prévia v4
`cozinha-estacao` nota 1 e `cozinha-celular` b).

| Chave | Tipo | Escrito por | Lido por | Descrição |
|---|---|---|---|---|
| `density` | `"compact" \| "cozy" \| "roomy"` | Ajustes da Cozinha (`PATCH kds/<ref>/settings/`, `backstage/services/kds.update_station_settings`) | `KDSBoardProjection.density` (todas as telas da estação) | Tamanho do ticket da estação. Ausente = `cozy`. O som mora no campo `KDSInstance.sound_enabled`, gravado pela mesma porta |
| `followers` | `dict[str, str]` | `POST kds/<ref>/follow/` (o quadro aberto num celular), `shop/services/kds_alerts.follow` | `kds_alerts.notify_new_ticket` | Quem leva a estação no bolso: `{"<user_id>": "<iso de quando passou a seguir>"}`. Vale por um turno (`FOLLOW_TTL`, 12 h); seguir outra estação tira a pessoa desta. O pedido novo vira alerta pessoal `kds_ticket_new` (categoria `kitchen`), que some quando alguém dá Visto ou inicia o ticket |

