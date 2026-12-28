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
    asked = []
    assert find_spec("shopman.storefront.concierge.turn_mind"), "a IA do turno ainda não mora no repositório"
    from shopman.shop.conversational.turn import Request
    from shopman.storefront.concierge.turn_mind import Mind
    from shopman.storefront.concierge.turn_veil import Veil

    def create(**request):
        asked.append(request)
        return SimpleNamespace(stop_reason="end_turn" if len(asked) == 1 else "max_tokens", usage=None, content=[SimpleNamespace(type="text", text="{}")])

    waited = []
    monkeypatch.setattr(ai, "anthropic_client", lambda purpose, **how: waited.append(how) or (SimpleNamespace(messages=SimpleNamespace(create=create)), "ia"))
    ctx.conversation.claim_until = timezone.now() + timedelta(seconds=55)
    veil = Veil()
    veil.hide("moro na Rua Santos, 350")
    mind = Mind(ctx.conversation, veil)
    request = Request(system="fixo", user="Sacola: 1 Pão (avisar (43) 99912-3456), rua santos, 350, CPF 123.456.789-09, dia 2026-12-29")
    assert (mind(request), mind(request), mind.failures) == ("{}", "", ["max_tokens"])
    assert asked[0]["messages"][0]["content"] == "Sacola: 1 Pão (avisar [número 1]), [endereço 1], CPF [número 2], dia 2026-12-29"
    assert waited[0]["max_retries"] == 1 and 19 < waited[0]["timeout"] <= 20  # as duas tentativas cabem antes de a posse acabar
    ctx.conversation.claim_until = timezone.now() + timedelta(seconds=10)
    assert (mind(request), len(asked), mind.failures[-1]) == ("", 2, "turn_deadline")


def test_a_conferencia_pergunta_a_quem_a_rota_disser_por_texto_ou_por_escolha(ctx, monkeypatch):  # noqa: F811
    """A mesma leitura serve ao modelo de texto e ao Jev, sai sem dado pessoal, e a falha dela não para a conversa."""
    import requests

    from shopman.shop.admin import ai_routes
    from shopman.shop.conversational.turn import Request
    from shopman.shop.models import Shop
    from shopman.shop.tests.ai_support import configure_ai, configure_jev
    from shopman.storefront.concierge.turn_mind import Mind
    from shopman.storefront.concierge.turn_veil import Veil

    assert "concierge_confer" in ai.PURPOSES, "a conferência ainda não tem rota própria"
    asked, answers = [], [{"pedido": {"type": "choice", "choice": "registrado"}}, {}]
    text = configure_ai("k", model="m").ref
    jev = configure_jev("j").ref
    assert {ref for ref, _ in ai_routes.connection_choices("concierge_confer", "")} == {"", text, jev}
    assert {ref for ref, _ in ai_routes.connection_choices("concierge_turn", "")} == {"", text}
    assert ai.resolve("concierge_confer").ref == text  # sem rota própria, o modelo de texto

    shop = Shop.load() or Shop(name="Loja")
    shop.ai_routes = {"concierge_confer": {"connection": jev}}
    shop.save()
    monkeypatch.setattr(requests, "post", lambda url, **sent: asked.append(sent["json"]) or SimpleNamespace(status_code=200, json=lambda: {"answers": answers[len(asked) - 1]}))
    monkeypatch.setattr(ai, "anthropic_client", lambda purpose, **how: pytest.fail("a rota diz Jev"))
    ctx.conversation.claim_until = timezone.now() + timedelta(seconds=90)
    mind = Mind(ctx.conversation, Veil())
    request = Request("fixo", "texto", "confer", {
        "state": {"customer_message": "meu telefone é (43) 99912-3456", "store_text": "Seu pedido está registrado."},
        "questions": {"pedido": {"type": "choice", "instructions": "?", "criteria": {"registrado": "x", "nada": "y"}}}})
    assert mind(request) == '{"pedido": "registrado"}'
    assert "99912" not in str(asked) and set(asked[0]) == {"model", "state", "questions"}
    assert (mind(request), mind.unchecked, mind.failures) == ("", ["BadAnswer"], [])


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
