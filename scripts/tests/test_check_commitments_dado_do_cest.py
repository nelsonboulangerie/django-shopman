"""Aceite do DEV-2026-1633: o PR que só troca o dado do CEST, ou só a data da conferência dele, não cita frente;
qualquer outra coisa nele, cita.

O gate inteiro (`main`), com git de verdade num repositório de teste.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from scripts import check_commitments as guard
from scripts import revisor
from scripts.tests.test_check_commitments import _repo, _row

DATA = "packages/fiscalman/shopman/fiscalman/data/"
CEST, SOURCES, NCM = DATA + "cest.tsv", DATA + "sources.json", DATA + "ncm.tsv"
ACEITE = "packages/fiscalman/shopman/fiscalman/tests/test_official_data.py"
LEITOR = "packages/fiscalman/shopman/fiscalman/official_sources.py"
VIZINHO = "packages/outro/data/cest.tsv"
CORPO = "Compromisso: DEV-2026-001\n\nOrigem do defeito: externo\n"
SEM_FRENTE = "T2: PR de código sem 'Compromisso:' de uma frente ABERTA"
FONTES = {"cest": {"act": "Convênio 107/26", "read_on": "2026-12-24", "checked_on": "2027-01-25", "sha256": "aa", "rows": 1},
          "ncm": {"act": "Resolução 926/26", "read_on": "2026-12-24", "sha256": "bb", "rows": 1}}
NOVA = {"act": "Convênio 1/27", "read_on": "2027-02-10", "checked_on": "2027-02-10", "sha256": "cc", "rows": 2}


@pytest.fixture
def gate(tmp_path, monkeypatch, capsys):
    """Roda o gate sobre um PR que aplica `gesto` ao repositório; devolve (código de saída, o que ele disse)."""
    monkeypatch.delenv("GITHUB_REF", raising=False)
    raiz = _repo(tmp_path / "repo", [_row()])

    def git(*args):
        return subprocess.run(["git", *args], cwd=raiz, check=True, capture_output=True, text=True).stdout.strip()

    for caminho in (CEST, SOURCES, NCM, ACEITE, LEITOR, VIZINHO):
        (raiz / caminho).parent.mkdir(parents=True, exist_ok=True)
        (raiz / caminho).write_text("antes\n")
    (raiz / SOURCES).write_text(json.dumps(FONTES))
    for args in ("init -q -b main", "config user.email t@t", "config user.name t", "add -A", "commit -qm base"):
        git(*args.split())
    base = git("rev-parse", "HEAD")
    git("checkout", "-q", "-b", "pr")

    def rodar(gesto, corpo=CORPO):
        gesto(raiz)
        git("add", "-A")
        git("commit", "-qm", "pr", "--allow-empty")
        (tmp_path / "corpo.md").write_text(corpo)
        saida = guard.main(["--root", str(raiz), "--today", "2026-11-12", "--pr-body", str(tmp_path / "corpo.md"),
                            "--pr-base", base, "--pr-created", "2026-12-24", "--known-issues", "2300"])
        dito = capsys.readouterr()
        return saida, dito.out + dito.err

    return rodar


def _muda(*caminhos):
    def gesto(raiz):
        for caminho in caminhos:
            (raiz / caminho).write_text("depois\n")
    return gesto


def _fontes(cest=None, ncm=None, **outras):
    """O `sources.json` com as mudanças pedidas em cada entrada; `None` como valor tira a chave."""
    def muda(entrada, troca):
        return {k: v for k, v in (entrada | (troca or {})).items() if v is not None}

    novas = {"cest": muda(FONTES["cest"], cest), "ncm": muda(FONTES["ncm"], ncm), **outras}
    return lambda raiz: (raiz / SOURCES).write_text(json.dumps(novas, indent=2))  # o texto muda sempre


def _e(*gestos):
    def gesto(raiz):
        for um in gestos:
            um(raiz)
    return gesto


def _vira_link(raiz):
    (raiz / CEST).unlink()
    (raiz / CEST).symlink_to("ncm.tsv")


PAR = _e(_muda(CEST), _fontes(cest=NOVA))
DATA_NOVA = {"checked_on": "2027-02-25"}


@pytest.mark.parametrize("gesto", [
    pytest.param(PAR, id="o_par_completo"),
    pytest.param(_fontes(cest=DATA_NOVA), id="so_a_data_mais_nova"),
])
def test_o_pr_que_so_traz_o_dado_do_cest_passa_sem_frente(gate, gesto):
    saida, dito = gate(gesto)
    assert saida == 0, dito


@pytest.mark.parametrize("gesto", [
    pytest.param(_e(PAR, _muda(ACEITE)), id="mais_o_proprio_teste"),
    pytest.param(_e(PAR, _muda(LEITOR)), id="mais_um_py"),
    pytest.param(_e(PAR, _muda(NCM)), id="mais_a_tabela_da_ncm"),
    pytest.param(_e(_fontes(cest=NOVA), _muda(VIZINHO)), id="caminho_parecido"),
    pytest.param(_muda(CEST), id="so_o_cest"),
    pytest.param(_e(PAR, lambda raiz: (raiz / CEST).unlink()), id="cest_apagado"),
    pytest.param(_e(PAR, lambda raiz: (raiz / CEST).rename(raiz / DATA / "cest2.tsv")), id="cest_renomeado"),
    pytest.param(_e(PAR, _vira_link), id="cest_vira_link"),
    pytest.param(_e(PAR, lambda raiz: (raiz / CEST).chmod(0o755)), id="permissao_mudada"),
    pytest.param(_fontes(cest={"checked_on": "2027-01-24"}), id="data_mais_velha"),
    pytest.param(_fontes(), id="a_mesma_data"),
    pytest.param(_fontes(cest={"checked_on": "ontem"}), id="data_que_nao_se_le"),
    pytest.param(_fontes(cest={"checked_on": None}), id="data_apagada"),
    pytest.param(_fontes(cest=DATA_NOVA | {"sha256": "cc"}), id="sha256_sem_a_tabela"),
    pytest.param(_fontes(cest=DATA_NOVA | {"act": "outro"}), id="ato_sem_a_tabela"),
    pytest.param(_fontes(cest=DATA_NOVA | {"rows": True}), id="true_nao_e_1"),
    pytest.param(_fontes(ncm={"act": "outro"}), id="ncm_sozinha"),
    pytest.param(_fontes(cest=DATA_NOVA, ncm={"checked_on": "2027-02-25"}), id="ncm_com_a_data"),
    pytest.param(_e(PAR, _fontes(cest=NOVA, ncm={"sha256": "dd"})), id="ncm_com_o_par"),
    pytest.param(_e(PAR, _fontes(cest=NOVA, outra={})), id="tabela_nova_no_par"),
    pytest.param(_e(PAR, _fontes(cest=NOVA | {"nota": "x"})), id="chave_nova_no_par"),
    pytest.param(_e(PAR, _fontes(cest=NOVA | {"act": None})), id="chave_tirada_no_par"),
    pytest.param(_e(PAR, _fontes(cest=NOVA | {"checked_on": "2027-01-24"})), id="par_com_a_data_voltando"),
    pytest.param(_muda(SOURCES), id="json_ilegivel"),
    pytest.param(_muda(CEST, SOURCES), id="json_ilegivel_no_par"),
    pytest.param(_e(_muda(CEST), lambda raiz: (raiz / SOURCES).write_text("[]")), id="json_que_nao_e_fontes"),
])
def test_qualquer_outro_gesto_volta_a_pedir_frente(gate, gesto):
    saida, dito = gate(gesto)
    assert saida == 1 and SEM_FRENTE in dito, dito


def test_o_pr_vazio_nao_e_pr_de_dado(gate, tmp_path):
    gate(lambda raiz: None)
    assert hasattr(guard, "so_dado_do_cest"), "o gate não conhece o PR de dado"
    assert not guard.so_dado_do_cest(tmp_path / "repo", "main")


def test_o_compromisso_pode_ser_uma_issue(gate):
    saida, dito = gate(PAR, CORPO.replace("DEV-2026-001", "#2300"))
    assert saida == 0, dito


def test_o_revisor_tem_o_que_ler_no_lugar_da_ficha(tmp_path):
    """Sem frente, `revisor.py rodar` pede `--spec`: o arquivo existe, traz a Constituição e o PR não é de aceite."""
    spec = Path(__file__).resolve().parents[2] / "docs/reference/revisao-do-dado-do-cest.md"
    assert spec.is_file(), "o revisor não tem o que ler no PR de dado"
    assert "K2" in revisor.lei_da_spec(spec.read_text(encoding="utf-8"), CORPO, tmp_path)
    assert revisor.pendentes_do_pr(tmp_path, CORPO) is None


@pytest.mark.parametrize("data, passa", [("2026-12-25", True), ("2026-12-24", False)])
def test_a_primeira_conferencia_se_compara_com_o_dia_da_leitura(data, passa):
    """O pacote nasce sem `checked_on`: a chave só pode nascer depois da leitura."""
    assert hasattr(guard, "_so_a_entrada_do_cest"), "o gate não conhece o PR de dado"
    cest = {"act": "x", "read_on": "2026-12-24"}
    depois = {"cest": cest | {"checked_on": data}, "ncm": {}}
    assert guard._so_a_entrada_do_cest({"cest": cest, "ncm": {}}, depois, com_tabela=False) is passa


@pytest.mark.parametrize("corpo, falta", [
    ("Origem do defeito: externo\n", "PR sem a linha 'Compromisso:"),
    (CORPO.replace("DEV-2026-001", "nenhum"), SEM_FRENTE),
    (CORPO.replace("DEV-2026-001", "a tabela do CEST"), "PR sem a linha 'Compromisso:"),
    (CORPO.replace("DEV-2026-001", "#2301"), "issue #2301"),
    (CORPO.replace("001", "999"), "DEV-2026-999"),
])
def test_o_compromisso_continua_obrigatorio(gate, corpo, falta):
    saida, dito = gate(PAR, corpo)
    assert saida == 1 and falta in dito, dito
