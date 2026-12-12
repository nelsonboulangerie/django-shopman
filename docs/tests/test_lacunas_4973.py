"""Aceite das lacunas da auditoria #4973 na ficha fechada DEV-2026-304.

A auditoria do PR #4971 publicou seis lacunas em duas fichas fechadas:

1. e 2. a ficha DEV-2026-1059, que o PR #4971 propunha, não listava a própria ficha nem o
   compromisso no `pode_tocar` e provava o vermelho-verde com `git show ... || true`. O PR #4971
   foi fechado sem merge, superseded pelo #4963; a ficha e o compromisso nunca entraram no main,
   então a lacuna não tem contrato vivo para consertar. O snapshot de `777797ec1` fica no fixture
   `docs/tests/fixtures/ficha_1059_777797ec1.json`, e este aceite prova a ausência no main.
3. a prova histórica da ficha DEV-2026-304 conferia só os totais (19 violações e 8 exceções), então
   uma baseline com as 19 violações todas no catálogo passava, embora a afirmação distribua 7 no
   catálogo, 11 em operações e 1 no livro de receitas, a partir do commit `2443f09fd`.
4. a prova do geocoding reverso contava texto-fonte, sem executar os quatro caminhos.
5. a prova da tradução do `CatalogError` procurava duas linhas, sem executar os quatro códigos.
6. a prova do `handler500` e do `server_error` procurava o handler e a condição, sem executar o JSON.

A auditoria do PR #5045 (#5048) mostrou que a prova histórica e o snapshot de 1059 eram
autocertificados. O conserto é na camada da prova: as quatro provas da ficha fechada executam os
testes que já cobrem os caminhos no main; a prova histórica lê `git show 2443f09fd:` e o snapshot
de 1059 lê `git show 777797ec1:` quando a cópia tem `.git` e `gh`. Sem os dois, o desvio é explícito
em `SHOPMAN_PROVA_OFFLINE` (a convenção do `revisor.py provar`), e a prova falha em vez de pular em
silêncio. A ficha continua FECHADA e não ganha decisão nova (#4991).
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1118.md"
FICHA_AUDITADA = RAIZ / "docs/frentes/DEV-2026-304.md"
COMPROMISSO = RAIZ / "docs/coordination/commitments/DEV-2026-1118.json"
FIXTURE_HISTORICA = RAIZ / "docs/reports/DEV-2026-304-baseline-historica.json"
FIXTURE_1059 = RAIZ / "docs/tests/fixtures/ficha_1059_777797ec1.json"
ACEITE = "docs/tests/test_lacunas_4973.py"
# O digest vive no teste, não só no fixture: recalcular o hash no arquivo adulterado não engana a trava.
SHA256_BASELINE = "50fed3365c39cb3a8e8f61251e248b1508a2ed566d5de5162708288f9e765997"
SHA256_SNAPSHOT_1059 = "545fd325acc5618e2db38788096c1523120b7f91c35bd6d13130a4d18b74a412"
EXTRA = "shopman/backstage/tests/test_o1_recusa_extra.py"
HONESTA = "shopman/backstage/tests/test_o1_recusa_honesta.py"
GEOCODING = (
    f"{EXTRA}::test_geocoding_sem_resultado_fala_portugues_com_saida",
    f"{EXTRA}::test_geocoding_sem_chave_fala_portugues_com_saida",
    f"{EXTRA}::test_geocoding_falha_de_transporte_fala_portugues_com_saida",
    f"{HONESTA}::test_geocoding_translada_status_cru_do_google",
)
SERVER_ERROR = (
    f"{EXTRA}::test_handler500_aponta_para_o_server_error_json",
    f"{EXTRA}::test_server_error_fala_json_em_api_e_segue_o_django_fora",
)


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(caminho: Path) -> dict:
    linhas = _texto(caminho).splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1 : fim]))


def _canonico(dado: dict) -> bytes:
    return json.dumps(dado, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def _sha256(dado: dict) -> str:
    return hashlib.sha256(_canonico(dado)).hexdigest()


def _prova(termo: str, ficha: Path = FICHA_AUDITADA) -> dict:
    provas = _cabecalho(ficha)["provas"]
    achadas = [p for p in provas if termo in p["afirma"]]
    assert len(achadas) == 1, [(p["afirma"], p["comando"]) for p in achadas]
    return achadas[0]


def _tem_commit(sha: str) -> bool:
    if not (RAIZ / ".git").exists():
        return False
    return subprocess.run(
        ["git", "cat-file", "-e", f"{sha}^{{commit}}"], cwd=RAIZ, capture_output=True
    ).returncode == 0


def _sem_git_nem_gh(tmp_path: Path, nomes: tuple[str, ...]) -> dict:
    for nome in nomes:
        exe = tmp_path / nome
        exe.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        exe.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k != "SHOPMAN_PROVA_OFFLINE"}
    env["PATH"] = f"{tmp_path}:{env['PATH']}"
    return env


def test_a_prova_do_geocoding_executa_os_quatro_caminhos():
    comando = _prova("geocoding reverso")["comando"]

    assert "pytest" in comando
    for caminho in GEOCODING:
        assert caminho in comando, caminho

    extra = _texto(RAIZ / EXTRA)
    honesta = _texto(RAIZ / HONESTA)
    for nome in (
        "test_geocoding_sem_resultado_fala_portugues_com_saida",
        "test_geocoding_sem_chave_fala_portugues_com_saida",
        "test_geocoding_falha_de_transporte_fala_portugues_com_saida",
    ):
        assert f"def {nome}(" in extra, nome
    assert "def test_geocoding_translada_status_cru_do_google(" in honesta


def test_a_prova_do_catalog_error_executa_a_traducao_por_codigo():
    comando = _prova("orquestrador traduz o CatalogError")["comando"]
    nome = "test_catalog_error_do_core_e_traduzido_por_codigo"

    assert "pytest" in comando
    assert f"{EXTRA}::{nome}" in comando
    assert f"def {nome}(" in _texto(RAIZ / EXTRA)


def test_a_prova_do_server_error_executa_o_handler_e_o_dialeto():
    comando = _prova("path de exceção não mapeada")["comando"]

    assert "pytest" in comando
    for caminho in SERVER_ERROR:
        assert caminho in comando, caminho

    extra = _texto(RAIZ / EXTRA)
    for nome in (
        "test_handler500_aponta_para_o_server_error_json",
        "test_server_error_fala_json_em_api_e_segue_o_django_fora",
    ):
        assert f"def {nome}(" in extra, nome


def test_a_prova_historica_confere_a_distribuicao_das_19_violacoes():
    comando = _prova("medição histórica")["comando"]

    assert comando.count("git show 2443f09fd:scripts/constitution-baseline.json") >= 2
    assert "SHOPMAN_PROVA_OFFLINE" in comando
    assert "_sha256" in comando
    assert comando.count("startswith(") >= 3

    fixture = json.loads(_texto(FIXTURE_HISTORICA))
    assert fixture["_origem"] == "git show 2443f09fd:scripts/constitution-baseline.json"
    assert fixture["_sha256"] == SHA256_BASELINE
    assert _sha256({k: v for k, v in fixture.items() if k != "_sha256"}) == SHA256_BASELINE
    base = fixture["refusal_has_detail"]
    violacoes = [k for k, e in base.items() if e["classe"] == "violacao"]
    assert len(violacoes) == 19
    assert sum(k.startswith("shopman/backstage/api/catalog.py") for k in violacoes) == 7
    assert sum(k.startswith("shopman/backstage/api/operations.py") for k in violacoes) == 11
    assert sum(k.startswith("shopman/backstage/api/recipe_book.py") for k in violacoes) == 1
    assert sum(1 for e in base.values() if e["classe"] == "excecao") == 8


def test_as_lacunas_da_ficha_1059_nao_viraram_contrato_no_main():
    assert not (RAIZ / "docs/frentes/DEV-2026-1059.md").exists()
    assert not (RAIZ / "docs/coordination/commitments/DEV-2026-1059.json").exists()

    snapshot = json.loads(_texto(FIXTURE_1059))
    assert snapshot["commit"] == "777797ec1"
    assert snapshot["pr"] == "4971"
    assert snapshot["estado_do_pr"] == "fechado sem merge"
    assert snapshot["extraido_por"] == "git show 777797ec1:docs/frentes/DEV-2026-1059.md"
    assert snapshot["sha256"] == SHA256_SNAPSHOT_1059
    assert _sha256({k: v for k, v in snapshot.items() if k != "sha256"}) == SHA256_SNAPSHOT_1059

    prova = next(p for p in _cabecalho(FICHA)["provas"] if "nunca entrou no main" in p["afirma"])["comando"]
    assert "git log origin/main" in prova
    assert "git show 777797ec1:docs/frentes/DEV-2026-1059.md" in prova
    assert "gh pr view 4971" in prova
    assert "SHOPMAN_PROVA_OFFLINE" in prova
    assert "if git rev-parse" not in prova and "if command -v gh" not in prova
    assert "docs/frentes/DEV-2026-1059.md" not in snapshot["pode_tocar"]
    assert "docs/coordination/commitments/DEV-2026-1059.json" not in snapshot["pode_tocar"]
    assert "|| true" in snapshot["prova_1"]
    assert "git show" in snapshot["prova_1"]


def test_a_ficha_auditada_continua_fechada_e_as_quatro_provas_executam():
    ficha = _cabecalho(FICHA_AUDITADA)

    assert ficha["id"] == "DEV-2026-304"
    assert ficha["estado"] == "FECHADA"
    assert len(ficha["provas"]) == 11
    assert "pytest" in _prova("geocoding reverso")["comando"]
    assert "pytest" in _prova("orquestrador traduz o CatalogError")["comando"]
    assert "pytest" in _prova("path de exceção não mapeada")["comando"]
    assert "pytest" in _prova("medição histórica")["comando"]


def test_a_ficha_e_o_compromisso_do_reparo_entram_fechados_e_feitos():
    ficha = _cabecalho(FICHA)

    assert ficha["id"] == "DEV-2026-1118"
    assert ficha["tipo"] == "reparo"
    assert ficha["estado"] == "FECHADA"
    assert ficha["trilho"] == "rapido"
    assert ficha["aceite"] == [ACEITE]
    assert len(ficha["tarefas"]) == 1
    assert ficha["tarefas"][0]["papel"] == "execucao"
    assert ACEITE in ficha["tarefas"][0]["pode_tocar"]

    compromisso = json.loads(_texto(COMPROMISSO))
    assert compromisso["id"] == "DEV-2026-1118"
    assert compromisso["estado"] == "FEITO"
    assert compromisso["prova"].startswith("PR #")
    assert ACEITE in compromisso["prova"]


def test_a_prova_da_1059_falha_sem_git_e_gh(tmp_path):
    comando = _prova("nunca entrou no main", FICHA)["comando"]
    assert "SHOPMAN_PROVA_OFFLINE" in comando
    feito = subprocess.run(
        ["bash", "-c", comando], cwd=RAIZ, env=_sem_git_nem_gh(tmp_path, ("git", "gh")),
        capture_output=True, text=True,
    )
    assert feito.returncode != 0, "a prova ficou verde sem git e sem gh"


def test_a_prova_historica_falha_sem_git(tmp_path):
    comando = _prova("medição histórica")["comando"]
    feito = subprocess.run(
        ["bash", "-c", comando], cwd=RAIZ, env=_sem_git_nem_gh(tmp_path, ("git",)),
        capture_output=True, text=True,
    )
    assert feito.returncode != 0, "a prova ficou verde sem git"


def test_a_prova_historica_le_o_commit_2443f09fd():
    if not _tem_commit("2443f09fd"):
        pytest.skip("a cópia não tem o commit 2443f09fd; a prova roda o ramo SHOPMAN_PROVA_OFFLINE")
    fonte = subprocess.run(
        ["git", "show", "2443f09fd:scripts/constitution-baseline.json"],
        cwd=RAIZ, capture_output=True, text=True, check=True,
    ).stdout
    blob = json.loads(fonte)
    fixture = json.loads(_texto(FIXTURE_HISTORICA))
    assert fixture["refusal_has_detail"] == blob["refusal_has_detail"]
    assert _sha256({"_origem": fixture["_origem"], "refusal_has_detail": blob["refusal_has_detail"]}) == fixture["_sha256"]


def test_o_snapshot_1059_vem_do_commit_777797ec1():
    if not _tem_commit("777797ec1"):
        pytest.skip("a cópia não tem o commit 777797ec1; a prova roda o ramo SHOPMAN_PROVA_OFFLINE")
    texto = subprocess.run(
        ["git", "show", "777797ec1:docs/frentes/DEV-2026-1059.md"],
        cwd=RAIZ, capture_output=True, text=True, check=True,
    ).stdout
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    ficha = json.loads("\n".join(linhas[inicio + 1 : fim]))
    snap = json.loads(_texto(FIXTURE_1059))
    assert ficha["tarefas"][0]["pode_tocar"] == snap["pode_tocar"]
    assert next(p["comando"] for p in ficha["provas"] if "|| true" in p["comando"]) == snap["prova_1"]
