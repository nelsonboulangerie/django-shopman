"""Aceite da lacuna #4922: a prova 14 do Voltar para hoje lê o comportamento, não só o comentário.

Falha no main de antes (a prova só procurava a frase do comentário) e passa quando o COMANDO da prova 14 lê
o `delete rest.day` que o setter executa em `surfaces/bi-nuxt/app/pages/index.vue`.
"""

import json
from pathlib import Path

FICHA = Path(__file__).resolve().parents[2] / "docs/frentes/DEV-2026-278.md"


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def test_prova_14_le_o_comportamento_do_voltar_para_hoje():
    comando = _cabecalho(FICHA.read_text(encoding="utf-8"))["provas"][13]["comando"]
    assert "delete rest.day" in comando
    assert "//.*" in comando
    assert "surfaces/bi-nuxt/app/pages/index.vue" in comando
