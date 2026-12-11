"""Aceite do reparo das duas lacunas da auditoria #4127 na ficha DEV-2026-192.

A auditoria do PR #4126, na árvore 01df4bfb21b6, mediu duas lacunas na ficha FECHADA
DEV-2026-192 (a busca do cardápio que casa o nome como o cliente ouve):

1. a ficha não decidia que fato registra a busca, então não se mede se a regra
   recupera demanda ou produz falso positivo;
2. o aceite não tinha caso que exigisse distância 2 depois de dobrar a palavra, então
   uma implementação com distância máxima 1 passaria.

A lacuna 2 já está coberta no `origin/main` pelo caso `aabcdefghij / abxdeyghij`
(`tests/menuPresentation.test.ts:305`) e pela régua que usa 2 a partir de 9 letras
depois de dobrar; o teste fica como trava. A lacuna 1 é real e é desenho novo do
WP-OK-K3b (#3917), que nasce depois do WP-OK-K1 (#3913) e cujo pronto é o B.I. ler a
procura perdida. O Chefe decidiu em 07/12/2026 que a #4127 fecha pelo PR que entregar
esse fato; esta frente de reparo não o entrega e a #4127 segue aberta.

A ficha auditada não é reescrita (#4991): a decisão vive na ficha DEV-2026-1099 e
neste aceite. No `main` de antes este arquivo falha por `AssertionError` porque a ficha
do reparo ainda não existe; no PR, passa. Não toca rede, banco nem browser.
"""

from __future__ import annotations

import json
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1099.md"
FICHA_AUDITADA = RAIZ / "docs/frentes/DEV-2026-192.md"
COMPROMISSO = RAIZ / "docs/coordination/commitments/DEV-2026-1099.json"
MENU = RAIZ / "surfaces/storefront-nuxt/app/presentation/menu.ts"
TESTE_MENU = RAIZ / "surfaces/storefront-nuxt/tests/menuPresentation.test.ts"
ACEITE = "docs/tests/test_lacunas_4127.py"


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def test_a_ficha_do_reparo_entra_fechada_no_trilho_rapido():
    dado = _cabecalho(_texto(FICHA))
    assert dado["id"] == "DEV-2026-1099"
    assert dado["tipo"] == "reparo"
    assert dado["trilho"] == "rapido"
    assert dado["estado"] == "FECHADA"
    assert dado["aceite"] == [ACEITE]
    assert len(dado["tarefas"]) == 1
    assert dado["tarefas"][0]["papel"] == "execucao"
    assert ACEITE in dado["tarefas"][0]["pode_tocar"]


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

    # O caminho da busca não pode ser desligado no topo: a assinatura e o corpo inteiro
    # de `searchTextMatches` ficam presos, inclusive a delegação para os tokens.
    assert (
        "export function searchTextMatches (search: string, text: string): boolean {\n"
        "  const needle = normalizeSearchText(search)\n"
        "  if (!needle) return true\n"
        "  const haystack = normalizeSearchText(text)\n"
        "  if (haystack.includes(needle)) return true\n"
        "  return allSearchTokensMatchText(searchTokens(needle), haystack)\n"
        "}"
    ) in menu


def test_lacuna_1_o_fato_da_busca_e_desenho_novo_do_k3b_e_a_4127_segue_aberta():
    ficha = _texto(FICHA)
    auditada = _texto(FICHA_AUDITADA)

    # A ficha auditada não é reescrita (#4991): continua FECHADA, com as três provas
    # e o mesmo aceite.
    cabecalho = _cabecalho(auditada)
    assert cabecalho["estado"] == "FECHADA"
    assert len(cabecalho["provas"]) == 3
    assert cabecalho["aceite"] == ["surfaces/storefront-nuxt/tests/menuPresentation.test.ts"]
    assert "a busca casa o texto na tela do cliente e não grava fato" in auditada

    # O fato que mede a lacuna 1 é desenho novo, não conserto: nasce no WP-OK-K3b
    # (#3917), depois do K1 (#3913), para o fato nascer com o envelope.
    assert "#3917" in ficha
    assert "#3913" in ficha
    assert "A #4127 segue aberta" in ficha


def test_o_compromisso_entra_feito_com_a_prova_do_pr():
    compromisso = json.loads(_texto(COMPROMISSO))
    assert compromisso["id"] == "DEV-2026-1099"
    assert compromisso["estado"] == "FEITO"
    assert "PR #" in compromisso["prova"]
