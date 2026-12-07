"""Recusa automática por item que falta: ao cliente, "não está disponível agora".

Um canal com ``stock.check_on_commit`` recusa sozinho o pedido cujo item falta
(``auto_reject_unavailable``) ou cuja reserva não se confirmou
(``auto_reject_oos``). O cliente lê o texto do motivo "Acabou um item" da lista
única (``services/cancel_reasons.py``), nunca o do "Outro motivo" (DEV-2026-215).
"""

from __future__ import annotations

from unittest.mock import patch

from django.test import TestCase
from shopman.orderman.models import Directive, Order
from shopman.stockman.models import Hold, HoldStatus

from shopman.shop import lifecycle
from shopman.shop.projections import order_tracking
from shopman.shop.services import cancel_reasons, ifood_callbacks, ifood_cancellation
from shopman.shop.tests.test_commit_stock_gate import (
    _commit,
    _make_channel,
    _make_shop,
    _make_tracked_product,
    _open_session,
)

OUT_OF_STOCK = "out_of_stock"


def _assert_operator_alert(order, alert_type: str) -> None:
    """O Gestor recebe o alerta da recusa automática, como antes."""
    from shopman.backstage.models import OperatorAlert

    assert OperatorAlert.objects.filter(type=alert_type, order_ref=order.ref).exists(), alert_type


class RecusaAutomaticaIndisponivelTests(TestCase):
    SKU = "RECUSA-AUTO-SKU"
    OTHER_SKU = "RECUSA-AUTO-OUTRO"

    def setUp(self):
        _make_shop()
        self.channel = _make_channel(
            "recusa-auto",
            config={
                "confirmation": {"mode": "immediate"},
                "payment": {"method": "cash", "timing": "external"},
                "stock": {"check_on_commit": True},
            },
        )

    def _assert_customer_reads_out_of_stock(self, order, *, actor: str, alert: str) -> None:
        order.refresh_from_db()
        _assert_operator_alert(order, alert)
        self.assertEqual(order.status, Order.Status.CANCELLED)
        notice = Directive.objects.get(
            topic="notification.send",
            payload__order_ref=order.ref,
            payload__template="order_cancelled",
        )
        # O aviso e a página do pedido leem a mesma chave da lista única.
        self.assertEqual(
            notice.payload["status_note"],
            cancel_reasons.cancel_reason(OUT_OF_STOCK).customer_text,
        )
        self.assertEqual(notice.payload["reason_key"], OUT_OF_STOCK)
        self.assertEqual(cancel_reasons.reason_key_of(order.data), OUT_OF_STOCK)
        self.assertEqual(
            order_tracking._cancellation_customer_text(order.data),
            cancel_reasons.cancel_reason(OUT_OF_STOCK).customer_text,
        )
        self.assertEqual(order.data["cancelled_by"], actor)

    def test_item_que_falta_no_commit_chega_ao_cliente_como_indisponivel(self) -> None:
        _make_tracked_product(self.SKU, qty=1)
        _open_session(self.channel.ref, "RECUSA-AUTO-001", self.SKU, qty=3)
        with self.captureOnCommitCallbacks(execute=True):
            result = _commit("RECUSA-AUTO-001", self.channel.ref, "RECUSA-AUTO-KEY-001")

        order = Order.objects.get(ref=result.order_ref)
        self.assertEqual(order.data["availability_decision"]["source"], "stock.promise_decision")
        self._assert_customer_reads_out_of_stock(order, actor="auto_reject_unavailable", alert="rejected_unavailable")

    def test_reserva_que_nao_se_confirma_chega_ao_cliente_como_indisponivel(self) -> None:
        from shopman.shop.services import stock

        _make_tracked_product(self.SKU, qty=5)
        _make_tracked_product(self.OTHER_SKU, qty=5)
        session = _open_session(self.channel.ref, "RECUSA-AUTO-002", self.SKU, qty=1)
        session.update_items([
            *session.items,
            {"line_id": "L-OUTRO", "sku": self.OTHER_SKU, "name": "Outro", "qty": 1, "unit_price_q": 1000},
        ])
        real_hold = stock.hold

        def reserva_sem_um_item(order):
            # A reserva de um dos itens não se confirma: só o outro fica reservado.
            real_hold(order)
            order.data["hold_ids"] = [h for h in order.data["hold_ids"] if h["sku"] != self.SKU]
            order.save(update_fields=["data", "updated_at"])

        with patch("shopman.shop.lifecycle.stock.hold", side_effect=reserva_sem_um_item):
            with self.captureOnCommitCallbacks(execute=True):
                result = _commit("RECUSA-AUTO-002", self.channel.ref, "RECUSA-AUTO-KEY-002")

        order = Order.objects.get(ref=result.order_ref)
        self.assertEqual(order.data["availability_decision"]["source"], "stock.verify_holds")
        self._assert_customer_reads_out_of_stock(order, actor="auto_reject_oos", alert="rejected_oos")
        # A reserva que se confirmou volta no cancelamento.
        (kept,) = order.data["hold_ids"]
        hold = Hold.objects.get(pk=int(kept["hold_id"].split(":")[1]))
        self.assertEqual(hold.status, HoldStatus.RELEASED)


class RecusaAutomaticaNoIfoodTests(TestCase):
    """No pedido real do iFood, a recusa pede o cancelamento lá com o código de "Acabou um item"
    e o pedido espera a confirmação de lá, com as reservas que tem."""

    def _ifood_order(self, ref: str, data: dict) -> Order:
        return Order.objects.create(
            ref=ref, channel_ref="ifood", external_ref=f"ifood-{ref}", status="new",
            snapshot={"items": [{"sku": "RECUSA-IFOOD-SKU", "qty": 1}]}, data=data,
        )

    def _assert_asks_ifood_with_out_of_stock(self, order, *, alert: str) -> None:
        order.refresh_from_db()
        _assert_operator_alert(order, alert)
        request = order.data[ifood_cancellation.KEY]
        self.assertEqual(request["code"], ifood_callbacks.resolve_cancellation_code(OUT_OF_STOCK))
        self.assertEqual(request["context"]["cancellation_reason_key"], OUT_OF_STOCK)
        self.assertEqual(order.status, Order.Status.NEW)  # espera o iFood confirmar

    def test_item_que_falta_pede_o_cancelamento_ao_ifood(self) -> None:
        order = self._ifood_order("RECUSA-IFOOD-1", {})
        rejected = {"approved": False, "reason_code": "insufficient_supply", "available_qty": 0}
        with patch("shopman.shop.lifecycle.availability.decide", return_value=rejected):
            self.assertFalse(lifecycle._check_availability(order, lifecycle.ChannelConfig()))
        self._assert_asks_ifood_with_out_of_stock(order, alert="rejected_unavailable")

    def test_reserva_que_nao_se_confirma_pede_o_cancelamento_ao_ifood_sem_soltar_a_reserva(self) -> None:
        order = self._ifood_order("RECUSA-IFOOD-2", {"hold_ids": [{"sku": "OUTRO-SKU", "hold_id": "hold:1"}]})
        with patch("shopman.shop.lifecycle.stock.release") as release:
            self.assertFalse(lifecycle._verify_holds(order))
        self._assert_asks_ifood_with_out_of_stock(order, alert="rejected_oos")
        release.assert_not_called()


class RecusaSemCancelamentoNoCanalTests(TestCase):
    """A recusa no commit é cancelar o pedido novo: o canal que liga ``stock.check_on_commit``
    e tira ``new → cancelled`` das transições é configuração contraditória, recusada na origem."""

    PREFIX = 'lifecycle.transitions.new precisa de "cancelled"'
    CONFIG = {
        "confirmation": {"mode": "immediate"},
        "payment": {"method": "cash", "timing": "external"},
        "stock": {"check_on_commit": True},
        "lifecycle": {"transitions": {"new": ["accepted"], "accepted": ["cancelled"]}},
    }

    def setUp(self):
        _make_shop()

    def _config(self, **lifecycle) -> dict:
        config = {key: value for key, value in self.CONFIG.items() if key != "lifecycle"}
        return {**config, **lifecycle}

    def _commit(self, channel, sku: str, key: str):
        from shopman.orderman.tests.commit_support import seal_for

        from shopman.shop.services import sessions

        _make_tracked_product(sku, qty=1)
        _open_session(channel.ref, key, sku, qty=3)
        with self.captureOnCommitCallbacks(execute=True):
            return sessions.commit_session(
                session_key=key, channel_ref=channel.ref, idempotency_key=f"{key}-KEY", seal=seal_for(key, channel.ref),
            )

    def test_a_configuracao_contraditoria_nao_se_salva(self) -> None:
        from django.core.exceptions import ValidationError

        from shopman.shop.config import ChannelConfig
        from shopman.shop.models import Channel

        with self.assertRaises(ValueError) as caught:
            ChannelConfig.from_dict(self.CONFIG).validate()
        self.assertTrue(str(caught.exception).startswith(self.PREFIX), caught.exception)
        with self.assertRaises(ValidationError) as invalid:
            Channel(ref="recusa-sem-cancelar", name="Recusa", config=self.CONFIG).full_clean()
        self.assertTrue(invalid.exception.message_dict["config"][0].startswith(self.PREFIX), invalid.exception)

    def test_o_pedido_nao_nasce_no_canal_contraditorio(self) -> None:
        # Gravado direto, como um descritor ou o banco fariam sem passar pelo Admin.
        channel = _make_channel("recusa-sem-cancelar", config=self.CONFIG)
        with self.assertRaises(ValueError) as caught:
            self._commit(channel, "RECUSA-SEM-CANCELAR", "RECUSA-SEM-CANCELAR-1")
        self.assertTrue(str(caught.exception).startswith(self.PREFIX), caught.exception)
        self.assertFalse(Order.objects.filter(channel_ref=channel.ref).exists())

    def test_o_mapa_de_transicoes_fora_do_formato_nao_se_salva(self) -> None:
        from shopman.shop.config import ChannelConfig

        for gate in (True, False):
            for mapa in (
                None, {"transitions": "cancelled"}, {"transitions": {"new": "cancelled"}}, {"transitions": ["x"]},
            ):
                config = {**self._config(lifecycle=mapa), "stock": {"check_on_commit": gate}}
                with self.subTest(check_on_commit=gate, lifecycle=mapa):
                    with self.assertRaises(ValueError) as caught:
                        ChannelConfig.from_dict(config).validate()
                    self.assertTrue(str(caught.exception).startswith("lifecycle"), caught.exception)

    def test_o_canal_valido_recusa_o_pedido_com_o_motivo(self) -> None:
        from shopman.shop.config import ChannelConfig
        from shopman.shop.models import Channel

        valid = self._config(lifecycle={"transitions": {"new": ["accepted", "cancelled"], "accepted": ["cancelled"]}})
        # Mapa vazio (ausente ou ``{}``) é o padrão do Core, em que o pedido novo se cancela.
        empty = (self._config(), self._config(lifecycle={"transitions": {}}))
        for n, config in enumerate((valid, *empty)):
            ChannelConfig.from_dict(config).validate()
            Channel(ref=f"recusa-valida-{n}", name="Recusa", config=config).full_clean()

        channel = _make_channel("recusa-valida", config=valid)
        result = self._commit(channel, "RECUSA-VALIDA", "RECUSA-VALIDA-1")
        order = Order.objects.get(ref=result.order_ref)
        self.assertEqual(order.status, Order.Status.CANCELLED)
        self.assertEqual(cancel_reasons.reason_key_of(order.data), OUT_OF_STOCK)
        self.assertEqual(order.data["cancelled_by"], "auto_reject_unavailable")


class RecusaNoIfoodSoltaAReservaNoCanTests(TestCase):
    """No iFood real, a reserva que se confirmou fica com o pedido até o CAN, e volta nele."""

    SKU = "RECUSA-IFOOD-RESERVADO"
    MISSING_SKU = "RECUSA-IFOOD-SEM-RESERVA"

    def test_o_can_solta_a_reserva_que_se_confirmou(self) -> None:
        from shopman.shop.models import Channel
        from shopman.shop.services import ifood_events, stock

        _make_shop()
        Channel.objects.create(ref="ifood", name="iFood")
        _make_tracked_product(self.SKU, qty=5)
        _make_tracked_product(self.MISSING_SKU, qty=5)
        order = Order.objects.create(
            ref="RECUSA-IFOOD-CAN", channel_ref="ifood", external_ref="ifood-recusa-can", status="new",
            snapshot={"items": [{"sku": self.SKU, "qty": 1}, {"sku": self.MISSING_SKU, "qty": 1}]}, data={},
        )
        stock.hold(order)
        # A reserva de um dos itens não se confirma: só a do outro fica com o pedido.
        order.data["hold_ids"] = [h for h in order.data["hold_ids"] if h["sku"] == self.SKU]
        order.save(update_fields=["data", "updated_at"])
        (kept,) = order.data["hold_ids"]
        hold = Hold.objects.get(pk=int(kept["hold_id"].split(":")[1]))

        self.assertFalse(lifecycle._verify_holds(order))
        order.refresh_from_db()
        hold.refresh_from_db()
        self.assertEqual(order.status, Order.Status.NEW)  # espera o iFood confirmar
        self.assertNotEqual(hold.status, HoldStatus.RELEASED)

        with patch.object(ifood_events, "acknowledge", return_value=True):
            with self.captureOnCommitCallbacks(execute=True):
                ifood_events.process_events([{"id": "can-recusa", "code": "CAN", "orderId": order.external_ref}])

        order.refresh_from_db()
        hold.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELLED)
        self.assertEqual(order.data["cancelled_by"], "system:ifood")
        self.assertEqual(cancel_reasons.reason_key_of(order.data), OUT_OF_STOCK)
        self.assertEqual(hold.status, HoldStatus.RELEASED)


class MapaDoCanalDeixaCancelarTests(TestCase):
    """O mapa do canal deixa cancelar o pedido novo e o aceito (DEV-2026-228, #4272, #4278).

    O sistema cancela sozinho o pedido novo (falta no commit, prazo de aceite vencido,
    cobrança vencida) e o aceito (cobrança vencida, também a do link do PDV). Todos passam
    por ``cancellation.cancel``, que recusa sem gravar quando o mapa do pedido não leva a
    ``cancelled``: o pedido seguia ativo, sem motivo e sem saída. O canal que declara esse
    mapa é configuração contraditória, recusada na origem.
    """

    WEB = {
        "confirmation": {"mode": "auto_cancel", "timeout_minutes": 5},
        "payment": {"method": ["pix", "card"], "timing": "at_commit"},
    }
    BALCAO = {"confirmation": {"mode": "immediate"}, "payment": {"method": "cash", "timing": "external"}}
    SEM_NEW = {"new": ["accepted"], "accepted": ["cancelled"]}
    # Mapa declarado sem a chave ``new``: o Core o usa inteiro, e o pedido novo não sai.
    SEM_CHAVE_NEW = {"completed": []}
    SEM_ACCEPTED = {"new": ["accepted", "cancelled"], "accepted": ["ready"]}
    # ``accepted`` só como alvo de outro status, sem a chave: o pedido chega lá e não sai.
    SEM_ACCEPTED_INDIRETO = {"new": ["preparing", "cancelled"], "preparing": ["accepted"]}
    RECUSA = {
        "new": 'lifecycle.transitions.new precisa de "cancelled"',
        "accepted": 'lifecycle.transitions.accepted precisa de "cancelled"',
    }

    def setUp(self):
        _make_shop()

    @staticmethod
    def _with(base: dict, transitions) -> dict:
        return {**base, "lifecycle": {"transitions": transitions}}

    def test_o_mapa_que_nao_cancela_nao_se_salva(self) -> None:
        from django.core.exceptions import ValidationError

        from shopman.shop.config import ChannelConfig
        from shopman.shop.models import Channel

        for name, base in (("web", self.WEB), ("balcao", self.BALCAO)):
            for status, mapa in (
                ("new", self.SEM_NEW), ("new", self.SEM_CHAVE_NEW),
                ("accepted", self.SEM_ACCEPTED), ("accepted", self.SEM_ACCEPTED_INDIRETO),
            ):
                config = self._with(base, mapa)
                with self.subTest(canal=name, mapa=mapa):
                    with self.assertRaises(ValueError) as caught:
                        ChannelConfig.from_dict(config).validate()
                    self.assertTrue(str(caught.exception).startswith(self.RECUSA[status]), caught.exception)
                    with self.assertRaises(ValidationError) as invalid:
                        Channel(ref=f"mapa-{name}", name="Mapa", config=config).full_clean()
                    self.assertTrue(invalid.exception.message_dict["config"][0].startswith(self.RECUSA[status]))

    def test_o_pedido_nao_nasce_no_canal_que_nao_cancela(self) -> None:
        from shopman.orderman.tests.commit_support import seal_for

        from shopman.shop.services import sessions

        # Gravado direto, como um descritor ou o banco fariam sem passar pelo Admin.
        channel = _make_channel("mapa-sem-cancelar", config=self._with(self.BALCAO, self.SEM_NEW))
        _make_tracked_product("MAPA-SEM-CANCELAR", qty=5)
        _open_session(channel.ref, "MAPA-SEM-CANCELAR-S", "MAPA-SEM-CANCELAR", qty=1)
        with self.assertRaises(ValueError) as caught:
            with self.captureOnCommitCallbacks(execute=True):
                sessions.commit_session(
                    session_key="MAPA-SEM-CANCELAR-S", channel_ref=channel.ref,
                    idempotency_key="MAPA-SEM-CANCELAR-K", seal=seal_for("MAPA-SEM-CANCELAR-S", channel.ref),
                )
        self.assertTrue(str(caught.exception).startswith(self.RECUSA["new"]), caught.exception)
        self.assertFalse(Order.objects.filter(channel_ref=channel.ref).exists())

    def test_o_mapa_fora_do_formato_nao_se_salva(self) -> None:
        from shopman.shop.config import ChannelConfig

        for mapa in (
            False, 0, "", [], "cancelled", ["x"], {"new": "cancelled"}, {"new": [None]},
            {"new": [["cancelled"]]}, {"new": ["cancelado"]}, {"novo": ["cancelled"]},
        ):
            with self.subTest(transitions=mapa):
                with self.assertRaises(ValueError) as caught:
                    ChannelConfig.from_dict(self._with(self.BALCAO, mapa)).validate()
                message = str(caught.exception)
                self.assertTrue(message.startswith("lifecycle"), message)
                self.assertIn("cancelled, returned", message)

    def test_o_mapa_valido_salva(self) -> None:
        from config.instance_descriptors import declared_channel, load_descriptor
        from config.management.commands.seed import NELSON_INSTANCE_DESCRIPTOR
        from shopman.shop.config import ChannelConfig
        from shopman.shop.models import Channel

        web = declared_channel(load_descriptor(NELSON_INSTANCE_DESCRIPTOR), "web")
        declared = web["config"]["overrides"]["lifecycle"]["transitions"]
        configs = (
            self.WEB,
            {**self.WEB, "lifecycle": {}},
            self._with(self.WEB, None),
            self._with(self.WEB, {}),
            # Sem ``accepted`` no mapa, ele não precisa de ``cancelled``.
            self._with(self.BALCAO, {"new": ["completed", "cancelled"], "completed": []}),
            self._with(self.WEB, declared),
        )
        for n, config in enumerate(configs):
            with self.subTest(config=config):
                ChannelConfig.from_dict(config).validate()
                Channel(ref=f"mapa-valido-{n}", name="Mapa", config=config).full_clean()
