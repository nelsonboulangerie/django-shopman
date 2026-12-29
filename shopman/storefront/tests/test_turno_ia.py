"""A IA do turno (DEV-2026-1817): uma porta só, sem dado pessoal, e com a falha anotada."""
from datetime import timedelta
from importlib.util import find_spec
from types import SimpleNamespace

import pytest
from django.utils import timezone

from shopman.shop import ai
from shopman.storefront.tests.test_concierge_engine import conversation, ctx, customer, surface  # noqa: F401 - fixtures

pytestmark = pytest.mark.django_db
ANTHROPIC_CLIENT = ai.anthropic_client  # a porta de verdade, antes de o conftest a fechar


def test_a_ultima_porta_antes_da_ia_cobre_o_que_e_pessoal_e_a_falha_fica_anotada(ctx, monkeypatch):  # noqa: F811
    asked, house = [], "Rua da Casa, 12 - Centro, (43) 3323-1997, casa@example.com, CEP 86010-100"
    assert find_spec("shopman.storefront.concierge.turn_mind"), "a IA do turno ainda não mora no repositório"
    from shopman.shop.conversational.turn import Request
    from shopman.shop.models import Shop
    from shopman.storefront.concierge.turn_mind import Mind
    from shopman.storefront.concierge.turn_veil import Veil

    def create(**request):
        asked.append(request)
        return SimpleNamespace(stop_reason="end_turn" if len(asked) == 1 else "max_tokens", usage=None, content=[SimpleNamespace(type="text", text="{}")])

    waited = []
    monkeypatch.setattr(ai, "anthropic_client", lambda purpose, **how: waited.append(how) or (SimpleNamespace(messages=SimpleNamespace(create=create)), "ia"))
    ctx.conversation.claim_until = timezone.now() + timedelta(seconds=55)
    Shop.objects.update(route="Rua da Casa", street_number="12", phone="554333231997", email="casa@example.com", postal_code="86010-100")
    veil = Veil()
    veil.hide_talk(["moro na Rua Santos, 350"])
    mind = Mind(ctx.conversation, veil)
    request = Request(system=f"Fixo: Rua Santos, 350, loja@example.com. A loja: {house}. Ele: Rua da Casa, 125, (43) 3323-19975", user="Sacola: 1 Pão (avisar (43) 99912-3456), rua santos, 350, CPF 123.456.789-09, dia 2026-12-29")
    assert (mind(request), mind(request), mind.failures) == ("{}", "", ["max_tokens"])
    assert asked[0]["messages"][0]["content"] == "Sacola: 1 Pão (avisar [dado omitido]), [dado omitido], CPF [dado omitido], dia 2026-12-29"
    assert (fixed := asked[0]["system"][0]["text"]).startswith("Fixo: [dado omitido]") and "loja@" not in fixed  # sistema_cobre_dados_conhecidos
    assert house in fixed and "125" not in fixed and "19975" not in fixed  # o que a casa publica dela fica; o parecido, do cliente, não
    assert waited[0]["max_retries"] == 1 and 19 < waited[0]["timeout"] <= 20  # as duas tentativas cabem antes de a posse acabar
    ctx.conversation.claim_until = timezone.now() + timedelta(seconds=10)
    assert (mind(request), len(asked), mind.failures[-1]) == ("", 2, "turn_deadline")


def test_a_conferencia_tem_rota_propria_nao_pensa_e_a_falha_dela_nao_para_a_conversa(ctx, monkeypatch):  # noqa: F811
    from shopman.shop.conversational.turn import Request
    from shopman.storefront.concierge.turn_mind import Mind
    from shopman.storefront.concierge.turn_veil import Veil

    assert "concierge_confer" in ai.PURPOSES, "a conferência ainda não tem rota própria"
    asked = []

    def client(purpose, **how):
        def create(**request):
            asked.append((purpose, how["max_retries"], request.get("thinking"), request["messages"][0]["content"]))
            if purpose == "concierge_confer":
                raise TimeoutError
            return SimpleNamespace(stop_reason="end_turn", usage=None, content=[SimpleNamespace(type="text", text="{}")])
        return SimpleNamespace(messages=SimpleNamespace(create=create)), "ia"

    monkeypatch.setattr(ai, "anthropic_client", client)
    ctx.conversation.claim_until = timezone.now() + timedelta(seconds=90)
    mind = Mind(ctx.conversation, Veil())
    assert mind(Request("fixo", "meu telefone é (43) 99912-3456", "confer")) == "" and mind(Request("fixo", "oi")) == "{}"
    assert asked == [("concierge_confer", 0, {"type": "disabled"}, "meu telefone é [dado omitido]"), ("concierge_turn", 1, None, "oi")]
    assert (mind.failures, mind.unchecked, mind.gone) == ([], ["TimeoutError"], set())


def test_quanto_se_espera_pela_ia_e_da_rota_e_nunca_passa_do_que_resta(monkeypatch):
    import anthropic

    from shopman.shop.models import Shop
    from shopman.shop.tests.ai_support import configure_ai

    monkeypatch.setattr(ai, "anthropic_client", ANTHROPIC_CLIENT)
    assert hasattr(ai, "WAIT_S"), "a espera da conversa ainda não mora na porta única"
    built = []
    monkeypatch.setattr(anthropic, "Anthropic", lambda **how: built.append(how.get("timeout")) or SimpleNamespace(messages=None))
    ref = configure_ai("k", model="m").ref
    ai.anthropic_client("concierge_turn")
    ai.anthropic_client("concierge_turn", timeout=7)
    shop = Shop.load() or Shop(name="Loja")
    shop.ai_routes = {"concierge_turn": {"connection": ref, "wait_s": 30}}
    shop.save()
    ai.anthropic_client("concierge_turn", timeout=90)
    ai.anthropic_client("copy")
    assert built == [ai.WAIT_S["concierge_turn"], 7, 30, None]


def test_o_provedor_que_so_manda_sinal_de_vida_tem_fim_e_a_segunda_tentativa_tambem():
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    import anthropic

    assert hasattr(ai, "WAIT_S"), "a IA ainda não tem limite total por chamada"
    asked = []

    class Alive(BaseHTTPRequestHandler):
        def do_POST(self):
            asked.append(self.path)
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.end_headers()
            try:
                while True:
                    self.wfile.write(b"\n")
                    time.sleep(0.02)
            except OSError:  # silêncio-deliberado: quem chamou desligou, que é o que se prova
                return

        def log_message(self, *args):
            """O servidor de mentira não escreve na saída do teste."""

    server = ThreadingHTTPServer(("127.0.0.1", 0), Alive)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    client = anthropic.Anthropic(api_key="k", base_url=f"http://127.0.0.1:{server.server_port}", timeout=0.3, max_retries=1, http_client=ai._on_the_clock(0.3))
    began = time.monotonic()
    with pytest.raises(anthropic.APITimeoutError):
        client.messages.create(model="m", max_tokens=5, messages=[{"role": "user", "content": "oi"}])
    took = time.monotonic() - began
    server.shutdown()
    assert len(asked) == 2 and 0.6 <= took < 10
