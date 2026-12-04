"""O número que saiu do cadastro não abre a conta pelo cache (reparo do #1874).

O #1874 fez o número antigo deixar de abrir a conta: o contato e a chave de login
saem juntos. Sobrou o cache ``Customer.phone``: quando o contato sai por um caminho
que não reescreve o cache (exclusão no Admin, por exemplo), o número continua no
cache. O ``resolve`` não o aceita (cache nunca é prova), mas o
``_claim_unproven_holder`` o lê como "contato digitado no balcão, ainda sem prova"
e entrega a conta a quem provar o número: quem recebeu da operadora o número
reciclado entra na conta de quem o deixou.

Contrato do #1874 que vale aqui: o código certo no número antigo abre uma conta
NOVA, e a conta de quem o deixou não é achada por ele.

As regras do cache que o conserto tem de seguir, uma por teste depois do caso do
número reciclado: o cache sai em todo caminho que apaga o contato, não só no Admin;
sai só quando nenhum contato da mesma família (telefone e WhatsApp, ou e-mail)
desse cadastro ainda guarda o valor; sai só quando guarda exatamente o valor
apagado; vale para telefone, WhatsApp e e-mail; e nunca rematerializa contato
apagado.
"""

from __future__ import annotations

import pytest
from shopman.doorman.models import VerificationCode
from shopman.doorman.models.verification_code import generate_raw_code
from shopman.doorman.services.verification import AuthService
from shopman.guestman.adapters.auth import IdentityResolver
from shopman.guestman.admin_forms import delete_contact_point_from_admin
from shopman.guestman.models import ContactPoint, Customer

pytestmark = pytest.mark.django_db

NUMERO_ANTIGO = "+5543999990301"
OUTRO_NUMERO = "+5543999990302"
EMAIL = "ana@example.com"


def _codigo_valido(numero: str) -> str:
    raw_code, digest = generate_raw_code()
    VerificationCode.objects.create(
        code_hash=digest,
        target_value=numero,
        purpose=VerificationCode.Purpose.LOGIN,
        delivery_method=VerificationCode.DeliveryMethod.SMS,
        status=VerificationCode.Status.SENT,
    )
    return raw_code


def _contato(cliente: Customer, tipo: str, valor: str, *, principal: bool = False) -> ContactPoint:
    return ContactPoint.objects.create(
        customer=cliente,
        type=tipo,
        value_normalized=valor,
        is_primary=principal,
    )


def test_numero_que_saiu_do_cadastro_abre_conta_nova_e_nao_a_de_quem_o_deixou():
    ana = Customer.objects.create(ref="ANA-1874", first_name="Ana", phone=NUMERO_ANTIGO)
    # Ana já entrou pelo número: o contato fica provado e a chave de login nasce.
    entrada_da_ana = AuthService.verify_for_login(NUMERO_ANTIGO, _codigo_valido(NUMERO_ANTIGO))
    assert entrada_da_ana.success is True, entrada_da_ana.error
    assert entrada_da_ana.customer.subject_id == ana.uuid

    # A equipe tira o número do cadastro dela pelo Admin (o número mudou de dono).
    contato = ContactPoint.objects.get(type=ContactPoint.Type.PHONE, value_normalized=NUMERO_ANTIGO)
    delete_contact_point_from_admin(contato)
    assert not ContactPoint.objects.filter(value_normalized=NUMERO_ANTIGO).exists()

    # Quem recebeu o número da operadora pede o código e acerta.
    assert IdentityResolver().resolve("phone", NUMERO_ANTIGO) is None
    entrada_do_estranho = AuthService.verify_for_login(NUMERO_ANTIGO, _codigo_valido(NUMERO_ANTIGO))

    assert entrada_do_estranho.success is True, entrada_do_estranho.error
    assert entrada_do_estranho.customer.subject_id != ana.uuid
    contato_novo = ContactPoint.objects.get(type=ContactPoint.Type.PHONE, value_normalized=NUMERO_ANTIGO)
    assert contato_novo.customer_id != ana.pk


def test_whatsapp_que_sai_com_o_telefone_do_mesmo_numero_ficando_mantem_o_cache():
    # O Admin recusa apagar o telefone com WhatsApp irmão; sai o WhatsApp.
    ana = Customer.objects.create(ref="ANA-FAMILIA", first_name="Ana", phone=NUMERO_ANTIGO)
    assert ContactPoint.objects.filter(
        customer=ana, type=ContactPoint.Type.PHONE, value_normalized=NUMERO_ANTIGO
    ).exists()
    whatsapp = _contato(ana, ContactPoint.Type.WHATSAPP, NUMERO_ANTIGO, principal=True)

    delete_contact_point_from_admin(whatsapp)

    ana.refresh_from_db()
    assert ana.phone == NUMERO_ANTIGO


def test_whatsapp_que_sai_tira_o_numero_do_cache_mesmo_ficando_telefone_de_outro_numero():
    # Ficar um contato da família não basta: ele tem de guardar o MESMO número.
    ana = Customer.objects.create(ref="ANA-OUTRO-TELEFONE", first_name="Ana")
    Customer.objects.filter(pk=ana.pk).update(phone=NUMERO_ANTIGO)
    whatsapp = _contato(ana, ContactPoint.Type.WHATSAPP, NUMERO_ANTIGO, principal=True)
    _contato(ana, ContactPoint.Type.PHONE, OUTRO_NUMERO)

    delete_contact_point_from_admin(whatsapp)

    ana.refresh_from_db()
    assert ana.phone == ""
    assert ContactPoint.objects.filter(
        customer=ana, type=ContactPoint.Type.PHONE, value_normalized=OUTRO_NUMERO
    ).exists()


def test_whatsapp_do_mesmo_numero_em_outro_cadastro_nao_segura_o_cache():
    # A família que conta é a do próprio cadastro, não a de quem mais guarda o número.
    ana = Customer.objects.create(ref="ANA-OUTRO-CADASTRO", first_name="Ana", phone=NUMERO_ANTIGO)
    bia = Customer.objects.create(ref="BIA-OUTRO-CADASTRO", first_name="Bia")
    _contato(bia, ContactPoint.Type.WHATSAPP, NUMERO_ANTIGO, principal=True)

    ContactPoint.objects.get(customer=ana, type=ContactPoint.Type.PHONE, value_normalized=NUMERO_ANTIGO).delete()

    ana.refresh_from_db()
    assert ana.phone == ""


def test_contato_secundario_que_sai_nao_zera_o_cache_de_outro_numero():
    ana = Customer.objects.create(ref="ANA-SECUNDARIO", first_name="Ana", phone=NUMERO_ANTIGO)
    secundario = _contato(ana, ContactPoint.Type.PHONE, OUTRO_NUMERO)

    delete_contact_point_from_admin(secundario)

    ana.refresh_from_db()
    assert ana.phone == NUMERO_ANTIGO


def test_contato_apagado_fora_do_admin_tambem_tira_o_numero_do_cache():
    ana = Customer.objects.create(ref="ANA-DIRETO", first_name="Ana", phone=NUMERO_ANTIGO)

    ContactPoint.objects.get(customer=ana, type=ContactPoint.Type.PHONE, value_normalized=NUMERO_ANTIGO).delete()

    ana.refresh_from_db()
    assert ana.phone == ""


def test_whatsapp_que_era_o_unico_contato_do_numero_tira_o_numero_do_cache():
    ana = Customer.objects.create(ref="ANA-WHATSAPP", first_name="Ana")
    Customer.objects.filter(pk=ana.pk).update(phone=NUMERO_ANTIGO)
    whatsapp = _contato(ana, ContactPoint.Type.WHATSAPP, NUMERO_ANTIGO, principal=True)

    delete_contact_point_from_admin(whatsapp)

    ana.refresh_from_db()
    assert ana.phone == ""


def test_email_que_sai_do_cadastro_sai_do_cache():
    ana = Customer.objects.create(ref="ANA-EMAIL", first_name="Ana", email=EMAIL)
    contato = ContactPoint.objects.get(customer=ana, type=ContactPoint.Type.EMAIL, value_normalized=EMAIL)

    delete_contact_point_from_admin(contato)

    ana.refresh_from_db()
    assert ana.email == ""


def test_apagar_todos_os_contatos_de_uma_vez_nao_traz_nenhum_de_volta():
    ana = Customer.objects.create(ref="ANA-TODOS", first_name="Ana", phone=NUMERO_ANTIGO, email=EMAIL)
    assert ContactPoint.objects.filter(customer=ana).count() == 2

    ContactPoint.objects.filter(customer=ana).delete()

    assert not ContactPoint.objects.filter(customer=ana).exists()
    ana.refresh_from_db()
    assert (ana.phone, ana.email) == ("", "")
