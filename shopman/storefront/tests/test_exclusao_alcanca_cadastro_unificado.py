"""Excluir a conta alcança as fichas que a equipe unificou nela.

A unificação leva contatos, endereços e pedidos para a ficha que fica e deixa a antiga
inativa, com o nome, o e-mail e a nota de quem era. A exclusão limpava só a ficha que ficou.
"""
from __future__ import annotations

import uuid
from datetime import date

import pytest
from django.utils import timezone
from shopman.guestman.contrib.merge.service import MergeService
from shopman.guestman.models import Customer

from shopman.shop.services.account import anonymize_customer
from shopman.shop.tests.test_anonymize_reaches_orders import _sweep
from shopman.storefront.models import CustomerFavorite, StockAlertSubscription
from shopman.storefront.services import account_privacy

pytestmark = pytest.mark.django_db

EVIDENCIA = {"staff_override": True}


def _ficha(marca: str, telefone: str) -> Customer:
    return Customer.objects.create(
        ref=f"CUS-UNI-{marca}",
        first_name=f"NOME{marca}",
        last_name=f"SOBRENOME{marca}",
        email=f"{marca.lower()}@exemplo.test",
        phone=telefone,
        birthday=date(1990, 1, 2),
        notes=f"NOTA{marca}",
    )


@pytest.fixture
def fichas(db):
    """A mais velha foi unificada na antiga, e a antiga na atual."""
    velha, antiga, atual = (
        _ficha("VELHA", "+5543999990971"),
        _ficha("ANTIGA", "+5543999990972"),
        _ficha("ATUAL", "+5543999990973"),
    )
    MergeService.merge(velha, antiga, evidence=EVIDENCIA, actor="equipe")
    antiga.refresh_from_db()
    MergeService.merge(antiga, atual, evidence=EVIDENCIA, actor="equipe")
    atual.refresh_from_db()
    return velha, antiga, atual


def test_excluir_a_conta_limpa_as_fichas_unificadas_nela(fichas):
    agulhas = ("NOMEVELHA", "NOMEANTIGA", "NOMEATUAL", "velha@exemplo.test", "antiga@exemplo.test", "NOTAANTIGA")
    assert _sweep(("NOMEVELHA",)) and _sweep(("NOMEANTIGA",))

    anonymize_customer(fichas[-1])

    assert _sweep(agulhas) == []
    for ficha in fichas:
        ficha.refresh_from_db()
        assert (ficha.phone, ficha.email, ficha.birthday, ficha.is_active) == ("", "", None, False)


def test_ficha_de_outra_pessoa_e_unificacao_desfeita_ficam_como_estavam(db):
    outra = _ficha("OUTRA", "+5543999990974")
    separada = _ficha("SEPARADA", "+5543999990975")
    atual = _ficha("ATUAL", "+5543999990973")
    audit = MergeService.merge(separada, atual, evidence=EVIDENCIA, actor="equipe")
    MergeService.undo(audit.audit_id, actor="equipe")
    atual.refresh_from_db()

    anonymize_customer(atual)

    for ficha, nome in ((outra, "NOMEOUTRA"), (separada, "NOMESEPARADA")):
        ficha.refresh_from_db()
        assert (ficha.first_name, ficha.is_active) == (nome, True)


def test_os_avisos_e_favoritos_da_ficha_unificada_saem_com_a_conta(fichas):
    _velha, antiga, atual = fichas
    CustomerFavorite.objects.create(customer_ref=antiga.ref, sku="PAO-UNI")
    aviso = StockAlertSubscription.objects.create(
        sku="PAO-UNI", customer_ref=antiga.ref, contact_phone="+5543999990972",
        target_key="alvo-uni", evidence_hash="prova-uni", proof_status="verified", adult_declared=True,
    )

    account_privacy.delete_account(
        customer=atual, authorized_at=timezone.now(), idempotency_key=str(uuid.uuid4()),
    )

    assert not CustomerFavorite.objects.filter(customer_ref=antiga.ref).exists()
    aviso.refresh_from_db()
    assert (aviso.customer_ref, aviso.contact_phone) == ("", "")
    assert aviso.revoked_at is not None
    antiga.refresh_from_db()
    assert antiga.first_name == "Anonimizado"
