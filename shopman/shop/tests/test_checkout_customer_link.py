"""O vínculo do pedido com o cadastro não some calado.

``ensure_customer`` tinha um ``except IntegrityError: pass``. O pedido fechava,
o cadastro não nascia, e ninguém ficava sabendo: o cliente perdia histórico,
fidelidade e rastreio, e a padaria não tinha como perceber. Agora a colisão ou
VINCULA ao dono existente (é o mesmo telefone, que nesta loja é a identidade do
cliente) ou vira alerta de operador.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from shopman.guestman.models import ContactPoint, Customer

from shopman.backstage.models import OperatorAlert
from shopman.shop.services import checkout

pytestmark = pytest.mark.django_db


class _Intent:
    def __init__(self, phone: str, name: str = "Ana", ref: str = ""):
        self.customer_phone = phone
        self.customer_name = name
        self.customer_ref = ref  # vazio: o telefone foi só digitado


@pytest.mark.parametrize(("ref", "name"), [("CUS-LINK-01", "Ana"), ("", "")], ids=["provou o número", "só digitou"])
def test_colisao_com_cadastro_ativo_vincula_em_vez_de_descartar(ref, name):
    """Corrida entre dois checkouts do mesmo número: o dono é o cadastro certo."""
    dono = Customer.objects.create(ref="CUS-LINK-01", first_name="", phone="+5543988883333")

    # A busca inicial não vê o dono (é o que a corrida produz); a criação bate no
    # UNIQUE global do ContactPoint.
    with patch.object(checkout, "logger"):
        with patch(
            "shopman.guestman.services.customer.get_by_phone", return_value=None
        ):
            checkout.ensure_customer(_Intent("+5543988883333", ref=ref), order_ref="ORD-LINK-1")

    dono.refresh_from_db()
    # O dono é o cadastro que já existe. O nome do checkout só preenche a lacuna de quem provou ser ele.
    assert dono.first_name == name
    assert Customer.objects.filter(phone="+5543988883333").count() == 1
    assert not OperatorAlert.objects.exists()


def test_telefone_preso_em_cadastro_desativado_vira_alerta():
    """Sem dono utilizável, o pedido fica sem cadastro — e isso GRITA."""
    desativado = Customer.objects.create(
        ref="CUS-LINK-02", first_name="Antigo", phone="+5543988884444"
    )
    desativado.is_active = False
    desativado.save(update_fields=["is_active"])

    with patch.object(checkout, "logger"):
        checkout.ensure_customer(_Intent("+5543988884444"), order_ref="ORD-LINK-2")

    aviso = OperatorAlert.objects.get()
    assert aviso.type == "checkout_customer_unlinked"
    assert aviso.order_ref == "ORD-LINK-2"
    assert "desativado" in aviso.message

    # E o cadastro desativado NÃO foi ressuscitado nem escrito.
    desativado.refresh_from_db()
    assert desativado.first_name == "Antigo"
    assert desativado.is_active is False
    # Nem sobrou cadastro meia-boca: `customer_service.create` é atômico.
    assert not Customer.objects.filter(ref__startswith="WEB-").exists()


def test_telefone_novo_cria_o_cadastro_normalmente():
    checkout.ensure_customer(_Intent("+5543988885555", name="Bia"), order_ref="ORD-LINK-3")

    criado = Customer.objects.get(phone="+5543988885555")
    assert criado.first_name == "Bia"
    assert criado.ref.startswith("WEB-")
    assert ContactPoint.objects.filter(
        customer=criado, type=ContactPoint.Type.PHONE
    ).exists()
