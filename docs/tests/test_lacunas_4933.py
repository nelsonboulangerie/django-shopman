"""Aceite do reparo da lacuna da auditoria #4933 na prova 7 da ficha DEV-2026-277.

A auditoria do PR #4930 mediu que a prova 7 remove a isenção de
``stockman.Hold.expires_at`` e cobra a falha pelo rótulo da varredura ampla, mas a
conferência de reserva vencida vem depois dessa varredura no
``test_seed_sem_futuro.py``. Se o seed criar ao mesmo tempo uma reserva futura válida e
uma já vencida, o teste aborta na primeira asserção e a prova passa sem nunca cobrar a
reserva vencida.

A correção mora no próprio teste do seed: a reserva vencida é conferida antes da
varredura ampla. Assim a prova 7 só vê o rótulo da varredura quando não há reserva
vencida, e uma reserva vencida reprova a prova. A ficha fechada DEV-2026-277 não é
reescrita (#4991): a decisão mora nesta ficha do reparo e neste aceite.

Este arquivo falha por ``AssertionError`` no main de antes (a conferência de reserva
vencida ainda está depois da varredura) e passa neste PR. Lê ``docs/`` e o código; não
toca rede, banco nem browser.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
TESTE_DO_SEED = RAIZ / "shopman/backstage/tests/test_seed_sem_futuro.py"
FICHA_AUDITADA = RAIZ / "docs/frentes/DEV-2026-277.md"
FUNCAO = "test_seed_de_madrugada_nao_deixa_nada_no_futuro_nem_fora_de_ordem"


def _cabecalho(caminho: Path) -> dict:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    linhas = caminho.read_text(encoding="utf-8").splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _funcao() -> ast.FunctionDef:
    assert TESTE_DO_SEED.is_file(), f"falta {TESTE_DO_SEED.relative_to(RAIZ)}"
    arvore = ast.parse(TESTE_DO_SEED.read_text(encoding="utf-8"))
    for no in arvore.body:
        if isinstance(no, ast.FunctionDef) and no.name == FUNCAO:
            return no
    raise AssertionError(f"a função {FUNCAO} não existe no teste do seed")


def _asserts_diretos(funcao: ast.FunctionDef) -> list[ast.Assert]:
    return [no for no in funcao.body if isinstance(no, ast.Assert)]


def _fonte(no: ast.AST, funcao: ast.FunctionDef) -> str:
    linhas = TESTE_DO_SEED.read_text(encoding="utf-8").splitlines()
    return "\n".join(linhas[no.lineno - 1:no.end_lineno])


def test_a_reserva_vencida_e_conferida_antes_da_varredura_ampla():
    """Uma reserva vencida falha na própria asserção, sem ficar mascarada por uma futura."""
    funcao = _funcao()
    asserts = _asserts_diretos(funcao)

    vencida = [no for no in asserts if "expires_at__lte" in _fonte(no, funcao)]
    assert vencida, "o teste do seed não confere reserva vencida"
    varredura = [no for no in asserts if "no_futuro" in _fonte(no, funcao)]
    assert varredura, "o teste do seed não tem a varredura ampla de fatos no futuro"

    assert vencida[0].lineno < varredura[0].lineno, (
        "a reserva vencida é conferida depois da varredura ampla: uma reserva futura "
        "válida aborta o teste antes e a prova 7 passa sem cobrar a vencida"
    )


def _conferir_prova_7(comando: str) -> None:
    """A prova 7 só vale se remove a isenção, grava o teste sem ela e então roda o pytest."""
    assert '"stockman.Hold.expires_at",' in comando
    assert "grep -vF" in comando, "a prova 7 não remove a linha da isenção"
    assert '> "$F"' in comando, "a prova 7 não grava o teste sem a linha da isenção"
    assert "-m pytest" in comando, "a prova 7 não roda o teste"
    assert comando.index("grep -vF") < comando.index("-m pytest"), (
        "a prova 7 roda o pytest antes de remover a isenção"
    )
    assert comando.index('> "$F"') < comando.index("-m pytest"), (
        "a prova 7 roda o pytest antes de gravar o teste sem a isenção"
    )
    assert "trap" in comando, "a prova 7 não restaura o teste"
    assert "test_seed_sem_futuro.py" in comando
    assert "AssertionError: o seed gravou fatos depois do agora:" in comando
    assert "stockman.Hold.expires_at:" in comando


def test_a_prova_7_remove_a_isencao_e_cobra_o_rotulo_do_campo():
    """A prova 7 continua sendo a que remove a isenção e cobra o rótulo da varredura."""
    provas = _cabecalho(FICHA_AUDITADA).get("provas") or []
    assert len(provas) >= 7, "a ficha auditada perdeu a prova 7"
    assert provas[6].get("saida") == 0
    _conferir_prova_7(provas[6]["comando"])


def test_o_aceite_recusa_uma_prova_que_nao_remove_a_isencao():
    """O aceite não pode aceitar uma prova que só confere a linha e roda o teste normal."""
    comando = (
        "grep -qF '\"stockman.Hold.expires_at\",' \"$F\" && "
        "python -m pytest \"$F\"; printf 'AssertionError: o seed gravou fatos depois do agora: "
        "stockman.Hold.expires_at:'"
    )
    with pytest.raises(AssertionError):
        _conferir_prova_7(comando)


def test_o_teste_do_seed_ainda_cobre_as_duas_pontas():
    """A correção não pode apagar a varredura ampla nem a isenção que ela documenta."""
    texto = TESTE_DO_SEED.read_text(encoding="utf-8")
    assert '"stockman.Hold.expires_at",' in texto
    assert "for model in apps.get_models():" in texto
    assert "expires_at__lte=now" in texto
