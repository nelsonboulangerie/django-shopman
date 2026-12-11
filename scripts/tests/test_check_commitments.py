from __future__ import annotations

import datetime as dt
import json
import subprocess
from pathlib import Path

import pytest

from scripts import check_commitments as guard

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-210).
EXERCISES = (".github/workflows/runtime-gate.yml", "scripts/commitments_issue.sh")

TODAY = dt.date(2026, 11, 12)


def _row(
    id: str = "DEV-2026-001",
    tipo: str = "compromisso",
    origem: str = "#1",
    compromisso: str = "corrigir o fluxo de encomenda",
    dono: str = "Engenharia",
    criado: str = "2026-11-01",
    revisar: str = "2026-11-30",
    gatilho: str = "-",
    estado: str = "ABERTO",
    prova: str = "-",
) -> str:
    return (
        f"| {id} | {tipo} | {origem} | {compromisso} | {dono} | {criado} | "
        f"{revisar} | {gatilho} | {estado} | {prova} |"
    )


def _entry(row: str) -> guard.Entry:
    cells = [cell.strip() for cell in row.strip("|").split("|")]
    return guard.Entry(**dict(zip(guard.COLUMNS, cells, strict=True)))


def _repo(tmp_path: Path, rows: list[str] | None = None) -> Path:
    """Repo com um arquivo por entrada (o ledger de verdade)."""
    directory = tmp_path / guard.LEDGER_DIR
    directory.mkdir(parents=True)
    for row in rows or []:
        entry = _entry(row)
        (directory / f"{entry.id}.json").write_text(guard.entry_json(entry), encoding="utf-8")
    return tmp_path


def _legacy(tmp_path: Path, rows: list[str]) -> Path:
    """DEPRECATED(remove by 2026-11-25): a tabela congelada da transição."""
    docs = tmp_path / "docs/coordination"
    docs.mkdir(parents=True, exist_ok=True)
    body = "\n".join(rows)
    (docs / "COMMITMENTS.md").write_text(
        "# COMMITMENTS\n\n"
        f"{guard.START}\n"
        "| id | tipo | origem | compromisso | dono | criado | revisar_em | gatilho | estado | prova |\n"
        "|---|---|---|---|---|---|---|---|---|---|\n"
        f"{body}\n"
        f"{guard.END}\n",
        encoding="utf-8",
    )
    return tmp_path


def _entries(root: Path) -> list[guard.Entry]:
    entries, errors = guard.load_ledger(root)
    assert errors == []
    return entries


def test_ledger_valido(tmp_path: Path):
    root = _repo(tmp_path, [_row()])

    assert guard.validate(_entries(root), TODAY) == []


def test_rejeita_id_com_dois_compromissos(tmp_path: Path):
    root = _repo(tmp_path, [_row()])
    _legacy(root, [_row(compromisso="outro item verificável")])

    _, errors = guard.load_ledger(root)

    assert any("o mesmo ID tem um compromisso no arquivo e outro" in e for e in errors)


def test_rejeita_id_duplicado_na_tabela_congelada(tmp_path: Path):
    (tmp_path / guard.LEDGER_DIR).mkdir(parents=True)
    _legacy(tmp_path, [_row(), _row(compromisso="outro item verificável")])

    entries, errors = guard.load_ledger(tmp_path)

    assert errors == []
    assert any("id duplicado" in error for error in guard.validate(entries, TODAY))


def test_rejeita_aberto_sem_revisar(tmp_path: Path):
    root = _repo(tmp_path, [_row(revisar="-")])

    errors = guard.validate(_entries(root), TODAY)

    assert any("sem revisar_em" in error for error in errors)


def test_rejeita_feito_sem_prova(tmp_path: Path):
    root = _repo(tmp_path, [_row(estado="FEITO", prova="-")])

    errors = guard.validate(_entries(root), TODAY)

    assert any("FEITO exige prova" in error for error in errors)


def test_rejeita_descartado_sem_motivo(tmp_path: Path):
    root = _repo(tmp_path, [_row(estado="DESCARTADO", prova="")])

    errors = guard.validate(_entries(root), TODAY)

    assert any("DESCARTADO exige prova" in error for error in errors)


def test_rejeita_supersedido_sem_sucessor(tmp_path: Path):
    root = _repo(tmp_path, [_row(estado="SUPERSEDIDO", prova="substituído")])

    errors = guard.validate(_entries(root), TODAY)

    assert any("SUPERSEDIDO exige o ID" in error for error in errors)


def test_rejeita_estado_fora_do_vocabulario(tmp_path: Path):
    root = _repo(tmp_path, [_row(estado="SUPERADA")])

    errors = guard.validate(_entries(root), TODAY)

    assert any("estado 'SUPERADA'" in error for error in errors)


def test_rejeita_dono_vazio(tmp_path: Path):
    root = _repo(tmp_path, [_row(dono="ninguém")])

    errors = guard.validate(_entries(root), TODAY)

    assert any("dono não nomeado" in error for error in errors)


def test_vencido_e_terminal_nao_vencem(tmp_path: Path):
    root = _repo(
        tmp_path,
        [
            _row(revisar="2026-11-10"),
            _row(id="DEV-2026-002", revisar="2026-11-10", estado="FEITO", prova="#99"),
        ],
    )

    expired = guard.overdue(_entries(root), TODAY)

    assert [entry.id for entry in expired] == ["DEV-2026-001"]


def test_pr_novo_sem_compromisso_reprova():
    errors = guard.check_pr_body(
        "## O que muda\n\nnada\n", [], created=dt.date(2026, 11, 13)
    )

    assert any("sem a linha 'Compromisso:" in error for error in errors)


def test_pr_novo_com_compromisso_conhecido_passa():
    entry = _entry(_row())

    errors = guard.check_pr_body(
        "## Compromisso\n\nCompromisso: DEV-2026-001\n",
        [entry],
        created=dt.date(2026, 11, 13),
    )

    assert errors == []


def test_pr_antigo_nao_exige_compromisso():
    errors = guard.check_pr_body(
        "## O que muda\n\nnada\n", [], created=dt.date(2026, 11, 12)
    )

    assert errors == []


def test_pr_de_bot_nao_exige_compromisso():
    errors = guard.check_pr_body(
        "## O que muda\n\nbump\n", [], created=dt.date(2026, 11, 13), author="app/dependabot"
    )

    assert errors == []


def test_next_id_e_append(tmp_path: Path):
    root = _repo(tmp_path, [_row()])

    entry = guard.append_entry(
        root,
        quote="o dono pediu para corrigir o fluxo",
        tipo="solicitacao",
        dono="Engenharia",
        origem="chat 2026-11-12",
        revisar_em="2099-01-01",
    )

    assert entry.id == f"DEV-{dt.date.today().year}-" + (
        "002" if dt.date.today().year == 2026 else "001"
    )
    assert (root / guard.LEDGER_DIR / f"{entry.id}.json").exists()
    entries, errors = guard.load_ledger(root)
    assert errors == []
    assert "o dono pediu para corrigir o fluxo" in {e.compromisso for e in entries}
    assert guard.validate(entries, TODAY) == []


def test_decisoes_legadas_vencidas(tmp_path: Path):
    docs = tmp_path / "docs/coordination"
    docs.mkdir(parents=True)
    (docs / "DECISIONS.md").write_text(
        "# DECISIONS\n\n"
        "## D-004 · Sessão de PDV compartilhada\n\n"
        "- **Estado:** `EM_EXECUCAO`\n"
        "- **Dono:** Pablo (produto)\n"
        "- **Data:** 2026-09-29 · **revisar_em:** 2026-10-15\n",
        encoding="utf-8",
    )

    found = guard.legacy_overdue(tmp_path, TODAY)

    assert [item["id"] for item in found] == ["D-004"]


def test_compromisso_com_issue_conhecida_passa():
    errors = guard.check_pr_body(
        "## Compromisso\n\nCompromisso: #2300\n",
        [],
        created=dt.date(2026, 11, 13),
        known_issues={2300},
    )

    assert errors == []


def test_issue_sem_linha_no_ledger(tmp_path: Path):
    root = _repo(tmp_path, [_row(origem="#2298")])
    issues = [{"number": 2304, "title": "preparo no Catálogo", "createdAt": "2026-11-12", "url": ""}]

    assert [issue["number"] for issue in guard.orphan_issues(root, issues)] == [2304]


def test_issue_citada_na_linha_nao_e_orfa(tmp_path: Path):
    root = _repo(tmp_path, [_row(origem="#2303 / #2304")])
    issues = [{"number": 2304, "title": "preparo no Catálogo", "createdAt": "2026-11-12", "url": ""}]

    assert guard.orphan_issues(root, issues) == []


# ── Um arquivo por entrada: o que tirou o conflito da fila ─────────────


def test_append_nao_toca_arquivo_existente(tmp_path: Path):
    """Dois intakes criam dois arquivos novos; nenhum arquivo existente muda."""
    root = _repo(tmp_path, [_row()])
    directory = root / guard.LEDGER_DIR
    before = {path.name: path.read_text() for path in directory.iterdir()}

    first = guard.append_entry(
        root, quote="primeira fala do dono", tipo="solicitacao", dono="Engenharia",
        origem="chat", revisar_em="2099-01-01",
    )
    second = guard.append_entry(
        root, quote="segunda fala do dono", tipo="solicitacao", dono="Engenharia",
        origem="chat", revisar_em="2099-01-01",
    )

    after = {path.name: path.read_text() for path in directory.iterdir()}
    assert first.id != second.id
    assert {name: after[name] for name in before} == before
    assert set(after) - set(before) == {f"{first.id}.json", f"{second.id}.json"}


def test_next_id_pula_os_ids_em_voo():
    entry = _entry(_row(id="DEV-2026-050"))

    assert guard.next_id([entry], 2026) == "DEV-2026-051"
    assert guard.next_id([entry], 2026, {"DEV-2026-051", "DEV-2026-053"}) == "DEV-2026-054"


def test_arquivo_com_id_diferente_do_nome_reprova(tmp_path: Path):
    directory = tmp_path / guard.LEDGER_DIR
    directory.mkdir(parents=True)
    (directory / "DEV-2026-009.json").write_text(
        guard.entry_json(_entry(_row(id="DEV-2026-001"))), encoding="utf-8"
    )

    _, errors = guard.load_ledger(tmp_path)

    assert any("diferente do nome do arquivo" in error for error in errors)


def test_arquivo_com_campo_faltando_reprova(tmp_path: Path):
    directory = tmp_path / guard.LEDGER_DIR
    directory.mkdir(parents=True)
    (directory / "DEV-2026-001.json").write_text('{"id": "DEV-2026-001"}', encoding="utf-8")

    _, errors = guard.load_ledger(tmp_path)

    assert any("faltam campos" in error for error in errors)


def test_write_entry_nunca_sobrescreve(tmp_path: Path):
    root = _repo(tmp_path, [_row()])

    with pytest.raises(FileExistsError):
        guard.write_entry(root, _entry(_row(compromisso="outra coisa verificável")))


def test_indice_e_gerado_ordenado(tmp_path: Path):
    root = _repo(tmp_path, [_row(id="DEV-2026-010"), _row(id="DEV-2026-002")])
    entries, _ = guard.load_ledger(root)

    table = guard._report_table(entries)

    assert table.index("DEV-2026-002") < table.index("DEV-2026-010")
    assert table.splitlines()[0].startswith("| id | tipo |")


# ── Transição: tabela congelada. DEPRECATED(remove by 2026-11-25) ─────


def test_linha_antiga_so_na_tabela_ainda_vale(tmp_path: Path):
    """PR aberto antes da migração traz a linha na tabela; o gate a conhece."""
    root = _repo(tmp_path, [_row()])
    _legacy(root, [_row(id="DEV-2026-053", criado="2026-11-18", compromisso="pedido em voo")])

    entries, errors = guard.load_ledger(root)

    assert errors == []
    assert "DEV-2026-053" in {entry.id for entry in entries}
    assert (
        guard.check_pr_body(
            "Compromisso: DEV-2026-053\n", entries, created=dt.date(2026, 11, 18)
        )
        == []
    )
    assert any("DEV-2026-053" in warning for warning in guard.legacy_warnings(root))


def test_tabela_congelada_reprova_linha_nova(tmp_path: Path):
    root = _repo(tmp_path, [_row()])
    _legacy(root, [_row(id="DEV-2026-060", criado="2026-11-19", revisar="2026-11-26")])

    _, errors = guard.load_ledger(root)

    assert any("congelado" in error for error in errors)


def test_copia_da_migracao_nao_duplica(tmp_path: Path):
    root = _repo(tmp_path, [_row()])
    _legacy(root, [_row()])

    entries, errors = guard.load_ledger(root)

    assert errors == []
    assert [entry.id for entry in entries] == ["DEV-2026-001"]
    assert guard.validate(entries, TODAY) == []
    assert guard.legacy_warnings(root) == []


def test_tabela_que_mudou_o_estado_vira_aviso(tmp_path: Path):
    root = _repo(tmp_path, [_row()])
    _legacy(root, [_row(estado="FEITO", prova="#2600")])

    entries, errors = guard.load_ledger(root)

    assert errors == []
    assert entries[0].estado == "ABERTO"  # vale o arquivo
    assert any(
        "estado" in warning and "prova" in warning for warning in guard.legacy_warnings(root)
    )


def test_migracao_e_sem_perda(tmp_path: Path):
    (tmp_path / guard.LEDGER_DIR).mkdir(parents=True)
    rows = [
        _row(),
        _row(id="DEV-2026-002", compromisso="fala com 'aspas', acentuação e (parênteses)"),
    ]
    _legacy(tmp_path, rows)
    legacy, _ = guard.load_legacy_table(tmp_path)

    created = guard.migrate_legacy(tmp_path)
    files, errors = guard.load_entry_files(tmp_path)

    assert created == ["DEV-2026-001", "DEV-2026-002"]
    assert errors == []
    assert files == legacy
    assert guard.migrate_legacy(tmp_path) == []  # idempotente


def test_migracao_recusa_id_repetido(tmp_path: Path):
    (tmp_path / guard.LEDGER_DIR).mkdir(parents=True)
    _legacy(tmp_path, [_row(), _row(compromisso="outro item verificável")])

    with pytest.raises(SystemExit, match="DEV-2026-001"):
        guard.migrate_legacy(tmp_path)


# ── IDs em voo ────────────────────────────────────────────────────────


class _Done:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = ""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


def test_intake_falha_alto_sem_gh(tmp_path: Path):
    def run(cmd, **kwargs):
        if cmd[0] == "gh":
            raise FileNotFoundError("gh")
        return _Done()

    with pytest.raises(guard.InflightError, match="gh"):
        guard.inflight_ids(tmp_path, run=run)


def test_intake_falha_alto_quando_gh_falha(tmp_path: Path):
    def run(cmd, **kwargs):
        if cmd[0] == "gh":
            return _Done(1, stderr="could not resolve host")
        return _Done()

    with pytest.raises(guard.InflightError, match="could not resolve host"):
        guard.inflight_ids(tmp_path, run=run)


def test_main_sem_gh_sai_2_e_nao_cria_arquivo(tmp_path: Path, monkeypatch):
    root = _repo(tmp_path, [_row()])

    def boom(root, *, offline=False, run=None):
        raise guard.InflightError("gh não encontrado")

    monkeypatch.setattr(guard, "inflight_ids", boom)

    code = guard.main(["--root", str(root), "--add", "--quote", "fala do dono aqui"])

    assert code == 2
    assert [path.name for path in (root / guard.LEDGER_DIR).iterdir()] == ["DEV-2026-001.json"]


def test_ids_em_voo_saem_dos_arquivos_e_da_tabela_de_cada_ref(tmp_path: Path):
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[0] == "gh":
            return _Done(stdout="claude/a\nclaude/b\n")
        if "for-each-ref" in cmd:
            return _Done(stdout="refs/heads/rascunho\n")
        if "grep" in cmd and str(guard.LEDGER_DIR) in cmd:
            return _Done(
                stdout=(
                    "refs/remotes/origin/claude/a:docs/coordination/commitments/"
                    'DEV-2026-055.json:  "id": "DEV-2026-055",\n'
                )
            )
        if "grep" in cmd:
            return _Done(
                stdout=(
                    "refs/remotes/origin/claude/b:docs/coordination/COMMITMENTS.md:"
                    "| DEV-2026-051 | solicitacao | chat | x | Eng | 2026-11-18 |\n"
                    "refs/heads/rascunho:docs/coordination/COMMITMENTS.md:"
                    "texto que cita | DEV-2026-099 | fora de linha de tabela\n"
                )
            )
        return _Done()

    ids = guard.inflight_ids(tmp_path, run=run)

    assert ids == {"DEV-2026-055", "DEV-2026-051"}
    fetch = next(cmd for cmd in calls if "fetch" in cmd)
    assert "+refs/heads/claude/a:refs/remotes/origin/claude/a" in fetch
    assert "+refs/heads/main:refs/remotes/origin/main" in fetch
    greps = [cmd for cmd in calls if "grep" in cmd]
    assert len(greps) == 2  # todas as refs numa chamada só, por caminho
    assert "refs/heads/rascunho" in greps[0]


def test_offline_nao_chama_gh(tmp_path: Path):
    def run(cmd, **kwargs):
        assert cmd[0] != "gh", "offline não consulta PRs"
        return _Done()

    assert guard.inflight_ids(tmp_path, offline=True, run=run) == set()


# ── T2: PR de código cita frente ABERTA e tarefa (DEV-2026-165, I2) ────

T2_DAY = guard.FRENTES_GATE_START
CODE = ["shopman/shop/services/coupons.py", "docs/x.md"]


def _t2(body: str, files: list[str] | None = CODE, estado: str = "ABERTA", **kwargs) -> list[str]:
    frente = guard.Frente(
        "DEV-2026-170", "reparo", estado,
        ({"n": 2, "papel": "execucao", "modelo": "sonnet",
          "pode_tocar": ["shopman/shop/services/*.py", "docs/**"]},),
    )
    entries = [_entry(_row(id="DEV-2026-170")), _entry(_row(id="DEV-2026-165"))]
    kwargs.setdefault("created", T2_DAY)
    return guard.check_pr_body(body, entries, files=files, frentes=[frente], **kwargs)


def test_t2_pr_de_codigo_com_frente_aberta_e_tarefa_passa():
    assert _t2("Compromisso: DEV-2026-170\nTarefa: 2\n") == []


def test_t2_pr_de_codigo_sem_tarefa_reprova():
    assert _t2("Compromisso: DEV-2026-170\n") == [
        "T2: PR de código sem a linha 'Tarefa: <n>' da frente DEV-2026-170"
    ]
    assert _t2("Compromisso: DEV-2026-170\nTarefa: 3\n") == [
        "T2: a tarefa 3 não existe em DEV-2026-170"
    ]


def test_t2_pr_de_codigo_citando_frente_nao_aberta_reprova():
    errors = _t2("Compromisso: DEV-2026-170\nTarefa: 2\n", estado="PRONTA")
    assert len(errors) == 1 and "sem 'Compromisso:' de uma frente ABERTA" in errors[0]
    assert len(_t2("Compromisso: nenhum\n")) == 1


def test_t2_isentos_passam():
    assert _t2("Compromisso: DEV-2026-170\n", files=["docs/frentes/README.md", "CLAUDE.md"]) == []
    assert _t2("bump\n", author="app/dependabot") == []
    assert _t2("Compromisso: DEV-2026-165\n") == []
    assert _t2("Compromisso: DEV-2026-170\n", created=T2_DAY - dt.timedelta(days=1)) == []
    assert _t2("Compromisso: DEV-2026-170\n", files=None) == []  # fora da CI, sem a lista


def test_t2_pr_de_codigo_que_mexe_em_frente_reprova():
    assert _t2("Compromisso: DEV-2026-170\nTarefa: 2\n", files=[*CODE, "docs/frentes/DEV-2026-170.md"]) == [
        "T2: frente se abre e muda em PR só de docs do Chefe, nunca junto com código"
    ]
    assert _t2("Compromisso: DEV-2026-170\n", files=["docs/frentes/DEV-2026-170.md"]) == []


@pytest.mark.parametrize(
    ("present", "shallow", "fetch"),
    [
        (True, "false", None),  # a base já está no repositório: nenhum fetch
        (False, "true", ["git", "fetch", "--no-tags", "--depth=1", "origin", "abc123"]),  # CI
        (False, "false", ["git", "fetch", "--no-tags", "origin", "abc123"]),  # nunca raseia
    ],
)
def test_t2_lista_os_arquivos_contra_a_base(tmp_path: Path, present, shallow, fetch, monkeypatch):
    monkeypatch.delenv("GITHUB_REF", raising=False)
    calls: list[list[str]] = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        rc = 1 if cmd[1] == "cat-file" and not present else 0
        out = shallow if cmd[1] == "rev-parse" else "a.py\ndocs/b.md\n"
        return subprocess.CompletedProcess(cmd, rc, stdout=out, stderr="")

    assert guard.pr_files(tmp_path, "abc123", run=run) == ["a.py", "docs/b.md"]
    assert [cmd for cmd in calls if cmd[1] == "fetch"] == ([fetch] if fetch else [])
    assert calls[-1] == ["git", "diff", "--name-only", "--no-renames", "abc123...HEAD"]


def _t3(files: list[str], added: dict | None = None, pode: list[str] | None = None, **tarefa) -> list[str]:
    frente = guard.Frente(
        "DEV-2026-170", "frente", "ABERTA",
        ({"n": 2, "papel": "execucao", "modelo": "sonnet", "pode_tocar": pode or ["shopman/shop/**"], **tarefa},),
    )
    entries = [_entry(_row(id="DEV-2026-170"))]
    return guard.check_pr_body(
        "Compromisso: DEV-2026-170\nTarefa: 2\n", entries, created=T2_DAY,
        files=files, frentes=[frente], added=added,
    )


def test_t3_arquivo_fora_do_pode_tocar_reprova():
    errors = _t3(["shopman/shop/a.py", "shopman/storefront/b.py"])
    assert errors == ["T3: shopman/storefront/b.py fora do pode_tocar da tarefa 2 de DEV-2026-170"]


def test_t3_asterisco_nao_atravessa_barra_e_duplo_asterisco_atravessa():
    assert guard.matches_scope("a/b.py", ["a/*.py"])
    assert not guard.matches_scope("a/c/b.py", ["a/*.py"])
    assert guard.matches_scope("a/c/d/b.py", ["a/**/b.py"])
    assert guard.matches_scope("a/b.py", ["a/**/b.py"])
    assert guard.matches_scope("a/c/d/b.py", ["a/**"])
    assert guard.matches_scope("a/b.py", ["a/b.py"])
    assert not guard.matches_scope("a/b.pyc", ["a/b.py"])
    assert not guard.matches_scope("xa/b.py", ["a/b.py"])
    assert _t3(["scripts/x.py"], pode=["scripts/*.py"]) == []
    assert len(_t3(["scripts/t/x.py"], pode=["scripts/*.py"])) == 1


def test_t3_acima_do_teto_reprova_e_padrao_e_600():
    files = ["shopman/shop/a.py"]
    assert _t3(files, {"shopman/shop/a.py": 600}) == []
    errors = _t3(files, {"shopman/shop/a.py": 601})
    assert len(errors) == 1 and "601 linhas adicionadas" in errors[0] and "é 600" in errors[0]
    assert _t3(files, {"shopman/shop/a.py": 150}, teto_linhas=100)[0].startswith("T3: 150 linhas")


def test_t3_arquivo_gerado_e_binario_nao_contam():
    files = ["shopman/shop/a.py", "package-lock.json", "x/app.min.js", "logo.png",
             "surfaces/orders-nuxt/app/generated/ordersContract.ts", "contracts/projections/storefront_catalog.json"]
    added = {"shopman/shop/a.py": 50, "package-lock.json": 9000, "x/app.min.js": 900,
             "logo.png": None, "surfaces/orders-nuxt/app/generated/ordersContract.ts": 700,
             "contracts/projections/storefront_catalog.json": 700}
    pode = ["shopman/shop/**", "package-lock.json", "x/*.js", "logo.png", "surfaces/**", "contracts/**"]
    assert _t3(files, added, pode=pode, teto_linhas=100) == []


def test_t3_dentro_do_escopo_e_do_teto_passa_e_sem_numstat_so_confere_escopo():
    assert _t3(["shopman/shop/a.py"], {"shopman/shop/a.py": 10}) == []
    assert _t3(["shopman/shop/a.py"], None) == []


def test_t3_mover_arquivo_de_fora_do_escopo_reprova_citando_o_caminho_antigo(tmp_path: Path):
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.email", "t@t")
    git("config", "user.name", "t")
    (tmp_path / "shopman").mkdir()
    (tmp_path / "scripts").mkdir()
    (tmp_path / "shopman/x.py").write_text("".join(f"l{i}\n" for i in range(20)))
    git("add", "-A")
    git("commit", "-qm", "base")
    base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=tmp_path, capture_output=True, text=True).stdout.strip()
    git("mv", "shopman/x.py", "scripts/x.py")
    git("commit", "-qm", "move")

    files = guard.pr_files(tmp_path, base)
    assert sorted(files) == ["scripts/x.py", "shopman/x.py"]
    assert _t3(files, pode=["scripts/*.py"]) == [
        "T3: shopman/x.py fora do pode_tocar da tarefa 2 de DEV-2026-170"
    ]


def test_t3_pr_added_le_numstat_e_binario_vira_none(monkeypatch):
    monkeypatch.delenv("GITHUB_REF", raising=False)
    def run(cmd, **kwargs):
        assert cmd == ["git", "diff", "--numstat", "--no-renames", "abc...HEAD"]
        return subprocess.CompletedProcess(cmd, 0, stdout="12\t3\ta.py\n-\t-\tlogo.png\n", stderr="")

    assert guard.pr_added(Path("."), "abc", run=run) == {"a.py": 12, "logo.png": None}


def test_t2_a_ci_passa_a_base_do_pr():
    workflow = (Path(__file__).resolve().parents[2] / ".github/workflows/runtime-gate.yml").read_text()
    assert "PR_BASE_SHA: ${{ github.event.pull_request.base.sha }}" in workflow


# ── T5: o aceite pendente é congelado e quem responde é o git (DEV-2026-165, I5) ───

ID = "DEV-2026-170"
FINAL = "tests/test_a.py"
PEND = "tests/pendente_test_a.py"
ERRO_T5 = f"T5: o aceite {FINAL} só pode ficar como está ou ser renomeado do pendente, sem mudar um byte"
X, Y, VAZIO = "bx", "by", (None, None)


def _t5(papel="execucao", tipo="frente", entrega=((X, None), (None, X)), pode=None, com_entrega=True) -> list[str]:
    frente = guard.Frente(
        ID, tipo, "ABERTA",
        ({"n": 2, "papel": papel, "modelo": "sonnet", "pode_tocar": pode or ["a/**", "tests/**"]},),
        (FINAL,),
    )
    return guard.check_pr_body(
        f"Compromisso: {ID}\nTarefa: 2\n", [_entry(_row(id=ID))], created=T2_DAY,
        files=["a/x.py", FINAL, PEND], frentes=[frente], entrega={FINAL: entrega} if com_entrega else None,
    )


# (antes, depois) do par (pendente, final) -> passa? Só o intocado e o X renomeado byte a byte passam.
CASOS_T5 = [
    (((X, None), (None, X)), True),   # R100: entrega
    (((X, None), (X, None)), True),   # intocado: outra tarefa o entrega
    (((None, X), (None, X)), True),   # final já entregue, intocado
    ((VAZIO, VAZIO), True),           # nem existe
    (((X, None), (Y, None)), False),  # M do pendente
    (((X, None), (None, Y)), False),  # R abaixo de 100
    (((X, None), VAZIO), False),      # D do pendente
    ((VAZIO, (None, X)), False),      # A do final sem pendente (achado 1 da 12ª rodada)
    (((None, X), (None, Y)), False),  # M do final entregue
    (((None, X), VAZIO), False),      # D do final entregue, ou origem de um R para outro lugar
    (((None, X), (X, None)), False),  # entrega ao contrário
    (((X, None), (X, X)), False),     # cópia: o final aparece e o pendente fica
    (((X, Y), (None, Y)), False),     # os dois já existiam: não é entrega
    (((X, Y), (None, X)), False),     # o pendente sobrescreve um final que já existia
]


def test_t5_a_regra_unica_compara_os_blobs_do_par():
    for entrega, passa in CASOS_T5:
        assert _t5(entrega=entrega) == ([] if passa else [ERRO_T5]), entrega
    ruim = ((X, None), (Y, None))
    assert _t5(tipo="reparo", entrega=ruim) == []  # reparo com o aceite no pode_tocar pode alterá-lo
    assert ERRO_T5 in _t5(tipo="reparo", entrega=ruim, pode=["a/**"])  # aceite fora do pode_tocar: não
    assert _t5(tipo="frente", entrega=ruim) == [ERRO_T5]  # a exceção é só do reparo
    assert _t5(com_entrega=False) == []
    # na tarefa de aceite o pendente é escrito à vontade, o final nunca é escrito direto
    for entrega, passa in ((((None, None), (X, None)), True), (((X, None), (Y, None)), True), (((X, None), (None, X)), True),
                           ((VAZIO, (None, X)), False), (((None, X), (None, Y)), False), (((X, Y), (None, X)), False)):
        assert _t5(papel="aceite", entrega=entrega) == ([] if passa else [ERRO_T5]), entrega
    assert _t5(papel="revisao", entrega=ruim) == [ERRO_T5]  # qualquer outro papel vale como a execução


def test_t5_confere_o_aceite_de_toda_frente_citada():
    def frente(ident, aceite, n=2):
        return guard.Frente(ident, "frente", "ABERTA", ({"n": n, "papel": "execucao", "modelo": "s", "pode_tocar": ["a/**", "tests/**"]},), aceite)

    erros = guard.check_pr_body(
        "Compromisso: DEV-2026-001, DEV-2026-170\nTarefa: 2\n", [_entry(_row(id=ID)), _entry(_row(id="DEV-2026-001"))],
        created=T2_DAY, files=["a/x.py"], frentes=[frente("DEV-2026-001", ()), frente(ID, (FINAL,))],
        entrega={FINAL: ((X, None), (Y, None))})
    assert ERRO_T5 in erros  # a segunda frente citada também é conferida
    erros = guard.check_pr_body(
        "Compromisso: DEV-2026-001, DEV-2026-170\nTarefa: 2\n", [_entry(_row(id=ID)), _entry(_row(id="DEV-2026-001"))],
        created=T2_DAY, files=["a/x.py"], frentes=[frente("DEV-2026-001", ()), frente(ID, (FINAL,), n=9)],
        entrega={FINAL: ((X, None), (Y, None))})
    assert ERRO_T5 in erros  # mesmo sem a tarefa citada nela


def test_o_escopo_e_o_da_primeira_frente_citada_na_ordem_do_corpo():
    def frente(ident, pode):
        return guard.Frente(ident, "frente", "ABERTA", ({"n": 1, "papel": "execucao", "modelo": "s", "pode_tocar": pode},))

    frentes = [frente("DEV-2026-001", ["**"]), frente("DEV-2026-999", ["allowed.py"])]  # a ordem das fichas é alfabética
    for corpo, erros in (("DEV-2026-999, DEV-2026-001", 1), ("DEV-2026-001, DEV-2026-999", 0)):
        saida = guard.check_pr_body(f"Compromisso: {corpo}\nTarefa: 1\n", [_entry(_row(id="DEV-2026-001")), _entry(_row(id="DEV-2026-999"))],
                                    created=T2_DAY, files=["forbidden.py"], frentes=frentes)
        assert len(saida) == erros and all("forbidden.py fora do pode_tocar" in e for e in saida), corpo


def test_t5_o_par_entregue_conta_no_pode_tocar_e_nao_soma_linhas():
    def t3(pode, entrega=((X, None), (None, X)), papel="execucao", added=None):
        frente = guard.Frente(ID, "frente", "ABERTA", ({"n": 2, "papel": papel, "modelo": "s", "pode_tocar": pode,
                                                         "teto_linhas": 10},), (FINAL,))
        return guard.check_pr_body(f"Compromisso: {ID}\nTarefa: 2\n", [_entry(_row(id=ID))], created=T2_DAY,
                                   files=["a/x.py", FINAL, PEND], frentes=[frente], entrega={FINAL: entrega},
                                   added=added or {"a/x.py": 5, FINAL: 80, PEND: 0})

    assert t3(["a/**", FINAL]) == []  # só o nome final listado; as 80 linhas do renomeio não contam
    assert f"T3: {FINAL} fora do pode_tocar da tarefa 2 de {ID}" in t3(["a/**"])  # o aceite de outra tarefa não sai do escopo
    sem = t3(["a/**", FINAL], entrega=((X, None), (None, Y)))  # não é a entrega: o pendente fica fora e as linhas contam
    assert f"T3: {PEND} fora do pode_tocar da tarefa 2 de {ID}" in sem and any("85 linhas" in e for e in sem)
    assert t3(["a/**", PEND], papel="aceite", added={"a/x.py": 5, PEND: 3}) == [
        f"T3: {FINAL} fora do pode_tocar da tarefa 2 de {ID}"]  # na tarefa de aceite o pode_tocar lista o pendente


def test_t2_frente_pronta_so_vale_para_tarefa_de_aceite():
    def pr(estado, papel):
        frente = guard.Frente(ID, "frente", estado, ({"n": 1, "papel": papel, "modelo": "s", "pode_tocar": ["tests/**"]},))
        return guard.check_pr_body(f"Compromisso: {ID}\nTarefa: 1\n", [_entry(_row(id=ID))], created=T2_DAY,
                                   files=["tests/pendente_test_a.py"], frentes=[frente])

    assert pr("PRONTA", "aceite") == [] and pr("ABERTA", "execucao") == []
    assert "T2: PR de código sem 'Compromisso:' de uma frente ABERTA" in pr("PRONTA", "execucao")[0]


def test_frente_e_tarefa_do_pr_e_a_regra_unica_da_t2():  # o revisor lê a mesma (I5b)
    def frente(ident, estado, papel):
        return guard.Frente(ident, "frente", estado, ({"n": 1, "papel": papel, "modelo": "s", "pode_tocar": ["t/**"]},))

    execucao, aceite = frente("DEV-2026-170", "ABERTA", "execucao"), frente("DEV-2026-171", "ABERTA", "aceite")
    corpo = "Compromisso: DEV-2026-170, DEV-2026-171\nTarefa: 1\n"
    assert guard.tarefa_do_pr(corpo, [aceite, execucao]) == (execucao, execucao.tarefas[0])  # a primeira citada
    assert guard.tarefa_do_pr(corpo.replace("DEV-2026-170, ", ""), [aceite, execucao])[0] is aceite
    assert guard.tarefa_do_pr(corpo.replace("Tarefa: 1", "Tarefa: 2"), [aceite, execucao]) is None
    assert guard.tarefa_do_pr(corpo, [frente("DEV-2026-170", "PRONTA", "execucao")]) is None  # PRONTA só com aceite


def _git(tmp_path: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True, text=True).stdout


def test_t5_o_git_entrega_os_blobs_e_so_a_entrega_passa(tmp_path: Path):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@t")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "tests").mkdir()
    corpo = "".join(f"def test_{i}():\n    assert {i}\n" for i in range(30))
    for nome in "abcdeg":
        (tmp_path / f"tests/pendente_test_{nome}.py").write_text(corpo)
    for nome in "fh":  # f, h: aceite já entregue (sem pendente)
        (tmp_path / f"tests/test_{nome}.py").write_text(corpo)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "base")
    base = _git(tmp_path, "rev-parse", "HEAD").strip()
    _git(tmp_path, "mv", "tests/pendente_test_a.py", "tests/test_a.py")  # R100
    _git(tmp_path, "mv", "tests/pendente_test_b.py", "tests/test_b.py")
    (tmp_path / "tests/test_b.py").write_text(corpo.replace("assert 3", "assert 4"))  # R < 100
    (tmp_path / "tests/pendente_test_c.py").write_text(corpo + "# x\n")  # M, sem renomear
    (tmp_path / "tests/pendente_test_e.py").unlink()  # D sem entregar
    (tmp_path / "tests/test_f.py").write_text(corpo + "# x\n")  # final entregue, mexido
    (tmp_path / "tests/test_n.py").write_text(corpo)  # A do final sem pendente nenhum
    _git(tmp_path, "mv", "tests/test_h.py", "tests/outro.py")  # o final some, origem de um R100
    (tmp_path / "tests/test_g.py").write_text(corpo)  # g: o final aparece e o pendente fica (cópia)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "entrega")  # d: intocado
    nomes = "abcdefghn"
    frente = guard.Frente(ID, "frente", "ABERTA", ({"n": 2, "papel": "execucao", "modelo": "s", "pode_tocar": ["**"]},),
                          tuple(f"tests/test_{n}.py" for n in nomes))
    entrega = guard.pr_entrega(tmp_path, base, [frente])
    passa = {n: guard.check_aceite(frente, frente.tarefas[0], {f"tests/test_{n}.py": entrega[f"tests/test_{n}.py"]}) == []
             for n in nomes}
    assert passa == {"a": True, "b": False, "c": False, "d": True, "e": False, "f": False, "g": False, "h": False, "n": False}
    antes, depois = entrega["tests/test_a.py"]
    assert antes[0] == depois[1] and antes[1] is None and depois[0] is None  # o mesmo blob mudou de nome


def test_pr_files_e_pr_added_ignoram_o_que_o_main_ganhou_depois_da_base(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("GITHUB_REF", "refs/pull/1/merge")
    """Base B; o PR muda a.py; o main ganha b.md depois de B; HEAD = merge do PR sobre o main novo."""
    def git(*args):
        return subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True, text=True).stdout.strip()

    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@t")
    git("config", "user.name", "t")
    (tmp_path / "base.txt").write_text("x\n")
    git("add", "base.txt")
    git("commit", "-qm", "B")
    base = git("rev-parse", "HEAD")
    git("checkout", "-qb", "pr")
    (tmp_path / "a.py").write_text("a1\na2\n")
    git("add", "a.py")
    git("commit", "-qm", "pr")
    git("checkout", "-q", "main")
    (tmp_path / "b.md").write_text("b\n")
    (tmp_path / "pendente_test_b.py").write_text("b\n")
    git("add", "b.md", "pendente_test_b.py")
    git("commit", "-qm", "main andou")
    git("merge", "-q", "--no-ff", "-m", "merge do PR", "pr")

    assert guard.pr_files(tmp_path, base) == ["a.py"]
    assert guard.pr_added(tmp_path, base) == {"a.py": 2}
    antes, depois = guard.pr_entrega(tmp_path, base, [guard.Frente(ID, "frente", "ABERTA", (), ("test_b.py",))])["test_b.py"]
    assert antes == depois and antes[0] is not None and antes[1] is None

    # o checkout da CI: raso (profundidade 1), HEAD sem pais no enxerto, base fora do repositório
    raso = tmp_path.parent / (tmp_path.name + "-raso")
    subprocess.run(["git", "clone", "-q", "--depth=1", f"file://{tmp_path}", str(raso)], check=True)
    assert guard.pr_files(raso, base) == ["a.py"]
    assert guard.pr_added(raso, base) == {"a.py": 2}


def test_branch_com_merge_do_main_devolve_so_o_arquivo_do_pr(tmp_path: Path, monkeypatch):
    """Fora do merge ref (GITHUB_REF vazio), HEAD de dois pais é merge do main no branch."""
    monkeypatch.delenv("GITHUB_REF", raising=False)

    def git(*args):
        return subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True, text=True).stdout.strip()

    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@t")
    git("config", "user.name", "t")
    (tmp_path / "base.txt").write_text("x\n")
    git("add", "base.txt")
    git("commit", "-qm", "B")
    git("checkout", "-qb", "pr")
    (tmp_path / "a.py").write_text("a1\na2\n")
    git("add", "a.py")
    git("commit", "-qm", "pr")
    git("checkout", "-q", "main")
    (tmp_path / "b.md").write_text("b\n")
    git("add", "b.md")
    git("commit", "-qm", "main andou")
    base = git("rev-parse", "HEAD")  # a base do evento: o main que o branch absorve
    git("checkout", "-q", "pr")
    git("merge", "-q", "--no-ff", "-m", "main no branch", "main")

    assert guard.pr_files(tmp_path, base) == ["a.py"]
    assert guard.pr_added(tmp_path, base) == {"a.py": 2}


# ── T6: PR de correção nomeia a origem do defeito (DEV-2026-165, I6) ────

T6_DAY = guard.T6_GATE_START
ORIGEM = "Origem do defeito:"
NENHUM = "Compromisso: nenhum\n"
REPARO = "Compromisso: DEV-2026-170\nTarefa: 2\n"


def _t6(body: str, title: str | None = "fix(loja): x", tarefa: str = "execucao", estado: str = "ABERTA",
        files: list[str] | None = CODE, **kwargs) -> list[str]:
    frente = guard.Frente("DEV-2026-170", "reparo", estado, ({"n": 2, "papel": tarefa, "pode_tocar": ["**"]},))
    entries = [_entry(_row(id="DEV-2026-170")), _entry(_row(id="DEV-2026-165"))]
    kwargs.setdefault("created", T6_DAY)
    return [e for e in guard.check_pr_body(body, entries, files=files, frentes=[frente], title=title, **kwargs)
            if e.startswith("T6:")]


@pytest.mark.parametrize("valor", ["#4001", "anterior ao esquema", "Externo", "ANTERIOR AO ESQUEMA"])
def test_t6_fix_sem_a_linha_reprova_e_com_cada_valor_passa(valor):
    assert len(_t6(NENHUM)) == 1
    assert _t6(f"{NENHUM}{ORIGEM} {valor}\n") == []


@pytest.mark.parametrize("valor", ["#abc", "talvez", "#12 (comentário)", "externo, acho", ""])
def test_t6_valor_invalido_reprova(valor):
    assert len(_t6(f"{NENHUM}{ORIGEM} {valor}\n")) == 1


@pytest.mark.parametrize("linha", [f" {ORIGEM} externo", f"- {ORIGEM} externo", "origem do defeito: externo",
                                   f"{ORIGEM.upper()} externo"])
def test_t6_rotulo_so_vale_exato_e_na_coluna_zero(linha):
    assert len(_t6(f"{NENHUM}{linha}\n")) == 1  # conta como sem linha
    assert _t6(f"{NENHUM}{ORIGEM}\texterno \t\n") == []
    assert _t6(f"{NENHUM}{ORIGEM} externo\r\n") == []  # corpo de PR com CRLF
    assert len(_t6(f"{NENHUM}{ORIGEM}\u00a0externo\n")) == 1  # espaço não separável não é espaço da gramática


def test_t6_frente_citada_que_nao_carrega_reprova_com_o_motivo():
    erro = _t6(f"{REPARO}{ORIGEM} externo\n", erros_frentes=["docs/frentes/DEV-2026-170.md: JSON ilegível"])
    assert len(erro) == 1 and "não carrega" in erro[0] and "ilegível" in erro[0]


def test_t6_duas_linhas_ou_linha_so_em_comentario_reprovam():
    assert len(_t6(f"{NENHUM}{ORIGEM} externo\n{ORIGEM} #4001\n")) == len(_t6(f"{NENHUM}<!-- {ORIGEM} externo -->\n")) == 1
    assert _t6(f"{NENHUM}<!-- exemplo\n{ORIGEM} #1\n-->\n{ORIGEM} externo\n") == []


def test_t6_roda_tambem_sem_compromisso_e_os_erros_se_somam():
    erros = guard.check_pr_body("", [], created=T6_DAY, title="fix: x")
    assert [e[:3] for e in erros] == ["PR ", "T6:"]


def test_t6_fix_so_de_docs_e_fix_da_implantacao_tambem_nomeiam():
    assert len(_t6(NENHUM, title="fix(docs): x", files=["docs/x.md"])) == 1
    assert len(_t6("Compromisso: DEV-2026-165\n", title="FIX!: x")) == 1


def test_t6_reparo_de_execucao_reprova_em_pronta_e_aberta_e_o_resto_nao_e_cobrado():
    for estado in ("PRONTA", "ABERTA"):
        assert len(_t6(REPARO, title="test(loja): x", estado=estado)) == 1
    assert _t6(f"{REPARO}{ORIGEM} externo\n", title="test(loja): x") == []
    assert _t6(REPARO, title="test(loja): x", tarefa="aceite") == []
    assert len(_t6("Compromisso: DEV-2026-165\n" + REPARO, title="test(loja): x")) == 1  # a frente é a 2ª linha
    assert _t6(f"{NENHUM}{ORIGEM} lixo\n", title="feat(loja): x") == []  # a linha é ignorada
    assert _t6(NENHUM, title=None) == []  # sem PR_TITLE só vale o reparo


def test_t6_isencoes_sao_so_o_dependabot_e_a_data_e_a_origem_nao_e_o_proprio_pr():
    assert _t6(NENHUM, author="app/dependabot") == []
    assert _t6(NENHUM, created=T6_DAY - dt.timedelta(days=1)) == []
    assert len(_t6(f"{NENHUM}{ORIGEM} #4050\n", number=4050)) == 1
    assert _t6(f"{NENHUM}{ORIGEM} #4050\n") == []  # sem PR_NUMBER a checagem é pulada


class _Run:
    def __init__(self, stdout: str = "", stderr: str = "", code: int = 0, boom: bool = False):
        self.out, self.err, self.code, self.boom, self.cmds = stdout, stderr, code, boom, []

    def __call__(self, cmd, **_):
        self.cmds.append(cmd)
        if self.boom:
            raise OSError("sem rede")
        return type("Done", (), {"stdout": self.out, "stderr": self.err, "returncode": self.code})()


def test_t6_com_gh_mergeado_passa_e_o_resto_reprova():
    def com(run):
        return _t6(f"{NENHUM}{ORIGEM} #4001\n", verificar_origem=lambda n: guard.origem_mergeada(n, run=run))
    ok = _Run('{"state": "MERGED", "mergedAt": "2026-12-01T10:00:00Z", "baseRefName": "main"}')
    assert com(ok) == [] and ok.cmds[0][:4] == ["gh", "pr", "view", "4001"]
    assert "não é um PR mergeado" in com(_Run('{"state": "OPEN", "mergedAt": null}'))[0]
    assert len(com(_Run('{"state": "MERGED", "mergedAt": "2026-12-01", "baseRefName": "x"}'))) == 1
    assert "não é um PR" in com(_Run(stderr="Could not resolve to a PullRequest", code=1))[0]
    for run in (_Run(stderr="HTTP 502", code=1), _Run(boom=True), _Run("lixo")):
        assert len(com(run)) == 1


def test_t6_main_le_titulo_e_numero_do_ambiente(tmp_path, monkeypatch):
    for pasta in ("docs/frentes", "docs/coordination/commitments"):
        (tmp_path / pasta).mkdir(parents=True)
    monkeypatch.delenv("PR_BASE_SHA", raising=False)  # a CI do PR o exporta (`--pr-base` lê dele)
    monkeypatch.setenv("PR_TITLE", "fix(x): y")
    monkeypatch.setenv("PR_NUMBER", "77")
    args = ["--root", str(tmp_path), "--pr-body-env", "--no-fail-overdue", "--pr-created", "2026-12-06"]
    monkeypatch.setenv("PR_BODY", NENHUM)
    assert guard.main(args) == 1
    monkeypatch.setenv("PR_BODY", f"{NENHUM}{ORIGEM} externo\n")
    assert guard.main(args) == 0


def test_t6_fila_pr_renomeado_para_fix_sem_a_linha_reprova(tmp_path):
    def pr(titulo, corpo, autor="pablo"):
        return _Run(json.dumps({"title": titulo, "body": corpo, "author": {"login": autor},
                                "createdAt": "2026-12-06T10:00:00Z"}))
    assert len(guard.t6_do_pr(tmp_path, 4050, run=pr("fix(loja): x", NENHUM))) == 1
    assert guard.t6_do_pr(tmp_path, 4050, run=pr("WIP: loja", NENHUM)) == []
    assert guard.t6_do_pr(tmp_path, 4050, run=pr("fix: x", "", autor="app/dependabot")) == []
    assert guard.t6_do_pr(tmp_path, 4050, run=pr("fix: x", f"{ORIGEM} externo\n")) == []
    assert "não deu para ler" in guard.t6_do_pr(tmp_path, 4050, run=_Run(stderr="HTTP 502", code=1))[0]

# ── T5: a frente só vai a ABERTA com o aceite pendente no main (DEV-2026-165, I5b) ───

NOVO = "tests/test_b.py"
ABRE = f"T5: frente {ID} abre sem o aceite pendente {PEND} no main"


def _ficha(estado="ABERTA", tipo="frente", aceite=(FINAL,), pode=("a/**",)) -> str:
    dado = {"id": ID, "tipo": tipo, "estado": estado, "aceite": list(aceite),
            "tarefas": [{"n": 1, "papel": "execucao", "modelo": "sonnet", "pode_tocar": list(pode)}]}
    return f"---\n{json.dumps(dado)}\n---\n"


def _commit(root: Path, arquivos: dict[str, str], msg: str = "c") -> str:
    """`dir` vira diretório, `link` vira symlink; o resto é o conteúdo do arquivo."""
    for caminho, conteudo in arquivos.items():
        alvo = root / caminho
        alvo.parent.mkdir(parents=True, exist_ok=True)
        if conteudo == "dir":
            alvo.mkdir()
            (alvo / "x.py").write_text("x\n")
        elif conteudo == "link":
            alvo.symlink_to("x.txt")
        else:
            alvo.write_text(conteudo)
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", msg)
    return _git(root, "rev-parse", "HEAD").strip()


def _abre(tmp_path: Path, main: dict[str, str], tipo="frente", aceite=(FINAL,), pode=("a/**",)) -> list[str]:
    """O main (`base`) num repositório de verdade; a frente, ABERTA no HEAD do PR."""
    root = tmp_path / str(len(list(tmp_path.iterdir())))
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@t")
    _git(root, "config", "user.name", "t")
    base = _commit(root, {"x.txt": "x\n", **main})
    tarefas = ({"n": 1, "papel": "execucao", "modelo": "sonnet", "pode_tocar": list(pode)},)
    return guard.check_abertura(root, base, [guard.Frente(ID, tipo, "ABERTA", tarefas, tuple(aceite))])


def test_t5_abertura_so_com_o_pendente_no_main_como_arquivo_regular(tmp_path: Path):
    assert _abre(tmp_path, {PEND: "def test(): assert False\n"}) == []
    assert _abre(tmp_path, {}) == [ABRE]  # nasce ABERTA sem o pendente
    assert _abre(tmp_path, {PEND: "dir"}) == [ABRE]
    assert _abre(tmp_path, {PEND: "link"}) == [ABRE]
    assert _abre(tmp_path, {}, aceite=()) == [f"T5: frente {ID} abre sem aceite declarado em 'aceite'"]
    assert _abre(tmp_path, {}, tipo="remocao", aceite=()) == []  # remocao não tem pendente


def test_t5_abertura_aceita_o_final_ja_no_main_so_se_ja_era_do_aceite(tmp_path: Path):
    ficha = f"docs/frentes/{ID}.md"
    assert _abre(tmp_path, {FINAL: "x\n", ficha: _ficha("FECHADA")}) == []  # reabertura de frente entregue
    assert _abre(tmp_path, {FINAL: "x\n", ficha: _ficha("FECHADA", aceite=())}) == [ABRE]  # caminho novo no aceite
    assert _abre(tmp_path, {FINAL: "x\n"}) == [ABRE]  # frente nova citando um teste que já existe
    assert _abre(tmp_path, {FINAL: "x\n"}, tipo="reparo", pode=("tests/**",)) == []  # aceite_alteravel do reparo
    assert _abre(tmp_path, {FINAL: "x\n"}, tipo="reparo") == [ABRE]  # reparo sem o aceite no pode_tocar


def test_t5_abertura_so_reconfere_a_aberta_que_mudou_tipo_ou_aceite(tmp_path: Path):
    ficha = f"docs/frentes/{ID}.md"
    assert _abre(tmp_path, {ficha: _ficha()}) == []  # já ABERTA, sem mudança: não se reconfere
    novo = f"T5: frente {ID} abre sem o aceite pendente tests/pendente_test_b.py no main"
    assert _abre(tmp_path, {ficha: _ficha()}, aceite=(FINAL, NOVO)) == [ABRE, novo]
    assert _abre(tmp_path, {ficha: _ficha(), PEND: "x\n"}, aceite=(FINAL, NOVO)) == [novo]
    assert _abre(tmp_path, {ficha: _ficha(tipo="remocao")}) == [ABRE]  # remocao virando frente
    assert _abre(tmp_path, {ficha: _ficha(tipo="remocao", aceite=())}, tipo="remocao", aceite=()) == []


def _pr_que_abre(tmp_path: Path, main_ganha: dict[str, str]) -> tuple[Path, str, Path]:
    """B; o PR (só de docs) põe a frente ABERTA; o main ganha `main_ganha` depois de B; HEAD é o
    merge do PR sobre o main novo, como o checkout da CI. Sem remoto: um fetch quebraria."""
    tmp_path.mkdir()
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@t")
    _git(tmp_path, "config", "user.name", "t")
    ledger = tmp_path / guard.LEDGER_DIR / f"{ID}.json"
    ledger.parent.mkdir(parents=True)
    ledger.write_text(guard.entry_json(_entry(_row(id=ID, revisar="2026-12-30"))), encoding="utf-8")
    base = _commit(tmp_path, {"x.txt": "x\n"}, "B")
    _git(tmp_path, "checkout", "-qb", "pr")
    _commit(tmp_path, {f"docs/frentes/{ID}.md": _ficha()}, "abre a frente")
    _git(tmp_path, "checkout", "-q", "main")
    _commit(tmp_path, {"y.md": "y\n", **main_ganha}, "main andou")
    _git(tmp_path, "merge", "-q", "--no-ff", "-m", "merge do PR", "pr")
    corpo = tmp_path.parent / f"{tmp_path.name}-corpo.md"
    corpo.write_text(f"Compromisso: {ID}\n")
    return tmp_path, base, corpo


def _gate(root: Path, base: str, corpo: Path, capsys) -> tuple[int, str]:
    codigo = guard.main(["--root", str(root), "--pr-body", str(corpo), "--pr-base", base,
                         "--pr-created", "2026-12-04", "--today", "2026-12-04", "--no-fail-overdue"])
    return codigo, capsys.readouterr().out


def test_t5_abertura_roda_pelo_main_no_pr_so_de_docs_contra_o_primeiro_pai(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_REF", "refs/pull/1/merge")
    codigo, saida = _gate(*_pr_que_abre(tmp_path / "sem", {}), capsys)
    assert codigo == 1 and [linha for linha in saida.splitlines() if linha.startswith("[FAIL]")] == [f"[FAIL] {ABRE}"]
    # o pendente entrou no main depois do --pr-base: vale o primeiro pai do merge, sem fetch
    codigo, saida = _gate(*_pr_que_abre(tmp_path / "com", {PEND: "x\n"}), capsys)
    assert codigo == 0 and "[FAIL]" not in saida
    monkeypatch.delenv("GITHUB_REF")  # fora da CI não há o main: não se confere, e o script diz
    codigo, saida = _gate(*_pr_que_abre(tmp_path / "local", {}), capsys)
    assert codigo == 0 and "[WARN] T5: a abertura de frente não se conferiu" in saida


def test_t2_a_isencao_da_implantacao_acaba_por_data():
    assert _t2("Compromisso: DEV-2026-165\n", created=guard.IMPLANTACAO_ATE - dt.timedelta(days=1)) == []
    for created in (guard.IMPLANTACAO_ATE, None):  # PR de 05/12 em diante, ou sem data: reprova
        erros = _t2("Compromisso: DEV-2026-165\n", created=created)
        assert len(erros) == 1 and erros[0].startswith("T2: PR de código sem 'Compromisso:' de uma frente ABERTA")


# ── DEV-2026-185 t3: registros derivados (bordas que o aceite deixou ao executor) ──

UNITS_JSON = "docs/architecture/orchestrator-units.json"
ORQUESTRADOR_4 = {UNITS_JSON, "docs/architecture/orchestrator-inventory.json",
                  "docs/architecture/orchestrator-unit.schema.json", "docs/architecture/orchestrator-instance-debt.json"}
CUSTO_2 = {"scripts/test-shard-weights.json", "scripts/test-cost-baseline.json"}


def _derivados(caminhos, pode, status=None, citados=()):
    return {d.registro for d in guard.registros_derivados(caminhos, pode, status, frozenset(citados))}


def test_teste_citado_apagado_em_qualquer_caminho_puxa_os_registros():
    citado = "shopman/storefront/tests/test_cupom.py"
    assert _derivados([citado], [citado], {citado: "D"}, {citado}) == ORQUESTRADOR_4 | CUSTO_2


def test_teste_citado_so_editado_ou_nao_citado_apagado_nao_puxa_o_manifesto():
    citado, outro = "shopman/storefront/tests/test_cupom.py", "shopman/storefront/tests/test_outro.py"
    assert _derivados([citado], [citado], {citado: "M"}, {citado}) == set()
    assert not _derivados([outro], [outro], {outro: "D"}, {citado}) & ORQUESTRADOR_4


def test_test_py_so_editado_nao_puxa_o_custo():
    t = "shopman/backstage/tests/test_x.py"
    assert _derivados([t], [t], {t: "M"}) == set()
    assert _derivados([t], [t], {t: "A"}) == CUSTO_2


def test_fonte_fora_do_pode_tocar_nao_puxa():
    assert _derivados(["shopman/shop/services/cupom.py"], ["docs/*.md"], {}) == set()


def test_sem_status_o_caminho_vale_para_qualquer_gesto():
    t = "shopman/shop/tests/test_a.py"
    assert _derivados([t], [t], None, {t}) == ORQUESTRADOR_4 | CUSTO_2


def test_runtime_gate_executa_os_curingas_num_passo_de_run():
    import yaml
    wf = yaml.safe_load((Path(__file__).resolve().parents[2] / ".github/workflows/runtime-gate.yml").read_text())
    runs = "\n".join(s.get("run", "") for j in wf["jobs"].values() for s in j.get("steps", []))
    for nome in ("test_check_frentes", "test_check_commitments", "test_brief", "test_revisor"):
        assert f"scripts/tests/{nome}*.py" in runs


def test_py_com_nome_de_teste_fora_de_tests_e_fonte_de_producao_do_orquestrador():
    # `production_sources` só exclui `tests/` e `migrations/`: o nome `test_*.py` não decide
    f = "shopman/shop/test_foo.py"
    assert _derivados([f], [f], {f: "M"}) == ORQUESTRADOR_4


def _frente_da_t3(tarefa: dict) -> guard.Frente:
    return guard.Frente("DEV-2026-230", "reparo", "ABERTA", (tarefa,), ())


def _corpo_da_t3() -> str:
    return "Compromisso: DEV-2026-230\nTarefa: 1\n"


def test_t3_admite_os_quatro_registros_derivados_do_orquestrador():
    fonte = "shopman/shop/services/pedido.py"
    tarefa = {"n": 1, "pode_tocar": [fonte], "teto_linhas": 100}
    assert _derivados([fonte], [fonte], {fonte: "M"}) == ORQUESTRADOR_4
    arquivos = [fonte, *sorted(ORQUESTRADOR_4)]
    # o caminho real: `check_task` deriva os quatro e os entrega ao `check_scope`
    erros = guard.check_task(_corpo_da_t3(), ["DEV-2026-230"], created=None, files=arquivos,
                             frentes=[_frente_da_t3(tarefa)], status={fonte: "M"})
    assert erros == [], "check_task não admitiu os quatro registros derivados"


def test_t3_conta_as_linhas_dos_registros_derivados_no_teto():
    fonte = "shopman/shop/services/pedido.py"
    tarefa = {"n": 1, "pode_tocar": [fonte], "teto_linhas": 13}
    arquivos = [fonte, *sorted(ORQUESTRADOR_4)]
    added = {fonte: 1, **dict.fromkeys(ORQUESTRADOR_4, 3)}
    # 1 linha na fonte + 3 em cada um dos quatro registros = 13, exatamente o teto
    assert guard.check_task(_corpo_da_t3(), ["DEV-2026-230"], created=None, files=arquivos,
                            frentes=[_frente_da_t3(tarefa)], added=added,
                            status={fonte: "M"}) == []
    tarefa["teto_linhas"] = 12
    erros = guard.check_task(_corpo_da_t3(), ["DEV-2026-230"], created=None, files=arquivos,
                             frentes=[_frente_da_t3(tarefa)], added=added,
                             status={fonte: "M"})
    assert len(erros) == 1 and "13 linhas adicionadas" in erros[0] and "é 12" in erros[0]


def test_issue_semanal_so_toca_a_de_titulo_exato(tmp_path: Path, gh_falso):
    script = Path(__file__).resolve().parents[1] / "commitments_issue.sh"
    parecidas = [{"number": 3900, "title": "Revisar compromissos vencidos da Concierge"},
                 {"number": 3901, "title": "Compromissos vencidos de novembro"}]
    exata = {"number": 2542, "title": "Compromissos vencidos"}
    env = {"GITHUB_REPOSITORY": "dono/repo"}

    def semana(vencidos: int, issues: list[dict]):
        relatorio = tmp_path / "overdue.md"
        relatorio.write_text(f"<!-- commitments-overdue: {vencidos} -->\nrelatório\n", encoding="utf-8")
        proc, chamadas = gh_falso(["bash", str(script), str(relatorio)], [*parecidas, *issues], tmp_path, env)
        assert proc.returncode == 0, proc.stderr
        assert not any(n in c for c in chamadas for n in ("3900", "3901"))
        return proc.stdout.strip(), chamadas

    saida, chamadas = semana(2, [])
    assert saida == "issue criada (2 vencidos)" and any(c[:2] == ("issue", "create") for c in chamadas)
    saida, chamadas = semana(2, [exata])
    assert saida == "issue #2542 atualizada (2 vencidos)" and any(c[:3] == ("issue", "edit", "2542") for c in chamadas)
    saida, chamadas = semana(0, [exata])
    assert saida == "issue #2542 fechada" and any(c[:3] == ("issue", "close", "2542") for c in chamadas)


# ── DEV-2026-212 (#4016): o ledger do origin/main vale para o DEV que o branch ainda não tem; o que falta nos dois
# ledgers segue reprovando ──


def _git_cc(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def branch_sem_o_ledger(tmp_path):
    """Um repositório cujo branch não tem o arquivo do ledger; `publicar(ref)` o põe só no `origin/main`."""
    raiz = tmp_path / "repo"
    (raiz / guard.LEDGER_DIR).mkdir(parents=True)
    (raiz / "README.md").write_text("x\n", encoding="utf-8")
    for args in (("init", "-q", "-b", "main"), ("config", "user.email", "t@t"), ("config", "user.name", "t"),
                 ("add", "-A"), ("commit", "-q", "-m", "branch")):
        _git_cc(raiz, *args)

    def publicar(ref: str) -> None:
        (raiz / guard.LEDGER_DIR / f"{ref}.json").write_text("{}", encoding="utf-8")
        _git_cc(raiz, "add", "-A")
        _git_cc(raiz, "commit", "-q", "-m", "a ficha entra no main")
        _git_cc(raiz, "update-ref", "refs/remotes/origin/main", "HEAD")
        _git_cc(raiz, "reset", "-q", "--hard", "HEAD~1")  # o branch segue sem o arquivo

    return raiz, publicar


def test_ledger_no_origin_main_le_o_arquivo_do_main_e_nao_o_da_arvore(branch_sem_o_ledger):
    raiz, publicar = branch_sem_o_ledger
    assert guard.ledger_no_origin_main(raiz, "DEV-2099-001") is False  # sem origin/main
    publicar("DEV-2099-001")
    assert not (raiz / guard.LEDGER_DIR / "DEV-2099-001.json").exists()
    assert guard.ledger_no_origin_main(raiz, "DEV-2099-001") is True
    assert guard.ledger_no_origin_main(raiz, "DEV-2099-002") is False


def test_dev_so_no_main_passa_e_o_que_falta_nos_dois_ledgers_reprova(branch_sem_o_ledger):
    from functools import partial

    raiz, publicar = branch_sem_o_ledger
    publicar("DEV-2099-001")
    no_main = partial(guard.ledger_no_origin_main, raiz)
    assert guard.check_pr_body("Compromisso: DEV-2099-001\n", [], existe_no_main=no_main) == []
    for corpo in ("Compromisso: DEV-2099-002\n", "Compromisso: DEV-2099-001, DEV-2099-002\n"):
        erros = guard.check_pr_body(corpo, [], existe_no_main=no_main)
        assert len(erros) == 1 and "DEV-2099-002" in erros[0] and "não existe no ledger" in erros[0], erros


def test_dev_no_ledger_da_arvore_passa_sem_consultar_o_main():
    def nunca(ref: str) -> bool:
        raise AssertionError(f"consultou o main por {ref}")

    entrada = guard.Entry(id="DEV-2099-003", tipo="solicitacao", origem="chat", compromisso="x", dono="Engenharia",
                          criado="2026-12-07", revisar_em="2026-12-14", gatilho="-", estado="ABERTO", prova="-")
    assert guard.check_pr_body("Compromisso: DEV-2099-003\n", [entrada], existe_no_main=nunca) == []
