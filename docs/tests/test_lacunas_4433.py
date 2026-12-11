"""Aceite do reparo das três lacunas da auditoria #4433 na ficha fechada DEV-2026-257.

A auditoria do PR #4421 abriu a #4433 com três lacunas na ficha fechada DEV-2026-257:

1. o contrato só decidia a saída não zero do Opus quando o stdout era um envelope JSON com
   `result`; stdout vazio, não JSON, sem `result` ou com `result` nulo não estavam decididos. O
   `main` já trata todos desde o #4471, e o teste
   `test_sem_result_no_stdout_o_motivo_segue_o_stderr` já trava os sete formatos;
2. a ficha declara "fora das provas" os ensaios que sustentam a causa (`USER` e o CLI da sessão),
   e as provas 1, 2 e 8 só leem código ou o placar. A comparação pede o Keychain do dono e a rede,
   então não roda na CI; o resultado medido está no placar do I7;
3. a ficha troca `model: sonnet` por `model: haiku` afirmando que o alias é o `claude-haiku-5-5`,
   mas a prova 9 só confere `decisao.executor == "haiku"`. O nome completo medido está no placar e
   o teste `test_a_definicao_dos_agentes_segue_o_placar_do_i7` liga a definição à decisão.

A ficha fechada não é reescrita para registrar decisão (#4991). Este arquivo falha por
`AssertionError` no `main` de antes (a ficha do reparo não existe) e passa no PR. Ele lê `docs/`,
`scripts/` e `.claude/`, executa o fallback do Opus com um CLI falso e roda os testes que já moram
em `scripts/tests/test_revisor.py`; não toca rede, banco nem browser.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1086.md"
FICHA_AUDITADA = RAIZ / "docs/frentes/DEV-2026-257.md"
LEDGER = RAIZ / "docs/coordination/commitments/DEV-2026-1086.json"
ACEITE = "docs/tests/test_lacunas_4433.py"
TESTE_REVISOR = RAIZ / "scripts/tests/test_revisor.py"
PLACAR_REVISORES = RAIZ / "docs/coordination/placar/revisores-2026-12.json"
PLACAR_EXECUTORES = RAIZ / "docs/coordination/placar/executores-2026-12.json"
EXECUTOR_MD = RAIZ / ".claude/agents/executor.md"

CASOS_DE_STDOUT = ("", "não é JSON", "{}", '{"result": null}', '{"result": ""}', "[1]", '"x"')
TESTES_QUE_TRAVAM = (
    "test_sem_result_no_stdout_o_motivo_segue_o_stderr",
    "test_o_opus_recebe_o_user_mesmo_sem_ele_no_ambiente",
    "test_o_cli_do_opus_e_o_da_sessao_se_executavel_senao_o_claude_do_path",
    "test_a_definicao_dos_agentes_segue_o_placar_do_i7",
)

DECISAO_1 = (
    "- Lacuna 1 (`docs/frentes/DEV-2026-257.md`, linha 73, \"Saída não zero do Opus\"): o contrato só "
    "decidia o envelope JSON com `result`. Decisão: o `main` já decide todos os formatos desde o "
    "#4471 (stdout vazio, não JSON, sem `result`, `result` nulo ou vazio), com o stderr preservado e "
    "sem `ValueError`/`KeyError`/`TypeError`, e o teste "
    "`test_sem_result_no_stdout_o_motivo_segue_o_stderr` fica como teste-trava. Não há defeito a "
    "consertar; o aceite novo reexecuta o caso."
)
DECISAO_2 = (
    "- Lacuna 2 (`docs/frentes/DEV-2026-257.md`, linha 35, \"fora das provas\"): as provas 1, 2 e 8 "
    "leem código ou o placar e não exercitam a comparação com e sem `USER` nem o CLI do `PATH` "
    "contra o da sessão. Decisão: a comparação não roda na CI porque depende do Keychain do dono e "
    "da rede, e a ficha fechada não é reescrita (#4991). A medida causal fica no placar do I7 "
    "(Opus 30 de 30 com `USER` e 2.1.335), e o aceite confere o placar e os dois testes de "
    "comportamento (`test_o_opus_recebe_o_user_mesmo_sem_ele_no_ambiente` e "
    "`test_o_cli_do_opus_e_o_da_sessao_se_executavel_senao_o_claude_do_path`). A exigência literal "
    "de um ensaio ao vivo dentro do aceite fica descartada com este motivo."
)
DECISAO_3 = (
    "- Lacuna 3 (`docs/frentes/DEV-2026-257.md`, linha 83, \"model: haiku\"): a prova 9 só confere "
    "`decisao.executor == \"haiku\"` e não o nome completo. Decisão: o placar registra "
    "`claude-haiku-5-5 (claude -p do app, 2.1.335)`, e o aceite passa a prender o alias ao nome "
    "completo e ao teste que prende a definição à decisão. Provar o mapeamento no CLI de verdade "
    "pede o CLI real, fora da CI; o que se pode travar offline é o registro medido."
)
MODELO_MEDIDO = "claude-haiku-5-5 (claude -p do app, 2.1.335)"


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
    inicio = texto.find("## Lacunas da auditoria #4433")
    assert inicio >= 0, "a ficha do reparo não registra as lacunas da #4433"
    secao = texto[inicio:]
    marcador = f"- Lacuna {numero} ("
    inicio = secao.find(marcador)
    assert inicio >= 0, f"a ficha do reparo não separa a lacuna {numero}"
    fim = secao.find("\n- Lacuna ", inicio + 1)
    if fim < 0:
        fim = secao.find("\n## ", inicio + 1)
    return " ".join(secao[inicio:fim if fim >= 0 else len(secao)].split())


def _claude_que_cai(base: Path, stdout: str, stderr: str) -> Path:
    """O CLI falso do Opus: escreve o stderr, o stdout e sai com 1, como o Claude Code real."""
    (base / "erro.txt").write_text(stderr, encoding="utf-8")
    (base / "saida.txt").write_text(stdout, encoding="utf-8")
    bin_ = base / "bin"
    bin_.mkdir(exist_ok=True)
    claude = bin_ / "claude"
    claude.write_text(f"#!/bin/sh\ncat '{base}/erro.txt' >&2\ncat '{base}/saida.txt'\nexit 1\n", encoding="utf-8")
    claude.chmod(0o755)
    return claude


def test_lacuna_1_o_fallback_preserva_o_stderr_em_todo_stdout_sem_result(monkeypatch, tmp_path):
    sys.path.insert(0, str(RAIZ / "scripts"))
    import revisor

    base = tmp_path / "base"
    copia = base / "copia"
    (copia / ".revisor").mkdir(parents=True)
    for stdout in CASOS_DE_STDOUT:
        claude = _claude_que_cai(base, stdout, "Warning: folder not trusted\nnot logged in\n")
        monkeypatch.setenv("CLAUDE_CODE_EXECPATH", str(claude))
        with pytest.raises(revisor.Indisponivel) as exc:
            revisor.chamar_revisor("opus", copia, "pedido")
        motivo = str(exc.value)
        assert "not logged in" in motivo, stdout
        assert "Warning: folder not trusted" in motivo, stdout
    decisao = _decisao(1)
    assert decisao == DECISAO_1, decisao
    assert _texto(FICHA_AUDITADA).count("fora das provas") == 2, "a ficha fechada não é reescrita (#4991)"


def test_lacuna_2_a_causa_medida_no_i7_fica_no_placar_e_a_ficha_fechada_nao_muda():
    opus = json.loads(_texto(PLACAR_REVISORES))["rodada_2026_12_07"]["revisores"]["opus"]
    assert opus["respondeu"] == "30 de 30"
    assert "USER" in opus["modelo"] and "2.1.335" in opus["modelo"]
    decisao = _decisao(2)
    assert decisao == DECISAO_2, decisao


def test_lacuna_3_o_alias_medido_liga_a_definicao_ao_placar():
    placar = json.loads(_texto(PLACAR_EXECUTORES))
    alias = placar["decisao"]["executor"]
    medido = placar["executores"][alias]["modelo"]
    assert medido == MODELO_MEDIDO, medido
    cabecalho = _texto(EXECUTOR_MD).split("---")[1]
    assert f"model: {alias}" in cabecalho
    assert "test_a_definicao_dos_agentes_segue_o_placar_do_i7" in _texto(TESTE_REVISOR)
    decisao = _decisao(3)
    assert decisao == DECISAO_3, decisao


def test_os_testes_que_ja_travam_o_reparo_passam():
    teste = _texto(TESTE_REVISOR)
    for nome in TESTES_QUE_TRAVAM:
        assert f"def {nome}" in teste, nome
    env = {**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
           "PYTHONPATH": os.pathsep.join([str(RAIZ), os.environ.get("PYTHONPATH", "")])}
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:django", "-p", "no:cacheprovider", "-q",
         *[f"scripts/tests/test_revisor.py::{nome}" for nome in TESTES_QUE_TRAVAM]],
        cwd=RAIZ, capture_output=True, text=True, timeout=240, env=env,
    )
    assert proc.returncode == 0, (proc.stdout[-2000:] + proc.stderr[-2000:])


def test_a_ficha_do_reparo_entra_fechada_e_o_compromisso_feito():
    ficha = _cabecalho(_texto(FICHA))
    assert ficha["id"] == "DEV-2026-1086"
    assert ficha["tipo"] == "reparo"
    assert ficha["estado"] == "FECHADA"
    assert ficha["trilho"] == "rapido"
    assert ficha["aceite"] == [ACEITE]
    tarefa = ficha["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    assert {ACEITE, FICHA.relative_to(RAIZ).as_posix(), LEDGER.relative_to(RAIZ).as_posix()} <= set(tarefa["pode_tocar"])

    ledger = json.loads(_texto(LEDGER))
    assert ledger["id"] == "DEV-2026-1086"
    assert ledger["estado"] == "FEITO"
    assert ledger["prova"].startswith("PR #"), "o compromisso FEITO cita o PR da prova"
