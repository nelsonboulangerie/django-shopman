#!/usr/bin/env python3
"""Placar do esquema Chefe, Revisor e Executor (DEV-2026-165, spec §7).

Só leitura: usa `git` sobre um ref e grava `docs/coordination/placar/AAAA-Wnn.json`. A M2 é a única
medida que depende do GitHub (`gh`), e só com `--gh`; todas as outras saem do git.
Determinístico para o mesmo ref e a mesma data. Semana ISO da data de referência (fecha na segunda).

Medidas deste passo (M3, M6 e M8 entram nos passos I7 e seguintes da spec):

- M1 Correções por funcionalidade: PRs mergeados com título `fix` ÷ com título `feat`, na semana ISO
  da data e na janela de 30 dias que termina nela. PR mergeado = commit de merge no caminho
  first-parent do ref; título = primeira linha não vazia depois do assunto "Merge pull request #N
  from ..."; tipo convencional `fix`/`feat`, com ou sem escopo, sem diferenciar caixa. Data do PR =
  data do committer do merge (`%cs`). Denominador zero = "sem dado".
- M2 Defeito escapado (`--gh`): PRs de correção da semana (predicado da T6, `eh_correcao`) por balde da `Origem
  do defeito:`, com os números de PR: `por_revisor` (o `#N` tem status `revisor` = success no head; o revisor
  sai da descrição), `sem_veredito`, `anterior_ao_esquema`, `externo`, `sem_linha`, `antes_da_t6`, `sem_dado`
  (PR -> motivo). Sem `--gh` ou com o `gh` falhando = "sem dado", que nunca sobrescreve o M2 gravado da semana.
- M4 Frentes fechadas e M5 abertas agora: lê `docs/frentes/DEV-AAAA-NNN.md` no ref (cabeçalho JSON entre linhas
  `---`, campos `tipo` e `estado`). Diretório ausente = "sem dado". M5 conta `ABERTA` por tipo e
  lista as sobreposições de `pode_tocar` entre elas pela MESMA `checar_sobreposicao` da T1,
  sobre os arquivos do ref. Sem data de fechamento no formato, M4 conta o total `FECHADA` (não só o
  da semana).
- M7 Tamanho: soma das linhas dos arquivos rastreados no ref com extensão .py, .ts, .vue ou .js,
  excluindo: qualquer caminho com `node_modules`, `.nuxt`, `.output`, `dist`, `generated` ou
  `__generated__` como pasta; lockfiles (`package-lock.json`, `pnpm-lock.yaml`, `yarn.lock`,
  `bun.lockb`, `poetry.lock`, `uv.lock`); minificados (`*.min.*`); gerados (`*.d.ts`,
  `*.generated.*`). Mostra o total e a quebra por extensão. Também as linhas do `CLAUDE.md` no ref e o
  número de arquivos `.md` da pasta de memória do agente (`--memoria`); ausente = "sem dado".
"""

from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_commitments as cc  # noqa: E402
import check_frentes as cf  # noqa: E402

SEM_DADO = "sem dado"
FRENTE_RE = re.compile(r"docs/frentes/DEV-\d{4}-\d{3,}\.md")
EXTENSOES = (".py", ".ts", ".vue", ".js")
PASTAS_FORA = {"node_modules", ".nuxt", ".output", "dist", "generated", "__generated__"}
LOCKFILES = {"package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lockb", "poetry.lock", "uv.lock"}
MEMORIA_PADRAO = "~/.claude/projects/-Users-pablovalentini-Dev-Claude-django-shopman/memory"
RE_FEAT = re.compile(r"^\s*feat(\([^)]*\))?!?\s*:", re.IGNORECASE)  # o `fix` é o do gate (FIX_TITLE_RE)
RE_MERGE = re.compile(r"^Merge pull request #(?P<n>\d+) from ")


def git(repo: Path, *args: str) -> bytes:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=False)
    if r.returncode != 0:
        raise SystemExit(f"git {' '.join(args)}: {r.stderr.decode(errors='replace').strip()}")
    return r.stdout


def semana_iso(dia: dt.date) -> str:
    iso = dia.isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


# ── M1 ────────────────────────────────────────────────────────────────────


def titulos_de_pr(repo: Path, ref: str) -> list[tuple[dt.date, int, str]]:
    """(data, número, título) de cada PR mergeado no first-parent do ref."""
    saida = git(repo, "log", "--first-parent", "--merges", "--format=%x1e%cs%x1f%B", ref).decode()
    prs = []
    for bloco in saida.split("\x1e"):
        if not bloco.strip():
            continue
        data, _, corpo = bloco.partition("\x1f")
        linhas = corpo.splitlines()
        achado = RE_MERGE.match(linhas[0]) if linhas else None
        if not achado:
            continue
        titulo = next((ln.strip() for ln in linhas[1:] if ln.strip()), "")
        prs.append((dt.date.fromisoformat(data.strip()), int(achado.group("n")), titulo))
    return prs


def contar(prs: list[tuple[dt.date, int, str]], ini: dt.date, fim: dt.date) -> dict:
    fix = feat = 0
    for dia, _, titulo in prs:
        if not (ini <= dia < fim):
            continue
        if cc.FIX_TITLE_RE.match(titulo):
            fix += 1
        elif RE_FEAT.match(titulo):
            feat += 1
    return {
        "inicio": ini.isoformat(), "fim_exclusivo": fim.isoformat(),
        "fix": fix, "feat": feat, "razao": round(fix / feat, 2) if feat else None,
    }


def m1(repo: Path, ref: str, dia: dt.date) -> dict:
    prs = titulos_de_pr(repo, ref)
    segunda = dia - dt.timedelta(days=dia.weekday())
    um_dia = dt.timedelta(days=1)
    return {
        "definicao": "PRs mergeados com titulo fix / com titulo feat (first-parent do ref, data do merge)",
        "semana": contar(prs, segunda, segunda + dt.timedelta(days=7)),
        "janela_30_dias": contar(prs, dia - dt.timedelta(days=29), dia + um_dia),
        "linha_de_base_spec": "2,1 correcoes por funcionalidade (por commit, 30 dias, spec secao 0)",
    }


# ── M2 ────────────────────────────────────────────────────────────────────


class GhFalhou(Exception):
    """O `gh` não respondeu: a M2 vira "sem dado" com este motivo."""


def gh_cli(repo: Path):
    def gh(*args: str) -> str:
        try:
            r = subprocess.run(["gh", *args], capture_output=True, text=True, cwd=repo, check=False)
        except OSError as exc:
            raise GhFalhou(f"gh indisponível ({exc})") from exc
        if r.returncode != 0:
            raise GhFalhou(f"gh {' '.join(args[:3])}: {r.stderr.strip()[:160]}")
        return r.stdout
    return gh


def frentes_do_ref(repo: Path, ref: str) -> tuple[list[cc.Frente], list[str]]:
    """As frentes do ref lidas pela MESMA `carregar_frentes` da T6 (materializadas do git do ref) e os erros dela."""
    pastas = [p for p in ("docs/frentes", "docs/coordination/commitments") if git(repo, "ls-tree", ref, "--", p).strip()]
    with tempfile.TemporaryDirectory() as tmp:
        if pastas:
            tarfile.open(fileobj=io.BytesIO(git(repo, "archive", ref, "--", *pastas))).extractall(tmp, filter="data")
        return cc.carregar_frentes(Path(tmp))


def _json(gh, *args: str) -> dict:
    try:
        return json.loads(gh(*args))
    except ValueError as exc:
        raise GhFalhou(f"gh {' '.join(args[:3])}: resposta ilegível") from exc


def _como_run(gh):
    """O `run` do `subprocess` sobre o `gh` injetado: a M2 valida a origem pela MESMA `origem_mergeada` da T6."""
    def run(cmd, **_):
        try:
            return subprocess.CompletedProcess(cmd, 0, gh(*cmd[1:]), "")
        except GhFalhou as exc:
            return subprocess.CompletedProcess(cmd, 1, "", str(exc))
    return run


def revisor_da_origem(gh, n: int) -> str | None:
    """Quem aprovou o PR `#n` (status `revisor` = success com a árvore do head, como a T4), ou ``None``."""
    head = _json(gh, "pr", "view", str(n), "--json", "headRefOid")["headRefOid"]
    arvore = _json(gh, "api", f"repos/{{owner}}/{{repo}}/commits/{head}")["commit"]["tree"]["sha"]
    for s in _json(gh, "api", f"repos/{{owner}}/{{repo}}/commits/{head}/status").get("statuses") or []:
        if s.get("context") == "revisor" and s.get("state") == "success" and arvore in (s.get("description") or ""):
            return (s.get("description") or "").split(" · ")[0].strip() or "desconhecido"
    return None


def m2(repo: Path, ref: str, dia: dt.date, gh=None) -> dict:
    definicao = "PRs de correcao mergeados na semana, por onde a Origem do defeito foi aprovada (T6)"
    if gh is None:
        return {"definicao": definicao, "valor": SEM_DADO, "motivo": "sem --gh"}
    segunda = dia - dt.timedelta(days=dia.weekday())
    semana = [(n, titulo) for d, n, titulo in titulos_de_pr(repo, ref) if segunda <= d < segunda + dt.timedelta(days=7)]
    frentes, erros_frentes = frentes_do_ref(repo, ref)
    baldes: dict = {"por_revisor": {}, "sem_veredito": [], "anterior_ao_esquema": [], "externo": [],
                    "sem_linha": [], "antes_da_t6": [], "sem_dado": {}}
    try:
        for n, titulo in sorted(semana):
            if not (cc.FIX_TITLE_RE.match(titulo) or erros_frentes or any(f.tipo == "reparo" for f in frentes)):
                continue
            info = _json(gh, "pr", "view", str(n), "--json", "body,createdAt")
            corpo = info.get("body") or ""
            antes = dt.date.fromisoformat(str(info.get("createdAt"))[:10]) < cc.T6_GATE_START
            ruins = [e for e in erros_frentes if any(r in e for r in cc.refs_citadas(corpo))]
            if ruins and not (antes and cc.FIX_TITLE_RE.match(titulo)):  # `fix` anterior à T6 vai a `antes_da_t6`
                baldes["sem_dado"][str(n)] = f"frente citada não carrega: {ruins[0]}"
                continue
            if not cc.eh_correcao(titulo, corpo, frentes):
                continue
            if antes:
                baldes["antes_da_t6"].append(n)
                continue
            _, valor = cc.valor_de_origem(corpo)
            if not valor:
                baldes["sem_linha"].append(n)
            elif valor.group("n"):
                if motivo := cc.origem_mergeada(int(valor.group("n")), run=_como_run(gh)):
                    baldes["sem_dado"][str(n)] = f"origem inválida: {motivo}"
                elif (revisor := revisor_da_origem(gh, int(valor.group("n")))) is None:
                    baldes["sem_veredito"].append(n)
                else:
                    baldes["por_revisor"].setdefault(revisor, []).append(n)
            else:
                baldes["externo" if valor.group(0).lower() == "externo" else "anterior_ao_esquema"].append(n)
    except (GhFalhou, ValueError, KeyError, AttributeError) as exc:
        return {"definicao": definicao, "valor": SEM_DADO, "motivo": str(exc)}
    return {"definicao": definicao, "valor": baldes}


# ── M4 / M5 ───────────────────────────────────────────────────────────────


def cabecalho(texto: str) -> dict | None:
    linhas = texto.splitlines()
    if not linhas or linhas[0].strip() != "---":
        return None
    for i in range(1, len(linhas)):
        if linhas[i].strip() == "---":
            try:
                dado = json.loads("\n".join(linhas[1:i]))
            except ValueError:
                return None
            return dado if isinstance(dado, dict) else None
    return None


DEFINICAO_M5 = "frentes ABERTA por tipo e as sobreposicoes de pode_tocar entre elas (T1)"


def m4_m5(repo: Path, ref: str) -> tuple[dict, dict]:
    nomes = [
        n for n in git(repo, "ls-tree", "-r", "--name-only", ref, "--", "docs/frentes/").decode().splitlines()
        if FRENTE_RE.fullmatch(n)  # como o check_frentes.py: o README.md não é frente
    ]
    if not nomes:
        return ({"definicao": "frentes FECHADA em docs/frentes/", "valor": SEM_DADO},
                {"definicao": DEFINICAO_M5, "valor": SEM_DADO, "sobreposicoes": SEM_DADO})
    fechadas = 0
    abertas: dict[str, int] = {}
    ilegiveis = 0
    for nome in sorted(nomes):
        cab = cabecalho(git(repo, "show", f"{ref}:{nome}").decode(errors="replace"))
        if cab is None:
            ilegiveis += 1
            continue
        if cab.get("estado") == "FECHADA":
            fechadas += 1
        elif cab.get("estado") == "ABERTA":
            tipo = str(cab.get("tipo", "?"))
            abertas[tipo] = abertas.get(tipo, 0) + 1
    arquivos = tuple(c for c in git(repo, "ls-tree", "-r", "--name-only", "-z", ref).decode().split("\0") if c)
    return (
        {"definicao": "frentes FECHADA em docs/frentes/ (total: o formato ainda nao tem data de fechamento)",
         "valor": fechadas, "arquivos_ilegiveis": ilegiveis},
        {"definicao": DEFINICAO_M5, "valor": {**dict.fromkeys(cf.TIPOS, 0), **abertas},
         "sobreposicoes": cf.checar_sobreposicao(frentes_do_ref(repo, ref)[0], arquivos), "arquivos_ilegiveis": ilegiveis},
    )


# ── M7 ────────────────────────────────────────────────────────────────────


def conta_linhas(dado: bytes) -> int:
    return dado.count(b"\n") + (1 if dado and not dado.endswith(b"\n") else 0)


def entra_no_tamanho(caminho: str) -> bool:
    partes = caminho.split("/")
    nome = partes[-1]
    if not nome.endswith(EXTENSOES) or nome in LOCKFILES:
        return False
    if PASTAS_FORA.intersection(partes[:-1]):
        return False
    return not (".min." in nome or nome.endswith(".d.ts") or ".generated." in nome)


def arquivos_lidos(repo: Path, ref: str, caminhos: list[str]) -> dict[str, int]:
    """Linhas por caminho, lendo todos os blobs numa chamada só (cat-file --batch)."""
    entrada = "".join(f"{ref}:{c}\n" for c in caminhos).encode()
    r = subprocess.run(["git", "-C", str(repo), "cat-file", "--batch"], input=entrada, capture_output=True,
                       check=False)
    if r.returncode != 0:
        raise SystemExit(f"git cat-file: {r.stderr.decode(errors='replace').strip()}")
    buf, pos, saida = r.stdout, 0, {}
    for c in caminhos:
        fim = buf.index(b"\n", pos)
        cab = buf[pos:fim].split()
        pos = fim + 1
        if len(cab) == 3 and cab[1] == b"blob":
            tam = int(cab[2])
            saida[c] = conta_linhas(buf[pos:pos + tam])
            pos += tam + 1
        else:
            saida[c] = 0
    return saida


def m7(repo: Path, ref: str, memoria: Path) -> dict:
    todos = git(repo, "ls-tree", "-r", "--name-only", "-z", ref).decode().split("\0")
    caminhos = sorted(c for c in todos if c and entra_no_tamanho(c))
    linhas = arquivos_lidos(repo, ref, caminhos)
    por_ext = dict.fromkeys(EXTENSOES, 0)
    for c, n in linhas.items():
        por_ext[Path(c).suffix] += n
    claude_md = git(repo, "show", f"{ref}:CLAUDE.md") if "CLAUDE.md" in todos else None
    arq_mem = len(list(memoria.glob("*.md"))) if memoria.is_dir() else SEM_DADO
    return {
        "definicao": "linhas de .py/.ts/.vue/.js rastreados no ref, sem lockfile, node_modules, gerado "
                     "(.d.ts, generated, .nuxt, .output, dist) nem minificado",
        "linhas_versionadas": sum(por_ext.values()),
        "linhas_por_extensao": por_ext,
        "arquivos_contados": len(caminhos),
        "linhas_claude_md": conta_linhas(claude_md) if claude_md is not None else SEM_DADO,
        "arquivos_de_memoria": arq_mem,
        "linha_de_base_spec": "1,4 mi linhas, 235 linhas do CLAUDE.md, 675 arquivos de memoria",
    }


# ── tela e execução ───────────────────────────────────────────────────────


def _razao(c: dict) -> str:
    if not c["feat"]:
        return f"{SEM_DADO} (feat = 0, fix = {c['fix']})"
    return f"{c['razao']:.2f} ({c['fix']} fix / {c['feat']} feat)".replace(".", ",")


def tela(p: dict) -> str:
    m = p["medidas"]
    out = [f"Placar {p['semana']}  ref {p['ref']} ({p['sha'][:9]})  data {p['data']}", ""]
    out.append("M1 Correções por funcionalidade (meta 1,0 em 2 semanas; 0,5 em 6; base 2,1 por commit/30 dias)")
    out.append(f"   semana {m['M1']['semana']['inicio']}: {_razao(m['M1']['semana'])}")
    out.append(f"   30 dias: {_razao(m['M1']['janela_30_dias'])}")
    v = m["M2"]["valor"]
    if v == SEM_DADO:
        out.append(f"M2 Defeito escapado: {SEM_DADO} ({m['M2'].get('motivo', '-')})")
    else:
        out.append("M2 Defeito escapado (PRs por origem): " + ", ".join(
            f"{b} {len(ns)}" for b, ns in {**v, **v["por_revisor"]}.items() if b != "por_revisor"))
    v = m["M4"]["valor"]
    out.append(f"M4 Frentes fechadas: {v if v == SEM_DADO else f'{v} (total; sem data de fechamento no formato)'}")
    v, sobre = m["M5"]["valor"], m["M5"]["sobreposicoes"]
    if v == SEM_DADO:
        out.append(f"M5 Abertas agora: {SEM_DADO}")
    else:
        out.append("M5 Abertas por tipo: " + ", ".join(f"{t} {n}" for t, n in v.items())
                   + f"; sobreposições: {len(sobre)}")
        out += [f"   {linha}" for linha in sobre]
    t = m["M7"]
    out.append(f"M7 Tamanho: {t['linhas_versionadas']:,} linhas em {t['arquivos_contados']:,} arquivos".replace(",", "."))
    out.append("   " + ", ".join(f"{e} {n:,}".replace(",", ".") for e, n in t["linhas_por_extensao"].items()))
    out.append(f"   CLAUDE.md: {t['linhas_claude_md']} linhas; memória: {t['arquivos_de_memoria']} arquivos")
    return "\n".join(out)


def montar(repo: Path, ref: str, dia: dt.date, memoria: Path, gh=None) -> dict:
    sha = git(repo, "rev-parse", "--verify", f"{ref}^{{commit}}").decode().strip()
    fechadas, abertas = m4_m5(repo, ref)
    return {
        "ref": ref, "sha": sha, "data": dia.isoformat(), "semana": semana_iso(dia),
        "medidas": {"M1": m1(repo, ref, dia), "M2": m2(repo, ref, dia, gh), "M4": fechadas, "M5": abertas, "M7": m7(repo, ref, memoria)},
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--ref", default="origin/main")
    ap.add_argument("--data", type=dt.date.fromisoformat, default=None, help="AAAA-MM-DD (padrão: hoje)")
    ap.add_argument("--sem-gravar", action="store_true")
    ap.add_argument("--gh", action="store_true", help="liga a M2 (consulta o GitHub com o gh)")
    ap.add_argument("--memoria", default=MEMORIA_PADRAO)
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parent.parent), help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    repo = Path(a.repo)
    dia = a.data or dt.date.today()
    placar = montar(repo, a.ref, dia, Path(a.memoria).expanduser(), gh_cli(repo) if a.gh else None)
    destino = repo / "docs" / "coordination" / "placar" / f"{placar['semana']}.json"
    if placar["medidas"]["M2"]["valor"] == SEM_DADO and destino.is_file():
        try:  # um M2 "sem dado" nunca apaga o M2 bom da mesma semana
            antes = json.loads(destino.read_text())["medidas"]["M2"]
        except (ValueError, KeyError, TypeError):
            antes = None
        if isinstance(antes, dict) and antes.get("valor") not in (None, SEM_DADO):
            placar["medidas"]["M2"] = antes
    print(tela(placar))
    if not a.sem_gravar:
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(json.dumps(placar, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
        print(f"\nGravado: {destino.relative_to(repo)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
