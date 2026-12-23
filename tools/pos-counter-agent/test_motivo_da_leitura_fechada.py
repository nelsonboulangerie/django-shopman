"""A medição da gaveta diz o motivo do leitor quando falta a leitura com a gaveta fechada (#5700, DEV-2026-1547).

No `/drawer/calibrate`, se o passo fechada não trazia byte válido do pino, o passo aberta dizia que o pino
"responde igual", e a pessoa ia procurar defeito no sensor em vez de na leitura. Aqui a impressora de
verdade (um pty) responde lixo ao pino com a gaveta fechada e responde certo com ela aberta.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from test_byte_so_valido_na_fonte import LIXO, agente, impressora_linux  # noqa: E402,F401
from test_trava_da_gaveta import ABERTA, FECHADA, TOKEN, _chamar  # noqa: E402


def test_sem_o_pino_na_gaveta_fechada_diz_o_motivo_do_leitor(agente, impressora_linux):  # noqa: F811
    subir, _cfg = agente
    base = subir()
    impressora_linux[0] = lambda n: LIXO if n == 1 else FECHADA  # só o pino não responde direito
    fechada = _chamar(base, "/drawer/calibrate", {"token": TOKEN, "step": "closed"})[1]
    assert fechada["ok"] is True, fechada

    impressora_linux[0] = lambda n: ABERTA if n == 1 else FECHADA
    corpo = _chamar(base, "/drawer/calibrate", {"token": TOKEN, "step": "open"})[1]

    assert corpo["ok"] is False, corpo
    assert "igual" not in corpo["reason"], f"culpa o sensor em vez da leitura: {corpo['reason']}"
    assert corpo["reason"].startswith("com a gaveta fechada, "), corpo
    assert "status" in corpo["reason"], corpo  # o motivo do leitor, o mesmo que o /drawer diz do byte
    assert "\u2014" not in corpo["reason"] and "\u2013" not in corpo["reason"]
