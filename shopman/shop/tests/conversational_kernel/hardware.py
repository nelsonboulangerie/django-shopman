"""Loja falsa B: ferragens, sem comida. Separação no balcão, troca de item com o sim, documento em sigilo.

Existe para provar que o núcleo não sabe de padaria: outras ofertas, outras perguntas, outro canal.
"""
from __future__ import annotations

from collections.abc import Mapping

from shopman.shop.conversational.kernel.contracts import Answer, Ask, Block, Call, View

from .bakery import digest
from .world import FakeStore, money

EXCHANGE_NOT_YET = "A troca ainda não foi registrada. Quando quiser, eu mostro a confirmação de novo."


class Hardware(FakeStore):
    CATALOG = {     # sku: (artigo, singular, plural, preço em centavos)
        "furadeira": ("A", "Furadeira", "Furadeiras", 25000),
        "parafuso": ("A", "Caixa de Parafusos", "Caixas de Parafusos", 1500),
        "martelo": ("O", "Martelo", "Martelos", 4000),
        "trena": ("A", "Trena", "Trenas", 2200),
    }
    REASONS = ("defeito", "tamanho", "desisti")
    WORDS = ("ferragens", "furadeira", "parafuso", "parafusos", "martelo", "trena", "balcão")

    def __init__(self, world):
        super().__init__(world)
        self.state = {"orders": {"77": {"items": ["furadeira"], "address": "Av. Brasil, 900, sala 4"}}, "reserved": {},
                      "day": "", "exchange": None, "exchanges": [], "invoice": False, "document": "",
                      "stock": {"furadeira": 3, "parafuso": 40, "martelo": 0, "trena": 5}}
        self.world.secrets.add("Av. Brasil, 900, sala 4")

    def name(self, sku: str, qty: int = 1) -> str:
        return self.CATALOG[sku][1 if qty == 1 else 2]

    def the(self, sku: str) -> str:
        return f"{self.CATALOG[sku][0]} {self.CATALOG[sku][1]}"

    # ── vistas ───────────────────────────────────────────────────────────────
    def view(self, ref: str, args: Mapping) -> View:
        if ref == "":
            return self._root()
        if ref == "stock" and args.get("item") in self.CATALOG:
            sku = args["item"]
            left, price = self.state["stock"][sku], money(self.CATALOG[sku][3])
            fact = f"stock.{sku}"
            block = self.block(f"{self.name(sku)}: {left} em estoque, {price} cada.")
            return View(f"Estoque de {self.name(sku)}: {{{fact}}} unidades.", {fact: str(left)}, (block,), (), None, "")
        return View("Essa vista não existe.", {}, (), (), None, "")

    def _root(self) -> View:
        s = self.state
        blocks: list[Block] = []
        if s["reserved"]:
            items = ", ".join(f"{qty} {self.name(sku, qty)}" for sku, qty in s["reserved"].items())
            blocks.append(self.block(f"Separado para você: {items}, para retirar no balcão."))
        missing = ""
        if s["exchange"]:
            missing = EXCHANGE_NOT_YET
        elif s["reserved"] and not s["day"]:
            missing = "Prefere retirar hoje ou amanhã?"
        read = (f"Separação: {dict(s['reserved']) or 'vazia'}. Dia da retirada: {s['day'] or 'a definir'}. "
                f"Pedidos: {', '.join(s['orders'])}. Trocas registradas: {len(s['exchanges'])}.")
        return View(read, {"reserved.count": str(sum(s["reserved"].values()))}, tuple(blocks), self._offers(),
                    self._ask(), self.line(missing))

    def _ask(self) -> Ask | None:
        s = self.state
        if s["exchange"]:
            order, sku, reason = s["exchange"]
            line = "{item} do pedido {order}: coletamos em até 3 dias úteis {where} e enviamos outra, sem custo. Confirmar?"
            return self.ask(
                "T-" + digest(order, sku, reason, len(s["exchanges"])), "consent",
                self.block(line.format(item=self.name(sku), order=order, where=f"em {s['orders'][order]['address']}"),
                           line.format(item=self.name(sku), order=order, where="no endereço do pedido")),
                (("yes", "Confirmar troca"),), "exchange")
        if s["invoice"] and not s["document"]:
            id = "D-" + digest("document", len(s["exchanges"]))
            return self.ask(id, "sealed:document", self.block(
                f"Para a nota, informe o CPF ou o CNPJ por aqui: https://ferragens.exemplo/d/{id}.",
                "Pergunta em sigilo: o documento para a nota."))
        return None

    def _offers(self) -> tuple:
        s = self.state
        offers = [
            self.offer(f"reserve:{sku}", "act", f"Separa essa quantidade de {self.name(sku)} para retirar no balcão.",
                       {"qty": {"int": [0, 50]}}, enabled=s["stock"][sku] > 0, reason=f"{self.the(sku)} não está disponível agora.")
            for sku in self.CATALOG
        ]
        offers.append(self.offer("day", "act", "Marca o dia da retirada.", {"when": {"enum": ["hoje", "amanha"]}}))
        offers.append(self.offer("invoice", "act", "Pede a nota com documento.", {}))
        offers.append(self.offer("exchange", "act", "Prepara a troca de um item entregue; só vale com o sim do cliente.",
                                 {"order": {"enum": list(s["orders"])}, "item": {"enum": list(self.CATALOG)},
                                  "reason": {"enum": list(self.REASONS)}}, asks=True))
        offers.append(self.offer("withdraw", "act", "Tira de pé a pergunta de confirmação que o cliente recusou. A loja só pergunta de novo "
                                 "se ele pedir ou algo mudar.", {}, enabled=s["exchange"] is not None,
                                 reason="Não há pergunta de confirmação de pé."))
        offers.append(self.offer("stock", "look", "Quanto há em estoque de um item.", {"item": {"enum": list(self.CATALOG)}}))
        return tuple(offers)

    # ── mudanças ─────────────────────────────────────────────────────────────
    def apply(self, item: Call) -> tuple[str, str]:
        s, args = self.state, item.args
        if item.offer.startswith("reserve:"):
            sku, qty = item.offer.split(":", 1)[1], args["qty"]
            if qty > s["stock"][sku]:
                raise self.refuse(f"{self.the(sku)} não está disponível nessa quantidade agora, então não mexi na sua "
                                  "separação. Se quiser, vejo outra opção com você.",
                                  f"Recusado, nada mudou: {self.name(sku)} sem estoque para {qty}.")
            if qty:
                s["reserved"][sku] = qty
                text = f"Separei: {qty} {self.name(sku, qty)}."
            else:
                s["reserved"].pop(sku, None)
                text = f"Tirei da separação: {self.name(sku)}."
            return text, text
        if item.offer == "day":
            s["day"] = args["when"]
            text = "Retirada: hoje." if args["when"] == "hoje" else "Retirada: amanhã."
            return text, text
        if item.offer == "withdraw":
            s["exchange"] = None
            text = "Tudo bem, não sigo com a troca. Se mudar de ideia, é só me avisar."
            return text, text
        if item.offer == "invoice":
            s["invoice"] = True
            text = "Vou emitir a nota; só preciso do documento."
            return text, text
        order, sku = args["order"], args["item"]
        if sku not in s["orders"][order]["items"]:
            raise self.refuse(f"Não encontrei esse item no pedido {order}. Pode conferir comigo qual foi?")
        s["exchange"] = (order, sku, args["reason"])
        text = "Deixei a troca pronta; falta só a sua confirmação."
        return text, text

    def topic(self, change) -> str:
        return "exchange" if all(item.offer == "exchange" for item in change) else ""

    def answer(self, answer: Answer) -> Block:
        s, ask = self.state, self._ask()
        if ask is None or ask.id != answer.ask:
            raise self.refuse("Essa pergunta não vale mais, porque alguma coisa mudou depois dela. Eu mostro de novo como ficou.",
                              "Recusado: a pergunta respondida não está mais de pé.")
        if ask.kind == "sealed:document":
            if not isinstance(answer.value, str) or not any(ch.isdigit() for ch in answer.value):
                raise self.refuse("Não consegui ler o documento. Pode mandar de novo, por favor?")
            s["document"] = answer.value
            return self.block(f"Nota no documento {answer.value}.", "Documento recebido.")
        if answer.value not in (None, "yes"):
            raise self.refuse("Tudo bem, não registrei nada.")
        s["exchanges"].append(s["exchange"])
        s["exchange"] = None
        return self.block("Troca registrada. Coleta até 02/01.")
