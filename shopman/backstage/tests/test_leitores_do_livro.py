"""O fundo corrigido é fundo, e não entrada nem saída de caixa, em TODO leitor do livro (DEV-2026-1982).

A prova são os turnos gêmeos: um abriu com o fundo certo, o outro com o errado e corrigido, e todo leitor responde
o MESMO aos dois. A lista de arquivos do fim é só um aviso para quem escrever leitor novo."""

from __future__ import annotations

import re
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.db import transaction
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
#: Quem já cita os tipos de movimento, conferido um a um em 28/12/2026.
CITAM = {f"backstage/{nome}.py" for nome in (
    "projections/bi_cash", "projections/cash_receipt", "projections/cash_session", "projections/closing", "projections/pos",
    "services/cash_float", "services/cash_paper", "services/financial_reconciliation", "services/pos",
    "services/receipt_escpos", "services/receipt_verify")}


def _sem_ids(valor):
    if isinstance(valor, dict):
        return {k: _sem_ids(v) for k, v in valor.items() if k not in ("id", "shift_id", "entry_id")}
    return [_sem_ids(v) for v in valor] if isinstance(valor, list | tuple) else valor


def _turno_lido(fran, ger, *, abriu_q, certo_q, frase="", **motivo):
    """Um turno com movimento de verdade, lido por todos, e desfeito no fim para o gêmeo achar o banco igual."""
    with patch.object(timezone, "now", return_value=datetime(2026, 12, 28, 15, tzinfo=UTC)) as relogio, transaction.atomic():
        turno = pos.open_cash_shift(operator=fran, opening_amount_raw=str(abriu_q // 100))
        if delta_q := certo_q - abriu_q:
            cash.record(
                "cash_in" if delta_q > 0 else "cash_out", shift=turno, operator=fran, approved_by=ger,
                amount_q=delta_q, parent=turno.entries.get(), reason=frase,
                payload={"event": "float_correction", "previous_q": abriu_q, "corrected_q": certo_q, **motivo})
        for _ in range(3):  # com a saída são quatro: o quinto acusaria no B.I. a gaveta que nunca bloqueou
            cash.record("cash_in", shift=turno, operator=fran, amount_q=100)
        cash.record("cash_out", shift=turno, operator=fran, approved_by=ger, amount_q=-200, reason="Cofre")
        relogio.return_value += timedelta(hours=1)

        def comprovante(linha):
            try:
                return bool(pos.cash_movement_receipt_payload(operator=fran, entry_id=linha.pk, terminal_ref=turno.terminal.ref))
            except pos.POSError:
                return False
        hoje, linhas = timezone.localdate(), list(cash.timeline(turno))
        causas = [asdict(causa) for causa in _shift_causes(turno, linhas, audita=True)]
        lido = {
            "leitura X": asdict(_shift_reading(turno)),
            "resposta do caixa": _cash_shift_result(turno),
            "causas": [c for c in causas if c["kind"] != "float_corrected"],
            "aviso dos 5 minutos": cash_paper.sweep_unanswered(now=timezone.now()),
            "comprovante": sum(comprovante(linha) for linha in linhas),
            "conferência do papel": sum(build_receipt_verification(receipt_verify.code_for(linha.pk)).valid for linha in linhas),
        }
        cash.close_shift(turno, counted_q=certo_q + 50, actor=fran)
        lido |= {
            "leitura Z": asdict(_shift_reading(turno)),
            "Fechamento do dia": _cash_shift_summary(hoje),
            "B.I., dia e gaveta": asdict(build_bi_cash(date_from=hoje, date_to=hoje)),
            "contagem da gaveta": (cash.expected_before_count(turno), cash.counted(turno), cash.difference(turno)),
        }
        transaction.set_rollback(True)
    return _sem_ids(lido), [f"{c['label']}: {c['detail']}" for c in causas if c["kind"] == "float_corrected"]


@pytest.mark.django_db
@pytest.mark.parametrize(("certo_q", "valores", "frase", "motivo"), [
    (15000, "de R$ 1.500,00 para R$ 150,00", "Correção do fundo: tudo.", {"reason": "Corrigi de R$ 1.500,00 para R$ 150,00. Somei a reserva."}),
    (200000, "de R$ 1.500,00 para R$ 2.000,00", "Digitei errado", {})])  # sem o motivo no registro, vale a frase como está
def test_turnos_gemeos_todo_leitor_responde_o_mesmo(certo_q, valores, frase, motivo):
    fran, ger = (get_user_model().objects.create_user(nome, password="x", is_staff=True) for nome in ("fran", "ger"))

    certo, sem_aviso = _turno_lido(fran, ger, abriu_q=certo_q, certo_q=certo_q)
    corrigido, aviso = _turno_lido(fran, ger, abriu_q=150000, certo_q=certo_q, frase=frase, **motivo)

    assert [leitor for leitor in certo if corrigido[leitor] != certo[leitor]] == []
    # A única diferença é a que o dono pediu, com o motivo do operador inteiro, como ele escreveu.
    assert (sem_aviso, aviso) == ([], [f"Fundo de troco corrigido: {valores}. {motivo.get('reason', frase)} (às 12h, por fran, com a assinatura de ger)."])
    # E o movimento de verdade foi lido: gêmeos iguais por estarem vazios não provariam nada.
    assert [certo["leitura X"][campo] for campo in ("movements_in_q", "movements_out_q")] == [300, 200]
    assert [certo[leitor] for leitor in ("aviso dos 5 minutos", "comprovante", "conferência do papel")] == [4, 4, 4]
    assert certo["contagem da gaveta"] == [certo_q + 100, certo_q + 50, -50]


def test_leitor_novo_pergunta_a_cash_float_e_nao_ao_tipo():
    """Limite: só vê ARQUIVO novo. Método novo num arquivo já listado passa; quem o pega são os gêmeos, se lido ali."""
    citam = {
        str(arquivo.relative_to(RAIZ)) for arquivo in RAIZ.rglob("*.py") if not {"tests", "migrations"} & set(arquivo.relative_to(RAIZ).parts)
        and re.search(r"\bcash_(in|out)\b", arquivo.read_text(), re.IGNORECASE)
    }
    assert citam <= CITAM, f"use `is_movement`, de services/cash_float.py, e acrescente à lista: {sorted(citam - CITAM)}"
