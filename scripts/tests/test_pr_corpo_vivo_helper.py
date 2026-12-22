"""DEV-2026-1545: o helper `scripts/pr_corpo_vivo.py` (o aceite das travas mora em test_pr_corpo_vivo.py)."""

from __future__ import annotations

import json
import os
import stat
import subprocess

import pytest

from scripts import pr_corpo_vivo

VELHO = "Compromisso: nenhum\n"
NOVO = "Compromisso: nenhum\n\n## Ficou de fora\nnada\n"


@pytest.fixture
def ci(tmp_path, monkeypatch):
    evento = tmp_path / "evento.json"
    evento.write_text(json.dumps({"pull_request": {"number": 77, "body": VELHO}}), encoding="utf-8")
    pasta = tmp_path / "bin"
    pasta.mkdir()
    gh = pasta / "gh"
    resposta = tmp_path / "resposta.json"
    resposta.write_text(json.dumps({"body": NOVO, "title": "t", "author": {"login": "pablo"}, "number": 77}))
    gh.write_text(f'#!/bin/sh\n[ -f "{tmp_path}/falha" ] && {{ echo "HTTP 502" >&2; exit 1; }}\ncat "{resposta}"\n')
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{pasta}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(evento))

    class Ci:
        def falha(self) -> None:
            (tmp_path / "falha").write_text("1")
    return Ci()


def test_helper_usa_o_corpo_da_api_e_nao_o_do_evento(ci):
    pr = pr_corpo_vivo.pr_da_ci()
    assert pr["body"] == NOVO and pr["number"] == 77 and pr["author"] == "pablo"


def test_helper_com_a_api_falhando_reprova_dizendo(ci):
    ci.falha()
    with pytest.raises(pr_corpo_vivo.CorpoVivoErro, match=r"não li o corpo do PR #77 pela API: HTTP 502"):
        pr_corpo_vivo.pr_da_ci()


def test_helper_no_merge_group_nao_tem_pr(ci, monkeypatch):
    monkeypatch.setenv("GITHUB_EVENT_NAME", "merge_group")
    assert pr_corpo_vivo.pr_da_ci() is None


def test_helper_resposta_ilegivel_reprova(monkeypatch):
    feito = subprocess.CompletedProcess([], 0, stdout="<html>", stderr="")
    with pytest.raises(pr_corpo_vivo.CorpoVivoErro, match="ilegível"):
        pr_corpo_vivo.ler_pr(77, run=lambda *a, **k: feito)
