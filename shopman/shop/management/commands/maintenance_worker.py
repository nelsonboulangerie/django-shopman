"""Worker de manutenção periódica — os "crons" do deployment.

O DigitalOcean App Platform não tem cron nativo; este worker roda o ciclo de
manutenção num loop (default: a cada 5 minutos):

  release_expired_holds     — holds vencidos saem do caminho (higiene)
  cleanup_stale_sessions    — sessões abandonadas antigas (liberando os holds delas)
  sweep_orphan_holds        — holds indefinidos órfãos (sem sessão viva/data passada)
  cleanup_stale_planning    — quants planejados órfãos
  refresh_catalog_structure — a cabeça do snapshot público do cardápio sara (Continuum)
  expire_stale_announcements    — announcement pendente sem aprovação a tempo caduca
  process_marketing_outbox   — recupera leases e publica intents já commitadas
  process_marketing_delivery — entrega os destinos aprovados ao provedor (lote por ciclo)
  dispatch_due_announcements — announcement aprovado com hora marcada sai quando chega a hora
  arm_scheduled_campaigns    — ARMA (não dispara) as ocasiões agendadas do próximo horizonte
  reconcile_payments        — PIX pago com webhook perdido é resgatado
  sweep_stuck_orders        — fase de lifecycle perdida (crash pós-commit) é re-despachada
  sweep_pos_charge_deadlines — pedido cuja cobrança não nasceu (PDV, Loja, Concierge) e sem prazo vivo ganha o prazo do estoque
  bake_alpha_tradi_daily    — só no alpha: a fornada diária da TRADI (decisão de 29/10)
  sweep_unrealized_production — fornada concluída sem o ledger de estoque fechado é re-realizada
  sweep_dead_production_stock — resíduo de processo de WO morta é zerado pelo ledger
  sweep_waitlist_windows    — janela de confirmação da fila vencida libera a vaga p/ o próximo
  concierge_verification_sweep — prazos do "vou verificar": aviso ao cliente e passagem à equipe
  concierge_handoff_sweep   — conversa com a equipe: aviso ao dono aos 10 min, volta à Concierge às 2 h
  concierge_reading_check   — Concierge atendendo sem modelo vira aviso no Gestor (um por causa)
  concierge_inbound_sweep   — o que o ManyChat recebeu e não chegou ao webhook é reingerido
  concierge_corpus_copy     — cópia anonimizada das mensagens para o aprendizado (antes da retenção)
  check_directive_health    — failed/backlog/heartbeat da fila viram OperatorAlert (ADR-003)
  check_stock_alert_delivery_sla — aviso ao cliente travado/incerto alerta o Gestor
  check_catalog_visibility  — produto fora do cardápio por coleção desativada vira alerta
  check_allergen_gaps       — alérgeno que a ficha comprova e a lista não diz vira alerta
  check_ingredient_text_gaps — texto de ingredientes à mão com ficha que mudou vira alerta
  check_discount_hours      — desconto por horário que nunca encontra a casa aberta vira alerta
  check_integration_drift   — integração em configuração degradada vira alerta (push, não pull)
  check_geoip_freshness     — base de cidade velha vira alerta (velha, ela erra CALADA)
  check_ifood_store         — iFood fechado com a casa aberta (ou o contrário) vira alerta
  check_stopped_flows       — webhook calado vira alerta; arma o vigia do maintenance_worker
  dispatch_github_workflows — dispara os workflows do GitHub na cadência que prometem (o cron deles falha)
  check_watchman_alerts     — check do Watchman (perfil alerting) que reprova vira alerta; as rápidas no passo rápido
  act_on_incidents          — repescagem do acionador de incidentes (directive perdida, conferência vencida)
  check_card_machines_out   — maquininha na rua além do limite vira alerta
  sweep_danfe_print_jobs    — DANFE da entrega que a impressora não buscou vira alerta
  sweep_kitchen_print_jobs  — Via Cozinha que a impressora do posto não buscou vira alerta
  sweep_pos_print_outcomes  — DANFE do balcão composta e sem resposta da impressora vira alerta
  sweep_cash_receipts       — comprovante de caixa sem resposta do balcão vira alerta (um por lançamento)
  sweep_cash_drawer_gates   — venda em dinheiro sem a gaveta provada fechada no livro vira alerta (um por caixa e falta)
  compute_product_affinity  — o que a casa vende junto (uma vez por noite; o
                              próprio comando recusa recálculo fora da hora)
  recalculate_customer_insights — quem PAROU de comprar volta a ser percebido (1x/dia)
  purge_sign_in_audit       — trilha de acessos de operador fora da retenção
  purge_customer_sign_in_alerts — alerta de novo acesso do cliente com mais de 180 dias
  check_fiscal_sources      — baixa a NCM e o CEST oficiais e os põe em uso (semanal)
  concierge_engine_tick     — prazos vencidos do motor da Concierge (atrás das chaves da Shop)
  run_intent_pilot          — piloto de intenções: sorteia, pré-marca e mede (tetos próprios)
  fantasma_alpha            — só no alpha: a volta diária do fantasma (operador e Watchman, desfeita), por último

Passos rápidos (``FAST_COMMANDS``): o alerta de impressão que não saiu não pode
esperar o ciclo inteiro. Entre um ciclo e o seguinte, o worker acorda a cada
``FAST_INTERVAL_SECONDS`` e roda só esses passos, baratos (uma consulta à fila de
impressão); o resto da manutenção segue no intervalo do ciclo.

Cada tarefa é isolada: uma falha loga e NUNCA derruba o ciclo das demais.
Cada tarefa tem prazo (``COMMAND_TIMEOUT_SECONDS``, com exceções em
``COMMAND_TIMEOUTS``): a que estoura é interrompida, registrada como erro, e o
ciclo segue. Em loop, um watchdog encerra o processo (código diferente de 0) se
nem o prazo conseguir interromper a tarefa, para a DO reiniciar o componente.
Cada ciclo e cada passo rápido gravam o heartbeat "maintenance_worker" (worker_heartbeat); a partida e o
ciclo concluído vão ao `flow_watch`, que os confere de fora (#5737). A partida também vira `ServerStart`
(`record_server_start`): a que não veio de deploy é o processo que morreu, e o Watchman avisa.

Uso:
    python manage.py maintenance_worker             # loop infinito (worker)
    python manage.py maintenance_worker --once      # um ciclo (debug/CI)
    python manage.py maintenance_worker --interval 60
"""

from __future__ import annotations

import logging
import os
import resource
import signal
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from time import monotonic as _monotonic

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections, connections
from shopman.orderman.management.commands.process_directives import Watchdog

logger = logging.getLogger(__name__)

#: O passo que sobe o pico de memória (RSS) do processo, ou dos filhos que ele abriu, em pelo menos isto, vira o
#: fato `maintenance_worker.rss_peak`. Menos que isso é página do alocador, não passo pesado.
RSS_PEAK_STEP_MB = 1.0


def _rss_peaks_mb() -> tuple[float, float]:
    """(pico do processo, pico dos filhos) em MB; `ru_maxrss` vem em KB no Linux e em bytes no macOS."""
    unit = 1024 * 1024 if sys.platform == "darwin" else 1024
    return tuple(resource.getrusage(who).ru_maxrss / unit for who in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN))

#: Identidade técnica ESTÁVEL da entrega de Marketing dentro deste worker: o
#: `lease_owner` de um destino reservado diz QUAL componente o segura, e não um uuid
#: que morre com o processo. Não é ela que impede envio em dobro — o token da tentativa
#: sai do destino e do ordinal, e a passagem `queued → sending` é feita sob lock de
#: linha; duas instâncias sobrepostas num deploy não chamam o provedor duas vezes.
MARKETING_DELIVERY_WORKER_ID = "maintenance_worker:marketing-delivery"
#: Destinos por passada. Uma mensagem de WhatsApp com flow custa ~20 chamadas ao
#: ManyChat (campos declarados + envio); 20 destinos cabem folgados num ciclo de 300 s
#: junto das demais tarefas. O que passar disso fica `queued` e sai no ciclo seguinte.
MARKETING_DELIVERY_BATCH = 20
#: O lease cobre a passada inteira (um intervalo): a passada é serial, e um lease de
#: 60 s (o padrão do comando avulso) venceria no meio de um lote lento e deixaria outro
#: processo — deploy sobreposto, ensaio à mão — reservar o mesmo destino. Se o worker
#: cair no meio, o que ficou reservado volta a ser elegível em até 5 minutos.
MARKETING_DELIVERY_LEASE_SECONDS = 300

MAINTENANCE_COMMANDS = (
    # Primeiro: o fim de "desligar por 1 hora" religa o canal antes de o resto do
    # ciclo (envio de catálogo, conferência do iFood) ler o estado dele.
    "apply_channel_switches",
    "release_expired_holds",
    "cleanup_stale_sessions",
    # Depois do cleanup (que já libera ao deletar) e antes do planning: holds
    # órfãos liberados aqui destravam quants planejados órfãos no mesmo ciclo.
    "sweep_orphan_holds",
    "cleanup_stale_planning",
    # Logo depois de liberar reservas: reserva que expira sai por update em
    # massa, sem signal, então é aqui que a volta do produto é percebida.
    "reconcile_shelf_outages",
    # Rede de segurança do envio ao Google e à Meta: reenvia o SKU cujo último
    # envio passou de 24h (o Google expira produto sem reenvio em 30 dias) e retira
    # o que saiu do canal. Sem envio ligado, volta calado; a cadência é do comando.
    "sync_platform_catalogs",
    # O expediente do dia que terminou vira denominador congelado: sem isso,
    # mexer no horário da loja reescreveria as métricas do passado.
    "stamp_business_days",
    # Depende do expediente carimbado acima: é ele que diz quando a casa
    # estava aberta, e só dentro disso um silêncio de vendas é episódio.
    "detect_operation_episodes",
    # Timer de forno sem Concluir dentro do teto não mede (ADR-021 §4).
    "sweep_stale_oven_runs",
    # A série diária materializada do B.I. acompanha o dia: hoje, ontem e
    # anteontem recomputados a cada ciclo. Sem isto a projeção leria a tabela
    # de ontem como se fosse de agora — e a tabela só existe para bater.
    "refresh_bi_daily_series",
    # Com a série do dia em dia, os alarmes do B.I. comparam com o esperado e
    # avisam quem opera. Depois do refresh de propósito: leem a tabela recém-feita.
    "evaluate_bi_alerts",
    # O placar do de-para (`run_alias_benchmark`) NÃO roda aqui de propósito. Entre
    # 28/10 e 11/11/2026 ele recomeçou do zero a cada deploy e gastou cerca de US$ 1.180
    # de API. Ele mede à mão, com teto de casos e de gasto
    # (flags do comando manual). Não volte a pô-lo no ciclo sem
    # essas travas e sem o dono saber o custo.
    # A read model pública do cardápio (Continuum) se reconcilia com o catálogo:
    # o GET do snapshot só lê, então a cabeça que ficou para trás sara aqui.
    "refresh_catalog_structure",
    # Frescor vencido não vira propaganda: announcement pendente além do prazo caduca.
    "expire_stale_announcements",
    # Experimento de versão vencido (R4, OC-20): o GET já serve o padrão a todos;
    # aqui o operador fica sabendo. O debounce do alerta segura a repetição.
    "alert_expired_experiments",
    # Antes do scheduler legado: v2 publica intents commitadas; a flag segura é
    # off por default e o comando continua servindo de reconciler/canary explícito.
    "process_marketing_outbox",
    # A etapa final da entrega de Marketing (destino `queued` → adapter → provedor)
    # roda AQUI, e não num componente próprio: um worker a mais na DigitalOcean custa
    # mais do que a campanha que ele entrega. Logo DEPOIS da outbox, de propósito: a
    # outbox publica a Directive, o dispatch por signal materializa e enfileira os
    # destinos no commit, e esta passada já os encontra no MESMO ciclo — sem isso,
    # toda campanha esperaria um ciclo inteiro a mais.
    #
    # Uma passada por ciclo, com lote e lease que cabem no intervalo (ver as
    # constantes `MARKETING_DELIVERY_*` acima). A flag
    # `SHOPMAN_MARKETING_DELIVERY_CONSUMER_ENABLED` continua sendo o portão:
    # desligada, o comando volta calado.
    (
        "process_marketing_delivery",
        {
            "quiet_disabled": True,
            "quiet_idle": True,
            "worker_id": MARKETING_DELIVERY_WORKER_ID,
            "limit": MARKETING_DELIVERY_BATCH,
            "lease_seconds": MARKETING_DELIVERY_LEASE_SECONDS,
            "with_reconciliation": True,
        },
    ),
    # Aprovado com hora marcada sai sozinho quando o relógio chega.
    "dispatch_due_announcements",
    "arm_scheduled_campaigns",
    "reconcile_payments",
    # Depois dos pagamentos sararem: o dia de ONTEM reconcilia inteiro
    # (pedidos × intents × transações × DayClosing) e divergência vira
    # OperatorAlert com dedupe/debounce próprios. Re-rodar a cada ciclo é
    # deliberado: webhook tardio de pagamento muda o retrato do dia, e o
    # DayClosing guarda sempre o último. A divergência aberta volta como o
    # MESMO CommandError a cada ciclo; o grito é do comando, uma vez por
    # alerta aberto (ver `DIVERGENCIA_GRITA_NO_PROPRIO_COMANDO`).
    "reconcile_financial_day",
    "sweep_stuck_orders",
    # A venda só Pix do PDV cujo processo morreu sem deixar o prazo do estoque:
    # sem esta rede, a reserva ficava presa até alguém cancelar à mão.
    "sweep_pos_charge_deadlines",
    # Só no alpha (SHOPMAN_ENVIRONMENT=staging) e só a TRADI: a fornada do dia
    # para o Google ler a baguete disponível (decisão do dono, 29/10). Uma por
    # dia a partir das 7h; quem segura a cadência é o próprio comando. ANTES do
    # resgate abaixo, de propósito: fornada cujo ledger não fechou sara no mesmo ciclo.
    "bake_alpha_tradi_daily",
    # O mesmo resgate, do lado da produção: fornada concluída cujo ledger de
    # estoque não fechou (queda no meio do handler) volta a ser realizada.
    "sweep_unrealized_production",
    # DEPOIS do resgate acima, de propósito: o resíduo de processo de uma WO
    # morta (void com ajuste falho, quant órfão) é zerado pelo ledger — mas só
    # quando nenhuma WO viva nem ledger aberto ainda reivindica o quant.
    "sweep_dead_production_stock",
    # DEPOIS da produção resgatada, de propósito: é a materialização que abre a
    # janela de confirmação, e varrer antes dela olharia um estado que este
    # mesmo ciclo ainda vai criar. A janela é a única parte da fila com
    # relógio; sem a varredura o prazo seria decorativo e a vaga ficaria presa
    # a quem não respondeu, com o próximo da fila esperando para sempre.
    "sweep_waitlist_windows",
    # Por último: as checagens veem o estado PÓS-remediação do ciclo (menos flap).
    "recover_concierge",
    # O relógio do "vou verificar" (WP-06): depois da recuperação, para não avisar o
    # cliente de uma resposta que a fila ainda ia mandar. Custo zero, sem modelo.
    "concierge_verification_sweep",
    # A conversa com a equipe (#3583, dono 24/11/2026): cliente sem ninguém da equipe vira
    # aviso no bolso do dono; handoff sem atividade volta sozinho à Concierge. Custo zero.
    "concierge_handoff_sweep",
    # A Concierge sem modelo (dono, 19/11/2026): aviso no topo do Gestor, um por causa;
    # resolve sozinho quando o modelo volta. Lê a configuração, não chama modelo.
    "concierge_reading_check",
    # O que o ManyChat recebeu e não chegou aqui (o External Request não reenvia, #2943):
    # pergunta ao ManyChat pela última entrada de quem conversa com a Concierge. Teto por rodada.
    "concierge_inbound_sweep",
    # O corpus anonimizado (dono, 20/11/2026, #2851): ANTES da limpeza de retenção, para a
    # observação ser copiada antes de vencer. Sem nada que ligue à pessoa.
    "concierge_corpus_copy",
    # A retenção é executada automaticamente; o comando só toca mensagens
    # inelegíveis cujo prazo aprovado já venceu.
    "cleanup_concierge_observations",
    # Os prazos do motor do framework (#3298): só com classe ligada na Shop e frase da Nice
    # para o aviso; senão, não faz nada. Depois da limpeza, com o mesmo estado dela.
    "concierge_engine_tick",
    # A PTAX final dos dias com gasto de IA (o B.I. diz em reais e só lê a cotação). Sem dia
    # faltando, não chama a API do BCB.
    "record_usd_brl_quotes",
    # Piloto de intenções (INTENT-PILOT-PLAN): sorteia a mensagem observada
    # recente, pré-marca as intenções e mede os classificadores. DEPOIS da
    # limpeza, de propósito: nunca sorteia o que acabou de vencer. Tetos próprios
    # (por dia, fila aberta, placar semanal) — em ciclo vazio não custa nada.
    "run_intent_pilot",
    "check_directive_health",
    # O alerta pessoal cuja causa acabou e cujo produtor não o fechou (signal
    # que falhou, processo que caiu entre o fato e o alerta). Era a leitura do
    # sino que fazia isto; leitura não produz efeito.
    "reconcile_user_notifications",
    # Resultado incerto no provedor não pode depender do callback original: o
    # comando recupera incidentes antigos/órfãos e nunca reenvia ao cliente.
    "check_stock_alert_delivery_sla",
    # Produto que sumiu do cardápio porque a coleção dele foi desativada. É
    # checagem de ESTADO, não de evento: o que importa não é o instante em que
    # alguém desmarcou a categoria, é o produto que já está invisível hoje. O
    # dedupe (janela de um dia, chaveado pela coleção presa) mora no comando —
    # o worker não sabe cadência.
    "check_catalog_visibility",
    # A lista de alérgenos escrita à mão que omite o que a ficha comprova. A varredura
    # inteira é diária; a cada ciclo só se reconfere quem já tem aviso aberto, para ele
    # se fechar assim que a lista for corrigida. A cadência mora no comando.
    "check_allergen_gaps",
    # O texto de ingredientes escrito à mão cuja ficha mudou depois. Mesma cadência do de cima.
    "check_ingredient_text_gaps",
    # O desconto por horário fora do expediente: a regra ou o horário da loja mudou.
    "check_discount_hours",
    # Integração em configuração degradada (Pix no simulador, NFC-e em
    # homologação, ninguém entregando o código de login). A prontidão já sabia
    # e esperava alguém abrir /admin/diagnostics/; aqui ela passa a avisar. A
    # cadência (diária, ou semanal quando o estado é decisão registrada) e a
    # severidade moram no comando — o worker não sabe régua.
    "check_integration_drift",
    # Irmão do de cima, aplicado a um ARQUIVO em vez de um provedor: a base de
    # cidade dos dispositivos entra na imagem no build e só troca por bump manual.
    # Entra aqui porque velha ela não falha — ela RESPONDE ERRADO em silêncio, com
    # raio de precisão bom e a confiança de sempre, e era a única forma de erro
    # que aquele módulo não enxergava. Os dois limiares (avisar, e parar de
    # mostrar a cidade) moram nos settings; a cadência, no comando.
    "check_geoip_freshness",
    # A loja no iFood diz o mesmo que a casa? Lê o status do módulo Merchant e
    # alerta quando o iFood fecha com a casa aberta (polling caído, pausa
    # esquecida no Portal) ou abre com ela fechada. É o vigia que o
    # ``ifood_poll`` não tinha. Desligado (IFOOD_MERCHANT_SYNC), volta calado.
    "check_ifood_store",
    # Fato do iFood (confirmou, saiu, concluiu) que chegou antes de o pedido local
    # estar no ponto: aplica quando recente, avisa quando velho (3417, 12/11/2026).
    "reconcile_ifood_orders",
    # O fluxo que parou (DEV-2026-265): webhook de entrada calado há tantas horas de
    # loja aberta vira alerta crítico e sino; arma o vigia do próprio maintenance_worker.
    "check_stopped_flows",
    # O cron do GitHub entrega cerca de 2 rodadas por dia, peça quantas pedir (#5404): este relógio
    # dispara os workflows da lista do settings. ANTES dos checks, de propósito: a credencial
    # recusada vira aviso (sonda `workflow_dispatch`) no mesmo ciclo. Sem credencial, volta calado.
    "dispatch_github_workflows",
    # Check do Watchman que reprova vira aviso (#3960); cadência e régua moram no comando.
    # Inclui o sinal de vida do ``ifood_poll --watch`` (`ifood_polling`, todo ciclo, #5301).
    # Só as de rede: as que só leem o banco rodam nos passos rápidos (``FAST_COMMANDS``), sem esperar o ciclo.
    ("check_watchman_alerts", {"group": "network"}),
    # Incidentes (DEV-2026-066): a repescagem do acionador. O normal é a directive
    # nascer com o alerta; aqui entra o alerta cuja directive se perdeu, e a
    # conferência vencida vira "não resolveu". Não aciona nada sozinha.
    "act_on_incidents",
    # A maquininha não tem indicador fixo no Gestor: o card da saída basta. Só
    # quando passa do limite (default 2 h, em Shop.defaults) vira alerta.
    "check_card_machines_out",
    # A DANFE da entrega que a impressora do despacho não buscou: o card já
    # diz na hora; aqui vira alerta para quem não está olhando o card.
    "sweep_danfe_print_jobs",
    # A Via Cozinha do posto sem tela: sem papel o lanche não é feito, e o
    # posto não tem tela para descobrir. O alerta vai para quem tem.
    "sweep_kitchen_print_jobs",
    # A DANFE que o fechamento do balcão pediu, composta e sem resposta da tela
    # (aba fechada, agente pendurado): o cliente saiu sem a nota e ninguém soube.
    "sweep_pos_print_outcomes",
    # O comprovante de caixa que o balcão nunca respondeu: o gerente fica sabendo (#5652).
    "sweep_cash_receipts",
    # O pulso da gaveta que o agente do Balcão nunca respondeu: o tablet só lê
    # o estado; o veredito e a nota no livro do turno são gravados aqui.
    "sweep_drawer_pulse_jobs",
    # A venda em dinheiro cuja linha do livro não prova a gaveta fechada, num balcão que
    # abre a gaveta por software: o fato estava no livro e ninguém olhava a falta (#5697).
    "sweep_cash_drawer_gates",
    # Percebe quem PAROU de comprar. O insight do cliente é recalculado a cada
    # pedido dele, então quem compra está sempre em dia; quem sumiu ficava
    # congelado no dia da última visita, porque não comprar não dispara nada.
    #
    # Está na lista do ciclo de 5 min mas NÃO trabalha a cada 5 min: o comando
    # carrega a própria janela (madrugada) e o próprio teto de lote — fora da
    # janela ele volta na hora. Sem esse portão interno, entrar aqui significaria
    # varrer a base inteira 288 vezes por dia. Ver o topo do comando.
    "recalculate_customer_insights",
    # Higiene, e por isso por último: não tem relação de ordem com nada acima.
    # A trilha de acessos envelhece por PRAZO e não por clique — se o Admin
    # pudesse apagar uma linha escolhida a dedo, quem usasse um crachá
    # esquecido teria, na aba ao lado, o botão de sumir com a própria.
    # Caro e diário, e por isso perto do fim: um ano de cestas é trabalho de
    # minutos. Quem segura a cadência é o próprio comando (`--min-interval-hours`),
    # que sabe quanto custa — o worker não tem noção de "uma vez por noite".
    "compute_product_affinity",
    # A lei muda e ninguém avisa. Este é o único item da lista que não olha o
    # movimento da casa — olha o RELÓGIO contra a data em que alguém conferiu a
    # norma. Barato (nenhuma consulta externa) e carrega o próprio portão: o
    # alerta nasce quando o parâmetro vence ou entra na antecedência de aviso, e
    # é deduplicado enquanto a causa viver.
    #
    # ⚠️ Vai para o GESTOR, não para o CI: quem responde por cumprir a norma é
    # quem opera, e teste vermelho ele não vê.
    ("conferir_parametros_legais", {"vencidos": True, "alertar": True}),
    # A NCM nova passa a valer sem deploy; carrega a própria cadência, semanal (DEV-2026-1605).
    "check_fiscal_sources",
    # O prazo que a política de privacidade conta ao cliente: só o alerta de novo acesso, com a cidade.
    "purge_customer_sign_in_alerts",
    "purge_sign_in_audit",
    # A volta do fantasma no alpha (DEV-2026-280): o operador vende e o Watchman é posto à
    # prova numa transação desfeita. Só em staging, uma vez por dia; a cadência é do comando.
    # Por ÚLTIMO, de propósito: ela troca as portas de saída por gravadores e pede um processo
    # novo (`renew_after_cycle`). Aqui o worker se renova com o ciclo inteiro já feito, e, se a
    # volta matar o processo, nenhuma outra rotina perde a vez (#5705).
    "fantasma_alpha",
)

MAINTENANCE_WORKER = "maintenance_worker"

_renewals: list[str] = []


def renew_after_cycle(reason: str) -> None:
    """Pede que o worker troque a si mesmo por um processo novo quando o ciclo acabar.

    Para o passo que suja o processo (a volta do fantasma). Trocar o programa no mesmo processo
    (``os.execv``) não duplica a memória do worker; o fork que fazia este papel duplicava, e o
    contêiner caía 2 s depois dele, com código 128 (#5705). Fora do laço do worker, não faz nada.
    """
    _renewals.append(reason)


#: Passos que não esperam o ciclo inteiro: rodam no ciclo, como os demais, e
#: também entre um ciclo e o seguinte, a cada :data:`FAST_INTERVAL_SECONDS`. Só
#: entra aqui o que é barato (uma consulta curta) e cujo atraso alguém sente no
#: balcão: a Via Cozinha do posto sem tela que não saiu (sem papel o lanche não
#: é feito) e a DANFE da entrega que a impressora não buscou (a sacola sai sem
#: ela). Com o prazo de busca de 1 min da Via Cozinha, o alerta sai entre 60 e
#: 90 s depois do disparo, em vez de 2 a 7 min.
FAST_COMMANDS = (
    "sweep_kitchen_print_jobs", "sweep_danfe_print_jobs", "sweep_pos_print_outcomes", "sweep_cash_receipts",
    # As sondas do Watchman que só leem o banco (``"fast"`` em ``WATCHMAN["ALERTING"]``): a reserva do agente do
    # balcão calada às 17h45 de 22/12 só virou aviso às 18h40 (#5737), atrás de 47 passos e das sondas de rede.
    ("check_watchman_alerts", {"group": "fast"}),
)
FAST_INTERVAL_SECONDS = 30

#: Prazo de cada tarefa do ciclo (O5 do laudo de 23/10). Antes, uma tarefa
#: pendurada (HTTP sem timeout, lock no banco) congelava as ~45 do ciclo e o
#: heartbeat junto, sem nada cair. O prazo é largo: as tarefas comuns levam
#: segundos; ele existe para "nunca", não para "lento".
COMMAND_TIMEOUT_SECONDS = 300
#: Tarefas que carregam a própria janela noturna e fazem trabalho de minutos.
COMMAND_TIMEOUTS = {
    "compute_product_affinity": 900,
    "recalculate_customer_insights": 900,
    # O grupo de rede em série: courier 40 + merchant 60 + web_operator 60 + soft 404 60 = 220 s. A soma dos prazos
    # das sondas de cada entrada cabe no prazo do comando (trava em test_watchman_passo_rapido.py).
    "check_watchman_alerts": 240,
}
#: Folga do watchdog sobre o prazo de cada passo: se o prazo da tarefa não
#: conseguiu interrompê-la (preso em código C que não devolve o controle), o
#: processo sai e a DO o reinicia.
WATCHDOG_GRACE_SECONDS = 120


class CommandTimedOut(BaseException):
    """Prazo da tarefa estourado.

    Deriva de ``BaseException`` de propósito: um ``except Exception`` dentro da
    tarefa não pode engolir o prazo e continuar rodando.
    """


@contextmanager
def _time_limit(seconds: float) -> Iterator[None]:
    """Interrompe o bloco com ``CommandTimedOut`` depois de ``seconds``.

    ``SIGALRM`` na thread principal: interrompe espera de rede e de banco (o
    psycopg devolve o controle ao Python no sinal), sem thread paralela segurando
    conexão. Fora da thread principal (ou sem ``setitimer``) não há prazo, e o
    watchdog continua de guarda. Um timer que já estava armado (por exemplo o do
    pytest-timeout) é rearmado com o que lhe restava.
    """
    if threading.current_thread() is not threading.main_thread() or not hasattr(signal, "setitimer"):
        yield
        return

    def _on_alarm(signum, frame):
        raise CommandTimedOut(seconds)

    previous_handler = signal.signal(signal.SIGALRM, _on_alarm)
    old_delay, old_interval = signal.setitimer(signal.ITIMER_REAL, seconds)
    started = _monotonic()
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous_handler)
        if old_delay:
            remaining = max(old_delay - (_monotonic() - started), 0.001)
            signal.setitimer(signal.ITIMER_REAL, remaining, old_interval)

#: Comandos cuja divergência volta IGUAL a cada ciclo até alguém resolver, e que
#: gritam SOZINHOS, uma vez, quando a divergência nasce. O
#: `reconcile_financial_day` re-reconcilia ontem a cada 5 min e, enquanto a
#: divergência estiver aberta, levanta o mesmo `CommandError`. Em 22/09 isso
#: virou 178 eventos no Sentry para UMA divergência; a memória em processo que
#: veio depois (#1088) esquecia a cada deploy, e cada deploy do dia gritava de
#: novo (201 eventos em SHOPMAN-2 até 25/09). O grito agora mora no próprio
#: comando e é durável: um `logger.error` quando o `OperatorAlert`
#: (`payment_reconciliation_failed`, dedupe `financial-day:<data>`)
#: NASCE — nem restart nem deploy o repetem, e uma divergência diferente abre
#: alerta novo e grita de novo. Aqui o `CommandError` desses comandos é só
#: rastro (aviso, sem traceback). Exceção que NÃO é `CommandError` segue
#: gritando sempre.
DIVERGENCIA_GRITA_NO_PROPRIO_COMANDO = frozenset({"reconcile_financial_day"})


class Command(BaseCommand):
    help = "Roda o ciclo de manutenção periódica (crons do deployment) em loop."
    # O boot não roda os system checks: eles carregam o URLconf inteiro (views, DRF, esquema da API), que
    # nenhum passo do ciclo usa: 68 MB do pico do boot medido em 23/12 (macOS), num contêiner de 512 MB
    # (#5705). Quem confere o projeto antes de cada deploy é o job `release` (`check --deploy`).
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument("--interval", type=int, default=300, help="Segundos entre ciclos (default 300).")
        parser.add_argument("--once", action="store_true", help="Roda um único ciclo e sai.")
        # A plataforma sobe o comando sem ela; quem a põe é o próprio worker, em `_renew`.
        parser.add_argument("--renewed", action="store_true", help="Uso do próprio worker: esta partida não é queda.")

    _watchdog: Watchdog | None = None

    def _alive(self, within_seconds: float) -> None:
        if self._watchdog is not None:
            self._watchdog.feed(within_seconds)

    def handle(self, *args, **options):
        interval = max(30, int(options["interval"]))
        once = bool(options["once"])
        _renewals.clear()
        if not once:
            self._mark("record_worker_start")
            if not options.get("renewed"):
                self._run_commands(("record_server_start",))
            self._watchdog = Watchdog(MAINTENANCE_WORKER).start()
        try:
            self._loop(interval, once)
        finally:
            if self._watchdog is not None:
                self._watchdog.stop()
                self._watchdog = None

    def _loop(self, interval: int, once: bool) -> None:
        while True:
            # Um ciclo NUNCA derruba o worker. Durante o sleep ocioso (default 5
            # min) a conexão de banco/cache é reciclada pelo pooler; se a primeira
            # chamada do ciclo seguinte reaparecer como erro (ex.: o heartbeat no
            # Redis), logamos e seguimos — o próximo ciclo reconecta. Sem isto o
            # processo saía, a DO reiniciava, e o alerta RESTART_COUNT disparava.
            started = time.monotonic()
            try:
                self._run_cycle()
            except Exception:
                logger.exception("maintenance_worker: ciclo falhou (worker continua)")
            if once:
                return
            if _renewals:
                self._renew()

            # Dormir o que RESTA do intervalo, não o intervalo inteiro. Antes, "a cada
            # 5 minutos" era falso para todos os crons daqui: o período real era
            # `interval + duração do ciclo`, e a duração cresce com a base. Um ciclo de
            # 90s virava um período de 6min30 sem ninguém notar — e a deriva se acumula.
            elapsed = time.monotonic() - started
            remaining = interval - elapsed
            if remaining > 0:
                self._nap_until(started + interval)
            else:
                # Ciclo mais lento que o intervalo: não dormir nada, e dizer. Silêncio
                # aqui esconderia que a manutenção não está dando conta.
                logger.warning(
                    "maintenance_worker: ciclo levou %.1fs, mais que o intervalo de %ds",
                    elapsed, interval,
                )

    def _renew(self) -> None:
        """Troca este processo por um novo do mesmo comando; se não der, sai com erro e a DO sobe outro.

        Seguir no processo sujo não é opção: um adaptador importado no meio da volta calaria envio de verdade.
        """
        from shopman.shop.services.observability import operational_event

        operational_event("maintenance_worker.renewed", reasons=sorted(set(_renewals)), peak_mb=round(_rss_peaks_mb()[0], 1))
        connections.close_all()
        try:
            import sentry_sdk

            sentry_sdk.flush(timeout=2)
        except Exception:  # noqa: BLE001  # o Sentry que não entrega não segura a renovação; fica a linha no log
            logger.warning("maintenance_worker: renovou sem entregar o Sentry", exc_info=True)
        sys.stdout.flush()
        sys.stderr.flush()
        comando = [arg for arg in sys.orig_argv if arg != "--renewed"]
        os.execv(sys.executable, [*comando, "--renewed"])

    def _nap_until(self, deadline: float) -> None:
        """Dorme até ``deadline`` (o próximo ciclo), acordando para os passos rápidos.

        Cochilos de no máximo :data:`FAST_INTERVAL_SECONDS`; depois de cada um que
        não chegou ao prazo, roda :data:`FAST_COMMANDS`. O cochilo que chega ao
        prazo não os roda: o ciclo que começa em seguida já os tem.
        """
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                return
            nap = min(FAST_INTERVAL_SECONDS, left)
            self._alive(nap + WATCHDOG_GRACE_SECONDS)
            time.sleep(nap)
            if deadline - time.monotonic() <= 0:
                return
            # O cache perde chave (FLUSHDB, failover): só no ciclo, o /ready/ ficou
            # 3 min 28 s em `worker_missing` em 21/12 (#5375). Ciclo preso não cochila.
            self._beat()
            try:
                close_old_connections()
                self._run_commands(FAST_COMMANDS)
            except Exception:
                logger.exception("maintenance_worker: passos rápidos falharam (worker continua)")
            self._beat()

    def _beat(self) -> None:
        """Regrava o batimento; cache fora não impede os passos (o /ready/ já acusa o cache)."""
        from shopman.orderman import worker_heartbeat

        try:
            worker_heartbeat.beat(MAINTENANCE_WORKER)
        except Exception as exc:  # noqa: BLE001  # silêncio-deliberado: o check `cache` do /ready/ acusa o cache fora
            logger.warning("maintenance_worker: batimento não gravado (%s); os passos rápidos seguem", exc.__class__.__name__)

    def _mark(self, name: str) -> None:
        """Partida e ciclo concluído, que o vigia confere de fora (#5737); cache fora não para o worker."""
        from shopman.shop.services import flow_watch

        try:
            getattr(flow_watch, name)()
        except Exception as exc:  # noqa: BLE001  # silêncio-deliberado: o check `cache` do /ready/ acusa o cache fora
            logger.warning("maintenance_worker: %s não gravado (%s)", name, exc.__class__.__name__)

    def _run_cycle(self) -> None:
        from shopman.orderman import worker_heartbeat

        # Higiene de conexão: um management command em loop não tem fronteira de
        # request, então o Django nunca recicla sozinho a conexão persistente do
        # Postgres. Após o sleep ela já passou do CONN_MAX_AGE e/ou foi derrubada
        # pelo pooler (PgBouncer). Sem este close, TODA query do ciclo falharia
        # até um restart — a manutenção viraria no-op silencioso.
        self._alive(COMMAND_TIMEOUT_SECONDS + WATCHDOG_GRACE_SECONDS)
        close_old_connections()
        worker_heartbeat.beat(MAINTENANCE_WORKER)
        self._run_commands(MAINTENANCE_COMMANDS)
        self._mark("record_cycle_done")

    def _run_commands(self, commands) -> None:
        """Roda cada tarefa com prazo, isolada: a falha de uma loga e a seguinte roda."""
        for entrada in commands:
            # A entrada é o nome, ou `(nome, kwargs)` quando a tarefa precisa de
            # opção — o `call_command` aceita as duas formas, e assim não é
            # preciso um comando-embrulho só para passar uma flag.
            command, kwargs = entrada if isinstance(entrada, tuple) else (entrada, {})
            timeout = COMMAND_TIMEOUTS.get(command, COMMAND_TIMEOUT_SECONDS)
            self._alive(timeout + WATCHDOG_GRACE_SECONDS)
            peaks = _rss_peaks_mb()
            try:
                with _time_limit(timeout):
                    if command == "process_marketing_outbox":
                        call_command(command, quiet_disabled=True, **kwargs)
                    else:
                        call_command(command, **kwargs)
            except CommandTimedOut:
                # Falha observável (Sentry pega o error): o nome e o prazo dizem
                # qual tarefa não dá conta. A conexão pode ter ficado no meio de
                # uma consulta; fechar faz a próxima tarefa reconectar limpo.
                logger.error(
                    "maintenance_worker: %s estourou o prazo de %ds e foi interrompido "
                    "(ciclo continua)",
                    command, timeout,
                )
                connections.close_all()
            except CommandError as exc:
                if command in DIVERGENCIA_GRITA_NO_PROPRIO_COMANDO:
                    logger.warning(
                        "maintenance_worker: %s segue com a divergência (%s); "
                        "o OperatorAlert aberto é o aviso, até alguém resolver",
                        command, exc,
                    )
                else:
                    logger.exception("maintenance_worker: %s falhou (ciclo continua)", command)
            except Exception:
                logger.exception("maintenance_worker: %s falhou (ciclo continua)", command)
            self._rss_fact(command, peaks)

    def _rss_fact(self, command: str, before: tuple[float, float]) -> None:
        """O passo que subiu o pico de memória vira fato (#5715): qual, quanto e onde ficou."""
        from shopman.shop.services.observability import operational_event

        (own, children), (own_before, children_before) = _rss_peaks_mb(), before
        if max(own - own_before, children - children_before) >= RSS_PEAK_STEP_MB:
            operational_event(
                "maintenance_worker.rss_peak", command=command, peak_mb=round(own, 1),
                grew_mb=round(own - own_before, 1), children_peak_mb=round(children, 1),
                children_grew_mb=round(children - children_before, 1),
            )
