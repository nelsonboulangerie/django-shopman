"""Aceite do reparo das lacunas da auditoria #4666 na ficha DEV-2026-284.

A auditoria do PR #4632 (árvore 6149c3284) mediu duas lacunas na ficha:

1. o contrato prometia cinco casos que travavam listas de versões do erpbrasil, mas as listas
   aceitavam qualquer versão exata e as versões incompatíveis (1.8.1, 1.9.0 e 3.3.0 a 3.3.3)
   não ficavam travadas, então voltariam pelo Dependabot;
2. as provas eram greps estáticos e nenhuma consultava a exigência instalada que decide a
   trava, embora seja ela que diz qual versão precisa ficar de fora.

A emenda de 09/12 (PR #4686) tirou o erpbrasil da frente e registrou os fatos de rede como
evidência. Este aceite falha por AssertionError no main de antes, onde a prova offline do motivo
não existe, e passa no PR, onde a ficha DEV-2026-284 tem a prova 7 que roda o aceite do dateutil
e lê a exigência do botocore instalado.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import re
import subprocess
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-284.md"
ACEITE_DO_DATEUTIL = RAIZ / "scripts/tests/test_travas_do_dependabot.py"
FICHA_DA_FRENTE = RAIZ / "docs/frentes/DEV-2026-1037.md"
COMPROMISSO_DA_FRENTE = RAIZ / "docs/coordination/commitments/DEV-2026-1037.json"
ACEITE = "docs/tests/test_lacuna_4666.py"
TESTE_DA_TRAVA = "test_dateutil_segue_travado_porque_o_botocore_exige"
CONTRATO_DA_284 = """- `scripts/tests/test_travas_do_dependabot.py` (o aceite; a tarefa 1 o reescreve inteiro como
  `scripts/tests/pendente_test_travas_do_dependabot.py`, a tarefa 2 o entrega com `git mv`, byte a byte). Sem
  Django e sem rede (`-p no:django`). Docstring em português que cita a #3891. Declara no nível do módulo
  `EXERCISES = (".github/dependabot.yml", "constraints.txt")`. Nada do erpbrasil.
  - Uma função `travas_do_pip(dado)` recebe o YAML já lido (`yaml.safe_load`) e devolve a lista do `ignore` da única
    entrada de `updates` com `package-ecosystem: pip` e `directory: /`. Reprova por `AssertionError`, nunca
    `AttributeError` nem `KeyError`: `updates` ausente ou que não é lista; entrada de `updates` que não é mapa;
    nenhuma ou mais de uma entrada pip da raiz; `ignore` que não é lista; entrada do `ignore` que não é mapa;
    raiz do YAML que não é mapa (`None`, lista, texto, número, booleano).
    `ignore` ausente vale lista vazia.
  - `test_dateutil_travado_a_partir_da_3`: no `.github/dependabot.yml` do checkout, exatamente uma entrada do
    `ignore` do pip tem `dependency-name: python-dateutil`, e ela é igual a
    `{"dependency-name": "python-dateutil", "versions": [">=3.0.0"]}`. Com o `main`, falha por `AssertionError`.
  - `test_entrada_torta_reprova_por_assercao`: `travas_do_pip` levanta `AssertionError` (`pytest.raises`) para
    cada um destes: `None`, `[]`, `"texto"`, `1`, `True`, `{}`, `{"updates": None}`, `{"updates": [None]}`, `{"updates": ["pip"]}`,
    `{"updates": [{"package-ecosystem": "pip", "directory": "/"}, None]}` (a entrada pip válida seguida de uma
    que não é mapa), `{"updates": []}`, duas entradas pip da raiz, `{"updates": [{"package-ecosystem": "pip", "directory": "/",
    "ignore": None}]}` e o mesmo com `"ignore": [None]` e `"ignore": ["python-dateutil"]`; e devolve `[]` para a
    entrada pip da raiz sem `ignore`. Passa com o `main`.
  - `test_dateutil_segue_travado_porque_o_botocore_exige`: o `constraints.txt` fixa `python-dateutil` numa 2.x
    (linha `nome==versão`, nome em minúsculas, `packaging.version.Version`); a exigência de `python-dateutil` sem
    `marker` em `importlib.metadata.requires("botocore")` aparece uma vez e tem o teto exatamente em `3.0.0`: algum
    item do `req.specifier` com operador `<` e `Version(item.version) == Version("3.0.0")`. Teto em outra versão
    (`<4`, `<2.10`) ou só `!=3.0.0` reprova: a trava começa na primeira versão recusada, e ela mudou. A mensagem dessa asserção começa por `Trava sem motivo:` e diz que a trava do `python-dateutil` passa à
    primeira versão que o `botocore` recusa, ou sai se ele não recusar nenhuma. Passa com o `main`.
  - Nenhum outro caso.
- `.github/dependabot.yml`, só o `ignore` da seção do pip e o comentário acima dele: a entrada `erpbrasil.*` e o
  comentário dela ficam como estão; depois dela entram as linhas
  `      - dependency-name: "python-dateutil"` e `        versions: [">=3.0.0"]`; o comentário diz o choque medido
  (o `botocore`, que o `django-storages[s3]` puxa, exige `python-dateutil<3`; a 4.0 não instala), a #3891, e que
  `scripts/tests/test_travas_do_dependabot.py` reprova quando o motivo some. Nenhum travessão. Nada mais muda.
- `.github/workflows/runtime-gate.yml`: `scripts/tests/test_travas_do_dependabot.py` entra na linha de pytest do
  passo "Canonical go-live docs have no drift", entre `scripts/tests/test_scripts_tests_na_fila.py` e
  `scripts/tests/test_vigia_maquina.py`. Nada mais muda.
- Um teste existente muda, e só nisto: `scripts/tests/test_check_orchestrator_units.py`,
  `test_canonical_docs_step_runs_the_script_tests_in_parallel`, trava palavra por palavra essa linha (prova 6); na
  tupla de nomes dele, `"travas_do_dependabot"` entra entre `"scripts_tests_na_fila"` e `"vigia_maquina"` (como
  fizeram a DEV-2026-218 e a DEV-2026-221). Nenhum outro teste existente muda; nada fora do `pode_tocar`."""


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(caminho: Path) -> dict:
    linhas = _texto(caminho).splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _prova_do_dateutil() -> dict | None:
    """A prova da ficha DEV-2026-284 que roda o aceite do dateutil, se ela existe."""
    for prova in _cabecalho(FICHA)["provas"]:
        comando = prova.get("comando", "")
        # A prova 7 executa o pytest com o python da árvore; a prova 4 só cita a linha
        # do workflow dentro de um `-c`, e por isso não pode ser confundida com ela.
        if '"$PY" -m pytest' in comando and "test_travas_do_dependabot.py" in comando:
            return prova
    return None


def test_lacuna_1_a_ficha_nao_promete_trava_do_erpbrasil_sem_fixar_as_versoes():
    texto = _texto(FICHA)
    # Os dois casos que a auditoria viu nascerem aceitando listas sem fixar as versões.
    assert "test_as_tres_travas_medidas" not in texto
    assert "test_erpbrasil_tem_grupo_proprio" not in texto
    contrato = texto.split("## Contrato", 1)[1].split("## Constituição", 1)[0]
    # O contrato é fechado: ele não muda, e a trava fraca do erpbrasil não volta sob nome
    # novo, nem com marca, entidade HTML ou comentário. O texto exato de hoje é a trava.
    assert contrato.strip() == CONTRATO_DA_284, (
        "o contrato da DEV-2026-284 mudou; a trava fraca do erpbrasil não pode voltar"
    )
    # O que ficou de fora tem issue própria: a trava inteira do erpbrasil segue na #3700.
    fora = texto.split("## Fora desta frente", 1)[1]
    assert "#3700" in fora
    assert "erpbrasil" in fora


def test_lacuna_2_a_prova_do_motivo_consulta_a_exigencia_instalada():
    prova = _prova_do_dateutil()
    assert prova is not None, "a ficha não tem prova que rode o aceite do dateutil"
    comando = prova["comando"]
    for rede in ("pip install", "pip download", "curl ", "wget "):
        assert rede not in comando, f"a prova do motivo usa rede: {rede}"
    texto = " ".join(_texto(FICHA).split())
    frases = re.split(r"(?<=[.!?])\s+", texto)
    rede = [frase for frase in frases if "fatos de rede" in frase.lower()]
    assert rede, "a ficha não declara os fatos de rede"
    assert any(
        "evidência" in frase
        and "não são evidência" not in frase
        and "não é evidência" not in frase
        for frase in rede
    ), "a ficha não declara os fatos de rede como evidência"
    assert "provas" in texto and ("repositório" in texto or "repo" in texto)
    proc = subprocess.run(["bash", "-c", comando], cwd=RAIZ, capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, (proc.stdout + proc.stderr)[-2000:]


def test_a_prova_do_dateutil_e_a_setima():
    prova = _prova_do_dateutil()
    assert prova is not None, "a ficha não tem prova que rode o aceite do dateutil"
    assert _cabecalho(FICHA)["provas"].index(prova) == 6, "a prova 7 é a que executa o aceite do dateutil"


def test_o_aceite_do_dateutil_le_a_exigencia_instalada():
    fonte = _texto(ACEITE_DO_DATEUTIL)
    try:
        arvore = ast.parse(fonte)
    except SyntaxError as exc:
        raise AssertionError(f"o aceite do dateutil não é Python válido: {exc}") from exc
    testes = {no.name: no for no in ast.walk(arvore) if isinstance(no, ast.FunctionDef)}
    alvo = testes.get(TESTE_DA_TRAVA)
    assert alvo is not None, f"o aceite do dateutil não tem {TESTE_DA_TRAVA}"
    # A chamada precisa estar dentro do teste, não só citada numa docstring.
    chamadas = [
        no for no in ast.walk(alvo)
        if isinstance(no, ast.Call) and isinstance(no.func, ast.Name) and no.func.id == "requires"
    ]
    assert any(
        chamada.args and isinstance(chamada.args[0], ast.Constant) and chamada.args[0].value == "botocore"
        for chamada in chamadas
    ), "o teste da trava não chama requires('botocore')"
    versoes = [
        no for no in ast.walk(alvo)
        if isinstance(no, ast.Call)
        and (
            (isinstance(no.func, ast.Name) and no.func.id == "Version")
            or (isinstance(no.func, ast.Attribute) and no.func.attr == "Version")
        )
    ]
    assert any(
        chamada.args and isinstance(chamada.args[0], ast.Constant) and chamada.args[0].value == "3.0.0"
        for chamada in versoes
    ), "o teste da trava não compara o teto com 3.0.0"


def test_o_aceite_do_dateutil_reprova_quando_o_teto_muda(monkeypatch):
    """Se a exigência instalada deixar de ser o 3.0.0, o teste da trava reprova pelo motivo."""
    spec = importlib.util.spec_from_file_location("aceite_dateutil_284", ACEITE_DO_DATEUTIL)
    assert spec is not None and spec.loader is not None
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    monkeypatch.setattr(
        modulo,
        "requires",
        lambda nome: ["python-dateutil<4.0,>=2.1"] if nome == "botocore" else [],
    )
    with pytest.raises(AssertionError, match="Trava sem motivo"):
        getattr(modulo, TESTE_DA_TRAVA)()


def test_a_frente_registra_as_lacunas_resolvidas():
    assert FICHA_DA_FRENTE.is_file(), "a ficha DEV-2026-1037 registra a verificação das lacunas #4666"
    cabecalho = _cabecalho(FICHA_DA_FRENTE)
    assert cabecalho["id"] == "DEV-2026-1037"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["aceite"] == [ACEITE]
    assert len(cabecalho["tarefas"]) == 1
    tarefa = cabecalho["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    assert ACEITE in tarefa["pode_tocar"]


def test_o_compromisso_da_frente_esta_feito():
    """O contrato da ficha manda o compromisso FEITO, com a prova do PR; o aceite lê o registro."""
    registro = json.loads(_texto(COMPROMISSO_DA_FRENTE))
    assert registro["id"] == "DEV-2026-1037"
    assert registro["estado"] == "FEITO"
    assert "#4937" in registro["prova"]
