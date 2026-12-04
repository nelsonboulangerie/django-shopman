from __future__ import annotations

import datetime as dt
import subprocess
from pathlib import Path

import pytest

from scripts import check_commitments as guard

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
    assert len(_t2("Compromisso: DEV-2026-165\n")) == 1  # a implantação deixou de ser isenta (I5)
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
def test_t2_lista_os_arquivos_contra_a_base(tmp_path: Path, present, shallow, fetch):
    calls: list[list[str]] = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        rc = 1 if cmd[1] == "cat-file" and not present else 0
        out = shallow if cmd[1] == "rev-parse" else "a.py\ndocs/b.md\n"
        return subprocess.CompletedProcess(cmd, rc, stdout=out, stderr="")

    assert guard.pr_files(tmp_path, "abc123", run=run) == ["a.py", "docs/b.md"]
    assert [cmd for cmd in calls if cmd[1] == "fetch"] == ([fetch] if fetch else [])
    assert calls[-1] == ["git", "diff", "--name-only", "--no-renames", "abc123", "HEAD"]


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


def test_t3_pr_added_le_numstat_e_binario_vira_none():
    def run(cmd, **kwargs):
        assert cmd == ["git", "diff", "--numstat", "--no-renames", "abc", "HEAD"]
        return subprocess.CompletedProcess(cmd, 0, stdout="12\t3\ta.py\n-\t-\tlogo.png\n", stderr="")

    assert guard.pr_added(Path("."), "abc", run=run) == {"a.py": 12, "logo.png": None}


def test_t2_a_ci_passa_a_base_do_pr():
    workflow = (Path(__file__).resolve().parents[2] / ".github/workflows/runtime-gate.yml").read_text()
    assert "PR_BASE_SHA: ${{ github.event.pull_request.base.sha }}" in workflow


# ── T5: o head é a base com a marca tirada (DEV-2026-165, I5) ───

ID = "DEV-2026-170"
XF = f'@pytest.mark.xfail(strict=True, reason="{ID}")'
PY = f'import pytest\n\n\n{XF}\ndef test_a():\n    """doc"""\n    assert 1\n'
PY_LIMPO = 'import pytest\n\n\ndef test_a():\n    """doc"""\n    assert 1\n'
TS = f'import {{ it }} from "vitest"\n\n  it.fails("{ID} cupom", () => {{\n    expect(1).toBe(1)\n  }})\n'
TS_LIMPO = TS.replace("it.fails(", "it(")
PW = "test('x', async () => {\n  test.fail();\n  await go()\n})\n"
PW_LIMPO = PW.replace("  test.fail();\n", "")
ERRO_T5 = "T5: o PR de execução só remove a marca de falha estrita do aceite tests/test_a.py"


def _saiu(base: str, head: str, path: str) -> bool:
    return guard.so_a_marca_saiu(base, head, ID, path)


def test_t5_so_tirar_a_marca_passa_nos_tres_formatos():
    assert _saiu(PY, PY_LIMPO, "t.py") and _saiu(TS, TS_LIMPO, "t.spec.ts") and _saiu(PW, PW_LIMPO, "t.spec.js")
    assert _saiu(PY.replace(XF, XF + "  # noqa: E501"), PY_LIMPO, "t.py")  # comentário no fim: o ast não vê
    assert _saiu(PY.replace(XF, XF.replace("(", "(\n    ").replace(")", ",\n)")), PY_LIMPO, "t.py")


def test_t5_qualquer_outra_mudanca_reprova():
    assert not _saiu(PY, PY_LIMPO.replace("assert 1", "assert 2"), "t.py")  # corpo
    assert not _saiu(PY, PY_LIMPO.replace('"""doc"""', '"""outra"""'), "t.py")  # docstring inclusa
    assert not _saiu(PY, PY, "t.py") and not _saiu(PY_LIMPO, PY_LIMPO, "t.py")  # sem marca para tirar
    assert not _saiu(PY, PY_LIMPO.replace("assert 1", "if False:\n        assert 1"), "t.py")
    assert not _saiu(TS, TS_LIMPO.replace("toBe(1)", "toBe(2)"), "t.spec.ts")
    assert not _saiu(TS, TS_LIMPO + "// extra\n", "t.spec.ts")
    assert not _saiu(PW, PW_LIMPO.replace("await", "// await"), "t.spec.ts")
    assert not _saiu(PY, "def test_a(:\n", "t.py")  # head que não compila


def test_t5_so_e_marca_o_que_o_desenho_diz():
    assert guard.aceite_marcado(PY, ID, "t.py") and guard.aceite_marcado(TS, ID, "t.ts")
    assert guard.aceite_marcado(PW, ID, "t.mjs")
    for fora in (
        XF.replace("strict=True, ", "False, strict=True, "),  # condição posicional
        XF.replace("strict=True", "strict=True, run=False"),
        XF.replace("strict=True", "strict=True, raises=ValueError"),
        XF.replace("strict=True", "strict=False"),
        XF.replace(ID, "DEV-2026-171"),
        XF.replace("strict=True, ", ""),
        XF + "\n@pytest.mark.skip",
        XF.replace("xfail", "skip"),
    ):
        assert not guard.aceite_marcado(f"import pytest\n{fora}\ndef test_a(): ...\n", ID, "t.py"), fora
    assert not guard.aceite_marcado(f"{XF}\ndef helper(): ...\n", ID, "t.py")  # só função test*
    assert not guard.aceite_marcado(f'def test_a():\n    """{XF}"""\n', ID, "t.py")  # docstring
    assert not guard.aceite_marcado(f"# {XF}\ndef test_a(): ...\n", ID, "t.py")
    assert guard.aceite_marcado(f"class T:\n    {XF}\n    def test_a(self): ...\n", ID, "t.py")
    for fora in (f'it("a") // TODO({ID}): it.fails(', f'// it.fails("{ID}"', 'it.fails("DEV-2026-171", f)',
                 f"/*\ntest.fail();x\n{ID}*/", "x; test.fail();", "test.fail(); // x", XF):
        assert not guard.aceite_marcado(fora + "\n", ID, "t.ts"), fora
    assert not guard.aceite_marcado(TS, ID, "t.txt")  # outra extensão nunca tem marca


def test_t5_falha_fechado_com_skip_pytestmark_e_comentario_de_bloco():
    base = f"import pytest\n{XF}\ndef test_a(): ...\n"
    assert guard.aceite_marcado(base, ID, "t.py")
    for extra in (
        "from pytest import mark\n@mark.skipif(True, reason='x')\n",  # alias de import
        "pytestmark = pytest.mark.skip\n",
        "@pytest.mark.skip\nclass TestB:\n    ...\n",  # decorador de classe
        "def test_b():\n    pytest.skip('x')\n",
        "x = pytest.importorskip('y')\n",
        "from pytest import skip\ndef test_b():\n    skip()\n",
        "from pytest import skip as s\ndef test_b():\n    s('x')\n",  # alias: a porta é o import
        "import pytest as p\n",
        "from pytest import importorskip as i\n",
        "import importlib\n",
        "x = __import__('pytest')\n",
        "@pytest.mark.xfail(reason='y')\ndef test_c(): ...\n",
    ):
        assert not guard.aceite_marcado(extra + base, ID, "t.py"), extra
    assert not guard.aceite_marcado(base.replace("\n@", f"\n{XF}\n@", 1), ID, "t.py")  # dois marca na função
    assert not _saiu(extra + base, extra + "import pytest\ndef test_a(): ...\n", "t.py")
    for bloco in (f"/*\ntest.fail();\n*/\n{TS}", f"{TS}/* x */\n", f"{TS.replace('(', '(/**/', 1)}"):
        assert not guard.aceite_marcado(bloco, ID, "t.ts"), bloco


def _t5(papel="execucao", tipo="frente", base=PY, head=PY_LIMPO, pode=None, textos=True) -> list[str]:
    frente = guard.Frente(
        ID, tipo, "ABERTA",
        ({"n": 2, "papel": papel, "modelo": "sonnet", "pode_tocar": pode or ["a/**", "tests/**"]},),
        ("tests/test_a.py",),
    )
    return guard.check_pr_body(
        f"Compromisso: {ID}\nTarefa: 2\n", [_entry(_row(id=ID))], created=T2_DAY,
        files=["a/x.py", "tests/test_a.py"], frentes=[frente],
        textos={"tests/test_a.py": (base, head)} if textos else None,
    )


def test_t5_execucao_so_remove_a_marca_e_reparo_com_aceite_no_pode_tocar_altera():
    assert _t5() == []
    alterado = PY_LIMPO.replace("assert 1", "assert 2")
    assert _t5(head=alterado) == [ERRO_T5]
    assert _t5(tipo="reparo", head=alterado) == []
    assert ERRO_T5 in _t5(tipo="reparo", head=alterado, pode=["a/**"])  # aceite fora do pode_tocar
    assert _t5(papel="aceite", head=alterado) == [] and _t5(head=alterado, textos=False) == []
    assert _t5(base=None, head=PY_LIMPO) == [ERRO_T5] and _t5(head=None) == [ERRO_T5]  # não é texto


def test_t5_textos_vem_da_base_e_do_head_e_binario_nao_e_texto(tmp_path: Path):
    def git(*args):
        return subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True, text=True).stdout

    git("init", "-q")
    git("config", "user.email", "t@t")
    git("config", "user.name", "t")
    (tmp_path / "t.py").write_text(PY)
    (tmp_path / "b.ts").write_bytes(b"\xff\xfe\0 it.fails(\n")
    git("add", "-A")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD").strip()
    (tmp_path / "t.py").write_text(PY_LIMPO)
    git("commit", "-qam", "tira a marca")
    assert guard.pr_textos(tmp_path, base, ["t.py", "b.ts", "novo.py"]) == {
        "t.py": (PY, PY_LIMPO), "b.ts": (None, None), "novo.py": (None, None)}


def _frente_aceite(tmp_path: Path, texto: str | None, nome: str = "t.py") -> guard.Frente:
    if texto is not None:
        (tmp_path / nome).write_text(texto)
    return guard.Frente(ID, "frente", "ABERTA", (), (nome,))


def test_t5_abertura_exige_marca_no_main_e_le_da_base_do_pr(tmp_path: Path):
    erro = [f"T5: frente {ID} abre sem aceite marcado como falha estrita no main"]
    assert guard.check_abertura([_frente_aceite(tmp_path, None)], tmp_path) == erro  # não existe
    assert guard.check_abertura([_frente_aceite(tmp_path, PY_LIMPO)], tmp_path) == erro
    assert guard.check_abertura([guard.Frente(ID, "frente", "ABERTA")], tmp_path) == erro  # sem aceite
    assert guard.check_abertura([_frente_aceite(tmp_path, PY)], tmp_path) == []
    assert guard.check_abertura([_frente_aceite(tmp_path, TS, "t.spec.ts")], tmp_path) == []
    assert guard.check_abertura([_frente_aceite(tmp_path, "/*\ntest.fail();\n*/\n" + TS, "t.spec.ts")], tmp_path) == [
        "T5: aceite t.spec.ts tem comentário de bloco; use //"]

    (tmp_path / "u.py").write_bytes(b"\xff\xfe" + PY.encode())  # não é UTF-8: erro com mensagem, sem traceback
    nao_utf8 = guard.Frente(ID, "frente", "ABERTA", (), ("u.py",))
    assert guard.check_abertura([nao_utf8], tmp_path) == ["T5: aceite u.py não é UTF-8"]

    def run(cmd, **kwargs):
        assert cmd == ["git", "show", "base1:t.py"]
        return subprocess.CompletedProcess(cmd, 128, stdout="", stderr="")  # não existe na base

    assert guard.check_abertura([_frente_aceite(tmp_path, PY)], tmp_path, "base1", run=run) == erro


def test_t5_so_a_frente_que_passa_a_aberta_e_conferida():
    def run(estado_antes):
        def _run(cmd, **kwargs):
            assert cmd[:2] == ["git", "show"]
            if estado_antes is None:
                return subprocess.CompletedProcess(cmd, 128, stdout="", stderr="")
            texto = f'---\n{{"estado": "{estado_antes}"}}\n---\n'
            return subprocess.CompletedProcess(cmd, 0, stdout=texto, stderr="")
        return _run

    arquivo = [f"docs/frentes/{ID}.md"]
    frente = guard.Frente(ID, "frente", "ABERTA", (), ("t.py",))
    for antes, abre in ((None, True), ("PRONTA", True), ("ABERTA", False)):
        assert bool(guard.frentes_que_abrem(Path("."), "base", arquivo, [frente], run=run(antes))) is abre
    assert guard.frentes_que_abrem(Path("."), "base", ["x.py"], [frente], run=run(None)) == []
    for fora in (guard.Frente(ID, "reparo", "ABERTA"), guard.Frente(ID, "remocao", "ABERTA"),
                 guard.Frente(ID, "frente", "PRONTA")):
        assert guard.frentes_que_abrem(Path("."), "base", arquivo, [fora], run=run(None)) == []
