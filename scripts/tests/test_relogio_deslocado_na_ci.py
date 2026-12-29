"""#5120, causa 3 (DEV-2026-1578): a madrugada roda os shards da fila com o relógio deslocado, e o vermelho vira issue.

O que a trava prova, sem rede e sem Django (roda com ``-p no:django``):

- o plano (horas e shards) é o do Runtime Gate: shard novo, renomeado ou partido no gate sem entrar
  aqui reprova, para a madrugada nunca deixar de rodar um pedaço da suíte em silêncio;
- o passo dos testes roda o alvo do shard sob o libfaketime, com o deslocamento calculado na hora, e
  só depois da conferência de que o relógio deslocou (sem ela, a suíte rodaria na hora real e daria verde);
- o deslocamento leva o relógio à hora de Brasília pedida, no dia de hoje de Brasília;
- a conferência recusa um relógio que não deslocou;
- o aviso abre UMA issue, comenta na aberta nas noites seguintes, fecha no verde completo, trata job
  sem resultado como falha, nada faz no cancelado e, fora do main, não chama o gh.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml

from scripts import relogio_deslocado as rd

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-210).
EXERCISES = (
    ".github/workflows/clock-shift-nightly.yml",
    ".github/workflows/runtime-gate.yml",
    "scripts/issue_aberta.py",
    "shopman/shop/tests/e2e/test_experience_compare_clock.py",
    "shopman/shop/tests/test_experience_compare_closed.py",
    "shopman/shop/tests/test_journeys_stack_clock.py",
)

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
RUN_URL = "https://github.com/dono/loja/actions/runs/4242"


def _wf(nome: str) -> dict:
    return yaml.safe_load((WORKFLOWS / nome).read_text(encoding="utf-8"))


def _passo(job: dict, id_: str) -> dict:
    return next(p for p in job["steps"] if p.get("id") == id_)


def test_o_plano_e_os_shards_do_runtime_gate():
    jobs = _wf("runtime-gate.yml")["jobs"]
    esperado = {f"shop-{s}" for s in jobs["tests-shop-shards"]["strategy"]["matrix"]["shard"]}
    esperado |= {f"backstage-{s}" for s in jobs["tests-backstage-shards"]["strategy"]["matrix"]["shard"]}
    esperado |= {s.removeprefix("test-") for s in jobs["tests"]["strategy"]["matrix"]["suite"] if s == "test-storefront"}
    assert set(rd.ALVOS) == esperado and len(rd.ALVOS) == len(esperado)
    assert rd.HORAS == ("10h00", "23h55", "00h05")
    assert rd.plano() == {"hora": list(rd.HORAS), "alvo": list(rd.ALVOS)}


def test_o_workflow_roda_toda_madrugada_e_tira_a_matriz_do_plano():
    wf = _wf("clock-shift-nightly.yml")
    on = wf["on"]
    assert on["schedule"] and "workflow_dispatch" in on and on["push"]["branches"] == ["ci-relogio/**"]
    assert "pull_request" not in on and "merge_group" not in on
    relogio = wf["jobs"]["relogio"]
    assert relogio["strategy"]["matrix"] == "${{ fromJSON(needs.plano.outputs.matriz) }}"
    assert relogio["strategy"]["fail-fast"] is False
    assert "relogio_deslocado.py plano" in _passo(wf["jobs"]["plano"], "plano")["run"]
    # Grátis: o repositório é público e a variável do runner pode apontar para máquina paga.
    assert {j["runs-on"] for j in wf["jobs"].values()} == {"ubuntu-latest"}


def test_os_testes_rodam_sob_o_relogio_deslocado_e_so_depois_de_conferido():
    job = _wf("clock-shift-nightly.yml")["jobs"]["relogio"]
    ids = [p.get("id") for p in job["steps"]]
    assert ids.index("relogio") < ids.index("confere") < ids.index("testes")
    testes, confere = _passo(job, "testes"), _passo(job, "confere")
    assert testes["run"] == "make test-${{ matrix.alvo }}"
    assert testes["if"] == "steps.confere.outcome == 'success'"
    assert "--junitxml=" in testes["env"]["PYTEST_ADDOPTS"]
    assert testes["env"]["PYTEST_ADDOPTS"].endswith("${{ steps.relogio.outputs.deselect }}")
    for passo in (testes, confere):
        assert passo["env"]["LD_PRELOAD"].endswith("/libfaketime.so.1")
        assert passo["env"]["FAKETIME"] == "${{ steps.relogio.outputs.faketime }}"
        assert passo["env"]["DONT_FAKE_MONOTONIC"] == "1"
    assert "deslocamento" in _passo(job, "relogio")["run"] and "LD_PRELOAD" not in str(_passo(job, "relogio").get("env"))


def test_so_o_aviso_escreve_issue_e_roda_mesmo_com_a_matriz_vermelha():
    wf = _wf("clock-shift-nightly.yml")
    assert (wf.get("permissions") or {}).get("issues") is None
    escritores = [n for n, j in wf["jobs"].items() if (j.get("permissions") or {}).get("issues") == "write"]
    assert escritores == ["aviso"]
    aviso = wf["jobs"]["aviso"]
    # `always()`: run cortado (cancelado ou tempo esgotado) também avisa; `!cancelled()` o calaria.
    assert aviso["if"] == "${{ always() }}" and set(aviso["needs"]) == {"plano", "relogio"}
    run = aviso["steps"][-1]["run"]
    assert "--ensaio" in run and aviso["steps"][-1]["env"]["NO_MAIN"] == "${{ github.ref == 'refs/heads/main' }}"


def test_o_que_fica_fora_do_relogio_existe_e_sai_pelo_deslocamento(capsys):
    """A lista só encolhe: teste apagado ou renomeado sai dela, e o --deselect é o dela, nem mais nem menos."""
    for teste in rd.FORA_DO_RELOGIO:
        arquivo, nome = teste.split("::")
        assert f"def {nome}(" in (ROOT / arquivo).read_text(encoding="utf-8"), teste
    rd.main(["deslocamento", "23h55"])
    saida = dict(linha.split("=", 1) for linha in capsys.readouterr().out.splitlines())
    assert saida["deselect"].split() == [p for t in rd.FORA_DO_RELOGIO for p in ("--deselect", t)]


def test_teto_do_job_plano_cobre_as_tentativas_do_apt():
    """Achado do revisor na rodada 1 do #5783: teto menor que as tentativas corta o job antes do erro explícito."""
    job = _wf("clock-shift-nightly.yml")["jobs"]["plano"]
    passo = next(s for s in job["steps"] if s.get("name") == "Instalar o libfaketime")
    tentativas = re.search(r"for tentativa in ([\d ]+); do", passo["run"]).group(1).split()
    timeouts = [int(n) for n in re.findall(r"timeout ([0-9]+)", passo["run"])]
    assert len(tentativas) == 3 and timeouts == [120, 120], timeouts
    assert len(tentativas) * sum(timeouts) <= int(job["timeout-minutes"]) * 60 - 120  # folga para checkout e upload


@pytest.mark.parametrize(("hora", "esperado"), [
    ("10h00", "2026-12-24T10:00:00-03:00"),
    ("23h55", "2026-12-24T23:55:00-03:00"),
    ("00h05", "2026-12-24T00:05:00-03:00"),
])
def test_o_deslocamento_leva_a_hora_de_brasilia_de_hoje(hora, esperado):
    agora = datetime(2026, 12, 24, 5, 37, tzinfo=UTC)  # 02h37 em Brasília, a hora do cron
    alvo, faketime = rd.deslocamento(hora, agora)
    assert alvo.isoformat() == esperado
    assert agora + timedelta(seconds=int(faketime)) == alvo
    assert faketime[0] in "+-"


def test_a_conferencia_recusa_o_relogio_que_nao_deslocou():
    alvo = datetime(2026, 12, 24, 23, 55, tzinfo=rd.BRASILIA)
    certo = {"datetime.now": alvo + timedelta(seconds=3), "sqlite now": alvo}
    assert rd.confere(alvo, certo) == []
    real = {**certo, "sqlite now": alvo - timedelta(hours=20)}
    assert [linha.split(" ")[0] for linha in rd.confere(alvo, real)] == ["sqlite"]
    # O relógio de verdade desta máquina, longe do alvo, é recusado: é o caso do libfaketime que não carregou.
    assert len(rd.confere(datetime.now(UTC) + timedelta(hours=6), rd.relogios())) == 3


JUNIT = """<?xml version="1.0" encoding="utf-8"?><testsuites><testsuite name="pytest" tests="2" failures="1">
<testcase classname="shopman.shop.tests.test_lote" name="test_vira_o_dia"><failure message="AssertionError: assert 25 == 24 | x">tb</failure></testcase>
<testcase classname="shopman.shop.tests.test_lote" name="test_ok"/>
</testsuite></testsuites>"""


def _artefatos(tmp_path: Path, falha: tuple[str, str] | None = None, faltando: tuple[str, str] | None = None) -> Path:
    for hora in rd.HORAS:
        for alvo in rd.ALVOS:
            if (hora, alvo) == faltando:
                continue
            pasta = tmp_path / f"relogio-{hora}-{alvo}"
            pasta.mkdir()
            vermelho = (hora, alvo) == falha
            (pasta / "resultado.json").write_text(json.dumps({
                "hora": hora, "alvo": alvo, "alvo_iso": "2026-12-24T23:55:00-03:00",
                "conferido": "success", "conclusao": "failure" if vermelho else "success"}))
            if vermelho:
                (pasta / "junit.xml").write_text(JUNIT)
    return tmp_path


class FakeGh:
    def __init__(self, abertas: list[dict] | None = None):
        self.abertas = abertas or []
        self.chamadas: list[tuple[str, ...]] = []

    def __call__(self, *args: str) -> str:
        self.chamadas.append(args)
        if args[:2] == ("issue", "list"):
            return json.dumps(self.abertas)
        if args[:2] == ("issue", "create"):
            self.abertas.append({"number": 77, "title": args[args.index("--title") + 1]})
        if args[:2] == ("issue", "close"):
            self.abertas = []
        return ""


def _escritas(gh: FakeGh) -> list[tuple[str, str]]:
    return [c[:2] for c in gh.chamadas if c[:2] != ("issue", "list")]


def test_a_falha_abre_uma_issue_com_teste_hora_e_link_e_a_noite_seguinte_comenta(tmp_path):
    decisao, linhas = rd.decidir("success", "failure", rd.ler_resultados(_artefatos(tmp_path, falha=("23h55", "shop-rest-1"))))
    assert decisao == "failure"
    assert linhas == ["| 23h55 (24/12) | `shop-rest-1` | `shopman.shop.tests.test_lote::test_vira_o_dia` | AssertionError: assert 25 == 24 / x |"]
    gh = FakeGh()
    rd.aviso(decisao, linhas, gh, RUN_URL, "abc1234567")
    criar = next(c for c in gh.chamadas if c[:2] == ("issue", "create"))
    corpo = criar[criar.index("--body") + 1]
    assert criar[criar.index("--title") + 1] == rd.TITLE and RUN_URL in corpo and "23h55" in corpo and "test_vira_o_dia" in corpo
    rd.aviso(decisao, linhas, gh, RUN_URL, "abc1234567")  # a noite seguinte, ainda vermelha
    assert _escritas(gh) == [("issue", "create"), ("issue", "comment")]


def test_o_verde_completo_fecha_e_sem_issue_nao_faz_nada(tmp_path):
    decisao, linhas = rd.decidir("success", "success", rd.ler_resultados(_artefatos(tmp_path)))
    assert (decisao, linhas) == ("success", [])
    gh = FakeGh([{"number": 77, "title": rd.TITLE}, {"number": 78, "title": rd.TITLE + " (outra)"}])
    assert rd.aviso(decisao, linhas, gh, RUN_URL, "abc") == "issue #77 fechada"
    assert _escritas(gh) == [("issue", "comment"), ("issue", "close")]
    gh = FakeGh()
    rd.aviso(decisao, linhas, gh, RUN_URL, "abc")
    assert _escritas(gh) == []


def test_job_sem_resultado_plano_vermelho_e_relogio_nao_conferido_sao_falha(tmp_path):
    decisao, linhas = rd.decidir("success", "success", rd.ler_resultados(_artefatos(tmp_path, faltando=("00h05", "storefront"))))
    assert decisao == "failure" and linhas[0].startswith("| 00h05 | `storefront` | (cortado)")
    assert rd.decidir("failure", "skipped", {})[0] == "failure"
    sem_relogio = {(h, a): {"hora": h, "alvo": a, "conferido": "failure", "conclusao": "skipped", "falhas": []}
                   for h in rd.HORAS for a in rd.ALVOS}
    decisao, linhas = rd.decidir("success", "failure", sem_relogio)
    assert decisao == "failure" and all("(relógio)" in linha for linha in linhas) and len(linhas) == len(rd.HORAS) * len(rd.ALVOS)


@pytest.mark.parametrize(("plano", "matriz"), [("cancelled", "skipped"), ("success", "cancelled")])
def test_run_cortado_abre_a_issue_dizendo_cortado_e_nao_fecha(tmp_path, plano, matriz):
    resultados = rd.ler_resultados(_artefatos(tmp_path, faltando=("23h55", "backstage-rest-2")))
    decisao, linhas = rd.decidir(plano, matriz, resultados)
    assert decisao == "failure" and any("(cortado)" in linha for linha in linhas)
    gh = FakeGh([{"number": 77, "title": rd.TITLE}])
    rd.aviso(decisao, linhas, gh, RUN_URL, "abc")
    assert _escritas(gh) == [("issue", "comment")]  # comenta na aberta; não fecha
    assert "cortado" in gh.chamadas[-1][gh.chamadas[-1].index("--body") + 1]


def test_job_ou_suite_cancelada_conta_como_cortado(tmp_path):
    resultados = rd.ler_resultados(_artefatos(tmp_path))
    resultados[("00h05", "shop-heavy")]["conclusao"] = "cancelled"
    # Cortado na instalação: nem a conferência rodou, e o job diz `cancelled` (run 51300194174).
    resultados[("10h00", "shop-rest-1")].update(job="cancelled", conferido="", conclusao="")
    resultados[("23h55", "storefront")].update(job="failure", conferido="skipped", conclusao="skipped")
    decisao, linhas = rd.decidir("success", "failure", resultados)
    assert decisao == "failure" and len(linhas) == 3
    assert [linha.split(" | ")[2] for linha in linhas] == ["(cortado)", "(preparo)", "(cortado)"]


def test_so_a_rodada_inteira_verde_fecha(tmp_path):
    resultados = rd.ler_resultados(_artefatos(tmp_path))
    assert rd.decidir("success", "success", resultados)[0] == "success"
    for plano, matriz in (("success", "failure"), ("success", "cancelled"), ("success", "skipped"), ("cancelled", "skipped"),
                          ("failure", "skipped")):
        assert rd.decidir(plano, matriz, resultados)[0] == "failure", (plano, matriz)


def test_ensaio_nao_chama_o_gh(tmp_path):
    gh = FakeGh()
    decisao, linhas = rd.decidir("success", "failure", rd.ler_resultados(_artefatos(tmp_path, falha=("10h00", "storefront"))))
    texto = rd.aviso(decisao, linhas, gh, RUN_URL, "abc", ensaio=True)
    assert gh.chamadas == [] and texto.startswith("ensaio: no main abriria") and "10h00" in texto
