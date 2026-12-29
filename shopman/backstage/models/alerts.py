"""OperatorAlert model."""

from __future__ import annotations

from django.db import models


def operator_alert_type_choices():
    """Choices are presentation metadata, not a database constraint.

    Keeping the callable stable prevents a new no-op ``AlterField`` migration
    every time the operational alert catalogue gains a type.
    """
    return OperatorAlert.TYPE_CHOICES


class OperatorAlert(models.Model):
    """Alerta operacional — falhas, estoque baixo, pagamentos pendentes."""

    TYPE_CHOICES = [
        ("notification_failed", "Notificação falhou"),
        ("payment_failed", "Pagamento falhou"),
        ("payment_insufficient", "Pagamento abaixo do total"),
        ("payment_reconciliation_failed", "Reconciliação de pagamento falhou"),
        ("payment_disputed", "Cartão contestado (disputa)"),
        # Estorno é a única operação que tira dinheiro da casa sem ninguém
        # olhando, e ela falha de dois jeitos diferentes: o que não saiu (o
        # cliente segue sem o dinheiro) e o que saiu no gateway e não virou
        # linha no Payman. O segundo é o pior — o saldo reembolsável local
        # continua de pé e um próximo estorno devolve duas vezes.
        ("payment_refund_failed", "Estorno falhou no gateway"),
        ("payment_ledger_drift", "Estorno saiu do gateway sem registro no livro"),
        ("webhook_failed", "Webhook falhou"),
        # Integração externa de SAÍDA (Google Geocoding, etc.) falhando. O
        # webhook é o lado de entrada; este é o de saída — que até aqui morria
        # em `logger.warning` e ninguém ficava sabendo.
        ("integration_failed", "Integração externa falhou"),
        # Volume global de códigos de entrada (SMS/WhatsApp) acima do limiar da
        # hora: sinal de disparo automático pago por mensagem (SMS pumping).
        ("login_code_volume", "Volume alto de códigos de entrada"),
        # Erro de programação (500) que morria no log do App Platform. O
        # traceback sempre existiu; o que faltava era um caminho até alguém que
        # não seja o cliente reclamando. Dedupe por (exceção + arquivo:linha).
        ("unhandled_exception", "Erro não tratado no sistema (500)"),
        # A tela de prontidão SABE que a NFC-e está em homologação e que o Pix
        # está no simulador — e esperava alguém abrir /admin/diagnostics/ para
        # contar. Este tipo é a mesma verdade, empurrada em vez de puxada.
        ("integration_config_drift", "Integração em configuração degradada"),
        # A prontidão só acusava o certificado DEPOIS de vencido, com o Pix já
        # parado. Este tipo avisa antes: 30, 15, 7 e 3 dias, e no vencimento.
        ("certificate_expiring", "Vencimento de certificado digital"),
        # A base de cidade dos dispositivos entra na imagem no build e não se atualiza
        # sozinha. Base velha não erra alto: ela responde errado em SILÊNCIO — bloco de IP
        # que mudou de operadora nomeia a cidade antiga com a mesma confiança de uma
        # leitura correta. Nenhum tipo existente serve: `integration_config_drift` é
        # configuração degradada e esta base está configurada certo; `certificate_expiring`
        # é uma data que vence sozinha e esta só avança quando alguém faz deploy.
        ("geoip_database_stale", "Base de cidade dos dispositivos desatualizada"),
        # Um check do Watchman do perfil `alerting` reprova (`check_watchman_alerts`,
        # #3960): o texto diz qual, desde quando e o que fazer. Fecha em 3 PASS seguidos.
        ("watchman_check_failed", "Conferência automática reprovou"),
        # O web-operator subiu de novo sem deploy com a loja aberta (`services/server_starts.py`, DEV-2026-1686). No
        # máximo um por dia, para o gerente conferir os pedidos do minuto; fecha sozinho no dia seguinte.
        ("server_restarted", "Servidor das telas subiu de novo sozinho"),
        # A regra de horário não conseguiu ler a grade ou as datas de fechamento
        # da loja: os pedidos seguem, mas SEM a conferência de horário.
        ("shop_calendar_unreadable", "Horário da loja ilegível"),
        ("ifood_schedule_invalid", "Agendamento iFood inválido"),
        # O cliente mexeu no pedido DEPOIS de confirmado (evento ORDER_PATCHED).
        # O pedido local continua com os itens originais: divergem os itens, o
        # total, o que a cozinha prepara, o estoque que sai e a nota. Até aqui
        # o evento era reconhecido e descartado em silêncio — dizíamos ao iFood
        # que tratamos e não tratávamos. Reconciliar é trabalho de gente
        # enquanto a Etapa 2 não existe, e por isso o alerta é `error`.
        ("ifood_order_patched", "Cliente alterou o pedido no iFood"),
        # O cliente mudou endereço/telefone de entrega no iFood. O pedido local
        # é atualizado (ou o fato é registrado, se já saiu) e o operador recebe
        # a ação que resolve: avisar o entregador ou conferir o portal.
        ("ifood_delivery_address_changed", "iFood: cliente alterou o endereço"),
        ("ifood_delivery_phone_changed", "iFood: cliente alterou o telefone"),
        # Código de evento do iFood que chega sem tratamento nesta casa. O ACK
        # sai (senão o iFood reentrega para sempre), mas nunca calado: é assim
        # que um evento novo do marketplace aparece antes de virar prejuízo.
        ("ifood_event_unhandled", "Evento do iFood sem tratamento"),
        # O PLACED chegou e o pedido não entrou aqui (o GET, o mapeamento ou o
        # banco falharam). O poll tenta de novo sozinho; quem aceita no prazo do
        # iFood, pelo Portal ou pelo app dele, é gente. Fecha quando o pedido entra.
        ("ifood_order_not_ingested", "Pedido do iFood não entrou"),
        # Um evento do iFood (confirmado, saiu, concluído, cancelado...) de pedido
        # que existe aqui quebrou ao ser aplicado e ficou sem ACK. Fecha quando o
        # evento entra ou quando o pedido chega aonde ele levaria.
        ("ifood_event_failed", "Evento do iFood não aplicado"),
        # A loja pediu o cancelamento e o iFood RECUSOU. O pedido sai do
        # "cancelamento pendente" e volta a andar; quem decide é gente: seguir com
        # ele ou tentar cancelar de novo com outro motivo.
        ("ifood_cancellation_refused", "iFood recusou o cancelamento"),
        ("concierge_identity_conflict", "Concierge encontrou identidade divergente"),
        ("stock_discrepancy", "Discrepância de estoque"),
        ("payment_after_cancel", "Pagamento após cancelamento"),
        # O Pix caiu numa cobrança já encerrada com o pedido ainda vivo (QR velho
        # ou pago duas vezes). É o financeiro de UM pedido, então é do gerente; o
        # ``payment_reconciliation_failed`` fica para o livro contra o gateway.
        ("pix_on_closed_charge", "Pix pago em cobrança encerrada"),
        # A gêmea do `payment_after_cancel`: o dinheiro chegou com o pedido
        # ainda em NEW, antes de alguém confirmar. Não é falha — é o aviso de
        # que existe pedido PAGO esperando decisão do balcão.
        ("payment_awaiting_confirmation", "Pagamento chegou antes da confirmação"),
        # Cartão da loja online autorizado (captura manual) e ninguém aceita: a
        # reserva vence no Stripe em 7 dias e o dinheiro some do pedido. O aviso
        # traz o prazo; vencido, o pedido é cancelado sem cobrança e o crítico
        # diz isso. E a recusa que o Stripe não anulou: o valor segue retido.
        ("card_authorization_expiring", "Cartão autorizado esperando aceite"),
        ("card_authorization_expired", "Autorização do cartão venceu sem aceite"),
        ("card_authorization_release_failed", "Recusa não liberou a autorização do cartão"),
        ("stock_low", "Estoque baixo"),
        # Massa, creme e recheio feitos aqui que venceram parados fora da vitrine: a ficha
        # não os usa mais. Um aviso só; fecha quando o vencido sai do estoque (#5904).
        ("in_house_stock_expired", "Insumo da casa vencido no estoque"),
        # Estoque do sistema acima do físico, pelos três caminhos: a baixa que
        # não saiu na entrega, o pedido que passou sem reserva, e o item fora
        # do catálogo em canal que exige reserva. O fechamento não enxerga
        # nenhum dos três — por isso cada um grita na hora.
        ("stock_fulfill_failed", "Baixa de estoque falhou"),
        ("stock_hold_gap", "Pedido commitado sem reserva de estoque"),
        ("stock_unknown_sku", "Pedido com SKU fora do catálogo"),
        # O contrário: reserva presa sem dono, que a varredura devolveu. A
        # vitrine ganhou disponibilidade de volta e a loja precisa saber por quê.
        ("orphan_holds_released", "Reservas órfãs devolvidas ao estoque"),
        ("marketplace_rejected_unavailable", "Marketplace rejeitado: indisponível"),
        ("marketplace_rejected_oos", "Marketplace rejeitado: sem estoque"),
        # Os dois acima nasceram com nome de marketplace e nunca chegaram a ser
        # gravados: a recusa por disponibilidade no commit vale para QUALQUER
        # canal, e é com estes dois nomes que o lifecycle escreve.
        ("rejected_unavailable", "Pedido recusado: item indisponível"),
        ("rejected_oos", "Pedido recusado: reserva não confirmada"),
        ("coupon_over_redeemed", "Cupom resgatado acima do limite"),
        ("pos_rejected_unavailable", "POS rejeitado: produto indisponível"),
        # O cardápio agrupa por coleção ATIVA e recolhe no fim quem não tem
        # coleção nenhuma. Quem tem só coleção DESATIVADA não cabe em nenhum dos
        # dois: some da loja inteira, publicado e com estoque, sem ninguém ter
        # escondido nada. É o único estado "fora do ar" que não veio de um
        # switch — e, por não ter dono, ficava invisível até um cliente reclamar.
        ("catalog_hidden_by_inactive_collection", "Produto fora do cardápio: categoria desativada"),
        # A ficha comprova um alérgeno que a lista do produto não diz (lista escrita à mão
        # trava a derivação). Um por produto; fecha quando a lista passa a dizer.
        ("allergen_missing", "Lista de alérgenos incompleta"),
        # A ficha mudou e o texto de ingredientes escrito à mão não. Um por produto.
        ("ingredients_text_outdated", "Texto de ingredientes a conferir"),
        # O desconto por horário ligado cuja janela não pega nenhum minuto de casa aberta.
        ("discount_outside_opening_hours", "Desconto fora do horário da casa"),
        ("stale_new_order", "Pedido parado aguardando confirmação"),
        # O prazo de aceite venceu e a decisão automática (aceitar ou cancelar)
        # esgotou as tentativas: o pedido segue novo e só gente resolve (DEV-2026-1381).
        ("acceptance_deadline_failed", "Prazo de aceite vencido sem decisão automática"),
        # Informativo: o cliente cancelou sozinho antes do preparo, e o aviso diz
        # o que aconteceu com o dinheiro. Não pede decisão (dono, 06/11/2026).
        ("customer_self_cancelled", "Cliente cancelou antes do preparo"),
        ("checkout_convenience_pending", "Conveniência do checkout pendente"),
        # Pedido fechado sem dono: nesta loja o telefone É a identidade, e sem
        # o vínculo o cliente fica sem histórico, fidelidade e rastreio.
        ("checkout_customer_unlinked", "Pedido fechou sem vínculo com cadastro"),
        # Encomenda não paga barrada antes da cozinha: a fornada não sai, e
        # quem cobra é gente.
        ("preorder_activation_blocked_unpaid", "Encomenda não paga barrada antes da cozinha"),
        # Exclusão de conta que não terminou. Dado de titular que continua no
        # banco é obrigação legal em aberto, não um 500 qualquer.
        ("account_deletion_incomplete", "Exclusão de conta incompleta"),
        # A exclusão apaga tudo que é nosso e limpa os campos que empurramos
        # para o perfil do assinante — mas a API pública do ManyChat não tem
        # verbo para apagar o contato de lá. Essa última parte é na mão, tem
        # prazo de 15 dias, e sem uma tarefa datada ninguém lembraria dela.
        ("manychat_contact_erasure_due", "Contato no ManyChat esperando exclusão manual"),
        # Item que a cozinha NUNCA vai ver: sem estação casada, o pedido chega a
        # pronto com o item nunca preparado.
        ("kds_unrouted_item", "Item sem estação no KDS"),
        # Entrega por central: a corrida que não abriu, a que ninguém aceitou e
        # a que a central cancelou. Nos três o pedido fica parado esperando um
        # entregador que não vem, e re-despachar ou levar por conta da casa é
        # decisão humana.
        ("courier_dispatch_failed", "Corrida não abriu na central"),
        ("courier_not_attended", "Nenhum entregador aceitou a corrida"),
        ("courier_ride_cancelled", "A central cancelou a corrida"),
        # A central abriu uma corrida que nenhum pedido da casa tem (#2497): o
        # operador confere de qual pedido ela é.
        ("courier_ride_unlinked", "Corrida da central sem pedido"),
        # Entregador da casa: o caso que ele marcou na folha "Problema" do link
        # (não atendeu, não achou, recusou, pagou de outro jeito, pedido com
        # problema). O pedido não muda sozinho: a casa liga e decide.
        ("courier_stop_problem", "Entregador da casa com problema numa entrega"),
        # A maquininha não aparece na tela enquanto está na rua (o card da saída
        # basta). Só quando passa do tempo vira alerta: "Maquininha fora há 2 h".
        ("card_machine_overdue", "Maquininha fora há muito tempo"),
        # Venda paga na maquininha cancelada ou devolvida: o sistema não fala
        # com a maquininha, então o dinheiro só volta ao cartão do cliente
        # quando alguém estorna nela. Resolve no "Estornei na maquininha".
        ("card_machine_refund_due", "Estornar na maquininha"),
        # Fiscal: nota prometida ao cliente e recusada pela regra; NFC-e barrada
        # porque o pagamento gravado é menor que o total; nota autorizada cujo
        # e-mail não saiu; cancelamento que falhou (nota válida em pé para venda
        # cancelada é passivo); e a nota que não pode mais ser cancelada (fora
        # dos 30 minutos, mercadoria já fora, devolução parcial) e espera a nota
        # de estorno, que o sistema ainda não emite: a pendência leva ao
        # contador o que ele precisa (P1-12).
        # Nenhum desses se resolve com retry — todos terminam em alguém.
        ("fiscal_emit_failed", "Emissão da NFC-e falhou após tentativas"),
        ("fiscal_receipt_promised", "Nota prometida ao cliente e não emitida"),
        ("fiscal_payment_mismatch", "NFC-e barrada: pagamento abaixo do total"),
        ("fiscal_email_failed", "NFC-e autorizada mas o e-mail não saiu"),
        ("fiscal_cancel_failed", "Cancelamento da NFC-e falhou"),
        ("fiscal_return_note_due", "Nota de estorno para o contador"),
        # Venda por marketplace indo para a nota sem identificar quem intermediou
        # (Ajuste SINIEF 22/20). A nota sai VÁLIDA e fora da regra — defeito que
        # não reclama sozinho —, e o que falta é configuração, não retry.
        ("fiscal_intermediary_not_declared", "NFC-e sem o intermediador da venda"),
        # Irmão do de cima, e a outra metade da mesma omissão: o canal é
        # marketplace, mas a casa não sabe ler o detalhamento financeiro dele,
        # então a nota sai pelo total CHEIO — com a receita da plataforma
        # dentro da base tributável.
        ("fiscal_intermediary_base_unknown", "NFC-e de marketplace com base não corrigida"),
        # Terceiro da mesma família: o cupom existe, mas não dá para saber quem
        # o patrocinou. Cupom da LOJA é desconto e derruba a base; cupom da
        # plataforma é repasse e COMPÕE a base. Sem saber, a nota sai pela base
        # cheia — declara a mais, nunca a menos — e alguém precisa conferir.
        ("fiscal_intermediary_benefit_unattributed", "NFC-e de marketplace com cupom sem patrocinador"),
        # A mercadoria SAIU (despacho ou conclusão) com a nota ainda na fila ou
        # com a emissão morta. Nenhum portão barra — é aviso, e a decisão de
        # barrar é do dono.
        ("fiscal_handoff_without_nfce", "Pedido saiu sem NFC-e autorizada"),
        # Conferência de sacolas começada e não terminada na saída: o pedido
        # saiu com volume sem bipar. Aviso, nunca portão (a mesma régua da nota).
        ("dispatch_unchecked_volumes", "Pedido saiu com sacola sem conferir"),
        # A SEFAZ recusou o GTIN de um produto: a nota já foi reemitida "SEM
        # GTIN" (a venda não espera) e o produto ficou marcado
        # (``metadata.gtin_nf_rejected``). O que sobra é gente conferir o
        # código na embalagem, no Catálogo do Gestor (corrigir ou manter sem GTIN).
        ("fiscal_gtin_rejected", "GTIN recusado pela SEFAZ; nota saiu SEM GTIN"),
        # A NFC-e saiu em contingência (SEFAZ fora do ar) e não foi autorizada até
        # o corte do dia, ou a SEFAZ a recusou. A Focus não avisa: a conferência
        # pela mesma ref (``fiscal.confirm_contingency``) avisa, e fecha o aviso
        # quando a nota efetiva. Depois de 24 h da emissão, só o contador resolve.
        ("fiscal_contingency_unconfirmed", "NFC-e em contingência sem autorização da SEFAZ"),
        # A DANFE da entrega não saiu na impressora do despacho (sem impressora,
        # agente parado, recusa). Não é fiscal: a nota está autorizada. O que
        # falta é o papel na sacola, e o botão de imprimir está no card.
        ("danfe_print_failed", "DANFE da entrega não impressa"),
        # A Via Cozinha do posto sem tela não saiu (agente sem par, terminal
        # desativado, recusa, impressora que não buscou). O posto não tem tela
        # para descobrir sozinho: sem papel, o lanche não é feito.
        ("kitchen_print_failed", "Via Cozinha não impressa na estação"),
        # O desconto de pontos já entrou no total e a baixa no saldo não passou:
        # receita perdida que some sem ninguém ver.
        ("loyalty_redeem_uncovered", "Desconto de pontos sem baixa no saldo"),
        ("production_late", "Produção atrasada"),
        # Encomenda fechada com mais do que o plano da data cobre: o que passa
        # ficou como demanda sem fornada (#2559). Um aviso por pedido e item.
        ("order_demand_over_plan", "Encomenda acima do plano de produção"),
        ("production_low_yield", "Lote finalizado com aproveitamento baixo"),
        ("production_stock_short", "Produção sem insumo suficiente"),
        # Falta PREVISTA (production_stock_short) vs. falta REAL: esta é a
        # sub-baixa já commitada — o fechamento consumiu menos insumo que a ficha
        # pede (sem pré-checagem, ou divergência de concorrência). A fornada não
        # falha, mas o livro de insumo ficou acima do real e precisa gritar.
        ("production_stock_shortfall", "Produção baixou menos insumo que a ficha"),
        # O mesmo buraco pela VENDA do feito na hora (ADR-040): café, chá e
        # croque baixam o insumo da ficha quando vendidos. Faltar insumo não
        # trava a venda, mas o saldo dele ficou acima do real e precisa gritar.
        ("stock_sale_ingredient_short", "Venda baixou menos insumo que a ficha"),
        # As três faltas de lote que não são de insumo: o planejado que nunca
        # começou, o em produção que nunca finalizou (estoque preso em produção) e o
        # finalizado sem gravar os lotes — sem lote, some o desconto de validade e
        # a rastreabilidade da partida (ADR-017).
        ("production_forgotten", "Lote planejado nunca confirmado"),
        ("production_unfinished", "Lote em produção nunca finalizado"),
        ("production_batch_traceability", "Lote finalizado sem gravar a rastreabilidade"),
        (
            "production_quality_communication",
            "Qualidade corrigida após comunicação do lote",
        ),
        (
            "production_quality_hold_risk",
            "Correção de qualidade aguarda proteção ao cliente",
        ),
        (
            "order_production_quality_risk",
            "Pedido protegido de uma correção de qualidade",
        ),
        ("directive_failed_spike", "Tarefas de fundo falhando"),
        ("directive_backlog", "Fila de tarefas de fundo acumulada"),
        ("directive_worker_stale", "Processador de tarefas de fundo parado"),
        ("lifecycle_phase_stuck", "Fase do pedido travada"),
        # UX-G2: Entregar/Despachar foi tocado e, quando a janela de desfazer
        # venceu, a gravação foi recusada (turno de caixa fechou, maquininha
        # tomada por outra saída). O pedido ficou onde estava; alguém toca de novo.
        ("handoff_refused", "Saída tocada não foi gravada"),
        # Os apps de operação leem a memória e a CPU do próprio contêiner e
        # reportam ao Django; acima do limite crítico do Admin por mais que a
        # duração mínima, o serviço está no limite e as telas vão engasgar no
        # movimento. O sistema resolve sozinho quando o uso volta a ficar folgado.
        ("operator_capacity_critical", "Apps de operação no limite da capacidade"),
        ("low_rating", "Avaliação baixa recebida"),
        # Ouvidoria: o cliente pediu para falar com o responsável, depois de avaliar
        # com nota até 3 ou porque queria cancelar com o preparo já começado. Fecha
        # no "Resolvido" do pedido, com a nota do que foi feito (customer_contact).
        ("customer_contact_requested", "Cliente pediu para falar com o responsável"),
        ("cash_change_requested", "Troco solicitado no PDV"),
        ("cash_shift_open_at_closing", "Caixa aberto no fechamento do dia"),
        # A venda foi criada e cobrada, mas o turno fechou entre o commit do
        # pedido e a linha do livro, e o livro-caixa é append-only num turno
        # ABERTO: o dinheiro fica sem linha. Nenhum tipo existente serve —
        # `payment_failed` é cobrança que não passou (esta passou) e
        # `payment_reconciliation_failed` é divergência achada no dia seguinte.
        # Este é o aviso do instante, com o pedido no nome, para alguém conferir
        # a gaveta ANTES de o dinheiro virar diferença anônima.
        ("cash_sale_after_shift_close", "Venda entrou depois do fechamento do turno"),
        # A venda que o PDV fez sem conexão entrou com ajuste: valeu o cobrado
        # contra o preço daquela hora, a comanda mudada em outro dispositivo
        # fechou só o que foi cobrado, ou a comanda já estava paga (cobrança em
        # dobro). Nada foi recusado; o gerente lê a frase e decide (devolução).
        ("pos_offline_sale_adjusted", "Venda sem conexão entrou com ajuste"),
        # A trava da gaveta caiu numa estação que TINHA medição. Ela falha
        # aberta de propósito (fila de cliente nunca para por sensor ruim), e
        # por isso mesmo precisa gritar: sem este aviso, desligar a proteção era
        # mais fácil que burlá-la — puxa o cabo da gaveta uma vez e a trava some
        # para sempre, sem nada em lugar nenhum registrando que ela sumiu.
        ("pos_drawer_sensor_blind", "Sensor da gaveta parou de responder"),
        # A venda começou num balcão que abre a gaveta por software e cuja trava
        # NÃO está armada: a estação nunca mediu a gaveta, o agente é antigo
        # demais ou não respondeu. Falhar aberto continua certo (a venda segue),
        # mas nunca calado: o gerente sabe que aquele caixa vende sem a trava,
        # e o porquê vem na frase (DEV-2026-1486).
        ("pos_drawer_lock_off", "Venda com a trava da gaveta desligada"),
        # Gaveta que ficou aberta ENTRE vendas. A trava cobre o instante em que
        # a venda começa; a hora morta ficava descoberta — ninguém inicia venda,
        # ninguém vê a gaveta, e ela passa a tarde aberta.
        ("pos_drawer_left_open", "Gaveta ficou aberta sem ninguém vender"),
        # A venda em dinheiro, num balcão que abre a gaveta por software, cuja linha do
        # livro não prova a gaveta fechada: sem o fato, lida aberta (liberada pelo gerente)
        # ou não lida (services/cash_drawer_gate.py, #5697). Um por caixa e falta.
        ("pos_cash_sale_drawer_unproven", "Venda em dinheiro sem a gaveta provada fechada"),
        # A reserva do agente do balcão (o relay) pareada que nunca se apresentou, ou que parou
        # com o caixa aberto: a sonda ``print_relay`` do Watchman (DEV-2026-1497).
        ("pos_relay_silent", "Reserva do agente do balcão parada"),
        # O papel que a venda do balcão pediu (DANFE, recibo) e não saiu, ou que
        # ninguém confirmou (services/pos_print_outcome.py). Antes era um toast de
        # 7 s no navegador: o cliente saía sem a nota e nada ficava registrado.
        ("pos_print_failed", "Papel do balcão não saiu na impressora"),
        # A saída ou entrada de caixa cujo comprovante o balcão nunca respondeu
        # (services/cash_paper.py, #5652): um alerta por lançamento, que fecha
        # quando o balcão responde qualquer resultado.
        ("cash_receipt_unanswered", "Comprovante de caixa sem resposta do balcão"),
        # O caixa fechou com diferença acima da tolerância da loja
        # (services/cash_tolerance.py). Público ``finance``: o operador nunca vê
        # o veredito, o fechamento continua cego para quem conta.
        ("cash_out_of_tolerance", "Caixa fechou fora da tolerância"),
        # A conferência às cegas do cartão (relatório da maquininha) ou do Pix da
        # venda mista fechou fora da régua do dinheiro (services/cash_noncash.py,
        # #5257). Público ``finance``: quem fecha nunca vê esperado nem diferença.
        ("noncash_out_of_tolerance", "Cartão ou Pix fora da tolerância no fechamento"),
        # Fila de espera: a vaga que volta é decisão da loja (servir o próximo
        # ou pôr na gôndola), e por isso a liberação NUNCA é silenciosa — o
        # cliente recebe aviso e a loja recebe este alerta. O tipo existia no
        # código do ``waitlist.release`` e não existia aqui: gravava, mas o
        # crachá do Admin mostrava o slug cru em vez de uma frase em português.
        ("waitlist_released", "Fila: vaga liberada"),
        # Alarmes do B.I. (BIAlertRule): o B.I. avisa quando o que aconteceu foge
        # do esperado. O aviso chega pelo mesmo bus, com reconhecimento.
        ("bi_import_silence", "B.I.: importação esperada não chegou"),
        ("bi_below_baseline", "B.I.: movimento abaixo do esperado"),
        ("bi_source_conflict", "B.I.: pedido nativo apagou histórico"),
        ("bi_cash_variance", "B.I.: quebra de caixa acumulada passou da régua"),
        # O custo congelado do lote (ADR-023 §3) saiu com lacuna: um insumo sem
        # custo preferencial, unidade que não converte, ficha sem rendimento (#2360).
        ("production_cost_gap", "Lote fechou sem custo"),
        ("bi_curation_pending", "B.I.: de-para de produto pendente"),
        ("marketing_consent_violation", "Marketing: envio após opt-out/expiração"),
        ("marketing_duplicate_confirmed", "Marketing: efeito duplicado confirmado"),
        ("marketing_outbox_stuck", "Marketing: fila ou tentativa travada"),
        ("marketing_reconciliation_mismatch", "Marketing: divergência de reconciliação"),
        ("marketing_unknown_stale", "Marketing: resultado desconhecido sem resolução"),
        ("marketing_partial_without_action", "Marketing: parcial sem ação de recuperação"),
        ("marketing_readiness_stale", "Marketing: prontidão do canal vencida"),
        # A campanha agendada tentou criar o anúncio e não conseguiu (#5901). Um por campanha; fecha
        # quando ela volta a criar anúncio ou é desligada (``campaign_alerts``).
        ("marketing_campaign_not_firing", "Marketing: campanha agendada não criou o anúncio"),
        ("stock_alert_delivery_stuck", "Entrega de aviso de produto atrasada"),
        ("stock_alert_dispatch_unknown", "Resultado de envio de aviso incerto"),
        # Concierge de WhatsApp. A triagem (D32, 02/10/2026) manda para a equipe
        # o que o bot não responde: pediu pessoa, reclamação, alergia, encomenda
        # especial e o pedido que o chat não fecha. O cartão traz intenção,
        # urgência e resumo, e vai ao sino do Gestor de pedidos (ORDER_TYPES)
        # mesmo sem pedido na conversa. Vaga, parceria e fornecedor vão para a
        # "outra mesa": operação geral, no Admin, sem acordar o balcão.
        ("concierge_handoff", "WhatsApp: conversa para a equipe"),
        ("concierge_other_desk", "WhatsApp: mensagem para outra mesa"),
        # "Vou verificar" (WP-05): a parte sem fato que a Concierge perguntou à equipe.
        # A conversa segue com a Concierge; a equipe responde no cartão e a resposta
        # volta ao cliente por ela, ou alguém assume a conversa. Sino do Gestor.
        ("concierge_verify", "WhatsApp: cliente espera a resposta da equipe"),
        # A Concierge fez a mudança (sacola, pagamento, pedido) e a resposta segurou: ela disse ao cliente
        # "já te confirmo", e a equipe confirma até o prazo (#3413). Sino do Gestor.
        ("concierge_effect_unconfirmed", "WhatsApp: cliente espera a confirmação da Concierge"),
        ("concierge_unavailable", "WhatsApp: concierge fora do ar"),
        # A Concierge atendendo sem modelo (dono, 19/11/2026): responde o simples e manda
        # à equipe o que não entende. Um aviso por causa, no topo do Gestor, cor de erro.
        ("concierge_no_model", "WhatsApp: Concierge sem modelo"),
        # Rascunho de pergunta frequente nascido de conversa (WP-15), esperando publicação.
        ("faq_drafts_waiting", "Concierge: perguntas frequentes esperam publicação"),
        ("concierge_empty_output", "WhatsApp: resposta automática vazia"),
        ("concierge_handoff_sync", "WhatsApp: sincronização do atendimento pendente"),
        ("concierge_output_blocked", "WhatsApp: resposta automática bloqueada"),
        ("concierge_output_pending", "WhatsApp: resultado do envio pendente"),
        # ⚠️ Vai para o GESTOR, não para o CI. Teste vermelho é visto por quem
        # programa; a obrigação de cumprir a norma é de quem opera — então o
        # vencimento de um parâmetro legal precisa aparecer na tela dele.
        ("legal_parameter_stale", "Parâmetro de lei sem conferência"),
        # A loja no iFood discorda da casa (``ifood_merchant.check_store``): o
        # fechado-com-a-casa-aberta é pedido que não entra (polling caído, pausa
        # esquecida no Portal); o aberto-com-a-casa-fechada é pedido que entra sem
        # ninguém para fazer. E a pausa/horário que o iFood recusou gravar.
        ("ifood_store_closed_while_open", "iFood fechado com a loja aberta"),
        ("ifood_store_open_while_closed", "iFood aberto com a loja fechada"),
        ("ifood_store_sync_failed", "Pausa ou horário não gravado no iFood"),
        # O 403 do módulo de loja que o iFood ainda não liberou (homologação do
        # Merchant, #2618/#2622): aviso, sem e-mail, até o iFood liberar
        # (coordenação, 21/11/2026). Outro erro segue no ``ifood_store_sync_failed``.
        ("ifood_store_module_pending", "iFood: módulo de loja ainda não liberado"),
        # A NF-e de compra discorda do cadastro fiscal do produto que ela
        # abastece: NCM, CEST, ou ST na nota × perfil sem ST (e o inverso). O
        # recebimento nunca corrige o cadastro sozinho — fornecedor também erra
        # NCM —, então a divergência precisa chegar a alguém (decisão do dono,
        # 24/09/2026: "pendências que sobrarem confirmamos nas próximas NFs").
        ("purchase_invoice_fiscal_divergence", "Compras: NF-e diverge do cadastro fiscal"),
        # O cliente abriu uma negociação no iFood (cancelamento, reembolso) e a loja
        # tem minutos para responder; sem resposta, o iFood aplica a ação de prazo
        # dele. Tem `respond_by`: o Gestor interrompe a tela até alguém ver.
        ("ifood_negotiation_open", "iFood: negociação esperando resposta"),
        # O operador respondeu a negociação e a resposta pode não ter chegado ao
        # iFood (envio sem confirmação), ou o prazo venceu antes do envio. Fecha
        # quando o iFood manda o resultado (DEV-2026-1171).
        ("ifood_negotiation_response_unconfirmed", "iFood: resposta da negociação sem confirmação"),
        # O aceite saiu daqui e não chegou ao iFood (o ``confirm`` falhou): a cozinha
        # trabalha e o iFood cancela sozinho no prazo dele. Tem `respond_by` (o prazo
        # do iFood) e a ação mora no pedido: "Tentar de novo". Fecha quando o
        # ``confirm`` passa, quando o iFood confirma ou quando o pedido acaba.
        ("ifood_accept_not_delivered", "iFood não recebeu o aceite"),
        # Preparo, pronto ou saída esgotaram as tentativas sem chegar ao iFood: o
        # pedido andou aqui e parou lá (16/11/2026, DEV-2026-041).
        ("ifood_status_not_delivered", "iFood não recebeu uma etapa do pedido"),
        # O pedido de cancelamento da loja esgotou as tentativas: o pedido destrava
        # aqui e continua ativo no iFood.
        ("ifood_cancellation_not_delivered", "Cancelamento não chegou ao iFood"),
        # O iFood cancelou um pedido que aqui já estava pronto ou saiu: a transição
        # não existe no fluxo local, e sem aviso a equipe entregaria um cancelado.
        ("ifood_cancelled_not_applied", "iFood cancelou pedido que segue ativo aqui"),
        # O iFood avisou que o pedido andou (confirmou, saiu, concluiu) e aqui ele
        # ficou para trás por mais de 3 h: o operador encerra (reconcile_ifood_orders).
        ("ifood_order_behind", "Pedido atrasado aqui em relação ao iFood"),
        # O gestor fechou no calendário um dia que já tinha pedido em aberto
        # marcado (encomenda paga, inclusive). Fechar não cancela nem remarca:
        # o aviso, um por pedido, é para alguém remarcar ou falar com o cliente.
        ("order_on_closed_day", "Pedido marcado para dia fechado"),
        # O lote foi cancelado e a reserva de um pedido aceito (encomenda paga,
        # inclusive) ficou sem lastro (#2547). Um aviso por pedido e item, com o
        # que fazer: avisar o cliente, remarcar ou cancelar. Nada é automático.
        ("order_promise_lost", "Pedido ficou sem a produção prometida"),
        # O freio da IA (ID3A, E1): a 80% do teto diário de gasto chega o aviso; no
        # teto, a IA paga para até o dia seguinte. O gasto de US$ 1.180 de 28/10 a
        # 11/11 aconteceu sem nenhum dos dois.
        ("ai_budget_warning", "IA perto do teto de gasto do dia"),
        ("ai_budget_stopped", "IA parou: teto de gasto do dia atingido"),
        # O provedor recusou por falta de saldo (HTTP 402, #5128): as funções da conexão
        # caem sem IA. Um por conexão; fecha na primeira chamada que passa por ela.
        ("ai_no_balance", "IA sem saldo no provedor"),
        # A mesma via, outras causas (#4146): o provedor recusou a chave (401, 403), ou o
        # Jev está fora do ar (5xx, sem conexão, sem resposta). Um por conexão e causa.
        ("ai_key_refused", "IA com a chave recusada pelo provedor"),
        ("ai_provider_down", "IA fora do ar no provedor"),
        # O polling do iFood (``ifood_poll --watch``) não tem resposta do iFood há
        # mais de 2 min: pedido novo não entra, e o iFood cancela em 8 min o que
        # ninguém aceitar. Fecha sozinho quando o polling volta a responder
        # (``check_ifood_polling``, DEV-2026-017).
        ("ifood_poll_stale", "iFood: pedidos pararam de entrar"),
    ]
    SEVERITY_CHOICES = [
        ("warning", "Aviso"),
        ("error", "Erro"),
        ("critical", "Crítico"),
    ]
    AUDIENCE_CHOICES = [
        ("production", "Produção"),
        ("orders", "Pedidos"),
        ("finance", "Financeiro"),
        ("closing", "Fechamento do dia"),
        ("operations", "Operação geral"),
    ]
    #: O que se resolve no fechamento do dia: vê quem tem ``perform_closing``, a permissão dele.
    CLOSING_TYPES = {"in_house_stock_expired"}
    PRODUCTION_TYPES = {
        "order_demand_over_plan",
        "production_late",
        "production_low_yield",
        "production_stock_short",
        "production_stock_shortfall",
        "stock_sale_ingredient_short",
        "production_forgotten",
        "production_unfinished",
        "production_batch_traceability",
        "production_quality_communication",
        "production_quality_hold_risk",
        "stock_discrepancy",
        "stock_low",
    }
    #: Financeiro PANORÂMICO: só o dono vê (público ``finance``, permissão de
    #: auditar o caixa). Diferença de contagem, total do dia, livro contra gateway:
    #: mostrar o esperado ao gerente quebra a contagem cega (dono, 08/10/2026).
    #: O financeiro de UM pedido (pagamento falhou, abaixo do total, contestação,
    #: pago depois de cancelar) é do gerente e mora em ``ORDER_TYPES``.
    FINANCE_TYPES = {
        "ai_budget_warning",
        "ai_budget_stopped",
        "ai_no_balance",
        "ai_key_refused",
        "ai_provider_down",
        "payment_reconciliation_failed",
        "payment_ledger_drift",
        "cash_sale_after_shift_close",
        "cash_out_of_tolerance",
        "noncash_out_of_tolerance",
        "bi_cash_variance",
        # Custo é financeiro: o gerente não tem permissão financeira (dono, 21/11/2026).
        "production_cost_gap",
    }
    ORDER_TYPES = {
        "payment_failed",
        "payment_insufficient",
        "payment_disputed",
        "payment_after_cancel",
        "pix_on_closed_charge",
        "card_authorization_expiring",
        "card_authorization_expired",
        "card_authorization_release_failed",
        "marketplace_rejected_unavailable",
        "marketplace_rejected_oos",
        "pos_rejected_unavailable",
        "pos_offline_sale_adjusted",
        "stale_new_order",
        "acceptance_deadline_failed",
        "customer_self_cancelled",
        "customer_contact_requested",
        "lifecycle_phase_stuck",
        "handoff_refused",
        "order_production_quality_risk",
        "ifood_store_closed_while_open",
        "ifood_store_open_while_closed",
        "ifood_store_sync_failed",
        "ifood_store_module_pending",
        "card_machine_overdue",
        "card_machine_refund_due",
        "danfe_print_failed",
        "kitchen_print_failed",
        "concierge_handoff",
        "concierge_verify",
        "concierge_effect_unconfirmed",
        "concierge_no_model",
        "faq_drafts_waiting",
        "ifood_negotiation_open",
        "ifood_negotiation_response_unconfirmed",
        "ifood_delivery_address_changed",
        "ifood_delivery_phone_changed",
        "ifood_cancellation_refused",
        "ifood_order_not_ingested",
        "ifood_event_failed",
        "ifood_accept_not_delivered",
        "ifood_status_not_delivered",
        "ifood_cancellation_not_delivered",
        "ifood_cancelled_not_applied",
        "ifood_order_behind",
        "ifood_poll_stale",
        "fiscal_return_note_due",
        "fiscal_contingency_unconfirmed",
        "order_on_closed_day",
        "order_promise_lost",
        # A gaveta que ficou aberta no fechamento do dia: quem conta e fecha é a
        # gerência, então o aviso é dela (e do dono, que vê tudo). Não leva
        # dinheiro nenhum, só quem abriu e em qual balcão: não quebra a contagem cega.
        "cash_shift_open_at_closing",
    }

    type = models.CharField("tipo", max_length=50, choices=operator_alert_type_choices)
    severity = models.CharField("severidade", max_length=10, choices=SEVERITY_CHOICES, default="warning")
    audience = models.CharField(
        "público operacional",
        max_length=20,
        choices=AUDIENCE_CHOICES,
        default="operations",
        db_index=True,
    )
    message = models.TextField("mensagem")
    technical_detail = models.TextField(
        "detalhe técnico",
        blank=True,
        default="",
        help_text=(
            "Rastro para a equipe técnica (tipo da exceção, local, rota e rastro). "
            "Só quem audita o caixa lê no Admin; a mensagem acima é a frase do operador."
        ),
    )
    order_ref = models.CharField("ref do pedido", max_length=50, blank=True)
    rev = models.PositiveBigIntegerField("revisão", default=0)
    acknowledged = models.BooleanField("reconhecido", default=False)
    acknowledged_at = models.DateTimeField(
        "reconhecido em",
        null=True,
        blank=True,
        help_text="Vazio em registros legados reconhecidos antes da trilha nominal.",
    )
    acknowledged_by = models.CharField(
        "reconhecido por",
        max_length=100,
        blank=True,
        help_text="Identidade operacional que reconheceu o alerta.",
    )
    resolved_at = models.DateTimeField(
        "resolvido em",
        null=True,
        blank=True,
        help_text="Momento em que o sistema confirmou que a causa deixou de existir.",
    )
    resolved_by = models.CharField(
        "resolvido por",
        max_length=100,
        blank=True,
        help_text="Processo ou identidade que confirmou a resolução da causa.",
    )
    respond_by = models.DateTimeField(
        "responder até",
        null=True,
        blank=True,
        help_text=(
            "Prazo em que a causa decide sozinha (ex.: o iFood aplica a ação de prazo). "
            "Com prazo e sem Visto, a superfície interrompe a tela até alguém ver."
        ),
    )
    created_at = models.DateTimeField("criado em", auto_now_add=True)

    class Meta:
        verbose_name = "alerta operacional"
        verbose_name_plural = "alertas operacionais"
        ordering = ["-created_at"]

    def __str__(self):
        # O título nomeia o tipo, nunca a mensagem: alerta antigo de erro técnico
        # guardou o rastro na mensagem e o Admin mostra este texto a quem não audita.
        ref = f" {self.order_ref}" if self.order_ref else ""
        return f"[{self.get_severity_display()}] {self.get_type_display()}{ref}"

    def save(self, *args, **kwargs):
        # Direct ORM writers predate the service/adapter boundary.  Keep them
        # safe: a typed production/finance/order alert cannot silently inherit
        # the generic audience merely because the caller omitted the field.
        if self._state.adding and self.audience == "operations":
            self.audience = self.audience_for_type(self.type)
        super().save(*args, **kwargs)

    @classmethod
    def audience_for_type(cls, alert_type: str) -> str:
        if alert_type in cls.PRODUCTION_TYPES:
            return "production"
        if alert_type in cls.FINANCE_TYPES:
            return "finance"
        if alert_type in cls.ORDER_TYPES:
            return "orders"
        if alert_type in cls.CLOSING_TYPES:
            return "closing"
        return "operations"
