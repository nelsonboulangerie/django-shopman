"""Trava da lacuna #4613: a ficha DEV-2026-282 não manda rodar a data que não existe.

A auditoria do PR #4595 mediu a contradição na árvore 3bbb681b2e94: o contrato mandava o script recusar
``2026-02-30`` com ``datetime.fromisoformat``, mas o caso de formas válidas mandava as duas rodadas receberem
esse mesmo texto. O main já corrigiu a ficha em ``d11d475e7`` (PR #4595); este teste fica como trava da
coerência da ficha e do registro desta frente. A validação do script e a cobertura do teste do relógio são as
provas 3 e 4 da ficha DEV-2026-1030, e o teste real da recusa já roda no arquivo do relógio.
"""

import json
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-282.md"
FICHA_DA_FRENTE = RAIZ / "docs/frentes/DEV-2026-1030.md"
COMPROMISSO = RAIZ / "docs/coordination/commitments/DEV-2026-1030.json"
INSTANTE_INVALIDO = "2026-02-30T10:00:00-03:00"
ACEITE = "docs/tests/test_lacuna_4613.py"
PR_DA_PROVA = "PR #4927"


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
    prova = compromisso["prova"]
    assert prova.startswith("Verificação no origin/main ae3c38c0d:")
    assert "Issue #4613 fechada com a prova" in prova
    assert PR_DA_PROVA in prova
    assert ACEITE in prova
