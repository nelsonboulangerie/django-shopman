"""O Codex declarado é um que a conta aceita: em 28/12/2026 ela passou a recusar o `gpt-5.6-sol` (DEV-2026-1969)."""
import json
from pathlib import Path


def test_o_codex_declarado_nao_e_o_que_a_conta_recusa():
    config = json.loads((Path(__file__).resolve().parents[1] / "revisor.json").read_text(encoding="utf-8"))
    assert config["modelos"]["codex"] == "gpt-6.2-sol"
