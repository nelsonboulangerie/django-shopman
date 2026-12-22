"""DEV-2026-1545 (L197, #5120): toda trava que lê o corpo do PR lê o corpo ATUAL pela API, não o payload do evento.

O "Re-run" de um job reaproveita o payload antigo: o corpo corrigido seguia reprovado e o PR caía da fila. Aqui
o evento traz o corpo VELHO e um `gh` falso no PATH devolve o NOVO; sem conseguir ler, a trava reprova dizendo.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

from scripts import check_camada, check_ficou_de_fora

RAIZ = Path(__file__).resolve().parents[2]
VELHO = "Compromisso: nenhum\n"  # sem `## Ficou de fora` nem `## Camada`
NOVO = ("Compromisso: nenhum\n\n## Camada\nCamada: scripts da esteira\nA base já resolve: o gh pr view da CI\nPor que não é remendo: um helper só para as travas\n\n"
        "## Ficou de fora\nnada\n")
PR = {"number": 77, "body": VELHO, "created_at": "2026-12-20T10:00:00Z", "draft": False, "user": {"login": "pablo"}}


def _gh_respondeu(body: str) -> str:
    return json.dumps({"body": body, "title": "t", "author": {"login": "pablo"}, "createdAt": "2026-12-20T10:00:00Z",
                       "isDraft": False, "number": 77})


@pytest.fixture
def ci(tmp_path, monkeypatch):
    """Evento `pull_request` com o corpo VELHO e `gh` falso: `pr view` devolve o NOVO; `api` lista um arquivo de código."""
    evento = tmp_path / "evento.json"
    evento.write_text(json.dumps({"pull_request": PR}), encoding="utf-8")
    pasta = tmp_path / "bin"
    pasta.mkdir()
    resposta = tmp_path / "resposta.json"
    resposta.write_text(_gh_respondeu(NOVO), encoding="utf-8")
    gh = pasta / "gh"
    gh.write_text(f'#!/bin/sh\n[ -f "{tmp_path}/falha" ] && {{ echo "HTTP 502" >&2; exit 1; }}\n'
                  f'case "$1" in pr) cat "{resposta}";; api) echo scripts/x.py;; *) exit 3;; esac\n')
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{pasta}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(evento))
    monkeypatch.setenv("GITHUB_REPOSITORY", "dono/repo")

    class Ci:
        def falha(self) -> None:
            (tmp_path / "falha").write_text("1")
    return Ci()


def _roda(trava, args: list[str]) -> int:
    """Roda a trava; traceback do `gh` não é reprovação: a trava tem de dizer o que aconteceu."""
    try:
        return trava.main(args)
    except subprocess.CalledProcessError as exc:
        raise AssertionError(f"a trava soltou traceback em vez de reprovar dizendo 'pela API': {exc}") from exc


@pytest.mark.parametrize("trava", [check_ficou_de_fora, check_camada])
def test_trava_no_rerun_decide_pelo_corpo_novo(trava, ci, capsys):
    assert trava.main([]) == 0, "a trava leu o corpo velho do payload do evento"


@pytest.mark.parametrize("trava", [check_ficou_de_fora, check_camada])
def test_trava_sem_a_api_reprova_e_diz_por_que(trava, ci, capsys):
    ci.falha()
    assert _roda(trava, []) == 1
    saida = capsys.readouterr()
    assert "pela API" in saida.out + saida.err, "a trava reprovou sem dizer que não leu o corpo"


@pytest.mark.parametrize("trava", [check_ficou_de_fora, check_camada])
def test_trava_no_merge_group_segue_sem_pr(trava, ci, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_EVENT_NAME", "merge_group")
    assert trava.main([]) == 0
    assert "merge_group" in capsys.readouterr().out


@pytest.mark.parametrize("trava", [check_ficou_de_fora, check_camada])
def test_trava_por_numero_sem_a_api_reprova_sem_traceback(trava, ci, capsys):
    ci.falha()
    assert _roda(trava, ["--pr", "77"]) == 1
    saida = capsys.readouterr()
    assert "não li o corpo do PR #77 pela API" in saida.out + saida.err


@pytest.mark.parametrize("trava", [check_ficou_de_fora, check_camada])
def test_trava_por_numero_le_o_corpo_da_api(trava, ci):
    assert trava.main(["--pr", "77"]) == 0
