"""As baselines de assinatura do Marketing são as do run oficial da CI.

Retrato só se promove a partir do navegador pinado (`macos-15` + Chromium do
Playwright), nunca de rasterização local: o processo está em
`docs/reference/operator-visual-baselines.md`. Estes três arquivos vieram do
artefato `marketing-visual-pinned-evidence` do run 49031041640, inspecionados
antes/depois; o run 49164294618 repetiu os mesmos bytes. Se um retrato mudar de
propósito, regenere-o na CI e troque o hash com o run novo.
"""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASELINES = ROOT / "surfaces/marketing-nuxt/tests/visual/baselines"

# run 49031041640, artefato marketing-visual-pinned-evidence (mesmos bytes no run 49164294618)
PROMOVIDOS = {
    "panel__normal__1280x800__light.png": (
        "8a1402933835f51c9a8f5aa992db4b1a0e7f0639620641a35afadf2128ff3831",
        (1280, 800),
    ),
    "simulated-preview__feed__390x844__light.png": (
        "85ed11e94abd82d81b1e5b9f71e4b0044df50dcf8407c2ea1fd23928293148ae",
        (390, 844),
    ),
    "fire-campaign__review-handoff__1440x900__light.png": (
        "1e875b6288f64e65ace883552b7e8f8dc63842e61bc60808caf969119af8a6f3",
        (1440, 900),
    ),
}


def _png_size(data: bytes) -> tuple[int, int]:
    """Largura e altura do IHDR, sem dependência de imagem."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "não é um PNG"
    assert data[12:16] == b"IHDR", "PNG sem IHDR"
    return struct.unpack(">II", data[16:24])


def test_retratos_do_marketing_sao_os_do_run_pinado_da_ci():
    for nome, (esperado, dimensao) in PROMOVIDOS.items():
        caminho = BASELINES / nome
        assert caminho.is_file(), f"{nome} não existe"
        dados = caminho.read_bytes()
        assert _png_size(dados) == dimensao, f"{nome}: dimensão diferente da cena"
        assert hashlib.sha256(dados).hexdigest() == esperado, (
            f"{nome} não é o actual.png do run 49031041640; regenere na CI, nunca local"
        )
