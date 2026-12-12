"""Aceite do reparo das lacunas da auditoria #4926 na ficha fechada DEV-2026-276.

A auditoria do PR #4925, na árvore de antes do commit 1a148dc49, mediu duas lacunas nas provas da
ficha fechada DEV-2026-276:

1. a prova 1 recusava `it.skip` e `test.fails`, mas não `test.skip`. Trocar o caso do operator-kit de
   `it(...)` para `test.skip(...)`, preservando título e assertions, deixava a prova 1 verde com o
   teste desligado;
2. a prova 7 recusava `test.skip(true`, mas não limitava o total de skips. Um `test.skip()`
   incondicional dentro do primeiro caso da J14, mantendo os três skips por projeto, deixava a prova
   7 verde com a jornada desligada.

O `origin/main` `cae1f799e` já recusa as duas mutações: o commit `1a148dc49` do próprio PR #4925
entrou um minuto depois da issue e incluiu `test.skip` na recusa da prova 1 e, na prova 7, a
contagem de exatamente 3 skips mais a recusa de `test.skip()`.

A ficha fechada não é reescrita (#4991): este aceite vira a trava executável das duas lacunas e
falha por ``AssertionError`` no main de antes porque a ficha e o compromisso deste reparo não
existem lá. Lê `docs/` e o código; não toca rede, banco nem browser.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1110.md"
FICHA_AUDITADA = RAIZ / "docs/frentes/DEV-2026-276.md"
COMPROMISSO = RAIZ / "docs/coordination/commitments/DEV-2026-1110.json"
ACEITE = "docs/tests/test_lacunas_4926.py"

ARQUIVOS_DA_PROVA_1 = (
    "surfaces/operator-kit/server/utils/eventStream.ts",
    "surfaces/operator-kit/tests/eventStream.test.ts",
)
ARQUIVOS_DA_PROVA_7 = ("surfaces/storefront-nuxt/tests/journeys/j14-entrar-pelo-whatsapp.spec.ts",)
CASO_DO_OPERATOR_KIT = 'it("Django morre no meio do stream'
CASO_DO_OPERATOR_KIT_DESLIGADO = 'test.skip("Django morre no meio do stream'
PRIMEIRO_CASO_DA_J14 = (
    "test('J14: no celular, a cliente nova entra pelo WhatsApp e a aba de origem entra ao voltar', "
    "async ({ page, request }, testInfo) => {\n"
)

# As provas 1 e 7 da ficha DEV-2026-276 em 1a148dc49^, a árvore de antes do conserto. O snapshot é
# a consulta à base que o sandbox do revisor, sem `.git`, consegue medir (#4293, #4532).
COMANDOS_DO_MAIN_DE_ANTES = (
    r"""F=surfaces/operator-kit/server/utils/eventStream.ts && T=surfaces/operator-kit/tests/eventStream.test.ts && grep -qF 'return followUpstream(upstream.body, event, controller);' $F && sed -n '/^function followUpstream/,/^}/p' $F | grep -A4 'catch (err) {' | grep -qF 'event.node.res.destroy();' && sed -n '/Django morre no meio do stream/,/^  });/p' $T | grep -qF 'const destroy = vi.spyOn(res, "destroy");' && sed -n '/Django morre no meio do stream/,/^  });/p' $T | grep -qF 'expect(destroy).toHaveBeenCalled();' && ! grep -qE 'it\.fails|it\.skip|describe\.skip|test\.fails' $T""",
    r"""F=surfaces/storefront-nuxt/tests/journeys/j14-entrar-pelo-whatsapp.spec.ts && grep -qF "test('J14: no celular, a cliente nova entra pelo WhatsApp e a aba de origem entra ao voltar'" $F && grep -qF "test('J14: no computador, a mensagem chega e a aba só entra com o toque em \"Liberar\"'" $F && grep -qF "test('J14: no computador, \"Não foi você?\" desfaz a entrada que o toque liberou'" $F && test $(grep -c 'test.step(' $F) -ge 20 && test $(grep -c 'expect(' $F) -ge 50 && grep -qF 'test.skip(!isPhoneProject(testInfo)' $F && test $(grep -c 'test.skip(isPhoneProject(testInfo)' $F) -eq 2 && ! grep -qE 'test\.describe\.skip|test\.describe\.fixme|test\.fixme|test\.skip\(true|test\.fails' $F""",
)


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(caminho: Path) -> dict:
    linhas = _texto(caminho).splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _provas_auditadas() -> list[dict]:
    return _cabecalho(FICHA_AUDITADA)["provas"]


def _arvore(tmp_path: Path, arquivos: tuple[str, ...]) -> Path:
    for relativo in arquivos:
        origem = RAIZ / relativo
        assert origem.is_file(), f"falta {relativo}"
        destino = tmp_path / relativo
        destino.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(origem, destino)
    return tmp_path


def _rodar_prova(arvore: Path, comando: str) -> int:
    script = arvore / "prova.sh"
    script.write_text(comando + "\n", encoding="utf-8")
    return subprocess.run(["bash", str(script)], cwd=arvore, capture_output=True, text=True).returncode


def test_prova_1_recusa_test_skip():
    assert r"test\.skip" in _provas_auditadas()[0]["comando"]


def test_prova_7_recusa_skip_incondicional():
    comando = _provas_auditadas()[6]["comando"]
    filtros = re.findall(r"grep -qE '([^']+)'", comando)
    assert any(re.search(filtro, "test.skip()") for filtro in filtros)


def test_o_main_de_antes_do_conserto_reprova_as_duas_lacunas():
    prova_1, prova_7 = COMANDOS_DO_MAIN_DE_ANTES
    assert r"test\.skip" not in prova_1, "a prova 1 de antes já recusava test.skip"
    filtros = re.findall(r"grep -qE '([^']+)'", prova_7)
    assert not any(re.search(filtro, "test.skip()") for filtro in filtros), (
        "a prova 7 de antes já recusava o skip incondicional"
    )


def test_prova_1_recusa_o_caso_trocado_por_test_skip(tmp_path):
    arvore = _arvore(tmp_path, ARQUIVOS_DA_PROVA_1)
    comando = _provas_auditadas()[0]["comando"]
    assert _rodar_prova(arvore, comando) == 0, "a prova 1 não passa na árvore limpa"
    teste = arvore / "surfaces/operator-kit/tests/eventStream.test.ts"
    texto = teste.read_text(encoding="utf-8")
    assert CASO_DO_OPERATOR_KIT in texto, "o caso do operator-kit sumiu do teste"
    teste.write_text(texto.replace(CASO_DO_OPERATOR_KIT, CASO_DO_OPERATOR_KIT_DESLIGADO, 1), encoding="utf-8")
    assert _rodar_prova(arvore, comando) != 0, "a prova 1 aceita o caso trocado por test.skip"


def test_prova_7_recusa_o_skip_incondicional_na_j14(tmp_path):
    arvore = _arvore(tmp_path, ARQUIVOS_DA_PROVA_7)
    comando = _provas_auditadas()[6]["comando"]
    assert _rodar_prova(arvore, comando) == 0, "a prova 7 não passa na árvore limpa"
    jornada = arvore / "surfaces/storefront-nuxt/tests/journeys/j14-entrar-pelo-whatsapp.spec.ts"
    texto = jornada.read_text(encoding="utf-8")
    assert PRIMEIRO_CASO_DA_J14 in texto, "o primeiro caso da J14 sumiu"
    jornada.write_text(texto.replace(PRIMEIRO_CASO_DA_J14, PRIMEIRO_CASO_DA_J14 + "    test.skip();\n", 1), encoding="utf-8")
    assert _rodar_prova(arvore, comando) != 0, "a prova 7 aceita um test.skip() incondicional na J14"


def test_a_ficha_auditada_continua_fechada_e_nao_foi_reescrita():
    ficha = _cabecalho(FICHA_AUDITADA)
    assert ficha["estado"] == "FECHADA"
    assert len(ficha["provas"]) == 10
    assert r"test\.skip" in ficha["provas"][0]["comando"]
    assert "test.skip(" in ficha["provas"][6]["comando"]


def test_a_ficha_do_reparo_entra_fechada_e_o_compromisso_feito():
    ficha = _cabecalho(FICHA)
    assert ficha["id"] == "DEV-2026-1110"
    assert ficha["tipo"] == "reparo"
    assert ficha["estado"] == "FECHADA"
    assert ficha["trilho"] == "rapido"
    assert ficha["aceite"] == [ACEITE]
    tarefas = ficha["tarefas"]
    assert len(tarefas) == 1 and tarefas[0]["papel"] == "execucao"
    assert ACEITE in tarefas[0]["pode_tocar"]
    compromisso = json.loads(_texto(COMPROMISSO))
    assert compromisso["id"] == "DEV-2026-1110"
    assert compromisso["estado"] == "FEITO"
    assert compromisso["prova"].startswith("PR #")
