"""Aceite do reparo da lacuna da auditoria #4386 na ficha fechada DEV-2026-248.

A auditoria do PR #4367, na árvore e3f06d26d83f, mediu uma lacuna na ficha que descreveu a escolha local dos
testes de scripts: o contrato manda seguir a cadeia de auxiliares do conftest "até o fim da cadeia", mas uma
cadeia cíclica não tem fim, e o aceite prometido só cobria ajuda -> outra, sem ciclo. O `scripts/local_ci.py` já
termina o ciclo e leva os dois módulos, mas nenhum teste travava isso.

A ficha fechada não é reescrita (#4991): a decisão mora na ficha do reparo e neste aceite, que roda o teste vivo
e confere as linhas que produzem o comportamento.

Este arquivo falha por `AssertionError` no `main` de antes (a ficha do reparo e o teste novo não existem) e passa
neste PR. Lê `docs/` e `scripts/`; não toca rede, banco nem browser.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1104.md"
FICHA_AUDITADA = RAIZ / "docs/frentes/DEV-2026-248.md"
LEDGER = RAIZ / "docs/coordination/commitments/DEV-2026-1104.json"
LOCAL_CI = RAIZ / "scripts/local_ci.py"
TESTE = RAIZ / "scripts/tests/test_local_ci.py"
ACEITE = "docs/tests/test_lacunas_4386.py"

# O retrato histórico da ficha fechada: a linha 93 continua mandando seguir a cadeia "até o fim", sem decidir o
# ciclo. A ficha auditada não é reescrita (#4991); a decisão vive na ficha do reparo e neste aceite.
RETRATO_DA_ISSUE = "sed -n '93p' docs/frentes/DEV-2026-248.md | grep -qF 'até o fim da cadeia'"


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _plano(texto: str) -> str:
    return " ".join(texto.split())


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _json(caminho: Path) -> dict:
    return json.loads(_texto(caminho))


def _funcao(texto: str, nome: str) -> str:
    """O corpo da função `nome` até a próxima `def` de coluna zero."""
    inicio = texto.index(f"def {nome}(")
    fim = texto.find("\ndef ", inicio)
    return texto[inicio:fim if fim >= 0 else len(texto)]


def _rodar(comando: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", comando], cwd=RAIZ, capture_output=True, text=True, timeout=60)


def _prova_viva(*ids: str) -> None:
    """Roda os testes de `scripts/tests/test_local_ci.py` que travam a decisão da lacuna.

    A prova é a saída do próprio pytest: `failed`, `error`, `skipped`, `xfailed`, `xpassed` ou `deselected`
    reprovam, e tem de haver ao menos um `passed`. Nada de ler a suíte para adivinhar um marcador.
    """
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-p", "no:django", "-p", "no:cacheprovider", "-q",
             *(f"scripts/tests/test_local_ci.py::{i}" for i in ids)],
            cwd=RAIZ, capture_output=True, text=True, timeout=180,
        )
    except subprocess.TimeoutExpired as exc:
        raise AssertionError(f"a prova viva {ids} passou de 180s") from exc
    assert proc.returncode == 0, (ids, proc.stdout[-1500:], proc.stderr[-1500:])
    saida = proc.stdout + proc.stderr
    assert not re.search(r"\b\d+ (failed|error|errors|skipped|xfailed|xpassed|deselected)\b", saida), (
        f"a prova viva {ids} não rodou tudo verde: {saida[-800:]}"
    )
    assert re.search(r"\b\d+ passed\b", saida), f"a prova viva {ids} não rodou teste nenhum"


def test_lacuna_1_o_ciclo_de_auxiliares_termina_nos_dois_modulos():
    decisao = _plano(_texto(FICHA))
    assert "termina no primeiro nome já visitado" in decisao, (
        "a ficha do reparo não decide onde a cadeia cíclica termina"
    )
    assert "leva os dois módulos" in decisao, "a ficha do reparo não mantém os dois lados do ciclo"
    assert "#4991" in decisao, "a ficha do reparo não cita a regra de não reescrever a ficha fechada"
    assert _rodar(RETRATO_DA_ISSUE).returncode == 0, "a ficha auditada perdeu o 'até o fim da cadeia'"

    codigo = _funcao(_texto(LOCAL_CI), "_conftest_reach")
    assert "if isinstance(n, ast.Name) and n.id in helpers and n.id not in names:" in codigo, (
        "a escolha deixou de parar no auxiliar já visitado e pode entrar em laço"
    )
    assert "names.add(n.id)" in codigo, "o conjunto que fecha o ciclo saiu da escolha"

    teste = _texto(TESTE)
    assert "def test_choice_terminates_the_conftest_helper_cycle(tmp_path):" in teste, (
        "o teste-trava da cadeia cíclica não existe"
    )
    assert "_CONFTEST_CICLO = (" in teste, "o conftest do ciclo saiu do teste"
    assert 'scripts/tests/conftest.py": _CONFTEST_CICLO' in teste, (
        "o teste da cadeia cíclica deixou de usar o conftest do ciclo"
    )
    assert 'def outra():\\n    import m_outra\\n    return ajuda()' in teste, (
        "o cenário da issue perdeu a auxiliar outra chamando ajuda"
    )

    _prova_viva("test_choice_terminates_the_conftest_helper_cycle")


def test_lacuna_1_a_ficha_do_reparo_e_o_compromisso_entram_fechados():
    cabecalho = _cabecalho(_texto(FICHA))
    assert cabecalho["estado"] == "FECHADA", "a ficha do reparo não entra FECHADA no trilho rápido"
    assert cabecalho["trilho"] == "rapido", "a ficha do reparo não está no trilho rápido"
    assert cabecalho["aceite"] == [ACEITE], "o aceite do reparo não é este arquivo"

    ledger = _json(LEDGER)
    assert ledger["estado"] == "FEITO", "o compromisso do reparo não entra FEITO"
    assert ledger["prova"].startswith("PR #"), "o compromisso do reparo não cita o PR da prova"
