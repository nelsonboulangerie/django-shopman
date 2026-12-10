"""Aceite da DEV-2026-313: o trilho rápido aceita aceite de superfície (`surfaces/<app>/…/*.test.ts`, vitest).

Escrito para falhar por assertion no main de antes: só usa o que já existia (`carregar_frentes`, `resultado`,
`rodar`) e confere o comportamento, nunca nome novo. O detalhe mora em `test_check_frentes_trilho_rapido.py`.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from scripts import check_frentes, prova_vermelho_verde

# O que o teste lê do checkout sem importar: nada; tudo nasce na pasta temporária.
EXERCISES = ()

ID = "DEV-2099-003"
ACEITE = "surfaces/pos-nuxt/tests/unit/troco.test.ts"
TAREFA = {"n": 1, "papel": "execucao", "modelo": "haiku", "pode_tocar": ["surfaces/pos-nuxt/**"]}
JUNIT_VITEST = """<?xml version="1.0" encoding="UTF-8" ?>
<testsuites name="vitest tests" tests="2" failures="1" errors="0" time="0.01">
  <testsuite name="tests/unit/troco.test.ts" tests="2" failures="1" errors="0" skipped="0" time="0.01">
    <testcase classname="tests/unit/troco.test.ts" name="troco" time="0.001">
      <failure message="expected 1 to be 2 // Object.is equality" type="AssertionError">
AssertionError: expected 1 to be 2 // Object.is equality
 ❯ tests/unit/troco.test.ts:3:13
      </failure>
    </testcase>
    <testcase classname="tests/unit/troco.test.ts" name="ok" time="0.001"/>
  </testsuite>
</testsuites>
"""


def test_a_ficha_rapida_aceita_aceite_vitest(tmp_path: Path):
    head = {"id": ID, "tipo": "reparo", "estado": "FECHADA", "trilho": "rapido", "aceite": [ACEITE],
            "constituicao": {"nenhuma": "fixture"}, "tarefas": [dict(TAREFA)]}
    (tmp_path / "docs/coordination/commitments").mkdir(parents=True)
    (tmp_path / f"docs/coordination/commitments/{ID}.json").write_text("{}", encoding="utf-8")
    (tmp_path / "docs/frentes").mkdir(parents=True)
    (tmp_path / f"docs/frentes/{ID}.md").write_text(f"---\n{json.dumps(head)}\n---\n", encoding="utf-8")
    _, erros = check_frentes.carregar_frentes(tmp_path)
    assert erros == []


def test_a_falha_do_expect_do_vitest_e_assertion(tmp_path: Path):
    xml = tmp_path / "junit.xml"
    xml.write_text(JUNIT_VITEST, encoding="utf-8")
    res = prova_vermelho_verde.resultado(xml)
    assert (res["testes"], res["falhas"], res["erros"]) == (2, ["AssertionError"], 0)


def test_o_aceite_vitest_roda_pelo_vitest_da_superficie(tmp_path: Path):
    chamadas = []

    def run(cmd, **kw):
        chamadas.append((list(cmd), kw.get("cwd")))
        return subprocess.CompletedProcess(cmd, 0, stdout="/x\n", stderr="")

    prova_vermelho_verde.rodar(tmp_path, ACEITE, run)
    cmd, cwd = chamadas[-1]
    assert "vitest" in cmd and "tests/unit/troco.test.ts" in cmd
    assert Path(cwd) == tmp_path / "surfaces/pos-nuxt"
