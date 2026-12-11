"""Aceite das duas lacunas da auditoria #4718 na ficha da frente.

A auditoria do PR #4711 (árvore 192645d4e916) mediu duas lacunas na ficha `DEV-2026-293`:

1. (linha 91) O cardápio com uma data futura escolhida compara o teto daquele dia com o limiar de "Últimas"
   calculado sobre HOJE. A ficha não decidia se o selo continua com o limiar de hoje, ganha referência
   própria do dia ou some no dia futuro, e o mesmo estado daquele dia podia receber textos diferentes (O5).
   A decisão tomada pela saída conservadora: "Últimas" é fato de AGORA; o cardápio de outro dia responde
   disponibilidade e promessa e fica sem o selo (`low_stock_threshold = 0`). O código segue a decisão em
   `_availability_states`.
2. (linha 67) A ficha atribui a mudança pública à decisão do dono na issue #3376, mas nenhuma das provas
   consultava ou materializava o conteúdo dela. A decisão passa a estar citada palavra por palavra na
   ficha da frente, e uma prova lê o texto e a régua do código.

As decisões moram em `DEV-2026-1071` (a ficha da frente) porque a `DEV-2026-293` já está FECHADA e o PR de
código não edita outra ficha (o mesmo caminho da #4992 para a #4861).

No `main` de antes (`775a1c72f`) este arquivo falha por `AssertionError`: a ficha da frente não existe, e
o código não tem a guarda do dia futuro. No PR, os três casos passam. Sem banco, rede ou browser.

Aceite de código da mesma frente: `shopman/storefront/tests/api/test_catalog_para_quando.py`
(`test_o_dia_escolhido_nao_herda_o_ultimas_unidades_de_hoje`), que falha por `AssertionError` no main
de antes e passa no PR.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = Path(os.environ.get("LACUNAS_4718_FICHA") or RAIZ / "docs/frentes/DEV-2026-1071.md")
COMPROMISSO = RAIZ / "docs/coordination/commitments/DEV-2026-1071.json"
CODIGO = RAIZ / "shopman/storefront/presentation/catalog.py"
TESTE = RAIZ / "shopman/storefront/tests/api/test_catalog_para_quando.py"
REGUA = RAIZ / "shopman/shop/services/running_low.py"
ACEITE = "docs/tests/test_lacunas_4718.py"
GUARDA = "if target_date is None or target_date == timezone.localdate()"
CASO = "test_o_dia_escolhido_nao_herda_o_ultimas_unidades_de_hoje"
SECAO = "### Dia futuro no cardápio (decisão tomada pela saída conservadora)"
DECISAO_MARCADOR = "#### Decisão materializada da issue #3376 (dono, 23/11/2026)"

#: A decisão da issue #3376, palavra por palavra. O aceite compara o texto INTEIRO: trocar uma
#: palavra da citação (por exemplo "fica como está" por "passa a ignorar o teto do canal") reprova.
DECISAO_3376 = (
    '"Acabando" é fato do SKU, não do canal. Vale UMA régua em todo lugar, sem matriz SKU × canal. '
    "O desenho de `basic_availability` fica como está: o valor comparado continua sendo o **teto do canal** "
    "(`promised_ceiling`, depois do safety_margin, das posições e das reservas). Muda só o LIMITE, que deixa de "
    "ser o número fixo do canal e passa a ser `ceil(% do SKU × referência do dia do SKU)`. Quem decide \"quanto é "
    'pouco\" é o SKU; quem decide \"quanto este canal pode vender\" é o canal.'
)


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _secao(texto: str, marcador: str) -> str:
    inicio = texto.find(f"\n{marcador}")
    assert inicio >= 0, f"a ficha não registra {marcador}"
    inicio += 1
    fim = texto.find("\n## ", inicio + 1)
    corpo = texto[inicio:fim if fim >= 0 else len(texto)]
    return " ".join(corpo.replace(">", " ").split())


def _citacao(texto: str) -> str:
    """O bloco da citação inteira, sem o marcador de quote: é o texto que o aceite compara."""
    linhas = texto.splitlines()
    inicio = next(i for i, linha in enumerate(linhas) if linha.startswith(DECISAO_MARCADOR))
    corpo: list[str] = []
    for linha in linhas[inicio + 1:]:
        if linha.startswith(">"):
            corpo.append(linha.lstrip(">").strip())
        elif corpo and not linha.strip():
            continue
        elif corpo:
            break
    assert corpo, "a seção da #3376 não tem a citação"
    return " ".join(" ".join(corpo).split())


def test_a_ficha_do_reparo_decide_o_dia_futuro():
    texto = _texto(FICHA)
    decisao = _secao(texto, SECAO)
    for fragmento in ("fato de AGORA", "sem o selo de escassez", "low_stock_threshold = 0",
                      "Decisão tomada pela saída conservadora"):
        assert fragmento in decisao, f"a decisão do dia futuro não diz {fragmento!r}"
    assert "a confirmar com o dono" not in texto, "a ficha deixa a decisão de produto aberta"

    codigo = _texto(CODIGO)
    assert GUARDA in codigo, "o cardápio lê o limiar de hoje para um dia escolhido"
    assert "O selo é fato de AGORA (#4718)" in codigo, "o código não registra a decisão do dia futuro"
    assert CASO in _texto(TESTE), "o aceite de código do dia futuro não está no arquivo"


def test_a_ficha_do_reparo_materializa_a_decisao_da_3376():
    texto = _texto(FICHA)
    provas = _cabecalho(texto)["provas"]
    assert any("3376" in prova["comando"] for prova in provas), (
        "nenhuma prova da ficha consulta ou materializa a decisão da issue #3376"
    )
    assert DECISAO_MARCADOR in texto, "a ficha não materializa a decisão da #3376"
    assert _citacao(texto) == DECISAO_3376, "a citação da #3376 não é a decisão inteira, palavra por palavra"
    regua = _texto(REGUA)
    assert "def day_thresholds(skus)" in regua, "a régua única do SKU saiu do código"
    assert "on_hand.get(sku, 0) + gone.get(sku, 0)" in regua, (
        "a referência do dia do SKU não é o saldo mais o que saiu hoje"
    )


def test_a_ficha_do_reparo_e_o_compromisso_entram_fechados():
    texto = _texto(FICHA)
    dado = _cabecalho(texto)
    assert dado["id"] == "DEV-2026-1071"
    assert dado["tipo"] == "reparo"
    assert dado["trilho"] == "rapido"
    assert dado["estado"] == "FECHADA"
    assert set(dado["aceite"]) == {ACEITE, "shopman/storefront/tests/api/test_catalog_para_quando.py"}
    assert len(dado["tarefas"]) == 1 and dado["tarefas"][0]["papel"] == "execucao"

    compromisso = json.loads(_texto(COMPROMISSO))
    assert compromisso["estado"] == "FEITO", "o compromisso do trilho rápido não entra FEITO"
    assert str(compromisso["prova"]).strip() not in ("", "-"), "o compromisso FEITO não traz a prova"

    assert "#4718" in texto and "#3376" in texto, "a ficha do reparo não nomeia as duas lacunas"
    assert DECISAO_MARCADOR in texto, "a ficha auditada não recebeu a decisão da #3376"
