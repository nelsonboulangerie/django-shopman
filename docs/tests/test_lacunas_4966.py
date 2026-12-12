"""Aceite do reparo das cinco lacunas da auditoria #4966 na ficha fechada DEV-2026-301.

A auditoria do PR #4960, na árvore `68fbcb62f`, mediu cinco lacunas na mesma classe: os aceites do
fantasma_alpha prometiam uma fronteira de processo que não exerciam. O resultado durável era lido
por outra consulta ORM no mesmo processo, e as duas voltas sobrepostas eram duas threads, não dois
processos. Uma implementação que guardasse o fato só na memória do processo, ou que serializasse o
read-modify-write com um `threading.Lock`, passaria nos dois casos.

O conserto é na camada certa, o teste: o aceite durável grava num processo, deixa esse processo
terminar e lê noutro; a sobreposição usa `multiprocessing` com uma `Barrier` entre os processos. O
código de produção já estava correto no `main` (o resultado mora em `FantasmaAlphaRun`); faltava o
teste que o trava. As fichas fechadas DEV-2026-301 e DEV-2026-1051 não são reescritas (#4991).

Este arquivo falha por `AssertionError` no `main` de antes (a ficha e o aceite novos não existem, e
os dois testes ainda são de um processo só) e passa neste PR. Lê `docs/` e `shopman/`; o teste de
comportamento roda no Postgres da CI, e no SQLite local ele não se aplica.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1116.md"
LEDGER = RAIZ / "docs/coordination/commitments/DEV-2026-1116.json"
CONCORRENCIA = RAIZ / "docs/tests/test_lacunas_4797.py"
DURAVEL = RAIZ / "shopman/backstage/tests/test_fantasma_alpha_resultado.py"
FICHA_301 = RAIZ / "docs/frentes/DEV-2026-301.md"
FICHA_1051 = RAIZ / "docs/frentes/DEV-2026-1051.md"
ACEITE = "docs/tests/test_lacunas_4966.py"
TESTE_CONCORRENCIA = "docs/tests/test_lacunas_4797.py::test_duas_voltas_sobrepostas_guardam_as_duas"
TESTE_DURAVEL = "shopman/backstage/tests/test_fantasma_alpha_resultado.py::test_o_resultado_vive_no_banco_depois_do_processo"


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _decisao(numero: int) -> str:
    texto = _texto(FICHA)
    inicio = texto.find("## Lacunas da auditoria #4966")
    assert inicio >= 0, "a ficha do reparo não registra as lacunas da #4966"
    secao = texto[inicio:]
    marcador = f"- Lacuna {numero} ("
    inicio = secao.find(marcador)
    assert inicio >= 0, f"a ficha do reparo não separa a lacuna {numero}"
    fim = secao.find("\n- Lacuna ", inicio + 1)
    return " ".join(secao[inicio:fim if fim >= 0 else len(secao)].split())


def test_as_cinco_lacunas_da_issue_ficam_travadas():
    """Os cinco comandos da #4966, um por lacuna, passam a valer no HEAD."""
    duravel = _texto(DURAVEL)
    concorrencia = _texto(CONCORRENCIA)
    assert "subprocess" in duravel or "multiprocessing" in duravel, "lacuna 1: o aceite do resultado não inicia processo"
    assert re.search(r"subprocess|multiprocessing|Process\(", duravel), "lacuna 2: o resultado não é lido noutro processo"
    assert re.search(r"multiprocessing|subprocess|Process\(", concorrencia), "lacuna 3: a sobreposição não usa processo"
    caso = concorrencia.split("def test_duas_voltas_sobrepostas_guardam_as_duas", 1)[1].split(
        "def test_termino_fora_de_ordem", 1
    )[0]
    assert "Barrier" in caso or "Event" in caso, "lacuna 4: a sobreposição não sincroniza os processos"
    assert re.search(r"subprocess|multiprocessing|Process\(", duravel) and re.search(
        r"subprocess|multiprocessing|Process\(", concorrencia
    ), "lacuna 5: os dois aceites não exercitam processo novo"


def test_o_aceite_do_resultado_grava_e_le_em_processos_distintos():
    texto = _texto(DURAVEL)
    caso = texto.split("def test_o_resultado_vive_no_banco_depois_do_processo", 1)[1].split("\ndef ", 1)[0]
    assert caso.count("_rodar_no_processo_novo(") >= 2, "o teste não inicia um processo escritor e um leitor"
    assert 'settings.DATABASES["default"] = json.loads(os.environ["SHOPMAN_TEST_DB"])' in texto, (
        "o processo novo não recebe o banco de teste"
    )
    assert "FantasmaAlphaRun.objects.get()" not in caso, "a leitura continua no mesmo processo"


def test_a_sobreposicao_usa_processos_e_barreira():
    texto = _texto(CONCORRENCIA)
    caso = texto.split("def test_duas_voltas_sobrepostas_guardam_as_duas", 1)[1].split(
        "def test_termino_fora_de_ordem", 1
    )[0]
    assert 'multiprocessing.get_context("fork")' in caso, "a sobreposição não usa processos"
    assert "contexto.Barrier(2" in caso, "a sobreposição não sincroniza os processos"
    assert "contexto.Process(" in caso, "a sobreposição não inicia processos"
    assert "threading.Thread" not in caso, "a sobreposição voltou a usar threads"


def test_as_fichas_fechadas_nao_sao_reescritas():
    ficha_301 = _cabecalho(_texto(FICHA_301))
    ficha_1051 = _cabecalho(_texto(FICHA_1051))
    assert ficha_301["estado"] == "FECHADA"
    assert len(ficha_301["provas"]) == 9, "a ficha fechada DEV-2026-301 ganhou ou perdeu provas"
    assert ficha_1051["estado"] == "FECHADA"
    assert len(ficha_1051["provas"]) == 6, "a ficha fechada DEV-2026-1051 ganhou ou perdeu provas"


def test_a_ficha_registra_as_cinco_lacunas_com_decisao():
    for numero in range(1, 6):
        decisao = _decisao(numero)
        assert "processo" in decisao, f"a lacuna {numero} não decide a fronteira de processo"
        assert "#4991" in decisao, f"a lacuna {numero} não diz que a ficha fechada não é reescrita"


def test_a_ficha_do_reparo_entra_fechada_e_o_compromisso_feito():
    ficha = _cabecalho(_texto(FICHA))
    assert ficha["id"] == "DEV-2026-1116"
    assert ficha["tipo"] == "reparo"
    assert ficha["estado"] == "FECHADA"
    assert ficha["trilho"] == "rapido"
    assert ficha["aceite"] == [ACEITE]
    assert len(ficha["tarefas"]) == 1
    tarefa = ficha["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    for caminho in (
        ACEITE,
        "docs/tests/test_lacunas_4797.py",
        "shopman/backstage/tests/test_fantasma_alpha_resultado.py",
        "shopman/backstage/tests/support.py",
        "scripts/run_runtime_tests.py",
    ):
        assert caminho in tarefa["pode_tocar"], f"o caminho {caminho} ficou fora do pode_tocar"

    ledger = json.loads(_texto(LEDGER))
    assert ledger["id"] == "DEV-2026-1116"
    assert ledger["estado"] == "FEITO"
    assert re.match(r"PR #\d{3,}", ledger["prova"]), "o compromisso FEITO cita o PR da prova"


def test_os_dois_aceites_de_processo_estao_no_gate_de_runtime():
    """O SQLite do shard não enxerga outro processo: os dois arquivos rodam no gate de Postgres."""
    runtime = _texto(RAIZ / "scripts/run_runtime_tests.py")
    assert '"docs/tests/test_lacunas_4797.py"' in runtime, "a sobreposição ficou fora do gate de runtime"
    assert '"shopman/backstage/tests/test_fantasma_alpha_resultado.py"' in runtime, (
        "o resultado durável ficou fora do gate de runtime"
    )


def test_os_dois_testes_de_processo_passam_no_postgres():
    """No Postgres da CI, os dois testes novos rodam de verdade; no SQLite local, não se aplicam."""
    if not os.environ.get("DATABASE_URL", "").startswith("postgres"):
        return
    caminhos = [str(RAIZ), *sorted(str(pasta) for pasta in (RAIZ / "packages").iterdir() if pasta.is_dir())]
    env = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "config.settings_test",
        "PYTHONPATH": os.pathsep.join([*caminhos, os.environ.get("PYTHONPATH", "")]),
    }
    env.pop("PYTEST_DISABLE_PLUGIN_AUTOLOAD", None)
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", TESTE_CONCORRENCIA, TESTE_DURAVEL],
        cwd=RAIZ,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    saida = proc.stdout + proc.stderr
    assert proc.returncode == 0, saida[-2000:]
    assert "2 passed" in saida, saida[-1200:]
    assert "skipped" not in saida, saida[-1200:]
