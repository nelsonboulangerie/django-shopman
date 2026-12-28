"""Depois de a equipe unificar dois cadastros, os dois números seguem entrando na conta.

A ficha absorvida guarda o próprio telefone como histórico. Contada como segunda dona do
número, ela fazia o pedido de código responder "este número aparece em mais de um cadastro".
"""
from __future__ import annotations

import pytest
from django.conf import settings
from django.utils.module_loading import import_string
from shopman.doorman.protocols.identity import IdentityConflict
from shopman.guestman.contrib.merge.service import MergeService
from shopman.guestman.models import ContactPoint, Customer

pytestmark = pytest.mark.django_db

EVIDENCIA = {"staff_override": True}
ANTIGO, ATUAL, MAIS_VELHO = "+5543999990981", "+5543999990982", "+5543999990983"


def _ficha(ref: str, telefone: str) -> Customer:
    ficha = Customer.objects.create(ref=ref, first_name="Lia", phone=telefone)
    ContactPoint.objects.filter(customer=ficha).update(is_verified=True)
    return ficha


def _dono(telefone: str):
    resolver = import_string(settings.DOORMAN["IDENTITY_RESOLVER_CLASS"])()
    try:
        dono = resolver.resolve("phone", telefone)
    except IdentityConflict:
        return "conflito"
    return getattr(dono, "subject_id", None)


def _unifica(sai: Customer, fica: Customer):
    sai.refresh_from_db()
    fica.refresh_from_db()
    return MergeService.merge(sai, fica, evidence=EVIDENCIA, actor="equipe")


def test_os_dois_numeros_entram_no_cadastro_que_ficou():
    antiga, atual = _ficha("CUS-ANTIGA", ANTIGO), _ficha("CUS-ATUAL", ATUAL)

    _unifica(antiga, atual)

    assert (_dono(ANTIGO), _dono(ATUAL)) == (atual.uuid, atual.uuid)


def test_vale_para_quem_foi_unificado_duas_vezes():
    velha, antiga, atual = (
        _ficha("CUS-VELHA", MAIS_VELHO), _ficha("CUS-ANTIGA", ANTIGO), _ficha("CUS-ATUAL", ATUAL),
    )
    _unifica(velha, antiga)
    _unifica(antiga, atual)

    assert {_dono(MAIS_VELHO), _dono(ANTIGO), _dono(ATUAL)} == {atual.uuid}


def test_desfeita_a_unificacao_cada_numero_volta_ao_seu_cadastro():
    antiga, atual = _ficha("CUS-ANTIGA", ANTIGO), _ficha("CUS-ATUAL", ATUAL)
    resultado = _unifica(antiga, atual)
    assert _dono(ANTIGO) == atual.uuid

    MergeService.undo(resultado.audit_id, actor="equipe")

    assert (_dono(ANTIGO), _dono(ATUAL)) == (antiga.uuid, atual.uuid)


def test_cadastro_desativado_sem_unificacao_continua_em_conflito():
    """Só a unificação feita pela equipe diz que as duas fichas são a mesma pessoa."""
    desativada, atual = _ficha("CUS-DESATIVADA", ANTIGO), _ficha("CUS-ATUAL", ATUAL)
    ContactPoint.objects.filter(customer=desativada).update(customer=atual, is_primary=False)
    Customer.objects.filter(pk=desativada.pk).update(is_active=False)

    assert _dono(ANTIGO) == "conflito"
