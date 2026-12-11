"""Ao cliente, item que não se vende agora diz SEMPRE "não está disponível agora".

Regra do dono, 02/12/2026, repetida porque se perdeu: na Concierge, na loja e no
iFood, o motivo (esgotado, pausado pela casa, fora do canal, fora da fornada) nunca
chega ao cliente. O operador continua vendo o motivo; a casa só não o conta. A
exceção que fica é a promessa com hora ("Disponível a partir das 15h"), que diz
QUANDO, não POR QUÊ. A Concierge tem trava própria
(``test_concierge_nao_disponivel_agora``); esta é a da loja e do iFood.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import tablib
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.forms import modelform_factory

from shopman.shop.admin.omotenashi import OmotenashiCopyForm
from shopman.shop.backup.resources import OmotenashiCopyResource
from shopman.shop.models import OmotenashiCopy
from shopman.shop.omotenashi import resolve_copy
from shopman.shop.omotenashi.copy import default_for
from shopman.shop.omotenashi.unavailable import PHRASE, REASONS, UNAVAILABLE_COPY_FIELDS
from shopman.shop.services.cancel_reasons import OPERATOR_CANCEL_REASONS, cancel_reason
from shopman.storefront.api.availability import _badge_for
from shopman.storefront.api.surface import _skipped_reorder_items, _stock_reason


def _says_only_the_phrase(text: str) -> None:
    assert PHRASE.search(text), text
    assert not REASONS.search(text), text


def test_selo_da_disponibilidade_diz_a_frase_do_dono():
    assert _badge_for({"ok": False}) == ("Não disponível agora", "badge-unavailable")


@pytest.mark.django_db
@pytest.mark.parametrize("key,field", UNAVAILABLE_COPY_FIELDS.items())
def test_frases_do_registro_nao_dizem_o_motivo(key, field):
    text = getattr(resolve_copy(key, moment="*", audience="*"), field)
    _says_only_the_phrase(text)


def test_recusa_da_sacola_sem_saldo_nao_diz_o_motivo():
    _says_only_the_phrase(_stock_reason(SimpleNamespace(is_planned=False, available_qty=0)))


def test_recompra_que_deixou_item_de_fora_nao_diz_o_motivo():
    (item,) = _skipped_reorder_items(["Croissant"])
    _says_only_the_phrase(item["reason"])


def test_cancelamento_por_falta_nao_conta_que_acabou():
    """O texto ao cliente sai na loja, no WhatsApp e no ``reason`` que vai ao iFood."""
    reason = cancel_reason("out_of_stock")
    assert reason is not None
    _says_only_the_phrase(reason.customer_text)
    # O operador continua vendo o motivo: o rótulo dele é outra coisa.
    assert reason.label == "Acabou um item"


def test_nenhum_texto_de_cancelamento_ao_cliente_diz_que_algo_acabou():
    for reason in OPERATOR_CANCEL_REASONS:
        assert not REASONS.search(reason.customer_text), (reason.key, reason.customer_text)


# ── O texto editado no Admin (#4217) ───────────────────────────────────
#
# A linha ativa do banco vence o padrão do código e a Loja a mostra inteira. O
# ``clean()`` da ``OmotenashiCopy`` é o que o Admin roda ao salvar, ao ativar pela
# lista e ao importar o cofre: é ali que o motivo para.

UNAVAILABLE_SAYS_REASON = "unavailable_says_reason"


def _row(key: str, *, title: str = "", message: str = "", active: bool = True) -> OmotenashiCopy:
    return OmotenashiCopy(key=key, moment="*", audience="*", title=title, message=message, active=active)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "key,title,message",
    [
        ("AVAILABILITY_UNAVAILABLE", "Esgotado", ""),
        ("KINTSUGI_SHORTAGE_GENERIC", "Esgotado", ""),
        ("CART_CHECKOUT_BLOCK_UNAVAILABLE", "", "Esgotado"),
        ("KINTSUGI_SHORTAGE_GENERIC", "Não está disponível agora.", "Acabou o croissant."),
        ("KINTSUGI_SHORTAGE_GENERIC", "Ficou indisponível.", ""),
        ("AVAILABILITY_UNAVAILABLE", "Sem estoque", ""),
        # O motivo no campo que a Loja não mostra também para: a linha é uma só.
        ("AVAILABILITY_UNAVAILABLE", "", "Esgotado"),
        ("CART_CHECKOUT_BLOCK_UNAVAILABLE", "Esgotado", ""),
    ],
)
def test_texto_do_admin_que_diz_o_motivo_nao_passa(key, title, message):
    with pytest.raises(ValidationError) as excinfo:
        _row(key, title=title, message=message).clean()
    assert excinfo.value.code == UNAVAILABLE_SAYS_REASON


@pytest.mark.django_db
@pytest.mark.parametrize("key", ["AVAILABILITY_UNAVAILABLE", "KINTSUGI_SHORTAGE_GENERIC", "CART_CHECKOUT_BLOCK_UNAVAILABLE"])
def test_texto_do_admin_com_a_frase_passa(key):
    default = default_for(key)
    _row(key, title=default.title, message=default.message).clean()
    # Desativar é a saída: a linha desativada não chega à Loja.
    _row(key, title="Esgotado", message="Esgotado", active=False).clean()


@pytest.mark.django_db
def test_campo_mostrado_vazio_cai_no_texto_do_codigo_e_passa():
    _row("AVAILABILITY_UNAVAILABLE", title="", message="Volte mais tarde.").clean()


# ── A #4237: o título do selo e da folha é a frase do dono inteira ─────
#
# A lista de motivos é a do dono e não enumera todo motivo possível. Fechar o
# motivo livre pede que o título inteiro seja a frase, sem nada além; maiúscula e
# pontuação variam. A mensagem da sacola é uma frase inteira e segue pela lista.


@pytest.mark.django_db
@pytest.mark.parametrize("key", ["AVAILABILITY_UNAVAILABLE", "KINTSUGI_SHORTAGE_GENERIC"])
def test_titulo_com_motivo_fora_da_lista_nao_passa(key):
    erro = None
    try:
        _row(key, title="Não disponível agora porque o forno quebrou.").clean()
    except ValidationError as exc:
        erro = exc
    assert erro is not None, f"{key} aceitou o motivo livre no título"
    assert erro.code == UNAVAILABLE_SAYS_REASON


@pytest.mark.django_db
@pytest.mark.parametrize(
    "title",
    [
        "Não disponível agora",
        "NÃO DISPONÍVEL AGORA!",
        "não está disponível agora.",
        "Não estão disponíveis agora?",
    ],
)
def test_titulo_com_a_frase_do_dono_inteira_passa(title):
    _row("AVAILABILITY_UNAVAILABLE", title=title).clean()


@pytest.mark.django_db
def test_titulo_com_a_frase_e_mais_texto_nao_passa():
    erro = None
    try:
        _row("KINTSUGI_SHORTAGE_GENERIC", title="Não disponível agora. Fale com a gente.").clean()
    except ValidationError as exc:
        erro = exc
    assert erro is not None, "o título aceitou texto além da frase"
    assert erro.code == UNAVAILABLE_SAYS_REASON


@pytest.mark.django_db
@pytest.mark.parametrize("title", ["Não estão disponível agora", "Não está disponíveis agora"])
def test_titulo_com_concordancia_invalida_nao_passa(title):
    erro = None
    try:
        _row("AVAILABILITY_UNAVAILABLE", title=title).clean()
    except ValidationError as exc:
        erro = exc
    assert erro is not None, f"o título aceitou concordância inválida: {title}"
    assert erro.code == UNAVAILABLE_SAYS_REASON


@pytest.mark.django_db
def test_mensagem_da_sacola_com_motivo_fora_da_lista_segue_pela_lista():
    """A #4237 trava os dois títulos; a mensagem da sacola é uma frase inteira e segue pela lista."""
    _row("CART_CHECKOUT_BLOCK_UNAVAILABLE", message="Não disponível agora porque o forno quebrou.").clean()


@pytest.mark.django_db
def test_chave_fora_da_regra_nao_muda():
    _row("CART_EMPTY", title="", message="Sacola vazia.").clean()


def _codes(form) -> list[str]:
    return [error.code for error in form.errors.as_data().get(NON_FIELD_ERRORS, [])]


@pytest.mark.django_db
def test_formulario_do_admin_recusa_o_motivo():
    data = {"key": "AVAILABILITY_UNAVAILABLE", "moment": "*", "audience": "*", "message": "", "active": "on"}
    form = OmotenashiCopyForm(data={**data, "title": "Esgotado"})
    assert not form.is_valid()
    assert UNAVAILABLE_SAYS_REASON in _codes(form)
    assert OmotenashiCopyForm(data={**data, "title": "Não disponível agora"}).is_valid()


@pytest.mark.django_db
def test_ativar_pela_lista_recusa_o_motivo():
    row = OmotenashiCopy.objects.create(key="AVAILABILITY_UNAVAILABLE", title="Esgotado", active=False)
    form = modelform_factory(OmotenashiCopy, fields=("active",))(data={"active": "on"}, instance=row)
    assert not form.is_valid()
    assert UNAVAILABLE_SAYS_REASON in _codes(form)


def _import_from_vault(title: str):
    dataset = tablib.Dataset(headers=["key", "moment", "audience", "title", "message", "active"])
    dataset.append(["AVAILABILITY_UNAVAILABLE", "*", "*", title, "", "1"])
    return OmotenashiCopyResource().import_data(dataset, dry_run=True)


@pytest.mark.django_db
def test_importar_do_cofre_recusa_o_motivo():
    assert _import_from_vault("Esgotado").has_validation_errors()
    assert not _import_from_vault("Não disponível agora").has_validation_errors()


# ── A #4229: a copy CONCIERGE_* editada no Admin ───────────────────────
#
# A Conversa já tem a lista das frases que dizem ao cliente que o item da casa
# não se vende agora (``test_concierge_nao_disponivel_agora``). A regra do dono
# vale para a copy editada no Admin como vale para a Loja: a linha ativa dessas
# chaves com o motivo não passa.

CONCIERGE_UNAVAILABLE_KEYS = (
    "CONCIERGE_ENGINE_ITEM_UNAVAILABLE",
    "CONCIERGE_ENGINE_ITEM_NOT_FOR_SALE",
    "CONCIERGE_NOT_FOR_SALE",
    "CONCIERGE_ASKED_UNAVAILABLE",
    "CONCIERGE_CART_UNAVAILABLE",
)


def _clean_error(row):
    """O erro do clean(), ou None. Assert simples para o vermelho ser AssertionError (#4229)."""
    try:
        row.clean()
    except ValidationError as exc:
        return exc
    return None


@pytest.mark.django_db
@pytest.mark.parametrize("key", CONCIERGE_UNAVAILABLE_KEYS)
def test_copy_da_concierge_com_motivo_nao_passa_no_admin(key):
    erro = _clean_error(_row(key, message="Esgotado"))
    assert erro is not None, f"{key} aceitou o motivo no Admin"
    assert erro.code == UNAVAILABLE_SAYS_REASON


@pytest.mark.django_db
@pytest.mark.parametrize("key", CONCIERGE_UNAVAILABLE_KEYS)
def test_copy_da_concierge_com_a_frase_do_dono_passa(key):
    default = default_for(key)
    _row(key, message=default.message).clean()
    # Desativar é a saída: a linha desativada não chega à Conversa.
    _row(key, message="Esgotado", active=False).clean()


@pytest.mark.django_db
@pytest.mark.parametrize("key", CONCIERGE_UNAVAILABLE_KEYS)
def test_copy_da_concierge_com_motivo_fora_da_lista_nao_passa(key):
    """O nome do item mais a frase é o texto inteiro: "fora do canal" também não passa."""
    default = default_for(key)
    erro = _clean_error(_row(key, message=f"{default.message.rstrip('.')} porque está fora do canal."))
    assert erro is not None, f"{key} aceitou o motivo fora da lista"
    assert erro.code == UNAVAILABLE_SAYS_REASON


@pytest.mark.django_db
def test_copy_da_concierge_com_a_frase_e_mais_texto_nao_passa():
    erro = _clean_error(_row("CONCIERGE_CART_UNAVAILABLE", message="{item}: não está disponível agora. Fale com a gente."))
    assert erro is not None, "a copy da Conversa aceitou texto além da frase"
    assert erro.code == UNAVAILABLE_SAYS_REASON


@pytest.mark.django_db
def test_copy_da_concierge_sem_o_nome_do_item_nao_passa():
    erro = _clean_error(_row("CONCIERGE_CART_UNAVAILABLE", message="não está disponível agora."))
    assert erro is not None, "a copy da Conversa aceitou a frase sem o nome do item"
    assert erro.code == UNAVAILABLE_SAYS_REASON


@pytest.mark.django_db
def test_formulario_do_admin_recusa_o_motivo_na_copy_da_concierge():
    data = {"key": "CONCIERGE_CART_UNAVAILABLE", "moment": "*", "audience": "*", "title": "", "active": "on"}
    form = OmotenashiCopyForm(data={**data, "message": "Esgotado"})
    assert not form.is_valid()
    assert UNAVAILABLE_SAYS_REASON in _codes(form)
    assert OmotenashiCopyForm(data={**data, "message": "{item}: não está disponível agora."}).is_valid()
