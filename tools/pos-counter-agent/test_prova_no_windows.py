"""O PC do caixa é Windows: o PR que mexe no agente roda num Windows sem dublê (DEV-2026-2007)."""

from __future__ import annotations

from pathlib import Path

FLUXO = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "counter-agent-windows.yml"


def test_o_pr_que_mexe_no_agente_roda_no_windows_de_verdade():
    import yaml

    assert FLUXO.is_file(), "o agente do PC do caixa nunca roda num Windows"
    lido = yaml.safe_load(FLUXO.read_text(encoding="utf-8"))
    assert "tools/pos-counter-agent/**" in lido["on"]["pull_request"]["paths"]
    (job,) = lido["jobs"].values()
    assert job["runs-on"].startswith("windows-")
    assert any("test_no_windows_de_verdade.py" in passo.get("run", "") for passo in job["steps"])
