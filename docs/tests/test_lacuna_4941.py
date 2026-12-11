"""Aceite da lacuna #4941: o "não sou eu" com `released: false` ganha teste de servidor.

A ficha DEV-2026-287 promete que a sessão termina nos dois casos do `POST /api/v1/account/not-me/`, mas o
único teste de servidor forçava `released: true`. O caso em que o número da sessão já não está ligado à
conta ficou sem prova no servidor. Este aceite lê o teste novo e falha no main de antes por
`AssertionError`; no PR, o teste existe e usa o serviço real. Não toca banco, rede nem browser.
"""

from __future__ import annotations

import json
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
SERVIDOR = RAIZ / "shopman/storefront/tests/security/test_number_changes_owner.py"
FICHA = RAIZ / "docs/frentes/DEV-2026-1043.md"
ACEITE = "docs/tests/test_lacuna_4941.py"
NOME = "test_nao_sou_eu_sem_numero_ligado_encerra_a_sessao"


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _corpo() -> str:
    texto = _texto(SERVIDOR)
    assert f"def {NOME}(" in texto, "o caso de released false não tem teste de servidor"
    return texto.split(f"def {NOME}(")[1].split("\ndef ")[0]


def test_o_caso_released_false_usa_o_servico_real():
    corpo = _corpo()
    assert "monkeypatch" not in corpo, "o teste troca o serviço real por um dublê"
    assert "ContactPoint.objects.filter(customer=sem_contato, value_normalized=NUMERO).update(customer=outro)" in corpo, (
        "o teste não põe o número em outro cadastro"
    )
    assert 'response.json()["released"] is False' in corpo, "o teste não afirma released false"
    assert 'client.get("/api/v1/account/addresses/").status_code == 401' in corpo, (
        "o teste não afirma a sessão encerrada"
    )
    assert "assert sem_contato.phone == NUMERO" in corpo, "o teste não afirma que o número ficou no cadastro"
    assert "ContactPoint.objects.filter(customer=outro, value_normalized=NUMERO).exists()" in corpo, (
        "o teste não afirma que o ContactPoint ficou com o outro cadastro"
    )


def test_a_frente_e_o_aceite_estao_registrados():
    texto = _texto(FICHA)
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    cabecalho = json.loads("\n".join(linhas[inicio + 1:fim]))
    assert cabecalho["id"] == "DEV-2026-1043"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["aceite"] == [ACEITE]
    assert len(cabecalho["tarefas"]) == 1
    tarefa = cabecalho["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    assert ACEITE in tarefa["pode_tocar"]
    assert "#4941" in texto
