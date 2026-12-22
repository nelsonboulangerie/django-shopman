"""Aceite da DEV-2026-1521: a porta de entrada só sai da lista de quem decide o aviso se não levanta.

Mora num arquivo à parte porque a prova vermelho-verde roda este arquivo contra o main de antes, e a
regra que ele testa (``_decidem_o_aviso``) vive em ``test_aviso_se_prova_pelo_banco``.
"""

from __future__ import annotations

from shopman.shop.tests.test_aviso_se_prova_pelo_banco import _decidem_o_aviso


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
