"""Aceite da auditoria #4964 (DEV-2026-1069), parte do piso do baseline.

Roda no HEAD do PR e no main de antes. No main de antes falha por assertion, nunca
por coleta ou import: não existe o piso congelado do baseline, então o teto de
contagem aceita trocar uma dívida antiga por uma dívida nova sem o portão acusar.

A prova executável do aceite de composable da ficha 1052 vai no PR só de docs que
fecha a #4964; ela não pode entrar neste PR de código por T2.
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GUARDRAIL = ROOT / "surfaces/operator-kit/tests/guardrails.pendingAction.menuSelect.test.ts"
SUPORTE = ROOT / "surfaces/operator-kit/tests/support/menuPending.ts"
BASELINE = ROOT / "surfaces/operator-kit/tests/support/menuPendingBaseline.json"
PISO = ROOT / "surfaces/operator-kit/tests/support/menuPendingBaselineFloor.json"


def test_o_baseline_tem_piso_e_recusa_divida_nova():
    assert PISO.is_file(), "falta o piso congelado do baseline"
    assert SUPORTE.is_file(), "falta a varredura do menu"
    assert GUARDRAIL.is_file(), "falta o guardrail do menu"
    piso = json.loads(PISO.read_text(encoding="utf-8"))
    atual = json.loads(BASELINE.read_text(encoding="utf-8"))
    assert len(piso) == 36, f"o piso deve ter os 36 arquivos medidos, tem {len(piso)}"
    assert sum(len(handlers) for handlers in piso.values()) == 51, (
        "o piso deve ter os 51 handlers medidos"
    )
    fora = sorted(
        f"{arquivo}:{handler}"
        for arquivo, handlers in atual.items()
        for handler in handlers
        if handler not in piso.get(arquivo, [])
    )
    assert not fora, f"dívida nova fora do piso: {fora}"
    suporte = SUPORTE.read_text(encoding="utf-8")
    guardrail = GUARDRAIL.read_text(encoding="utf-8")
    assert "export function baselineOutsideFloor" in suporte, (
        "a varredura não expõe baselineOutsideFloor"
    )
    assert "baselineOutsideFloor" in guardrail, "o guardrail não compara o mapa com o piso"
    assert "menuPendingBaselineFloor.json" in guardrail, "o guardrail não lê o piso congelado"
    corpo = "\n".join(linha.split("//")[0] for linha in suporte.splitlines())
    assert "const permitidos = new Set(floor[file] ?? []);" in corpo, (
        "a comparação não monta o conjunto do piso"
    )
    assert "if (!permitidos.has(handler)) fora.push(`${file}:${handler}`);" in corpo, (
        "a comparação não registra o handler fora do piso"
    )
    assert "return fora.sort();" in corpo, "a comparação não devolve o resultado ordenado"
