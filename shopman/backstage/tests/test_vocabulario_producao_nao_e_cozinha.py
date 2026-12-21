"""Produção é Produção; Cozinha é o preparo na hora (dono, 21/12/2026).

    "Toda vez que você fala cozinha, genericamente, confunde! Produção é produção!
    Produção aqui faz os pães, essencialmente. Cozinha é preparo/lanches/kds..."

A Produção faz os pães e o que vai à vitrine em lote: planeja, confirma e finaliza o
lote, lê a ficha, pesa e separa os insumos (Craftsman, o app `production-nuxt`). A
Cozinha é o KDS: as estações de preparo na hora (Cafés, Lanches), o "Enviar à cozinha"
do PDV, o "Pronto" e o Painel de retirada. `workstation_vocabulary.py` já separava os
dois postos ("Estação da Cozinha" e "Sala da Produção"); a prosa dos módulos de
produção é que dizia "a Cozinha" para quem produz, e quem lê o vizinho repete.

Alcance: todo ``.py`` de ``shopman/`` e ``config/`` cujo caminho é do domínio de
produção (``production``, ``producao``, ``recipe``, ``craft``, ``work_order``,
``mise_en_place``), teste incluído (prosa de teste é prosa), mais os testes de produção
que o nome não entrega (``EXTRA``). Migração aplicada fica fora, porque é história. O
Core (``packages/``) fica fora: o "fator de correção da cozinha" do Craftsman é o
termo da gastronomia, não o nome de quem produz.

A trava recusa; não escreve a troca. Quem produz é "a Produção" ou "quem produz"; a
bancada é "a bancada". Regra completa em ``docs/reference/suite-vocabulary.md`` §1. A
irmã do app: ``surfaces/production-nuxt/tests/productionIsNotKitchen.test.ts``.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]

SELF = "shopman/backstage/tests/test_vocabulario_producao_nao_e_cozinha.py"

DOMAIN = re.compile(r"production|producao|recipe|craft|work_?order|mise_en_place")

#: Testes de produção que o nome do arquivo não entrega.
EXTRA = (
    "shopman/backstage/tests/test_erros_em_portugues.py",
    "shopman/backstage/tests/test_falta_de_insumo_com_saida.py",
    "shopman/backstage/tests/test_solicitar_ao_compras.py",
)

#: Onde a palavra é CERTA dentro do alcance. Lista nominal de propósito: a exceção que
#: cresce sem ninguém olhar é como a regra morre. (arquivo, trecho exato, porquê).
ALLOWED = (
    (
        "shopman/backstage/tests/test_recipe_book_access_personas.py",
        'PRODUCTION_GROUP = "Cozinha"',
        "o nome do grupo no descritor da Nelson é dado; trocá-lo é decisão do dono (DEV-2026-1464)",
    ),
    (
        "shopman/backstage/tests/test_solicitar_ao_compras.py",
        "\"A Cozinha também vê 'Pedir no Compras'.",
        "citação literal do dono (26/11/2026); a fala dele não se reescreve",
    ),
)


def _scope() -> list[str]:
    # Varre o disco, não o git: o aceite roda também num checkout sem `.git`.
    in_domain = [
        path.relative_to(REPO).as_posix()
        for root in ("shopman", "config")
        for path in (REPO / root).rglob("*.py")
        if "/migrations/" not in path.as_posix() and DOMAIN.search(path.relative_to(REPO).as_posix())
    ]
    return sorted((set(in_domain) | set(EXTRA)) - {SELF})


def test_o_alcance_pega_o_dominio_de_producao():
    scope = _scope()
    for expected in (
        "shopman/backstage/projections/production.py",
        "shopman/backstage/projections/recipe_book.py",
        "shopman/backstage/api/recipe_book.py",
        "shopman/shop/handlers/production_alerts.py",
        *EXTRA,
    ):
        assert expected in scope, expected
    assert len(scope) > 100, len(scope)


def test_a_producao_nao_se_chama_cozinha():
    hits = []
    for rel in _scope():
        for number, line in enumerate((REPO / rel).read_text(encoding="utf-8").splitlines(), start=1):
            if "cozinha" not in line.lower():
                continue
            if any(rel == file and text in line for file, text, _why in ALLOWED):
                continue
            hits.append(f"{rel}:{number}: {line.strip()}")
    assert hits == [], "Produção é Produção; Cozinha é o KDS:\n" + "\n".join(hits)


def test_cada_excecao_ainda_existe():
    for rel, text, why in ALLOWED:
        assert text in (REPO / rel).read_text(encoding="utf-8"), f"{rel}: {why}"
