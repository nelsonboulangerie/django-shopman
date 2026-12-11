#!/usr/bin/env python3
"""Limpeza periódica e segura do disco local (DEV-2026-169).

Lista de PERMITIDOS, não de proibidos: só sai o que se regenera por comando
(`npm ci`, `uv sync`, `nuxt prepare`, `git worktree add`). Tudo o mais fica.

* `node_modules`, `.nuxt`, `.output`, `.venv` e caches de Python de uma worktree só saem se a
  worktree está limpa, sem commit fora do remoto, com PR MERGED ou CLOSED, sem sessão viva
  (processo com a pasta como diretório corrente) e sem modificação há 24 h. Na dúvida, fica.
  A worktree em si nunca é apagada.
* Saída antiga em `/private/tmp/claude-*`: só subpastas com mais de 7 dias sem modificação.
* Pasta temporária órfã dos scripts de agente no TMPDIR (`shopman-revisor-*`, `esteira-*`), com mais de
  12 h: a mesma régua que o revisor e a esteira aplicam ao começar (`scripts/tmp_orfaos.py`).
* Caches do usuário (npm, pnpm, pip, uv): só arquivos com mais de 24 h. O `ms-playwright` fica
  (regenera, mas é lento e a CI local o usa).
* Git: `git worktree prune` e `git gc --prune=<idade>` no checkout principal.
* Nunca: link simbólico seguido, memórias, dumps, `.env*`, cofre, `.git`, processo morto.

`make limpeza ensaio=1` só lista (`ensaio=0` ou sem `ensaio` roda de verdade). Quem acrescenta ou
afrouxa uma classe de alvo traz no PR a saída do ensaio. Cada rodada grava o que saiu e o que
ficou por link em `~/.shopman-limpeza/<data>.jsonl` (`.ensaio.jsonl` no ensaio).
"""

from __future__ import annotations

import argparse
import functools
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tmp_orfaos  # noqa: E402

HORA = 3600
IDADE_MIN = 24 * HORA
IDADE_TMP = 7 * 24 * HORA
GC_IDADE = "14.days.ago"
REGENERAVEIS = {
    "node_modules", ".nuxt", ".output", ".venv",
    "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache",
}
CACHES_USUARIO = (".npm/_cacache", "Library/pnpm/store", "Library/Caches/pip",
                  ".cache/pip", ".cache/uv", "Library/Caches/uv")
INTOCAVEL = (".claude/projects", ".shopman-memoria-backup", ".shopman-cofre", ".shopman-limpeza")


FALTANTES: set[str] = set()  # ferramentas que não existem nesta máquina: é dúvida, e na dúvida fica


def _rodar(cmd: list[str], cwd=None) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    except OSError:
        FALTANTES.add(cmd[0])
        return None


def _git(args, cwd) -> str | None:
    r = _rodar(["git", *args], cwd)
    return r.stdout if r and r.returncode == 0 else None


def _gh_estados(repo, branch) -> list[str] | None:
    r = _rodar(["gh", "pr", "list", "--head", branch, "--state", "all", "--json", "state"], repo)
    if not r or r.returncode != 0:
        return None
    return [p["state"] for p in json.loads(r.stdout or "[]")]


@functools.lru_cache(maxsize=1)
def _abertos() -> tuple[str, ...] | None:
    """Caminhos abertos por qualquer processo (arquivo aberto e diretório corrente).
    None se o `lsof` não respondeu: na dúvida, tudo está em uso."""
    r = _rodar(["lsof", "-Fn"])
    if not r:
        return None
    nomes = tuple(ln[1:] for ln in r.stdout.splitlines() if ln.startswith("n/"))
    return nomes or None


@dataclass
class Contexto:
    casa: Path
    repo: Path
    agora: float = field(default_factory=time.time)
    tmp: Path = Path("/private/tmp")
    gh: Callable = _gh_estados
    cwds: Callable = _abertos
    git: Callable = _git
    protegida: Path | None = None  # worktree da própria rodada: nunca sai
    tmpdir: Path | None = None  # o TMPDIR do usuário; sem ele, nenhuma órfã é procurada


@dataclass
class Alvo:
    caminho: str
    motivo: str
    tamanho: int
    modo: str = "arvore"  # arvore | antigos | git


def protegido(caminho: Path, casa: Path, dentro_de_cache: bool = False) -> bool:
    n, p = caminho.name, str(caminho)
    if n.startswith(".env") or n.endswith((".dump", ".sql")) or ".git" in caminho.parts:
        return True
    if n.endswith(".sqlite3") and not dentro_de_cache:
        return True
    return any(p == str(casa / i) or p.startswith(str(casa / i) + os.sep) for i in INTOCAVEL)


def percorrer(raiz: Path):
    """Arquivos da árvore, sem seguir link simbólico."""
    for d, _dirs, files in os.walk(raiz, followlinks=False):
        for f in files:
            yield Path(d, f)


def ultima_modificacao(raiz: Path, podar: frozenset[str] = frozenset(),
                       sem_descer: frozenset[str] = frozenset()) -> float:
    """Maior mtime de arquivos E diretórios (renomear ou apagar muda o diretório, não o arquivo).
    Os nomes em `podar` ficam fora da varredura; os em `sem_descer` contam pelo mtime do próprio
    diretório (um `npm install` recente o move), sem descer neles."""
    agora = time.time()
    topo = 0.0
    for d, dirs, files in os.walk(raiz, followlinks=False):
        contam = [os.path.join(d, x) for x in dirs if x in sem_descer]
        dirs[:] = [x for x in dirs if x not in podar and x not in sem_descer]
        for n in [d, *contam, *(os.path.join(d, f) for f in files)]:
            try:
                topo = max(topo, os.lstat(n).st_mtime)
            except OSError:
                return agora
    return topo or agora


def tamanho(raiz: Path, so_antigos_ate: float | None = None, casa: Path | None = None,
            cache: bool = False) -> int:
    """O que apagar a árvore libera: um inode conta uma vez, e só se todos os nomes dele estão nela e saem.
    Com um nome fora, ou preservado pelo `protegido`, ele continua ocupando o disco (#4004)."""
    inodes: dict[tuple[int, int], list[int]] = {}
    for f in percorrer(raiz):
        try:
            st = os.lstat(f)
        except OSError:
            continue
        if casa and protegido(f, casa, cache):
            continue
        if so_antigos_ate is None or st.st_mtime < so_antigos_ate:
            inodes.setdefault((st.st_dev, st.st_ino), [0, st.st_nlink, st.st_size])[0] += 1
    return sum(tam for vistos, nomes, tam in inodes.values() if vistos >= nomes)


def em_uso(caminho: Path, cwds) -> bool:
    if cwds is None:
        return True
    return any(c == str(caminho) or c.startswith(str(caminho) + os.sep) for c in cwds)


def worktree_liberavel(ctx: Contexto, wt: Path, branch: str | None, travada: bool = False) -> str | None:
    """None se pode limpar; senão o motivo de ficar."""
    if travada:
        return "worktree travada (git worktree lock)"
    if ctx.protegida and wt == ctx.protegida:
        return "worktree desta rodada"
    if (ctx.repo / ".claude" / "worktrees").resolve() not in wt.resolve().parents:
        return "fora de .claude/worktrees do repositório"
    if not branch:
        return "HEAD solta"
    if ctx.git(["status", "--porcelain"], wt) != "":
        return "árvore suja ou ilegível"
    if ctx.git(["log", "HEAD", "--not", "--remotes", "--oneline"], wt) != "":
        return "commit fora do remoto"
    estados = ctx.gh(ctx.repo, branch)
    if not estados or any(e not in ("MERGED", "CLOSED") for e in estados):
        return "PR aberto, ausente ou ilegível"
    if em_uso(wt, ctx.cwds()):
        return "sessão viva"
    if ctx.agora - ultima_modificacao(wt, frozenset({".git"}), frozenset(REGENERAVEIS)) < IDADE_MIN:
        return "modificada há menos de 24 h"
    return None


def listar_worktrees(ctx: Contexto) -> list[tuple[Path, str | None, bool]]:
    saida = ctx.git(["worktree", "list", "--porcelain"], ctx.repo) or ""
    achadas, atual = [], None
    for ln in saida.splitlines() + [""]:
        if ln.startswith("worktree "):
            atual = [Path(ln[9:]), None, False]
        elif ln.startswith("branch ") and atual:
            atual[1] = ln[7:].removeprefix("refs/heads/")
        elif ln.startswith("locked") and atual:
            atual[2] = True
        elif not ln and atual:
            achadas.append((atual[0], atual[1], atual[2]))
            atual = None
    return achadas[1:]  # a primeira é o checkout principal: nunca


def regeneraveis_em(wt: Path):
    for d, dirs, _files in os.walk(wt, followlinks=False):
        for x in dirs:
            if x in REGENERAVEIS:
                yield Path(d, x)
        dirs[:] = [x for x in dirs if x not in REGENERAVEIS and x != ".git"]


def alvos_worktrees(ctx: Contexto, puladas: list[str]) -> list[Alvo]:
    alvos = []
    for wt, branch, travada in listar_worktrees(ctx):
        if not wt.is_dir() or os.path.islink(wt):
            continue
        motivo = worktree_liberavel(ctx, wt, branch, travada)
        if motivo:
            puladas.append(f"{wt.name}: {motivo}")
            continue
        for alvo in regeneraveis_em(wt):
            if not sem_link_no_caminho(alvo):
                puladas.append(f"{wt.name}: {alvo.name} {MOTIVO_LINK}")
                continue
            alvos.append(Alvo(str(alvo), f"worktree {wt.name} liberável ({alvo.name} se regenera)",
                              tamanho(alvo, casa=ctx.casa)))
    return alvos


def alvos_tmp(ctx: Contexto, puladas: list[str] | None = None) -> list[Alvo]:
    vivos = ctx.cwds()
    alvos: list[Alvo] = []
    if vivos is None:
        return alvos

    def por_link(pasta: Path) -> bool:
        if pasta.is_symlink() or not sem_link_no_caminho(pasta):
            if puladas is not None:
                puladas.append(f"{pasta}: {MOTIVO_LINK}")
            return True
        return False

    def descer(pasta: Path, nivel: int):
        for filho in sorted(pasta.iterdir()):
            if not filho.is_dir() or por_link(filho):
                continue
            velho = ctx.agora - ultima_modificacao(filho) > IDADE_TMP
            if velho and not em_uso(filho, vivos):
                alvos.append(Alvo(str(filho), "saída antiga em /private/tmp (mais de 7 dias)",
                                  tamanho(filho, casa=ctx.casa)))
            elif nivel < 5:
                descer(filho, nivel + 1)

    for raiz in sorted(ctx.tmp.glob("claude-*")):
        if not por_link(raiz) and raiz.is_dir():  # link quebrado na raiz também tem motivo
            descer(raiz, 1)
    return alvos


def alvos_orfaos(ctx: Contexto) -> list[Alvo]:
    if ctx.tmpdir is None:
        return []
    vivos = ctx.cwds()
    return [Alvo(str(p), "pasta temporária órfã de script de agente (mais de 12 h)", tmp_orfaos.tamanho(p), "orfao")
            for p in tmp_orfaos.achar(base=ctx.tmpdir, agora=ctx.agora) if not tmp_orfaos.em_uso(p, vivos)]


MOTIVO_LINK = "caminho passa por link simbólico"


def sem_link_no_caminho(caminho: Path) -> bool:
    """Nenhum componente do caminho é link simbólico: o que se apaga é o que foi listado."""
    return caminho.resolve() == Path(os.path.abspath(caminho))


def alvos_caches(ctx: Contexto, puladas: list[str] | None = None) -> list[Alvo]:
    alvos, corte = [], ctx.agora - IDADE_MIN
    for rel in CACHES_USUARIO:
        raiz = ctx.casa / rel
        if raiz.is_dir():
            if not sem_link_no_caminho(raiz):
                if puladas is not None:
                    puladas.append(f"{rel}: {MOTIVO_LINK}")
                continue
            n = tamanho(raiz, corte, ctx.casa, cache=True)
            if n:
                alvos.append(Alvo(str(raiz), "cache do usuário (arquivos com mais de 24 h)", n, "antigos"))
    return alvos


def alvos_git(ctx: Contexto) -> list[Alvo]:
    if "git" in FALTANTES:
        return []
    return [Alvo(str(ctx.repo), f"git worktree prune e git gc --prune={GC_IDADE}", 0, "git")]


def remover_arvore(raiz: Path, casa: Path, so_antes_de: float | None = None, cache: bool = False) -> int:
    """Apaga arquivos e links (nunca o que um link aponta); preserva o protegido."""
    liberado = 0
    for d, dirs, files in os.walk(raiz, topdown=False, followlinks=False):
        for f in files + [x for x in dirs if os.path.islink(Path(d, x))]:
            p = Path(d, f)
            try:
                st = os.lstat(p)
                if protegido(p, casa, cache) or (so_antes_de and st.st_mtime >= so_antes_de):
                    continue
                os.unlink(p)
                if st.st_nlink <= 1:  # inode com outro nome continua ocupando o disco
                    liberado += st.st_size
            except OSError:
                continue
        for x in dirs:
            p = Path(d, x)
            if not os.path.islink(p) and not protegido(p, casa, cache):
                try:
                    os.rmdir(p)
                except OSError:
                    pass
    if not so_antes_de:
        try:
            os.rmdir(raiz)
        except OSError:
            pass
    return liberado


def apagar(ctx: Contexto, alvo: Alvo) -> int:
    caminho = Path(alvo.caminho)
    if alvo.modo == "git":
        antes = tamanho(ctx.repo / ".git")
        ctx.git(["worktree", "prune"], ctx.repo)
        ctx.git(["gc", f"--prune={GC_IDADE}", "--quiet"], ctx.repo)
        return max(0, antes - tamanho(ctx.repo / ".git"))
    if alvo.modo == "orfao":  # a worktree descartável tem `.git`, que o `protegido` guardaria
        antes = tmp_orfaos.tamanho(caminho)
        shutil.rmtree(caminho, ignore_errors=True)
        return 0 if caminho.exists() else antes
    if not sem_link_no_caminho(caminho) or protegido(caminho, ctx.casa):
        return 0
    if alvo.modo == "antigos":
        return remover_arvore(caminho, ctx.casa, ctx.agora - IDADE_MIN, cache=True)
    return remover_arvore(caminho, ctx.casa)


def rodar(ctx: Contexto, ensaio: bool, saida=print) -> int:
    pasta = ctx.casa / ".shopman-limpeza"
    puladas: list[str] = []
    alvos = (alvos_worktrees(ctx, puladas) + alvos_tmp(ctx, puladas) + alvos_orfaos(ctx) + alvos_caches(ctx, puladas)
             + alvos_git(ctx))
    for p in puladas:
        saida(f"fica   {p}")
    for f in sorted(FALTANTES):
        saida(f"Ferramenta ausente: {f}. Na dúvida, o que depende dela fica.")
    total, linhas = 0, [{"pulada": p, "ensaio": ensaio} for p in puladas]
    for a in alvos:
        liberado = a.tamanho if ensaio else apagar(ctx, a)
        total += liberado
        linhas.append({"caminho": a.caminho, "bytes": liberado, "motivo": a.motivo, "ensaio": ensaio})
        saida(f"{'sairia' if ensaio else 'saiu  '} {liberado / 1e6:9.1f} MB  {a.caminho}  ({a.motivo})")
    linhas += [{"ferramenta_ausente": f, "ensaio": ensaio} for f in sorted(FALTANTES)]
    pasta.mkdir(parents=True, exist_ok=True)
    nome = datetime.fromtimestamp(ctx.agora).strftime("%Y-%m-%d") + (".ensaio" if ensaio else "")
    with open(pasta / f"{nome}.jsonl", "a") as fh:
        fh.writelines(json.dumps(x, ensure_ascii=False) + "\n" for x in linhas)
    saida(f"Total {'que sairia' if ensaio else 'liberado'}: {total / 1e9:.2f} GB ({len(alvos)} itens)")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--ensaio", action="store_true", help="só lista, não apaga")
    args = ap.parse_args(argv)
    comum = (_git(["rev-parse", "--path-format=absolute", "--git-common-dir"], ".") or "").strip()
    if not comum and "git" not in FALTANTES:
        raise SystemExit("Fora de um repositório git: nada a limpar.")
    ctx = Contexto(casa=Path.home(), repo=Path(comum).parent if comum else Path.cwd(),
                   protegida=Path.cwd(), tmpdir=Path(tempfile.gettempdir()))
    return rodar(ctx, args.ensaio)


if __name__ == "__main__":
    raise SystemExit(main())
