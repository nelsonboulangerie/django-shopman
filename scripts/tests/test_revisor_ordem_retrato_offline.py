"""Aceite: a ordem do revisor diz como tratar prova de fato histórico no sandbox (retrato offline)."""
import os
from pathlib import Path

ORDEM = Path(os.environ.get("ORDEM_DO_REVISOR") or Path(__file__).resolve().parents[2] / ".claude" / "agents" / "revisor.md")


def _texto() -> str:
    return " ".join(ORDEM.read_text(encoding="utf-8").split())


def test_ordem_cita_modo_offline_retrato_e_digest():
    texto = _texto()
    assert "SHOPMAN_PROVA_OFFLINE" in texto
    assert "retrato" in texto
    assert "digest" in texto


def test_ordem_diz_quando_e_achado():
    texto = _texto()
    assert "o retrato não bater com o digest" in texto
    assert "a prova pular (sair 0) fora do modo offline" in texto
    assert "sem retrato nem prova" in texto
