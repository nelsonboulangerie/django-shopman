#!/usr/bin/env python3
"""Limpeza periódica e segura do disco local (DEV-2026-169).

Lista de PERMITIDOS, não de proibidos: só sai o que se regenera por comando
(`npm ci`, `uv sync`, `nuxt prepare`, `git worktree add`). Tudo o mais fica.

* `node_modules`, `.nuxt`, `.output`, `.venv` e caches de Python de uma worktree só saem se a
  worktree está limpa, sem commit fora do remoto, com PR MERGED ou CLOSED, sem sessão viva
  (processo com a pasta como diretório corrente) e sem modificação há 24 h. Na dúvida, fica.
  A worktree em si nunca é apagada.
* Saída antiga em `/private/tmp/claude-*`: só subpastas com mais de 7 dias sem modificação.
* Caches do usuário (npm, pnpm, pip, uv): só arquivos com mais de 24 h. O `ms-playwright` fica
  (regenera, mas é lento e a CI local o usa).
* Git: `git worktree prune` e `git gc --prune=<idade>` no checkout principal.
* Nunca: link simbólico seguido, memórias, dumps, `.env*`, cofre, `.git`, processo morto.

`make limpeza ensaio=1` só lista (`ensaio=0` ou sem `ensaio` roda de verdade). A de verdade só
roda se o último ensaio listou ao menos um alvo (o `git gc` não conta), ou se os ensaios vazios
duram 7 dias ou mais; senão a rodada vira ensaio. Cada rodada grava o que saiu em
`~/.shopman-limpeza/<data>.jsonl`.
"""

from __future__ import annotations

import argparse
import functools
import json
import os
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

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


def tamanho(raiz: Path, so_antigos_ate: float | None = None) -> int:
    total = 0
    for f in percorrer(raiz):
        try:
            st = os.lstat(f)
        except OSError:
            continue
        if (so_antigos_ate is None or st.st_mtime < so_antigos_ate) and st.st_nlink <= 1:
            total += st.st_size  # inode com outro nome continua ocupando o disco
    return total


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
            if x in REGENERAVEIS and not os.path.islink(Path(d, x)):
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
            alvos.append(Alvo(str(alvo), f"worktree {wt.name} liberável ({alvo.name} se regenera)",
                              tamanho(alvo)))
    return alvos


def alvos_tmp(ctx: Contexto) -> list[Alvo]:
    vivos = ctx.cwds()
    alvos: list[Alvo] = []
    if vivos is None:
        return alvos

    def descer(pasta: Path, nivel: int):
        for filho in sorted(pasta.iterdir()):
            if not filho.is_dir() or filho.is_symlink():
                continue
            velho = ctx.agora - ultima_modificacao(filho) > IDADE_TMP
            if velho and not em_uso(filho, vivos):
                alvos.append(Alvo(str(filho), "saída antiga em /private/tmp (mais de 7 dias)",
                                  tamanho(filho)))
            elif nivel < 5:
                descer(filho, nivel + 1)

    for raiz in sorted(ctx.tmp.glob("claude-*")):
        if raiz.is_dir() and not raiz.is_symlink():
            descer(raiz, 1)
    return alvos


def dentro_da_casa(caminho: Path, casa: Path) -> bool:
    return caminho.resolve().is_relative_to(casa.resolve())


def alvos_caches(ctx: Contexto, puladas: list[str] | None = None) -> list[Alvo]:
    alvos, corte = [], ctx.agora - IDADE_MIN
    for rel in CACHES_USUARIO:
        raiz = ctx.casa / rel
        if raiz.is_dir() and not raiz.is_symlink():
            if not dentro_da_casa(raiz, ctx.casa):
                if puladas is not None:
                    puladas.append(f"{rel}: um link no caminho leva para fora de $HOME")
                continue
            n = tamanho(raiz, corte)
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
    if os.path.islink(caminho) or protegido(caminho, ctx.casa):
        return 0
    if alvo.modo == "antigos":
        if not dentro_da_casa(caminho, ctx.casa):
            return 0
        return remover_arvore(caminho, ctx.casa, ctx.agora - IDADE_MIN, cache=True)
    return remover_arvore(caminho, ctx.casa)


ENSAIOS_VAZIOS_MAX = 7  # dias de ensaio vazio até a de verdade poder rodar


def _listou_alvo(arquivo: Path) -> bool:
    achou = False
    for ln in arquivo.read_text().splitlines():
        try:
            x = json.loads(ln)
        except ValueError:
            continue
        if "caminho" not in x:
            continue
        if "modo" not in x:
            return False  # log do formato antigo (append, vários ensaios): não dá para saber qual é o último
        achou = achou or x["modo"] != "git"
    return achou


def _legado(arquivo: Path) -> bool:
    """Log do formato do #3979: linhas de alvo sem `modo`."""
    return any('"caminho"' in ln and '"modo"' not in ln for ln in arquivo.read_text().splitlines())


def ensaio_libera_a_de_verdade(pasta: Path, agora: float) -> str | None:
    """None se a rodada de verdade pode rodar; senão a frase de por que vira ensaio."""
    ensaios = sorted(pasta.glob("*.ensaio.jsonl"))
    if not ensaios:
        return "Primeira rodada: nenhum ensaio gravado ainda, rodando como ensaio."
    if _listou_alvo(ensaios[-1]):
        return None
    vazios = ensaios[::-1]  # do mais novo: a sequência de vazios acaba no ensaio com alvo
    for i, f in enumerate(vazios):
        if _listou_alvo(f):
            vazios = vazios[:i]
            break
    vazios = [f for f in vazios if not _legado(f)]  # o log antigo não prova que ficou vazio
    if not vazios:
        return "O último ensaio não listou nenhum alvo: rodando como ensaio."
    inicio = datetime.strptime(vazios[-1].name[:10], "%Y-%m-%d")
    if (datetime.fromtimestamp(agora) - inicio).days >= ENSAIOS_VAZIOS_MAX:
        return None
    return "O último ensaio não listou nenhum alvo: rodando como ensaio."


def rodar(ctx: Contexto, ensaio: bool, saida=print) -> int:
    pasta = ctx.casa / ".shopman-limpeza"
    if not ensaio and (motivo := ensaio_libera_a_de_verdade(pasta, ctx.agora)):
        saida(motivo)
        ensaio = True
    puladas: list[str] = []
    alvos = (alvos_worktrees(ctx, puladas) + alvos_tmp(ctx) + alvos_caches(ctx, puladas)
             + alvos_git(ctx))
    for p in puladas:
        saida(f"fica   {p}")
    for f in sorted(FALTANTES):
        saida(f"Ferramenta ausente: {f}. Na dúvida, o que depende dela fica.")
    total, linhas = 0, []
    for a in alvos:
        liberado = a.tamanho if ensaio else apagar(ctx, a)
        total += liberado
        linhas.append({"caminho": a.caminho, "bytes": liberado, "motivo": a.motivo, "modo": a.modo,
                       "ensaio": ensaio})
        saida(f"{'sairia' if ensaio else 'saiu  '} {liberado / 1e6:9.1f} MB  {a.caminho}  ({a.motivo})")
    linhas += [{"ferramenta_ausente": f, "ensaio": ensaio} for f in sorted(FALTANTES)]
    pasta.mkdir(parents=True, exist_ok=True)
    nome = datetime.fromtimestamp(ctx.agora).strftime("%Y-%m-%d") + (".ensaio" if ensaio else "")
    # o ensaio do dia substitui o anterior: a trava lê o ÚLTIMO ensaio, não a soma dos do dia
    with open(pasta / f"{nome}.jsonl", "w" if ensaio else "a") as fh:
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
                   protegida=Path.cwd())
    return rodar(ctx, args.ensaio)


if __name__ == "__main__":
    raise SystemExit(main())
