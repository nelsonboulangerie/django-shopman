"""A vigia dos shards mede as partes que a fila rodou, não a partição nova, que nasce equilibrada (#6035).

189 de 682 arquivos do `Backstage rest` estavam sem peso, uma parte levava 1.816 s e a outra 1.383 s, e a vigia
media os pesos de novo antes de conferir: a conta fechava sempre. Sem rede e sem Django: roda com ``-p no:django``."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import check_test_cost  # noqa: E402
import test_shards  # noqa: E402

ARQUIVOS = [f"scripts/tests/{nome}.py" for nome in ("test_local_ci", "test_revisor", "test_check_frentes", "test_brief")]


def _junit(pasta: Path, segundos: dict[str, float]) -> Path:
    pasta.mkdir(parents=True)
    casos = "".join(f'<testcase classname="{f[:-3].replace("/", ".")}" name="t" time="{s}"/>' for f, s in segundos.items())
    arquivo = pasta / "junit.xml"
    arquivo.write_text(f"<testsuites><testsuite>{casos}</testsuite></testsuites>")
    return arquivo


def _problemas(segundos: dict[str, float]) -> list[str]:
    confere = getattr(check_test_cost, "measured_imbalance", None)
    assert confere, "a vigia não confere as partes que a fila rodou"
    pesos = dict.fromkeys(ARQUIVOS, 10.0)  # o que o repositório acha: tudo igual
    return confere([("rest", ARQUIVOS, [], 2)], pesos, segundos)


def test_peso_velho_que_desequilibra_a_fila_aparece():
    primeira = test_shards.partition(sorted(ARQUIVOS), 2, dict.fromkeys(ARQUIVOS, 10.0))[0]
    problemas = _problemas({f: 100.0 if f in primeira else 10.0 for f in ARQUIVOS})
    assert len(problemas) == 1 and "200s, 20s" in problemas[0] and "meça de novo" in problemas[0]


def test_fila_equilibrada_nao_avisa():
    assert _problemas(dict.fromkeys(ARQUIVOS, 40.0)) == []


def test_a_vigia_confere_antes_de_medir_de_novo():
    passo = (ROOT / ".github/workflows/ci-time-watch.yml").read_text()
    assert "check_test_cost.py --measured" in passo, "a vigia só olha a partição nova"
    assert passo.index("check_test_cost.py --measured") < passo.index("test_shards.py --measure ")


def test_varios_runs_valem_pela_mediana(tmp_path):
    """O primeiro teste de cada processo paga a criação do banco: num run só, 80 s caem num arquivo qualquer."""
    alvo = ARQUIVOS[0]
    junits = [_junit(tmp_path / run / "junit-rest-1", {alvo: s}) for run, s in (("1", 3.0), ("2", 83.0), ("3", 4.0))]
    assert test_shards.measure(junits) == {alvo: 4.0}
