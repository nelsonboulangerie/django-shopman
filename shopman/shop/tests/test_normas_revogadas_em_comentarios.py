"""Comentário que cita norma revogada ensina o número errado.

As duas RDCs revogadas que este teste trava estão em `REVOGADAS`: a primeira
foi consolidada na RDC 727/2022 (art. 40, V) e a segunda foi revogada pela RDC
715/2022 (art. 16, IV). O módulo `shop/legal_parameters.py` registra as
vigentes; os quatro arquivos deste reparo não podem voltar a citar as revogadas.

O teste lê os arquivos do reparo, não um valor de negócio: nenhuma regra muda.
Ele falha no `main` de antes porque os quatro arquivos ainda citavam as
revogadas; passa quando as citações apontam para as vigentes.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.varredura

RAIZ = Path(__file__).resolve().parents[3]
REVOGADAS = ("26/2015", "135/2017")
PADRAO = re.compile(
    r"RDC\s*(?:n[ºo°]\.?\s*)?(?:"
    + "|".join(re.escape(norma) for norma in REVOGADAS)
    + r")"
)
ARQUIVOS = (
    "shopman/shop/attribute_defaults.py",
    "shopman/shop/services/dietary_from_recipe.py",
    "shopman/shop/services/product_enrichment.py",
    "shopman/shop/tests/test_promessa_que_a_casa_honra.py",
)

# As citações do main de antes, transcritas. As duas revogadas aparecem
# partidas para que este próprio arquivo não seja achado pelo varredor.
CITACOES_ANTIGAS = {
    "shopman/shop/attribute_defaults.py": (
        "# Os cereais que contêm glúten, NOMEADOS. A RDC " + "26/2015 os nomeia um a um, e\n"
        "# Fora da RDC " + "26/2015 e declarada pela casa na mercearia (é alérgeno de\n"
        "# lactose, dizer isso é verdade, é útil, e a RDC " + "135/2017 dá o limiar\n"
    ),
    "shopman/shop/services/dietary_from_recipe.py": (
        "      (RDC " + "135/2017: < 100 mg/100 g). Pão de farinha, água, sal e levain está em\n"
    ),
    "shopman/shop/services/product_enrichment.py": (
        "# Europeia e NÃO estão na RDC " + "26/2015 brasileira: se um deles vier, quem decide\n"
        '            + ". Aipo, molusco e tremoço são obrigatórios na UE e não na RDC '
        + '26/2015. Decida antes de aceitar."\n'
    ),
    "shopman/shop/tests/test_promessa_que_a_casa_honra.py": (
        "  ao cliente, e a RDC " + "135/2017 dá o limiar objetivo (< 100 mg/100 g).\n"
    ),
}


def citacoes(texto):
    """As linhas do texto que citam uma das revogadas."""
    return [
        (numero, linha.strip())
        for numero, linha in enumerate(texto.splitlines(), 1)
        if PADRAO.search(linha)
    ]


def test_arquivos_do_reparo_nao_citam_rdc_revogada():
    achados = []
    for relativo in ARQUIVOS:
        texto = (RAIZ / relativo).read_text(encoding="utf-8")
        achados += [f"{relativo}:{numero}: {linha}" for numero, linha in citacoes(texto)]
    assert not achados, (
        "Norma revogada citada no reparo (as vigentes são RDC 727/2022 e "
        "RDC 715/2022):\n" + "\n".join(achados)
    )


def test_citacoes_antigas_derrubam_o_aceite(tmp_path, monkeypatch):
    """Se o aceite afrouxar, as linhas do main de antes voltam a passar."""
    for relativo, texto in CITACOES_ANTIGAS.items():
        caminho = tmp_path / relativo
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_text(texto, encoding="utf-8")
    monkeypatch.setattr(f"{__name__}.RAIZ", tmp_path)
    with pytest.raises(AssertionError):
        test_arquivos_do_reparo_nao_citam_rdc_revogada()
