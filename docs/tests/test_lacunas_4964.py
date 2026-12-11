"""Aceite da auditoria #4964 (DEV-2026-1069).

Roda no HEAD do PR e no main de antes. No main de antes falha por assertion, nunca
por coleta ou import:

- a ficha da DEV-2026-1052 não tem prova que execute o vitest do aceite de composable;
- não existe o piso congelado do baseline, então o teto de contagem aceita trocar uma
  dívida antiga por uma dívida nova sem o portão acusar.
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FICHA_1052 = ROOT / "docs/frentes/DEV-2026-1052.md"
GUARDRAIL = ROOT / "surfaces/operator-kit/tests/guardrails.pendingAction.menuSelect.test.ts"
SUPORTE = ROOT / "surfaces/operator-kit/tests/support/menuPending.ts"
BASELINE = ROOT / "surfaces/operator-kit/tests/support/menuPendingBaseline.json"
PISO = ROOT / "surfaces/operator-kit/tests/support/menuPendingBaselineFloor.json"

ACEITE_VITEST = "vitest run tests/guardrails.pendingAction.menuSelect.composable.test.ts"


def cabecalho(caminho: Path) -> dict:
    assert caminho.is_file(), f"falta {caminho.relative_to(ROOT)}"
    texto = caminho.read_text(encoding="utf-8")
    return json.loads(texto.split("---")[1])


def test_a_ficha_1052_executa_o_aceite_vitest_do_composable():
    provas = cabecalho(FICHA_1052).get("provas") or []
    comandos = [prova["comando"] for prova in provas]
    assert any(ACEITE_VITEST in comando for comando in comandos), (
        "nenhuma prova da ficha 1052 executa o aceite vitest do composable"
    )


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
