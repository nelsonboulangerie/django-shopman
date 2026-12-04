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
