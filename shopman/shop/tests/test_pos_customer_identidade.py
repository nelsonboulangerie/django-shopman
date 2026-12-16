"""O telefone digitado NÃO troca o dono do pedido.

Comanda com o cliente A associado; o operador digita no campo WhatsApp um
telefone que é de B e conclui. Antes disto, o resolve achava um único candidato
(B), devolvia B, e o front sobrescrevia ref/nome/telefone/e-mail do carrinho —
sem erro, sem aviso, sem nada na tela. Se o nome de B fosse placeholder
("Cliente 1234"), o nome de A ainda ia parar no cadastro de B.

A detecção de conflito sempre existiu em ``_resolve_pos_customer``; o que
faltava era o ``customer_ref`` do cliente já associado CHEGAR até ela. Com o ref
viajando, o caso tem dois candidatos (A por ref, B por telefone) e cai no
conflito — que a tela transforma em escolha do operador.

Irmão por CPF: ``test_fiscal_cpf_e_pedido.py::
test_cpf_da_nota_nao_rouba_a_venda_de_quem_ja_foi_identificado``.

E a outra metade: corrigir um contato errado pelo PDV. O merge só preenchia
lacuna, então telefone digitado errado ontem só tinha conserto no Admin.
"""

from __future__ import annotations

import pytest
from shopman.guestman.models import ContactPoint, Customer, CustomerAddress

from shopman.shop.models import Channel, Shop
from shopman.shop.services import pos as pos_service
from shopman.shop.services.pos import (
    PosCustomerConflict,
    PosCustomerMergeError,
    _persist_customer_from_payload,
    merge_pos_customers,
    resolve_or_create_customer,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def _pdv():
    Shop.objects.create(name="T", brand_name="T")
    Channel.objects.create(ref="pdv", name="PDV", is_active=True, config={})


def _customer(first_name: str, last_name: str, phone: str = "", **extra) -> Customer:
    # O `Customer` já materializa o ContactPoint principal a partir do `phone`.
    return Customer.objects.create(
        ref=Customer.generate_ref(),
        first_name=first_name,
        last_name=last_name,
        phone=phone,
        **extra,
    )


def test_pos_customer_resolution_returns_the_customer_for_the_exact_phone(_pdv):
    customer = _customer("Ana", "Prado", "+5543999990011")

    assert pos_service.resolve_customer(customer.phone) == customer
    assert pos_service.resolve_customer("") is None


# ── 1 · O BUG: telefone de outro cliente trocava o dono do pedido ────────────


def test_telefone_de_outro_cliente_nao_troca_o_dono_do_pedido(_pdv):
    """O caso do balcão, na íntegra: A na comanda, telefone de B no campo."""
    a = _customer("Ana", "Prado", "+5543999990011")
    b = _customer("Bruno", "Souza", "+5543999990022")

    with pytest.raises(PosCustomerConflict) as excinfo:
        resolve_or_create_customer(
            ref=a.ref,
            name="Ana Prado",
            phone="43999990022",   # o telefone é de B
            operator_username="op",
        )

    conflito = excinfo.value
    assert conflito.field == "customer_phone"
    assert "WhatsApp" in str(conflito)

    # A tela precisa dos DOIS lados nomeados para oferecer a saída de um toque.
    por_ref = {row["ref"]: row for row in conflito.candidates}
    assert set(por_ref) == {a.ref, b.ref}
    assert por_ref[a.ref]["is_current"] is True
    assert por_ref[a.ref]["matched_by"] == ["ref"]
    assert por_ref[b.ref]["is_current"] is False
    assert por_ref[b.ref]["matched_by"] == ["phone"]
    assert por_ref[b.ref]["name"] == "Bruno Souza"


def test_a_recusa_nao_escreve_nada_em_ninguem(_pdv):
    """Agravante do bug: o nome de A ia parar no cadastro placeholder de B."""
    a = _customer("Ana", "Prado", "+5543999990011")
    b = _customer("Cliente", "0022", "+5543999990022")   # nome placeholder

    with pytest.raises(PosCustomerConflict):
        resolve_or_create_customer(
            ref=a.ref, name="Ana Prado", phone="43999990022", operator_username="op",
        )

    b.refresh_from_db()
    a.refresh_from_db()
    assert b.name == "Cliente 0022"          # `should_refresh_name` não foi alcançado
    assert a.phone == "+5543999990011"       # e A ficou como estava
    assert Customer.objects.count() == 2     # nem cadastro novo nasceu


@pytest.mark.parametrize("identifier", ["phone", "email", "tax_id"])
def test_registration_without_name_requires_explicit_selection(_pdv, identifier):
    existing = _customer("Bruno", "Souza", "+5543999990022", email="bruno@example.com", document="52998224725")
    value = {"phone": "43999990022", "email": "bruno@example.com", "tax_id": "52998224725"}[identifier]
    with pytest.raises(PosCustomerConflict) as conflict:
        resolve_or_create_customer(**{identifier: value}, operator_username="op")
    assert conflict.value.candidates[0]["ref"] == existing.ref
    assert Customer.objects.count() == 1


def test_o_proprio_telefone_do_cliente_associado_nao_conflita(_pdv):
    """O caminho normal: o telefone no campo é o do próprio cliente da comanda."""
    a = _customer("Ana", "Prado", "+5543999990011")

    resolvido = resolve_or_create_customer(
        ref=a.ref, name="Ana Prado", phone="43999990011", operator_username="op",
    )

    assert resolvido["ref"] == a.ref
    assert resolvido["created"] is False


def test_ref_sozinho_resolve_o_cliente_associado(_pdv):
    """Cliente sem telefone (só nome) continua alcançável pelo ref."""
    a = _customer("Ana", "Prado")

    resolvido = resolve_or_create_customer(ref=a.ref, operator_username="op")

    assert resolvido["ref"] == a.ref


def test_cpf_de_terceiro_tambem_cai_no_conflito_com_o_campo_certo(_pdv):
    """A mesma trava vale para CPF: o campo nomeado é o do documento."""
    a = _customer("Ana", "Prado", "+5543999990011")
    _customer("Bruno", "Souza", "+5543999990022", document="52998224725")

    with pytest.raises(PosCustomerConflict) as excinfo:
        resolve_or_create_customer(ref=a.ref, tax_id="52998224725", operator_username="op")

    assert excinfo.value.field == "customer_tax_id"
    assert "CPF/CNPJ" in str(excinfo.value)


def test_dois_intrusos_por_campos_diferentes_caem_na_frase_generica(_pdv):
    """Sem UM campo culpado, a tela não pode nomear um — e o texto assume isso."""
    a = _customer("Ana", "Prado", "+5543999990011")
    _customer("Bruno", "Souza", "+5543999990022")
    _customer("Célia", "Dias", "+5543999990033", document="52998224725")

    with pytest.raises(PosCustomerConflict) as excinfo:
        resolve_or_create_customer(
            ref=a.ref, phone="43999990022", tax_id="52998224725", operator_username="op",
        )

    assert excinfo.value.field == ""
    assert "cadastros diferentes" in str(excinfo.value)
    assert len(excinfo.value.candidates) == 3


def test_o_conflito_continua_valendo_no_commit_da_venda(_pdv):
    """A comanda salva carrega `customer_ref`: fechar a venda não fura a trava."""
    a = _customer("Ana", "Prado", "+5543999990011")
    _customer("Bruno", "Souza", "+5543999990022")

    with pytest.raises(PosCustomerConflict):
        _persist_customer_from_payload(
            {"customer_ref": a.ref, "customer_phone": "43999990022"},
            operator_username="op",
        )


# ── 4 · CORRIGIR o contato pelo PDV, com a palavra do operador ───────────────


def test_sem_a_palavra_do_operador_o_telefone_certo_nao_e_reescrito(_pdv):
    """A regra velha continua de pé: campo preenchido não muda por inércia."""
    a = _customer("Ana", "Prado", "+5543999990011")

    resolve_or_create_customer(
        ref=a.ref, name="Ana Prado", phone="43988887777", operator_username="op",
    )

    a.refresh_from_db()
    assert a.phone == "+5543999990011"


def test_com_a_palavra_do_operador_o_telefone_errado_tem_conserto(_pdv):
    """O número novo vira o PRINCIPAL, e o cache do cadastro acompanha."""
    a = _customer("Ana", "Prado", "+5543999990011")

    resolvido = resolve_or_create_customer(
        ref=a.ref,
        name="Ana Prado",
        phone="43988887777",
        contact_correction=True,
        operator_username="op",
    )

    a.refresh_from_db()
    assert resolvido["ref"] == a.ref
    assert a.phone == "+5543988887777"
    novo = ContactPoint.objects.get(customer=a, value_normalized="+5543988887777")
    assert novo.is_primary is True
    # Corrigir é TROCAR (A4-1): o antigo sai, para não seguir abrindo a conta.
    assert not ContactPoint.objects.filter(value_normalized="+5543999990011").exists()


def test_a_correcao_recusa_quando_o_numero_novo_ja_e_de_terceiro(_pdv):
    """Corrigir não é roubar: o conflito vem ANTES, com a mesma gêmea na tela."""
    a = _customer("Ana", "Prado", "+5543999990011")
    b = _customer("Bruno", "Souza", "+5543999990022")

    with pytest.raises(PosCustomerConflict):
        resolve_or_create_customer(
            ref=a.ref, phone="43999990022", contact_correction=True, operator_username="op",
        )

    a.refresh_from_db()
    b.refresh_from_db()
    assert a.phone == "+5543999990011"
    assert b.phone == "+5543999990022"


def test_a_correcao_so_vale_para_o_cadastro_que_o_ref_apontou(_pdv):
    """Sem ref não há 'de quem' corrigir — e o resolve por telefone não vira porta."""
    b = _customer("Bruno", "Souza", "+5543999990022")

    with pytest.raises(PosCustomerConflict):
        resolve_or_create_customer(
            phone="43999990022",
            email="bruno@example.com",
            contact_correction=True,
            operator_username="op",
        )

    b.refresh_from_db()
    assert b.email == ""


def test_a_correcao_nao_toca_no_documento_fiscal(_pdv):
    """O CPF pedido nesta venda pode ser o do marido: nunca é correção de identidade."""
    a = _customer("Ana", "Prado", "+5543999990011", document="52998224725")

    resolve_or_create_customer(
        ref=a.ref,
        phone="43988887777",
        tax_id="11144477735",
        contact_correction=True,
        operator_username="op",
    )

    a.refresh_from_db()
    assert a.phone == "+5543988887777"     # contato corrigiu
    assert a.document == "52998224725"     # documento NÃO


def test_a_correcao_troca_o_email_do_cadastro(_pdv):
    a = _customer("Ana", "Prado", "+5543999990011", email="antigo@example.com")

    resolve_or_create_customer(
        ref=a.ref, email="novo@example.com", contact_correction=True, operator_username="op",
    )

    a.refresh_from_db()
    assert a.email == "novo@example.com"


@pytest.mark.parametrize("same_name", [False, True])
def test_new_named_customer_requires_selection_of_existing_phone(_pdv, same_name):
    existing = _customer("Cliente", "0022", "+5543999990022")
    before_metadata = existing.metadata.copy()
    with pytest.raises(PosCustomerConflict) as conflict:
        resolve_or_create_customer(
            name=existing.name if same_name else "Outra Pessoa",
            phone="(43) 99999-0022",
            email="new@example.com",
            operator_username="op",
        )
    assert conflict.value.field == "customer_phone"
    assert conflict.value.candidates[0]["ref"] == existing.ref
    assert conflict.value.candidates[0]["is_current"] is False
    existing.refresh_from_db()
    assert existing.name == "Cliente 0022"
    assert existing.email == ""
    assert existing.metadata == before_metadata
    assert not ContactPoint.objects.filter(value_normalized="new@example.com").exists()
    assert Customer.objects.count() == 1


def test_sale_cannot_bypass_duplicate_customer_confirmation(_pdv):
    existing = _customer("Ana", "Prado", "+5543999990011")
    with pytest.raises(PosCustomerConflict):
        _persist_customer_from_payload(
            {"customer_name": "Outra Pessoa", "customer_phone": "43999990011"},
            operator_username="op",
        )
    assert Customer.objects.count() == 1
    assert resolve_or_create_customer(ref=existing.ref, operator_username="op")["ref"] == existing.ref


def test_stale_selection_never_falls_back_to_another_customer(_pdv):
    existing = _customer("Bruno", "Souza", "+5543999990022")
    with pytest.raises(ValueError, match="cadastro selecionado não está disponível"):
        resolve_or_create_customer(ref="missing", phone=existing.phone, operator_username="op")
    assert Customer.objects.count() == 1


def test_inactive_selection_never_recreates_pos_profile_or_children(_pdv):
    customer = _customer("Ana", "Prado", "+5543999990011")
    Customer.objects.filter(pk=customer.pk).update(is_active=False, metadata={})

    with pytest.raises(ValueError, match="cadastro selecionado não está disponível"):
        _persist_customer_from_payload(
            {
                "customer_ref": customer.ref,
                "customer_phone": "43988887777",
                "customer_contact_correction": True,
                "customer_email": "nova@example.com",
                "customer_tax_id": "52998224725",
                "delivery_address": "Rua que não pode voltar, 10",
            },
            operator_username="op",
        )

    customer.refresh_from_db()
    assert customer.is_active is False
    assert customer.phone == "+5543999990011"
    assert customer.email == ""
    assert customer.document == ""
    assert customer.metadata == {}
    assert not CustomerAddress.objects.filter(customer=customer).exists()
    assert not ContactPoint.objects.filter(
        customer=customer,
        value_normalized__in=("+5543988887777", "nova@example.com"),
    ).exists()


def test_pos_merge_refuses_inactive_target_before_moving_children(_pdv):
    source = _customer("Ana", "Prado", "+5543999990011")
    target = _customer("Bia", "Silva", "+5543999990022")
    address = CustomerAddress.objects.create(
        customer=source,
        label="home",
        formatted_address="Rua da Ana, 10",
    )
    Customer.objects.filter(pk=target.pk).update(is_active=False)

    with pytest.raises(PosCustomerMergeError, match="cadastro que ficaria está desativado"):
        merge_pos_customers(
            source_ref=source.ref,
            target_ref=target.ref,
            operator_username="op",
        )

    source.refresh_from_db()
    address.refresh_from_db()
    assert source.is_active is True
    assert address.customer_id == source.pk


def test_nome_preenchido_nao_muda_por_merge_passivo(_pdv):
    customer = _customer("Ana", "Prado", "+5543999990011")

    resolve_or_create_customer(
        ref=customer.ref, name="Ana Corrigida", operator_username="op",
    )

    customer.refresh_from_db()
    assert customer.name == "Ana Prado"


def test_nome_muda_somente_com_correcao_explicita(_pdv):
    customer = _customer("Ana", "Prado", "+5543999990011")

    resolve_or_create_customer(
        ref=customer.ref,
        name="Ana Corrigida",
        name_correction=True,
        operator_username="op",
    )

    customer.refresh_from_db()
    assert customer.name == "Ana Corrigida"


def test_correcao_para_nome_simples_remove_sobrenome_antigo(_pdv):
    customer = _customer("Ana", "Prado", "+5543999990011")

    resolve_or_create_customer(
        ref=customer.ref, name="Aninha", name_correction=True, operator_username="op",
    )

    customer.refresh_from_db()
    assert customer.first_name == "Aninha"
    assert customer.last_name == ""


# ── CPF repetido: o Core não trava, o balcão mostra os dois ──────────────────


def test_dois_cadastros_com_o_mesmo_cpf_viram_escolha_do_operador(_pdv):
    """``Customer.document`` não é único de propósito (a unificação junta depois).

    Com dois cadastros ativos no mesmo CPF, a busca do PDV quebrava num
    ``MultipleObjectsReturned``. Agora os dois aparecem no conflito, com o campo
    do documento, e nada é escrito em ninguém.
    """
    ana = _customer("Ana", "Prado", "+5543999990011", document="52998224725")
    outra = _customer("Ana", "P.", "+5543999990022", document="52998224725")

    try:
        resolve_or_create_customer(tax_id="529.982.247-25", operator_username="op")
    except Exception as exc:  # noqa: BLE001 - a recusa certa é o conflito, não um erro qualquer
        recusa = exc
    else:
        recusa = None

    assert isinstance(recusa, PosCustomerConflict), f"esperava o conflito com os dois cadastros, veio {recusa!r}"
    assert {row["ref"] for row in recusa.candidates} == {ana.ref, outra.ref}
    assert all("document" in row["matched_by"] for row in recusa.candidates)
    assert recusa.field == "customer_tax_id"
    assert Customer.objects.count() == 2


def test_cpf_repetido_com_identificador_ainda_nomeia_o_campo_do_cpf(_pdv):
    """Um dos cadastros também guarda o CPF como identificador (o PDV cria ao salvar).

    O mesmo valor chega por ``document`` e por ``cpf``: continua sendo um campo
    só, o do CPF, e não a frase genérica de "cadastros diferentes".
    """
    from shopman.guestman.contrib.identifiers.models import CustomerIdentifier

    ana = _customer("Ana", "Prado", "+5543999990011", document="52998224725")
    outra = _customer("Ana", "P.", "+5543999990022", document="52998224725")
    CustomerIdentifier.objects.create(customer=ana, identifier_type="cpf", identifier_value="52998224725")

    try:
        resolve_or_create_customer(tax_id="52998224725", operator_username="op")
    except Exception as exc:  # noqa: BLE001 - a recusa certa é o conflito, não um erro qualquer
        recusa = exc
    else:
        recusa = None

    assert isinstance(recusa, PosCustomerConflict), f"esperava o conflito com os dois cadastros, veio {recusa!r}"
    assert {row["ref"] for row in recusa.candidates} == {ana.ref, outra.ref}
    assert recusa.field == "customer_tax_id"
    assert "CPF/CNPJ" in str(recusa)
