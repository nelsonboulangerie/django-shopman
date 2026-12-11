"""Aceite da lacuna #4922: a prova 14 do Voltar para hoje lê o comportamento, não só o comentário.

Falha no main de antes (a prova só procurava a frase do comentário) e passa quando a prova lê o
`delete rest.day` que o setter executa em `surfaces/bi-nuxt/app/pages/index.vue`.
"""

from pathlib import Path

FICHA = Path(__file__).resolve().parents[2] / "docs/frentes/DEV-2026-278.md"


def test_prova_14_le_o_comportamento_do_voltar_para_hoje():
    texto = FICHA.read_text(encoding="utf-8")
    assert "delete rest.day" in texto
    assert "surfaces/bi-nuxt/app/pages/index.vue" in texto
