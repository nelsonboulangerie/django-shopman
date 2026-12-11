"""Aceite das duas lacunas da auditoria #4718 na ficha DEV-2026-293.

A auditoria do PR #4711 (árvore 192645d4e916) mediu duas lacunas na ficha `DEV-2026-293`:

1. (linha 91) O cardápio com uma data futura escolhida compara o teto daquele dia com o limiar de "Últimas"
   calculado sobre HOJE. A ficha não decidia se o selo continua com o limiar de hoje, ganha referência
   própria do dia ou some no dia futuro, e o mesmo estado daquele dia podia receber textos diferentes (O5).
   A decisão conservadora desta frente: "Últimas" é fato de AGORA; o cardápio de outro dia responde
   disponibilidade e promessa e fica sem o selo (`low_stock_threshold = 0`), até o dono pedir a régua
   própria do dia futuro. O código segue a decisão em `_availability_states`.
2. (linha 67) A ficha atribui a mudança pública à decisão do dono na issue #3376, mas nenhuma das provas
   consultava ou materializava o conteúdo dela. A decisão passa a estar citada palavra por palavra na
   ficha, e uma prova lê o texto e a régua do código.

No `main` de antes (`450611869`) este arquivo falha por `AssertionError`: o reparo e a seção nova não
existem, a ficha não materializa a #3376 e o código não tem a guarda do dia futuro. No PR, os três
passam. Sem banco, rede ou browser.

Aceite de código da mesma frente: `shopman/storefront/tests/api/test_catalog_para_quando.py`
(`test_o_dia_escolhido_nao_herda_o_ultimas_unidades_de_hoje`), que falha por `AssertionError` no main
de antes e passa no PR.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1071.md"
AUDITADA = Path(os.environ.get("LACUNAS_4718_FICHA") or RAIZ / "docs/frentes/DEV-2026-293.md")
COMPROMISSO = RAIZ / "docs/coordination/commitments/DEV-2026-1071.json"
CODIGO = RAIZ / "shopman/storefront/presentation/catalog.py"
TESTE = RAIZ / "shopman/storefront/tests/api/test_catalog_para_quando.py"
REGUA = RAIZ / "shopman/shop/services/running_low.py"
ACEITE = "docs/tests/test_lacunas_4718.py"
GUARDA = "if target_date is None or target_date == timezone.localdate()"
CASO = "test_o_dia_escolhido_nao_herda_o_ultimas_unidades_de_hoje"
SECAO = "### Dia futuro no cardápio (decisão da auditoria #4718, a confirmar com o dono)"

DECISAO_3376 = (
    '"Acabando" é fato do SKU, não do canal. Vale UMA régua em todo lugar, sem matriz SKU × canal.',
    "Muda só o LIMITE, que deixa de ser o número fixo do canal e passa a ser",
    'Quem decide "quanto é',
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


def _pronto_e(texto: str) -> str:
    assert "## Pronto é" in texto, "a ficha não tem a seção Pronto é"
    return texto.split("## Pronto é", 1)[1].split("## O que a base já resolve", 1)[0]


def test_a_ficha_293_decide_o_dia_futuro_e_o_cardapio_segue():
    auditada = _texto(AUDITADA)
    decisao = _secao(auditada, SECAO)
    for fragmento in ("fato de AGORA", "sem o selo de escassez", "low_stock_threshold = 0",
                      "régua própria daquele dia", "a confirmar com o dono"):
        assert fragmento in decisao, f"a decisão do dia futuro não diz {fragmento!r}"
    pronto = _pronto_e(auditada)
    assert "é do dia de hoje" in pronto, "o Pronto é não fixa o Últimas ao dia de hoje"
    assert "limiar 0" in pronto, "o Pronto é não diz que o dia escolhido fica sem limiar"

    codigo = _texto(CODIGO)
    assert GUARDA in codigo, "o cardápio lê o limiar de hoje para um dia escolhido"
    assert "O selo é fato de AGORA (#4718)" in codigo, "o código não registra a decisão do dia futuro"
    assert CASO in _texto(TESTE), "o aceite de código do dia futuro não está no arquivo"


def test_a_ficha_293_materializa_a_decisao_da_3376():
    auditada = _texto(AUDITADA)
    provas = _cabecalho(auditada)["provas"]
    assert any("3376" in prova["comando"] for prova in provas), (
        "nenhuma prova da ficha consulta ou materializa a decisão da issue #3376"
    )
    secao = _secao(auditada, "#### Decisão materializada da issue #3376 (dono, 23/11/2026)")
    for fragmento in DECISAO_3376:
        assert fragmento in secao, f"a decisão da #3376 não está materializada: falta {fragmento!r}"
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
    assert SECAO in _texto(AUDITADA), "a ficha auditada não recebeu a decisão do dia futuro"
