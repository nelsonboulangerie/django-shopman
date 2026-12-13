#!/usr/bin/env python
"""Trava: toda chave de ``runtimeConfig.public`` tem a env ``NUXT_PUBLIC_<CHAVE>`` no spec do alpha.

O Nuxt deriva o nome da env do nome da chave pública: ``public.posUrl`` só escuta
``NUXT_PUBLIC_POS_URL``. Chave com outro nome (ou sem a env no serviço) é ignorada em
silêncio, e o bundle serve o fallback de dev. Foi o incidente de 28/08/2026: a chave
``djangoPublicBaseUrl`` escutava ``NUXT_PUBLIC_DJANGO_PUBLIC_BASE_URL``, que não existia,
e o alpha servia ``http://127.0.0.1:8000`` (relatório da revisão alpha do Gestor, §10).

A regra do dono (triagem das memórias do I10, #5056) ficou sem trava até a #5091. Este
script a roda: lê o ``runtimeConfig.public`` de cada ``surfaces/*/nuxt.config.ts``,
cruza com ``.do/app.alpha-subdomains.yaml`` e reprova a chave sem env no serviço que
serve o app. Para os apps de operador, a env pode ser a do grupo (``NUXT_PUBLIC_X``) ou a
do app (``<APP>__NUXT_PUBLIC_X``), como o ``operator-router`` distribui. A layer
``operator-kit`` não tem serviço próprio: cada chave dela precisa existir no serviço de um
app que usa a layer (a env direta em qualquer serviço de operador, ou o prefixo ``<APP>__``
no serviço daquele app), e as chaves que um app usa são conferidas no serviço desse app.

Só stdlib e PyYAML (o mesmo que o resto de ``scripts/`` usa).

    python scripts/check_nuxt_public_envs.py
    python scripts/check_nuxt_public_envs.py --root <checkout>
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path

try:
    import yaml
except ImportError as exc:  # pragma: no cover - o .venv da raiz tem PyYAML
    print("PyYAML ausente — rode com .venv/bin/python", file=sys.stderr)
    raise SystemExit(2) from exc

ROOT = Path(__file__).resolve().parents[1]
SPEC = Path(".do") / "app.alpha-subdomains.yaml"
LAYER = "operator-kit"

#: Chave pública que não é configuração de deploy, com o motivo. Só entra aqui o que não
#: pode virar env: constante de segurança, valor vazio de propósito ou fonte automática.
EXCECOES = {
    "operatorSessionPath": (
        "constante de segurança: a antessala é a trava de servidor de cada app "
        "(shopman/backstage/station_trust.py), não configuração de deploy"
    ),
    "ifoodHomologationClientId": (
        "vazio em todo ambiente de verdade; só o runtime local de teste da homologação "
        "do iFood preenche"
    ),
    "appVersion": (
        "a fonte é o SOURCE_VERSION que o App Platform injeta; a env "
        "NUXT_PUBLIC_APP_VERSION é override opcional, sem valor fixo no spec"
    ),
}

_USO = (
    re.compile(r"\bpublic\.([A-Za-z_$][\w$]*)\b"),
    re.compile(r"\bpublic\[\s*['\"](.*?)['\"]\s*\]"),
)


def chave_da_env(chave: str) -> str:
    """``djangoBaseUrl`` -> ``NUXT_PUBLIC_DJANGO_BASE_URL`` (a regra do Nuxt)."""
    snake = re.sub(r"[-.]+", "_", re.sub(r"(?<!^)(?=[A-Z])", "_", chave)).upper()
    return f"NUXT_PUBLIC_{snake}"


def _ler_string(texto: str, i: int) -> int:
    """O índice depois da string que abre em ``i`` (aspas simples, duplas ou crase)."""
    aspa = texto[i]
    i += 1
    while i < len(texto):
        if texto[i] == "\\":
            i += 2
            continue
        if texto[i] == aspa:
            return i + 1
        i += 1
    return i


def _sem_comentarios(texto: str) -> str:
    """O mesmo texto com os comentários trocados por espaço (as strings ficam intactas)."""
    saida = list(texto)
    i = 0
    while i < len(texto):
        if texto[i] in "\"'`":
            i = _ler_string(texto, i)
            continue
        if texto.startswith("//", i):
            fim = texto.find("\n", i)
            fim = len(texto) if fim < 0 else fim
            for j in range(i, fim):
                saida[j] = " "
            i = fim
            continue
        if texto.startswith("/*", i):
            fim = texto.find("*/", i + 2)
            fim = len(texto) if fim < 0 else fim + 2
            for j in range(i, fim):
                if saida[j] != "\n":
                    saida[j] = " "
            i = fim
            continue
        i += 1
    return "".join(saida)


def _mascarar(texto: str) -> str:
    """Comentários e o conteúdo das strings viram espaço: a busca acha o código, não o exemplo."""
    limpo = _sem_comentarios(texto)
    saida = list(limpo)
    i = 0
    while i < len(limpo):
        if limpo[i] in "\"'`":
            fim = _ler_string(limpo, i)
            for j in range(i + 1, max(i + 1, fim - 1)):
                if saida[j] != "\n":
                    saida[j] = " "
            i = fim
            continue
        i += 1
    return "".join(saida)


def _pular_espacos(texto: str, i: int) -> int:
    while i < len(texto) and texto[i] in " \t\r\n":
        i += 1
    return i


def _ler_chave(texto: str, i: int) -> tuple[str | None, int]:
    """Lê uma chave em ``i`` (identificador, string ou literal computado) e devolve o fim."""
    if texto[i] in "\"'`":
        fim = _ler_string(texto, i)
        literal = texto[i:fim]
        try:
            return ast.literal_eval(literal), fim
        except (ValueError, SyntaxError):
            return literal[1:-1], fim
    if texto[i] == "[":
        j = _pular_espacos(texto, i + 1)
        if j < len(texto) and texto[j] in "\"'`":
            fim = _ler_string(texto, j)
            literal = texto[j:fim]
            try:
                chave = ast.literal_eval(literal)
            except (ValueError, SyntaxError):
                chave = literal[1:-1]
            j = _pular_espacos(texto, fim)
            if j < len(texto) and texto[j] == "]":
                return chave, j + 1
        return None, i + 1
    if texto[i].isalpha() or texto[i] in "_$":
        fim = i
        while fim < len(texto) and (texto[fim].isalnum() or texto[fim] in "_$"):
            fim += 1
        return texto[i:fim], fim
    return None, i + 1


def _objeto(texto: str, i: int) -> dict[str, int]:
    """As chaves de primeiro nível do objeto que abre antes de ``i``, com o índice do valor."""
    chaves: dict[str, int] = {}
    nivel = 1
    esperando_chave = True
    while i < len(texto):
        caractere = texto[i]
        if esperando_chave and nivel == 1:
            if caractere in " \t\r\n,":
                i += 1
                continue
            if caractere == "}":
                return chaves
            if texto.startswith("...", i):
                esperando_chave = False
                i += 3
                continue
            chave, i = _ler_chave(texto, i)
            if chave is None:
                esperando_chave = False
                continue
            j = _pular_espacos(texto, i)
            if j < len(texto) and texto[j] == ":":
                chaves[str(chave)] = j + 1
                i = j + 1
                esperando_chave = False
                continue
            if j < len(texto) and texto[j] in ",}":
                chaves[str(chave)] = i  # propriedade abreviada
                i = j
                continue
            esperando_chave = False
            continue
        if caractere in "\"'`":
            i = _ler_string(texto, i)
            continue
        if caractere in "{([":
            nivel += 1
            i += 1
            continue
        if caractere in "})]":
            nivel -= 1
            if nivel == 0:
                return chaves
            i += 1
            continue
        if nivel == 1 and caractere == ",":
            esperando_chave = True
            i += 1
            continue
        i += 1
    return chaves


def chaves_publicas(texto: str) -> dict[str, str]:
    """As chaves de primeiro nível de ``runtimeConfig.public``, na ordem do arquivo."""
    limpo = _sem_comentarios(texto)
    runtime = re.search(r"runtimeConfig\s*:\s*\{", _mascarar(texto))
    if runtime is None:
        return {}
    publico = _objeto(limpo, runtime.end()).get("public")
    if publico is None:
        return {}
    publico = _pular_espacos(limpo, publico)
    if not limpo.startswith("{", publico):
        return {}
    return {str(chave): str(chave) for chave in _objeto(limpo, publico + 1)}


def _envs(spec: dict, servico: str) -> set[str]:
    for item in spec.get("services") or []:
        if item.get("name") == servico:
            return {entrada["key"] for entrada in item.get("envs") or [] if entrada.get("key")}
    return set()


def _usada_no_app(pasta: Path, chave: str) -> bool:
    """O app usa ``public.<chave>`` no código? Testes e artefatos de build ficam de fora."""
    for base in ("app", "server"):
        raiz = pasta / base
        if not raiz.is_dir():
            continue
        for arquivo in raiz.rglob("*"):
            if arquivo.suffix not in {".ts", ".vue", ".mjs", ".js"} or arquivo.name == "nuxt.config.ts":
                continue
            if any(parte in {"node_modules", ".nuxt", ".output", "tests", "test", "test-results"} for parte in arquivo.parts):
                continue
            try:
                texto = arquivo.read_text(encoding="utf-8")
            except OSError:
                continue
            for padrao in _USO:
                if any(nome == chave for nome in padrao.findall(texto)):
                    return True
    return False


def _servicos_de_operador(registry: dict) -> set[str]:
    return {
        surface["service"]
        for surface in registry.values()
        if surface.get("deployment") == "digitalocean" and surface.get("uses_operator_kit") and surface.get("service")
    }


def faltantes(root: Path = ROOT) -> list[str]:
    """As chaves públicas sem env no serviço, uma linha por falta."""
    spec = yaml.safe_load((root / SPEC).read_text(encoding="utf-8")) or {}
    registry = json.loads((root / "surfaces" / "registry.json").read_text(encoding="utf-8"))["surfaces"]
    kit = chaves_publicas((root / "surfaces" / LAYER / "nuxt.config.ts").read_text(encoding="utf-8"))
    servicos_kit = _servicos_de_operador(registry)
    envs_por_servico = {servico: _envs(spec, servico) for servico in servicos_kit}
    servico_do_app = {
        identificador: surface["service"]
        for identificador, surface in registry.items()
        if surface.get("deployment") == "digitalocean"
        and surface.get("uses_operator_kit")
        and surface.get("service")
    }
    faltas: list[str] = []

    for identificador, surface in sorted(registry.items()):
        if surface.get("deployment") != "digitalocean" or not surface.get("service"):
            continue
        pasta = root / "surfaces" / surface["dir"]
        config = pasta / "nuxt.config.ts"
        if not config.is_file():
            continue
        chaves = dict(chaves_publicas(config.read_text(encoding="utf-8")))
        for chave in kit:
            if chave not in chaves and _usada_no_app(pasta, chave):
                chaves[chave] = kit[chave]
        envs = _envs(spec, surface["service"])
        prefixo = f"{identificador.upper()}__"
        for chave in chaves:
            if chave in EXCECOES:
                continue
            env = chave_da_env(chave)
            if env not in envs and f"{prefixo}{env}" not in envs:
                faltas.append(
                    f"{surface['dir']} ({surface['service']}): {chave} sem {env} "
                    f"(nem {prefixo}{env}); o Nuxt serve o fallback de dev"
                )

    for chave in kit:
        if chave in EXCECOES:
            continue
        env = chave_da_env(chave)
        direta = any(env in envs for envs in envs_por_servico.values())
        prefixada = any(
            f"{identificador.upper()}__{env}" in envs_por_servico.get(servico, set())
            for identificador, servico in servico_do_app.items()
        )
        if not direta and not prefixada:
            faltas.append(
                f"{LAYER}: {chave} sem {env} no serviço de um app que usa a layer "
                f"({', '.join(sorted(servicos_kit)) or 'nenhum'}); o Nuxt serve o fallback de dev"
            )
    return faltas


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help="checkout a conferir (default: a raiz do repositório)")
    args = parser.parse_args(argv)
    faltas = faltantes(args.root)
    if faltas:
        for falta in faltas:
            print(f"✗ {falta}")
        return 1
    print("✓ toda chave de runtimeConfig.public tem env NUXT_PUBLIC_* no spec do alpha")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
