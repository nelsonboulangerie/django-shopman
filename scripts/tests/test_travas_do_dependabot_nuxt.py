"""DEV-2026-1162: o lote Nuxt/build/actions do Dependabot (#4863, #4737, #4736 e #4734) fica aplicado.

Os quatro PRs mexem em `surfaces/*/package.json`, nos lockfiles ao lado deles e num passo de workflow, e
seguiam abertos com as versões velhas no `main`. Este teste lê os mesmos arquivos que o Dependabot altera,
sem rede e sem instalar nada: cada pacote do lote precisa estar na versão do PR ou acima, em toda superfície
que o declara, e o lock de cada superfície precisa concordar com a faixa. O `actions/upload-artifact` fica
na v7 em todos os workflows, como os outros passos do repositório já usam.

O lote revisado é o dos quatro PRs juntos. O `operator-router` entra no `eslint` e no `globals` para a
faixa continuar a mesma nas 13 superfícies; ele não está na cadência do Dependabot, mas compartilha as
duas ferramentas de lint com os irmãos. O `js-yaml` e o `@cloudflare/workers-types` são `overrides` e
dependência de `status-nuxt`; o teste os cobre para o lote não voltar pela metade.

Roda com ``-p no:django``, como os outros testes de ``scripts/``.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from packaging.version import Version

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda.
EXERCISES = ("surfaces/*/package.json", "surfaces/*/package-lock.json", ".github/workflows/*.yml")

ROOT = Path(__file__).resolve().parents[2]

# A menor versão revisada de cada pacote do lote. Igual ou acima passa: um Dependabot futuro que suba o
# pacote em todas as superfícies de uma vez não precisa reescrever esta lista.
LOTE_NUXT = {
    "@cloudflare/workers-types": "5.20261203.1",
    "@iconify-json/lucide": "1.2.165",
    "@iconify-json/tabler": "1.2.49",
    "@iconify/collections": "1.0.775",
    "@internationalized/number": "3.6.10",
    "@nuxt/icon": "2.6.5",
    "@nuxtjs/color-mode": "4.2.0",
    "@types/google.maps": "3.67.1",
    "@vitejs/plugin-vue": "6.1.1",
    "eslint": "10.16.0",
    "eslint-plugin-vue": "10.13.0",
    "globals": "17.15.0",
    "prettier": "3.10.2",
    "reka-ui": "2.12.0",
    "sharp": "0.35.6",
    "tailwind-merge": "3.7.3",
    "vue": "3.5.47",
    "vue-eslint-parser": "10.5.1",
    "vue-router": "5.6.1",
    "vue-tsc": "3.4.1",
}

# `overrides` que o #4863 subiu junto; o lock do pacote é transitivo, então a faixa é a prova do lote.
LOTE_OVERRIDES = {"js-yaml": "4.3.3"}


def _manifestos() -> list[Path]:
    return sorted((ROOT / "surfaces").glob("*/package.json"))


def _dado(caminho: Path) -> dict:
    assert isinstance(dado := json.loads(caminho.read_text(encoding="utf-8")), dict), f"{caminho} não é um objeto"
    return dado


def _versao(faixa: object) -> Version:
    assert isinstance(faixa, str) and faixa, f"faixa de versão vazia ou que não é texto: {faixa!r}"
    return Version(faixa.strip().lstrip("^~=v"))


def _travada(caminho: Path, nome: str) -> str:
    lock = json.loads((caminho.parent / "package-lock.json").read_text(encoding="utf-8"))
    pacote = (lock.get("packages") or {}).get(f"node_modules/{nome}") or {}
    versao = pacote.get("version")
    assert versao, f"{caminho.parent.name}: {nome} não está travado no package-lock.json"
    return versao


@pytest.mark.parametrize(("nome", "versao"), sorted(LOTE_NUXT.items()))
def test_pacote_do_lote_nuxt_esta_aplicado(nome, versao):
    minimo = Version(versao)
    faixas = {}
    for caminho in _manifestos():
        dados = _dado(caminho)
        for campo in ("dependencies", "devDependencies"):
            faixa = (dados.get(campo) or {}).get(nome)
            if faixa is not None:
                faixas[caminho.parent.name] = faixa
    assert faixas, f"{nome} não é declarado por nenhuma superfície"
    antigas = {app: faixa for app, faixa in faixas.items() if _versao(faixa) < minimo}
    assert not antigas, (
        f"{nome} abaixo do lote Nuxt do Dependabot (#4863, #4737, #4736): {antigas}; o lote fixa {versao} ou maior"
    )
    travadas = {app: _travada(ROOT / "surfaces" / app / "package.json", nome) for app in faixas}
    antigas = {app: travada for app, travada in travadas.items() if Version(travada) < minimo}
    assert not antigas, f"o lock de {nome} ficou abaixo do lote ({versao}): {antigas}"
    assert len(set(travadas.values())) == 1, f"{nome} tem versões travadas diferentes entre superfícies: {travadas}"


@pytest.mark.parametrize(("nome", "versao"), sorted(LOTE_OVERRIDES.items()))
def test_override_do_lote_nuxt_esta_aplicado(nome, versao):
    achados = {}
    for caminho in _manifestos():
        faixa = (_dado(caminho).get("overrides") or {}).get(nome)
        if faixa is not None:
            achados[caminho.parent.name] = faixa
    assert achados, f"{nome} não é override de nenhuma superfície"
    antigas = {app: faixa for app, faixa in achados.items() if _versao(faixa) < Version(versao)}
    assert not antigas, f"{nome} abaixo do lote Nuxt do Dependabot (#4863): {antigas}; o lote fixa {versao}"


def test_upload_artifact_do_lote_esta_na_versao_7():
    usos = []
    for workflow in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        for linha in workflow.read_text(encoding="utf-8").splitlines():
            if "actions/upload-artifact@" in linha:
                usos.append((workflow.name, linha.strip()))
    assert usos, "nenhum workflow usa actions/upload-artifact"
    antigos = [(nome, linha) for nome, linha in usos if not re.search(r"actions/upload-artifact@v7\b", linha)]
    assert not antigos, f"actions/upload-artifact fora da v7: {antigos}"
    preflight = (ROOT / ".github" / "workflows" / "preflight-nuvem.yml").read_text(encoding="utf-8")
    assert "actions/upload-artifact@v7" in preflight, "o preflight da nuvem não publica a evidência na v7"
