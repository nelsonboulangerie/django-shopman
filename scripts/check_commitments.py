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
   `teto_linhas` dessa tarefa;
4. com `--add`, registra a fala do dono e devolve o ID para o PR. O ID novo pula
   os que já estão em voo (PRs abertos, branches locais, worktrees); sem `gh`,
   falha em vez de chutar um ID que talvez já tenha dono.

Sem Django e sem dependência externa: roda antes do install.
"""
from __future__ import annotations

import argparse
import ast
import datetime as dt
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from check_frentes import FRENTES_DIR, Frente, cabecalho, carregar_frentes  # noqa: E402
from ci_scope import is_doc  # noqa: E402  (a MESMA classificação de escopo da CI)

ROOT = Path(__file__).resolve().parents[1]
LEDGER_DIR = Path("docs/coordination/commitments")
# DEPRECATED(remove by 2026-11-25): a tabela única congelada. Os PRs abertos em
# 18/11/2026 ainda trazem linha nela; até a data, o gate lê as linhas que não têm
# arquivo e reprova linha nova (criado a partir de LEGACY_TABLE_FROZEN). A limpeza
# roda `--migrate-legacy`, apaga a tabela e tudo o que tem esta marca.
LEGACY_TABLE = Path("docs/coordination/COMMITMENTS.md")
LEGACY_TABLE_FROZEN = dt.date(2026, 11, 19)
LEGACY = Path("docs/coordination/DECISIONS.md")
START = "<!-- commitments:start -->"
END = "<!-- commitments:end -->"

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
ID_RE = re.compile(r"^DEV-\d{4}-\d{3}$")
REF_RE = re.compile(r"\bDEV-\d{4}-\d{3}\b")
ISSUE_NUM_RE = re.compile(r"#(\d{3,})")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
COMMITMENT_LINE_RE = re.compile(
    r"^\s*Compromisso:\s*(?P<value>(?:DEV-\d{4}-\d{3}|#\d{3,})"
    r"(?:\s*,\s*(?:DEV-\d{4}-\d{3}|#\d{3,}))*|nenhum)\s*$",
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
# A implantação do esquema (passos I2 a I11) cita frente como todos desde o I5; a constante
# fica porque o revisor a usa para achar o passo da spec.
IMPLANTACAO = "DEV-2026-165"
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
}
# T5 (passo I5): o aceite nasce marcado como falha estrita e a execução só tira a marca: o
# arquivo do head é exatamente o da base sem a marca (`sem_marca`), nunca uma leitura de diff.
Textos = tuple[str | None, str | None]  # (arquivo na base do PR, arquivo no head); None = não é texto
NOMES_PROIBIDOS = {"skip", "skipif", "xfail", "importorskip", "pytestmark", "__import__", "importlib"}
MODULOS_DE_TESTE = {"pytest", "_pytest", "importlib"}  # só entram como `import pytest`
EXT_PY, EXT_JS = (".py",), (".ts", ".js", ".mjs")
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


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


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


# ── Tabela congelada (transição) ──────────────────────────────────────


def parse_ledger(text: str) -> tuple[list[Entry], list[str]]:
    """Lê a tabela entre os marcadores. Devolve (entradas, erros de forma)."""
    if START not in text or END not in text:
        return [], [f"ledger sem os marcadores {START} / {END}"]
    body = text.split(START, 1)[1].split(END, 1)[0]
    lines = [line for line in body.splitlines() if line.strip().startswith("|")]
    if len(lines) < 3:
        return [], ["ledger sem cabeçalho, separador e linhas"]
    header = _cells(lines[0])
    if tuple(header) != COLUMNS:
        return [], [
            "cabeçalho do ledger divergente: esperado "
            + " | ".join(COLUMNS)
            + ", lido "
            + " | ".join(header)
        ]
    entries: list[Entry] = []
    errors: list[str] = []
    for line in lines[2:]:
        cells = _cells(line)
        if len(cells) != len(COLUMNS):
            errors.append(
                f"linha com {len(cells)} colunas (esperado {len(COLUMNS)}): {line[:90]}"
            )
            continue
        entries.append(Entry(**dict(zip(COLUMNS, cells, strict=True))))
    return entries, errors


# DEPRECATED(remove by 2026-11-25): leitura da tabela congelada.
def load_legacy_table(root: Path = ROOT) -> tuple[list[Entry], list[str]]:
    path = root / LEGACY_TABLE
    if not path.exists():
        return [], []
    text = path.read_text(encoding="utf-8")
    if START not in text and END not in text:
        return [], []
    return parse_ledger(text)


def _same_commitment(a: Entry, b: Entry) -> bool:
    return " ".join(a.compromisso.split()) == " ".join(b.compromisso.split())


def load_ledger(root: Path = ROOT) -> tuple[list[Entry], list[str]]:
    """Arquivos por entrada + linhas da tabela congelada que ainda não têm arquivo.

    O arquivo é a verdade. Linha da tabela com o mesmo ID e o mesmo compromisso é
    a cópia da migração (ou um PR antigo mudando o estado: vira aviso em
    `legacy_warnings`). Mesmo ID com compromisso diferente é colisão: erro.
    """
    files, errors = load_entry_files(root)
    legacy, legacy_errors = load_legacy_table(root)
    errors += [f"{LEGACY_TABLE.name}: {error}" for error in legacy_errors]
    by_id = {entry.id: entry for entry in files}
    merged = list(files)
    for row in legacy:
        current = by_id.get(row.id)
        if current is None:
            created = _date(row.criado)
            if created is not None and created >= LEGACY_TABLE_FROZEN:
                errors.append(
                    f"{row.id}: linha nova no {LEGACY_TABLE.name}, congelado desde "
                    f"{LEGACY_TABLE_FROZEN.isoformat()}; registre com `make intake` "
                    f"(vira {LEDGER_DIR}/{row.id}.json)"
                )
            merged.append(row)
        elif not _same_commitment(current, row):
            errors.append(
                f"{row.id}: o mesmo ID tem um compromisso no arquivo e outro no "
                f"{LEGACY_TABLE.name}; renumere a linha da tabela com `make intake`"
            )
    return merged, errors


# DEPRECATED(remove by 2026-11-25): avisos da transição.
def legacy_warnings(root: Path = ROOT) -> list[str]:
    files, _ = load_entry_files(root)
    legacy, _ = load_legacy_table(root)
    by_id = {entry.id: entry for entry in files}
    warnings: list[str] = []
    pending = [row.id for row in legacy if row.id not in by_id]
    if pending:
        warnings.append(
            f"{len(pending)} linha(s) só no {LEGACY_TABLE.name} congelado "
            f"({', '.join(pending)}); `--migrate-legacy` cria o arquivo de cada uma"
        )
    for row in legacy:
        current = by_id.get(row.id)
        if current is not None and _same_commitment(current, row) and current != row:
            fields = [
                column
                for column in COLUMNS
                if getattr(current, column) != getattr(row, column)
            ]
            warnings.append(
                f"{row.id}: a tabela congelada diverge do arquivo em {', '.join(fields)}; "
                f"vale o arquivo ({LEDGER_DIR}/{row.id}.json), copie a mudança para lá"
            )
    return warnings


# DEPRECATED(remove by 2026-11-25): a migração da tabela para arquivos.
def migrate_legacy(root: Path = ROOT) -> list[str]:
    """Cria o arquivo de cada linha da tabela que ainda não tem. Devolve os IDs."""
    legacy, errors = load_legacy_table(root)
    if errors:
        raise SystemExit("tabela congelada inválida:\n  " + "\n  ".join(errors))
    files, _ = load_entry_files(root)
    existing = {entry.id for entry in files}
    counts: dict[str, int] = {}
    for row in legacy:
        counts[row.id] = counts.get(row.id, 0) + 1
    repeated = sorted(ref for ref, count in counts.items() if count > 1)
    if repeated:
        raise SystemExit(
            "IDs repetidos na tabela; renumere antes de migrar: " + ", ".join(repeated)
        )
    created: list[str] = []
    for row in legacy:
        if row.id in existing:
            continue
        write_entry(root, row)
        created.append(row.id)
    return created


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
    entries, _ = load_ledger(root)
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
    textos: dict[str, Textos] | None = None,
) -> list[str]:
    """Gate do compromisso: PR novo cita a solicitação do dono (DEV- ou issue com label).

    Com `files` e `frentes`, também a T2 (`check_task`). A declaração do que ficou de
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
        return errors
    value = match.group("value").strip()
    refs: list[str] = []
    if value.lower() != "nenhum":
        refs = REF_RE.findall(value)
        issues = [int(number) for number in ISSUE_NUM_RE.findall(value)]
        errors += _check_refs(refs, issues, known, known_issues, "Compromisso")
    errors += check_task(body, refs, created=created, files=files, frentes=frentes, added=added, textos=textos)
    return errors


def isencao(files: list[str] | None, author: str = "", created: dt.date | None = None) -> str | None:
    """Por que o PR está fora das travas por PR (T2, T3, T4), ou ``None``. Declarado só aqui:
    o PR em voo criado antes de `FRENTES_GATE_START`, o Dependabot e o PR sem arquivo de código.
    Agente, skill e `settings.json` do `.claude/` mudam o comportamento dos agentes: contam
    como código. A implantação (`IMPLANTACAO`) não é isenta desde o I5."""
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
               textos: dict[str, Textos] | None = None) -> list[str]:
    """T2: PR de código cita uma frente ABERTA de `docs/frentes/` e uma `Tarefa: <n>` dela.
    T3: e o diff cabe no `pode_tocar` e no `teto_linhas` dessa tarefa (`check_scope`).
    T5: e, se é execução, só remove a marca de falha estrita do aceite (`check_aceite`).

    Sem a lista de arquivos (fora da CI, que passa `--pr-base`) não há como saber se o PR
    é de código, e a T2 não se aplica.
    """
    if files is None or frentes is None or isencao(files, created=created):
        return []
    # Na CI as frentes vêm do merge do PR: frente aberta no mesmo diff passaria a si mesma.
    if any(path.startswith("docs/frentes/") for path in files):
        return ["T2: frente se abre e muda em PR só de docs do Chefe, nunca junto com código"]
    open_ids = {frente.id: frente for frente in frentes if frente.estado == "ABERTA"}
    cited = [open_ids[ref] for ref in refs if ref in open_ids]
    if not cited:
        return [
            "T2: PR de código sem 'Compromisso:' de uma frente ABERTA em docs/frentes/ "
            f"(cita: {', '.join(refs) or 'nenhuma'}); quem abre a frente é o Chefe"
        ]
    task = TASK_LINE_RE.search(body)
    if not task:
        return [f"T2: PR de código sem a linha 'Tarefa: <n>' da frente {cited[0].id}"]
    number = int(task.group("n"))
    for frente in cited:
        if frente.tem_tarefa(number):
            tarefa = next(t for t in frente.tarefas if t.get("n") == number)
            return check_scope(frente.id, tarefa, files, added) + check_aceite(frente, tarefa, files, textos)
    return [f"T2: a tarefa {number} não existe em {', '.join(f.id for f in cited)}"]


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


def check_scope(frente_id: str, tarefa: dict, files: list[str],
                added: dict[str, int | None] | None) -> list[str]:
    """T3: cada arquivo do PR casa um padrão do `pode_tocar`; linhas adicionadas até o teto."""
    errors = [
        f"T3: {path} fora do pode_tocar da tarefa {tarefa['n']} de {frente_id}"
        for path in files if not matches_scope(path, tarefa["pode_tocar"])
    ]
    if added is not None:
        teto = tarefa.get("teto_linhas", TETO_LINHAS_PADRAO)
        total = sum(n or 0 for path, n in added.items() if not is_generated(path))
        if total > teto:
            errors.append(
                f"T3: {total} linhas adicionadas, o teto da tarefa {tarefa['n']} de {frente_id} é {teto} "
                "(sem lockfile, binário nem contrato gerado); a frente está grande, o Chefe a parte"
            )
    return errors


def _marca_py(dec: ast.expr, frente_id: str) -> bool:
    """`@pytest.mark.xfail(strict=True, reason="...<id>...")` e mais nada: sem argumento
    posicional, sem `run=`, `raises=` nem condição."""
    if not isinstance(dec, ast.Call) or ast.unparse(dec.func) != "pytest.mark.xfail" or dec.args:
        return False
    kw = {k.arg: k.value for k in dec.keywords}
    estrita, razao = kw.get("strict"), kw.get("reason")
    return (set(kw) == {"strict", "reason"} and len(dec.keywords) == 2
            and isinstance(estrita, ast.Constant) and estrita.value is True
            and isinstance(razao, ast.Constant) and isinstance(razao.value, str) and frente_id in razao.value)


def _py_sem_marca(texto: str, frente_id: str) -> tuple[str, int] | None:
    """(`ast.dump` sem as marcas, quantas tirou) ou None se não é Python, ou se, tirada a marca,
    o módulo ainda tem nome ou atributo de `NOMES_PROIBIDOS`, ou importa o pytest (ou `importlib`)
    de outro jeito que `import pytest`, ou a função tem mais de um decorador marca: falha fechada.
    Fechada a porta de entrada, todo skip passa por `pytest.<nome>`, que a checagem de nomes vê."""
    try:
        arvore = ast.parse(texto)
    except (SyntaxError, ValueError):
        return None
    tiradas = 0
    for no in ast.walk(arvore):
        if isinstance(no, (ast.FunctionDef, ast.AsyncFunctionDef)) and no.name.startswith("test"):
            marcas = [d for d in no.decorator_list if _marca_py(d, frente_id)]
            if len(marcas) > 1:
                return None
            no.decorator_list = [d for d in no.decorator_list if d not in marcas]
            tiradas += len(marcas)
    for no in ast.walk(arvore):
        if isinstance(no, ast.Import) and any(a.name.split(".")[0] in MODULOS_DE_TESTE and (a.name != "pytest" or a.asname)
                                              for a in no.names):
            return None
        if isinstance(no, ast.ImportFrom) and (no.module or "").split(".")[0] in MODULOS_DE_TESTE:
            return None
    if any(getattr(n, "id", getattr(n, "attr", None)) in NOMES_PROIBIDOS for n in ast.walk(arvore)):
        return None
    return ast.dump(arvore), tiradas


def sem_marca(texto: str, frente_id: str, path: str) -> tuple[str, int] | None:
    """O arquivo de aceite sem a marca de falha estrita e quantas marcas tirou. `.py`: pela árvore.
    `.ts`, `.js`, `.mjs` (sem `ast` na stdlib): a linha que começa (depois do recuo) com `it.fails(`
    ou `test.fails(` e cita o id vira `it(`/`test(`; a linha `test.fail();` some. Comentário ou
    texto no meio da linha nunca é marca; comentário de bloco `/*` em qualquer lugar não vale (None).
    Outra extensão: nunca há marca."""
    if path.endswith(EXT_PY):
        return _py_sem_marca(texto, frente_id)
    if not path.endswith(EXT_JS):
        return texto, 0
    if "/*" in texto:
        return None
    saida, tiradas = [], 0
    for linha in texto.splitlines(keepends=True):
        recuada = linha.lstrip()
        if recuada.rstrip("\r\n") == "test.fail();":
            tiradas += 1
        elif recuada.startswith(("it.fails(", "test.fails(")) and frente_id in linha:
            saida.append(linha.replace(".fails(", "(", 1))
            tiradas += 1
        else:
            saida.append(linha)
    return "".join(saida), tiradas


def so_a_marca_saiu(base: str, head: str, frente_id: str, path: str) -> bool:
    """O head é exatamente a base com a marca tirada (e havia marca para tirar)."""
    tirado = sem_marca(base, frente_id, path)
    if tirado is None or tirado[1] == 0:
        return False
    if path.endswith(EXT_PY):
        try:
            return tirado[0] == ast.dump(ast.parse(head))
        except (SyntaxError, ValueError):
            return False
    return tirado[0] == head


def aceite_alteravel(frente: Frente, tarefa: dict) -> list[str]:
    """Arquivos de aceite que esta tarefa pode alterar: reparo cujo defeito é o próprio teste
    (o aceite está no `pode_tocar`, caso DEV-2026-167). Vazio para as demais."""
    if frente.tipo != "reparo":
        return []
    return [path for path in frente.aceite if matches_scope(path, tarefa["pode_tocar"])]


def check_aceite(frente: Frente, tarefa: dict, files: list[str], textos: dict[str, Textos] | None) -> list[str]:
    """T5: no PR de execução cada arquivo de aceite é a base com a marca tirada (`so_a_marca_saiu`);
    arquivo que não é texto nos dois lados também reprova. Sem os textos (fora da CI) não há o
    que conferir."""
    if tarefa.get("papel") != "execucao" or textos is None:
        return []
    livres = aceite_alteravel(frente, tarefa)
    erros = []
    for path in frente.aceite:
        if path not in files or path in livres:
            continue
        base, head = textos.get(path, (None, None))
        if base is None or head is None or not so_a_marca_saiu(base, head, frente.id, path):
            erros.append(f"T5: o PR de execução só remove a marca de falha estrita do aceite {path}")
    return erros


def aceite_marcado(texto: str, frente_id: str, path: str) -> bool:
    """O arquivo do `main` tem ao menos uma marca de falha estrita que cita o id da frente."""
    tirado = sem_marca(texto, frente_id, path)
    return tirado is not None and tirado[1] > 0


def frentes_que_abrem(root: Path, base: str, files: list[str], frentes: list[Frente],
                      run=subprocess.run) -> list[Frente]:
    """Frentes `tipo: frente` que o PR leva a ABERTA: o arquivo muda no PR, está ABERTA agora e
    não estava na base (ou não existia nela)."""
    abrindo = []
    for frente in frentes:
        caminho = f"{FRENTES_DIR}/{frente.id}.md"
        if frente.tipo != "frente" or frente.estado != "ABERTA" or caminho not in files:
            continue
        antes = run(["git", "show", f"{base}:{caminho}"], cwd=root, capture_output=True, text=True)
        try:
            estado_antes = cabecalho(antes.stdout).get("estado") if antes.returncode == 0 else None
        except ValueError:
            estado_antes = None
        if estado_antes != "ABERTA":
            abrindo.append(frente)
    return abrindo


def check_abertura(abrindo: list[Frente], root: Path, base: str | None = None, run=subprocess.run) -> list[str]:
    """T5: frente que abre tem cada arquivo de `aceite` no `main` marcado como falha estrita
    citando o id. Com `base` (a CI), lê o arquivo da base do PR (`git show`), nunca do checkout
    do PR; sem ela, do checkout."""
    def ler(path: str) -> bytes | None:
        if base is None:
            arquivo = root / path
            return arquivo.read_bytes() if arquivo.is_file() else None
        proc = run(["git", "show", f"{base}:{path}"], cwd=root, capture_output=True)
        return proc.stdout if proc.returncode == 0 else None

    erros = []
    for frente in abrindo:
        textos: dict[str, str | None] = {}
        for p in frente.aceite:
            bruto = ler(p)
            try:
                textos[p] = bruto.decode("utf-8") if bruto is not None else ""
            except UnicodeDecodeError:
                textos[p] = None
        ruins = [f"T5: aceite {p} não é UTF-8" for p, t in textos.items() if t is None]
        ruins += [f"T5: aceite {p} tem comentário de bloco; use //" for p, t in textos.items()
                  if t and p.endswith(EXT_JS) and "/*" in t]
        marcado = [p for p, t in textos.items() if t and aceite_marcado(t, frente.id, p)]
        if ruins:
            erros += ruins
        elif not frente.aceite or len(marcado) != len(frente.aceite):
            erros.append(f"T5: frente {frente.id} abre sem aceite marcado como falha estrita no main")
    return erros


def pr_files(root: Path, base: str, run=subprocess.run) -> list[str]:
    """O que o PR muda: na CI o checkout é o merge do PR (HEAD) sobre a base.

    Busca a base só se ela falta, e raso só em repositório já raso (o checkout da CI): fetch
    `--depth=1` num repositório completo grava `.git/shallow` e corta o histórico de todas as
    worktrees (03/12/2026).
    """
    def git(*args: str, check: bool = True):
        return run(["git", *args], cwd=root, check=check, capture_output=True, text=True)

    if git("cat-file", "-e", f"{base}^{{commit}}", check=False).returncode != 0:
        shallow = git("rev-parse", "--is-shallow-repository").stdout.strip() == "true"
        git("fetch", "--no-tags", *(["--depth=1"] if shallow else []), "origin", base)
    return [line for line in git("diff", "--name-only", "--no-renames", base, "HEAD").stdout.splitlines() if line]


def pr_added(root: Path, base: str, run=subprocess.run) -> dict[str, int | None]:
    """Linhas adicionadas por arquivo (`None` em binário). Chame depois de `pr_files`, que
    garante a base no repositório (sem fetch aqui)."""
    out = run(["git", "diff", "--numstat", "--no-renames", base, "HEAD"], cwd=root, check=True,
              capture_output=True, text=True).stdout
    added: dict[str, int | None] = {}
    for line in out.splitlines():
        count, _, path = line.split("\t", 2)
        added[path] = None if count == "-" else int(count)
    return added


def pr_textos(root: Path, base: str, paths: list[str], run=subprocess.run) -> dict[str, Textos]:
    """O texto de cada arquivo na base do PR e no head; None se falta ou não é UTF-8."""
    def ler(ref: str, path: str) -> str | None:
        proc = run(["git", "show", f"{ref}:{path}"], cwd=root, capture_output=True)
        try:
            return proc.stdout.decode("utf-8") if proc.returncode == 0 else None
        except UnicodeDecodeError:
            return None

    return {path: (ler(base, path), ler("HEAD", path)) for path in paths}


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


_FILE_ID_RE = re.compile(r"(DEV-\d{4}-\d{3})\.json")
_ROW_ID_RE = re.compile(r"^\|\s*(DEV-\d{4}-\d{3})\s*\|")


def _git(root: Path, *args: str, run=subprocess.run):
    return run(["git", "-C", str(root), *args], capture_output=True, text=True)


def ids_in_refs(root: Path, refs: list[str], run=subprocess.run) -> set[str]:
    """IDs dos arquivos por entrada e da tabela congelada em cada ref.

    Duas chamadas de `git grep` cobrem todas as refs de uma vez; é o que mantém o
    intake rápido com dezenas de PRs abertos.
    """
    found: set[str] = set()
    if not refs:
        return found
    for pattern, path in (('"id"', str(LEDGER_DIR)), ("| DEV-", str(LEGACY_TABLE))):
        result = _git(root, "grep", "-I", "-F", "-e", pattern, *refs, "--", path, run=run)
        if result.returncode not in (0, 1):
            raise InflightError(f"git grep: {result.stderr.strip()[:160]}")
        for line in result.stdout.splitlines():
            # formato: <ref>:<caminho>:<conteúdo>
            if path == str(LEDGER_DIR):
                match = _FILE_ID_RE.search(line)
                if match:
                    found.add(match.group(1))
                continue
            marker = f"{LEGACY_TABLE}:"
            content = line.split(marker, 1)[1] if marker in line else line
            match = _ROW_ID_RE.match(content)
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
    return ids_in_refs(root, refs, run=run) | ids_in_worktrees(root, run=run)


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
) -> Entry:
    """Cria `commitments/DEV-AAAA-NNN.json`. `taken`: IDs em voo, que o novo pula."""
    entries, errors = load_ledger(root)
    if errors:
        raise SystemExit("ledger inválido, conserte antes de adicionar:\n  " + "\n  ".join(errors))
    today = dt.date.today()
    entry = Entry(
        id=next_id(entries, today.year, taken),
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
    parser.add_argument(
        "--migrate-legacy",
        action="store_true",
        help="DEPRECATED(remove by 2026-11-25): cria o arquivo de cada linha da tabela congelada",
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

    if args.migrate_legacy:
        created = migrate_legacy(root)
        print(f"{len(created)} arquivo(s) criado(s) em {LEDGER_DIR}: {', '.join(created) or '-'}")
        return 0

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
        )
        print(entry.id)
        label = "Compromisso" if entry.tipo in {"solicitacao", "compromisso"} else "Referência"
        print(f"{label}: {entry.id}")
        print(f"arquivo: {LEDGER_DIR}/{entry.id}.json", file=sys.stderr)
        return 0

    entries, errors = load_ledger(root)
    errors += validate(entries, today)
    warnings = legacy_warnings(root)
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
    if args.pr_body_env:
        body = os.environ.get("PR_BODY", "")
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
        textos: dict[str, Textos] | None = None
        if args.pr_base:
            try:
                files = pr_files(root, args.pr_base)
                added = pr_added(root, args.pr_base)
            except (OSError, subprocess.CalledProcessError) as exc:
                detail = (getattr(exc, "stderr", "") or str(exc)).strip()
                errors.append(f"T2: não deu para listar os arquivos do PR contra {args.pr_base[:12]}: {detail}")
            frentes, _ = carregar_frentes(root)
            if files is not None:
                try:
                    tocados = [p for f in frentes for p in f.aceite if p in files]
                    textos = pr_textos(root, args.pr_base, tocados)
                    errors += check_abertura(frentes_que_abrem(root, args.pr_base, files, frentes), root, args.pr_base)
                except (OSError, subprocess.CalledProcessError) as exc:
                    errors.append(f"T5: não deu para ler o aceite contra {args.pr_base[:12]}: {exc}")
        errors += check_pr_body(
            body,
            entries,
            created=created,
            author=args.author,
            known_issues=known_issues,
            files=files,
            frentes=frentes,
            added=added,
            textos=textos,
        )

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

    for error in issue_errors:
        print(f"[WARN] {error}")
    if errors:
        return 1
    if (expired or legacy) and not args.no_fail_overdue:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
