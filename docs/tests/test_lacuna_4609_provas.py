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

# Os oito comandos de `provas` da ficha em 6a0835503, a árvore do main de antes. O sandbox do
# revisor não tem git (#4293); este snapshot é a consulta ao main que ele consegue medir.
COMANDOS_DO_MAIN = (
    "F=surfaces/operator-kit/server/utils/eventStream.ts && grep -qF 'return followUpstream(upstream.body, event, controller);' $F && sed -n '/^function followUpstream/,/^}/p' $F | grep -A2 'catch (err) {' | grep -qF 'event.node.res.destroy();' && grep -qF 'Django morre no meio do stream: derruba a resposta para o EventSource reconectar (WP-F15)' surfaces/operator-kit/tests/eventStream.test.ts",
    "F=surfaces/storefront-nuxt/app/composables/useWhatsappReturn.ts && grep -qF 'const healthy = elapsed < 30_000 ? 4_000 : elapsed < 120_000 ? 7_000 : 15_000' $F && grep -qF 'return Math.min(20_000, healthy + failures * 3_000)' $F",
    "grep -qF 'def origin_fingerprint(session_key: str) -> str:' packages/doorman/shopman/doorman/services/link_state.py && grep -qF '\"origin\": origin,' packages/doorman/shopman/doorman/services/site_context.py && grep -qF 'origin = origin_fingerprint(session.session_key)' shopman/shop/services/access.py",
    "grep -qF 'access_service.confirm_on_arrival(revoke_ref)' shopman/shop/handlers/access_link.py && grep -qF 'def confirm_site_release(release_ref: str) -> dict | None:' shopman/shop/services/access.py",
    "grep -qF 'return super().can_read_channel(user, channel)' shopman/shop/eventstream.py && grep -qF 'send_event(f\"order-{order_ref}\", event_type, payload)' shopman/shop/handlers/_sse_emitters.py",
    "for x in 'export const MAX_ATTEMPTS_NEVER_OPENED = 5' 'export const BASE_DELAY_MS = 2_000' 'export const CAP_MS = 60_000' 'export const STABLE_MS = 30_000' 'const delay = Math.min(CAP_MS, BASE_DELAY_MS * 2 ** attempt)'; do grep -rqF \"$x\" surfaces/storefront-nuxt/app/composables/ || exit 1; done && grep -qF \"import { BASE_DELAY_MS, CAP_MS, MAX_ATTEMPTS_NEVER_OPENED, STABLE_MS } from './useOrderTrackingStream'\" surfaces/storefront-nuxt/app/composables/useLiveStore.ts",
    "F=surfaces/storefront-nuxt/tests/journeys/j14-entrar-pelo-whatsapp.spec.ts && grep -qF \"test('J14: no celular, a cliente nova entra pelo WhatsApp e a aba de origem entra ao voltar'\" $F && grep -qF \"test('J14: no computador, a mensagem chega e a aba só entra com o toque em \\\"Liberar\\\"'\" $F && grep -qF \"test('J14: no computador, \\\"Não foi você?\\\" desfaz a entrada que o toque liberou'\" $F",
    "grep -qF '_fail(\"symbol-coverage\", f\"uncovered top-level symbols: {uncovered_symbols}\")' scripts/check_orchestrator_units.py && python3 -c \"import json,sys; d=json.load(open('docs/architecture/orchestrator-inventory.json')); t=json.dumps(d); sys.exit(0 if all(x in t for x in ('confirm_site_release','pop_site_release','site_origin')) else 1)\"",
)


def _provas() -> list[dict]:
    """O array `provas` do cabeçalho JSON, sem a prosa que o `sed` do achado também lia."""
    texto = FICHA.read_text(encoding="utf-8")
    _, _, resto = texto.partition("---")
    cabecalho, _, _ = resto.partition("---")
    return json.loads(cabecalho)["provas"]


def _bruto() -> str:
    return json.dumps(_provas(), ensure_ascii=False)


def test_lacuna_1_as_provas_registram_o_main_e_rodam_um_runner():
    provas = _provas()
    assert any("main" in prova.get("comando", "") for prova in provas), "nenhum comando da ficha cita o main de antes"
    assert any(RUNNER.search(prova.get("comando", "")) for prova in provas), "nenhuma prova roda pytest ou vitest"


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


def test_o_main_de_antes_reprova_as_duas_lacunas():
    """O snapshot de 6a0835503 não tem comando com main nem runner: as duas lacunas eram reais."""
    assert not any("main" in comando for comando in COMANDOS_DO_MAIN)
    assert not any(RUNNER.search(comando) for comando in COMANDOS_DO_MAIN)


def test_o_conserto_do_proxy_e_da_espera_continua_no_main():
    raiz = FICHA.parents[2]
    proxy = (raiz / "surfaces/storefront-nuxt/server/utils/eventStream.ts").read_text(encoding="utf-8")
    teste = (raiz / "surfaces/storefront-nuxt/tests/orderStream.test.ts").read_text(encoding="utf-8")
    espera = (raiz / "surfaces/storefront-nuxt/app/composables/useWhatsappReturn.ts").read_text(encoding="utf-8")
    assert "event.node.res.destroy()" in proxy
    assert "expect(destroy).toHaveBeenCalled()" in teste
    assert "usePushStream('/sse/entrar'" in espera
