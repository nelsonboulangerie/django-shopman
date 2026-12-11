"""Aceite do reparo das sete lacunas da auditoria #4539 na ficha fechada DEV-2026-270.

A auditoria do PR #4536, na árvore e8bc72ac43fc, mediu sete lacunas na ficha que descreveu o aceite
pendente em TS. Seis delas apontavam um comportamento que o `## Contrato` pedia e a Tarefa 1 não
cobrava: o PATH do postinstall, as leituras do node e do navegador no perfil, a raiz de
`PLAYWRIGHT_BROWSERS_PATH`, as suites aninhadas do Playwright, o ambiente do `npm ci` e o
`configDefaults.exclude` do Vitest. A sétima dizia que a tabela "Fora das provas, como indício" não é
executada por nenhuma das 15 provas.

O `main` resolveu as sete na execução #4543, que entregou `medir_pendentes` e o aceite
`scripts/tests/test_revisor_pendente_ts.py` com um caso para cada. A ficha fechada não é reescrita
(#4991): a decisão mora na ficha DEV-2026-1096 e neste aceite, que roda os comandos da issue como
retrato histórico e trava o comportamento vivo nas linhas que o produzem, sem duplicar teste.

Este arquivo falha por `AssertionError` no `main` de antes (a ficha do reparo não existe) e passa
neste PR. Lê `docs/` e `scripts/`; não toca rede, banco, browser nem node.
"""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1096.md"
FICHA_AUDITADA = RAIZ / "docs/frentes/DEV-2026-270.md"
LEDGER = RAIZ / "docs/coordination/commitments/DEV-2026-1096.json"
REVISOR = RAIZ / "scripts/revisor.py"
TESTE_TS = RAIZ / "scripts/tests/test_revisor_pendente_ts.py"
ACEITE = "docs/tests/test_lacunas_4539.py"

# Os comandos da issue #4539, copiados como ela os publicou. A lacuna 3 nasceu sem comando; o dela
# mede a mesma ausência na Tarefa 1 (`allow file-read`, as regras do perfil). Eles medem a ficha
# fechada, que continua com as frases históricas; o aceite os roda e espera 1, como o #5020.
SED_TAREFA = r"sed -n '/### Tarefa 1/,/### Tarefa 2/p' docs/frentes/DEV-2026-270.md"
TESTES_DA_ISSUE = {
    1: r"""sed -n '/"provas": \[/,/^  \],/p' docs/frentes/DEV-2026-270.md | grep -q 'o teste falhou'""",
    2: rf"""{SED_TAREFA} | grep -q 'node_modules/.bin'""",
    3: rf"""{SED_TAREFA} | grep -q 'allow file-read'""",
    4: rf"""{SED_TAREFA} | grep -q 'PLAYWRIGHT_BROWSERS_PATH'""",
    5: rf"""{SED_TAREFA} | grep -q 'suites'""",
    6: rf"""{SED_TAREFA} | grep -q 'ambiente_minimo'""",
    7: rf"""{SED_TAREFA} | grep -q 'configDefaults'""",
}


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
    inicio = texto.find("## Lacunas da auditoria #4539")
    assert inicio >= 0, "a ficha do reparo não registra as lacunas da #4539"
    secao = texto[inicio:]
    marcador = f"- Lacuna {numero} ("
    inicio = secao.find(marcador)
    assert inicio >= 0, f"a ficha do reparo não separa a lacuna {numero}"
    fim = secao.find("\n- Lacuna ", inicio + 1)
    return " ".join(secao[inicio:fim if fim >= 0 else len(secao)].split())


def _rodar(comando: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", comando], cwd=RAIZ, capture_output=True, text=True, timeout=60)


def _marcador_de_pulo(no: ast.AST) -> bool:
    """O nó é `pytest.mark.skip` ou `pytest.mark.skipif` (com ou sem chamada).

    O caminho tem de ser o canônico `pytest.mark.skip` ou `pytest.mark.skipif`: um decorador alheio
    chamado `skip` ou `mark`, como `@auditoria.skip` ou uma classe `mark` local, não é marcador do
    pytest. Um alias de importação não é reconhecido aqui, mas o pulo de verdade cai na rodada."""
    alvo = no.func if isinstance(no, ast.Call) else no
    if not (isinstance(alvo, ast.Attribute) and alvo.attr in {"skip", "skipif"}):
        return False
    dono = alvo.value
    return (
        isinstance(dono, ast.Attribute)
        and dono.attr == "mark"
        and isinstance(dono.value, ast.Name)
        and dono.value.id == "pytest"
    )


def _importa_pytest(arvore: ast.Module) -> bool:
    """O módulo importa o `pytest` de verdade e não o sombreia no topo."""
    importado = sombreado = False
    for no in arvore.body:
        if isinstance(no, ast.Import):
            if any(alias.name == "pytest" and alias.asname in (None, "pytest") for alias in no.names):
                importado = True
        elif isinstance(no, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and no.name == "pytest":
            sombreado = True
        elif isinstance(no, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "pytest" for t in no.targets
        ):
            sombreado = True
    return importado and not sombreado


def _pede_pulo(fonte: str) -> bool:
    """A suíte pede pulo de verdade: `pytestmark` com `skip`/`skipif` ou um decorador `pytest.mark.skip*`.

    A leitura é pelo AST, não por expressão regular: um comentário que cita `@pytest.mark.skip` não
    muda a execução e não pode reprovar a prova, e um nome livre como `skip_db` numa fixture também
    não é marcador. Sem o `import pytest` de verdade, um `pytest` local não conta."""
    try:
        arvore = ast.parse(fonte)
    except (SyntaxError, ValueError) as exc:
        raise AssertionError(f"a suíte do pendente em TS não é Python válido: {exc}") from exc
    if not _importa_pytest(arvore):
        return False
    for no in ast.walk(arvore):
        if isinstance(no, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in no.targets):
            if _marcador_de_pulo(no.value):
                return True
        elif isinstance(no, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if any(_marcador_de_pulo(decorador) for decorador in no.decorator_list):
                return True
    return False


def _prova_viva(*ids: str) -> None:
    """Roda os testes do revisor que cobrem a lacuna: todos verdes, sem pulo nem afrouxamento.

    O `_texto` também é lido porque o caso 1 da revisão troca o conteúdo da suíte sem tocar no disco;
    o pulo de verdade é barrado pela própria rodada (`0 skipped`)."""
    assert not _pede_pulo(_texto(TESTE_TS)), "a suíte do pendente em TS pede pulo"
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-p", "no:django", "-p", "no:cacheprovider", "-q",
             *(f"scripts/tests/test_revisor_pendente_ts.py::{i}" for i in ids)],
            cwd=RAIZ, capture_output=True, text=True, timeout=180,
        )
    except subprocess.TimeoutExpired as exc:
        raise AssertionError(f"a prova viva {ids} passou de 180s") from exc
    assert proc.returncode == 0, (ids, proc.stdout[-1500:], proc.stderr[-1500:])
    saida = proc.stdout + proc.stderr
    assert not re.search(r"\b\d+ (failed|error|errors|skipped|xfailed|xpassed|deselected)\b", saida), (
        f"a prova viva {ids} não rodou tudo verde: {saida[-800:]}"
    )
    assert re.search(r"\b\d+ passed\b", saida), f"a prova viva {ids} não rodou teste nenhum"


def test_lacuna_1_o_json_do_vitest_e_o_browser_que_nao_abre_tem_prova():
    revisor, teste = _texto(REVISOR), _texto(TESTE_TS)
    assert 'if str(e.get("name", "")).endswith(f"/{alvo}")' in revisor, (
        "o Vitest deixou de casar a entrada do JSON pelo nome que termina em /<pendente>"
    )
    assert 'if any("browserType.launch" in m for _, msgs in testes for m in msgs):' in revisor, (
        "o navegador que não abre deixou de ser Indisponivel em vez de prova"
    )
    assert "def test_cada_caso_de_saida_tem_o_seu_motivo" in teste, "o caso do JSON sem o pendente não tem teste"
    assert "def test_o_navegador_que_nao_abriu_nao_prova_e_e_revisor_fora" in teste, (
        "o caso do browserType.launch não tem teste"
    )
    assert '"name": str(cwd / rel)' in teste, "o dublê não grava o nome do pendente no JSON do Vitest"
    assert 'caso(msg="browserType.launch: Executable doesn\'t exist at /x/chrome")' in teste, (
        "o dublê não devolve o browserType.launch"
    )

    auditada = " ".join(_texto(FICHA_AUDITADA).split())
    assert "Fora das provas, como indício" in auditada, "a ficha fechada perdeu o rótulo da tabela"
    _prova_viva(
        "test_cada_caso_de_saida_tem_o_seu_motivo",
        "test_o_navegador_que_nao_abriu_nao_prova_e_e_revisor_fora",
    )
    decisao = _decisao(1)
    for termo in ("indício", "#4543", "motivo", "#4991"):
        assert termo in decisao, f"a decisão da lacuna 1 não nomeia {termo}"


def test_lacuna_2_o_postinstall_tem_o_path_do_projeto():
    revisor, teste = _texto(REVISOR), _texto(TESTE_TS)
    assert (
        'caminho = f"{copia / alvo / \'node_modules/.bin\'}:{Path(node_da_maquina()).parent}:{env[\'PATH\']}"'
        in revisor
    ), "o postinstall perdeu o node_modules/.bin e a pasta do node na frente do PATH"
    assert 'proc = sob_perfil(copia / alvo, ["/bin/sh", "-c", depois], {**env, "PATH": caminho}, node=False)' in revisor, (
        "o postinstall deixou de rodar sob o perfil"
    )
    assert "def test_o_postinstall_roda_sob_o_perfil_logo_depois_do_npm_ci_com_o_path_do_projeto" in teste, (
        "o PATH do postinstall não tem teste"
    )
    assert 'assert set(caminho[:2]) == {str(m.copia / pasta / "node_modules/.bin"), str(m.node.parent)}' in teste, (
        "o teste não afirma as duas pastas na frente do PATH"
    )
    _prova_viva("test_o_postinstall_roda_sob_o_perfil_logo_depois_do_npm_ci_com_o_path_do_projeto")
    decisao = _decisao(2)
    for termo in ("PATH", "node_modules/.bin", "#4543"):
        assert termo in decisao, f"a decisão da lacuna 2 não nomeia {termo}"


def test_lacuna_3_o_perfil_leva_as_leituras_do_node_e_do_navegador():
    revisor, teste = _texto(REVISOR), _texto(TESTE_TS)
    assert (
        'ts["leituras"].append("(allow file-read-data " + " ".join(leitura_do_node(ts["node"])) + ")")'
        in revisor
    ), "o perfil perdeu a leitura do prefixo e das bibliotecas do node"
    assert (
        'perfil.write_text(perfil_sandbox(copia, None) + "".join(f"{x}\\n" for x in ts["leituras"]), encoding="utf-8")'
        in revisor
    ), "o perfil do pendente TS deixou de somar as leituras ao perfil base"
    assert "(allow file-read* file-read-data (subpath {_sbpl(nav)}))" in revisor, (
        "o perfil perdeu a leitura da pasta do navegador"
    )
    assert "def test_o_perfil_do_pendente_ts_leva_a_leitura_do_node_e_no_playwright_a_do_navegador" in teste, (
        "o perfil do pendente TS não tem teste"
    )
    assert 'assert "PERFIL-BASE" in texto and LEIT in texto and texto.index("PERFIL-BASE") < texto.index(LEIT)' in teste, (
        "o teste não afirma que a leitura do node entra depois do perfil base"
    )
    assert "assert str(mundo.navegador) in mundo.perfil() and LEIT in mundo.perfil()" in teste, (
        "o teste não afirma a leitura do navegador no perfil do Playwright"
    )
    _prova_viva("test_o_perfil_do_pendente_ts_leva_a_leitura_do_node_e_no_playwright_a_do_navegador")
    decisao = _decisao(3)
    for termo in ("perfil", "leitura_do_node", "navegador"):
        assert termo in decisao, f"a decisão da lacuna 3 não nomeia {termo}"


def test_lacuna_4_o_playwright_recebe_a_raiz_dos_browsers():
    revisor, teste = _texto(REVISOR), _texto(TESTE_TS)
    assert 'env["PLAYWRIGHT_BROWSERS_PATH"] = str(nav.parent)' in revisor, (
        "o Playwright recebe a pasta do Chromium em vez da raiz que o contém"
    )
    assert "# a raiz que contém chromium_headless_shell-<rev>, não a pasta dele" in teste, (
        "o teste perdeu a distinção entre a raiz e a pasta do Chromium"
    )
    assert '"PLAYWRIGHT_BROWSERS_PATH": str(m.navegador.parent)' in teste, (
        "o teste não afirma a raiz de PLAYWRIGHT_BROWSERS_PATH"
    )
    assert "def test_navegador_do_playwright_e_a_pasta_da_revisao_do_browsers_json" in teste, (
        "a pasta do Chromium pela revisão do browsers.json não tem teste"
    )
    _prova_viva(
        "test_playwright_comandos_ambiente_e_a_config_de_testdir_mais_funda",
        "test_navegador_do_playwright_e_a_pasta_da_revisao_do_browsers_json",
    )
    decisao = _decisao(4)
    for termo in ("raiz", "PLAYWRIGHT_BROWSERS_PATH", "Chromium"):
        assert termo in decisao, f"a decisão da lacuna 4 não nomeia {termo}"


def test_lacuna_5_as_specs_sao_lidas_em_suites_aninhadas():
    revisor, teste = _texto(REVISOR), _texto(TESTE_TS)
    for trecho in ('yield from suite.get("specs", [])', 'for filha in suite.get("suites", []):', "yield from specs(filha)"):
        assert trecho in revisor, f"a leitura das specs perdeu {trecho!r}"
    assert "def test_playwright_acha_a_spec_em_suites_de_suites_e_em_suites_rasas_pelo_rootdir" in teste, (
        "as suites aninhadas não têm teste"
    )
    assert '"suites": [{"title": "e", "specs": [feito]}]' in teste, (
        "o dublê não monta uma suite dentro de outra"
    )
    _prova_viva("test_playwright_acha_a_spec_em_suites_de_suites_e_em_suites_rasas_pelo_rootdir")
    decisao = _decisao(5)
    for termo in ("suites", "describe", "recurs"):
        assert termo in decisao, f"a decisão da lacuna 5 não nomeia {termo}"


def test_lacuna_6_o_npm_ci_roda_com_o_ambiente_minimo():
    revisor, teste = _texto(REVISOR), _texto(TESTE_TS)
    assert "proc = rodar(NPM_CI, cwd=copia / alvo, env=ambiente_minimo(pasta), timeout=LIMITE_PENDENTE)" in revisor, (
        "o npm ci fora do sandbox deixou de usar o ambiente_minimo"
    )
    assert "def test_o_npm_ci_nao_leva_segredo_do_ambiente" in teste, "o ambiente do npm ci não tem teste"
    assert (
        'assert env == revisor.ambiente_minimo(mundo.medicao) and "GH_TOKEN" not in env and "ghp_falso" not in env.values()'
        in teste
    ), "o teste não afirma que o npm ci não leva segredo do ambiente"
    _prova_viva("test_o_npm_ci_nao_leva_segredo_do_ambiente")
    decisao = _decisao(6)
    for termo in ("ambiente_minimo", "npm ci", "segredo"):
        assert termo in decisao, f"a decisão da lacuna 6 não nomeia {termo}"


def test_lacuna_7_o_exclude_nao_perde_o_padrao_do_vitest():
    teste = _texto(TESTE_TS)
    configs = sorted((RAIZ / "surfaces").glob("*/vitest.config.ts"))
    assert len(configs) == 12, "mudou o número de vitest.config.ts"
    for config in configs:
        texto = " ".join(config.read_text(encoding="utf-8").split())
        assert "exclude: [...configDefaults.exclude, ...pendente]" in texto, (
            f"{config.relative_to(RAIZ)} perdeu o padrão do Vitest no exclude"
        )
    assert "def test_vitest_exclui_o_pendente_em_cada_projeto_e_so_com_a_variavel_ele_volta" in teste, (
        "o exclude por projeto não tem teste"
    )
    assert "def test_status_nuxt_ganha_vitest_config_so_com_o_exclude_do_pendente" in teste, (
        "o exclude da status-nuxt não tem teste"
    )
    assert 'assert " ".join(lista.group(1).split()) == "...configDefaults.exclude, ...pendente"' in teste, (
        "o teste não exige o configDefaults no projeto sem exclude"
    )
    assert 'assert not re.search(r"\\bexclude:\\s*\\[\\s*\\.\\.\\.pendente", texto)' in teste, (
        "o teste não recusa o exclude só com ...pendente"
    )
    _prova_viva(
        "test_vitest_exclui_o_pendente_em_cada_projeto_e_so_com_a_variavel_ele_volta",
        "test_status_nuxt_ganha_vitest_config_so_com_o_exclude_do_pendente",
    )
    decisao = _decisao(7)
    for termo in ("configDefaults", "node_modules", "status-nuxt"):
        assert termo in decisao, f"a decisão da lacuna 7 não nomeia {termo}"


def test_as_sete_lacunas_ficam_como_retrato_historico():
    """A ficha fechada mantém as frases que a issue mediu; o aceite não as corrige (#4991)."""
    texto = _texto(FICHA_AUDITADA)
    assert "### Tarefa 1" in texto and "### Tarefa 2" in texto, "a Tarefa 1 da ficha fechada foi apagada"
    for numero, comando in TESTES_DA_ISSUE.items():
        proc = _rodar(comando)
        assert proc.returncode == 1, (
            numero,
            "o teste histórico da issue deveria sair 1 com a ficha fechada intacta",
            proc.returncode,
            proc.stdout[-800:],
        )
        assert proc.stderr.strip() == "", (numero, "o teste histórico falhou por exceção", proc.stderr[-800:])


def test_a_ficha_do_reparo_entra_fechada_e_o_compromisso_feito():
    ficha = _cabecalho(_texto(FICHA))
    assert ficha["id"] == "DEV-2026-1096"
    assert ficha["tipo"] == "reparo"
    assert ficha["estado"] == "FECHADA"
    assert ficha["trilho"] == "rapido"
    assert ficha["aceite"] == [ACEITE]
    assert len(ficha["tarefas"]) == 1
    tarefa = ficha["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    assert ACEITE in tarefa["pode_tocar"]

    ledger = json.loads(_texto(LEDGER))
    assert ledger["id"] == "DEV-2026-1096"
    assert ledger["estado"] == "FEITO"
    assert ledger["prova"].startswith("PR #"), "o compromisso FEITO cita o PR da prova"


def test_a_ficha_fechada_nao_e_reescrita():
    bruto = _texto(FICHA_AUDITADA)
    ficha = _cabecalho(bruto)
    assert ficha["estado"] == "FECHADA"
    assert len(ficha["provas"]) == 15, "a ficha fechada perdeu ou ganhou provas no reparo"
    assert ficha["tipo"] == "frente"
    assert "### Tarefa 1" in bruto and "### Tarefa 2" in bruto, "a Tarefa 1 da ficha fechada foi apagada"
    tarefa1 = bruto.split("### Tarefa 1", 1)[1].split("### Tarefa 2", 1)[0]
    assert "O aceite `scripts/tests/pendente_test_revisor_pendente_ts.py`" in tarefa1, (
        "a Tarefa 1 da ficha fechada perdeu o aceite que ela descreve"
    )
    assert "A trava da loja" in tarefa1, "a Tarefa 1 da ficha fechada perdeu um caso do contrato"
    texto = " ".join(bruto.split())
    assert "Fora das provas, como indício" in texto, "o rótulo da tabela de indícios foi reescrito"
    assert "o teste falhou" in texto, "a tabela de indícios da ficha fechada foi reescrita"
