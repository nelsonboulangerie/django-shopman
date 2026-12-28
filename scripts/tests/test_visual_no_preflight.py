"""O preflight roda o contrato visual do app sem retrato de pixel; o do retrato segue remoto (#6023).

Em 26/12/2026 o #5997 saiu da fila duas vezes por alvo de toque pequeno que o visual do Compras mede, com o preflight
verde: o executor local dizia "remoto" para todo app."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import local_ci  # noqa: E402

CONTRATO = json.loads((ROOT / "surfaces/contracts.json").read_text(encoding="utf-8"))["surfaces"]
VISUAIS = [{"id": i, **s} for i, s in CONTRATO.items() if s.get("capabilities", {}).get("visual")]


def _roda(app: dict, tmp_path: Path) -> tuple[bool, list[str]]:
    """Os passos do preflight para um diff que toca o app, com a matriz da fila e o contrato do repositório."""
    (tmp_path / "surfaces" / app["dir"] / "node_modules").mkdir(parents=True)
    (tmp_path / "surfaces/contracts.json").write_text((ROOT / "surfaces/contracts.json").read_text(encoding="utf-8"))
    [entrada] = [e for e in local_ci.surface_matrix(ROOT, True, json.dumps([app["dir"]])) if e["dir"] == app["dir"] and not e.get("skip")]
    remoto: list[str] = []
    passos = local_ci.surface_steps(tmp_path, [entrada], local_ci.BROWSER_PHASES, remoto, {app["dir"]}, install=False)
    visual = [p for p in passos if p.name == f"{app['dir']} › visual"]
    assert all(p.slot == "browser" and p.cmd.endswith(" visual") for p in visual)
    return bool(visual), [r for r in remoto if r.startswith(f"{app['dir']} › visual")]


@pytest.mark.parametrize("app", VISUAIS, ids=lambda a: a["id"])
def test_so_o_retrato_de_pixel_fica_para_a_ci(app, tmp_path):
    rodou, remoto = _roda(app, tmp_path)
    if app.get("visualRunner"):
        assert not rodou and len(remoto) == 1 and app["visualRunner"] in remoto[0]
    else:
        assert rodou and remoto == []


def test_o_documento_diz_o_caso_de_cada_app():
    doc = (ROOT / "docs/reference/ci-escopo.md").read_text(encoding="utf-8")
    trecho = re.search(r"Ele roda o visual dos apps sem retrato de pixel(.*?)O de (.*?) é retrato", doc, re.DOTALL)
    assert trecho, "ci-escopo.md não diz qual app roda o visual no preflight"
    for grupo, presos in ((trecho[1], False), (trecho[2], True)):
        assert set(re.findall(r"`([\w-]+)`", grupo)) == {a["dir"] for a in VISUAIS if bool(a.get("visualRunner")) is presos}


def test_o_visual_nao_escreve_no_repositorio():
    """Foto gravada em `docs/` muda a árvore no meio da rodada, e a evidência do preflight sai `stale` (run 52370403160)."""
    specs = [p for d in ("tests/visual", "tests/catalog") for p in (ROOT / "surfaces").glob(f"*/{d}/**/*.ts")]
    assert specs
    escrevem = [str(p.relative_to(ROOT)) for p in specs if "../docs/" in p.read_text(encoding="utf-8")]
    assert not escrevem, f"use testInfo.outputPath: {escrevem}"
