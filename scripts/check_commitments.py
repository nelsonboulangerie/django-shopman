#!/usr/bin/env python3
"""Gate dos compromissos: o que o repo deve tem ID, dono, prazo e prova.

O defeito que isto fecha (medido em 12/11/2026): o #2298 deixou dois itens reais
em "Seguimento (fora deste PR)", sem ID, dono ou data. O merge apaga o endereço
e o item fica invisível para `gh pr list`, para as outras sessões e para o dono.

O ledger é um arquivo por entrada: `docs/coordination/commitments/DEV-AAAA-NNN.json`.
A tabela única de antes (`COMMITMENTS.md`) fazia todo PR escrever a linha no mesmo
lugar, e cada merge deixava os PRs seguintes CONFLICTING (medido em 18/11/2026: oito
PRs saíram da fila num dia). Com um arquivo por ID, dois PRs nunca tocam o mesmo
arquivo. O índice legível não se versiona: sai de `--format table` na hora.

Este script:

1. valida o ledger (ID único, estado conhecido, dono, `revisar_em` para item
   aberto, prova para item terminal);
2. lista o que venceu, incluindo as decisões legadas de `DECISIONS.md`;
3. com `--pr-body`, reprova PR novo sem a linha `Compromisso: DEV-...` (ou
   `Compromisso: #2300`). O gate do que ficou de fora é `check_ficou_de_fora.py`;
   este script não o duplica. Com os arquivos do PR (`--pr-base`, na CI), aplica
   a T2 do esquema Chefe/Revisor/Executor: PR de código cita uma frente ABERTA
   de `docs/frentes/` e uma `Tarefa: <n>` dela; e a T3: o diff cabe no `pode_tocar` e no
   `teto_linhas` dessa tarefa; e a T5 da abertura (`abertura_do_pr`, também no PR só de docs):
   frente que vai a ABERTA tem o aceite pendente no main; e a T6: PR de correção nomeia a
   `Origem do defeito:` (`--t6-pr N`: fila);
4. com `--add`, registra a fala do dono e devolve o ID para o PR. O ID novo pula
   os que já estão em voo (PRs abertos, branches locais, worktrees); sem `gh`,
   falha em vez de chutar um ID que talvez já tenha dono.

Sem Django e sem dependência externa: roda antes do install.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

from check_frentes import (  # noqa: E402
    FRENTES_DIR,
    Frente,
    aceite_da_ficha,
    cabecalho,
    caminho_pendente,
    carregar_frentes,
    trilho_rapido_vigente,
)
from ci_scope import is_doc  # noqa: E402  (a MESMA classificação de escopo da CI)
from pr_corpo_vivo import ler_pr  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
LEDGER_DIR = Path("docs/coordination/commitments")
LEGACY = Path("docs/coordination/DECISIONS.md")

COLUMNS = (
    "id",
    "tipo",
    "origem",
    "compromisso",
    "dono",
    "criado",
    "revisar_em",
    "gatilho",
    "estado",
    "prova",
)
TYPES = {"solicitacao", "compromisso", "decisao", "achado"}
STATES = {"ABERTO", "EM_EXECUCAO", "BLOQUEADO", "FEITO", "DESCARTADO", "SUPERSEDIDO"}
TERMINAL = {"FEITO", "DESCARTADO", "SUPERSEDIDO"}
EMPTY_OWNERS = {"", "-", "—", "ninguem", "ninguém", "a definir", "tbd", "n/a"}
ID_RE = re.compile(r"^DEV-\d{4}-\d{3,}$")
REF_RE = re.compile(r"\bDEV-\d{4}-\d{3,}\b")
ISSUE_NUM_RE = re.compile(r"#(\d{3,})")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
COMMITMENT_LINE_RE = re.compile(
    r"^\s*Compromisso:\s*(?P<value>(?:DEV-\d{4}-\d{3,}|#\d{3,})"
    r"(?:\s*,\s*(?:DEV-\d{4}-\d{3,}|#\d{3,}))*|nenhum)\s*$",
    re.MULTILINE | re.IGNORECASE,
)
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$", re.MULTILINE)
DEFERRAL_WORDS = re.compile(
    r"fora deste pr|fora do escopo|pend[eê]ncia|fica para|ficou para|adiado|"
    r"limita[cç][oõ]es|seguimento|ficou de fora",
    re.IGNORECASE,
)
NO_DEFERRAL_RE = re.compile(
    r"^\s*[-*]\s+(nenhum|nada|n/a|não se aplica)\b", re.IGNORECASE
)

# PRs anteriores a esta data são a migração: o corpo deles não tinha a linha
# `Compromisso:`. A partir dela, PR novo sem compromisso reprova. Remover a data quando a
# migração fechar (não antes: os PRs de 12/11 ainda estão abertos).
COMMITMENT_GATE_START = dt.date(2026, 11, 13)
BOT_LOGINS = {"app/dependabot", "dependabot[bot]"}
# T2 (DEV-2026-165, passo I2): PR de código criado a partir desta data cita uma frente ABERTA
# e uma tarefa dela. Os PRs em voo em 03/12 terminam pela regra antiga (passo I0 da spec).
# Isentos, declarados aqui e em nenhum outro lugar: PR sem arquivo de código (só `docs/`,
# `*.md`, ledger), o Dependabot (BOT_LOGINS, acima) e a própria implantação.
FRENTES_GATE_START = dt.date(2026, 12, 4)
# A implantação do esquema (passos I2 a I11) é isenta da T2 só no PR criado antes de
# `IMPLANTACAO_ATE` (o I5b e o I6 nasceram em 04/12); do I7 em diante ela entra por ficha. Sem a
# data do PR, a isenção não vale.
IMPLANTACAO = "DEV-2026-165"
IMPLANTACAO_ATE = dt.date(2026, 12, 5)
# T6 (passo I6): PR de correção nomeia a origem do defeito. Isentos: só o Dependabot e o PR criado
# antes desta data (fixa: PR criado entre ela e o merge do I6 também se cobra); nem `isencao()` nem `IMPLANTACAO`.
T6_GATE_START = dt.date(2026, 12, 5)
FIX_TITLE_RE = re.compile(r"^\s*fix(\([^)]*\))?!?\s*:", re.IGNORECASE)  # o M1 do placar importa esta
ORIGEM_RE = re.compile(r"^Origem do defeito:(?P<value>.*)$", re.MULTILINE)  # rótulo exato, na coluna 0
ORIGEM_VALOR_RE = re.compile(r"#(?P<n>\d+)|anterior ao esquema|externo", re.IGNORECASE)
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
CODIGO_DE_AGENTE = (".claude/agents/", ".claude/skills/", ".claude/settings.json")
TASK_LINE_RE = re.compile(r"^\s*Tarefa:\s*(?P<n>\d+)\s*$", re.MULTILINE | re.IGNORECASE)
# T3 (passo I3): `pode_tocar` são padrões de caminho relativo à raiz: `*` não atravessa `/`,
# `**` atravessa diretórios, padrão sem curinga casa o arquivo exato. O teto conta linhas
# adicionadas, sem arquivo gerado: lockfiles, `*.min.*`, binário e os contratos que o
# repositório regenera por comando (nunca se edita à mão).
TETO_LINHAS_PADRAO = 600
LOCKFILES = {"package-lock.json", "pnpm-lock.yaml", "yarn.lock", "poetry.lock", "uv.lock"}
ARQUIVOS_GERADOS = {  # padrão -> comando que o regenera
    "contracts/projections/*.json": "SHOPMAN_UPDATE_CONTRACTS=1 pytest shopman/storefront/tests/test_shared_projection_contracts.py",
    "surfaces/production-nuxt/app/generated/productionContract.ts": "manage.py export_production_schema",
    "surfaces/production-nuxt/app/generated/recipeBookContract.ts": "manage.py export_recipe_book_schema",
    "surfaces/orders-nuxt/app/generated/ordersContract.ts": "manage.py export_orders_schema",
    "surfaces/kds-nuxt/app/generated/kdsContract.ts": "manage.py export_kds_schema",
    "surfaces/bi-nuxt/app/generated/biContract.ts": "manage.py export_bi_schema",
    "surfaces/marketing-nuxt/app/generated/marketingClient.ts": "manage.py export_marketing_client",
    "surfaces/pos-nuxt/app/generated/posContract.ts": "manage.py export_pos_schema",
    "packages/fiscalman/shopman/fiscalman/data/*": "scripts/build_fiscal_tables.py --cest <html> --ncm <json> --read-on <dia>",
}
# A tabela do CEST é relida toda semana por scripts/conferir_cest.py, e a mudança do CONFAZ chega em PR que só troca
# estes dois arquivos: não há tarefa a planejar, então ele não cita frente (`so_dado_do_cest`). Dois caminhos literais,
# sem curinga: a NCM entra sem PR e fica fora. Compromisso, corpo, revisor (T4) e CI seguem valendo; no lugar da ficha,
# o revisor recebe `--spec docs/reference/revisao-do-dado-do-cest.md`.
TABELA_DO_CEST = "packages/fiscalman/shopman/fiscalman/data/cest.tsv"
FONTES_DO_CEST = "packages/fiscalman/shopman/fiscalman/data/sources.json"
# T5 (passo I5): o aceite pendente é congelado e quem responde é o git, por blob, nunca a leitura
# do teste. Por aceite, o par (blob do pendente, blob do final), `None` onde o caminho não existe:
# o do aceite na base e o dele no HEAD.
Blobs = tuple[str | None, str | None]
Entrega = tuple[Blobs, Blobs]
ISSUE_LABELS = ("ficou-de-fora", "helpdesk", "dev", "decisao", "achado")


@dataclass(frozen=True)
class Entry:
    id: str
    tipo: str
    origem: str
    compromisso: str
    dono: str
    criado: str
    revisar_em: str
    gatilho: str
    estado: str
    prova: str

    @property
    def terminal(self) -> bool:
        return self.estado in TERMINAL


def _date(value: str) -> dt.date | None:
    if not DATE_RE.match(value or ""):
        return None
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        return None


# ── Arquivo por entrada ───────────────────────────────────────────────


def parse_entry_file(path: Path) -> tuple[Entry | None, list[str]]:
    """Lê `DEV-AAAA-NNN.json`: um objeto com exatamente as colunas, todas texto."""
    where = f"{LEDGER_DIR.name}/{path.name}"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, [f"{where}: json inválido ({exc})"]
    if not isinstance(data, dict):
        return None, [f"{where}: esperado um objeto com as colunas"]
    missing = [column for column in COLUMNS if column not in data]
    extra = sorted(set(data) - set(COLUMNS))
    errors: list[str] = []
    if missing:
        errors.append(f"{where}: faltam campos {', '.join(missing)}")
    if extra:
        errors.append(f"{where}: campos desconhecidos {', '.join(extra)}")
    if errors:
        return None, errors
    bad = [column for column in COLUMNS if not isinstance(data[column], str)]
    if bad:
        return None, [f"{where}: campos que não são texto: {', '.join(bad)}"]
    entry = Entry(**{column: data[column] for column in COLUMNS})
    if entry.id != path.stem:
        errors.append(f"{where}: id '{entry.id}' diferente do nome do arquivo")
    return entry, errors


def load_entry_files(root: Path = ROOT) -> tuple[list[Entry], list[str]]:
    directory = root / LEDGER_DIR
    if not directory.is_dir():
        return [], [f"{LEDGER_DIR} não existe"]
    entries: list[Entry] = []
    errors: list[str] = []
    for path in sorted(directory.iterdir()):
        if path.name.startswith(".") or path.name == "README.md":
            continue
        if path.suffix != ".json":
            errors.append(f"{LEDGER_DIR.name}/{path.name}: aqui só entra DEV-AAAA-NNN.json")
            continue
        entry, entry_errors = parse_entry_file(path)
        errors += entry_errors
        if entry is not None:
            entries.append(entry)
    return entries, errors


def entry_json(entry: Entry) -> str:
    payload = {column: getattr(entry, column) for column in COLUMNS}
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def write_entry(root: Path, entry: Entry) -> Path:
    directory = root / LEDGER_DIR
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{entry.id}.json"
    # "x": nunca sobrescreve. Se o arquivo existe, o ID já tem dono.
    with path.open("x", encoding="utf-8") as handle:
        handle.write(entry_json(entry))
    return path


# ── Validação ─────────────────────────────────────────────────────────


def validate(entries: list[Entry], today: dt.date) -> list[str]:
    errors: list[str] = []
    seen: dict[str, Entry] = {}
    ids = {entry.id for entry in entries}
    for entry in entries:
        where = entry.id or entry.compromisso[:40] or "linha sem id"
        if not ID_RE.match(entry.id):
            errors.append(f"{where}: id fora do formato DEV-AAAA-NNN")
        elif entry.id in seen:
            errors.append(f"{entry.id}: id duplicado")
        else:
            seen[entry.id] = entry

        if entry.tipo not in TYPES:
            errors.append(
                f"{where}: tipo '{entry.tipo}' fora do vocabulário "
                f"({', '.join(sorted(TYPES))})"
            )
        if not entry.origem.strip():
            errors.append(f"{where}: origem vazia (PR, doc ou 'chat')")
        if len(entry.compromisso.strip()) < 8:
            errors.append(f"{where}: compromisso curto demais para ser verificável")
        owner = entry.dono.strip().lower()
        if owner in EMPTY_OWNERS or "ninguém" in owner or "ninguem" in owner:
            errors.append(f"{where}: dono não nomeado ('{entry.dono}')")

        created = _date(entry.criado)
        if created is None:
            errors.append(f"{where}: criado '{entry.criado}' não é YYYY-MM-DD")

        if entry.estado not in STATES:
            errors.append(
                f"{where}: estado '{entry.estado}' fora do vocabulário "
                f"({', '.join(sorted(STATES))})"
            )

        review = _date(entry.revisar_em) if entry.revisar_em not in {"", "-"} else None
        if entry.revisar_em not in {"", "-"} and review is None:
            errors.append(f"{where}: revisar_em '{entry.revisar_em}' não é YYYY-MM-DD")
        if entry.estado in {"ABERTO", "EM_EXECUCAO", "BLOQUEADO"} and review is None:
            errors.append(f"{where}: item aberto sem revisar_em (a data é a trava)")
        if review is not None and created is not None and review < created:
            errors.append(f"{where}: revisar_em anterior ao criado")

        if entry.estado in {"FEITO", "DESCARTADO"} and entry.prova.strip() in {"", "-"}:
            errors.append(
                f"{where}: {entry.estado} exige prova (PR, commit ou quem decidiu e por quê)"
            )
        if entry.estado == "SUPERSEDIDO":
            refs = [ref for ref in REF_RE.findall(entry.prova) if ref != entry.id]
            if not refs:
                errors.append(f"{where}: SUPERSEDIDO exige o ID que o substituiu na prova")
            for ref in refs:
                if ref not in ids:
                    errors.append(f"{where}: SUPERSEDIDO aponta {ref}, que não existe")
    return errors


def overdue(entries: list[Entry], today: dt.date) -> list[Entry]:
    found = []
    for entry in entries:
        if entry.terminal:
            continue
        review = _date(entry.revisar_em)
        if review is not None and review < today:
            found.append(entry)
    return sorted(found, key=lambda entry: entry.revisar_em)


def legacy_overdue(root: Path = ROOT, today: dt.date | None = None) -> list[dict[str, str]]:
    """Decisões antigas de DECISIONS.md, só para o relatório. Não valida o legado."""
    today = today or dt.date.today()
    path = root / LEGACY
    if not path.exists():
        return []
    found: list[dict[str, str]] = []
    for block in re.split(r"\n## ", path.read_text(encoding="utf-8"))[1:]:
        title = block.split("\n", 1)[0].strip()
        match = re.match(r"((?:D|B)-\d{3})", title)
        if not match:
            continue
        state = re.search(r"\*\*Estado:\*\*\s*`([A-Z_]+)`", block)
        review = re.search(r"\*\*revisar_em:\*\*\s*(\d{4}-\d{2}-\d{2})", block)
        if not state or state.group(1) in {"EXECUTADA", "SUPERSEDIDA"}:
            continue
        if not review or review.group(1) >= today.isoformat():
            continue
        owner = re.search(r"\*\*Dono:\*\*\s*([^\n*]+)", block)
        found.append(
            {
                "id": match.group(1),
                "venceu": review.group(1),
                "dono": (owner.group(1).strip().rstrip("·").strip() if owner else "?"),
                "o_que": title[match.end() :].lstrip(" ·-").strip(),
                "origem": "DECISIONS.md",
            }
        )
    return found


def fetch_issues(labels: tuple[str, ...] = ISSUE_LABELS) -> tuple[list[dict], list[str]]:
    """Issues abertas com os labels do ledger. Só relatório; nunca derruba o gate."""
    try:
        result = subprocess.run(
            [
                "gh",
                "issue",
                "list",
                "--state",
                "open",
                "--limit",
                "200",
                "--json",
                "number,title,createdAt,url,labels",
            ],
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        return [], ["gh não encontrado; issues não foram conferidas"]
    if result.returncode != 0:
        return [], [f"gh issue list: {result.stderr.strip()[:160]}"]
    try:
        issues = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return [], [f"gh issue list: json inválido ({exc})"]
    wanted = set(labels)
    found = [
        issue
        for issue in issues
        if wanted & {label["name"] for label in issue.get("labels", [])}
    ]
    return sorted(found, key=lambda issue: issue["number"]), []


def orphan_issues(root: Path, issues: list[dict]) -> list[dict]:
    """Issue aberta com label que nenhuma entrada do ledger cita por #numero."""
    entries, _ = load_entry_files(root)
    text = "\n".join(" ".join(getattr(entry, c) for c in COLUMNS) for entry in entries)
    candidate = root / LEGACY
    if candidate.exists():
        text += candidate.read_text(encoding="utf-8")
    return [issue for issue in issues if not re.search(rf"#{issue['number']}\b", text)]


def _check_refs(
    refs: list[str],
    issues: list[int],
    known: set[str],
    known_issues: set[int] | None,
    where: str,
) -> list[str]:
    errors: list[str] = []
    for ref in refs:
        if ref not in known:
            errors.append(f"{ref} citado em '{where}' não existe no ledger")
    if known_issues is not None:
        for number in issues:
            if number not in known_issues:
                errors.append(
                    f"issue #{number} citada em '{where}' não está aberta com label "
                    "(ficou-de-fora, helpdesk, dev, decisao ou achado)"
                )
    return errors


def check_pr_body(
    body: str,
    entries: list[Entry],
    *,
    created: dt.date | None = None,
    author: str = "",
    known_issues: set[int] | None = None,
    files: list[str] | None = None,
    frentes: list[Frente] | None = None,
    added: dict[str, int | None] | None = None,
    entrega: dict[str, Entrega] | None = None,
    title: str | None = None,
    number: int | None = None,
    erros_frentes: list[str] | None = None,
    verificar_origem: Callable[[int], str | None] | None = None,
    status: dict[str, str] | None = None,
    citados: frozenset[str] = frozenset(),
    existe_no_main: Callable[[str], bool] | None = None,
    vigente: bool = False,
    dado_do_cest: bool = False,
) -> list[str]:
    """Gate do compromisso: PR novo cita a solicitação do dono (DEV- ou issue com label).

    Com `files` e `frentes`, também a T2 (`check_task`); e a T6 (`check_origem`). A declaração do que ficou de
    fora é outro gate (`Ficou de fora declarado`); este aqui não a duplica.
    """
    errors: list[str] = []
    known = {entry.id for entry in entries}
    if author in BOT_LOGINS:
        return errors
    if created is not None and created < COMMITMENT_GATE_START:
        return errors  # migração: PR aberto antes da regra
    match = COMMITMENT_LINE_RE.search(body)
    if not match:
        errors.append(
            "PR sem a linha 'Compromisso: DEV-AAAA-NNN' (ou 'Compromisso: #2300'), ou "
            "'Compromisso: nenhum'; a solicitação do dono é registrada antes do trabalho"
        )
        return errors + check_origem(body, title=title, number=number, created=created, author=author,
                                     frentes=frentes, erros_frentes=erros_frentes, verificar=verificar_origem)
    value = match.group("value").strip()
    refs: list[str] = []
    issues: list[int] = []
    if value.lower() != "nenhum":
        refs = REF_RE.findall(value)
        issues = [int(number) for number in ISSUE_NUM_RE.findall(value)]
        if existe_no_main:  # o checkout pode estar atrás do main: o arquivo do ledger lá também vale
            known |= {ref for ref in refs if ref not in known and existe_no_main(ref)}
        errors += _check_refs(refs, issues, known, known_issues, "Compromisso")
    errors += check_origem(body, title=title, number=number, created=created, author=author,
                           frentes=frentes, erros_frentes=erros_frentes, verificar=verificar_origem)
    errors += check_task(body, refs, created=created, files=files, frentes=frentes, added=added, entrega=entrega,
                        status=status, citados=citados, vigente=vigente,
                        dado_do_cest=dado_do_cest and bool(refs or issues),
                        feitos=frozenset(e.id for e in entries if e.estado == "FEITO"))
    return errors


def refs_citadas(body: str) -> set[str]:
    return {r for m in COMMITMENT_LINE_RE.finditer(body) for r in REF_RE.findall(m.group("value"))}


def eh_correcao(title: str | None, body: str, frentes: list[Frente] | None) -> bool:
    """Correção: título `fix`, ou frente `tipo: reparo` citada com a `Tarefa:` de execução (cada uma basta)."""
    if title and FIX_TITLE_RE.match(title):
        return True
    tarefa = TASK_LINE_RE.search(body)
    if not tarefa or not frentes:
        return False
    refs = refs_citadas(body)
    return any(f.id in refs and f.tipo == "reparo" and any(
        t.get("n") == int(tarefa.group("n")) and t.get("papel") == "execucao" for t in f.tarefas) for f in frentes)


def origem_mergeada(n: int, run=subprocess.run) -> str | None:
    """Por que `#N` não serve de origem (não é PR, não mergeou, `gh` falhou), ou ``None``."""
    try:
        done = run(["gh", "pr", "view", str(n), "--json", "state,mergedAt,baseRefName"], capture_output=True, text=True)
        if done.returncode != 0:
            raise OSError((done.stderr or "").strip())
        info = json.loads(done.stdout)
    except (OSError, ValueError) as exc:
        if re.search(r"resolve to a pullrequest|no pull requests", str(exc), re.IGNORECASE):
            return f"#{n} não é um PR; a origem do defeito é o PR que o criou"
        return f"não deu para consultar #{n} no gh: {str(exc)[:160]}"
    if info.get("state") != "MERGED" or not info.get("mergedAt") or info.get("baseRefName") != "main":
        return f"#{n} não é um PR mergeado no main; a origem do defeito é um PR que entrou"
    return None


def valor_de_origem(body: str) -> tuple[list[str], re.Match[str] | None]:
    """As linhas `Origem do defeito:` fora de comentário HTML e o casamento do valor (se for uma só)."""
    texto = HTML_COMMENT_RE.sub("", body).replace("\r\n", "\n")  # corpo de PR vem com CRLF
    linhas = [m.group("value").strip(" \t") for m in ORIGEM_RE.finditer(texto)]  # só espaço e tab, como a gramática
    return linhas, (ORIGEM_VALOR_RE.fullmatch(linhas[0]) if len(linhas) == 1 else None)


def check_origem(body: str, *, title: str | None = None, number: int | None = None,
                 created: dt.date | None = None, author: str = "",
                 frentes: list[Frente] | None = None, erros_frentes: list[str] | None = None,
                 verificar: Callable[[int], str | None] | None = None) -> list[str]:
    """T6: o PR de correção tem UMA linha `Origem do defeito: #N | anterior ao esquema | externo`."""
    if author in BOT_LOGINS or (created is not None and created < T6_GATE_START):
        return []
    refs = refs_citadas(body)
    if ruins := [e for e in erros_frentes or [] if any(r in e for r in refs)]:
        return [f"T6: frente citada não carrega: {ruins[0]}"]
    if not eh_correcao(title, body, frentes):
        return []
    linhas, valor = valor_de_origem(body)
    aviso = "T6: PR de correção sem uma linha 'Origem do defeito: #N' (ou 'anterior ao esquema', ou 'externo')"
    if not valor:
        return [f"{aviso}; achei {len(linhas)}" + (f": '{linhas[0][:60]}'" if linhas else "")]
    if valor.group("n"):
        n = int(valor.group("n"))
        if number is not None and n == number:
            return ["T6: a origem do defeito não pode ser o próprio PR"]
        if verificar and (motivo := verificar(n)):
            return [f"T6: {motivo}"]
    return []


def t6_do_pr(root: Path, pr: int, run=subprocess.run) -> list[str]:
    """T6 na fila: título e corpo finais, por `gh pr view` (nada passa pelo shell)."""
    try:
        info = ler_pr(pr, run=run)
        created = dt.date.fromisoformat(info["createdAt"][:10]) if info.get("createdAt") else None
    except (OSError, ValueError, KeyError) as exc:
        return [f"T6: não deu para ler o PR #{pr} ({exc})"]
    frentes, erros = carregar_frentes(root)
    return check_origem(info["body"], title=info.get("title"), number=pr, created=created,
                        author=info["author"], frentes=frentes,
                        erros_frentes=erros, verificar=partial(origem_mergeada, run=run))


def pr_do_ambiente(env=os.environ, run=subprocess.run) -> tuple[str, str | None, int | None]:
    """Corpo, título e número do PR das travas do corpo (DEV-2026-1407).

    Na CI do PR, corpo e título VIVOS por `gh pr view`: o payload do evento é o retrato da hora do push, e
    o rerun o reaproveita, então o corpo corrigido seguia reprovado até um commit vazio. Ler vivo faz o
    `gh run rerun --failed` bastar. Fora da CI, `PR_BODY` e `PR_TITLE` (o `make ready` os lê vivos pelo gh).
    Sem conseguir ler, levanta `OSError`: a trava reprova, nunca lê corpo velho nem vazio."""
    numero = int(env["PR_NUMBER"]) if env.get("PR_NUMBER", "").isdigit() else None
    if env.get("GITHUB_EVENT_NAME") != "pull_request":
        return env.get("PR_BODY", ""), env.get("PR_TITLE") or None, numero
    if numero is None:
        raise OSError("a CI do PR não passou PR_NUMBER: sem ele não sei qual corpo ler")
    info = ler_pr(numero, repo=env.get("GITHUB_REPOSITORY", ""), run=run)
    return info["body"], info.get("title") or None, numero


def isencao(files: list[str] | None, author: str = "", created: dt.date | None = None) -> str | None:
    """Por que o PR está fora das travas por PR (T2, T3, T4), ou ``None``. Declarado só aqui:
    o PR em voo criado antes de `FRENTES_GATE_START`, o Dependabot e o PR sem arquivo de código.
    Agente, skill e `settings.json` do `.claude/` mudam o comportamento dos agentes: contam
    como código. A implantação (`IMPLANTACAO`) não entra: é isenta só da T2, até `IMPLANTACAO_ATE`.
    Nada daqui isenta a abertura (`abertura_do_pr`)."""
    if created is not None and created < FRENTES_GATE_START:
        return f"PR criado antes de {FRENTES_GATE_START}, regra antiga"
    if author in BOT_LOGINS:
        return "Dependabot"
    if files is not None and all(is_doc(path) and not path.startswith(CODIGO_DE_AGENTE) for path in files):
        return "PR sem código"
    return None


def check_task(body: str, refs: list[str], *, created: dt.date | None,
               files: list[str] | None, frentes: list[Frente] | None,
               added: dict[str, int | None] | None = None,
               entrega: dict[str, Entrega] | None = None,
               status: dict[str, str] | None = None,
               citados: frozenset[str] = frozenset(),
               vigente: bool = False,
               feitos: frozenset[str] = frozenset(),
               dado_do_cest: bool = False) -> list[str]:
    """T2: PR de código cita uma frente ABERTA de `docs/frentes/` e uma `Tarefa: <n>` dela.
    T3: e o diff cabe no `pode_tocar` e no `teto_linhas` dessa tarefa (`check_scope`).
    T5: e, se é execução, o aceite fica como está ou é renomeado do pendente (`check_aceite`).

    Trilho rápido (`vigente`, sem a tag go-live-v1; DEV-2026-308): a ficha `"trilho": "rapido"` que o PR cita
    entra no próprio PR, já FECHADA, com o compromisso FEITO (`feitos`); a ficha e o arquivo do ledger dela
    contam no escopo, e o aceite não se confere pelo git: a prova é o vermelho-verde da CI.

    Sem a lista de arquivos (fora da CI, que passa `--pr-base`) não há como saber se o PR
    é de código, e a T2 não se aplica.

    `dado_do_cest` (`so_dado_do_cest`) dispensa só a frente; quem chama já conferiu que há compromisso.
    """
    if dado_do_cest:
        return []
    implantacao = IMPLANTACAO in refs and created is not None and created < IMPLANTACAO_ATE
    if files is None or frentes is None or isencao(files, created=created) or implantacao:
        return []
    rapidas = rapidas_do_pr(refs, files, frentes, vigente)
    # Na CI as frentes vêm do merge do PR: frente aberta no mesmo diff passaria a si mesma. A do trilho rápido é
    # a exceção: ela não abre, entra FECHADA, e a prova é o vermelho-verde, não o estado.
    if any(path.startswith("docs/frentes/") and path not in {ficha_de(r) for r in rapidas} for path in files):
        return ["T2: frente se abre e muda em PR só de docs do Chefe, nunca junto com código"]
    task = TASK_LINE_RE.search(body)
    number = int(task.group("n")) if task else None
    citadas = frentes_citadas(refs, number, frentes, rapidas)
    cited = [f for f, _ in citadas]
    if not cited:
        return [
            "T2: PR de código sem 'Compromisso:' de uma frente ABERTA em docs/frentes/ "
            f"(cita: {', '.join(refs) or 'nenhuma'}); quem abre a frente é o Chefe"
        ]
    if number is None:
        return [f"T2: PR de código sem a linha 'Tarefa: <n>' da frente {cited[0].id}"]
    com_tarefa = [(f, t) for f, t in citadas if t is not None]
    if not com_tarefa:
        return [f"T2: a tarefa {number} não existe em {', '.join(f.id for f in cited)}"]
    frente, tarefa = com_tarefa[0]  # o escopo é o da primeira; o aceite (T5) é o de toda frente citada
    if frente.id in rapidas:
        fecha = ([] if frente.estado == "FECHADA" else
                 [f"T2: trilho rápido: a ficha {frente.id} entra FECHADA no próprio PR (fecha no merge), está {frente.estado}"])
        fecha += [] if frente.id in feitos else [f"T2: trilho rápido: o compromisso {frente.id} entra FEITO no próprio PR, com a prova"]
        proprios = frozenset((ficha_de(frente.id), f"{LEDGER_DIR.as_posix()}/{frente.id}.json"))
        derivados = frozenset(d.registro for d in registros_derivados(files, tarefa["pode_tocar"], status, citados))
        return fecha + check_scope(frente.id, tarefa, files, added, derivados=derivados | proprios) + [
            erro for fr in cited if fr.id not in rapidas
            for erro in check_aceite(fr, next((t for f, t in com_tarefa if f is fr), {"pode_tocar": []}), entrega)]
    entregues = frozenset(
        p for f in aceites_da_tarefa(frente, number) for p in (caminho_pendente(f), f)
        if foi_entrega(*(entrega or {}).get(f, ((None, None),) * 2)))
    derivados = frozenset(d.registro for d in registros_derivados(files, tarefa["pode_tocar"], status, citados))
    return check_scope(frente.id, tarefa, files, added, entregues, derivados) + [
        erro for fr in cited for erro in check_aceite(fr, next((t for f, t in com_tarefa if f is fr), {"pode_tocar": []}), entrega)]


def ficha_de(ident: str) -> str:
    return f"{FRENTES_DIR.as_posix()}/{ident}.md"


def rapidas_do_pr(refs: Iterable[str], files: Iterable[str], frentes: list[Frente], vigente: bool) -> frozenset[str]:
    """As frentes de trilho rápido que o PR cita e cuja ficha está no diff dele; vazio com a tag go-live-v1."""
    no_diff = set(files)
    return frozenset(f.id for f in frentes if vigente and f.trilho == "rapido" and f.id in refs and ficha_de(f.id) in no_diff)


def frentes_citadas(refs: list[str], number: int | None, frentes: list[Frente],
                    rapidas: frozenset[str] = frozenset()) -> list[tuple[Frente, dict | None]]:
    """As abertas citadas, na ordem do corpo, com a tarefa `number` ou None (regra única da T2 e do revisor). A ficha
    de trilho rápido do próprio PR (`rapidas`) vale em qualquer estado: quem cobra a FECHADA é a T2."""
    def aberta(frente: Frente) -> bool:  # bootstrap: a frente PRONTA só vale para tarefa de aceite
        return frente.estado == "ABERTA" or frente.id in rapidas or (frente.estado == "PRONTA" and any(
            t.get("n") == number and t.get("papel") == "aceite" for t in frente.tarefas))

    por_id = {frente.id: frente for frente in frentes if aberta(frente)}
    return [(por_id[ref], next((t for t in por_id[ref].tarefas if t.get("n") == number), None))
            for ref in dict.fromkeys(refs) if ref in por_id]


def tarefa_do_pr(body: str, frentes: list[Frente], rapidas: frozenset[str] = frozenset()) -> tuple[Frente, dict] | None:
    """A frente e a tarefa do PR pelo corpo (`Compromisso:` e `Tarefa:`), pela regra da T2."""
    compromisso, task = COMMITMENT_LINE_RE.search(body), TASK_LINE_RE.search(body)
    if not (compromisso and task):
        return None
    citadas = frentes_citadas(REF_RE.findall(compromisso.group("value")), int(task.group("n")), frentes, rapidas)
    return next(((f, t) for f, t in citadas if t is not None), None)


def _glob_regex(pattern: str) -> re.Pattern[str]:
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + r"\Z")


def matches_scope(path: str, patterns: list[str]) -> bool:
    """Casador do `pode_tocar` (não é `fnmatch`, que deixa `*` atravessar `/`)."""
    return any(_glob_regex(pattern).match(path) for pattern in patterns)


def is_generated(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return (name in LOCKFILES or ".min." in name
            or matches_scope(path, list(ARQUIVOS_GERADOS)))


TETO_AJUSTADO_RE = re.compile(r"^[ \t]*Teto ajustado pelo Chefe:[ \t]*\S", re.MULTILINE | re.IGNORECASE)


def _teto_em(root: Path, rev: str, ficha: str, n: int, run=subprocess.run) -> int | None:
    """O `teto_linhas` da tarefa `n` da ficha na revisão `rev`; None se a ficha ou a tarefa não existe lá."""
    out = run(["git", "show", f"{rev}:{ficha}"], cwd=root, capture_output=True, text=True)
    tarefas = cabecalho(out.stdout).get("tarefas", []) if out.returncode == 0 else []
    return next((t.get("teto_linhas", TETO_LINHAS_PADRAO) for t in tarefas if t.get("n") == n), None)


def check_teto_nao_sobe(root: Path, base: str, ficha: str, n: int, body: str, run=subprocess.run) -> list[str]:
    """T3 (#5293): no trilho rápido o `teto_linhas` da ficha do PR não passa do valor dela no merge-base (ficha
    nova: a primeira versão no branch), salvo a linha `Teto ajustado pelo Chefe: <motivo>` no corpo. Só lê o git local."""
    git = lambda *a: run(["git", *a], cwd=root, capture_output=True, text=True)  # noqa: E731
    if git("rev-parse", "--git-dir").returncode:
        return [f"T3: sem .git aqui, não deu para conferir o teto da tarefa {n} de {ficha}; rode no checkout do branch"]
    try:
        _garante_commit(root, base, run)
        esquerda = _esquerda(root, base, run)
        antes = _teto_em(root, esquerda, ficha, n, run)
        if antes is None:  # ficha nova no PR: a primeira versão dela no branch
            nova = git("log", "--reverse", "--diff-filter=A", "--format=%H", f"{esquerda}..HEAD", "--", ficha).stdout.split()
            antes = _teto_em(root, nova[0], ficha, n, run) if nova else None
        atual = _teto_em(root, "HEAD", ficha, n, run)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        return [f"T3: não deu para ler o histórico de {ficha} e conferir o teto: {exc}"]
    if antes is None or atual is None:
        return [f"T3: não deu para achar a tarefa {n} de {ficha} no histórico (raso?); busque-o inteiro para conferir o teto"]
    if atual > antes and not TETO_AJUSTADO_RE.search(body):
        return [f"T3: o teto_linhas da tarefa {n} de {ficha} subiu de {antes} para {atual} no PR; o teto é do Chefe: "
                "divida o conserto, ou o Chefe põe 'Teto ajustado pelo Chefe: <motivo>' no corpo"]
    return []


def check_scope(frente_id: str, tarefa: dict, files: list[str],
                added: dict[str, int | None] | None, entregues: frozenset[str] = frozenset(),
                derivados: frozenset[str] = frozenset()) -> list[str]:
    """T3: cada arquivo do PR casa um padrão do `pode_tocar`; linhas adicionadas até o teto. Os
    `entregues` (o par `R100 <pendente> <final>` de um aceite, T5) contam como dentro do escopo
    e não somam linhas: um renomeio puro não acrescenta nenhuma. Os `derivados` (registros que a fonte
    do diff puxa, `registros_derivados`) entram no escopo, e as linhas deles contam no teto."""
    errors = [
        f"T3: {path} fora do pode_tocar da tarefa {tarefa['n']} de {frente_id}"
        for path in files
        if path not in entregues and path not in derivados and not matches_scope(path, tarefa["pode_tocar"])
    ]
    if added is not None:
        teto = tarefa.get("teto_linhas", TETO_LINHAS_PADRAO)
        total = sum(n or 0 for path, n in added.items() if path not in entregues and not is_generated(path))
        if total > teto:
            errors.append(
                f"T3: {total} linhas adicionadas, o teto da tarefa {tarefa['n']} de {frente_id} é {teto} "
                "(sem lockfile, binário nem contrato gerado); a frente está grande, o Chefe a parte"
            )
    return errors


# DEV-2026-185 t3: registros que um portão confere e que mudam quando a FONTE dele muda. Um registro
# derivado está no escopo da T3 só quando a fonte está no diff E dentro do `pode_tocar`.
UNITS_MANIFESTO = "docs/architecture/orchestrator-units.json"
REGISTROS_ORQUESTRADOR = (UNITS_MANIFESTO, "docs/architecture/orchestrator-inventory.json",
                          "docs/architecture/orchestrator-unit.schema.json",
                          "docs/architecture/orchestrator-instance-debt.json")
REGISTROS_CUSTO = ("scripts/test-shard-weights.json", "scripts/test-cost-baseline.json")


class Derivado(NamedTuple):
    registro: str
    portao: str
    fonte: str  # o item do `pode_tocar` que casa o caminho de origem


def registros_derivados(caminhos: Iterable[str], pode_tocar: list[str], status: dict[str, str] | None = None,
                        citados: frozenset[str] = frozenset()) -> list[Derivado]:
    """Os registros derivados que `caminhos` puxa, cada um com o portão e a fonte (item do `pode_tocar`).

    `orchestrator-governance`: os quatro registros do orquestrador quando o caminho é `.py` de
    `shopman/shop/` fora de `tests/` e `migrations/`, ou teste citado em `orchestrator-units.json`
    (`citados`, lido da base) apagado ou renomeado. `test-cost`: os dois de custo quando `test_*.py`
    sob `shopman/` ou `packages/` é adicionado ou apagado (renomear é as duas coisas).
    `status` é o de `git diff --name-status --no-renames` (`A`/`M`/`D`); sem ele (o brief, que
    aplica isto aos itens do `pode_tocar`) o caminho vale para qualquer gesto. Só vale o caminho
    que casa algum item do `pode_tocar`. Fonte única do escopo da T3 e do brief da T4."""
    achados: dict[str, Derivado] = {}
    for caminho in caminhos:
        item = next((p for p in pode_tocar if p == caminho or matches_scope(caminho, [p])), None)
        if item is None:
            continue
        gesto = None if status is None else status.get(caminho, "M")
        partes, nome = caminho.split("/"), caminho.rsplit("/", 1)[-1]
        cria_ou_apaga = gesto in (None, "A", "D")
        orquestrador = (caminho.startswith("shopman/shop/") and nome.endswith(".py")
                        and not {"tests", "migrations"} & set(partes[:-1])
                        or caminho in citados and gesto in (None, "D"))
        custo = (nome.startswith("test_") and nome.endswith(".py") and caminho.startswith(("shopman/", "packages/"))
                 and cria_ou_apaga)
        for achou, portao, registros in ((orquestrador, "orchestrator-governance", REGISTROS_ORQUESTRADOR),
                                         (custo, "test-cost", REGISTROS_CUSTO)):
            for registro in registros if achou else ():
                achados.setdefault(registro, Derivado(registro, portao, item))
    return list(achados.values())


def citados_no_manifesto(root: Path, ref: str, run=subprocess.run) -> frozenset[str]:
    """Os testes que `orchestrator-units.json` cita em `ref` (vazio se o arquivo não existe lá)."""
    show = run(["git", "show", f"{ref}:{UNITS_MANIFESTO}"], cwd=root, capture_output=True, text=True)
    try:
        units = json.loads(show.stdout)["units"] if show.returncode == 0 else []
    except (ValueError, KeyError, TypeError):
        units = []
    return frozenset(t.split("::")[0] for u in units for t in u.get("tests", []))


def aceite_alteravel(frente: Frente, tarefa: dict) -> list[str]:
    """Arquivos de aceite que esta tarefa pode alterar: reparo cujo defeito é o próprio teste, sem
    pendente a entregar (caso DEV-2026-167). O reparo com pendente entrega o final por `git mv`,
    sem mudar um byte (#4552): o final no `pode_tocar` existe só para a T3 casar o `R100`. Vazio
    para as demais."""
    if frente.tipo != "reparo":
        return []
    entregues = {
        final
        for outra in frente.tarefas if outra.get("papel") == "aceite"
        for final in frente.aceite
        if matches_scope(caminho_pendente(final), outra.get("pode_tocar", []))
    }
    return [path for path in frente.aceite
            if path not in entregues and matches_scope(path, tarefa["pode_tocar"])]


def foi_entrega(antes: Blobs, depois: Blobs) -> bool:
    """O pendente virou o final byte a byte: (X, None) na base, (None, X) no HEAD."""
    return antes[0] is not None and antes[1] is None and depois == (None, antes[0])


def aceites_da_tarefa(frente: Frente, n: int) -> tuple[str, ...]:
    """Os finais do `aceite` que a tarefa `n` entrega: os que casam o `pode_tocar` dela. Uma fonte
    só, da T3 (o par entregue sai do escopo) e do brief (o `git mv` que o executor recebe)."""
    tarefa = next((t for t in frente.tarefas if t.get("n") == n), None)
    return tuple(f for f in frente.aceite if tarefa and matches_scope(f, tarefa["pode_tocar"]))


def check_aceite(frente: Frente, tarefa: dict, entrega: dict[str, Entrega] | None) -> list[str]:
    """T5, em qualquer papel: o final de cada aceite só muda por entrega do pendente, byte a byte
    (exceção: o reparo sem pendente, cujo defeito é o próprio teste). Fora da tarefa de aceite o
    par todo fica como está ou o pendente vira o final; nela o pendente é escrito à vontade (T3 o
    limita), mas o final não é escrito direto. A entrega se cobra no fechamento
    (`checar_entrega`). Sem a resposta do git (fora da CI) não há o que conferir."""
    if entrega is None:
        return []
    livres = aceite_alteravel(frente, tarefa)
    escreve = tarefa.get("papel") == "aceite"

    def ruim(par: tuple[Blobs, Blobs]) -> bool:
        return not foi_entrega(*par) and (par[1][1] != par[0][1] if escreve else par[1] != par[0])

    return [f"T5: o aceite {final} só pode ficar como está ou ser renomeado do pendente, sem mudar um byte"
            for final in frente.aceite if final not in livres and (par := entrega.get(final)) and ruim(par)]


def _garante_commit(root: Path, sha: str, run=subprocess.run) -> None:
    """Busca o commit só se ele falta, e raso só em repositório já raso (o checkout da CI): fetch
    `--depth=1` num repositório completo grava `.git/shallow` e corta o histórico de todas as
    worktrees (03/12/2026)."""
    def git(*args: str, check: bool = True):
        return run(["git", *args], cwd=root, check=check, capture_output=True, text=True)

    if git("cat-file", "-e", f"{sha}^{{commit}}", check=False).returncode != 0:
        shallow = git("rev-parse", "--is-shallow-repository").stdout.strip() == "true"
        git("fetch", "--no-tags", *(["--depth=1"] if shallow else []), "origin", sha)


def _comparar_com(root: Path, base: str, run=subprocess.run) -> list[str]:
    """Os argumentos de `git diff` que isolam o PR. Na CI de `pull_request` o checkout é o merge
    do PR sobre o main de agora (`GITHUB_REF` = `refs/pull/<n>/merge`): o primeiro pai é esse
    main, e pai1..HEAD é só o PR; a `base` do evento fica velha quando o main anda depois. Os
    pais saem do objeto cru (`cat-file`): `rev-list` e `HEAD^1` respeitam o enxerto do checkout
    raso (mesma razão de `check_adr015._head_parents`). Em qualquer outro caso (local, branch
    com merge do main) vale a mudança líquida do branch: `base...HEAD`, sem adivinhar por pais."""
    if not re.fullmatch(r"refs/pull/[^/]+/merge", os.environ.get("GITHUB_REF", "")):
        return [f"{base}...HEAD"]
    header = run(["git", "cat-file", "commit", "HEAD"], cwd=root, check=True,
                 capture_output=True, text=True).stdout.split("\n\n", 1)[0]
    parent = next(line.split()[1] for line in header.splitlines() if line.startswith("parent "))
    _garante_commit(root, parent, run)
    return [parent, "HEAD"]


def pr_files(root: Path, base: str, run=subprocess.run) -> list[str]:
    """O que o PR muda: na CI o checkout é o merge do PR (HEAD) sobre o main."""
    _garante_commit(root, base, run)
    out = run(["git", "diff", "--name-only", "--no-renames", *_comparar_com(root, base, run)], cwd=root, check=True,
              capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if line]


def pr_added(root: Path, base: str, run=subprocess.run) -> dict[str, int | None]:
    """Linhas adicionadas por arquivo (`None` em binário). Chame depois de `pr_files`, que
    garante a base no repositório (sem fetch aqui)."""
    out = run(["git", "diff", "--numstat", "--no-renames", *_comparar_com(root, base, run)],
              cwd=root, check=True, capture_output=True, text=True).stdout
    added: dict[str, int | None] = {}
    for line in out.splitlines():
        count, _, path = line.split("\t", 2)
        added[path] = None if count == "-" else int(count)
    return added


def _esquerda(root: Path, base: str, run=subprocess.run) -> str:
    """O lado da base da comparação de `pr_files`."""
    alvo = _comparar_com(root, base, run)
    return alvo[0] if len(alvo) == 2 else run(
        ["git", "merge-base", base, "HEAD"], cwd=root, check=True, capture_output=True, text=True).stdout.strip()


def pr_status(root: Path, base: str, run=subprocess.run) -> dict[str, str]:
    """Gesto por arquivo (`A`, `M`, `D`; renomear é `D` e `A`), da mesma comparação de `pr_files`."""
    out = run(["git", "diff", "--name-status", "--no-renames", *_comparar_com(root, base, run)], cwd=root,
              check=True, capture_output=True, text=True).stdout
    return {path: line[0] for line in out.splitlines() if line for path in [line.split("\t", 1)[1]]}


def so_dado_do_cest(root: Path, base: str, run=subprocess.run) -> bool:
    """O PR só troca o conteúdo dos dois arquivos de `DADO_DO_CEST`, ou só a data da conferência no `sources.json`.

    Nenhum outro arquivo, e nenhum apagado, renomeado, virado link ou com a permissão mudada (o modo sai do `--raw`; o
    `--name-status` diria só `M`). O que mudou dentro do `sources.json` quem decide é `_so_a_entrada_do_cest`."""
    out = run(["git", "diff", "--raw", "--no-renames", *_comparar_com(root, base, run)], cwd=root, check=True,
              capture_output=True, text=True).stdout
    gestos = {path: meta.split() for meta, path in (line.split("\t", 1) for line in out.splitlines() if line)}
    if FONTES_DO_CEST not in gestos or not gestos.keys() <= {TABELA_DO_CEST, FONTES_DO_CEST} or any(
            (antes, depois, gesto) != (":100644", "100644", "M") for antes, depois, _, _, gesto in gestos.values()):
        return False
    antes, depois = (run(["git", "show", f"{rev}:{FONTES_DO_CEST}"], cwd=root, check=True, capture_output=True,
                         text=True).stdout for rev in (_esquerda(root, base, run), "HEAD"))
    try:
        return _so_a_entrada_do_cest(json.loads(antes), json.loads(depois), com_tabela=TABELA_DO_CEST in gestos)
    except (ValueError, TypeError, KeyError, AttributeError):
        return False  # não se lê como as fontes que o gerador grava


def _so_a_entrada_do_cest(antes: dict, depois: dict, *, com_tabela: bool) -> bool:
    """Compara como dado, não como texto. Com a tabela, muda a entrada `cest`, sem perder nem ganhar chave (só a
    `checked_on` pode nascer) e sem a data da conferência voltar; sem a tabela, só a `checked_on` anda, para a frente."""
    def fora(fontes: dict, *chaves: str) -> str:
        return json.dumps({k: v for k, v in fontes.items() if k not in chaves}, sort_keys=True)

    def conferida(cest: dict) -> dt.date:
        return dt.date.fromisoformat(cest.get("checked_on", cest["read_on"]))

    velha, nova = antes["cest"], depois["cest"]
    if fora(antes, "cest") != fora(depois, "cest") or not velha.keys() <= nova.keys() <= velha.keys() | {"checked_on"}:
        return False
    if com_tabela:
        return conferida(nova) >= conferida(velha)
    return fora(velha, "checked_on") == fora(nova, "checked_on") and conferida(nova) > conferida(velha)


def ledger_no_origin_main(root: Path, ref: str, run=subprocess.run) -> bool:
    """O arquivo do ledger de `ref` existe em `origin/main` (`git cat-file -e`)."""
    return run(["git", "cat-file", "-e", f"origin/main:{LEDGER_DIR}/{ref}.json"], cwd=root,
               capture_output=True).returncode == 0


def pr_entrega(root: Path, base: str, frentes: list[Frente], run=subprocess.run) -> dict[str, Entrega]:
    """Por aceite final: os blobs do par (pendente, final) na base e no HEAD (`git rev-parse`).
    A base é a de `pr_files` e `pr_added` (`_comparar_com`). Chame depois de `pr_files`."""
    esquerda = _esquerda(root, base, run)

    def blob(commit: str, caminho: str) -> str | None:
        saida = run(["git", "rev-parse", f"{commit}:{caminho}"], cwd=root, capture_output=True, text=True)
        return saida.stdout.strip() if saida.returncode == 0 else None

    def par(commit: str, final: str) -> Blobs:
        return blob(commit, caminho_pendente(final)), blob(commit, final)

    return {f: (par(esquerda, f), par("HEAD", f)) for fr in frentes for f in fr.aceite}


def blobs_regulares(root: Path, ref: str, caminhos: list[str], run=subprocess.run) -> set[str]:
    """Os `caminhos` que existem em `ref` como arquivo regular (modo 100644 ou 100755; nunca árvore,
    symlink nem submódulo), por `git ls-tree`, sem ler o conteúdo."""
    saida = run(["git", "ls-tree", "-z", ref, "--", *caminhos], cwd=root, check=True,
                capture_output=True, text=True).stdout if caminhos else ""
    itens = (item.partition("\t") for item in saida.split("\0") if item)
    return {caminho for meta, _, caminho in itens if meta.split()[0] in ("100644", "100755")}


def frentes_que_abrem(root: Path, base: str, frentes: list[Frente],
                      run=subprocess.run) -> list[tuple[Frente, tuple[str, ...]]]:
    """As frentes ABERTA no HEAD que, na `base`, não existiam, não estavam ABERTA, tinham outro
    `tipo` ou outro `aceite`; cada uma com o `aceite` que tinha na base."""
    abrindo = []
    for frente in frentes:
        if frente.estado != "ABERTA":
            continue
        show = run(["git", "show", f"{base}:{FRENTES_DIR}/{frente.id}.md"], cwd=root, capture_output=True, text=True)
        try:
            antes = cabecalho(show.stdout) if show.returncode == 0 else {}
            aceite_antes = aceite_da_ficha(antes)
        except ValueError:
            antes, aceite_antes = {}, ()
        if (antes.get("estado"), antes.get("tipo"), aceite_antes) != ("ABERTA", frente.tipo, frente.aceite):
            abrindo.append((frente, aceite_antes))
    return abrindo


def check_abertura(root: Path, base: str, frentes: list[Frente], run=subprocess.run) -> list[str]:
    """T5: a frente só vai a ABERTA com a prova no main (`base`): o pendente de cada `aceite` como
    arquivo regular; ou o final, se já estava no `aceite` dela na base (reabertura) ou se um reparo
    pode alterá-lo (`aceite_alteravel`). `remocao` não tem pendente."""
    erros = []
    for frente, aceite_antes in frentes_que_abrem(root, base, frentes, run):
        if frente.tipo == "remocao":
            continue
        if not frente.aceite:
            erros.append(f"T5: frente {frente.id} abre sem aceite declarado em 'aceite'")
        no_main = blobs_regulares(root, base, [c for f in frente.aceite for c in (caminho_pendente(f), f)], run)
        livres = {f for tarefa in frente.tarefas for f in aceite_alteravel(frente, tarefa)}
        erros += [f"T5: frente {frente.id} abre sem o aceite pendente {caminho_pendente(f)} no main"
                  for f in frente.aceite if caminho_pendente(f) not in no_main
                  and not (f in no_main and (f in aceite_antes or f in livres))]
    return erros


def abertura_do_pr(root: Path, base: str, frentes: list[Frente], run=subprocess.run) -> tuple[list[str], list[str]]:
    """(erros, avisos) da T5 da abertura, num caminho próprio do `main` (roda também no PR só de
    docs; `isencao` não a isenta). A base e o "main" são o ref esquerdo de `_comparar_com`: na CI,
    o primeiro pai do merge do PR, que `pr_files` já deixou no checkout (nenhum fetch aqui). Fora
    da CI esse ref não existe e a abertura não se confere. A fila e o `make ready` não passam
    `--pr-base`: lá ela não roda."""
    try:
        alvo = _comparar_com(root, base, run)
        if len(alvo) != 2:
            return [], ["T5: a abertura de frente não se conferiu: o main dela é o primeiro pai do merge do PR, só na CI"]
        return check_abertura(root, alvo[0], frentes, run), []
    except (OSError, subprocess.CalledProcessError) as exc:
        return [f"T5: não deu para conferir a abertura de frente contra o main: {exc}"], []


# ── ID novo sem colisão com o que está em voo ─────────────────────────


def next_id(entries: list[Entry], year: int, taken: set[str] | None = None) -> str:
    prefix = f"DEV-{year}-"
    ids = {entry.id for entry in entries} | set(taken or ())
    numbers = [
        int(ref.rsplit("-", 1)[1])
        for ref in ids
        if ref.startswith(prefix) and ref.rsplit("-", 1)[1].isdigit()
    ]
    return f"{prefix}{max(numbers, default=0) + 1:03d}"


class InflightError(RuntimeError):
    """Não deu para saber o que está em voo; o ID novo poderia colidir."""


_FILE_ID_RE = re.compile(r"(DEV-\d{4}-\d{3,})\.json")


def _git(root: Path, *args: str, run=subprocess.run):
    return run(["git", "-C", str(root), *args], capture_output=True, text=True)


def ids_in_refs(root: Path, refs: list[str], run=subprocess.run) -> set[str]:
    """IDs dos arquivos por entrada em cada ref.

    Uma chamada de `git grep` cobre todas as refs de uma vez; é o que mantém o
    intake rápido com dezenas de PRs abertos.
    """
    found: set[str] = set()
    if not refs:
        return found
    result = _git(root, "grep", "-I", "-F", "-e", '"id"', *refs, "--", str(LEDGER_DIR), run=run)
    if result.returncode not in (0, 1):
        raise InflightError(f"git grep: {result.stderr.strip()[:160]}")
    for line in result.stdout.splitlines():
        # formato: <ref>:<caminho>:<conteúdo>
        match = _FILE_ID_RE.search(line)
        if match:
            found.add(match.group(1))
    return found


def ids_in_worktrees(root: Path, run=subprocess.run) -> set[str]:
    """Arquivo criado e ainda não commitado em qualquer worktree deste clone."""
    found: set[str] = set()
    result = _git(root, "worktree", "list", "--porcelain", run=run)
    if result.returncode != 0:
        return found
    for line in result.stdout.splitlines():
        if not line.startswith("worktree "):
            continue
        directory = Path(line[len("worktree ") :]) / LEDGER_DIR
        if directory.is_dir():
            for path in directory.glob("DEV-*.json"):
                match = _FILE_ID_RE.fullmatch(path.name)
                if match:
                    found.add(match.group(1))
    return found


def open_pr_heads(root: Path, run=subprocess.run) -> list[str]:
    try:
        result = run(
            [
                "gh",
                "pr",
                "list",
                "--state",
                "open",
                "--limit",
                "300",
                "--json",
                "headRefName",
                "-q",
                ".[].headRefName",
            ],
            capture_output=True,
            text=True,
            cwd=str(root),
        )
    except FileNotFoundError as exc:
        raise InflightError("gh não encontrado") from exc
    if result.returncode != 0:
        raise InflightError(f"gh pr list: {result.stderr.strip()[:160]}")
    return sorted({head for head in result.stdout.split() if head})


def inflight_ids(root: Path, *, offline: bool = False, run=subprocess.run) -> set[str]:
    """IDs já usados fora do `main` local: PRs abertos, branches locais e worktrees.

    O defeito (18/11/2026): `make intake` olhava só o `main`, e dois PRs abertos
    nasceram com o mesmo DEV-2026-051. Sem `gh` ou sem rede, falha alto: um ID
    chutado custa mais que um intake que pede para rodar de novo.
    """
    refs: list[str] = []
    local = _git(root, "for-each-ref", "--format=%(refname)", "refs/heads", run=run)
    if local.returncode == 0:
        refs += [ref for ref in local.stdout.split() if ref]
    if not offline:
        heads = sorted(set(open_pr_heads(root, run=run)) | {"main"})
        fetched = _git(
            root,
            "fetch",
            "--quiet",
            "--no-tags",
            "origin",
            *[f"+refs/heads/{head}:refs/remotes/origin/{head}" for head in heads],
            run=run,
        )
        if fetched.returncode != 0:
            raise InflightError(f"git fetch: {fetched.stderr.strip()[:160]}")
        refs += [f"refs/remotes/origin/{head}" for head in heads]
        reservados = ids_reservados(root, run=run)
    else:
        reservados = set()
    return ids_in_refs(root, refs, run=run) | ids_in_worktrees(root, run=run) | reservados


RESERVA_NS = "refs/compromissos"
_RESERVA_RE = re.compile(r"refs/compromissos/(DEV-\d{4}-\d{3,})$")


def ids_reservados(root: Path, run=subprocess.run) -> set[str]:
    """IDs já reservados no remoto (`refs/compromissos/*`), de qualquer branch ou máquina."""
    result = _git(root, "ls-remote", "origin", f"{RESERVA_NS}/*", run=run)
    if result.returncode != 0:
        raise InflightError(f"git ls-remote: {result.stderr.strip()[:160]}")
    return {m.group(1) for line in result.stdout.splitlines() if (m := _RESERVA_RE.search(line))}


def reservar_id(root: Path, ident: str, run=subprocess.run) -> bool:
    """Reserva `ident` no remoto, atômico: True se foi nosso, False se outro já tinha.

    O push cria `refs/compromissos/<id>` apontando a um blob e só vale se a ref NÃO
    existe (`--force-with-lease=<ref>:` com valor esperado vazio): o servidor recusa a
    segunda criação (o objeto é único por tentativa, senão o push seria um no-op). Rede fora é InflightError, nunca
    "não reservou, segue".
    """
    ref = f"{RESERVA_NS}/{ident}"
    # Objeto único por tentativa: com o mesmo objeto o push seria "já está em dia"
    # e voltaria sucesso sem reservar nada.
    blob = run(
        ["git", "-C", str(root), "hash-object", "-w", "--stdin"],
        input=f"{ident} {uuid.uuid4()}\n", capture_output=True, text=True,
    )
    if blob.returncode != 0:
        raise InflightError(f"git hash-object: {blob.stderr.strip()[:160]}")
    sha = blob.stdout.strip()
    pushed = _git(root, "push", "--quiet", f"--force-with-lease={ref}:", "origin", f"{sha}:{ref}", run=run)
    if pushed.returncode == 0:
        return True
    existe = _git(root, "ls-remote", "origin", ref, run=run)
    if existe.returncode == 0 and existe.stdout.strip():
        return False
    raise InflightError(f"git push {ref}: {pushed.stderr.strip()[:160]}")


def _clean(value: str) -> str:
    return " ".join(value.replace("|", "/").split())


def append_entry(
    root: Path,
    *,
    quote: str,
    tipo: str,
    dono: str,
    origem: str,
    revisar_em: str,
    gatilho: str = "-",
    compromisso: str = "",
    estado: str = "ABERTO",
    prova: str = "-",
    taken: set[str] | None = None,
    reservar: Callable[[str], bool] | None = None,
) -> Entry:
    """Cria `commitments/DEV-AAAA-NNN.json`. `taken`: IDs em voo, que o novo pula.

    `reservar(id)` é a reserva atômica no remoto (`reservar_id`): se devolve False o ID
    é de outro e o próximo número é tentado. Só o ID reservado vira arquivo.
    """
    entries, errors = load_entry_files(root)
    if errors:
        raise SystemExit("ledger inválido, conserte antes de adicionar:\n  " + "\n  ".join(errors))
    today = dt.date.today()
    taken = set(taken or ())
    while True:
        ident = next_id(entries, today.year, taken)
        if reservar is None or reservar(ident):
            break
        taken.add(ident)
    entry = Entry(
        id=ident,
        tipo=tipo,
        origem=_clean(origem),
        compromisso=_clean(compromisso or quote),
        dono=_clean(dono),
        criado=today.isoformat(),
        revisar_em=revisar_em,
        gatilho=_clean(gatilho),
        estado=estado,
        prova=_clean(prova),
    )
    write_entry(root, entry)
    return entry


# ── Relatórios ────────────────────────────────────────────────────────


def _report_table(entries: list[Entry]) -> str:
    """O índice legível, gerado na hora. Nunca é commitado: arquivo único é conflito."""
    lines = [
        "| " + " | ".join(COLUMNS) + " |",
        "|" + "---|" * len(COLUMNS),
    ]
    for entry in sorted(entries, key=lambda entry: entry.id):
        lines.append(
            "| " + " | ".join(_clean(getattr(entry, column)) for column in COLUMNS) + " |"
        )
    return "\n".join(lines) + "\n"


def _report_issue(
    entries: list[Entry],
    legacy: list[dict[str, str]],
    orphans: list[dict],
    today: dt.date,
) -> str:
    lines = [
        f"<!-- commitments-overdue: {len(entries) + len(legacy) + len(orphans)} -->",
        f"## Compromissos vencidos em {today.isoformat()}",
        "",
        "Itens abertos cuja data de revisão passou. Isto não bloqueia merge; é a lista",
        "de trabalho da semana. Fechar um item exige prova (PR, commit ou decisão de",
        f"quem descartou), escrita no arquivo do item em `{LEDGER_DIR}/`.",
        "",
        "| id | venceu em | dono | o que é | origem |",
        "|---|---|---|---|---|",
    ]
    for entry in entries:
        lines.append(
            f"| {entry.id} | {entry.revisar_em} | {entry.dono} | "
            f"{_clean(entry.compromisso)} | {_clean(entry.origem)} |"
        )
    for item in legacy:
        lines.append(
            f"| {item['id']} (legado) | {item['venceu']} | {item['dono']} | "
            f"{item['o_que']} | {item['origem']} |"
        )
    if not entries and not legacy:
        lines.append("| - | - | - | Nada vencido. | - |")
    if orphans:
        lines += [
            "",
            "### Issues abertas com label e sem entrada no ledger",
            "",
            "| issue | criada em | título |",
            "|---|---|---|",
        ]
        for issue in orphans:
            lines.append(
                f"| [#{issue['number']}]({issue.get('url', '')}) | "
                f"{issue.get('createdAt', '')[:10]} | {issue.get('title', '')} |"
            )
    lines += [
        "",
        "O job semanal atualiza esta issue. Quando a lista zera, ela fecha sozinha.",
    ]
    return "\n".join(lines) + "\n"


def _report_text(
    entries: list[Entry],
    errors: list[str],
    legacy,
    orphans,
    today,
    *,
    show_overdue: bool = True,
) -> str:
    open_count = len([entry for entry in entries if not entry.terminal])
    lines = [
        f"ledger: {len(entries)} entradas, {open_count} abertas, "
        f"{len(overdue(entries, today))} vencidas"
    ]
    for error in errors:
        lines.append(f"[FAIL] {error}")
    if not errors:
        lines.append("[OK] ledger válido")
    if show_overdue and legacy:
        plural = (
            "decisão legada vencida"
            if len(legacy) == 1
            else "decisões legadas vencidas"
        )
        lines.append(f"[WARN] {len(legacy)} {plural} em DECISIONS.md")
    expired = overdue(entries, today)
    if show_overdue and (expired or legacy):
        lines.append("")
        lines.append("VENCIDOS:")
        for entry in expired:
            lines.append(
                f"  {entry.id}  venceu {entry.revisar_em}  {entry.dono}  "
                f"{entry.compromisso}  ({entry.origem})"
            )
        for item in legacy:
            lines.append(
                f"  {item['id']}  venceu {item['venceu']}  {item['dono']}  "
                f"{item['o_que']}  (legado)"
            )
    if show_overdue and orphans:
        lines.append("")
        lines.append("ISSUES ABERTAS COM LABEL E SEM ENTRADA NO LEDGER:")
        for issue in orphans:
            lines.append(
                f"  #{issue['number']}  {issue.get('createdAt', '')[:10]}  "
                f"{issue.get('title', '')}"
            )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help="raiz do repo")
    parser.add_argument("--today", help="data de referência (YYYY-MM-DD), para teste")
    parser.add_argument("--pr-body", type=Path, help="arquivo com o corpo do PR")
    parser.add_argument("--pr-body-env", action="store_true", help="lê o corpo de PR_BODY")
    parser.add_argument("--pr-created", help="data de criação do PR (YYYY-MM-DD)")
    parser.add_argument("--author", default="", help="login do autor do PR")
    parser.add_argument("--t6-pr", type=int, help="só a T6 deste PR, lendo título e corpo por gh (a fila)")
    parser.add_argument(
        "--pr-base",
        default=os.environ.get("PR_BASE_SHA", ""),
        help="SHA da base do PR (default: PR_BASE_SHA); liga a T2 com os arquivos do PR",
    )
    parser.add_argument(
        "--known-issues",
        default="",
        help="números de issue abertas com label, separados por vírgula (teste local)",
    )
    parser.add_argument(
        "--format",
        choices=("text", "json", "issue", "table"),
        default="text",
        help="table: o índice legível de todas as entradas (gerado, nunca commitado)",
    )
    parser.add_argument("--no-fail-overdue", action="store_true")
    parser.add_argument(
        "--with-issues",
        action="store_true",
        help="inclui issues abertas com label (gh) e aponta as que não têm entrada",
    )
    parser.add_argument("--add", action="store_true", help="registra uma entrada e imprime o ID")
    parser.add_argument(
        "--offline",
        action="store_true",
        help="com --add: não consulta PRs abertos (só branches locais e worktrees). "
        "Risco de colisão com PR em voo",
    )
    parser.add_argument("--quote", default="", help="fala literal do dono")
    parser.add_argument("--compromisso", default="", help="resumo de uma linha (default: a fala)")
    parser.add_argument("--tipo", default="solicitacao", choices=sorted(TYPES))
    parser.add_argument("--dono", default="Engenharia")
    parser.add_argument("--origem", default="chat")
    parser.add_argument("--gatilho", default="-")
    parser.add_argument("--estado", default="ABERTO", choices=sorted(STATES))
    parser.add_argument("--prova", default="-")
    parser.add_argument("--revisar-em", help="YYYY-MM-DD (default: hoje + 7)")
    args = parser.parse_args(argv)

    today = dt.date.fromisoformat(args.today) if args.today else dt.date.today()
    root = args.root

    if args.t6_pr:
        errors = t6_do_pr(root, args.t6_pr)
        for error in errors:
            print(f"[FAIL] {error}", file=sys.stderr)
        return 1 if errors else 0

    if args.add:
        if not args.quote.strip():
            parser.error("--add exige --quote com a fala do dono")
        try:
            taken = inflight_ids(root, offline=args.offline)
        except InflightError as exc:
            print(
                f"[FAIL] não deu para ver os IDs em voo ({exc}).\n"
                "O ID novo poderia ser o mesmo de um PR aberto (foi o DEV-2026-051 em "
                "18/11/2026). Rode de novo com rede e `gh auth status` ok, ou, sabendo "
                "do risco, `make intake ... offline=1`.",
                file=sys.stderr,
            )
            return 2
        review = args.revisar_em or (today + dt.timedelta(days=7)).isoformat()
        try:
            entry = append_entry(
                root,
                quote=args.quote,
                tipo=args.tipo,
                dono=args.dono,
                origem=args.origem,
                revisar_em=review,
                gatilho=args.gatilho,
                compromisso=args.compromisso,
                estado=args.estado,
                prova=args.prova,
                taken=taken,
                reservar=None if args.offline else partial(reservar_id, root),
            )
        except InflightError as exc:
            print(
                f"[FAIL] não deu para reservar o ID no remoto ({exc}).\n"
                "Sem a reserva o ID poderia sair igual ao de outra sessão. Rode de novo com "
                "rede e acesso ao `origin`, ou, sabendo do risco, `make intake ... offline=1`.",
                file=sys.stderr,
            )
            return 2
        print(entry.id)
        label = "Compromisso" if entry.tipo in {"solicitacao", "compromisso"} else "Referência"
        print(f"{label}: {entry.id}")
        print(f"arquivo: {LEDGER_DIR}/{entry.id}.json", file=sys.stderr)
        return 0

    entries, errors = load_entry_files(root)
    errors += validate(entries, today)
    warnings: list[str] = []
    legacy = legacy_overdue(root, today)
    orphans: list[dict] = []
    issue_errors: list[str] = []
    known_issues: set[int] | None = None
    if args.with_issues:
        issues, issue_errors = fetch_issues()
        orphans = orphan_issues(root, issues)
        if not issue_errors:
            known_issues = {issue["number"] for issue in issues}
    if args.known_issues:
        known_issues = {
            int(number) for number in args.known_issues.split(",") if number.strip()
        }

    body = None
    title: str | None = None
    number: int | None = None
    if args.pr_body_env:
        try:  # na CI do PR, vivos pela API; fora dela, por ambiente, nunca pelo shell
            body, title, number = pr_do_ambiente()
        except OSError as exc:
            errors.append(f"corpo do PR: {exc}")
    elif args.pr_body:
        if not args.pr_body.exists():
            errors.append(f"corpo de PR não encontrado: {args.pr_body}")
        else:
            body = args.pr_body.read_text(encoding="utf-8")
    if body is not None:
        created = (
            dt.date.fromisoformat(args.pr_created[:10]) if args.pr_created else None
        )
        files: list[str] | None = None
        frentes: list[Frente] | None = None
        added: dict[str, int | None] | None = None
        entrega: dict[str, Entrega] | None = None
        status: dict[str, str] | None = None
        citados: frozenset[str] = frozenset()
        dado_do_cest = False
        frentes, erros_frentes = carregar_frentes(root)  # a T6 lê o reparo; sempre que há corpo
        if args.pr_base:
            try:
                files = pr_files(root, args.pr_base)
                added = pr_added(root, args.pr_base)
                status = pr_status(root, args.pr_base)
                dado_do_cest = so_dado_do_cest(root, args.pr_base)
                citados = citados_no_manifesto(root, _esquerda(root, args.pr_base))
            except (OSError, subprocess.CalledProcessError) as exc:
                detail = (getattr(exc, "stderr", "") or str(exc)).strip()
                errors.append(f"T2: não deu para listar os arquivos do PR contra {args.pr_base[:12]}: {detail}")
            if files is not None:
                try:
                    entrega = pr_entrega(root, args.pr_base, frentes)
                except (OSError, subprocess.CalledProcessError) as exc:
                    errors.append(f"T5: não deu para ler o aceite pendente contra {args.pr_base[:12]}: {exc}")
            abertura, aviso = abertura_do_pr(root, args.pr_base, frentes)
            errors, warnings = errors + abertura, warnings + aviso
        errors += check_pr_body(
            body,
            entries,
            created=created,
            author=args.author,
            known_issues=known_issues,
            files=files,
            frentes=frentes,
            erros_frentes=erros_frentes,
            added=added,
            entrega=entrega,
            status=status,
            citados=citados,
            existe_no_main=partial(ledger_no_origin_main, root),
            vigente=trilho_rapido_vigente(root),
            dado_do_cest=dado_do_cest,
            title=title,
            number=number,
            verificar_origem=origem_mergeada if args.with_issues else None,
        )
        if args.pr_base and files is not None and frentes is not None and trilho_rapido_vigente(root):
            citadas = frozenset(refs_citadas(body))
            rapidas = rapidas_do_pr(citadas, files, frentes, True)
            achada = tarefa_do_pr(body, frentes, rapidas)
            if achada and achada[0].id in rapidas:
                errors += check_teto_nao_sobe(root, args.pr_base, ficha_de(achada[0].id), achada[1]["n"], body)

    expired = overdue(entries, today)
    if args.format == "json":
        payload = {
            "entries": [entry.__dict__ for entry in entries],
            "errors": errors,
            "warnings": warnings,
            "overdue": [entry.__dict__ for entry in expired],
            "legacy_overdue": legacy,
            "orphan_issues": orphans,
            "issue_errors": issue_errors,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    elif args.format == "issue":
        print(_report_issue(expired, legacy, orphans, today), end="")
    elif args.format == "table":
        print(_report_table(entries), end="")
        for error in errors:
            print(f"[FAIL] {error}", file=sys.stderr)
    else:
        print(
            _report_text(
                entries, errors, legacy, orphans, today, show_overdue=body is None
            ),
            end="",
        )
        for warning in warnings:
            print(f"[WARN] {warning}")
        if errors and args.pr_body_env and os.environ.get("GITHUB_RUN_ID"):
            print(f"Corrigiu o corpo? `gh run rerun {os.environ['GITHUB_RUN_ID']} --failed` relê o corpo vivo, sem commit.")

    for error in issue_errors:
        print(f"[WARN] {error}")
    if errors:
        return 1
    if (expired or legacy) and not args.no_fail_overdue:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
