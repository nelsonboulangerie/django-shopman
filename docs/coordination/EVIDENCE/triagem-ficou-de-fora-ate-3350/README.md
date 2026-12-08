# Triagem das `ficou-de-fora` até #3350 (DEV-2026-259)

Triagem das 199 issues abertas com label `ficou-de-fora` de número até #3350, em 07/12/2026, medida no `origin/main` `469c6c006` (git grep, git log, gh pr view). Modelo: DEV-2026-247 (#4363). As de número acima de #3350 são de outra triagem.

Regras seguidas: fecha só com prova que cobre tudo o que a issue pede; nenhuma fechada como `not planned`; na dúvida, fica aberta. Cada issue aberta com texto velho, ou presa ao I11, ganhou um comentário curto com o estado medido. Nenhum código mudou.

## Contagem

| Decisão | Issues |
|---|---|
| fechada (já resolvida) | 14 |
| fechada (duplicada da #2465) | 1 |
| aberta, vale | 116 |
| aberta, depende do dono | 48 |
| aberta, espera o I11 | 20 |
| **total** | **199** |

Fechadas: #2326, #2329, #2334, #2367, #2402, #2431, #2433, #2456, #2467, #2522, #2721, #2838, #2943, #3194, #3311.

## Issue a issue

| # | Título | Decisão | Prova |
|---|---|---|---|
| #2326 | iFood: itens do pedido sem vínculo com o catálogo (SKU), estoque e cozinha errados | fechada (já resolvida) | PR #2451 (MERGED 14/11) resolve o SKU pelo vínculo confirmado na ingestão: `ifood_item_sku.py:112-114` lê `CatalogBinding`. O resto é dado e API: #2450 e #2328, abertas. |
| #2327 | Fiscal: produção emite NFC-e do iFood só com CPF, e a Focus está em homologação | aberta, depende do dono | Spec vivo e go-live (comentário do dono de 13/11). |
| #2328 | iFood: pedir módulos MERCHANT, CATALOG, REVIEW e FINANCIAL para tirar o operador do portal | aberta, depende do dono | Homologação dos módulos no Portal do Desenvolvedor do iFood. |
| #2329 | iFood: negociação sem contraproposta manda o operador ao portal | fechada (já resolvida) | PR #2449 (MERGED 14/11, "Fecha a #2329"): `ifood_handshake.py:387-391` aceita `decision="alternative"`; `OrderIFoodNegotiations.vue:65`. |
| #2332 | Concierge: _validate_lead_time lê a linha com getattr, mas as linhas são dict, então a antecedência não é c... | aberta, espera o I11 | `preorder_date.py:164` segue com `getattr(line, "sku")`; só a Concierge chama (`concierge/tools.py:1121,1376,1721`). |
| #2333 | Payman: intent FAILED é terminal, e um segundo cartão na mesma sessão Stripe cai em invalid_transition | aberta, vale | `payman/models/intent.py:76` `Status.FAILED: []`; `payment_stripe.py:1384` chama `PaymentService.fail`. |
| #2334 | operator/login/ aceita a senha de qualquer staff, inclusive no posto | fechada (já resolvida) | PR #3309 (MERGED 22/11, commit `c5411ccbd` "num posto vinculado, a senha só entra para quem vincula postos e para o Dono (#2334)"): `backstage/api/operations.py` `OperatorLoginView` recusa com `operator_password_station_pin_only` num posto confiável. |
| #2337 | SECRET_KEY_FALLBACKS não existe: trocar a DJANGO_SECRET_KEY derruba todas as sessões | aberta, vale | `SECRET_KEY_FALLBACKS` ausente em `config/`. |
| #2338 | SSE do BFF (eventStream.ts) sem prazo nem timeout | aberta, vale | `eventStream.ts` só tem `req.on("close", ...)`, sem timeout (operator-kit l.39, storefront l.31). |
| #2339 | O seed grava a fornada como MAKE e carimba STOCK_CONSUMED sem baixar os insumos (PROD-15) | aberta, vale | `seed.py:6258 work_order.meta[STOCK_CONSUMED_KEY] = stamped_at`. |
| #2340 | NFC-e de cartão com tipo_integracao 1: CNPJ da credenciadora, autorização e bandeira não são gravados | aberta, vale | `fiscal_focusnfe.py:734` `CARD_NOT_INTEGRATED = "2"`, `:815` no `_payment_form`. |
| #2341 | iFood: o POST /dispatch vai sem o corpo {"deliveredBy":"MERCHANT"} | aberta, vale | `ifood_callbacks.py:217-218` `dispatch()` = `send_action(order_id, "dispatch")`, sem body. |
| #2342 | iFood: DELIVERY_ADDRESS_CHANGE/DELIVERY_PHONE_CHANGE só geram alerta, não são processados | aberta, vale | `DELIVERY_ADDRESS_CHANGE` só em `tests/test_ifood_order_patched.py:408`. |
| #2343 | iFood: o evento RECOMMENDED_PREPARATION_START não é consumido | aberta, vale | `ifood_events.py:94` em `_INERT_CODES`, com motivo escrito (`99cf1d7f5`). |
| #2344 | iFood: o retry do confirm não vai até o prazo do iFood (sem retry_delays próprio) | aberta, vale | `retry_delays` só em `handlers/fiscal.py`, `notification.py`, `payment_refund.py`; nada em `ifood_status.py`. |
| #2345 | iFood com saldo pendente na retirada: falta botão no PDV | aberta, vale | `operator_orders.counter_hand_over_block` recusa o pagamento pendente do iFood no balcão. |
| #2348 | Recebimento: trocar o insumo de uma linha em peso reaplica a embalagem errada (falta reconverter no servidor) | aberta, vale | Nenhum PR mergeado reconverte o insumo no recebimento. |
| #2349 | Graph API da Meta v21.0 expira em 21/01/2027 | aberta, vale | `v21.0` em `settings.py:983,1052`, `catalog_projection_meta.py:93`, `marketing_delivery_meta.py:243`, `notification_whatsapp.py:59`. |
| #2350 | Índice por sku em orderman_orderitem e ANALYZE | aberta, vale | `orderman` `order.py:416 sku = RefField(..., db_index=False)`, sem índice. |
| #2351 | created_at__date trocado por intervalo no demand do craftsman (a metade do fomo foi feita no #1632) | aberta, vale | `craftsman` `demand/backend.py:66-67` `order__created_at__date__gte/__lt`. |
| #2352 | Ligar pg_stat_statements | aberta, vale | `pg_stat_statements` ausente fora de `docs/`. |
| #2353 | tracked_skus ainda varre Quant com distinct, deveria usar EXISTS por SKU | aberta, vale | `stockman/services/availability.py:576` `.distinct()` em `tracked_skus`. |
| #2354 | N+1 do _expand_bom em sub-fichas | aberta, vale | `craftsman/services/queries.py:584-603` `_expand_bom`, uma query por nível. |
| #2355 | Soma do total em SQL no history.py e fan-out de order_changed por item | aberta, vale | Metade: `Coalesce(Sum("total_q"))` no `history.py` (#2153); fan-out por item sem PR. |
| #2356 | Ordenação de _stock_alerts no Postgres ("5.000" contra "5") | aberta, vale | `backstage/projections/dashboard.py` `_stock_alerts` -> `current=str(total_qty)` (Decimal). |
| #2357 | DEFAULT_CANONICAL_SLOTS (9h/12h/15h) continua como fallback no código | aberta, vale | `fulfillment_window.py:100` `DEFAULT_CANONICAL_SLOTS`. |
| #2358 | Produto que entra numa coleção não dispara sinal (só a reconciliação pega) | aberta, vale | `handlers/__init__.py:557` liga `CollectionItem` (#2624), mas `catalog_projection.py:354-374` só reenvia o que já está no canal. |
| #2363 | Código morto: primary_collection_id_by_sku sem chamador | aberta, vale | `primary_collection_id_by_sku` só definida em `catalog_context.py:303`, sem chamador. |
| #2364 | Teste morto: test_webhook.py (ManyChat) em skip, reimplementar ou apagar | aberta, vale | `shop/tests/test_webhook.py` segue com `pytest.mark.skip("Manychat webhook moved")`. |
| #2365 | Backup (export_backup) não cobre RecipeEntry/RecipeVersion | aberta, vale | `backup_resources.py` só tem `RecipeRatingCriterion`, `RecipeVersionRating`, `RecipeVersionRatingScore`. |
| #2366 | Admin/Unfold não registra RecipeEntry/RecipeVersion (pode ser intencional, o CRUD é no Nuxt) | aberta, vale | Nenhum admin de `RecipeEntry`/`RecipeVersion`. |
| #2367 | make install instala sem -c constraints.txt | fechada (já resolvida) | PR #2299 (MERGED 12/11): `Makefile:54,78-92` todo `pip install` com `-c constraints.txt` (fora o `--upgrade pip`). |
| #2368 | Majors vitest 5 e typescript 7 | aberta, vale | As 12 superfícies com `typescript ^6.0.3` e `vitest ^4.1.12`. |
| #2369 | ESLint no operator-router | aberta, vale | `surfaces/operator-router` sem `eslint.config.*`. |
| #2370 | Aviso de versão do Node local (sem .nvmrc/.node-version/engine-strict) | aberta, vale | Nenhum `.nvmrc`, `.node-version` nem `.npmrc`; `engines` sem engine-strict. |
| #2371 | check_migrations.py: AlterField só de choices ainda exige o marcador expand-contract | aberta, vale | `scripts/check_migrations.py` sem exceção para `choices`. |
| #2372 | O texto do ADR-015 ("data vencida reprova a CI") diverge do check_adr015.py | aberta, vale | ADR-015 l.56, 99, 112 dizem que prazo vencido reprova; `check_adr015.py` só reprova arquivo do diff. |
| #2373 | Runbooks (postgres-lento, pagamento-divergente…) mandam rodar make diagnose-*/deploy-* sem dizer que é local | aberta, vale | Só `directive-worker-parado.md:15-18` avisa que os alvos `make` são locais. |
| #2374 | Medir como parar um worker na DO sem tirá-lo do spec, e se o token tem apps restart | aberta, vale | `go-live-cutover.md:35`: ainda não foi medido, o ensaio geral mede. |
| #2375 | data-schemas: a coluna "Lido por" do e2e_id não cita payment_efi.refund | aberta, vale | `data-schemas.md:694` `e2e_id` sem `payment_efi.refund` (que lê em `payment_efi.py:714`). |
| #2376 | business-rules.md ainda tem as seções antigas de pipeline | aberta, vale | `docs/business-rules.md` l.191, 216, 239, 317. |
| #2377 | Sonda ao vivo de texto cortado no CI; roteiros para orders, kds e production | aberta, vale | Nenhum workflow roda `test:live`/`e2e-live`. |
| #2378 | e2e do primeiro clique com navegador limpo (o mockBackend semeia o csrftoken) | aberta, vale | `mockBackend.mjs:13` põe `csrftoken` de antemão; primeiro clique só no unitário `cartFirstClick.test.ts`. |
| #2381 | PDP: medir cf-cache-status e o TTFB do rail no alpha, re-medir o CLS, decidir o rail vazio, BUDGETS para a... | aberta, vale | `config/settings.py:508-527` `BUDGETS` sem rota da PDP. |
| #2382 | Doorman não informa as tentativas de PIN que restam (PDV-20) | aberta, vale | `PinCredential.attempts_remaining` existe no Core; `backstage/services/operator.py:138` só usa `verify()`. |
| #2383 | Poll calmo quando o SSE está vivo (SMS-12, mexe na ADR-016) | aberta, vale | `useContinuousProjection.ts:101` poll fixo de 30 s. |
| #2384 | SSE próprio da Central | aberta, vale | `useOperatorHub.ts:9`: a Central ainda não tem canal SSE próprio. |
| #2387 | Produção: reputação da versão em N fornadas, série materializada, bi_production por versão (fatias 2 e 3) | aberta, vale | Fatia 2 no #3405 (`recipes/[ref]/index.vue:488-491`); fatia 3 e `bi_production` por versão sem código. |
| #2388 | Produção: plano agrupado (K1) | aberta, depende do dono | `EXCELENCIA-PRODUCAO-PLANO.md:1175` recomenda não fazer; decidir é do dono. |
| #2389 | Produção: checar insumos na abertura, "Ajustar previsto" no lote aberto (PROD-01 b/c), aviso "faltam X kg"... | aberta, vale | (a) #3660; (c) `planningReason.ts:330-334`; (b) "Ajustar previsto" sem código. |
| #2392 | Planejamento: hora do esgotamento e link direto ao insumo no Compras | aberta, vale | `production.py:1633` um `purchase_url` só para o board; hora de esgotamento sem rastro. |
| #2393 | Importar CSV de clientes e CSV/tabelão da ficha técnica | aberta, vale | `OperatorCsvImport` só em `orders-nuxt/app/pages/catalog.vue` e `PurchaseCsvTools.vue`. |
| #2394 | Compras: quantidade editável na revisão (CMP-09), menu sem "Contar" para quem não tem permissão (CMP-12), w... | aberta, vale | `purchaseSections.ts:128-135` sem filtro de permissão; `NuxtPagination` cru em `materials.vue:316`, `suppliers.vue:304`. |
| #2395 | B.I.: bases que não fecham, faturamento contra troco (BI-16); "já levado ao plano" (BI-23) | aberta, vale | `bi.ts:549` (copy do BI-16 no #2153); `bi-nuxt/app/pages/index.vue:181-198` sem estado "já levado". |
| #2396 | Marketing: lista em cartões abaixo de md, com baseline (MKT-14); anúncios e campanhas na busca (MKT-21) | aberta, vale | `settings/campaigns.vue` sem lista em cartões; `suite_search.py:200` só campanhas. |
| #2397 | Marketing: "Preparando os destinos" e "O prazo venceu antes de todos os destinos iniciarem" ainda usam "des... | aberta, vale | `marketingResult.ts:91,133` ainda dizem "destinos". |
| #2398 | Marketing: mensagens de integridade marketing_delivery_* com jargão ("payload", "token") | aberta, vale | `marketing_delivery_attempts.py:525,798,838`, `marketing_delivery_runtime.py:138` com payload/token/directive. |
| #2399 | Marketing: fonte única do rótulo acessível de formulário | aberta, vale | Nenhuma fonte única de rótulo acessível no Marketing. |
| #2401 | PDV: ler a etiqueta da balança (EAN-13 com prefixo 2) | aberta, vale | Nenhum EAN/GTIN/balança em `surfaces/pos-nuxt/app`. |
| #2402 | PDV: calcular a taxa de entrega já na tela de venda | fechada (já resolvida) | PR #3312 (MERGED 22/11, `b759bc433` "a taxa de entrega aparece na tela de venda, antes do pagamento (#2402)"). |
| #2404 | Kit: variante task do OperatorPageHeader (K6) para o PDV, o Fim do dia e o Relatório | aberta, vale | `session/closing.vue:518`, `session/report.vue:58`: o kit não tem a variante `task`. |
| #2405 | Kit: casas do PIN em inglês ("pin input 1 of 4"), pede locale (MKT-23) | aberta, vale | `operator-kit/README.md:904-911`: "pin input 1 of 4" depende do reka-ui. |
| #2408 | KDS na mesa: a grade se reorganiza e o card seguinte chega armado sob o dedo | aberta, vale | `useKdsGridSettle.ts` (#2195) trava o toque na reorganização; falta decidir a espera do card. |
| #2409 | Autorização do gerente pelo celular (frente de servidor) | aberta, vale | `manager_approval` só PIN ou crachá no próprio dispositivo (`operations.py:3373`). |
| #2410 | Aba que trava no celular, perfil num celular real (PDV-08) | aberta, depende do dono | Perfil de desempenho num celular de verdade (#2143). |
| #2415 | Ações do Admin de regras dizem "Ativar/Desativar", falta o par Pausar/Ativar | aberta, vale | `shop/admin/rules.py:263,268` "Ativar/Desativar regras selecionadas". |
| #2416 | Admin: códigos crus nas mensagens de alerta; erro técnico só para o dono (ADM-12) | aberta, vale | `notice_label` (#2176) e `SYSTEM_TYPES`; falta o cartão só do dono no Admin. |
| #2417 | help_text/verbose_name com travessão (pede migração) | aberta, vale | 13 help_text/verbose_name com travessão (ex.: `buyman/models/contact.py:55`), quase todos em `packages/`. |
| #2418 | Copy do tile "Divulgar o lote" na Central | aberta, vale | `backstage/projections/hub.py:171` "Divulgar". |
| #2419 | Comparar o orig do fornecedor na NF-e de compra | aberta, vale | `backstage/services/purchase.py` só lê GTIN/NCM/CEST, sem `orig`. |
| #2420 | Painel autônomo da Produção sem alerts/ e recipes/ (decisão de segurança registrada) | aberta, depende do dono | Pergunta ao dono do #827 sem resposta; sem endpoint de alertas na Produção. |
| #2421 | Link de pagamento pelo ManyChat não chega ao cliente e devolve sucesso (O3b) | aberta, depende do dono | Label `depende-do-dono`; comportamento do ManyChat. |
| #2422 | Stripe ainda em cs_test_ (O3c) | aberta, depende do dono | `checks.py:1558` SHOPMAN_E027; chave live é credencial do dono. |
| #2423 | Portal iFood: cadastrar /api/webhooks/ifood/events/ na homologação | aberta, depende do dono | Rota existe (`webhooks/urls.py:18`); cadastro no portal iFood é externo. |
| #2424 | Validade do certificado na Focus (pede token de revenda) | aberta, depende do dono | `check_integration_drift.py:54` sem Focus; precisa do token de revenda. |
| #2425 | modFrete 2×9, cross-check de subTotal, rejeição 501, chave MaxMind | aberta, depende do dono | modFrete e 501 dependem do contador; `MAXMIND_LICENSE_KEY` ausente nos segredos. |
| #2426 | Shop.place_id da loja no ar (sem ele não aparece o convite do Google) | aberta, depende do dono | `Shop.place_id` existe (`shop.py:132`); o valor é dado do banco vivo. |
| #2427 | TaOn: medir o link de rastreio e submeter o modelo de WhatsApp de saída | aberta, depende do dono | Medir por parada pede corrida viva (rodada C1 a C7, #2489). |
| #2428 | TaOn multi-parada: stops[].status não documentado, homologar | aberta, depende do dono | Homologação multi-parada depende da rodada C1 a C7 (#2489). |
| #2429 | Smoke real e ativação da confirmação no mapa do checkout | aberta, vale | Config pública no ar: `address_map_confirmation_enabled: true`; falta o smoke visual autenticado. |
| #2430 | Prova humana do Web Push em Android e iPhone | aberta, depende do dono | Prova de web push em iPhone físico. |
| #2431 | Hostname central. (a Central virou Shopman Apps): DNS e DO | fechada (já resolvida) | PR #3852 (MERGED 02/12, "todo app de operador só em sistema."): nenhum `central.` nos `.do/*.yaml`; `registry.json:158 "operator_host": "sistema"`. |
| #2432 | "REIMPRESSÃO" no lugar de "2a VIA" | aberta, depende do dono | `receipt_escpos.py:474 *** 2a VIA ***`; #898: decisão do dono. |
| #2433 | Venda de balcão tomar a reserva de uma sacola web quando todo o estoque físico está reservado | fechada (já resolvida) | PR #944 (MERGED 22/09, "reserva de carrinho cede"): `shop/adapters/stock.py:338 reserve_ceding_cart_holds`, chamado em `shop/services/stock.py:806`. |
| #2435 | Backfill de first_name dos contatos gravados com o nome inteiro | aberta, depende do dono | Backfill de nome de cliente é dado de cliente (#1305). |
| #2436 | Seção "Sobre" da casa (foto do Sr. Nelson) | aberta, depende do dono | Seção "Sobre a casa" e foto dependem do dono (#1000). |
| #2437 | Tile "Clientes" na Central | aberta, depende do dono | `hub.py` `_REGISTRY` sem Clientes; spec de deploy (#492). |
| #2438 | Carga do dado real do Dia 1 (B5) | aberta, depende do dono | Carga espera a decisão B5 do dono (#1673). |
| #2439 | execution_digest para as versões de receita anteriores ao #1308 | aberta, depende do dono | Carimbo retroativo de `execution_digest` é decisão do dono (#1308). |
| #2440 | Métrica "Rendimento" da ficha, da massa e da etiqueta | aberta, depende do dono | "Rendimento" da ficha e da massa, fora de escopo deliberado (#1439). |
| #2441 | "Pausar em todos" com motivo gravado (G22) | aberta, depende do dono | `catalog.vue:890` "Pausar em todos" existe; motivo gravado é decisão do dono. |
| #2442 | Gestor: colunas lembradas por pessoa; "Esc volta à visão salva" | aberta, depende do dono | `orders-nuxt/app/pages/index.vue:772` lembra por posto; por pessoa é decisão de produto (#1406). |
| #2444 | Marketing: MKT-09, MKT-16, MKT-29 (prévia, "Rascunho salvo", vocabulário) | aberta, depende do dono | MKT-09, MKT-16 e MKT-29 pedem decisão (#2154). |
| #2445 | Decisões soltas: SMS-09, LOJA-09, frase do cartão na encomenda, W6/W1, F12, KDS-07/18, CEN-06/09, STA-01, d... | aberta, depende do dono | Lista de decisões do dono. |
| #2446 | Inventário 12/11: 44 pendências incertas a conferir | aberta, vale | Checklist-mãe: `receipt_escpos.py:515 "Não é documento fiscal."`; Playwright em 1.63.0. |
| #2450 | iFood: vincular os itens reais do cardápio da Nelson na revisão de vínculos | aberta, vale | Código no #2451; a prova (pedido real com `source=external_code`) é dado vivo. |
| #2452 | Desenho D nos outros apps de operador (depois do Gestor) | aberta, vale | Só o #2331 (Gestor) no desenho D. |
| #2455 | iFood: ligar o widget do chat no Gestor de produção | aberta, depende do dono | Autorizar o widget nos outros dispositivos com o login do dono no Portal. |
| #2456 | Foto do Lemon Sour Wewi (REFRI-LEMONSOUR-WEWI-255) abaixo de 500 px | fechada (já resolvida) | PR #3354 (MERGED 23/11): `config/product_photos.py:35 "REFRI-LEMONSOUR-WEWI-255": "refri-lemonsour-wewi-255.v2.webp"`. |
| #2464 | Corridas TaOn: o Pronto de entrega e encomenda pergunta as sacolas (Gestor e Cozinha) | aberta, vale | Volumes por gesto à parte (`OrderCardMenu.vue:32`, `KdsTicketModal.vue:7`); o Pronto não pede a quantidade. |
| #2465 | Corridas TaOn: hora certa de chamar e corrida agendada para encomenda | aberta, depende do dono | Previsão pós-go-live (decisão de 13/10) e corrida de prova; sem código de agendamento. |
| #2466 | Corridas TaOn: código de entrega opcional por regra do Admin | aberta, vale | `codigo_confirmacao` lido em `courier_machine.py:689`, sem RuleConfig nem mensagem ao cliente. |
| #2467 | Corridas TaOn: tempos reais das corridas no B.I. e na previsão | fechada (duplicada da #2465) | Primeira metade no #3264 (MERGED 22/11); a segunda (previsão lê o histórico) é o pedido da #2465, que fica. |
| #2468 | Corridas TaOn: espelho da corrida no Painel e 'Montar corridas' leva à página Entregas | aberta, vale | `CourierRideMirror` só em `delivery.vue`, nada no Painel. |
| #2473 | Central: mismatch de hidratação no rail impede promover o Playwright ao gate | aberta, vale | `surfaces/contracts.json`: exceção `browser` do hub vence em 14/12/2026 (#3750). |
| #2489 | TaOn: rodar a rodada de homologação (sondas L1 a L8 e C1 a C7) e registrar o resultado | aberta, depende do dono | Tabela "Onde anotar" L1 a C7 vazia em `courier-machine-homologacao.md`; rodada pede o dono. |
| #2495 | TaOn: homologar a tabela de motivos de cancelamento por fase (10 antes do aceite; 12, 33, 37 e 40 depois) | aberta, depende do dono | Tabela no #2504; resultado C4/C5 não anotado. |
| #2497 | TaOn: corrida agrupada (U) segue a corrida agrupadora | aberta, depende do dono | `grouped_into` ausente; depende de medir o erro 97 em corrida real. |
| #2498 | TaOn: medir na homologação a desistência (will_reopen), a leitura depois dela e o 429 | aberta, depende do dono | Corpos C3 não medidos; pede corrida com desistência. |
| #2501 | Hora 12h45: fixtures de teste e mocks de prévia ainda escrevem a hora como HH:MM em campo de exibição | aberta, vale | 52 ocorrências de `_display: "HH:MM"` nos mocks; `mockBackend.mjs:38`. |
| #2502 | Admin: hora cheia sai "9h00" na coluna de data nativa do Django (o resto da suíte escreve "9h") | aberta, vale | `config/formats/pt_BR/formats.py` `TIME_FORMAT = r"G\hi"`. |
| #2503 | operator-kit: renomear clockHHMM, que agora devolve "15h50" | aberta, vale | `clockHHMM` em 5 arquivos de `surfaces/`. |
| #2507 | Entregas: segunda API de serviço de entrega, além da TaOn | aberta, depende do dono | O dono ainda não nomeou o serviço. |
| #2508 | Entregas: link da corrida ao entregador da casa enviado pelo WhatsApp da loja, sem toque | aberta, depende do dono | `useCourierCall.ts:262` abre o WhatsApp à mão; automático pede modelo na Meta. |
| #2509 | Entregas M2b: localização ao vivo do entregador da casa (Gestor e página do pedido) | aberta, vale | Partes a-d nos #3075, #3076, #3077, #3078 (MERGED); falta conferir o critério de pronto do dono e o aviso por push. |
| #2512 | Suporte: página própria em /support na Central | aberta, vale | `hub-nuxt/app/app.vue:123-124` painel por `?support=1`, sem `pages/`. |
| #2513 | Suporte: tempo real por SSE no painel | aberta, vale | `eventstream.py` sem canal de suporte. |
| #2514 | Suporte: anexos no chamado | aberta, vale | Suporte sem anexo (`support.py` sem FileField). |
| #2517 | Privacidade: aviso no banco vivo para conexão de IA liberada sem operador declarado | aberta, vale | `undeclared_ai_connections` só em `privacy_inventory.py:497` e teste. |
| #2518 | Privacidade: versão dos documentos legais quando a lista de IA mudar no ar | aberta, espera o I11 | `legal.py:44 LEGAL_VERSION = "2026-11-24"`; o pronto depende da Concierge ao vivo. |
| #2519 | Privacidade: país de cada provedor de IA na frase de /privacidade | aberta, vale | `privacy_inventory.py:268-292` `AIProcessor(key, name, hosts)`, sem país. |
| #2522 | Selo em sentença: regenerar os retratos visuais que mostram selo | fechada (já resolvida) | PR #2523 (MERGED 17/11); job visual verde: Surfaces Gate run 47967954562 (fila, 08/12, todos os jobs success) e Retratos presos ao macOS run 47896113191 (07/12, success). |
| #2527 | Entregas M4: página do pedido da corrida da casa, custo por serviço e acerto do dia | aberta, vale | Acerto do dia (#3262), custo por serviço (#3148), tempos (#3264); falta teste da página do pedido da corrida da casa. |
| #2529 | Tabelão: erro de preço inválido na célula, Enter/setas entre linhas e colar várias colunas | aberta, vale | `CatalogBulkGrid.vue` sem setas nem aviso de inválido. |
| #2530 | Compras: medir reconhecimento do item e embalagem na conferência por exceção | aberta, vale | `material_source` ausente; `_material_for_item` em `purchase_invoice_nfe.py:733`. |
| #2540 | iFood: disponibilidade de item do Gestor nunca chega à loja real (catálogo travado) | aberta, depende do dono | Escrita no catálogo real do iFood: `catalog_projection_ifood.py:175 ensure_catalog_write_allowed`. |
| #2541 | iFood: reler o pedido no iFood para pegar divergência sem evento (e handshake sem confirmação) | aberta, vale | `fetch_order` só na ingestão e no ORDER_PATCHED; sem releitura periódica. |
| #2552 | Entregas M1b: id_mch vira ride_ref, letras viram RideState nos consumidores, nome do serviço do cadastro, SHOPMAN_MACHINE no registro | aberta, depende do dono | M1b-a #3006 e M1b-b1 #3118 no main; M1b-c espera corrida real. |
| #2560 | 'Sai às HH:MM' pela fornada do dia e copy 'fica pronto' (EXCELENCIA-PDV F3) | aberta, vale | `product_readiness.py` usa declarada ou mediana de 30 dias, não a fornada do dia. |
| #2561 | Busca de clientes não casa pedaço de ref (EXCELENCIA-PDV F4) | aberta, vale | `guestman/services/customer.py:178 Q(ref__icontains=query)`. |
| #2564 | Venda sem conexão: despacho à Cozinha e alerta de falta com o pedido certo (EXCELENCIA-PDV F7) | aberta, vale | Sem teste do KDS da venda guardada nem do alerta com pedido remoto. |
| #2566 | EXCELENCIA-PDV: jornadas não percorridas pela tela (cancelar e estornar, sem conexão, fechar e abrir o caixa, Tela do cliente, Cozinha, 375 px) | aberta, vale | Harness #2581; J7, J10, J6 ao vivo; falta a jornada sem conexão. |
| #2578 | PDV encomenda: cliente e endereço ainda abrem diálogo no assistente (resto do P2-8, WP-E10) | aberta, vale | #2774 pôs o endereço cadastrado no assistente; cliente e endereço novo ainda abrem outra tela. |
| #2579 | PDV: jornada J5 (encomenda de outro dia) como spec ao vivo, depois do harness do WP-E12 | aberta, vale | Nenhum spec em `e2e-live/` leva encomenda até Pronto. |
| #2601 | Concierge: dois casos de equipe que a regra local não acha sem contexto (msg-109, msg-596) | aberta, espera o I11 | Concierge: `triage.classify_rules` e `concierge_reply_eval`. |
| #2614 | CI: em PR só de docs, os testes que leem docs/ rodam só na fila | aberta, vale | `ci-escopo.md:111-113` ainda diz que rodam só na fila; medição não feita. |
| #2618 | iFood Merchant: telas e turnos múltiplos para a homologação (F1) | aberta, depende do dono | #2629 e #3051 no main; faltam os vídeos e o módulo Merchant (#2328). |
| #2619 | iFood Catalog: categoria, complementos e PATCH de options para a homologação (F2) | aberta, depende do dono | #2624 no main; falta gravar os 3 cenários. |
| #2620 | iFood Review: módulo de avaliações para a homologação (F3) | aberta, depende do dono | #2627 no main; faltam os pedidos de teste do dono e a gravação. |
| #2621 | iFood Financial: chamado separado e checklist (F4) | aberta, depende do dono | Chamado do Financial no portal do iFood. |
| #2628 | Horário especial do calendário com intervalo (vários turnos num dia de exceção) | aberta, vale | `business_calendar.py:251` horário especial é um turno só. |
| #2631 | Comércio conversacional: planejar X2 a X6 e os degraus D3 a D7 depois do adaptador pronto | aberta, espera o I11 | Planejamento X2 a X6 e D3 a D7 do comércio conversacional. |
| #2633 | B.I.: placar de de-para (benchmark_alias_matchers) mostra modelo sem preço como US$ 0 | aberta, vale | `matcher_benchmark.py:588` `Price(price_in or 0.0, ...)`, custo zerado. |
| #2640 | picomatch corrigido: tirar GHSA-fc5q-39xc-vjpf da allowlist do npm audit | aberta, vale | Advisory GHSA-fc5q-39xc-vjpf `patched=null`; allowlist vence 17/12/2026. |
| #2642 | PDV WP-E1: jornada J3 ao vivo e roteiro com capturas (R$ 6 assinado vira R$ 30) | aberta, vale | Harness no main; `j3-desconto-com-gerente.live.spec.ts` não existe. |
| #2645 | Entregas F7b: posição do entregador com hora e idade visível (store_position, SSE, sonda) | aberta, depende do dono | #2933 no main ("não fecha a #2645"); falta a conferência na primeira corrida real. |
| #2650 | Gravar em Linux as baselines visuais de pos-nuxt e marketing-nuxt (tirar o visualRunner macOS) | aberta, vale | `surfaces/contracts.json:33,68` `visualRunner: "macos-15"`. |
| #2652 | Merchant Center: liberar 'retirada no mesmo dia' e 'disponibilidade na loja' (requisitos na página do produto) | aberta, depende do dono | G14a #2657, WP-L02 #2659, G14b #2660 no main; falta o dono pedir a revisão no Merchant Center. |
| #2664 | Chip de conexão do selo compacto: o estado num toque, sem jargão | aberta, vale | `OperatorCompactSeal.vue:36` ícone; o toque abre o trocador, não o estado. |
| #2665 | PDV: venda sem conexão com aval do gerente não sincroniza (de #2577) | aberta, vale | `offlineSaleStore.ts:50` apaga `manager_approval`. |
| #2671 | Compromissos: limpeza da tabela congelada COMMITMENTS.md (25/11/2026) | aberta, vale | `docs/coordination/COMMITMENTS.md` existe; 7 marcas `DEPRECATED(remove by 2026-11-25)`. |
| #2694 | Não retirado: aplicar no app vivo a transição pronto→cancelado de web e whatsapp (WP-G11) | aberta, depende do dono | #3333 no main; falta o teste de balcão com o dono (WhatsApp real). |
| #2702 | Leitura direta do Stockman com data futura não aplica a regra da sobra (API REST desmontada, Stock.available/promise) | aberta, vale | `_resolve_channel_scope(channel_ref)` sem data; mudança no Core do Stockman pede autorização. |
| #2711 | conversational-commerce: validar esquemas, exemplos e vetores com jsonschema fora do pacote (F1) | aberta, espera o I11 | Nenhum teste valida `conversational_commerce/schemas` fora do pacote. |
| #2721 | Gestor WP-G08: o que a promessa em risco ainda não cobre | fechada (já resolvida) | Itens 1 #2839, 2 #3120, 3 #3010, 4 `66a5d88ec` (#2809, fechada), 5 `5ffbfd550`, 6 #2977, 7 #2950, 8 #3303, 9 #3021 (todos MERGED); 10 sem retrato do Gestor (`orders-nuxt` só tem ícones PWA); 11 nada a fazer (#2717, comentário de 19/11). |
| #2732 | conversational-commerce: reclamação sobre algo anterior reabre o caso (correlação, F9) | aberta, espera o I11 | `correlation.py` sem regra de reabrir caso por reclamação. |
| #2735 | Entregas F8: conferir sozinho o despacho sem resposta da TaOn (courier.reconcile) | aberta, vale | `courier.reconcile` ausente; travada pela #2822 e #2489. |
| #2749 | Loja: o que o acompanhamento ainda não diz do dinheiro porque depende do shop | aberta, vale | Itens 1 e 2 feitos (#2770, #3000); `order_tracking.py:560` (item 5) segue. |
| #2766 | PWA e capacidade do Orders instalam o Chromium do zero na fila (npx playwright install --with-deps) | aberta, vale | `surfaces-gate.yml:519,535` `playwright install --with-deps chromium`. |
| #2776 | PDV: rodar a sonda de texto cortado com o funil novo da encomenda e a lista de endereços (WP-E9) | aberta, vale | `copy-overflow.live.spec.ts` sem rodada registrada. |
| #2783 | PDV: reconferir no runner gratuito as dez execuções dos testes de componente (na primeira semana de volta a ele) | aberta, vale | `CI_LINUX_RUNNER` não existe; nenhuma execução válida para contar. |
| #2790 | Concierge: os prazos da fila (P15) do perfil da Nice lidos do ChannelConfig, depois do WP-06 | aberta, espera o I11 | `profile.py:190,275` lê as constantes; `verification.deadlines` existe. |
| #2801 | Marketing: a voz do anúncio ao cliente ainda diz "saiu do forno" (modelo do seed, conferência da IA e fixtures) | aberta, vale | `seed.py:8950 "Saiu do forno"`; troca no alpha pede reseed. |
| #2803 | Omotenashi Gate ainda grava cache npm na fila | aberta, vale | `omotenashi-gate.yml:127,356` `cache: npm`. |
| #2813 | iFood: IFOOD-260924-K76 "Pronto" desde 09/10, sem nenhum fato do iFood gravado | aberta, depende do dono | K76 ficou de fora no #2817; conferir no portal do iFood. |
| #2816 | operator-kit: comentários e nomes de teste ainda chamam o token de altura de 44 px (#2814) | aberta, vale | 16 ocorrências de 44 px nos 9 arquivos citados. |
| #2822 | TaOn: sonda --window recebe code 24 (formato de data da listagem v1) | aberta, vale | `courier_machine_probe.py:229` `since.strftime(...)` sem mudança. |
| #2831 | Concierge: tirar os propósitos de IA concierge e triage, sem chamador desde o WP-08 | aberta, espera o I11 | `ai.py:30,33,53` e `privacy_inventory.py:401` seguem com `concierge`/`triage`. |
| #2832 | Concierge: restos de dado do laço do agente (contadores de token, transcrição de ferramenta, camada agent do placar) | aberta, espera o I11 | `models/concierge.py:70,72,178-179` seguem. |
| #2835 | Spec do app vivo diverge do blueprint .do (IFOOD_MERCHANT_ID e envs só no vivo) | aberta, depende do dono | Divergência entre o app vivo e o blueprint (`IFOOD_MERCHANT_ID`). |
| #2838 | Teste instável: test_products_exclude_a_listing_outside_its_canonical_validity falha sob -n 6 | fechada (já resolvida) | PR #3639 (MERGED 26/11, commit `38a4b27d4`, fechou a #3637, mesmo teste): causa nomeada, `datetime.date` no `subTest()` não serializa sob xdist; rótulo em ISO. |
| #2853 | N5: a junção da sombra sem caminho até o pedido quando a conversa não tem cliente nem telefone (175 unknown) | aberta, espera o I11 | #2888 cobre o assinante ligado; o resto depende da identidade da Concierge. |
| #2856 | Adaptador da Nice: fechar a matriz de conformidade (11 K de adaptador que dependem do N7 e do N9) | aberta, espera o I11 | N7 no #2866; os 9 K restantes dependem do N9 da Nice. |
| #2860 | Storefront E2E local: toda abertura da loja estoura no networkidle (passa só na fila) | aberta, vale | 19 `networkidle` em `test_storefront_e2e.py`. |
| #2863 | Corpus anonimizado: arquivar a versão legal 2026-11-20 depois do deploy e atualizar o aviso de observação no ManyChat | aberta, depende do dono | Item 1 feito (#3564, `legal.py:91`); item 2 no painel do ManyChat. |
| #2889 | Conversa (ManyChat): build_order_conversation devolve título e frase vazios | aberta, vale | `conversation.py:87-88` lê `title`/`message` que `TrackingPromiseData` não tem. |
| #2906 | Loja: prévia do #2905 falhou 1 vez em 6 em 1366 (o aviso de falta no envio não apareceu) | aberta, vale | Nenhum PR explica o travamento de 38 s no commit. |
| #2910 | Concierge: equipe achada 11/13 no placar com modelo (msg-109 e msg-596) | aberta, espera o I11 | msg-596 resolvido; msg-109 espera o WP-13 da Concierge. |
| #2922 | Concierge: msg-90 e msg-100 vão à equipe sem precisar com o deepseek-flash | aberta, espera o I11 | Rótulo do conjunto da Concierge. |
| #2935 | Concierge: a resposta às perguntas frequentes pela IA a partir das FAQs (braço B do WP-18) | aberta, espera o I11 | FAQ composta pela IA da Concierge; pede a palavra do dono. |
| #2938 | WP-12: medir os atos de pedido no placar e o "desfaz" da última mudança | aberta, espera o I11 | WP-12 (sacola na conversa). |
| #2943 | Concierge: mensagem que chega durante um deploy se perde em silêncio (o ManyChat não reenvia) | fechada (já resolvida) | Item 1: #2946 (MERGED 21/11) escreve a causa (reinício do container, não deploy); item 2: `shopman/storefront/concierge/inbound_sweep.py` + `test_concierge_inbound_sweep.py`, estendida ao WhatsApp no #3587; item 3 não se aplica (a causa não foi o drain). |
| #2952 | PDV: fila de vendas sem conexão barra o fechamento com toast atrás do diálogo, sem o botão que envia | aberta, vale | `usePosCashSession.ts:214` `cashCloseBlockedByQueue` por toast; depende da venda sem conexão. |
| #2953 | PDV: no Fim do dia, fechar o caixa com venda a conferir não chama o gerente e fica mudo | aberta, vale | `session/closing.vue` sem revisão das vendas guardadas. |
| #2955 | Seed: peças com ficha fora do PRODUCTION_PLAN ficam sem lote futuro (Fendu, Tabatière, Pão de Hambúrguer, Bâtard...) | aberta, depende do dono | `seed.py` `PRODUCTION_PLAN` com 12 receitas; quantidade diária é do dono. |
| #2998 | Seed: valores 'a conferir' das fichas dos itens da casa (#2925) | aberta, depende do dono | Notas "a conferir" no `seed.py` (4343, 4569, 4620, 4636, 4673, 5085). |
| #3004 | WP-16: submeter e ligar o modelo concierge_resposta_pronta (espera o aval do dono) | aberta, espera o I11 | `verification.py:69` existe; o flow no ManyChat não se prova pelo repo. |
| #3020 | Concierge: responder ao cliente pela tela do Gestor (o Gestor como caixa de entrada do WhatsApp) | aberta, espera o I11 | Gestor como caixa de entrada da Concierge, funcionalidade nova. |
| #3033 | Placar de conversa: lastro medido contra o sistema (gabarito de fatos), não só pela trava das regras da casa | aberta, espera o I11 | Placar de conversa da Concierge. |
| #3040 | Concierge: a conferência antes do envio passa a valer (alternativa segura por motivo, modo enforce na configuração da casa) | aberta, espera o I11 | Conferência antes do envio em modo enforce, medida em produção. |
| #3194 | PDV: sessão derrubada logo depois do login volta ao login vazio, sem dizer por quê (P2-15 do WP-E9) | fechada (já resolvida) | PR #3308 (MERGED 22/11, "Fecha #3194", reproduzido na pilha isolada com capturas): `OperatorLogin.vue:54 "Sua sessão terminou"`. |
| #3286 | Loja: recusas do envio por mudança na conta ainda mostram texto do Core | aberta, vale | `customer_inactive\|customer_identity_changed\|session_anonymized` ausentes no checkout e no storefront. |
| #3290 | Loja: conferir num celular de verdade o toque em "Usar este endereço" com o teclado aberto | aberta, depende do dono | Pede um Android de verdade com Chrome. |
| #3311 | Taxa de entrega: a origem diz "Tabela do bairro/CEP" quando a taxa veio da distância | fechada (já resolvida) | PR #3314 (MERGED 22/11, "Fecha #3311"): `pos.py:4950-4955` `zone` só se `match_delivery_zone` casa, senão `distance`/`default`; teste `test_taxa_origem_diz_a_verdade.py`. |
| #3319 | PDV sem conexão: a comanda local em montagem se perde se a página recarregar | aberta, vale | Sem rascunho persistido da comanda; depende da venda sem conexão. |
| #3325 | TaOn: sonda do PUT (editar a corrida em andamento) sem console | aberta, vale | `courier_probe_write.py:16` o `PUT` da v2 segue de fora. |
| #3327 | PDV: a linha partida pelo rateio do desconto fixo (revisão, save e disparo cientes do grupo) | aberta, vale | `shop/modifiers.py:983` gate por `origin_channel != "pos"`; #3336 fez só a loja. |
| #3339 | Concierge: a bateria de pedidos com o leitor de IA do turno vivo (Haiku), medida fora da CI | aberta, espera o I11 | Modo `BATERIA_LEITOR=ia` (#3341) pronto; falta rodar com a chave do dono. |
| #3350 | PDV: chip Cliente apertado na barra da comanda a 1024 px | aberta, vale | Nenhum PR mexeu na barra da comanda a 1024 px. |
