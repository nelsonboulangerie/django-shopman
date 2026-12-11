"""Trava da lacuna #4613: a ficha DEV-2026-282 não manda rodar a data que não existe.

A auditoria do PR #4595 mediu a contradição na árvore 3bbb681b2e94: o contrato mandava o script recusar
``2026-02-30`` com ``datetime.fromisoformat``, mas o caso de formas válidas mandava as duas rodadas receberem
esse mesmo texto. O main já corrigiu a ficha em ``d11d475e7`` (PR #4595); este teste fica como trava da
coerência entre o contrato, o caso da ficha, a validação do script e o teste do relógio.
"""

import ast
import json
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-282.md"
FICHA_DA_FRENTE = RAIZ / "docs/frentes/DEV-2026-1030.md"
COMPROMISSO = RAIZ / "docs/coordination/commitments/DEV-2026-1030.json"
SCRIPT = RAIZ / "scripts/run_experience_compare.sh"
TESTE_DO_RELOGIO = RAIZ / "shopman/shop/tests/e2e/test_experience_compare_clock.py"
INSTANTE_INVALIDO = "2026-02-30T10:00:00-03:00"
ACEITE = "docs/tests/test_lacuna_4613.py"


def _texto(caminho: Path) -> str:
    return caminho.read_text(encoding="utf-8")


def _cabecalho(caminho: Path) -> dict:
    linhas = _texto(caminho).splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _caso_da_data_invalida() -> str:
    """O caso da ficha que contém o instante inválido, com as linhas de continuação."""
    blocos = re.split(r"\n(?=  - )", _texto(FICHA))
    return next((bloco for bloco in blocos if INSTANTE_INVALIDO in bloco), "")


def test_a_data_invalida_nao_esta_entre_as_formas_validas():
    caso = _caso_da_data_invalida()
    assert caso, "o caso de data inválida sumiu da ficha"
    assert "as duas rodadas" not in caso, caso


def test_o_caso_de_data_invalida_manda_o_script_sair_com_2():
    caso = _caso_da_data_invalida()
    assert "o script sai com 2" in caso, caso


def test_o_contrato_recusa_pelo_mesmo_parser_do_relogio():
    texto = " ".join(_texto(FICHA).split())
    assert "datetime.fromisoformat" in texto
    assert "não é data válida" in texto
    assert "recusa `2026-02-30`" in texto


def test_o_script_executa_a_validacao_da_data_invalida():
    linhas = [
        linha.strip()
        for linha in _texto(SCRIPT).splitlines()
        if "datetime.fromisoformat(sys.argv[1])" in linha
    ]
    assert linhas, "o script não usa datetime.fromisoformat"
    assert any(linha.startswith("|| !") for linha in linhas), linhas


def test_o_teste_do_relogio_cobre_a_recusa_da_data_invalida():
    arvore = ast.parse(_texto(TESTE_DO_RELOGIO))
    funcao = next(
        (no for no in arvore.body if isinstance(no, ast.FunctionDef) and no.name == "test_recusa_instante_invalido"),
        None,
    )
    assert funcao is not None, "o teste da recusa sumiu do arquivo do relógio"
    parametros = [
        ast.unparse(argumento)
        for decorador in funcao.decorator_list
        if isinstance(decorador, ast.Call) and ast.unparse(decorador.func).endswith("parametrize")
        for argumento in decorador.args
    ]
    assert any(INSTANTE_INVALIDO in parametro for parametro in parametros), parametros


def test_o_script_e_o_teste_do_relogio_cobrem_a_data_invalida():
    test_o_script_executa_a_validacao_da_data_invalida()
    test_o_teste_do_relogio_cobre_a_recusa_da_data_invalida()


def test_a_frente_registra_a_lacuna_ja_resolvida():
    assert FICHA_DA_FRENTE.is_file(), "a ficha DEV-2026-1030 registra a verificação da lacuna #4613"
    assert COMPROMISSO.is_file(), "o compromisso DEV-2026-1030 registra a verificação da lacuna #4613"
    cabecalho = _cabecalho(FICHA_DA_FRENTE)
    assert cabecalho["id"] == "DEV-2026-1030"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["aceite"] == [ACEITE]
    assert len(cabecalho["tarefas"]) == 1
    tarefa = cabecalho["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    assert ACEITE in tarefa["pode_tocar"]
    compromisso = json.loads(_texto(COMPROMISSO))
    assert compromisso["estado"] == "FEITO"
    assert "#4613" in compromisso["prova"]
    assert "d11d475e7" in compromisso["prova"]
