"""Controle negativo do aceite da auditoria #4816: o estado-base de 90fd4e3c3 é rejeitado.

Não é o aceite que a CI roda no vermelho-verde: é a prova de que as travas do aceite não passam
com a ficha, a tabela e o guarda do main de antes. Lê o commit quando ele existe e, na cópia sem
git do revisor, o recorte versionado sob ``docs/tests/fixtures/90fd4e3c3/``.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = "docs/frentes/DEV-2026-304.md"
CATALOGO = "shopman/backstage/services/catalog.py"
GUARDA = "scripts/tests/test_constitution_guards.py"
FIXTURES = RAIZ / "docs/tests/fixtures"
RECORTES = {FICHA: "ficha.txt", CATALOGO: "catalog.txt", GUARDA: "guarda.txt"}
FRASE = (
    "Mudança aplicada, mas este canal não tem vitrine externa configurada. "
    "Peça ao suporte técnico para configurar a vitrine externa."
)
REGISTROS = (
    "docs/architecture/orchestrator-units.json",
    "docs/architecture/orchestrator-inventory.json",
    "docs/architecture/orchestrator-unit.schema.json",
    "docs/architecture/orchestrator-instance-debt.json",
    "scripts/test-shard-weights.json",
    "scripts/test-cost-baseline.json",
)


def _conteudo_base(ref: str, caminho: str) -> str:
    """O arquivo no commit ``ref``; sem git (a cópia do revisor), o recorte versionado."""
    proc = subprocess.run(["git", "show", f"{ref}:{caminho}"], capture_output=True, text=True)
    if proc.returncode == 0:
        return proc.stdout
    recorte = FIXTURES / ref / RECORTES[caminho]
    assert recorte.is_file(), f"falta o recorte {recorte.relative_to(RAIZ)}"
    return recorte.read_text(encoding="utf-8")


def test_o_estado_base_de_90fd4e3c3_e_rejeitado():
    base = "90fd4e3c3"
    ficha = _conteudo_base(base, FICHA)
    catalogo = _conteudo_base(base, CATALOGO)
    guarda = _conteudo_base(base, GUARDA)

    assert f'"{FRASE}"' not in catalogo, "a tabela do main de antes já tinha a frase com saída"
    assert "## Decisões da auditoria #4816" not in ficha, "a ficha do main de antes já tinha a decisão"
    dados = json.loads(ficha.split("---", 2)[1])
    execucao = next(t for t in dados["tarefas"] if t["papel"] == "execucao")
    assert not set(REGISTROS) <= set(execucao["pode_tocar"]), "o escopo do main de antes já tinha os seis"
    assert "todos os operandos" not in ficha, "o contrato do main de antes já dizia o BoolOp inteiro"
    assert 'assert _refusal(com_or_depois) == ["exception_text"]' not in guarda
    assert 'assert _refusal(com_if_no_corpo) == ["exception_text"]' not in guarda
