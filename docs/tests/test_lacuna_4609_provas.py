"""Aceite do reparo das lacunas da auditoria #4609 na ficha DEV-2026-276.

A auditoria do PR #4589 mediu duas lacunas: (1) as provas da ficha não rodam o main nem um
teste novo, só grepa código e títulos; (2) as provas 1, 6 e 7 só grepa títulos, então um
`skip` ou um corpo vazio com o mesmo título passa. O `sed` do achado pegava também a prosa
depois da ficha, que já dizia "main" e "vitest"; por isso este aceite lê só o cabeçalho JSON.

No main de antes as provas são só greps de título: os dois primeiros testes falham por
assertion. No PR, as provas rodam pytest, conferem o corpo dos testes e registram o main.
Não toca código, banco, rede nem browser.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

FICHA = Path(__file__).resolve().parents[2] / "docs/frentes/DEV-2026-276.md"
RUNNER = re.compile(r"(?:python3?\s+-m\s+pytest|\bpytest\b|\bnpx\s+vitest\b|node_modules/\.bin/vitest|\bplaywright\b)")


def _provas() -> list[dict]:
    """O array `provas` do cabeçalho JSON, sem a prosa que o `sed` do achado também lia."""
    texto = FICHA.read_text(encoding="utf-8")
    _, _, resto = texto.partition("---")
    cabecalho, _, _ = resto.partition("---")
    return json.loads(cabecalho)["provas"]


def _bruto() -> str:
    return json.dumps(_provas(), ensure_ascii=False)


def test_lacuna_1_as_provas_registram_o_main_e_rodam_um_runner():
    bruto = _bruto()
    assert "main" in bruto, "nenhuma prova da ficha cita o main de antes"
    assert any(RUNNER.search(prova.get("comando", "")) for prova in _provas()), "nenhuma prova roda pytest ou vitest"


def test_lacuna_2_as_provas_conferem_o_corpo_dos_testes():
    bruto = _bruto()
    # Prova 1: o teste do upstream que morre no meio do stream afirma que destroy foi chamado.
    assert 'expect(destroy).toHaveBeenCalled();' in bruto
    # Prova 6: a reconexão e a desistência do canal que nunca abriu têm assertion, não só título.
    assert "toHaveLength(MAX_ATTEMPTS_NEVER_OPENED + 1)" in bruto
    assert "toHaveLength(6)" in bruto
    # Prova 7: a J14 percorre os passos e afirma; os skips são por projeto, não blankets.
    assert "test.step(" in bruto
    assert "isPhoneProject" in bruto
    assert "test.skip(true" not in bruto


def test_o_conserto_do_proxy_e_da_espera_continua_no_main():
    raiz = FICHA.parents[2]
    proxy = (raiz / "surfaces/storefront-nuxt/server/utils/eventStream.ts").read_text(encoding="utf-8")
    teste = (raiz / "surfaces/storefront-nuxt/tests/orderStream.test.ts").read_text(encoding="utf-8")
    espera = (raiz / "surfaces/storefront-nuxt/app/composables/useWhatsappReturn.ts").read_text(encoding="utf-8")
    assert "event.node.res.destroy()" in proxy
    assert "expect(destroy).toHaveBeenCalled()" in teste
    assert "usePushStream('/sse/entrar'" in espera
