"""A loja de brinquedo dos testes da conversa (DEV-2026-1817, DEV-2026-1810)."""
from shopman.shop.conversational.turn import Action, Arg, Block, Choices, Option, Outcome, Scene


class Florist:
    """Uma floricultura na memória: prova que a conversa não sabe que há padaria, canal ou banco."""

    prices = {"ROSA": ("Rosas", "R$ 80,00", 3), "LIRIO": ("Lírios", "R$ 60,00", 5)}

    def __init__(self):
        self.bag, self.orders = {}, 0

    voice = lambda self: "Você atende a Flor do Vale, uma floricultura."  # noqa: E731
    shelf = lambda self: "# Catálogo\n" + "\n".join(f"{r} | {n} | {p}" for r, (n, p, _) in self.prices.items())  # noqa: E731
    always = lambda self: ()  # noqa: E731
    promised = lambda self: None  # noqa: E731
    as_read = as_written = lambda self, text: text  # noqa: E731
    answer = lambda self, text: {"sim": "yes", "não": "no"}.get(text.strip().lower(), "")  # noqa: E731
    unheard = lambda self, asked: ""  # noqa: E731
    due = lambda self: None  # noqa: E731
    still_open = lambda self, name: "Posso registrar?" if self.bag and name else ""  # noqa: E731
    topics = {"pedido": {"ask": "o pedido", "free": {}, "labels": {"registrado": "foi feito", "não registrado": "não foi feito"}},
              "pagamento": {"ask": "o pagamento", "free": {"forma": "a forma"}, "labels": {"recebido": "chegou"}}}
    unread = lambda self, truth: [truth["pedido"][1]]  # noqa: E731
    edited = lambda self, text, done: (text, ["diz que anotou, e nada foi anotado"] if "Anotei" in text and not done else [])  # noqa: E731

    def truth(self, done, items, days, text):
        return {"pedido": ({"registrado"}, "Pedido registrado.") if self.orders else ({"não registrado"}, "O seu pedido ainda não foi registrado."),
                "pagamento": (set(), "Ainda não recebemos o pagamento.")}

    def scene(self):
        facts = {r: {"name": n, "price": p, "quantity": str(q)} for r, (n, p, q) in self.prices.items()}
        days = Choices("days", "Que dia?", (Option("sab", "sábado"),))
        return Scene(f"Sacola: {self.bag or 'vazia'}", facts, {"days": days})

    def actions(self):
        return (Action("set_item", "põe na sacola", {"item": Arg("item"), "quantity": Arg("quantity")}),
                Action("review", "mostra o resumo", after=("set_item",)),
                Action("place_order", "registra", confirm=True, preview="review", after=("set_item",)),
                Action("look", "a ficha", reads=True), Action("call_person", "chama alguém", {"reason": Arg("text")}))

    def refuses(self, name, args, scene):
        return "não há tudo isso" if name == "set_item" and args["quantity"] > self.prices[args["item"]][2] else ""

    def run(self, name, args):
        if name == "set_item":
            if self.refuses(name, args, None):
                return Outcome(False, {"quantity": str(self.prices[args["item"]][2])}, says="Não há essa quantidade.")
            self.bag[args["item"]] = args["quantity"]
            return Outcome(True, says="Na sacola.", blocks=(Block("cart", f"Sacola: {self.bag}"),))
        if name == "look":
            return Outcome(True, says="Use `storage` para responder.")
        if name == "review":
            shown = Outcome(True, blocks=(Block("review", f"Seu pedido: {self.bag}. Posso registrar?", asks=True),), offer={"do": "place_order"})
            return shown if self.bag else Outcome(False, says="A sacola está vazia.")
        if name == "place_order":
            self.orders, self.bag = self.orders + 1, {}
            return Outcome(True, blocks=(Block("order", "Pedido registrado."),))
        return Outcome(True, verbatim="Chamei uma pessoa.", handoff=args["reason"])
