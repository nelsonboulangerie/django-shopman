"""Aceite das DEV-2026-1521 e 1523: só o try sem else, sem finally e sem raise sai da lista (regra em outro arquivo)."""

from __future__ import annotations

from shopman.shop.tests.test_aviso_se_prova_pelo_banco import _REPO, _decidem_o_aviso


def test_a_porta_de_entrada_que_nunca_levanta_sai_e_o_resto_fica():
    fonte = (
        "def abre():\n    alert_adapter.create()\n"
        "def porta():\n    'Doc.'\n    try:\n        abre()\n    except Exception:\n        pass\n"
        "def parcial():\n    try:\n        abre()\n    except ValueError:\n        pass\n"
        "def fora():\n    x = 1\n    try:\n        abre()\n    except Exception:\n        pass\n"
        "def _privada():\n    abre()\n"
        "def le():\n    alert_adapter.open_pk()\n"
        "def relanca_nu():\n    try:\n        abre()\n    except Exception:\n        log()\n        raise\n"
        "def relanca_de():\n    try:\n        abre()\n    except Exception as e:\n        raise RuntimeError('x') from e\n"
        "def relanca_fundo():\n    try:\n        abre()\n    except Exception:\n        if ok:\n            raise\n"
        "def final_levanta():\n    try:\n        abre()\n    except Exception:\n        pass\n    finally:\n        raise\n"
    )
    assert _decidem_o_aviso(fonte) == {
        "abre", "parcial", "fora", "relanca_nu", "relanca_de", "relanca_fundo", "final_levanta",
    }


def test_else_e_finally_deixam_o_try_na_lista_e_so_o_try_com_log_sai():
    fonte = (
        "def abre():\n    alert_adapter.create()\n"
        "def else_levanta():\n    try:\n        abre()\n    except Exception:\n        log()\n"
        "    else:\n        raise RuntimeError()\n"
        "def else_sem_raise():\n    try:\n        abre()\n    except Exception:\n        log()\n"
        "    else:\n        log()\n"
        "def com_finally():\n    try:\n        abre()\n    except Exception:\n        log()\n"
        "    finally:\n        log()\n"
        "def so_log():\n    try:\n        abre()\n    except Exception:\n        log()\n"
        "def nu_com_log():\n    try:\n        abre()\n    except:\n        log()\n"
    )
    assert _decidem_o_aviso(fonte) == {"abre", "else_levanta", "else_sem_raise", "com_finally"}


def test_observe_webhook_response_continua_fora_da_lista():
    fonte = (_REPO / "shopman/shop/services/observability.py").read_text(encoding="utf-8")
    assert "observe_webhook_response" not in _decidem_o_aviso(fonte)
