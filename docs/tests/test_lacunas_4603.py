"""Aceite do reparo das lacunas da auditoria #4603 na ficha DEV-2026-278.

Cada teste reproduz uma lacuna como a auditoria a mediu: falha por assertion no main de antes e passa neste PR.
Lê a ficha real porque ela é o produto do reparo; não toca código, banco, rede nem browser.
"""

from pathlib import Path

FICHA = Path(__file__).resolve().parents[2] / "docs/frentes/DEV-2026-278.md"


def _texto() -> str:
    return FICHA.read_text(encoding="utf-8")


def _sem_quebras() -> str:
    return " ".join(_texto().split())


def test_lacuna_1_o_tamanho_da_pilula_nao_se_contradiz():
    texto = _sem_quebras()
    assert "Nada de cor, tamanho ou translucidez da pílula muda" not in texto
    assert "Cor, translucidez e folga da pílula não mudam" in texto
    assert "A pílula e o ícone passam de rem a px" in texto


def test_lacuna_2_a_faixa_de_60px_declara_a_folga_em_px():
    linha = next(
        linha for linha in _texto().splitlines()
        if "Em px, a faixa da pílula é 60px a qualquer" in linha
    )
    assert "paddingBottom" in linha
    assert "HINT_GAP" in linha


def test_lacuna_3_a_medicao_da_loja_entra_na_ficha():
    texto = _texto()
    assert "docs/coordination/EVIDENCE/OC-33-B1-para-quando/auditoria.txt" in texto
    assert "texto_legivel_sob_a_seta=['Amanhã · A partir das 12h']" in texto


def test_lacuna_4_o_adiamento_da_3630_cita_prova():
    linhas = _texto().splitlines()
    inicio = next(n for n, linha in enumerate(linhas) if linha.startswith("- #3630"))
    assert "prova 14" in linhas[inicio] or "prova 14" in linhas[inicio + 1]
