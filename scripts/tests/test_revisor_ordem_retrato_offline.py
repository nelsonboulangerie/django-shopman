"""Aceite: a ordem do revisor traz, verbatim, o parágrafo da prova de fato histórico (retrato offline)."""
import os
from pathlib import Path

ORDEM = Path(os.environ.get("ORDEM_DO_REVISOR") or Path(__file__).resolve().parents[2] / ".claude" / "agents" / "revisor.md")

PARAGRAFO = (
    "**Prova de fato histórico** (commit, PR, histórico do main): no sandbox ela roda sem `.git` e sem `gh`\n"
    "(#4293). Sob `SHOPMAN_PROVA_OFFLINE=1`, ela lê o retrato declarado na cópia (arquivo fixo com o\n"
    "conteúdo e o digest dele). Isso não é achado. É achado: o retrato não bater com o digest declarado; a\n"
    "prova pular (sair 0) fora do modo offline quando falta a fonte, em vez de falhar; ou a ficha afirmar um\n"
    "fato histórico sem retrato nem prova.\n"
)


def test_ordem_traz_o_paragrafo_da_prova_historica_tal_qual():
    texto = ORDEM.read_text(encoding="utf-8")
    assert PARAGRAFO in texto
    assert texto.count("**Prova de fato histórico**") == 1
