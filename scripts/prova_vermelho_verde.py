#!/usr/bin/env python3
"""Prova vermelho-verde do trilho rápido (DEV-2026-308), no PR, pela CI.

O PR de trilho rápido traz a ficha (`"trilho": "rapido"`), o teste de aceite e o código juntos. A prova de que o
aceite mostra o defeito e de que o código o conserta é da máquina, não de quem escreveu:

- no HEAD do PR, cada aceite da ficha PASSA (pytest sai 0, ao menos um teste, nenhum pulado);
- no main de antes (a base: na CI, o primeiro pai do merge do PR), com só os arquivos de aceite trazidos do HEAD,
  cada aceite FALHA por assertion (pytest sai 1, ao menos uma falha, toda falha termina em `AssertionError`, nenhum
  erro). Erro de coleta, de import ou de fixture não é prova: é vermelho por outro motivo.

O aceite de superfície (`surfaces/<app>/…/*.test.ts`) roda pelo vitest da própria superfície, com a mesma régua: o
JUnit dele dá o tipo de cada falha (`expect` falha com `AssertionError`). As dependências são as do HEAD (`npm ci`
na superfície e na layer `operator-kit` que ela estende); a árvore da base as pega emprestadas por link, então um
PR que muda `package.json` prova o aceite contra o main de antes com as dependências novas.

Substitui o PR separado do `pendente_` e a regra "quem escreve o aceite não conserta" (esquema §3.4), só no trilho
rápido e só sem a tag `go-live-v1`. PR sem ficha de trilho rápido: nada a provar, sai 0.

    PR_NUMBER=<n> PR_BASE_SHA=<sha> python3 scripts/prova_vermelho_verde.py   # a CI (runtime-gate.yml, Quality)
    python3 scripts/prova_vermelho_verde.py --base origin/main --corpo corpo.md   # local, contra o merge-base

Saída 0: provado ou nada a provar; 1: a prova falhou (uma linha por aceite); 2: erro de uso ou de ambiente.
"""
from __future__ import annotations

import argparse
import contextlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_commitments import _esquerda, pr_do_ambiente, pr_files, rapidas_do_pr, refs_citadas  # noqa: E402
from check_frentes import ACEITE_VITEST, carregar_frentes, trilho_rapido_vigente  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
LIMITE = 900  # segundos por rodada de pytest ou vitest
LAYER = "operator-kit"  # a layer Nuxt que os apps de operador estendem (`extends: ["../operator-kit"]`)
TIPO_DA_FALHA = re.compile(r":\d+: ([A-Za-z_][\w.]*)\s*\Z")  # a última linha do traceback longo: `arq.py:9: AssertionError`


class Ambiente(Exception):
    """O que impede a prova de rodar (worktree, make): saída 2, nunca verde."""


def superficie(aceite: str) -> str | None:
    """O app de `surfaces/` cujo vitest roda o aceite, ou None (aceite pytest)."""
    return aceite.split("/")[1] if ACEITE_VITEST.match(aceite) else None


def pastas_node(raiz: Path, app: str) -> list[Path]:
    """Onde o vitest do app resolve módulos: a layer que ele estende (se estende) e o próprio app."""
    pasta = raiz / "surfaces" / app
    config = pasta / "nuxt.config.ts"
    estende = app != LAYER and config.is_file() and f"../{LAYER}" in config.read_text(encoding="utf-8")
    return [raiz / "surfaces" / LAYER, pasta] if estende else [pasta]


def instalar(raiz: Path, app: str, run=subprocess.run) -> None:
    """`npm ci` onde falta `node_modules` (na CI, sempre; local, só o que não está instalado)."""
    for pasta in pastas_node(raiz, app):
        if (pasta / "node_modules").is_dir():
            continue
        proc = run(["npm", "ci", "--no-audit", "--no-fund"], cwd=pasta, capture_output=True, text=True, timeout=LIMITE)
        if proc.returncode:
            raise Ambiente(f"npm ci em {pasta.relative_to(raiz)} saiu com {proc.returncode}: {proc.stderr.strip()[-300:]}")


def emprestar(velha: Path, root: Path, app: str, run=subprocess.run) -> None:
    """A árvore da base usa o `node_modules` do HEAD, por hardlink DENTRO da base.

    O link simbólico para fora da raiz quebrava o runtime do `@nuxt/test-utils`
    (`/@fs/...` fora de `server.fs.allow`) e o aceite de componente morria por
    ambiente, não por assertion. O hardlink mantém a base autocontida e barata.
    """
    for pasta in pastas_node(root, app):
        destino = velha / pasta.relative_to(root) / "node_modules"
        if not destino.exists() and destino.parent.is_dir():
            proc = run(["cp", "-al", str(pasta / "node_modules"), str(destino)], capture_output=True, text=True)
            if proc.returncode:
                raise Ambiente(f"cp -al de {pasta / 'node_modules'} para {destino} saiu com {proc.returncode}: {proc.stderr.strip()[-300:]}")


def preparar_nuxt(raiz: Path, app: str, run=subprocess.run) -> None:
    """Gera o `.nuxt` da superfície quando ele falta, antes do vitest.

    O `vitest.config` do storefront importa `@nuxt/test-utils/config` e o prepare
    acontece ao carregar a config; o de orders/production não, e o `git worktree add`
    da base não traz o `.nuxt` (ignorado). Sem ele o oxc falha no tsconfig antes de
    qualquer assertion, e a prova mediria o ambiente, não o defeito.
    """
    pasta = raiz / "surfaces" / app
    if not (pasta / "nuxt.config.ts").is_file() or (pasta / ".nuxt").is_dir():
        return
    proc = run(
        ["npx", "--no-install", "nuxt", "prepare"],
        cwd=pasta,
        env={**os.environ, "NUXT_SHOPMAN_ENVIRONMENT": "development"},
        capture_output=True,
        text=True,
        timeout=LIMITE,
    )
    if proc.returncode:
        raise Ambiente(f"nuxt prepare em {pasta.relative_to(raiz)} saiu com {proc.returncode}: {proc.stderr.strip()[-300:]}")


def comando(aceite: str) -> tuple[list[str], dict[str, str]]:
    """O pytest do aceite, igual nos dois lados. `scripts/tests` roda como a CI o roda, sem plugin de terceiro."""
    cmd = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", "-rfE"]
    if aceite.startswith("scripts/tests/"):
        return [*cmd, "-p", "no:django", "-W", "ignore::pytest.PytestConfigWarning"], {"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
    return cmd, {}


def pythonpath(raiz: Path, run=subprocess.run) -> str:
    """O PYTHONPATH do `make test` daquela árvore (`make pythonpath`): o código dela na frente do da `.venv`."""
    proc = run(["make", "-s", "--no-print-directory", "-C", str(raiz), "pythonpath"], capture_output=True, text=True, timeout=60)
    if proc.returncode or not proc.stdout.strip():
        raise Ambiente(f"`make pythonpath` em {raiz} saiu com {proc.returncode}: {proc.stderr.strip()[-300:]}")
    return proc.stdout.strip().splitlines()[-1]


def resultado(xml: Path) -> dict:
    """Contagens e o tipo de cada falha, do JUnit do pytest ou do vitest (vazio se ele não foi escrito).

    O vitest escreve o tipo no atributo `type` da falha; o pytest, na última linha do traceback."""
    try:
        raiz = ET.parse(xml).getroot()
    except (OSError, ET.ParseError):
        return {"testes": 0, "falhas": [], "erros": 0, "pulados": 0}
    suites = [raiz] if raiz.tag == "testsuite" else list(raiz.iter("testsuite"))
    falhas = []
    for caso in (c for s in suites for c in s.iter("testcase")):
        for falha in caso.findall("failure"):
            achou = TIPO_DA_FALHA.search((falha.text or "").rstrip())
            falhas.append(falha.get("type") or (achou.group(1) if achou else (falha.get("message") or "?").split(":")[0]))
    soma = lambda campo: sum(int(s.get(campo, 0) or 0) for s in suites)  # noqa: E731
    return {"testes": soma("tests"), "falhas": falhas, "erros": soma("errors"), "pulados": soma("skipped")}


def rodar(raiz: Path, aceite: str, run=subprocess.run) -> tuple[int, dict, str]:
    """(saída do pytest ou do vitest, resultado do JUnit, fim da saída) do aceite rodado na árvore `raiz`."""
    app = superficie(aceite)
    with tempfile.TemporaryDirectory() as tmp:
        xml = Path(tmp) / "junit.xml"
        if app:
            pasta = raiz / "surfaces" / app
            preparar_nuxt(raiz, app, run)
            relativo = aceite.split("/", 2)[2]
            cmd = ["npx", "--no-install", "vitest", "run", relativo, "--reporter=junit", f"--outputFile={xml}"]
            cwd, env = pasta, {**os.environ, "CI": "1"}
        else:
            base, extra = comando(aceite)
            cmd, cwd = [*base, f"--junitxml={xml}", aceite], raiz
            env = {**os.environ, **extra, "PYTHONPATH": pythonpath(raiz, run)}
        try:
            proc = run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=LIMITE)
        except subprocess.TimeoutExpired:
            return -1, resultado(xml), f"passou de {LIMITE}s"
        return proc.returncode, resultado(xml), (proc.stdout + proc.stderr)[-1500:]


def verde(codigo: int, res: dict) -> str | None:
    """Por que o aceite NÃO passou no HEAD, ou None."""
    if codigo != 0:
        return f"saiu {codigo} no HEAD do PR"
    if res["testes"] == 0 or res["pulados"]:
        return f"no HEAD: {res['testes']} teste(s), {res['pulados']} pulado(s); verde é ao menos um teste e nenhum pulado"
    return None


def vermelho(codigo: int, res: dict) -> str | None:
    """Por que o aceite NÃO prova o defeito na base, ou None: só a falha por assertion prova."""
    if codigo == 0:
        return "passa no main de antes: o aceite não mostra o defeito"
    if codigo != 1 or res["erros"]:
        return f"no main de antes saiu {codigo} com {res['erros']} erro(s) (coleta, import ou fixture): não é falha por assertion"
    outras = sorted({t for t in res["falhas"] if t != "AssertionError"})
    if not res["falhas"] or outras:
        return f"no main de antes falhou por {', '.join(outras) or 'nada lido'}: só AssertionError prova o defeito"
    return None


@contextlib.contextmanager
def arvore_da_base(root: Path, base: str, run=subprocess.run):
    """Uma worktree descartável no commit `base`, apagada ao sair (até em erro)."""
    pasta = Path(tempfile.mkdtemp(prefix="shopman-vermelho-"))
    alvo = pasta / "base"
    proc = run(["git", "-C", str(root), "worktree", "add", "--detach", "-q", str(alvo), base], capture_output=True, text=True)
    if proc.returncode:
        shutil.rmtree(pasta, ignore_errors=True)
        raise Ambiente(f"git worktree add {base[:12]} saiu com {proc.returncode}: {proc.stderr.strip()[-300:]}")
    try:
        yield alvo
    finally:
        run(["git", "-C", str(root), "worktree", "remove", "--force", str(alvo)], capture_output=True, text=True)
        shutil.rmtree(pasta, ignore_errors=True)


def provar(root: Path, corpo: str, base: str, run=subprocess.run) -> tuple[list[str], list[str]]:
    """(falhas, linhas do relatório). Sem ficha de trilho rápido no PR, ou com a tag go-live-v1, nada a provar."""
    if not trilho_rapido_vigente(root, run):
        return [], ["tag go-live-v1 presente: o trilho rápido acabou, vale o rito (nada a provar aqui)"]
    frentes, _ = carregar_frentes(root)
    rapidas = rapidas_do_pr(refs_citadas(corpo), pr_files(root, base, run), frentes, True)
    if not rapidas:
        return [], ["o PR não traz ficha de trilho rápido: nada a provar"]
    aceites = list(dict.fromkeys(a for f in frentes if f.id in rapidas for a in f.aceite))
    apps = list(dict.fromkeys(app for app in map(superficie, aceites) if app))
    falhas, linhas = [], []
    for aceite in aceites:
        if not (root / aceite).is_file():
            falhas.append(f"{aceite}: não existe no HEAD do PR")
    if falhas:
        return falhas, linhas
    for app in apps:
        instalar(root, app, run)
    for aceite in aceites:
        codigo, res, fim = rodar(root, aceite, run)
        motivo = verde(codigo, res)
        linhas.append(f"verde   {aceite}: saída {codigo}, {res['testes']} teste(s), {len(res['falhas'])} falha(s)")
        if motivo:
            falhas.append(f"{aceite}: {motivo}\n{fim}")
    esquerda = _esquerda(root, base, run)
    with arvore_da_base(root, esquerda, run) as velha:
        for aceite in aceites:  # só o aceite vem do HEAD; todo o resto é o main de antes
            (velha / aceite).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / aceite, velha / aceite)
        for app in apps:
            emprestar(velha, root, app)
        for aceite in aceites:
            codigo, res, fim = rodar(velha, aceite, run)
            motivo = vermelho(codigo, res)
            linhas.append(f"vermelho {aceite} em {esquerda[:12]}: saída {codigo}, falhas por {', '.join(sorted(set(res['falhas']))) or 'nada'}")
            if motivo:
                falhas.append(f"{aceite}: {motivo}\n{fim}")
    return falhas, linhas


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--base", default=os.environ.get("PR_BASE_SHA", ""), help="base do PR (padrão: PR_BASE_SHA)")
    parser.add_argument("--corpo", type=Path, help="arquivo com o corpo do PR (padrão: o do ambiente, vivo na CI)")
    args = parser.parse_args(argv)
    try:  # na CI do PR, o corpo vivo pela API: o rerun reaproveita o payload do evento (DEV-2026-1407)
        corpo = args.corpo.read_text(encoding="utf-8") if args.corpo else pr_do_ambiente()[0]
    except OSError as exc:
        print(f"✗ a prova vermelho-verde não leu o corpo do PR: {exc}", file=sys.stderr)
        return 2
    if not args.base:
        print("✗ sem a base do PR (--base ou PR_BASE_SHA)", file=sys.stderr)
        return 2
    try:
        falhas, linhas = provar(args.root, corpo, args.base)
    except (Ambiente, OSError, subprocess.CalledProcessError) as exc:
        print(f"✗ a prova vermelho-verde não rodou: {exc}", file=sys.stderr)
        return 2
    print(*linhas, sep="\n")
    if falhas:
        print("✗ trilho rápido sem prova vermelho-verde:", *(f"  - {f}" for f in falhas), sep="\n", file=sys.stderr)
        return 1
    if any(linha.startswith("vermelho") for linha in linhas):
        print("✓ trilho rápido: o aceite falha por assertion no main de antes e passa no PR")
    return 0


if __name__ == "__main__":
    sys.exit(main())
