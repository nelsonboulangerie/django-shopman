"""O fundo corrigido é fundo, e não entrada nem saída de caixa, em TODO leitor do livro (DEV-2026-1982)."""

from __future__ import annotations

import ast
from datetime import timedelta
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from shopman.cashman import services as cash

from shopman.backstage.api.operations import _cash_shift_result
from shopman.backstage.projections.bi_cash import build_bi_cash
from shopman.backstage.projections.cash_receipt import build_receipt_verification
from shopman.backstage.projections.cash_session import _shift_reading
from shopman.backstage.projections.closing import _shift_causes
from shopman.backstage.services import cash_paper, pos, receipt_verify
from shopman.backstage.services.closing import _cash_shift_summary

RAIZ = Path(__file__).resolve().parents[2]
TIPOS = {"CASH_IN", "CASH_OUT", "FLOAT_IN", "cash_in", "cash_out", "float_in", "MOVEMENT_KIND_BY_API", "MOVEMENT_API_BY_KIND"}
#: Não leem o tipo da linha: a tradução do balcão, quem GRAVA o movimento, e o papel da linha que `_movement_entry` já conferiu.
FORA = {("backstage/services/pos.py", nome) for nome in ("", "register_cash_movement", "cash_movement_receipt_payload")}


@pytest.mark.django_db
@pytest.mark.parametrize("fundo_certo_q", [15000, 200000])
def test_cada_leitor_ve_o_fundo_certo_e_so_o_movimento_de_verdade(fundo_certo_q):
    fran, ger = (get_user_model().objects.create_user(nome, password="x", is_staff=True) for nome in ("fran", "ger"))
    turno = pos.open_cash_shift(operator=fran, opening_amount_raw="1500")
    delta_q = fundo_certo_q - 150000
    linha = cash.record(
        "cash_in" if delta_q > 0 else "cash_out", shift=turno, operator=fran, approved_by=ger, amount_q=delta_q,
        parent=turno.entries.get(), reason="Digitei errado",
        payload={"event": "float_correction", "previous_q": 150000, "corrected_q": fundo_certo_q})
    for _ in range(4):  # movimento de verdade continua contando; o quinto acusaria a gaveta sem bloqueio
        cash.record("cash_in", shift=turno, operator=fran, amount_q=100)

    def comprovante():
        try:
            return pos.cash_movement_receipt_payload(operator=fran, entry_id=linha.pk, terminal_ref=turno.terminal.ref)["title"]
        except pos.POSError:
            return "recusado"

    hoje = timezone.localdate()
    leitura, bi = _shift_reading(turno), build_bi_cash(date_from=hoje, date_to=hoje)
    lido = {
        "relatório": (leitura.opening_amount_q, leitura.movements_in_q, leitura.movements_out_q),
        "resposta do caixa": _cash_shift_result(turno)["opening_amount_q"],
        "fundo gravado": pos.recorded_float_q(turno),
        "B.I., dia": (bi.days[0].suprimento_q, bi.days[0].sangria_q),
        "B.I., gaveta": "drawer_never_blocked" in [a.code for a in bi.drawer_anomalies],
        "aviso do papel": cash_paper.sweep_unanswered(now=timezone.now() + timedelta(hours=1)),
        "comprovante": comprovante(),
        "conferência do papel": build_receipt_verification(receipt_verify.code_for(linha.pk)).valid,
        "causas": [c.label for c in _shift_causes(turno, list(cash.timeline(turno)), audita=True)],
    }
    cash.close_shift(turno, counted_q=fundo_certo_q + 400, actor=fran)
    lido["fechamento"] = _cash_shift_summary(hoje)["closed_shifts"][0]["opening_amount_q"]

    assert lido == {
        "relatório": (fundo_certo_q, 400, 0), "resposta do caixa": fundo_certo_q, "fundo gravado": fundo_certo_q,
        "B.I., dia": (400, 0), "B.I., gaveta": False, "aviso do papel": 4, "comprovante": "recusado",
        "conferência do papel": False, "causas": ["Fundo de troco corrigido"], "fechamento": fundo_certo_q}


def test_leitor_novo_pergunta_a_cash_float_e_nao_ao_tipo():
    soltos = set()
    for arquivo in sorted(p for p in RAIZ.rglob("*.py") if not {"tests", "migrations"} & set(p.parts) and p.name != "cash_float.py"):
        if not any(tipo in (fonte := arquivo.read_text()) for tipo in TIPOS):
            continue
        for no in ast.parse(fonte).body:
            nomes = {getattr(n, "attr", None) or getattr(n, "id", None) or getattr(n, "value", None)
                     for n in ast.walk(no) if isinstance(n, ast.Attribute | ast.Name | ast.Constant)}
            onde = (str(arquivo.relative_to(RAIZ)), getattr(no, "name", ""))
            if TIPOS & nomes and not {"is_movement", "float_q"} & nomes and onde not in FORA:
                soltos.add(onde)
    assert soltos == set()
