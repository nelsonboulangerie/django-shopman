"""Comentário que cita norma revogada ensina o número errado.

As duas RDCs revogadas que este teste trava estão em `REVOGADAS`: a primeira
foi consolidada na RDC 727/2022 (art. 40, V) e a segunda foi revogada pela RDC
715/2022 (art. 16, IV). O módulo `shop/legal_parameters.py` pode citá-las para
dizer que estão revogadas; este teste cobra que o resto do código não as
apresente como vigentes.

O teste lê os módulos do repositório, não um valor de negócio: nenhuma regra
muda. Ele falha no `main` de antes porque `attribute_defaults.py`,
`services/dietary_from_recipe.py`, `services/product_enrichment.py` e a
docstring de `tests/test_promessa_que_a_casa_honra.py` ainda citavam as
revogadas; passa quando as citações apontam para as vigentes.
"""

from __future__ import annotations

import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]
REVOGADAS = ("26/2015", "135/2017")
PADRAO = re.compile(
    r"RDC\s*(?:n[ºo°]\.?\s*)?(?:"
    + "|".join(re.escape(norma) for norma in REVOGADAS)
    + r")"
)
# Linha que diz que a norma foi revogada é histórico, não fonte vigente.
REVOGACAO = re.compile(r"revog", re.IGNORECASE)

# Onde a revogação é o assunto: o módulo que guarda os parâmetros, os testes que
# leem esse módulo e o arquivo histórico das migrações. Nesses lugares a norma
# revogada aparece para dizer que foi revogada, não como fonte vigente.
HISTORICO = {
    "shopman/shop/legal_parameters.py",
    "shopman/shop/tests/test_legal_parameters.py",
    "shopman/backstage/tests/test_conferir_parametros_legais.py",
}
PASTAS = ("shopman", "config", "scripts")


def _modulos():
    for pasta in PASTAS:
        for caminho in sorted((RAIZ / pasta).rglob("*.py")):
            relativo = caminho.relative_to(RAIZ).as_posix()
            if "migrations" in caminho.parts or relativo in HISTORICO:
                continue
            yield caminho, relativo


def test_nenhum_comentario_cita_rdc_revogada_como_vigente():
    achados = []
    for caminho, relativo in _modulos():
        for numero, linha in enumerate(
            caminho.read_text(encoding="utf-8").splitlines(), 1
        ):
            if PADRAO.search(linha) and not REVOGACAO.search(linha):
                achados.append(f"{relativo}:{numero}: {linha.strip()}")
    assert not achados, (
        "Norma revogada citada como vigente (as vigentes são RDC 727/2022 e "
        "RDC 715/2022):\n" + "\n".join(achados)
    )


def test_comentario_que_diz_revogada_nao_e_achado(tmp_path, monkeypatch):
    """Dizer que a norma foi revogada é histórico e não pode derrubar o aceite."""
    modulo = tmp_path / "shopman" / "x.py"
    modulo.parent.mkdir()
    modulo.write_text("# A RDC 26/2015 foi revogada.\n", encoding="utf-8")
    monkeypatch.setattr(f"{__name__}.RAIZ", tmp_path)
    test_nenhum_comentario_cita_rdc_revogada_como_vigente()
