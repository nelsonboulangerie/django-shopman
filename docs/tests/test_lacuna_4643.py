"""Aceite da lacuna #4643: o aceite da ficha DEV-2026-279 cobre os três leitores da nota.

A auditoria do PR #4588 mediu três buracos no aceite da Tarefa 3: o pedido devolvido com documento e sem
espelho não estava no caso da nota de estorno; a chave torta da migração só aparecia no contrato, não no
aceite; e nenhum caso conferia o valor do payload do PrintJob. No main de antes este teste falha por
assertion, porque o parágrafo de testes da ficha só cita a chave vazia e o cancelamento do pedido
desfeito. No PR ele passa, com os três casos escritos e os testes que os exercem no arquivo da ficha.
"""

from __future__ import annotations

import json
from pathlib import Path

FICHA = Path(__file__).resolve().parents[2] / "docs/frentes/DEV-2026-279.md"


def _texto() -> str:
    return FICHA.read_text(encoding="utf-8")


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _testes_da_tarefa_3(texto: str) -> str:
    inicio = texto.index("- Testes: os listados no `pode_tocar`")
    fim = texto.index("### Tarefa 4", inicio)
    return texto[inicio:fim]


def test_o_pedido_devolvido_entra_no_aceite_da_nota_de_estorno():
    testes = _testes_da_tarefa_3(_texto())

    assert "devolvido" in testes
    assert "`returned`" in testes
    assert "fiscal.open_return_note" in testes


def test_a_chave_torta_entra_no_aceite_da_migracao():
    testes = _testes_da_tarefa_3(_texto())

    assert "torta" in testes
    assert "`NFe123`" in testes


def test_o_payload_do_printjob_confere_o_valor_da_chave():
    testes = _testes_da_tarefa_3(_texto())

    assert 'job.document["nfce_access_key"]' in testes


def test_a_prova_do_printjob_le_a_chave_do_documento():
    provas = _cabecalho(_texto())["provas"]
    printjob = next((prova for prova in provas if "fiscal.note(order)" in prova["comando"]), None)

    assert printjob is not None, "a prova do PrintJob não lê fiscal.note(order)"
    assert 'getattr(note, "number", "")' in printjob["comando"]
