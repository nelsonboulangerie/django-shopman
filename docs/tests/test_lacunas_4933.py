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
import os
import shlex
import subprocess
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


def _prova_7() -> str:
    provas = _cabecalho(FICHA_AUDITADA).get("provas") or []
    assert len(provas) >= 7, "a ficha auditada perdeu a prova 7"
    assert provas[6].get("saida") == 0
    return provas[6]["comando"]


def _conferir_prova_7(comando: str) -> None:
    """A prova 7 só vale se remove a isenção, grava o teste sem ela e então roda o pytest."""
    tokens = shlex.split(comando, posix=True)
    linha = '"stockman.Hold.expires_at",'
    assert linha in tokens
    remove = next(
        (i for i in range(len(tokens) - 2) if tokens[i:i + 2] == ["grep", "-vF"] and tokens[i + 2] == linha),
        None,
    )
    assert remove is not None, "a prova 7 não remove a linha da isenção com grep -vF"
    trecho = tokens[remove + 3:remove + 8]
    assert "$F" in trecho, "a prova 7 não lê o teste"
    sem = next((t for t in trecho if t.endswith("seed_sem_futuro.sem")), None)
    assert sem, "a prova 7 não grava a cópia sem a isenção"
    devolve = next(
        (i for i in range(remove + 3, len(tokens) - 3) if tokens[i:i + 4] == ["cat", sem, ">", "$F"]),
        None,
    )
    assert devolve is not None, "a prova 7 não devolve a cópia sem a isenção ao teste"
    pytest_i = next(
        (i for i in range(devolve, len(tokens) - 1) if tokens[i:i + 2] == ["-m", "pytest"]),
        None,
    )
    assert pytest_i is not None, "a prova 7 não roda o pytest depois de remover a isenção"
    assert "trap" in tokens, "a prova 7 não restaura o teste"
    assert "AssertionError: o seed gravou fatos depois do agora:" in comando
    assert "stockman.Hold.expires_at:" in comando


def test_a_prova_7_remove_a_isencao_e_cobra_o_rotulo_do_campo():
    """A prova 7 continua sendo a que remove a isenção e cobra o rótulo da varredura."""
    _conferir_prova_7(_prova_7())


def test_a_prova_7_remove_a_isencao_de_verdade(tmp_path):
    """Executa a remoção da prova 7 num arquivo temporário, com o pytest trocado por um falso."""
    alvo = tmp_path / "seed_sem_futuro.py"
    alvo.write_text('FUTURO = {\n    "stockman.Hold.expires_at",\n}\n', encoding="utf-8")
    marca = tmp_path / "sem_isencao"
    falso = tmp_path / "pytest_falso.sh"
    falso.write_text(
        "#!/bin/sh\n"
        'F="$1"\n'
        "if grep -qF '\"stockman.Hold.expires_at\",' \"$F\"; then\n"
        '  echo "a isenção ainda está no arquivo"\n'
        "  exit 0\n"
        "fi\n"
        f'touch "{marca}"\n'
        'echo "AssertionError: o seed gravou fatos depois do agora:"\n'
        'echo "stockman.Hold.expires_at: 1 (ex.: 1)"\n'
        "exit 1\n",
        encoding="utf-8",
    )
    falso.chmod(0o755)
    comando = _prova_7()
    assert "F=shopman/backstage/tests/test_seed_sem_futuro.py" in comando
    assert '"$PY" -m pytest' in comando
    comando = comando.replace("F=shopman/backstage/tests/test_seed_sem_futuro.py", f"F={alvo}", 1)
    comando = comando.replace('"$PY" -m pytest', str(falso), 1)
    proc = subprocess.run(
        ["bash", "-c", comando],
        cwd=tmp_path,
        env={**os.environ, "TMPDIR": str(tmp_path)},
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert marca.exists(), "o pytest falso viu a isenção ainda no arquivo"


def test_o_aceite_recusa_uma_prova_que_so_menciona_os_passos():
    """O aceite não pode aceitar uma prova que só imprime os passos e roda o teste normal."""
    comando = (
        "printf 'grep -vF > \"$F\" trap test_seed_sem_futuro.py "
        "AssertionError: o seed gravou fatos depois do agora: "
        "stockman.Hold.expires_at:' >/dev/null && "
        "grep -qF '\"stockman.Hold.expires_at\",' \"$F\" && "
        "python -m pytest \"$F\""
    )
    with pytest.raises(AssertionError):
        _conferir_prova_7(comando)


def test_o_teste_do_seed_ainda_cobre_as_duas_pontas():
    """A correção não pode apagar a varredura ampla nem a isenção que ela documenta."""
    texto = TESTE_DO_SEED.read_text(encoding="utf-8")
    assert '"stockman.Hold.expires_at",' in texto
    assert "for model in apps.get_models():" in texto
    assert "expires_at__lte=now" in texto
