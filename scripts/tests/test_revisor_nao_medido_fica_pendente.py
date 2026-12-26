"""Defeito importante que a máquina não mediu não reprova e também não aprova: o status `revisor` fica pendente.

No #5950 (25/12/2026) o revisor aprovou com dois defeitos importantes sem medida, e os dois eram de verdade. A saída do
pendente é uma medição (`revisor.py medir`), nunca a palavra de quem escreveu o PR. O `rodar` e o `medir` rodam de
verdade; falsos, só o `gh`, o modelo e o `sandbox-exec`. "Ambiente quebrado" é uma ferramenta fora do PATH.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

import revisor  # noqa: E402
from test_revisor_nao_medido_publica import NAO_MEDIVEL, _args, _status, pr  # noqa: E402, F401  (`pr` é fixture)

FERRAMENTA = "ferramenta-l254"
ACHADO = {**NAO_MEDIVEL, "teste": f"{FERRAMENTA} scripts/revisor.json"}


@pytest.fixture
def pendente(pr, monkeypatch, tmp_path):  # noqa: F811
    """O PR com o veredito publicado sem a ferramenta do teste, e um `gh` que guarda comentários e statuses."""
    arvore, chamadas, statuses, spec = pr
    anterior, ambiente = revisor.gh, revisor.ambiente_da_medicao
    pasta = tmp_path / "ferramentas"
    pasta.mkdir()

    def gh(*a):
        a = [str(x) for x in a]
        if "--slurp" in a and "/issues/" in a[-1]:
            corpos = [c[-1] for c in chamadas if c[:2] == ["pr", "comment"]]
            return json.dumps([[{"body": c, "author_association": "OWNER"} for c in corpos]])
        if a[:3] == ["api", "-X", "POST"]:
            campos = dict(x.split("=", 1) for x in a if "=" in x)
            statuses[:] = [s for s in statuses if s.get("context") != campos["context"]] + [campos]
        return anterior(*a)

    def com_a_pasta(copia):
        python, perfil, env = ambiente(copia)
        return python, perfil, {**env, "PATH": f"{pasta}:{env['PATH']}"}

    monkeypatch.setattr(revisor, "gh", gh)
    monkeypatch.setattr(revisor, "ambiente_da_medicao", com_a_pasta)

    def publicar(achado: dict = ACHADO) -> int:
        monkeypatch.setattr(revisor, "chamar_revisor", lambda nome, *a, **k: json.dumps(
            {"pr": 7, "arvore": arvore, "revisor": nome, "veredito": "APROVA",
             "aceite_rodado": {"comando": "-", "resultado": "-"}, "achados": [achado]}))
        return revisor.cmd_rodar(_args(spec))

    def consertar(saida: int) -> None:
        ferramenta = pasta / FERRAMENTA
        ferramenta.write_text(f'#!/bin/sh\ncat "$1" | head -3\nexit {saida}\n', encoding="utf-8")
        ferramenta.chmod(0o755)

    return arvore, chamadas, publicar, consertar


def medir() -> int:
    medidor = getattr(revisor, "cmd_medir", None)
    assert medidor is not None, "não há como medir o que ficou pendente"
    return medidor(type("A", (), {"pr": 7}), gh=revisor.gh)


def corpos(chamadas) -> list[str]:
    return [c[-1] for c in chamadas if c[:2] == ["pr", "comment"]]


def test_unmeasured_defect_leaves_status_pending(pendente):
    _, chamadas, publicar, _ = pendente
    assert publicar() == 1
    assert [s["state"] for s in _status(chamadas)] == ["pending"]
    assert "revisor.py medir" in _status(chamadas)[0]["description"]
    assert "**PENDENTE**" in corpos(chamadas)[0] and "revisor.py medir --pr 7" in corpos(chamadas)[0]
    assert "medir --pr 7" in (revisor.t4(7, revisor.gh) or "")


@pytest.mark.parametrize("saida, estado", [(1, "failure"), (0, "success")], ids=["shows_defect", "does_not_show"])
def test_measurement_decides_and_publishes_command_and_output(pendente, saida, estado):
    arvore, chamadas, publicar, consertar = pendente
    publicar()
    consertar(saida)
    assert medir() == saida
    assert [s["state"] for s in _status(chamadas)] == ["pending", estado]
    assert arvore in _status(chamadas)[-1]["description"]
    medicao = corpos(chamadas)[-1]
    assert ACHADO["teste"] in medicao and '"ordem"' in medicao  # o comando e a saída dele
    assert (revisor.t4(7, revisor.gh) is None) == (estado == "success")
    assert medir() == 1 and len(_status(chamadas)) == 2  # decidido não se mede de novo


def test_measurement_that_does_not_run_stays_pending_and_calls_the_chief(pendente):
    _, chamadas, publicar, _ = pendente
    publicar()
    assert medir() == 1
    assert [s["state"] for s in _status(chamadas)] == ["pending"]
    assert "Chefe: não mediu: ambiente" in corpos(chamadas)[-1]


@pytest.mark.parametrize("troca", [{"classe": "lacuna"}, {"gravidade": "menor"}], ids=["gap", "minor"])
def test_gap_and_minor_finding_still_approve(pendente, troca):
    _, chamadas, publicar, _ = pendente
    assert publicar({**ACHADO, **troca}) == 0
    assert [s["state"] for s in _status(chamadas)] == ["success"]


def test_skipped_pytest_is_not_a_measurement(pendente, tmp_path):
    copia = tmp_path / "copia"  # sem o conftest do repositório: só o teste do achado
    copia.mkdir()
    (copia / "dados").mkdir()
    (copia / "dados" / "a.json").write_text("{}", encoding="utf-8")
    teste = "import pytest\n\ndef test_x():\n    open('dados/a.json').close()\n    pytest.skip()\n"
    medido = revisor.medir_testes(copia, [{**ACHADO, "teste": teste}])[0]
    assert (medido["medido"], medido.get("rebaixado")) == ("nao_medido", "o pytest não executou teste nenhum")


def test_git_failure_while_measuring_calls_the_chief(pendente, monkeypatch):
    _, chamadas, publicar, _ = pendente
    publicar()

    def falha(*a, **k):
        raise revisor.subprocess.CalledProcessError(1, "git fetch")

    monkeypatch.setattr(revisor, "no_repositorio", falha)
    assert medir() == 2
    assert [s["state"] for s in _status(chamadas)] == ["pending"] and "Chefe" in corpos(chamadas)[-1]


def test_nothing_to_measure_does_not_approve(pendente, monkeypatch):
    _, chamadas, publicar, _ = pendente
    publicar()
    assert hasattr(revisor, "falta_medir"), "não há o que diga o que falta medir"
    monkeypatch.setattr(revisor, "falta_medir", lambda dado: [])
    assert medir() == 1
    assert [s["state"] for s in _status(chamadas)] == ["pending"] and "Chefe" in corpos(chamadas)[-1]
