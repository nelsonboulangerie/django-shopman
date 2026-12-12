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
import html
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
# Os casos que o `## Contrato` da DEV-2026-284 nomeia hoje; nenhum outro pode entrar.
NOMES_DO_CONTRATO = frozenset({
    "test_canonical_docs_step_runs_the_script_tests_in_parallel",
    "test_check_orchestrator_units",
    "test_dateutil_segue_travado_porque_o_botocore_exige",
    "test_dateutil_travado_a_partir_da_3",
    "test_entrada_torta_reprova_por_assercao",
    "test_scripts_tests_na_fila",
    "test_travas_do_dependabot",
    "test_vigia_maquina",
})
# As duas únicas linhas do `## Contrato` que podem falar do erpbrasil: o "Nada do erpbrasil"
# e a entrada `erpbrasil.*` do Dependabot que fica como está (sem as pontas).
LINHAS_COM_ERPBASIL = (
    '`EXERCISES = (".github/dependabot.yml", "constraints.txt")`. Nada do erpbrasil.',
    "- `.github/dependabot.yml`, só o `ignore` da seção do pip e o comentário acima dele: a entrada `erpbrasil.*` e o",
)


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


def _sem_marcacao(texto: str) -> str:
    """O que o leitor vê: sem comentário nem tag HTML, com as entidades resolvidas."""
    sem_comentarios = re.sub(r"<!--.*?-->", "", texto, flags=re.DOTALL)
    # Tag de verdade começa com letra ou `/`; o `<` de `<3` e de `<2.10` fica como está.
    sem_tags = re.sub(r"</?[A-Za-z][^>]*>", "", sem_comentarios)
    return html.unescape(sem_tags)


def _chave_da_linha(linha: str) -> str:
    """A linha em letras e números minúsculos: marca, conector e pontuação não partem a palavra."""
    return re.sub(r"[^a-z0-9]", "", linha.lower())


def _tokens_de_teste(texto: str) -> set[str]:
    """Cada identificador de teste que o texto nomeia, a partir de cada `test_`."""
    achados = set()
    for achado in re.finditer(r"test_", texto):
        resto = texto[achado.start():]
        token = ""
        for fim in range(1, len(resto) + 1):
            if not resto[:fim].isidentifier():
                break
            token = resto[:fim]
        achados.add(token)
    return achados


def test_lacuna_1_a_ficha_nao_promete_trava_do_erpbrasil_sem_fixar_as_versoes():
    texto = _texto(FICHA)
    # Os dois casos que a auditoria viu nascerem aceitando listas sem fixar as versões.
    assert "test_as_tres_travas_medidas" not in texto
    assert "test_erpbrasil_tem_grupo_proprio" not in texto
    contrato = texto.split("## Contrato", 1)[1].split("## Constituição", 1)[0]
    # O contrato é fechado: ele lista os casos que existem, e nenhum caso novo pode voltar.
    # Nome de teste tem de ser ASCII e estar na lista fechada. A palavra erpbrasil só aparece
    # nas duas linhas exatas de hoje, comparadas como o leitor as vê (entidades HTML,
    # comentários e tags resolvidos). A trava inteira segue fora, na #3700.
    visivel = _sem_marcacao(contrato)
    nomes = _tokens_de_teste(visivel)
    fora_do_ascii = sorted(nome for nome in nomes if not nome.isascii())
    assert not fora_do_ascii, f"o contrato nomeia caso com caractere fora do ASCII: {fora_do_ascii}"
    assert nomes <= NOMES_DO_CONTRATO, (
        f"o contrato promete um caso novo: {sorted(nomes - NOMES_DO_CONTRATO)}"
    )
    linhas = [
        linha.strip() for linha in visivel.splitlines()
        if "erpbrasil" in _chave_da_linha(linha)
    ]
    assert linhas == list(LINHAS_COM_ERPBASIL), (
        f"o contrato voltou a falar do erpbrasil fora das duas linhas de hoje: {linhas}"
    )
    # O contrato atual trava só o dateutil, com a faixa exata que o aceite cobra.
    assert '{"dependency-name": "python-dateutil", "versions": [">=3.0.0"]}' in contrato
    assert "Nada do erpbrasil" in contrato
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
