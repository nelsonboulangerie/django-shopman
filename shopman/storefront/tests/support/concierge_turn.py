"""Uma porta da casa com resposta pronta, para os testes do que vem em volta do turno.

Depois do corte O7 (D-045), a resposta que o serviço grava, revisa pelas regras da casa e envia
(``TurnOutcome``) nasce só nas portas antes do motor (mídia, teto, entrada no site, sacola pelo
código NB). Os testes do transporte, da janela, da posse e do envio não medem a leitura: trocam a
porta da sacola (``service._cart_arrival``) por uma função que recebe ``conversation`` e devolve o
``TurnOutcome`` que o teste quer ver gravado e enviado. O motor não chega a ser chamado.
"""

from __future__ import annotations

from shopman.storefront.concierge import service


def stub_turn(monkeypatch, respond) -> None:
    """``respond(conversation=..., binding=..., turn_text=...)`` devolve o ``TurnOutcome`` do turno."""
    monkeypatch.setattr(
        service,
        "_cart_arrival",
        lambda conversation, binding, turn_text: respond(
            conversation=conversation, binding=binding, turn_text=turn_text
        ),
    )
