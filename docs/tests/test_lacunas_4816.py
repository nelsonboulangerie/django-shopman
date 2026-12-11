"""Aceite do reparo das quatro lacunas da auditoria #4816 na ficha DEV-2026-304.

A auditoria do PR #4808 publicou três lacunas no corpo da #4816 e uma quarta em comentário da
mesma issue. A lacuna 1 muda a copy da recusa de vitrine externa não configurada, que hoje diz o
que aconteceu e para; a 2 já está resolvida no main e vira trava; a 3 amplia o `pode_tocar` da
tarefa de execução para os seis registros que os portões derivam; a 4 trava os dois lados do
`BoolOp` e do `IfExp` no guarda O1.

No `main` de antes (90fd4e3c3) este arquivo falha por `AssertionError` porque a seção de
decisões, a frase com saída, os seis registros e os casos do guarda ainda não existem. No PR,
passa. As travas leem a tabela por AST e os testes por função, não por texto solto: comentário não
satisfaz o aceite.

Não toca Django, banco nem rede: lê as fichas e os testes citados.
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-304.md"
FICHA_DO_REPARO = RAIZ / "docs/frentes/DEV-2026-1056.md"
COMPROMISSO = RAIZ / "docs/coordination/commitments/DEV-2026-1056.json"
CATALOGO = RAIZ / "shopman/backstage/services/catalog.py"
TESTE_O1 = RAIZ / "shopman/backstage/tests/test_o1_recusa_honesta.py"
GUARDA = RAIZ / "scripts/tests/test_constitution_guards.py"
FIXTURES = RAIZ / "docs/tests/fixtures"
RECORTES = {
    "docs/frentes/DEV-2026-304.md": "ficha.txt",
    "shopman/backstage/services/catalog.py": "catalog.txt",
    "scripts/tests/test_constitution_guards.py": "guarda.txt",
}
FRASE = (
    "Mudança aplicada, mas este canal não tem vitrine externa configurada. "
    "Peça ao suporte técnico para configurar a vitrine externa."
)
REGISTROS = (
    "docs/architecture/orchestrator-units.json",
    "docs/architecture/orchestrator-inventory.json",
    "docs/architecture/orchestrator-unit.schema.json",
    "docs/architecture/orchestrator-instance-debt.json",
    "scripts/test-shard-weights.json",
    "scripts/test-cost-baseline.json",
)
# (número, origem na issue, fragmentos que a decisão precisa ter)
LACUNAS = (
    (1, "corpo, linha 148", ("Peça ao suporte técnico para configurar a vitrine externa",)),
    (2, "corpo, linha 175", ("test_o1_recusa_honesta.py", "aceite")),
    (3, "corpo, linha 34", ("pode_tocar", "test-shard-weights.json", "test-cost-baseline.json")),
    (4, "comentário, linha 155", ("BoolOp", "todos os operandos", "IfExp", "dois ramos")),
)
TABELA = "_RECONCILE_REFUSALS"
CODIGO = "PROJECTION_BACKEND_NOT_CONFIGURED"
def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _decisao(texto: str, numero: int) -> str:
    """O trecho da decisão da lacuna ``numero``, até a próxima lacuna."""
    marcador = f"- Lacuna {numero} ("
    inicio = texto.find(marcador)
    assert inicio >= 0, f"a ficha não separa a lacuna {numero}"
    fim = texto.find("\n- Lacuna ", inicio + 1)
    return " ".join(texto[inicio:fim if fim >= 0 else len(texto)].split())


def _frase_da_tabela(texto: str) -> str | None:
    """O valor da entrada no dict ``_RECONCILE_REFUSALS``, lido por AST: comentário não conta."""
    for node in ast.parse(texto).body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        alvo = node.targets[0]
        if isinstance(alvo, ast.Name) and alvo.id == TABELA:
            valores = ast.literal_eval(node.value)
            return valores.get(CODIGO)
    return None


def _funcoes(texto: str) -> dict[str, str]:
    """Nome -> fonte da função, para conferir o que o teste executa, não o que ele comenta."""
    arvore = ast.parse(texto)
    return {
        node.name: ast.get_source_segment(texto, node) or ""
        for node in ast.walk(arvore) if isinstance(node, ast.FunctionDef)
    }


def test_lacuna_1_a_recusa_diz_o_que_resolve():
    assert _frase_da_tabela(_texto(CATALOGO)) == FRASE, "o código não diz o que resolve na vitrine externa"
    assert f'"{FRASE}"' in _texto(FICHA), "a ficha não repete a frase que o código usa"


def test_lacuna_2_o_aceite_trava_a_recusa_honesta():
    aceite = _cabecalho(_texto(FICHA))["aceite"]
    assert "shopman/backstage/tests/test_o1_recusa_honesta.py" in aceite
    funcoes = _funcoes(_texto(TESTE_O1))
    esperado = {
        "test_500_fora_de_view_drf_fala_json_em_api": ("handler500", "UNAVAILABLE_DETAIL"),
        "test_geocoding_sem_chave_fala_portugues_com_saida": ("reverse_geocode", "GeocodingError"),
        "test_catalog_error_do_core_sai_traduzido_por_codigo": ("_reconcile_if_projected", "CatalogError"),
    }
    for nome, marcas in esperado.items():
        fonte = funcoes.get(nome, "")
        assert _tem_asserção_comparativa(fonte), f"o aceite não compara valores em {nome}"
        if nome != "test_500_fora_de_view_drf_fala_json_em_api":
            assert "pytest.raises" in fonte, f"o aceite não exercita a exceção em {nome}"
        for marca in marcas:
            assert marca in fonte, f"o aceite não prova {marca} em {nome}"


def test_lacuna_3_a_tarefa_de_execucao_tem_os_seis_registros():
    tarefas = _cabecalho(_texto(FICHA))["tarefas"]
    execucao = next(t for t in tarefas if t["papel"] == "execucao")
    faltam = sorted(set(REGISTROS) - set(execucao["pode_tocar"]))
    assert not faltam, f"a tarefa 2 não autoriza {faltam}"


def test_lacuna_4_o_guarda_ve_os_dois_lados():
    ficha = _texto(FICHA)
    assert "todos os operandos" in ficha, "a ficha não diz que o BoolOp é lido inteiro"
    assert "dois ramos" in ficha, "a ficha não diz que o IfExp é lido inteiro"
    fonte = _funcoes(_texto(GUARDA)).get("test_generic_exception_text_behind_fallback_or_conditional_fails", "")
    assert 'assert _refusal(com_or_depois) == ["exception_text"]' in fonte, (
        "o teste não exige exception_text no segundo operando do BoolOp"
    )
    assert 'assert _refusal(com_if_no_corpo) == ["exception_text"]' in fonte, (
        "o teste não exige exception_text no ramo body do IfExp"
    )


def test_as_quatro_decisoes_estao_na_ficha():
    texto = _texto(FICHA)
    assert "## Decisões da auditoria #4816" in texto, "a ficha não registra a decisão da auditoria"
    for numero, origem, fragmentos in LACUNAS:
        trecho = _decisao(texto, numero)
        assert f"Lacuna {numero} ({origem})" in trecho, f"a ficha não separa a lacuna {numero}"
        for fragmento in fragmentos:
            assert fragmento in trecho, f"a lacuna {numero} não decide {fragmento!r}"


def test_a_ficha_do_reparo_e_o_compromisso_estao_fechados():
    cabecalho = _cabecalho(_texto(FICHA_DO_REPARO))
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["aceite"] == ["docs/tests/test_lacunas_4816.py"]
    compromisso = json.loads(_texto(COMPROMISSO))
    assert compromisso["estado"] == "FEITO"
    assert "#4816" in compromisso["prova"]


def _tem_asserção_comparativa(fonte: str) -> bool:
    """A função tem um ``assert`` que compara valores; ``assert True`` não conta."""
    return any(
        isinstance(node, ast.Assert) and isinstance(node.test, ast.Compare)
        for node in ast.walk(ast.parse(fonte))
    )


def _conteudo_base(ref: str, caminho: str, alternativa: str = "") -> str:
    """O arquivo no commit ``ref``; sem git (a cópia do revisor), o recorte versionado sob ``fixtures/<ref>/``."""
    proc = subprocess.run(["git", "show", f"{ref}:{caminho}"], capture_output=True, text=True)
    if proc.returncode == 0:
        return proc.stdout
    recorte = FIXTURES / ref / RECORTES.get(caminho, Path(caminho).name)
    return recorte.read_text(encoding="utf-8") if recorte.is_file() else alternativa


def test_o_estado_base_de_90fd4e3c3_e_rejeitado(monkeypatch):
    """O controle negativo: lê o commit 90fd4e3c3 e o aceite reprova as quatro lacunas daquele estado."""
    base = "90fd4e3c3"
    ficha = _conteudo_base(base, "docs/frentes/DEV-2026-304.md")
    catalogo = _conteudo_base(base, "shopman/backstage/services/catalog.py")
    guarda = _conteudo_base(base, "scripts/tests/test_constitution_guards.py")
    modulo = sys.modules[__name__]
    conteudos = {modulo.FICHA: ficha, modulo.CATALOGO: catalogo, modulo.GUARDA: guarda}
    monkeypatch.setattr(modulo, "_texto", lambda caminho: conteudos[caminho])
    for teste in (
        test_lacuna_1_a_recusa_diz_o_que_resolve,
        test_lacuna_3_a_tarefa_de_execucao_tem_os_seis_registros,
        test_lacuna_4_o_guarda_ve_os_dois_lados,
        test_as_quatro_decisoes_estao_na_ficha,
    ):
        with pytest.raises(AssertionError):
            teste()
