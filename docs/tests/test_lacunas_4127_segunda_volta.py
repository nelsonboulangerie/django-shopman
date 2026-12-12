"""Aceite da segunda volta do lote "Lacunas da auditoria #4127".

A auditoria do PR #4126, na árvore ``01df4bfb21b6``, mediu duas lacunas na ficha FECHADA
DEV-2026-192 (a busca do cardápio que casa o nome como o cliente ouve):

1. a ficha não decidia que fato registra a busca, então não se mede se a regra
   recupera demanda ou produz falso positivo;
2. o aceite não tinha caso que exigisse distância 2 depois de dobrar a palavra, então
   uma implementação com distância máxima 1 passaria.

A primeira volta (DEV-2026-1099, PR #5026) travou a lacuna 2 e registrou a lacuna 1 no
WP-OK-K3b (#3917), mas deixou a #4127 aberta. Esta segunda volta conclui o lote:

- a lacuna 2 fica travada pelo caso ``aabcdefghij / abxdeyghij`` e pela régua de 2 a
  partir de 9 letras, sem mudar código;
- a lacuna 1 fica decidida no contrato da ficha DEV-2026-1109: o fato da procura não
  atendida do #3917, com os campos da D1 do dono, a decisão A do Chefe de que o resultado
  aproximado não ganha fato próprio e a posse da implementação no #3917. A ficha auditada
  e a da primeira volta não são reescritas (#4991).

No ``main`` de antes este arquivo falha por ``AssertionError`` porque a ficha do reparo
ainda não existe; no PR, passa. Não toca rede, banco nem browser.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1109.md"
FICHA_AUDITADA = RAIZ / "docs/frentes/DEV-2026-192.md"
FICHA_DA_PRIMEIRA_VOLTA = RAIZ / "docs/frentes/DEV-2026-1099.md"
COMPROMISSO = RAIZ / "docs/coordination/commitments/DEV-2026-1109.json"
MENU = RAIZ / "surfaces/storefront-nuxt/app/presentation/menu.ts"
TESTE_MENU = RAIZ / "surfaces/storefront-nuxt/tests/menuPresentation.test.ts"
ACEITE = "docs/tests/test_lacunas_4127_segunda_volta.py"

# O corpo inteiro da função, para uma linha nova no topo (um `return false`, por exemplo)
# reprovar o aceite em vez de passar despercebida.
SEARCH_TEXT_MATCHES = (
    "export function searchTextMatches (search: string, text: string): boolean {\n"
    "  const needle = normalizeSearchText(search)\n"
    "  if (!needle) return true\n"
    "  const haystack = normalizeSearchText(text)\n"
    "  if (haystack.includes(needle)) return true\n"
    "  return allSearchTokensMatchText(searchTokens(needle), haystack)\n"
    "}"
)


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _bloco(texto: str, assinatura: str) -> str:
    """O bloco da função, do começo da assinatura até a chave que a fecha."""
    inicio = texto.index(assinatura)
    abre = texto.index("{", inicio)
    profundidade = 0
    for indice in range(abre, len(texto)):
        if texto[indice] == "{":
            profundidade += 1
        elif texto[indice] == "}":
            profundidade -= 1
            if profundidade == 0:
                return texto[inicio:indice + 1]
    raise AssertionError(f"não fechou o bloco de {assinatura}")


def test_a_ficha_do_reparo_entra_fechada_no_trilho_rapido():
    dado = _cabecalho(_texto(FICHA))
    assert dado["id"] == "DEV-2026-1109"
    assert dado["tipo"] == "reparo"
    assert dado["trilho"] == "rapido"
    assert dado["estado"] == "FECHADA"
    assert dado["aceite"] == [ACEITE]
    assert len(dado["tarefas"]) == 1
    assert dado["tarefas"][0]["papel"] == "execucao"
    assert ACEITE in dado["tarefas"][0]["pode_tocar"]
    assert all(caminho.startswith("docs/") for caminho in dado["tarefas"][0]["pode_tocar"])


def test_lacuna_2_o_caso_da_dobrada_de_10_letras_trava_a_distancia_2():
    menu = _texto(MENU)
    teste = _texto(TESTE_MENU)

    # O caso que só passa com 2 trocas depois de dobrar, e o negativo de 8 letras que
    # segura o limite em 1 quando a dobrada é curta.
    bloco = teste.split("it('DEV-2026-192:", 1)[1].split("it('applies multi-select", 1)[0]
    assert "['aabcdefghij', 'abxdeyghij']," in bloco
    assert "['abbcdefgh', 'abxdefgj']" in bloco
    assert "['croasant', 'Croissant']," in bloco
    # O caso não pode ser um vetor morto: o `it` executa `searchTextMatches` nos dois sentidos.
    assert (
        "for (const [busca, texto] of casos) "
        "expect(searchTextMatches(busca, texto), `${busca} / ${texto}`).toBe(true)"
    ) in bloco
    assert (
        "for (const [busca, texto] of falsos) "
        "expect(searchTextMatches(busca, texto), `${busca} / ${texto}`).toBe(false)"
    ) in bloco

    # A régua viva: distância 2 a partir de 9 letras, e a dobrada só entra com 5 letras
    # ou mais. Uma implementação que use sempre 1 reprova no caso acima.
    assert "const foldedDistance = folded.length >= 9 ? 2 : 1" in menu
    assert "if (folded.length < 5) return false" in menu
    assert ".replace(/[cs]h/g, 'x')" in menu
    assert ".replace(/ph/g, 'f')" in menu
    assert ".replace(/y/g, 'i')" in menu
    assert ".replace(/(.)\\1+/g, '$1')" in menu

    # O caminho da busca não pode ser desligado no topo: o corpo exato fica preso.
    assert _bloco(menu, "export function searchTextMatches") == SEARCH_TEXT_MATCHES


def _secao(texto: str, titulo: str) -> str:
    """O corpo da seção `## <titulo>`, sem as seções seguintes.

    O cabeçalho da ficha cita os nomes das seções dentro dos comandos de prova; a busca é
    pela linha de título, não pela primeira ocorrência do texto.
    """
    titulo_na_linha = re.search(rf"^## {re.escape(titulo)}\s*$", texto, re.MULTILINE)
    assert titulo_na_linha, f"falta a seção '## {titulo}'"
    inicio = titulo_na_linha.end()
    proximo = re.search(r"^## ", texto[inicio:], re.MULTILINE)
    return texto[inicio:inicio + proximo.start()] if proximo else texto[inicio:]


def _contrato(texto: str) -> dict:
    """O bloco JSON do contrato, a parte que o executor e o teste leem igual."""
    contrato = _secao(texto, "Contrato")
    bloco = re.search(r"```json\n(.*?)\n```", contrato, re.DOTALL)
    assert bloco, "falta o bloco json do contrato"
    return json.loads(bloco.group(1))


def test_lacuna_1_o_contrato_decide_o_fato_da_busca_e_a_4127_fecha():
    ficha = _texto(FICHA)
    contrato = _secao(ficha, "Contrato")

    # A pergunta da auditoria, aplicada na camada certa: o contrato liga a busca ao fato que
    # a mede, sem reescrever a ficha fechada (#4991).
    assert re.search(r"busca[^\n]*(fato|evento)|(?:fato|evento)[^\n]*busca", contrato) is not None

    # O contrato é um bloco JSON, não redação livre: o executor e o teste leem os mesmos
    # campos, e uma reescrita da prosa não reprova uma decisão equivalente.
    dado = _contrato(ficha)
    assert dado["fato"] == "search.miss"
    assert dado["wp"] == "#3917"
    assert dado["depois_de"] == "#3913"
    assert set(dado["quem"]) == {"customer_ref", "anonymous_session"}
    assert set(dado["campos"]) == {"term", "reason", "channel", "at", "sku"}
    assert dado["sku"] == "opcional"
    assert set(dado["motivos"]) == {"no_product", "unavailable", "out_of_stock"}
    assert "unavailable" in contrato
    assert dado["precedencia"] == ["unavailable", "out_of_stock"]
    assert dado["resultado_aproximado"] == "sem fato próprio"
    assert dado["escritor"] == "shopman/shop"
    assert dado["leitor"] == "B.I. de Sobra e falta"
    assert set(dado["decisoes"]) == {"D1", "A"}
    assert dado["fecha"] == "#4127"

    # A ficha auditada não é reescrita: continua FECHADA, com as três provas e o aceite.
    auditada = _cabecalho(_texto(FICHA_AUDITADA))
    assert auditada["estado"] == "FECHADA"
    assert len(auditada["provas"]) == 3
    assert auditada["aceite"] == ["surfaces/storefront-nuxt/tests/menuPresentation.test.ts"]
    assert "não grava fato" in _texto(FICHA_AUDITADA)

    # A ficha da primeira volta fica como história, também FECHADA.
    assert _cabecalho(_texto(FICHA_DA_PRIMEIRA_VOLTA))["estado"] == "FECHADA"


def test_o_compromisso_entra_feito_com_a_prova_do_pr():
    compromisso = json.loads(_texto(COMPROMISSO))
    assert compromisso["id"] == "DEV-2026-1109"
    assert compromisso["dono"] == "Engenharia"
    assert compromisso["estado"] == "FEITO"
    assert compromisso["prova"].startswith("PR #")
    assert "DEV-2026-1109" in compromisso["prova"]
