"""Trava da lacuna #4613: a ficha DEV-2026-282 não manda rodar a data que não existe.

A auditoria do PR #4595 mediu a contradição na árvore 3bbb681b2e94: o contrato mandava o script recusar
``2026-02-30`` com ``datetime.fromisoformat``, mas o caso de formas válidas mandava as duas rodadas receberem
esse mesmo texto. O main já corrigiu a ficha em ``d11d475e7`` (PR #4595); este teste fica como trava da
coerência entre o contrato, o caso da ficha, a validação do script e o teste do relógio.
"""

from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-282.md"
FICHA_DA_FRENTE = RAIZ / "docs/frentes/DEV-2026-1030.md"
SCRIPT = RAIZ / "scripts/run_experience_compare.sh"
TESTE_DO_RELOGIO = RAIZ / "shopman/shop/tests/e2e/test_experience_compare_clock.py"
INSTANTE_INVALIDO = "2026-02-30T10:00:00-03:00"


def _linhas_da_data_invalida() -> list[str]:
    return [linha for linha in FICHA.read_text(encoding="utf-8").splitlines() if INSTANTE_INVALIDO in linha]


def test_a_data_invalida_nao_esta_entre_as_formas_validas():
    linhas = _linhas_da_data_invalida()
    assert linhas, "o caso de data inválida sumiu da ficha"
    assert all("as duas rodadas" not in linha for linha in linhas), linhas


def test_o_caso_de_data_invalida_manda_o_script_sair_com_2():
    linhas = _linhas_da_data_invalida()
    assert any("o script sai com 2" in linha for linha in linhas), linhas


def test_o_contrato_recusa_pelo_mesmo_parser_do_relogio():
    texto = " ".join(FICHA.read_text(encoding="utf-8").split())
    assert "datetime.fromisoformat" in texto
    assert "não é data válida" in texto
    assert "recusa `2026-02-30`" in texto


def test_o_script_e_o_teste_do_relogio_cobrem_a_data_invalida():
    assert "datetime.fromisoformat(sys.argv[1])" in SCRIPT.read_text(encoding="utf-8")
    assert INSTANTE_INVALIDO in TESTE_DO_RELOGIO.read_text(encoding="utf-8")


def test_a_frente_registra_a_lacuna_ja_resolvida():
    assert FICHA_DA_FRENTE.is_file(), "a ficha DEV-2026-1030 registra a verificação da lacuna #4613"
    texto = " ".join(FICHA_DA_FRENTE.read_text(encoding="utf-8").split())
    assert "#4613" in texto
    assert "d11d475e7" in texto
    assert "já estava corrigida" in texto or "já foi corrigida" in texto
