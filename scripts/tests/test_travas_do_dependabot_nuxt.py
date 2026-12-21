"""DEV-2026-1162: o lote Nuxt/build/actions do Dependabot (#4863, #4737, #4736 e #4734) fica aplicado.

Os quatro PRs mexem em `surfaces/*/package.json`, nos lockfiles ao lado deles e num passo de workflow, e
seguiam abertos com as versões velhas no `main`. Este teste lê os mesmos arquivos que o Dependabot altera,
sem rede e sem instalar nada: cada pacote do lote precisa estar na versão do PR ou acima, em toda superfície
que o declara, e o lock de cada superfície precisa satisfazer a faixa declarada. O `actions/upload-artifact`
fica na v7 em todos os workflows, como os outros passos do repositório já usam.

O lote revisado é o dos quatro PRs juntos. O `operator-router` entra no `eslint` e no `globals` para a
faixa continuar a mesma nas 13 superfícies; ele não está na cadência do Dependabot, mas compartilha as
duas ferramentas de lint com os irmãos. O `js-yaml` e o `@cloudflare/workers-types` são `overrides` e
dependência de `status-nuxt`; o teste os cobre para o lote não voltar pela metade.

O `reka-ui` 2.12.0 do #4863 segue segurado por defeito medido. `LOTE_SEGURADO` é o teto dele, para o
aceite reprovar se ele voltar sozinho sem a issue que o destrava. O `reka-ui` só sobe junto com o `@nuxt/ui`: o 4.13.1 e o 4.13.2 fixam `reka-ui` 2.11.0 exato, e a
2.12.0 ao lado deles vira uma segunda cópia da biblioteca (#5118).

O `tailwind-merge` 3.7.3 era o terceiro segurado e entrou com a DEV-2026-1175 (#5119): o operator-kit passou a
desfazer o `truncate` pela cascata (`WRAP_TEXT`), sem depender do merge para tirá-lo da lista de classes.

DEV-2026-1167 junta o lote de 14/12: o #5126 (`@nuxt/test-utils` 4.5.0 em 11 superfícies), o #5127 (`@nuxt/ui`
4.13.2 no operator-kit) e 8 das 11 atualizações do #5124 (`build-tooling`). Os segurados daquele dia seguiram fora pelo
mesmo motivo de antes, e o #5124 fica aberto com eles.

DEV-2026-1194 sobe o nuxt para 4.7.1 (#3726), com o `@nuxt/kit` e o `@nuxt/schema` que os `overrides`
prendem, e solta o `@nuxtjs/color-mode` 4.2.0 do #5172, que pede o `@nuxt/kit` 4.7. O nuxt 4.7 estava segurado
porque o SSR do cardápio perdia o fallback no Server-Timing e no log: o `useRequestFetch()` deixou de ser o
`event.$fetch` que o plugin de observação trocava, e a loja passou a pedir o fetch observado
(`useStorefrontRequestFetch`).

DEV-2026-1359 absorve o #5186 (`build-tooling`) sem o `reka-ui`: o `eslint` 10.17.0 nas 13 superfícies, com o
`operator-router` junto, e o `@cloudflare/workers-types` do `status-nuxt`. O `@nuxt/ui` 4.13.3, o último publicado
em 17/12, ainda declara `reka-ui` 2.11.0 exato, então o teto segue (#5118).

DEV-2026-1472 junta a ronda de 21/12: o #5571 (`@vitejs/plugin-vue` 6.1.2 nas 12 superfícies), o #5572 (`@nuxt/ui` 4.13.3 no
operator-kit) e 11 das 12 atualizações do #5576 (`build-tooling`). O `@nuxt/ui` 4.13.3 ainda declara `reka-ui` 2.11.0
exato, então o `reka-ui` 2.12.0 do #5576 segue no teto (#5118).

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
    "@cloudflare/workers-types": "5.20261217.1",
    "@iconify-json/lucide": "1.2.168",
    "@iconify-json/tabler": "1.2.52",
    "@iconify/collections": "1.0.779",
    "@nuxtjs/color-mode": "4.2.0",
    "@internationalized/number": "3.6.10",
    "@nuxt/icon": "2.6.5",
    "@nuxt/kit": "4.7.1",
    "@nuxt/test-utils": "4.5.0",
    "@nuxt/ui": "4.13.3",
    "@types/google.maps": "3.67.1",
    "@vitejs/plugin-vue": "6.1.2",
    "eslint": "10.17.0",
    "eslint-config-prettier": "10.2.0",
    "eslint-plugin-vue": "10.13.0",
    "globals": "17.15.0",
    "motion-v": "2.14.1",
    "nuxt": "4.7.1",
    "prettier": "3.10.3",
    "sharp": "0.35.6",
    "tailwind-merge": "3.7.3",
    "typescript-eslint": "8.76.0",
    "vue": "3.5.48",
    "vue-eslint-parser": "10.5.1",
    "vue-router": "5.7.5",
    "vue-sonner": "2.1.0",
    "vue-tsc": "3.4.3",
    "tw-animate-css": "1.5.0",
}

# `overrides` que o #4863 subiu junto; o lock do pacote é transitivo, então a faixa é a prova do lote.
LOTE_OVERRIDES = {"js-yaml": "4.3.3", "@nuxt/kit": "4.7.1", "@nuxt/schema": "4.7.1"}

# O teto de cada pacote que o lote NÃO absorveu por defeito medido. Só sobe quando a issue que o segura fechar.
LOTE_SEGURADO = {
    "reka-ui": "2.11.0",
}

# As 11 superfícies com `@nuxt/test-utils`: as 10 com tela própria e o `operator-kit`.
APPS_COM_TESTE = frozenset({
    "bi-nuxt", "hub-nuxt", "kds-nuxt", "kitchensink-nuxt", "marketing-nuxt", "operator-kit", "orders-nuxt",
    "pos-nuxt", "production-nuxt", "purchase-nuxt", "storefront-nuxt",
})

# Pacotes cuja contagem de declarantes é parte do contrato do lote: um app que perde a declaração reprova.
DECLARANTES = {
    "@nuxt/icon": {
        "bi-nuxt", "hub-nuxt", "kds-nuxt", "kitchensink-nuxt", "marketing-nuxt", "orders-nuxt",
        "pos-nuxt", "production-nuxt", "purchase-nuxt", "status-nuxt", "storefront-nuxt",
    },
    "@vitejs/plugin-vue": {"bi-nuxt", "marketing-nuxt", "purchase-nuxt"},
    "tailwind-merge": {
        "bi-nuxt", "hub-nuxt", "kds-nuxt", "kitchensink-nuxt", "marketing-nuxt", "operator-kit", "orders-nuxt",
        "pos-nuxt", "production-nuxt", "purchase-nuxt", "storefront-nuxt",
    },
    # DEV-2026-1167: os declarantes de cada pacote do lote de 14/12, como estavam no #5124, #5126 e #5127.
    "@nuxt/test-utils": APPS_COM_TESTE,
    "vue-sonner": APPS_COM_TESTE,
    "motion-v": APPS_COM_TESTE - {"operator-kit"},
    "vue-router": (APPS_COM_TESTE - {"operator-kit"}) | {"status-nuxt"},
    "eslint-config-prettier": APPS_COM_TESTE | {"operator-router", "status-nuxt"},
    # DEV-2026-1359: o eslint nas 13 superfícies, o operator-router junto (uma versão só entre os irmãos).
    "eslint": APPS_COM_TESTE | {"operator-router", "status-nuxt"},
    "@nuxt/ui": {"operator-kit"},
    "@iconify-json/tabler": {"operator-kit"},
    "@iconify/collections": {"operator-kit"},
    "typescript-eslint": {"operator-kit"},
    "@cloudflare/workers-types": {"status-nuxt"},
    # DEV-2026-1194: o nuxt nas 12 superfícies Nuxt, e o color-mode nas 10 com tela própria.
    "nuxt": APPS_COM_TESTE | {"status-nuxt"},
    "@nuxtjs/color-mode": APPS_COM_TESTE - {"operator-kit"},
}


def _manifestos() -> list[Path]:
    return sorted((ROOT / "surfaces").glob("*/package.json"))


def _dado(caminho: Path) -> dict:
    assert isinstance(dado := json.loads(caminho.read_text(encoding="utf-8")), dict), f"{caminho} não é um objeto"
    return dado


def _versao(faixa: object) -> Version:
    assert isinstance(faixa, str) and faixa, f"faixa de versão vazia ou que não é texto: {faixa!r}"
    return Version(faixa.strip().lstrip("^~=v"))


def _satisfaz(faixa: str, versao: str) -> bool:
    """A versão travada cabe na faixa do npm. Cobre o `^`, o `~` e o pino exato que o lote usa."""
    texto = faixa.strip()
    alvo = Version(versao)
    if texto.startswith("^"):
        base = Version(texto[1:])
        if base.major:
            return alvo >= base and alvo.major == base.major
        if base.minor:
            return alvo >= base and alvo.major == 0 and alvo.minor == base.minor
        return alvo == base
    if texto.startswith("~"):
        base = Version(texto[1:])
        return alvo >= base and (alvo.major, alvo.minor) == (base.major, base.minor)
    return alvo == Version(texto)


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
    esperados = DECLARANTES.get(nome)
    if esperados is not None:
        assert set(faixas) == esperados, f"{nome} saiu de {sorted(esperados)}: {sorted(faixas)}"
    antigas = {app: faixa for app, faixa in faixas.items() if _versao(faixa) < minimo}
    assert not antigas, (
        f"{nome} abaixo do lote Nuxt do Dependabot (#4863, #4737, #4736, #5124, #5126, #5127, #5153, #5172, #3726, #5186, #5571, #5572, #5576): {antigas}; "
        f"o lote fixa {versao} ou maior"
    )
    travadas = {app: _travada(ROOT / "surfaces" / app / "package.json", nome) for app in faixas}
    antigas = {app: travada for app, travada in travadas.items() if Version(travada) < minimo}
    assert not antigas, f"o lock de {nome} ficou abaixo do lote ({versao}): {antigas}"
    assert len(set(travadas.values())) == 1, f"{nome} tem versões travadas diferentes entre superfícies: {travadas}"
    fora_da_faixa = {app: travada for app, travada in travadas.items() if not _satisfaz(faixas[app], travada)}
    assert not fora_da_faixa, f"o lock de {nome} não cabe na faixa declarada: {fora_da_faixa}"


@pytest.mark.parametrize(("nome", "versao"), sorted(LOTE_OVERRIDES.items()))
def test_override_do_lote_nuxt_esta_aplicado(nome, versao):
    achados = {}
    for caminho in _manifestos():
        faixa = (_dado(caminho).get("overrides") or {}).get(nome)
        if faixa is not None:
            achados[caminho.parent.name] = faixa
    assert achados, f"{nome} não é override de nenhuma superfície"
    antigas = {app: faixa for app, faixa in achados.items() if _versao(faixa) < Version(versao)}
    assert not antigas, f"{nome} abaixo do lote Nuxt do Dependabot (#4863, #3726): {antigas}; o lote fixa {versao}"


@pytest.mark.parametrize(("nome", "teto"), sorted(LOTE_SEGURADO.items()))
def test_pacote_segurado_do_lote_nuxt_nao_sobe(nome, teto):
    limite = Version(teto)
    faixas = {}
    for caminho in _manifestos():
        dados = _dado(caminho)
        for campo in ("dependencies", "devDependencies"):
            faixa = (dados.get(campo) or {}).get(nome)
            if faixa is not None:
                faixas[caminho.parent.name] = faixa
    assert faixas, f"{nome} não é declarado por nenhuma superfície"
    altas = {app: faixa for app, faixa in faixas.items() if _versao(faixa) > limite}
    assert not altas, f"{nome} passou do teto segurado ({teto}): {altas}"
    travadas = {app: _travada(ROOT / "surfaces" / app / "package.json", nome) for app in faixas}
    altas = {app: travada for app, travada in travadas.items() if Version(travada) > limite}
    assert not altas, f"o lock de {nome} passou do teto segurado ({teto}): {altas}"


# DEV-2026-1359: o piso de cada linha de um pacote transitivo que o Dependabot subiu só no lock (#5347, #5348 e
# #5349). Toda cópia travada da mesma linha major, aninhada ou não, fica no piso ou acima.
# DEV-2026-1472: o #5571 sobe o `@vitejs/plugin-vue` para 6.1.2 nos 12 locks, e só 3 superfícies o declaram; nas outras 9
# ele vem pelo nuxt, e o piso transitivo é o que as cobre.
LOTE_TRANSITIVO = {"semver": "6.3.2", "@vitejs/plugin-vue": "6.1.2"}
# Os locks que travam o transitivo, quando isso é parte do contrato: um lock que o perde reprova.
LOCKS_DO_TRANSITIVO = {"@vitejs/plugin-vue": APPS_COM_TESTE | {"status-nuxt"}}


@pytest.mark.parametrize(("nome", "piso"), sorted(LOTE_TRANSITIVO.items()))
def test_transitivo_do_lote_nuxt_nao_volta(nome, piso):
    minimo = Version(piso)
    achadas, antigas, locks = 0, {}, set()
    for caminho in _manifestos():
        lock = json.loads((caminho.parent / "package-lock.json").read_text(encoding="utf-8"))
        for chave, pacote in (lock.get("packages") or {}).items():
            if chave.rsplit("node_modules/", 1)[-1] != nome or not (versao := (pacote or {}).get("version")):
                continue
            if Version(versao).major != minimo.major:
                continue
            achadas += 1
            locks.add(caminho.parent.name)
            if Version(versao) < minimo:
                antigas[f"{caminho.parent.name}:{chave}"] = versao
    assert achadas, f"nenhum lock trava {nome} {minimo.major}.x: o piso não exercita nada"
    assert not antigas, f"{nome} {minimo.major}.x abaixo do piso {piso}: {antigas}"
    esperados = LOCKS_DO_TRANSITIVO.get(nome)
    if esperados is not None:
        assert locks == esperados, f"{nome} {minimo.major}.x saiu dos locks {sorted(esperados - locks)} ou entrou em {sorted(locks - esperados)}"


def _usos_de_upload(workflow: Path) -> list[str]:
    usos = []
    for linha in workflow.read_text(encoding="utf-8").splitlines():
        codigo = linha.split("#", 1)[0].strip()
        if re.match(r"uses:\s*actions/upload-artifact@", codigo):
            usos.append(codigo)
    return usos


def test_upload_artifact_do_lote_esta_na_versao_7():
    usos = [(workflow.name, uso) for workflow in sorted((ROOT / ".github" / "workflows").glob("*.yml"))
            for uso in _usos_de_upload(workflow)]
    assert usos, "nenhum workflow usa actions/upload-artifact"
    antigos = [(nome, uso) for nome, uso in usos if not re.fullmatch(r"uses:\s*actions/upload-artifact@v7", uso)]
    assert not antigos, f"actions/upload-artifact fora da v7: {antigos}"
    preflight = _usos_de_upload(ROOT / ".github" / "workflows" / "preflight-nuvem.yml")
    assert preflight == ["uses: actions/upload-artifact@v7"], (
        f"o preflight da nuvem não publica a evidência com um passo executável na v7: {preflight}"
    )
