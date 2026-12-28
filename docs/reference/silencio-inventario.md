# Inventário do silêncio — a dívida da meia-correção

> Medido em **05/09/2026**, no `main` (`089d164a8`), por
> `make test-silent-swallow all=1` (`scripts/check_silent_swallow.py`).
> Regenerar com o mesmo comando; a coluna **Estado** é a única escrita à mão.

## Remedição de 14/12/2026 (K2, #3918)

No `main` `d3bb8e9f2`, o gate (`make test-silent-swallow all=1`) acha **uma** contradição só:
`packages/craftsman/shopman/craftsman/contrib/demand/backend.py`. A régua do K2 é mais dura
que a do gate: **nenhum engolimento mudo sem marcador**, com ou sem vizinho que grita.

`shopman/shop` e `shopman/storefront` estão **zerados** nessa régua, e a trava é
`test_shop_e_storefront_sem_engolimento_mudo_sem_marcador` em
`shopman/shop/tests/test_silent_swallow_gate.py` (raízes em `K2_RAIZES_ZERADAS`; raiz nova
entra quando a onda dela zerar). Os 12 sítios que restavam, e o que cada um virou:

| Sítio | Decisão |
|---|---|
| `handlers/__init__.py`, registro dos sinais da produção e do catálogo | a guarda de `ImportError` saiu: Craftsman e Offerman são dependência do orquestrador, e ela só escondia receptor quebrado |
| `services/reschedule.py`, ticket da cozinha | a guarda de `ImportError` saiu: o modelo do ticket já carrega no boot, e ela liberava remarcar pedido que já está na cozinha |
| `presentation/account.py`, data de nascimento | a guarda saiu: `DateField` formatado não falha |
| `adapters/_notification_templates.py`, texto do Admin | `logger.warning`: a mensagem sai com o texto padrão, não com o da loja |
| `marketing_security_signals.py`, geração de autorização | `logger.error`: a permissão mudou e as autorizações abertas seguem valendo |
| `services/fomo.py`, estoque do selo | `logger.warning`: `check` não levanta; se levantar, é defeito |
| `services/social_publish_rules.py`, regra da plataforma | `logger.warning`: os padrões passam por cima da regra que o operador ligou |
| `concierge/answer_reading.py`, sacola e pedidos | `logger.warning`: a Concierge responderia como se não houvesse sacola nem pedido |
| `services/session_transfer.py`, segunda tentativa | marcador: a linha cai em "unavailable" e a pessoa vê a diferença |
| `concierge/conversation_eval.py`, `_Rollback` | marcador: é o fim do replay, que desfaz o banco |

O que resta na régua do K2, por raiz (arquivos · sítios): `packages/` 13 · 17,
`shopman/backstage` 4 · 6, `surfaces/` 83 · 134. São as próximas ondas da #3918.

### Superfícies: o Storefront (DEV-2026-1207)

`surfaces/storefront-nuxt` está **zerado** (38 arquivos, 63 sítios). A trava é
`test_superficies_sem_engolimento_mudo_sem_marcador`, no mesmo arquivo (apps em
`K2_SUPERFICIES_ZERADAS`). A falha que o cliente precisa saber virou estado na tela:

| Sítio | Decisão |
|---|---|
| `pages/finalizar.vue`, chave "usar pontos" | a chave volta ao estado da sessão e o toast diz que não deu; antes ficava ligada sem o desconto no total |
| `pages/pedido/[ref]/index.vue`, comentário para o Google | "Não deu para copiar" com o comentário selecionável; antes a pessoa colava nada no Google |

Os outros 61 ganharam o marcador com o motivo: storage negado (vale a memória da página),
releitura de fundo (a tela mantém o que tinha e a próxima volta relê), telemetria, ou o aviso
que o composable já dá (`useCartState`, `useReorder`, `useFavoritesState` avisam e relançam;
quem chama só não deixa a rejeição solta). A guarda de conta (`middleware/account.ts`) segue
mandando para a tela de entrar quando a sessão não responde, agora declarada.

### Superfícies: Produção, KDS e Marketing (DEV-2026-1208)

`production-nuxt` (6 · 10), `kds-nuxt` (4 · 6) e `marketing-nuxt` (1 · 2) estão **zerados**, e
a trava cobre também `bi-nuxt`, `purchase-nuxt` e `hub-nuxt`, que já estavam em zero. A falha
que o operador precisa saber virou estado na tela:

| Sítio | Decisão |
|---|---|
| `kds-nuxt/app/pages/[ref].vue`, seguir a estação no celular | aviso de tela "Os avisos desta estação não chegam a este dispositivo", com "Tentar de novo", e a linha "Avisos ligados" some; antes ela ficava dizendo que os avisos estavam ligados |

Os outros 17 ganharam o marcador com o motivo: storage, som e vibração do navegador, o QR da
etiqueta (o código do lote se digita no leitor) e as releituras coalescidas da Produção (o
`refresh` do `useFetch` não lança; a falha aparece no erro da tela).

### Superfícies: o kit e o PDV (DEV-2026-1214)

`operator-kit` (14 · 21) e `pos-nuxt` (7 · 12) estão **zerados** e entram na trava. O kit só
ganhou marcadores (nenhuma API pública muda). No PDV, a falha que o gerente precisa saber virou
fato que não se perde:

| Sítio | Decisão |
|---|---|
| `pos-nuxt/app/composables/useDrawerLock.ts`, sensor da gaveta que parou | o toast "O gerente foi avisado" só sai depois que o aviso subiu; se não subiu, diz que o aviso não chegou, pede para avisar o gerente e traz "Tentar de novo"; antes saía primeiro e mentia com o servidor fora |
| `pos-nuxt/app/composables/useDrawerIdleWatch.ts`, gaveta esquecida aberta | aviso que caiu na rede (ou 502, 503, 504) tenta de novo na volta seguinte; antes o episódio ficava sem aviso ao gerente. Recusa do servidor (4xx) não repete |

Os outros 31 ganharam o marcador com o motivo: storage, som do navegador (`soundBlocked` avisa
na tela), selo do ícone, captura de ponteiro, quadro sem código da câmera, cadeia de fila das
releituras do PDV, relato da atualização do app (telemetria), a sondagem de capacidade do
servidor (o que lança ali é o próprio log), o registro do papel do comprovante (o movimento
fica sem `receipt_result`, "sem confirmação"), e dois rastros de B.I. da trava da gaveta
(tentativa de PIN e duração do bloqueio) que se perdem com o servidor fora, porque a venda
não espera o livro. Na régua do `catch` que só devolve um padrão (abaixo), os dois apps entram
com a base de 15/12: `operator-kit` 21 arquivos · 30 sítios, `pos-nuxt` 4 · 5.

### Superfícies: o Gestor (DEV-2026-1215)

`orders-nuxt` (13 · 20) está **zerado** e entra na trava. A falha que o operador precisa saber
virou estado na tela:

| Sítio | Decisão |
|---|---|
| `components/ChannelHealthChecklist.vue`, QR de parear a TV | o QR que não desenha some, e o passo deixa de mandar ler o QR; antes ficava um quadro em branco para a câmera ler. O endereço escrito e "Copiar endereço" seguem, e a cópia que o navegador nega avisa no toast "Não deu para copiar. Selecione o endereço e copie à mão.", com "Tentar de novo" |

Os outros 19 ganharam o marcador com o motivo: storage (rascunho das corridas, memória do
aviso do dia, consentimento de localização), captura de ponteiro do arraste, a conferência
do cartão de melhor esforço (o `reconcile_payments` do worker é a rede), a notificação local
do pedido para tratar (SSE, som e título seguem), o valor do entregador da casa (sem ele, o
total da chamada some em vez de somar com buraco), o ponto de atenção dos canais (sinal; a
aba Canais mostra a própria falha) e as releituras depois de um gesto confirmado (o `refresh`
do `useFetch` não lança; a falha aparece em "Falha ao atualizar os pedidos", "Atualização
falhou" ou no aviso de erro de Canais e de Clientes). Na régua do `catch` que só devolve um
padrão (abaixo), o Gestor entra com a base de 15/12: 4 arquivos · 6 sítios.

Resta nas superfícies: nenhum app de `surfaces/` tem engolimento mudo sem marcador.

### Régua ampliada e base que só encolhe (14/12/2026, DEV-2026-1209)

O `except` que só faz `logger.debug` (ou nada) e depois devolve um padrão (`return` de
`None`, constante, nome ou contêiner deles; ou `continue`) some em produção tanto quanto o
`except` que só faz `debug`. O gate passou a chamá-lo de mudo (`except_fallback`). Sem
`debug`, só conta o padrão literal: `return Response(...)` sinaliza e não conta.

Nas raízes do K2 (`shopman/shop`, `shopman/storefront`, `shopman/backstage`) todo silêncio
sem marcador conta, e a dívida que já existia mora em `scripts/silent_swallow_base.json`,
por arquivo, cada sítio como `função @ lugar do except nela | linha do except | impressão
da função`. A base nunca ganha chave: consertar um sítio e criar outro não empata, e quem
mexe numa função que tem sítio na base conserta ou declara os silêncios dela no mesmo PR. A base só encolhe: o gate do PR reprova sítio
novo, sítio que saiu do código (ou arquivo apagado) e não da base, e base que ganhou sítio
em relação à base do diff. Fora das raízes do K2 o retorno padrão não pesa na contradição.
Na criação da base (arquivos · sítios): `shopman/shop` 178 · 380, `shopman/storefront`
42 · 88, `shopman/backstage` 74 · 217.

As travas são `test_shop_e_storefront_sem_engolimento_mudo_sem_marcador` e
`test_backstage_sem_engolimento_mudo_sem_marcador`: nenhum sítio fora da base.

### Superfícies: o `catch` que só devolve um padrão (DEV-2026-1210)

A régua acima conta o `catch {}` vazio e o `.catch(() => null)`. Nos apps zerados, também conta
como silêncio o `catch` que só faz `return null` (ou `false`, `[]`, `{}`, `''`, número, `return`
sem valor) e o `.catch(() => false | [] | ({}))`: `scripts/check_surface_default_return.py`.
Os 49 sítios de 15/12 (Storefront 35, Marketing 10, Produção 3, Hub 1) moram em
`scripts/surface-default-return-baseline.json`, por app e por arquivo, e a base só encolhe:
sítio novo reprova, e o que sumiu tem de sair dela (`--atualizar`).

#### A base do padrão: o Storefront (DEV-2026-1219)

`storefront-nuxt` (30 · 35) saiu da base inteiro: `"surfaces/storefront-nuxt": {}`. O que o cliente
precisa saber virou estado na tela:

| Sítio | Decisão |
|---|---|
| `components/AddressPicker.vue`, busca por nome | a busca do Google que não respondia dizia "Nenhum endereço com esse nome"; agora diz "A busca de endereço não respondeu agora." e aponta "Preencher manualmente", como a busca de CEP. Na loja sem a chave do Maps, pede o CEP |
| `utils/share.ts`, "Enviar resumo" do pedido | desistir da folha do sistema segue sem reação; a folha que o sistema recusa avisa "Não deu para abrir o compartilhar." com a ação "Enviar pelo WhatsApp" |

Os outros 33 ganharam o marcador com o motivo: storage negado ou marca ilegível, API do navegador
ausente (visibilidade, conexão, modo instalado, chave de acesso), telemetria da troca de versão,
URL que não é navegação interna, o JSON de datas fechadas do servidor (o `date_refusal` recusa a
data), encoding malformado (recusa no proxy; leitura no cliente no SSR) e quedas que já têm estado
na tela (cópia do Pix, "Pronto, pode voltar ao computador", entrada aqui mesmo quando a ponte ao
navegador do sistema falha, frase genérica do erro).

#### A base do padrão: Marketing, Produção e Hub (DEV-2026-1222)

`marketing-nuxt` (5 · 10), `production-nuxt` (3 · 3) e `hub-nuxt` (1 · 1) saíram da base inteiros.
Dois viraram conserto (achados do revisor): o resumo do agendamento com fuso inválido, que apagava
"Agendada para", mostra a hora do dispositivo; e a alocação de códigos da pesagem que falhava por
rede, e nunca mais era tentada, volta na próxima volta do poll. Os outros 12 ganharam o marcador com
o motivo: no Marketing, o fuso inválido dos outros três sítios do agendamento já vira "O timezone da
loja é inválido. Recarregue a tela." em `resolveSchedule`, o rascunho que não grava não faz a tela
dizer "salvo", e o resto é storage, selo do dispositivo sem a API e telemetria; na Produção, o agente
local que não responde em tablet (a próxima rota é o relay) e o link que não é URL (o formulário
avisa); no Hub, o ícone em PNG que não resolve, com o de reserva.

#### A base do padrão: o operator-kit (DEV-2026-1222)

`operator-kit` (21 · 30) saiu da base inteiro, sem mudar a API pública do kit. O que o operador
precisa saber virou estado na tela:

| Sítio | Decisão |
|---|---|
| `composables/usePwaUpdate.ts`, troca de versão | o `false` do worker que recusa a troca fazia o botão só voltar a "Atualizar agora"; o `OperatorPwaUpdatePrompt` agora diz "Não deu para atualizar agora. A tela segue na versão atual." e o botão vira "Tentar de novo"; a marca da troca que não entrou sai, para o boot seguinte não relatar troca que não houve |
| `utils/localDeviceAgent.ts`, corpo do agente | o 200 sem JSON virava `{}` e a impressão contava como aceita; agora é "O agente respondeu sem confirmar." e quem chama segue para o relay |

Os outros 28 ganharam o marcador com o motivo: storage negado ou marca ilegível (sessão, giro,
lembrete do posto, trilha da lista, divisória de painéis, relato da troca de versão), API do
navegador ausente, valor que não é data ou hora nos campos `Ui*Field`, URL que não resolve (ícone
de reserva, link que o navegador cuida, mesma origem e casa por padrão), telemetria, cookie da
atividade do dispositivo, controlador de contêiner não exposto e encoding malformado que o proxy recusa.

#### A base do padrão: Gestor e PDV, e a base zera (DEV-2026-1224)

`orders-nuxt` (4 · 6) e `pos-nuxt` (4 · 5) saíram da base, e ela zerou: nenhum app da régua tem
`catch` que só devolve um padrão sem marcador. O que o operador precisa saber virou estado na tela:

| Sítio | Decisão |
|---|---|
| `components/PosAddressAutocomplete.vue`, CEP do Recebimento | a consulta que não respondia dizia "Não achamos esse CEP. Confira os números"; agora diz "Não conseguimos consultar o CEP agora. Preencha os campos abaixo.", como a loja, também quando o Google falhou junto (o aviso dele mandava digitar o CEP já digitado) |

Os outros 10 ganharam o marcador com o motivo: no Gestor, o mapa do Google que não carrega (fica
o desenho próprio), a evidência do iFood que não é URL segura, o rascunho das corridas e a
notificação local; no PDV, a visibilidade sem a API (a trava por ociosidade segue), as duas guardas
contra cobrança duplicada (o `false` já vira mensagem e o fechamento não segue) e o rascunho da
comanda (quem chama avisa na comanda local).

### `shopman/backstage`, 15/12/2026 (DEV-2026-1206)

No backstage não resta `pass` nem `debug` mudo sem marcador; a trava é
`test_backstage_sem_pass_nem_debug_sem_marcador`, no mesmo arquivo. Os 6 sítios saíram da base
do K2, que no backstage fica em 72 arquivos e 211 sítios, todos de retorno padrão:

| Sítio | Decisão |
|---|---|
| `projections/customers.py`, identificadores e consentimentos do cliente | as duas guardas de `ImportError` saíram: os dois apps estão instalados e o orquestrador já os importa direto; a guarda faria a ficha dizer "nenhum consentimento" |
| `projections/purchase.py`, prazo declarado e prazo medido | `logger.warning` (`purchase.lead_time_declared_failed`, `purchase.lead_time_history_failed`): a sugestão cai no prazo mínimo e pode pedir tarde |
| `services/business_day.py`, carimbo do expediente | `logger.warning` (`business_day.stamp_failed`): o dia fica sem expediente congelado e, passada a janela, o fato se perde |
| `services/episodes.py`, detector do dia | `logger.warning` (`episodes.detector_failed`): o fechamento deixa de perguntar "o que houve?" |

### `shopman/storefront` fora da Concierge, 15/12/2026 (DEV-2026-1216)

Fora da Concierge, o storefront não tem silêncio sem marcador, nem de retorno padrão; a trava é
`test_storefront_fora_da_concierge_sem_silencio_sem_marcador`, no mesmo arquivo. Os 58 sítios (23 arquivos)
saíram da base do K2, que no storefront fica só com a Concierge, estacionada até 17/12: 19 arquivos e 30 sítios.
Nenhum fallback mudou: o cliente vê a mesma coisa, e a falha agora aparece no log.

| Sítio | Decisão |
|---|---|
| `api/surface.py`, recompra | trata só `Http404`, como as 10 views irmãs; o defeito na leitura deixa de virar "Pedido não encontrado." |
| `presentation/catalog.py`, `_cart_qty_by_sku` | a guarda de `ImportError` saiu: importa um módulo do próprio app |
| `presentation/account.py`, fidelidade, endereços, pedidos, avisos, preferências | `logger.warning` (`account_projection_*_failed`): a conta mostraria o cliente sem aquilo |
| `presentation/catalog.py`, favoritos, avisos pedidos, preferência alimentar, sacola | `logger.warning` (`catalog.*_failed`, `catalog_projection_session_key_failed`) |
| `presentation/checkout.py`, cliente, hoje da loja, data escolhida | `logger.warning` (`checkout_projection_*_failed`): checkout sem endereço salvo, sem pontos ou sem a data |
| `presentation/order_tracking.py`, seis textos de quando | `logger.warning` (`order_tracking.*_failed`): o acompanhamento sairia sem a hora ou o dia |
| `presentation/cart.py`, dia pedido e hora limite | `logger.warning` (`cart.planned_for_display_failed`, `cart.deadline_display_failed`) |
| `presentation/home.py`, sacola e "pedir de novo" | `logger.warning` (`home.cart_context_unavailable`, `home.reorder_context_failed`) |
| `api/tracking.py`, título e mensagem da loja | `logger.warning` (`tracking.copy_title_failed`, `tracking.copy_message_failed`): o cliente vê o texto padrão |
| `api/views.py`, nome na recusa de estoque e próxima abertura | `logger.warning` (`checkout_stock_refusal_product_name_failed`, `closed_shop_hint_failed`) |
| `api/account.py`, data do dispositivo e WhatsApp da padaria | `logger.warning` (`account.datetime_format_failed`, `storefront_account_support_whatsapp_failed`) |
| `constants.py`, DDD da loja | `logger.warning` (`storefront.default_ddd_failed`): o telefone ganha o DDD padrão do código |
| `cart.py`, cliente da sacola | `logger.warning` (`cart.customer_link_failed`): o cliente vê o preço de quem não entrou |
| `services/stock_alerts.py`, foto e nome no aviso | `logger.warning` (`stock_alerts.image_url_failed`, `stock_alerts.first_name_failed`) |
| `presentation/order_history.py`, data | `logger.warning` (`order_history_projection_datetime_format_failed`) |
| `presentation/product_detail.py`, sacola | `logger.warning` (`product_detail_projection_session_key_failed`) |

Os outros 21 ganharam o marcador com o motivo: recusa que volta ao cliente com o código (cupom, troca para Pix),
entrada ilegível que vale o padrão documentado (troco, data do rascunho, data da linha, linha e quantidade da sacola, carimbo
do passo extra, marcador do aviso, hora de fechar, link e ref do aviso de estoque, número e data do selo de
estoque), a corrida da exclusão da conta,
o usuário da equipe sem cliente, o recibo de privacidade sem chave (exportar e excluir não se oferecem) e o check que
roda antes do migrate.

### `shopman/backstage`, a base: serviços, modelos e permissões (DEV-2026-1217)

Serviços, modelos e `permissions.py` estão **zerados** (27 arquivos, 51 sítios de retorno padrão) e saíram da base
do K2, que no backstage fica em 45 arquivos e 160 sítios (`api/` 56, `projections/` 100, `data_readiness/` 3,
`admin/` 1). A trava é `shopman/backstage/tests/test_k2_silencio.py` (pedaços em `K2_BACKSTAGE_ZERADOS`): nenhum
silêncio sem marcador neles, nenhum sítio deles na base, e cada evento abaixo em `warning` ou acima. Nenhum retorno
mudou. A falha que muda dinheiro, o que alguém vê, deixa de usar a configuração da loja ou lê torto um dado gravado
por nós virou `logger.warning` com evento nomeado (23):

| Sítio | Decisão |
|---|---|
| `services/refund_retry.py`, cobrança do pagamento atrasado | `refund_retry.late_payment_intent_unreadable` (pedido e cobrança): a tentativa leva chave nova e o gateway pode devolver duas vezes |
| `services/cash_tolerance.py`, `permissions.py`, `services/pos_hardware.py`, `services/episodes.py` | `cash_tolerance.shop_lookup_failed`, `cash_difference_audience_lookup_failed`, `pos_drawer_idle_lookup_failed`, `episodes.config_unavailable`: a configuração da loja deixa de valer e vale o padrão |
| `services/purchase.py`, nome da loja, total da nota, recibo, contagem e prazo do fornecedor | `purchase.shop_name_failed` (o pedido sai assinado "Loja"), `purchase.invoice_total_unreadable` (a conferência do total da linha deixa de rodar), `purchase.receipt_moment_unreadable`, `purchase.receipt_volume_count_unreadable`, `purchase.supplier_lead_time_unreadable` |
| `services/pos.py`, `services/pos_hardware.py`, `services/pos_terminal.py`, números do dispositivo e da configuração | `pos.drawer_duration_unreadable` (o zero entra no B.I. da gaveta), `pos_hardware.config_int_unreadable`, `pos_terminal.config_int_unreadable` |
| `services/courier_reminder.py`, carimbo gravado | `courier_reminder.stamp_unreadable`: o lembrete volta a valer |
| `services/integration_readiness.py`, NCM e CNPJ | `integration_readiness.ncm_scan_failed` (zero diria "nenhum produto sem NCM"), `integration_readiness.shop_document_failed` |
| `services/day_similarity.py`, estações, calendário e episódios | `day_similarity.seasons_unavailable`, `day_similarity.calendar_unavailable`, `day_similarity.episodes_unavailable`: a sugestão da produção compara com dias que não são parecidos |
| `services/blind_prep_codes.py`, calendário | `blind_window.calendar_failed`: a janela conta dia corrido |
| `services/recipe_matching.py`, insumos e uso | `recipe_matching.materials_unavailable`, `recipe_matching.usage_unavailable` |
| `services/order_board_layout.py`, arrumação guardada | `order_board_layout.stored_columns_invalid`: o quadro volta ao padrão sem dizer por quê |

Os outros 28 ganharam o marcador com o motivo: entrada torta que o chamador recusa ou trata como ausente (número,
data, URL, UUID, bearer), corrida de idempotência que a volta seguinte relê (`print_jobs`, `production`,
`kitchen_ticket_print`, `prep_checklist`), credencial de PIN ausente (`operator`, `sign_in_audit`), e a conferência
do fantasma, que já vira a linha WARNING do comando.

### `shopman/shop`, o dinheiro: pagamento e caixa (15/12/2026, DEV-2026-1218)

Primeira onda da seção `shopman/shop` da base do K2 (#3918), pela ordem do dinheiro. Nos 16
arquivos de pagamento e caixa não resta silêncio sem marcador, nem o de retorno padrão; a trava
é `test_dinheiro_do_shop_sem_silencio_sem_marcador`, no mesmo arquivo. Os 50 sítios saíram da
base, que no shop fica em 162 arquivos e 330 sítios. Nenhum `raise` novo; todo retorno segue igual.

| Sítio | Decisão |
|---|---|
| `adapters/payment_efi.py`, `payment_mock.py`, `payment_stripe.py`: `get_status`, `check_gateway_status`, `_local_intent`, `gateway_payment_intent_id` (7) | marcador: o intent inexistente volta como resposta própria (`not_found`, `error`, `None`, vazio), que o chamador já distingue |
| `adapters/payment_stripe.py`, prazo da disputa | sem prazo devolve vazio antes do `try`; prazo ilegível vira `logger.warning` (`stripe.dispute_due_by_unreadable`): quem responde pode perder o prazo do chargeback |
| `adapters/_payment_link.py`, corte do link | `logger.warning` (`payment_link.expires_by_unreadable`): o link sai sem o corte do atendimento |
| `services/payment.py`, retido do não retirado | `logger.warning` (`payment.retained_q_unreadable`): o estorno devolveria também o que era da loja |
| `services/payment.py`, meio atestado no balcão e autorização sem intent | `logger.warning` (`payment.terminal_tender_amount_unreadable`, `payment.asserted_at_terminal_lookup_failed`, `payment.gateway_authorization_intent_missing`) |
| `services/payment.py`, `pix_switch_blocker`; `services/pos.py`, `_pix_payment_policy_error` | marcador: a recusa da política volta como o motivo |
| `services/house_account.py`, elegibilidade e limite | as duas guardas de `ImportError` saíram (o Guestman está instalado e o orquestrador o importa direto); limite gravado e ilegível vira `logger.warning` (`house_account.limit_unreadable`); limite ausente segue "sem limite" sem log |
| `handlers/card_authorization.py`, `handlers/payment_timeout.py` | `logger.warning` (`card_authorization.order_missing`, `payment_timeout.order_missing`, `payment_timeout.deadline_unreadable`) |
| `services/pix_confirmation.py`, hora da captura | `logger.warning` (`pix_confirmation.captured_at_unreadable`) |
| `services/lot_pricing.py`, desconto e contexto do lote | `logger.warning` (`lot_pricing.lookup_failed`, `lot_pricing.context_failed`): o item sai a preço cheio sem dizer por quê; percentual ilegível ganha marcador (zero é preço cheio) |
| `services/counter_pix.py`, `services/counter_takeover.py` (4) | marcador: sem intent local não há cobrança online a respeitar, nada a cancelar, e o webhook tardio segue o caminho normal |
| `services/pos.py` e `pos_intent.py`, conta do balcão (`_line_qty`, `_int_q`, `_payload_subtotal_q`, cancelamento de linha da comanda, desconto de linha, quantidade no rastro antifraude) | `logger.warning` (`pos.line_qty_unreadable`, `pos.amount_q_unreadable`, `pos.line_total_unreadable`, `pos.tab_line_cancel_qty_unreadable`, `pos.line_discount_unreadable`, `pos_intent.line_discount_unreadable`, `pos.audit_qty_unreadable`): a venda somaria menos do que o operador vê, o desconto dado sumiria, o rastro gravaria zero |
| `services/pos.py`, cliente no balcão (identificador, telefone, prazo de desfazer a unificação) | `logger.warning` (`pos.customer_identifier_lookup_failed`, `pos.phone_normalization_failed`, `pos.customer_merge_undo_deadline_failed`): o cadastro pode duplicar |
| `services/pos.py` (6), `pos_intent.py` (1), `pos_offline_sale.py`, `weighed_sale.py` | marcador: texto e JSON de tela, PIN recusado (`None`), opcional ilegível que é ausente, corrida perdida do insert, hora do dispositivo ilegível que volta à régua de sempre |

### `shopman/backstage`, a base: api, admin e data_readiness (DEV-2026-1223)

`api/`, `admin/` e `data_readiness/` estão **zerados** (14 arquivos, 60 sítios) e entram em `K2_BACKSTAGE_ZERADOS`.
A base do K2 no backstage fica em 31 arquivos e 100 sítios, todos em `projections/`. Nenhum status HTTP mudou:

| Sítio | Decisão |
|---|---|
| `api/kds.py` (8), views do KDS | o `logger.debug` antes da resposta de erro saiu: não emitia nada em produção. O `KDSError` é recusa de negócio, e a resposta leva a frase do serviço |
| `api/operations.py` (26), views de caixa e comanda | marcador com o motivo: a resposta leva o motivo ao operador, e a falha do sistema já vai ao log com traceback (`_falha_do_caixa`, `public_error_detail`). O `debug` fica, porque `test_exception_hygiene.py` exige log ao lado de todo `except Exception` do backstage |
| `api/feeds.py`, data da troca de canal | `logger.warning` (`feeds.switch_date_unreadable`): a data torta vira "sem data" e o canal liga ou desliga sem a janela pedida |

Os outros 25 ganharam o marcador com o motivo: a recusa que volta como erro do campo (Marketing, produção), a entrada
torta da URL que vale o padrão (limite, data, número), a prova assinada que não confere, o pedido que não existe e não
espera nota, a codificação do CSV que dá a vez à próxima e o modelo que já não está no Admin.
### `shopman/shop` fora de services, handlers e adapters: projeções, políticas, views e Admin (DEV-2026-1230)

As pastas `projections/`, `policies/`, `rules/`, `views/`, `webhooks/`, `templatetags/`, `models/` e `admin/` do shop
estão **zeradas** (24 arquivos, 58 sítios) e saíram da base do K2. A trava é
`test_projecoes_politicas_views_e_admin_do_shop_sem_silencio_sem_marcador` (pastas em `K2_SHOP_PASTAS_ZERADAS`).
Nenhum fallback mudou e nenhum `raise` entrou.

| Sítio | Decisão |
|---|---|
| `projections/cart.py` `reserved_until`, `catalog_context.py` `last_finished_by_sku`, `customer_context.py` consentimento (2), `order_tracking.py` reserva planejada | a guarda de import saiu: Stockman, Craftsman e o `consent` do Guestman estão instalados, e ela só escondia deployment quebrado |
| `webhooks/stripe.py`, cobrança e pedido do webhook | `logger.error` (`stripe.order_hooks_intent_lookup_failed`, `stripe.order_hooks_intent_reread_failed`, `stripe.order_hooks_order_missing`): o dinheiro entrou e o pedido não andou |
| `projections/checkout.py`, janela de aceite, datas, dias do cardápio, padrões do cliente | `logger.warning` (`checkout_projection_*_failed`) |
| `projections/customer_context.py`, cliente, endereços, sugestão, fidelidade (3), preferências | `logger.warning` (`customer_context_*_failed`): checkout e conta sem aquilo |
| `projections/cart.py`, datas mais cedo e primeiro dia possível | `logger.warning` (`cart.earlier_available_dates_failed`, `cart.earliest_fulfillable_date_failed`) |
| `projections/catalog_context.py`, sai do forno, leitura única, etiquetas | `logger.warning` (`catalog_context.comes_out_of_the_oven_failed`, `catalog_availability.single_read_failed`, `catalog_context.product_tags_failed`) |
| `projections/checkout_context.py`, canal e encomenda | `logger.warning` (`checkout_context.channel_missing`: só dinheiro; `checkout_context.preorder_config_failed`) |
| `projections/order_tracking.py`, título, mensagem e hora prevista | `logger.warning` (`order_tracking.copy_title_failed`, `order_tracking.copy_message_failed`, `order_tracking.eta_failed`) |
| `policies/order_date_before_batch.py`, dia com espaço, dia mais cedo, nome | `logger.warning` (`order_date_before_batch.*_failed`) |
| `policies/group_advantage.py`, mínimo do frete grátis | `logger.warning` (`group_advantage.min_order_unreadable`): o mínimo ilegível vira zero e o frete sai grátis |
| `policies/no_show_policy.py`, `policies/preorder_kitchen_policy.py`, tempos da loja | vazio vale o padrão sem log; ilegível grita (`no_show_policy.minutes_unreadable`, `preorder_kitchen_policy.minutes_unreadable`) |
| `policies/no_show_reason.py`, valores do recibo | `logger.warning` (`no_show_reason.amount_unreadable`) |
| `rules/validation.py`, zona de entrega | `logger.warning` (`delivery_zone_rule.zone_lookup_failed`): a coordenada passa sem conferir a zona |
| `views/fiscal_danfe.py`, QR do DANFE | `logger.warning` (`danfe.qr_inline_failed`): o DANFE sai sem o QR |
| `admin/channel.py`, config resolvida | `logger.warning` (`channel.resolved_config_display_failed`): o Admin mostra "-" |

Os outros 19 ganharam o marcador com o motivo: as quatro sondas do readiness (a falha volta no corpo, com a classe
do erro), o preço base de quem não tem preço no canal (o mesmo degrau do Offerman), o produto simples que não tem
componente, a recusa de data que volta ao cliente com a frase, a data ilegível que outra régua recusa, a tabela de
atributos antes do migrate, e entrada ilegível que vale ausente (hora e dia da grade, total prometível, data do
acompanhamento, centavos e meses do Admin, link do WhatsApp, dia do pedido na lista, valor do filtro `brl`).

### `shopman/backstage`, a base: projeções de pedidos, PDV, produção e compras (DEV-2026-1226)

`projections/order_queue.py` (12), `pos.py` (11), `production.py` (15) e `purchase.py` (14) estão **zerados** e entram
em `K2_BACKSTAGE_ZERADOS`. A base do K2 no backstage fica em 27 arquivos e 48 sítios, todos em `projections/`. A tela
segue de pé com o padrão; o que mudou é que a falha que a faz mentir aparece (45 em `logger.warning`, com os eventos
em `K2_BACKSTAGE_EVENTOS`):

| Sítio | Decisão |
|---|---|
| `pos.py`, turno do caixa, rotas da cozinha, lugares, pedido mínimo, nome e coordenadas da loja | `warning` com o evento que já existia em `debug`: sem o turno, o PDV diz que o caixa está fechado |
| `purchase.py`, estoque, consumo, política, fichas e entregas | `warning`: sem o estoque, tudo aparece zerado e a sugestão pede comprar tudo |
| `order_queue.py`, corrida, etiquetas da cozinha, perfil e cadastro do cliente, fila de espera | `warning`: sem o cadastro, o card perde a restrição alimentar |
| `production.py`, mise en place, encomendas ligadas, configuração e números gravados | `warning`: a ajuda da produção some ou conta zero |
| dado gravado por nós que se lê torto (pré-pago do iFood, carimbos, centavos, sugestão, desvio do lote, pedidos internos) | `warning` com evento novo `*_unreadable` |

Os outros 7 ganharam o marcador com o motivo: entrada da URL ou do filtro que vale o padrão, unidade sem conversão
(ajuda secundária), a resposta que é o próprio `False`, e o valor ausente que é o caso normal.
### `shopman/shop` fora de services, handlers e adapters: a raiz, `management/` e `omotenashi/` (DEV-2026-1231)

Os módulos da raiz do shop, `management/` e `omotenashi/` estão **zerados** (26 arquivos, 49 sítios) e saíram da
base do K2, que no shop fica só com `services/`, `handlers/`, `adapters/` e `conversational/` (estacionado até
17/12). A trava é `test_shop_fora_de_services_handlers_adapters_sem_silencio_sem_marcador`, que cobre o shop inteiro
fora dessas quatro pastas. Nenhum fallback mudou e nenhum `raise` entrou.

| Sítio | Decisão |
|---|---|
| `dynamic_collections.py` "Saiu do forno", `lifecycle.py` despacho para a cozinha, `omotenashi/context.py` histórico (2) | a guarda de import saiu: Craftsman, Orderman e Offerman estão instalados, e `services.kds` é do próprio app |
| `modifiers.py`, cliente do desconto, desconto manual, taxa combinada pelo operador | `logger.warning` (`discount_modifier.customer_lookup_failed`, `discount_modifier.manual_value_unreadable`, `delivery_fee.agreed_override_unreadable`): o pedido sai sem o desconto ou com a taxa calculada |
| `lifecycle.py`, ticket da cozinha | `logger.warning` (`lifecycle.kds_ticket_lookup_failed`) |
| `dynamic_collections.py`, "Saiu do forno" | `logger.warning` (`fresh_from_oven.query_failed`): a coleção sai vazia |
| `loyalty_config.py`, pontos, selos e níveis | vazio vale o padrão sem log; ilegível grita (`loyalty_config.value_unreadable`, `loyalty_config.tier_threshold_unreadable`) |
| `apps.py`, espera entre alertas de estoque | `logger.warning` (`stock_alerts.cooldown_unreadable`) |
| `realtime.py`, configuração da loja | `logger.warning` (`realtime_config_shop_lookup_failed`): vale o settings |
| `ai_governor.py`, tokens do provedor | `logger.warning` (`ai_governor.usage_token_unreadable`): o gasto do dia sai menor |
| `management/commands/check_card_machines_out.py`, hora da saída | `logger.warning` (`check_card_machines_out.out_at_unreadable`): a maquininha fica sem alerta |

Os outros 34 ganharam o marcador com o motivo: os oito checks de deploy que rodam antes do migrate, os contribs
opcionais de `apps.py`, as sondas (pool, cache da telemetria, git do release), a resposta "não configurado" da IA,
o fim do fluxo do SSE, o host que não é o do Admin nem a sonda, a URL e a porta redigidas inteiras, o modelo que o
comando não acha, e entrada ilegível que vale ausente ou o padrão (número da divergência de endereço, teto de
gasto, opções do produto, dias da compra, percentual e custo da revenda, instante do backup, URL da mídia). As
políticas congeladas fora de `policies/` (`purchase_policy.py`, `resale_markup.py`) não podem ganhar símbolo, então
ali o silêncio se declara.

### `shopman/shop`, pedido, fiscal, estoque e produção (15/12/2026, DEV-2026-1220)

Segunda onda da seção `shopman/shop` da base do K2 (#3918). Nos 27 arquivos de pedido e commit,
fiscal, estoque e produção não resta silêncio sem marcador, nem o de retorno padrão; a trava é
`test_pedido_fiscal_e_estoque_do_shop_sem_silencio_sem_marcador`, no mesmo arquivo. Os 49 sítios
saíram da base. Nenhum `raise` novo; todo retorno segue igual.

| Sítio | Decisão |
|---|---|
| `adapters/purchase_invoice_nfe.py` (`rapidfuzz`), `handlers/_stock_receivers.py` (Guestman), `services/recipe_bom.py` (Craftsman), `services/production.py` (Orderman e o próprio orquestrador) | as quatro guardas de import saíram: o `rapidfuzz` é dependência do `pyproject.toml` e o backstage já o importa direto; os outros são apps instalados |
| `adapters/fiscal_focusnfe.py`, nome e CNPJ do emitente, número e série devolvidos | `logger.warning` (`focus_nfe.shop_name_lookup_failed`, `focus_nfe.shop_document_lookup_failed`, `focus_nfe.int_unreadable`): a nota sairia sem o emitente, ou o documento sem número |
| `services/order_composition.py`, `order_edit.py`, `order_helpers.py`, `order_undo.py`, `customer_orders.py`, `channel_switch.py`, `no_show.py`, `kitchen_eta.py`, `reschedule.py` (valor gravado e ilegível) | `logger.warning` com evento nomeado; a ausência normal (vazio) sai antes do `try`, sem log |
| `services/order_view_link.py`, revisão do link | `logger.warning` (`order_view_link.rev_unreadable`): um link revogado voltaria a abrir o pedido |
| `services/operator_orders.py`, troco e espera da fornada | `logger.warning` (`operator_orders.change_for_unreadable`, `operator_orders.waiting_for_the_batch_failed`) |
| `handlers/confirmation.py`, `handlers/delivery_auto_complete.py` | `logger.warning` (`confirmation.order_missing`, `stale_new_order_alert.order_missing`, `confirmation.deadline_unreadable`, `delivery_auto_complete.order_missing`) |
| `services/made_to_order.py`, `checkout_defaults.py`, `package_opening.py`, `quality.py`, `stock.py` (fila de espera e capacidade do dia), `production.py` (base da fórmula), `adapters/production.py`, `_stock_receivers.py` (foto e prazo do aviso), `purchase_invoice_nfe.py` (piso da sugestão) | `logger.warning` com evento nomeado: a falha muda o que a cozinha reserva, o que a nota de compra sugere ou o que o aviso diz |
| `adapters/stock.py` (5) e `_stock_receivers.py`, id de hold | marcador: id fora de `hold:<pk>` não é hold do Stockman |
| `services/order_edit.py`, `customer_orders.py` (selo da sessão), `sessions.py`, `reschedule.py` (recusa), `purchase_invoice_nfe.py` (unidade), `production.py` (corrida do insert), `running_low.py`, `package_opening.py` (sugestão), `recipe_bom.py` | marcador: resposta própria do contrato (`None`, `False`, a mensagem da recusa), acesso negado, corrida perdida |

### `shopman/shop`, fila de espera, iFood, entrega e notificação (15/12/2026, DEV-2026-1225)

Terceira onda da seção `shopman/shop` da base do K2 (#3918). Nos 29 arquivos da fila de espera,
do iFood, da entrega e dos avisos não resta silêncio sem marcador, nem o de retorno padrão; a
trava é `test_fila_ifood_entrega_e_aviso_do_shop_sem_silencio_sem_marcador`, no mesmo arquivo, e
o dinheiro de fora ilegível tem prova por comportamento em `test_ifood_direct.py`. Os 54 sítios
saíram da base. Nenhum `raise` novo; todo retorno segue igual.

| Sítio | Decisão |
|---|---|
| `services/waitlist.py` (Stockman), `services/customer_notice.py` (Offerman), `adapters/_sms.py` (Doorman), `services/user_notifications.py` (`django_eventstream`) | as guardas de import saíram: são apps e dependências instalados; no push em lote, a falha de import cai no `except Exception` que já grita |
| `services/ifood_orders.py` e `adapters/courier_machine.py`, valores em reais | o ausente vale zero antes do `try`, sem log; o ilegível vira `logger.warning` (`ifood_orders.money_unreadable`, `courier_machine.money_unreadable`), e o subsídio ilegível também (`ifood_orders.benefit_unreadable`) |
| `adapters/catalog_projection_ifood.py`, preço, disponibilidade e complemento | `logger.warning` (eram debug): o iFood diverge da casa até a próxima projeção |
| `services/ifood_accept_sync.py`, `ifood_events.py`, `ifood_handshake.py`, `ifood_merchant.py`, `ifood_schedule.py` (prazos, horas e valores de fora) | `logger.warning` com evento nomeado: o operador perderia o prazo, a hora combinada ou o valor |
| `services/courier.py`, `own_fleet.py`, `delivery_distance.py`, `geocoding.py`, `adapters/courier_machine.py`, `handlers/courier_sync.py` | `logger.warning` com evento nomeado: hora da central, intervalo e teto configurados, parada sem ponto, coordenada ilegível, Directive sem pedido |
| `services/notification.py`, `customer_notice.py`, `adapters/_notification_templates.py`, `notification_whatsapp.py` | `logger.warning`: o aviso sairia sem prazo ou data, com o template cru, ou a recusa do WhatsApp ficaria sem motivo; a data ausente sai antes do `try`, sem log |
| `services/waitlist.py`, próxima fornada, datas e reserva | `logger.warning` (eram debug): quem espera deixa de ver a próxima fornada |
| `ifood_events.py` (instante), `ifood_evidence.py` (2), `ifood_merchant.py` e `ifood_review.py` (corpo), `ifood_orders.py` (contagem), `catalog_projection_ifood.py` (bootstrap), `courier_position.py` (2), `own_fleet.py` (precisão), `ride_plan.py`, `courier_own_fleet.py`, `dispatch_handoff.py`, `courier_machine.py` (código de erro), `notification_email.py`, `user_notifications.py`, `push_endpoints.py`, `phone_confirmation.py`, `waitlist.py` (saldo) | marcador: falha fechada de validação, resposta própria do contrato (`None`, vazio, "sem informação"), entrada do dispositivo descartada, corrida benigna |

### `shopman/shop`, disponibilidade, calendário, acesso, catálogo e receita (15/12/2026, DEV-2026-1228)

Quarta onda da seção `shopman/shop` da base do K2 (#3918). Nos 26 arquivos não resta silêncio
sem marcador, nem o de retorno padrão; a trava é
`test_catalogo_calendario_e_acesso_do_shop_sem_silencio_sem_marcador`, no mesmo arquivo. Os 49
sítios saíram da base. Nenhum `raise` novo; todo retorno segue igual.
Eventos novos: `availability.expand_bundle_failed`, `business_calendar.load_shop_failed`,
`business_calendar.time_unreadable`, `business_calendar.weekday_hours_unreadable`, `business_calendar.closed_date_unreadable`,
`business_calendar.closed_range_unreadable`, `holiday_calendar.regional_date_unreadable`, `customer.phone_normalization_failed`,
`auth.confirmed_customer_name_failed`, `kds_alerts.follow_since_unreadable`, `product_readiness.production_adapter_failed`,
`lead_time.product_lookup_failed`, `attributes.coerce_failed`, `demand.shelf_history_failed`, `episodes.disrupted_days_failed`,
`staging_autopilot.order_missing`, `nutrition_from_recipe.value_unreadable`, `unit_weight_from_recipe.percent_unreadable`.
Os emissores de SSE
(`handlers/_sse_emitters.py`) ficam na base: um deles também alimenta o Menuboard, estacionado.

| Sítio | Decisão |
|---|---|
| `services/availability.py` (7, Stockman e Django), `services/customer.py` (Guestman), `dietary_from_recipe.py`, `nutrition_from_recipe.py`, `unit_weight_from_recipe.py`, `derived_provenance.py` (Craftsman) | as guardas de import saíram: são apps instalados, e `dietary_from_recipe.py` já importa o Craftsman no topo |
| `services/business_calendar.py` e `holiday_calendar.py` | `logger.warning` com evento nomeado: loja que não carrega, hora, grade do dia, fechamento e feriado configurados e ilegíveis (a loja abriria num dia fechado) |
| `services/availability.py` (combo), `product_readiness.py` (2), `lead_time.py`, `attributes.py`, `adapters/demand.py`, `adapters/episodes.py`, `nutrition_from_recipe.py`, `unit_weight_from_recipe.py`, `customer.py` (telefone), `auth.py` (nome), `kds_alerts.py`, `handlers/staging_autopilot.py` | `logger.warning` com evento nomeado (vários eram debug): a disponibilidade, a promessa de prontidão, a previsão, a ficha do produto ou o aviso ao cozinheiro mudam sem dizer |
| `availability.py` (canal), `availability_copy.py`, `customer.py` (anônimo), `auth.py` (IP, conta excluída), `access.py` (2), `customer_sign_in.py`, `devices.py`, `product_readiness.py` (hora), `promotions.py`, `display_catalog.py`, `adapters/catalog.py`, `adapters/cost.py` (2), `handlers/listing_mirror.py` | marcador: resposta própria do contrato, falha fechada de acesso, entrada descartada |
| `adapters/baskets.py` (2) | marcador só no `ImportError` (o orquestrador não depende do backstage); o backstage presente que quebra ao carregar grita (`baskets.product_alias_import_failed`, `baskets.historical_sale_import_failed`) |

### `shopman/shop`, campanha, marketing e sinais da vitrine (15/12/2026, DEV-2026-1229)

Quinta onda da seção `shopman/shop` da base do K2 (#3918). Nos 24 arquivos de campanha,
marketing e sinais da vitrine (FOMO, voz da marca, experimento, avaliação do Google, IP) não resta silêncio sem marcador, nem o de retorno padrão; a trava é
`test_campanha_e_marketing_do_shop_sem_silencio_sem_marcador`, no mesmo arquivo. Os 60 sítios
saíram da base. Nenhum `raise` novo; todo retorno segue igual. O `logger` novo do agendamento entra no inventário do orquestrador.

| Sítio | Decisão |
|---|---|
| `services/campaign.py` (regra ilegível, quantidade da fornada, produto, preço, links, marca), `handlers/campaign.py` (coleções, disponibilidade, adapter de publicação), `audience.py` (data da última compra), `social_publish_rules.py` (estoque), `marketing_security.py` (prova da recusa), `fomo.py` (5), `copy_assist.py` | `logger.warning` com evento nomeado (vários eram debug): a campanha deixa de casar, o post sai sem produto ou link, o público perde quem comprou, o post promete o que acabou a prova da recusa se perde, a vitrine perde o sinal (fornada, procura, vendidos, promoção) ou o texto sugerido perde a voz da casa |
| `services/campaign_schedule.py` (9) | marcador: config torta não dispara e o card do gestor mostra "Timezone inválido" ou "Data inválida" (desenho escrito na docstring); hora de verão nunca desloca o horário escolhido |
| `services/campaign_schedule.py`, dia da semana e fim do período ilegíveis (2) | `logger.warning` (`campaign_schedule.weekday_unreadable`, `campaign_schedule.period_date_unreadable`): aqui a config torta ainda deixa a recorrente disparar (semana toda, sem limite), e o rastro fica; o retorno segue igual |
| `marketing_url_policy.py` (6), `adapters/marketing_delivery_*` (6), `marketing_security.py` (ref), `marketing_google_post.py` (2), `marketing_media_probe.py` | marcador: validação de URL e de mídia que falha fechada, Retry-After ilegível da plataforma vale a espera padrão |
| `marketing_outbox.py` (3), `marketing_delivery_worker.py` (2), `marketing_transitions.py`, `marketing_time.py`, `marketing_wave_selector.py`, `audience.py` (hora preferida), `campaign.py` (id de anúncio), `experience.py`, `google_store_review.py`, `ip_location.py` | marcador: resposta própria do contrato (código do erro, envio reprovado com motivo), corrida benigna entre workers, efeito externo desligado, dado escrito pelo próprio serviço, usuário sem cliente, cache torto que a próxima conferência regrava, IP inválido |

### `shopman/backstage` zerado: as demais projeções (DEV-2026-1227)

As outras 27 projeções (48 sítios) estão **zeradas**, e a base do K2 do backstage fica **vazia**. A trava
`K2_BACKSTAGE_ZERADOS` passa a ser a raiz inteira (`shopman/backstage/`), e `K2_BACKSTAGE_EVENTOS` guarda o evento
de cada falha que grita:

| Sítio | Decisão |
|---|---|
| `closing.py` (4), `dashboard.py`, `bi_forecast.py` | `warning` com o evento que já existia em `debug` (o do calendário da previsão ganha nome, `bi_forecast.calendar_unavailable`): o fechamento diria que não há produção pendente, o painel que não há alerta |
| dado gravado que se lê torto (carimbos, valores e horários do iFood, números e versões da ficha, fatos do conteúdo do Marketing, preço do cardápio vinculado) | `warning` com evento novo `*_unreadable` (29 ao todo, com os de cima) |
| `dashboard.py` (2), `kds.py`, `product_promise.py`, guardas de `ImportError` | saíram: Stockman, Orderman e Craftsman já se importam sem guarda no topo de outras projeções |

Os outros 15 ganharam o marcador com o motivo: rota do Admin que não existe, entrada da URL que vale o padrão, a
resposta que é o próprio `False` ou a frase da recusa, e o valor ausente que é o caso normal.

## O que esta lista é

**50 arquivos de produção** que contêm, ao mesmo tempo, duas coisas que não
deveriam conviver:

- **um relato de falha alto e correto** — `create_operator_alert`,
  `record_*_failure`, `logger.error/warning/exception`, `raise` de erro de
  domínio. O arquivo prova que alguém, algum dia, soube gritar ali; e
- **um engolimento mudo** — `except: pass`, `except → logger.debug`,
  `.catch(() => {})`, `catch {}`. São **94 sites**.

Não é uma lista de "arquivos sem tratamento de erro". É uma lista de
**contradições internas**: o mesmo autor, no mesmo arquivo, tratou um caso e
deixou o irmão calado. Essa é a assinatura da meia-correção.

## Por que ela existe

A hipótese fácil — "feature entra sem teste" — **não se sustenta**. A suíte
inteira roda em cada PR (7.780 testes coletados), são 21 checks obrigatórios
com `enforce_admins: true`, vitest nos 10 apps Nuxt, Playwright de verdade.

A causa é a **distribuição do remédio**. Dezenas de sessões trabalham em
worktrees paralelas; cada uma conserta o site exato que foi reportado e o irmão
idêntico, no mesmo arquivo, sobrevive calado. Três provas medidas:

1. `record_payment_reconciliation_failure` é chamado em 3 lugares (estorno
   Stripe, disputa, comando noturno). Os `except PaymentError: pass` de
   **authorize e capture** não têm nada. **Dinheiro saindo alerta; dinheiro
   entrando é silêncio.** A mesma assimetria no Efí: alerta no refund, engole o
   authorize — e ainda devolve `success=True`.
2. `shopman/shop/services/notification.py:522` carrega o comentário *"Isto era
   logger.debug e engoliu em silêncio o defeito que chegou ao cliente"*. Nas
   linhas **710 e 721 do mesmo arquivo** os irmãos continuam em `logger.debug`.
3. Par commit→regressão: `c5d7fa951` (25/08, "o CPF é o pedido da nota")
   resolveu metade; `ac1ff3c1e` (05/09, **11 dias depois**) resolveu a outra —
   e o canal `email` do mesmo `receipt.channels` segue inerte.

Churn compatível: `PosPaymentWorkspace.vue` levou 25 commits `fix(` em 6
semanas ("troco" reescrito 4 vezes, três delas no mesmo dia). No repositório
inteiro, **404 `fix(` contra 352 `feat(`** em 1.527 commits.

## ⚠️ O amplificador: `logger.debug` não chega a lugar nenhum

Isto muda a leitura da tabela inteira e precisa ser dito em separado.

`DJANGO_LOG_LEVEL` tem default **`INFO`**. Um `except → logger.debug` **não
emite uma linha sequer**, em lugar nenhum — nem no log do DO, nem em arquivo,
nem em serviço externo. Ele é um `except: pass` disfarçado, e o disfarce é o
problema: passa despercebido na revisão de código justamente por *parecer*
tratado.

Os números, medidos com o mesmo AST do gate (1.035 arquivos de produção
Python), porque a ordem de grandeza importa e cada corte responde outra
pergunta:

| Medida | Quantidade |
|---|---|
| Chamadas `logger.debug` em produção | **375** |
| …dentro de algum `except` | **340** |
| `except` cujo corpo é **só** `logger.debug` (mudez estrita) | **65** |
| `except` cujo corpo é **só** `pass` / `...` | **68** |
| **Sites mudos no total** | **133** |
| …destes, nos 50 arquivos com contradição interna | **94** |

As duas primeiras linhas são a superfície de risco: 340 lugares onde uma
exceção é registrada num nível que não sai. As três últimas são a dívida
acionável — handler que não faz absolutamente mais nada. A auditoria original
citou "333", que é a segunda linha desta tabela; a diferença é escopo de
varredura, não discordância.

E o segundo andar do amplificador: `SENTRY_DSN` **não estava setado em nenhum
dos dois specs** do App Platform, apesar de o `sentry-sdk` estar instalado,
pinado (2.68.1) e com o `init` pronto e caprichado em `config/settings.py`.
Código correto, inerte. Este PR acrescenta a env aos dois specs; **o DSN em si
precisa da mão do dono** — ver [`docs/runbooks/ativar-sentry.md`](../runbooks/ativar-sentry.md).

Enquanto o Sentry não estiver ligado, cada linha desta tabela é um defeito que
não tem como ser descoberto senão por um cliente reclamando.

## Como usar

Ao consertar uma linha, **uma das duas — nunca nenhuma**:

1. Faça o irmão gritar como o vizinho já grita naquele arquivo
   (`create_operator_alert` / `record_*_failure` / `logger.error` / `raise`); ou
2. Declare que o silêncio é de propósito, **com a razão**:

```python
except StaleDataError:  # silêncio-deliberado: corrida benigna, o worker relê
    pass
```
```ts
void refreshCart().catch(() => null)  // silêncio-deliberado: refresh oportunista
```

Degradação deliberada é legítima. O que não pode é ser **acidental**. O
marcador é lido por `scripts/check_silent_swallow.py` e vale na linha do
`except`, no corpo do handler, ou na linha imediatamente acima.

## Placar — o gate É BLOQUEANTE desde 08/09/2026

Ele nasceu **não-bloqueante** de propósito: reprovar 50 arquivos no dia 1 seria
ser desligado no dia 2. O portão de promoção era zerar `dinheiro` e `fiscal` —
cumprido no PR #554 — mais a base do diff parar de mentir (PR #559).

| Faixa | Arquivos | Sites | Situação |
|---|---|---|---|
| 💸 Dinheiro | 5 | 15 | ✅ **zerada** (08/09) |
| 🧾 Nota fiscal | 1 | 1 | ✅ **zerada** (08/09) |
| 🙋 Promessa ao cliente | 17 | 37 | ⬜ aberto |
| 🔧 Interno | 15 | 19 | ⬜ aberto |
| ✅ Provavelmente inofensivo | 12 | 22 | ⬜ falta só o marcador |
| **Total** | **50** | **94** | **42 arquivos / 75 sites restantes** |

✅ **Portão cumprido em 08/09/2026.** As faixas 💸 e 🧾 zeraram (PR #554: 16
sites, 16 testes travando a volta), a base do diff parou de mentir (PR #559), o
`continue-on-error` saiu do job e o check `Gate da meia-correção` é
**obrigatório** na branch protection.

**O que isso significa na prática:** um PR que toque um arquivo onde alguém já
soube gritar, e deixe o irmão calado ao lado, **não mergeia**. A saída é fazer o
irmão gritar, ou declarar o silêncio com `# silêncio-deliberado: <razão>` — as
duas são legítimas; o que não pode é ser acidental.

⚠️ **O nome do job é o identificador do check obrigatório.** Renomear
`silent-swallow-gate` no workflow sem atualizar a branch protection deixa um
check exigido que nunca chega, e o repositório trava para sempre.

⚠️ As faixas restantes (`cliente`, `interno`) seguem abertas e **não** bloqueiam
nada retroativamente — o gate só olha o diff do PR. Elas são trabalho, não
dívida travada.

### ✅ A base do diff não mente mais (pré-condição, resolvida)

O `Gate da meia-correção` chegou a reprovar o **PR #554** por um arquivo que
aquele PR nunca abriu. `resolve_diff_base` (em `scripts/check_adr015.py`,
compartilhada com o gate do ADR-015) usava a **ponta** da base como referência.
O merge ref `refs/pull/N/merge` é gerado no push e **não é refeito quando a base
anda**: o #549 entrou no meio, a ponta avançou, o `HEAD` não, e o diff passou a
mostrar as mudanças do PR alheio **ao contrário**.

A base agora sai do **pai 1 do merge ref** — o commit exato sobre o qual o merge
foi montado, imune à base andar depois. Ele é lido do objeto do commit
(`git cat-file commit HEAD`), e não de `rev-parse HEAD^1`, porque o enxerto do
`fetch-depth: 1` esconde os pais da revision walk mas não do objeto: por isso o
conserto **não custou nada de CI** e o job `quality`, que faz checkout raso,
continua como está. Sem base resolvível os dois gates **reprovam** com a razão
escrita — nunca verde por ter olhado zero arquivo.

> **08/09/2026 — o portão está cumprido.** As duas faixas estão zeradas: o gate
> passa nos 6 arquivos, e a suíte
> `shopman/shop/tests/test_silencio_de_dinheiro_e_nota.py` trava a volta de cada
> site (a falha é simulada e o teste exige alerta ou recusa — nunca silêncio).
> Repositório inteiro: de **50 arquivos / 94 sites** para **42 / 75**.
> ✅ Promovido em 08/09: o `continue-on-error` saiu e o check virou obrigatório
> no mesmo movimento — separar os dois abriria a janela em que o job reprova sem
> ninguém ter combinado isso.

### ✅ (Resolvido, PR #559) O gate reprovava por PR alheio

Achado ao rodar o gate no PR que zerou as duas faixas, e ele **precisa ser
consertado antes** da branch protection — senão o primeiro check obrigatório da
casa vai barrar PRs por arquivo que o autor nunca abriu.

`resolve_diff_base` (em `scripts/check_adr015.py`, compartilhado com o gate do
ADR-015) usa, no evento `pull_request`, a **ponta da base** como referência:

```python
return "FETCH_HEAD", f"pull_request base origin/{base_ref} (FETCH_HEAD)"
```

O raciocínio original está no docstring e é correto **enquanto o merge ref
estiver em dia**: `HEAD` é o merge sintético do PR sobre a base, então o diff
contra a base isola o PR. Mas o merge ref é gerado no push e **não é refeito
quando a `main` anda**. Quando outro PR entra no meio, `FETCH_HEAD` avança e
`HEAD` não: o diff passa a mostrar as mudanças do PR alheio **ao contrário**, e
o gate analisa arquivos de outra frente.

Foi exatamente o que aconteceu: o PR #549 entrou entre o push e o job, tocou
`shopman/shop/apps.py` — que é dívida conhecida desta lista, faixa ✅ — e o gate
reprovou o PR #554 por causa dela. Um `git merge origin/main` refez o merge ref
e o gate voltou a ver só os 7 arquivos do autor.

A base certa é a **merge-base**, não a ponta:
`git merge-base FETCH_HEAD HEAD` devolve o commit da base sobre o qual o merge
ref foi construído, e isso é imune à `main` andar. O detalhe que impede a
correção de ser de uma linha é o `fetch --depth=1` logo acima: com a base rasa
não há histórico comum para o `merge-base` calcular. É WP próprio, e mexe nos
**dois** gates que compartilham a função — por isso não entrou no PR que
descobriu.

Os 12 "provavelmente inofensivos" **não pedem conserto, pedem marcador**: são a
forma mais barata de encolher a lista sem mexer em comportamento, e o marcador
é o que impede que alguém, daqui a três meses, "conserte" um silêncio que era
de propósito.

## A tabela

Ordenada por dano: dinheiro > nota fiscal > promessa ao cliente > resto. A
coluna "já grita na linha" é a prova da contradição — é onde o próprio arquivo
demonstra que sabia relatar.


### 💸 Dinheiro — 5 arquivos, 16 sites · ✅ ZERADA

| Arquivo | Linhas mudas | O que se perde | Estado |
|---|---|---|---|
| `shopman/shop/adapters/payment_stripe.py`<br><sub>já grita na linha 582 · except_debug/except_pass</sub> | `291`, `457`, `973`, `979`, `992`, `996`, `1014` | webhook confirma no Stripe e o pedido nunca sai de pendente; ninguém soube | ✅ 08/09 — `_record_ledger_drift`: alerta em `authorize`/`capture`/`fail`/`cancel`; um marcador declarado |
| `shopman/shop/adapters/payment_efi.py`<br><sub>já grita na linha 132 · except_pass</sub> | `296`, `438` | PIX pago ou cancelado na Efí sem refletir no intent; caixa diverge | ✅ 08/09 — capture falha FECHADA + alerta; `cancel` alerta a deriva |
| `shopman/shop/services/payment.py`<br><sub>já grita na linha 447 · except_debug/except_pass</sub> | `1242`, `1405`, `1518`, `1606` | intent reaproveitável some e o cliente recebe segunda cobrança pelo mesmo pedido | ✅ 08/09 — 3 viraram `logger.warning`, 1 declarado (carimbo de throttle) |
| `shopman/shop/services/pix_confirmation.py`<br><sub>já grita na linha 432 · except_debug</sub> | `596`, `729` | PIX entra mas o alerta de falha segue aceso; operador persegue dinheiro já recebido | ✅ 08/09 — `logger.warning`, igual ao irmão `_alert` do mesmo arquivo |
| `shopman/shop/services/pos.py`<br><sub>já grita na linha 918 · except_debug</sub> | `2489` | teto de desconto da loja é ignorado; balcão libera desconto sem gerente | ✅ já fechado antes desta frente (`c79b4100f`) |

### 🧾 Nota fiscal — 1 arquivos, 1 sites · ✅ ZERADA

| Arquivo | Linhas mudas | O que se perde | Estado |
|---|---|---|---|
| `shopman/shop/adapters/purchase_invoice_nfe.py`<br><sub>já grita na linha 236 · except_pass</sub> | `984` | XML da nota do fornecedor volta ilegível e a entrada fiscal não fecha | ✅ 08/09 — magic bytes separam "não veio comprimido" (normal) de gzip corrompido (grita e recusa) |

**Fora do inventário, na mesma varredura** (o gate não os pegava porque o
`logger.warning`/`logger.debug` vinha acompanhado de outra linha, e o gate mede
mudez estrita — mas o dano é o da faixa):

| Arquivo:linha | O que se perdia | Estado |
|---|---|---|
| `shopman/shop/services/pos.py` — `fiscal_service.emit` no fecho da venda | venda sem nota: `logger.warning` e nada na tela, com o balcão vendo "Fiscal pendente" (que é o que ele vê quando está tudo certo) | ✅ 08/09 — `OperatorAlert` com o pedido no nome; desde 28/12 é `fiscal_emit_failed`, que a tela lê como "NFC-e não autorizada" |
| `shopman/shop/services/pos.py` — `fiscal_toggle_enabled`, `_sale_fiscal_hint` | toggle "Nota fiscal" some do balcão / dica diz que não há nota quando há | ✅ 08/09 — `logger.warning` |
| `shopman/shop/services/payment.py` — `cancel_stale_intents` (except externo), `_refundable_intents` | QR antigo do mesmo pedido continua pagável (pagamento em dobro); devolução sai pela metade | ✅ 08/09 — `logger.warning` |

### 🙋 Promessa ao cliente — 17 arquivos, 42 sites

| Arquivo | Linhas mudas | O que se perde | Estado |
|---|---|---|---|
| `packages/guestman/shopman/guestman/contrib/manychat/resolver.py`<br><sub>já grita na linha 119 · except_debug</sub> | `83`, `124`, `231`, `377`, `440`, `503`, `571` | contato não é resolvido no ManyChat e a mensagem nunca chega ao cliente | ⬜ aberto |
| `packages/guestman/shopman/guestman/contrib/merge/service.py`<br><sub>já grita na linha 81 · except_pass</sub> | `213`, `232`, `244`, `256`, `271`, `826`, `865`, `891` | desfazer fusão fica pela metade: pedidos e consentimentos presos no cliente errado | ⬜ aberto |
| `packages/guestman/shopman/guestman/services/customer.py`<br><sub>já grita na linha 283 · except_pass</sub> | `210` | cliente nasce sem a tabela de preço combinada e paga o cheio | ⬜ aberto |
| `packages/orderman/shopman/orderman/services/commit.py`<br><sub>já grita na linha 222 · except_pass</sub> | `329`, `419`, `459` | encomenda perde a marcação e o lembrete véspera; cliente esquece de retirar | ⬜ aberto |
| `packages/stockman/shopman/stockman/contrib/alerts/handlers.py`<br><sub>já grita na linha 130 · except_debug</sub> | `127` | alerta de estoque baixo não vira tarefa; produto acaba sem ninguém repor | ⬜ aberto |
| `shopman/shop/adapters/notification_manychat.py`<br><sub>já grita na linha 238 · except_debug</sub> | `219` | template configurado no Admin é ignorado e o cliente recebe a mensagem errada | ✅ 14/12, K2: shop e storefront sem mudo sem marcador (trava abaixo) |
| `shopman/shop/adapters/stock.py`<br><sub>já grita na linha 204 · except_debug/except_pass</sub> | `299`, `315` | reserva fica presa e o produto some da vitrine mesmo tendo estoque | ✅ 14/12, K2: shop e storefront sem mudo sem marcador (trava abaixo) |
| `shopman/shop/handlers/_stock_receivers.py`<br><sub>já grita na linha 77 · except_debug/except_pass</sub> | `44`, `117`, `231`, `299`, `305` | fornada chega e quem estava esperando não é avisado; reserva morre pendurada | ✅ 14/12, K2: shop e storefront sem mudo sem marcador (trava abaixo) |
| `shopman/shop/handlers/campaign.py`<br><sub>já grita na linha 370 · except_pass</sub> | `48` | novidade e volta de produto nunca viram campanha; cliente não fica sabendo | ✅ 14/12, K2: shop e storefront sem mudo sem marcador (trava abaixo) |
| `shopman/shop/modifiers.py`<br><sub>já grita na linha 598 · except_debug</sub> | `824` | desconto por segmento não aplica e o cliente paga sem a promoção prometida | ✅ 14/12, K2: shop e storefront sem mudo sem marcador (trava abaixo) |
| `shopman/shop/projections/order_tracking.py`<br><sub>já grita na linha 1401 · except_debug</sub> | `1299` | acompanhamento não mostra a hora do pagamento; cliente duvida se pagou | ✅ 14/12, K2: shop e storefront sem mudo sem marcador (trava abaixo) |
| `shopman/shop/rules/engine.py`<br><sub>já grita na linha 153 · except_debug</sub> | `84`, `114`, `228`, `230` | regras da casa deixam de valer sem aviso: pedido passa por gate inexistente | ✅ 14/12, K2: shop e storefront sem mudo sem marcador (trava abaixo) |
| `shopman/shop/rules/validation.py`<br><sub>já grita na linha 269 · except_debug</sub> | `100`, `124` | loja fechada ou feriado aceita pedido que ninguém vai produzir nem entregar | ✅ 14/12, K2: shop e storefront sem mudo sem marcador (trava abaixo) |
| `shopman/shop/services/fulfillment_window.py`<br><sub>já grita na linha 293 · except_debug</sub> | `111` | cliente escolhe horário genérico que a casa não combinou cumprir | ✅ 14/12, K2: shop e storefront sem mudo sem marcador (trava abaixo) |
| `shopman/shop/services/notification.py`<br><sub>já grita na linha 365 · except_debug</sub> | `710`, `721` | pedido fica sem dono identificado e a notificação some sem destinatário | ✅ 14/12, K2: shop e storefront sem mudo sem marcador (trava abaixo) |
| `shopman/storefront/concierge/service.py`<br><sub>já grita na linha 164 · except_debug</sub> | `114` | cliente autorizado é barrado no concierge do WhatsApp e fica sem atendimento | ✅ 14/12, K2: shop e storefront sem mudo sem marcador (trava abaixo) |
| `shopman/storefront/services/stock_alerts.py`<br><sub>já grita na linha 360 · except_debug</sub> | `53` | quem pediu aviso de fornada é inscrito no eixo errado e nunca avisado | ✅ 14/12, K2: shop e storefront sem mudo sem marcador (trava abaixo) |

### 🔧 Interno — 15 arquivos, 17 sites

| Arquivo | Linhas mudas | O que se perde | Estado |
|---|---|---|---|
| `shopman/shop/lifecycle.py`<br><sub>já grita na linha 379 · except_pass</sub> | `544` | ticket de cozinha do pedido cancelado continua na fila; produção vira desperdício | ✅ 14/12, K2: shop e storefront sem mudo sem marcador (trava abaixo) |
| `shopman/backstage/projections/pos.py`<br><sub>já grita na linha 939 · except_debug</sub> | `785` | balcão não vê a promoção de aniversariante e deixa de oferecê-la | ✅ 15/12, K2: backstage sem `pass` nem `debug` mudo (trava acima) |
| `shopman/backstage/projections/recipe_book.py`<br><sub>já grita na linha 757 · except_debug</sub> | `530`, `538` | receita mostra código de SKU no lugar do nome; padeiro lê cru | ✅ 15/12, K2: backstage sem `pass` nem `debug` mudo (trava acima) |
| `shopman/shop/services/checkout.py`<br><sub>já grita na linha 133 · except_pass</sub> | `202` | cadastro do cliente web não nasce numa corrida; histórico dele fica partido | ✅ 14/12, K2: shop e storefront sem mudo sem marcador (trava abaixo) |
| `shopman/shop/services/customer.py`<br><sub>já grita na linha 75 · except_debug</sub> | `310` | nome informado no pedido não gruda no cadastro; cliente segue anônimo | ✅ 14/12, K2: shop e storefront sem mudo sem marcador (trava abaixo) |
| `shopman/storefront/api/auth.py`<br><sub>já grita na linha 195 · except_debug</sub> | `147`, `284` | identidade cai para o nível fraco por segurança e a sessão volta incompleta | ✅ 14/12, K2: shop e storefront sem mudo sem marcador (trava abaixo) |
| `packages/craftsman/shopman/craftsman/contrib/demand/backend.py`<br><sub>já grita na linha 153 · except_debug</sub> | `108` | demanda calculada sem perdas; padeiro planeja fornada com número otimista demais | ⬜ aberto |
| `shopman/shop/services/production.py`<br><sub>já grita na linha 430 · except_pass</sub> | `540` | produção entra na posição padrão e o estoque aparece no lugar errado | ✅ 14/12, K2: shop e storefront sem mudo sem marcador (trava abaixo) |
| `shopman/shop/services/product_readiness.py`<br><sub>já grita na linha 114 · except_debug</sub> | `176` | hora prevista de fornada sai em fuso errado na previsão de prontidão | ✅ 14/12, K2: shop e storefront sem mudo sem marcador (trava abaixo) |
| `shopman/shop/handlers/_sse_emitters.py`<br><sub>já grita na linha 97 · except_debug</sub> | `493` | evento vai para o painel geral e a loja certa pode não ver | ✅ 14/12, K2: shop e storefront sem mudo sem marcador (trava abaixo) |
| `shopman/shop/services/courier.py`<br><sub>já grita na linha 304 · except_debug</sub> | `68` | painel não atualiza o status do entregador; operador recarrega para saber | ✅ 14/12, K2: shop e storefront sem mudo sem marcador (trava abaixo) |
| `shopman/shop/models/rules.py`<br><sub>já grita na linha 67 · except_pass</sub> | `111` | auditoria da mudança de regra sai sem o caminho antigo para comparar | ✅ 14/12, K2: shop e storefront sem mudo sem marcador (trava abaixo) |
| `shopman/shop/views/product_feed.py`<br><sub>já grita na linha 53 · except_debug</sub> | `131` | feed de produtos sai sem o nome da marca para Google e Meta | ✅ 14/12, K2: shop e storefront sem mudo sem marcador (trava abaixo) |
| `shopman/storefront/presentation/product_detail.py`<br><sub>já grita na linha 427 · except_debug</sub> | `522` | página do produto fica sem a dica de conservação padrão da casa | ✅ 17/09 — `logger.warning` (carona do favorito que anota o aviso) |
| `shopman/shop/services/whatsapp_verify.py`<br><sub>já grita na linha 53 · except_debug</sub> | `51` | pouco perdido: o erro logo abaixo grita a ausência de número | ✅ 14/12, K2: shop e storefront sem mudo sem marcador (trava abaixo) |

### ✅ Provavelmente inofensivo — 12 arquivos, 18 sites

| Arquivo | Linhas mudas | O que se perde | Estado |
|---|---|---|---|
| `packages/doorman/shopman/doorman/services/_user_bridge.py`<br><sub>já grita na linha 104 · except_pass</sub> | `40` | ausência de vínculo é o caminho normal para criar o usuário | ✅ 10/11 — já declarado (`silêncio-deliberado`, `f018df9d8`); conferido na F4b |
| `packages/guestman/shopman/guestman/contrib/admin_unfold/admin.py`<br><sub>já grita na linha 92 · except_pass</sub> | `40`, `429`, `720` | registro de admin e colunas opcionais de segmento somem da lista | ⬜ aberto |
| `packages/guestman/shopman/guestman/contrib/manychat/service.py`<br><sub>já grita na linha 134 · except_pass</sub> | `180`, `199`, `213` | identificador ausente apenas segue para a próxima tentativa de busca | ⬜ aberto |
| `packages/guestman/shopman/guestman/services/address.py`<br><sub>já grita na linha 100 · except_pass</sub> | `291` | sem contagem de uso, o endereço mais recente já serve de escolha | ⬜ aberto |
| `packages/offerman/shopman/offerman/contrib/admin_unfold/admin.py`<br><sub>já grita na linha 105 · except_pass</sub> | `49` | desregistro de admin que já não estava registrado | ⬜ aberto |
| `packages/stockman/shopman/stockman/services/holds.py`<br><sub>já grita na linha 34 · except_pass</sub> | `32` | id de reserva inválido cai no erro de domínio logo abaixo | ⬜ aberto |
| `shopman/shop/admin/shop.py`<br><sub>já grita na linha 900 · except_pass</sub> | `1252` | cor de tema inválida cai no cinza padrão da interface | ✅ 14/12, K2: shop e storefront sem mudo sem marcador (trava abaixo) |
| `shopman/shop/apps.py`<br><sub>já grita na linha 290 · except_pass</sub> | `98`, `100` | registro duplicado ou módulo ausente de tipos de ref no boot | ✅ 14/12, K2: shop e storefront sem mudo sem marcador (trava abaixo) |
| `shopman/storefront/concierge/tools.py`<br><sub>já grita na linha 373 · except_debug</sub> | `104` | cardápio do concierge cai no catálogo da loja online | ✅ 14/12, K2: shop e storefront sem mudo sem marcador (trava abaixo) |
| `surfaces/pos-nuxt/app/composables/usePosSale.ts`<br><sub>já grita na linha 1046 · catch_block</sub> | `185` | falha de rede transiente; polling segue e o desfecho aparece no chip | ✅ já declarado; 15/12, K2: PDV sem mudo sem marcador (DEV-2026-1214) |
| `surfaces/storefront-nuxt/app/plugins/errorReporter.client.ts`<br><sub>já grita na linha 20 · catch_arrow</sub> | `30` | telemetria de erro best-effort que nunca pode quebrar a loja | ✅ já declarado; 14/12, K2: Storefront sem mudo sem marcador (DEV-2026-1207) |
| `tools/pos-counter-agent/counter_agent.py`<br><sub>já grita na linha 395 · except_pass</sub> | `1004`, `1901` | faxina de serviço legado e espera de health check no instalador | ⬜ aberto |

## Arquivos citados que este PR NÃO tocou

`shopman/shop/services/pos.py` e `shopman/shop/lifecycle.py` aparecem na tabela
como **dado medido**, não como trabalho pendente desta frente: estavam em uso
por outras sessões no momento da medição. Quem for consertá-los, confira antes
se a linha ainda é a mesma — referência arquivo:linha envelhece em horas neste
repositório.

## Uma refutação, para quem for fechar as outras faixas

A auditoria descreveu o Efí como "`authorize` local falha, cai em `pass`, e a
função ainda devolve `success=True` — o sistema afirma sucesso sobre um
registro que não existe". **A metade final não se sustentava, e a verdade era
outra e mais chata**: o `reconcile_gateway_status` imediatamente acima já leva o
intent de `pending` a `captured` e já anuncia `payment_authorized`, então aquele
`authorize` NUNCA podia dar certo — era chamada morta atrás de handler mudo. O
registro existia.

O buraco de verdade estava um degrau acima: o `reconcile_gateway_status` era
chamado solto, e um `PaymentError` dele caía no `except Exception` genérico como
se fosse falha de rede — Pix recebido, livro sem lastro, `success=False` sem
alerta nenhum. Foi esse que virou falha fechada + alerta.

A lição para as faixas restantes: **o site apontado pode não ser o site
doente**. Ler o Core antes de "consertar" o sintoma é o que separa uma correção
de mais uma meia-correção.

## Como regenerar

```bash
make test-silent-swallow all=1          # relatório legível
make test-silent-swallow all=1 json=1   # JSON, para remontar a tabela
make test-silent-swallow                # só o que o SEU PR tocou (é o que a CI roda)
```

O gate não conta o próprio `scripts/`, nem testes, nem migrações, nem
`node_modules` — ver `EXCLUDED_SEGMENTS` no script. Os testes dele vivem em
`shopman/shop/tests/test_silent_swallow_gate.py`, e são simétricos de
propósito: metade prova o que deve reprovar, metade prova o que deve passar. A
segunda metade é a que mantém a ferramenta viva.
