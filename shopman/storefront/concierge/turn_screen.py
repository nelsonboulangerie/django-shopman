"""A loja como o turno a vê: as projections que a Loja mostra, em texto com marcadores.

Não decide nada de conversa. A IA lê esta tela; o que é pessoal ela lê como referência (``turn_veil``).
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from django.utils import formats, timezone
from django.utils.dateparse import parse_datetime
from shopman.offerman.models import Product
from shopman.orderman.models import Order
from shopman.utils.monetary import format_money

from shopman.shop import product_options
from shopman.shop.config import ChannelConfig
from shopman.shop.conversational.turn import Choices, Option, Scene
from shopman.shop.models import Shop
from shopman.shop.policies.order_payment import conversation_payment_methods
from shopman.shop.projections.cart import build_cart
from shopman.shop.services import business_calendar as calendar
from shopman.shop.services import cart as cart_service
from shopman.shop.services import payment
from shopman.shop.services.channel_policy import resolve_channel_policy
from shopman.shop.services.channel_switch import is_channel_active
from shopman.shop.services.copy_assist import brand_voice
from shopman.shop.services.fulfillment_window import window_start_time
from shopman.shop.services.order_composition import effective_total_q
from shopman.shop.services.payment_status import get_payment_status, has_sufficient_captured_payment
from shopman.storefront.presentation import cart as page
from shopman.storefront.presentation.catalog import build_catalog
from shopman.storefront.presentation.public_information import build_public_faq

from . import address as places
from . import tools
from .turn_veil import REF, Veil

DAYS_AHEAD = 4
#: O que falta para fechar, como a revisão da loja o nomeia, em palavras.
MISSING = {
    "items": "itens", "payment_method": "forma de pagamento", "fulfillment_type": "entrega ou retirada",
    "delivery_time_slot": "horário", "delivery_address": "endereço da entrega", "delivery_date": "dia",
    "delivery_address_details": "parte do endereço", "delivery_out_of_zone": "endereço dentro da área de entrega",
    "customer_phone": "telefone", "complement": "complemento do endereço, se tiver",
}
#: A situação do pedido numa palavra; antes destas, ele só está registrado.
STAGES = {"preparing": "em preparo", "ready": "pronto", "dispatched": "saiu", "delivered": "entregue", "completed": "entregue", "cancelled": "cancelado", "returned": "devolvido"}
NEAR = {0: "hoje", 1: "amanhã"}
MODES = {"delivery": "Entrega", "pickup": "Retirada"}
#: Como a restrição que o cliente contou fica na observação do pedido.
ALLERGY = "Alergia ou restrição citada pelo cliente: "
#: O nome da referência dela no sigilo: a conversa a guarda, em cada pedido dela.
RESTRICTION = "restrição"

VOICE = """\
Você é a Nice, da {house}.
- Item que não há "não está disponível agora" (ou naquele dia), sem explicar o motivo. Com hora de sair, "disponível a partir das 15h", nunca "pronto".
- Quem pede desconto: `discount`, antes de falar dele. A casa decide quanto e diz ela mesma. Você não promete nem negocia preço. Se não couber, diga o motivo que a ação trouxe e que a equipe pode decidir diferente.
- Alergia ou restrição alimentar: `allergy`, sempre, com os itens de que ele falou. A resposta é da casa; não acrescente nada sobre ingredientes ou segurança.
- Reclamação ou preço contestado: explique o que a tela mostra, leve à equipe com `ask_team` e siga com o pedido que ele ainda quer.
- Problema com pedido já feito ou pagamento, e quem pede uma pessoa: `call_person`.
- Oferecer algo a mais: uma vez por pedido, e nunca depois de um não. Quem pergunta se há um item ou como ele é quer a resposta, não a oferta.
- Vaga, fornecedor e parceria: `call_person`."""


def money(value_q) -> str:
    return f"R$ {format_money(int(value_q or 0))}"


def day_name(day: date, today: date) -> str:
    """O dia como se fala: hoje, amanhã, quarta (30/12)."""
    return NEAR.get((day - today).days) or f"{weekday(day)}, {day:%d/%m}"


def _place(text: str) -> set[str]:
    """As palavras que dizem onde é: o nome da rua e os números."""
    return {word for word in re.findall(r"\w+", places._fold(text)) if word.isdigit() or len(word) > 3} - {"avenida", "alameda", "travessa", "numero"}


def weekday(day: date) -> str:
    return formats.date_format(day, "l").lower().removesuffix("-feira")


def day_words(day: date, today: date) -> str:
    near, full = NEAR.get((day - today).days), f"{formats.date_format(day, 'l').lower()}, {formats.date_format(day, 'd/m')}"
    return f"{near} ({full})" if near else full


def clock(value: str) -> str:
    hour, _, minute = str(value or "").partition(":")
    return f"{int(hour)}h{minute if minute and minute != '00' else ''}" if hour.isdigit() else ""


#: A voz da casa termina com uma ordem para quem pede um texto só (``copy_assist``). Não é voz: aqui a resposta é o objeto do turno.
ONE_TEXT = re.compile(r"\s*Responda APENAS com o texto pedido[^.]*\.")


def catalog_for(channel_ref: str, day: date, session=None) -> tuple:
    """O cardápio de um dia, como a sacola ``session`` (ou nenhuma) o pode pedir; cada item uma vez.

    O dia vai sempre dito, hoje inclusive: sem dia, a loja responde o maior número de qualquer dia próximo."""
    return tuple({item.sku: item for item in build_catalog(channel_ref=channel_ref, target_date=day, session=session).items}.values())


class Screen:
    def __init__(self, ctx, said: list[str], veil: Veil | None = None) -> None:
        self.ctx = ctx
        self.said = said  # as falas do cliente, como ele escreveu
        self.veil = veil or Veil()  # o que a IA lê no lugar do que é pessoal
        self.as_read, self.as_written = self.veil.cover, self.veil.restore  # o texto da casa; as palavras dele passam por ``hide``
        #: O número provado (ADR-050): sem ele, nem pedido, nem endereço, nem nome desta pessoa aparecem.
        self.proven = any(getattr(ctx.conversation, name, False) for name in ("_cart_authority", "_commercial_authority"))
        #: Desligado no Gestor: aqui se informa, e nada se vende nem se muda. A trava de verdade é a do registro.
        self.off = not is_channel_active(ctx.channel_ref)
        self._shelf = None
        self._was, self._cited = self._bag(), set()  # a sacola no começo desta fala, e os itens de que ela tratou

    def voice(self) -> str:
        return (f"{VOICE.format(house=Shop.load().name)}\n\nComo a casa escreve (vale para o texto de `say`; a sua resposta continua sendo o objeto JSON):\n\n"
                f"{ONE_TEXT.sub('', brand_voice())}")

    def _session(self):
        """A sacola desta conversa, só com o número provado: a que ficou aberta de antes pode ser de outra pessoa."""
        return tools._open_session(self.ctx) if self.proven else None

    def _catalogs(self, days: list[date]) -> dict[date, tuple]:
        """O cardápio de cada dia como esta sacola pode pedir."""
        session = self._session()
        return {day: catalog_for(self.ctx.channel_ref, day, session) for day in days}

    def _load(self) -> None:
        if self._shelf is not None:
            return
        today = timezone.localdate()
        self._days = list(dict.fromkeys([today, *calendar.available_dates(max_count=DAYS_AHEAD)]))
        self.near = {day.isoformat() for day in self._days}
        # O que não muda de uma conversa para outra: lido sem sacola nenhuma, e igual para todos no mesmo dia.
        plain = catalog_for(self.ctx.channel_ref, today)
        choose = {p.sku for p in Product.objects.filter(sku__in=[i.sku for i in plain]) if any(group.min for group in product_options.parse(p))}
        rows, self.items = [], {}
        for item in plain:
            adjustment = item.quote.adjustments[0] if item.quote.adjustments else None
            facts = {"name": item.name, "price": money(item.quote.final_unit_price_q),
                     "size": (item.unit_weight_label or "").replace("peça de ", ""),
                     "promotion": str(adjustment.badge_label or adjustment.label) if adjustment else ""}
            rows.append(" | ".join(part for part in (
                item.sku, item.name, facts["price"], facts["size"], facts["promotion"] and f"promoção: {facts['promotion']}",
                "precisa de uma escolha que se faz pelo site (`send_link`)" if item.sku in choose else "",
                (item.short_description or "").rstrip("."), "acha-se por: " + ", ".join(item.tags) if item.tags else "") if part))
            self.items[item.sku] = {k: v for k, v in facts.items() if v}
        others = Product.objects.filter(is_published=True, is_sellable=True).exclude(sku__in=self.items).order_by("name")
        faq = build_public_faq(channel_ref=self.ctx.channel_ref, shop=Shop.load())
        self.answers = {f"faq:{entry.ref}": {"answer": entry.answer, "question": entry.question} for entry in faq}
        self._shelf = (
            "# Cardápio\n\nReferência | nome | preço | tamanho | descrição | palavras que levam a ele, que não são o nome dele. Campos para marcador: `name`, `price`, `size`, "
            "`promotion`. Quantos há em cada dia está na tela, que muda a cada mensagem.\n\n" + "\n".join(rows)
            + "\n\nExistem na casa, mas não se vendem por aqui: " + ", ".join(p.name for p in others)
            + ".\nO que não está em nenhuma das duas listas, a casa não tem.\n\n# Respostas da casa\n\n"
            + "\n".join(f"faq:{entry.ref} | {entry.question} | {' '.join(entry.answer.split())}" for entry in faq))
        self._stock = self._stock_rows(today, choose)

    def _stock_rows(self, today: date, choose: set[str]) -> str:
        """Quantos há de cada item em cada dia, para esta sacola: a parte do cardápio que muda a cada venda."""
        by_day = {day: {i.sku: i for i in found} for day, found in self._catalogs(self._days).items()}
        rows, none, always = [], [], []
        for sku, facts in self.items.items():
            there = {day: self._on_day(found.get(sku), day) for day, found in by_day.items()}
            for fields in there.values():
                facts |= fields
            if sku in choose:
                continue
            cells = ["não" if fields.get(f"quantity@{day}") == "0" else " ".join(p for p in (fields.get(f"quantity@{day}", "tem"), f"({fields[f'hour@{day}']})" if f"hour@{day}" in fields else "") if p)
                     for day, fields in there.items()]
            if set(cells) <= {"não"} or set(cells) <= {"tem"}:
                (none if "não" in cells else always).append(sku)
                continue
            now = next((found[sku] for found in by_day.values() if sku in found), None)
            if now is not None and money(now.quote.final_unit_price_q) != facts["price"]:
                facts["price"] = money(now.quote.final_unit_price_q)  # o preço nesta sacola, quando é outro
                cells.append(f"preço nesta sacola: {facts['price']}")
            rows.append(" | ".join([sku, *cells]))
        return ("Quantos há em cada dia, e entre parênteses a partir de que hora; sem parênteses, o item não tem hora própria (campos `quantity@AAAA-MM-DD` e `hour@AAAA-MM-DD`, só o número e só a hora; o que "
                f"já está na sacola dele está incluído). Outro dia aberto depois destes: `look_day`.\n  item | {' | '.join(day_words(d, today) for d in self._days)}\n  "
                + "\n  ".join(rows) + (f"\n  Tem em todos esses dias, sem limite: {', '.join(always)}" if always else "")
                + (f"\n  Em nenhum desses dias: {', '.join(none)}" if none else ""))

    @staticmethod
    def _on_day(item, day: date) -> dict[str, str]:
        """Quantos há e a partir de quando num dia, cada valor preso ao dia dele."""
        if item is None or not item.can_add_to_cart:
            return {f"quantity@{day}": "0"}
        hour = re.search(r"\d{1,2}h\d{0,2}", str(getattr(getattr(item, "promise", None), "text", "") or ""))
        return {k: v for k, v in ((f"quantity@{day}", str(item.available_qty or "")), (f"hour@{day}", hour and hour[0])) if v}

    def shelf(self) -> str:
        self._load()
        return self._shelf

    def _slots(self, day: date, mode: str) -> list[dict]:
        found = tools.list_fulfillment_slots(self.ctx, day.isoformat(), mode)
        return [s for s in found.get(f"{mode}_slots") or [] if s.get("available")]

    def scene(self) -> Scene:
        self._load()
        now, today = timezone.localtime(), timezone.localdate()
        facts = {**{sku: dict(item) for sku, item in self.items.items()}, **self.answers}
        choices: dict[str, Choices] = {}
        about: dict[str, set[str]] = {}
        lines = [f"Agora: {day_words(today, today)}, {clock(now.strftime('%H:%M'))}. A loja está "
                 f"{'aberta' if calendar.current_business_state().is_open else 'fechada'}."]
        if self.off:
            lines.append("A loja desligou os pedidos por esta conversa agora: nada entra na sacola, e pedido não se registra nem se muda por aqui. "
                         "Se ele quer pedir, diga isso; quem segue com ele é a equipe.")
        rows, open_days = [], calendar.available_dates(max_count=DAYS_AHEAD)
        for offset in range(8):
            day = today + timedelta(days=offset)
            hours = calendar.selling_hours_for(day) if calendar.is_open_on(day) else None
            span = f"{clock(hours[0].strftime('%H:%M'))} às {clock(hours[1].strftime('%H:%M'))}" if hours else "fechada"
            facts[day.isoformat()] = {"day": day_name(day, today), "on": self.spoken(day.isoformat()), "weekday": weekday(day), "date": f"{day:%d/%m}", "hours": span}
            rows.append(f"{day.isoformat()} {day_words(day, today)}: {span}")
        lines.append("Dias (referência, dia, funcionamento; campos `day`, `on` (o dia já com no ou na) e `hours`):\n  " + "\n  ".join(rows))
        choices["days"] = Choices("days", "Para que dia?", tuple(Option(d.isoformat(), day_words(d, today)) for d in open_days))
        modes = [m for m in MODES if m in resolve_channel_policy(self.ctx.channel_ref).fulfillment_types]
        choices["modes"] = Choices("modes", f"Seria para {' ou '.join(MODES[m].lower() for m in modes)}?", tuple(Option(m, MODES[m]) for m in modes))
        methods = conversation_payment_methods(self.ctx.channel_ref)
        choices["payments"] = Choices("payments", "Como gostaria de pagar?",
                                      tuple(Option(m, tools.PAYMENT_LABELS.get(m, m)) for m in methods))
        session = self._session()
        data = dict((session.data if session is not None else None) or {})
        mode = str(data.get("fulfillment_type") or "")
        chosen = tools._parse_date(str(data.get("delivery_date") or ""))
        cart = tools._cart_payload(self.ctx, session) if session is not None and session.items else None
        shown = [mode] if mode else modes
        listed: dict[tuple, list[date]] = {}
        for day in ([chosen] if chosen else open_days):
            by_slots: dict[tuple, list[str]] = {}
            for option in shown:
                found = tuple((str(s["ref"]), str(s["label"])) for s in self._slots(day, option))
                if found:
                    by_slots.setdefault(found, []).append(option)
            for found, options in by_slots.items():
                listed.setdefault((tuple(options), found), []).append(day)
        for (options, slots), days in listed.items():
            for day in days:  # um nome por dia, que não muda quando ele escolhe entrega ou retirada
                names = [f"times:{day}:{option}" for option in options] + ([f"times:{day}"] if len(options) == len(shown) else [])
                about.setdefault(day.isoformat(), set()).update(names)
                choices |= {name: Choices(name, "Que horário?", tuple(Option(f"{window_start_time(r):%H:%M}", label) for r, label in slots)) for name in names}
            name = "times:DIA" + ("" if len(options) == len(shown) else f":{options[0]}")
            lines.append(f"Horários de {' e '.join(MODES[o].lower() for o in options)} para {', '.join(day_words(d, today) for d in days)}: "
                         f"{'; '.join(label[:1].lower() + label[1:] for _, label in slots)} (para mostrar, lista `{name}`, como `{name.replace('DIA', str(days[0]))}`)")
        if cart is None:
            lines.append("Sacola: vazia." + (f" Dia escolhido: {day_words(chosen, today)}." if chosen else "")
                         + (f" Observação: {self._notes_read(data['order_notes'])}" if data.get("order_notes") else ""))
        else:
            missing = self._missing(session, data, cart)
            facts["cart"] = {k: v for k, v in {
                "total": cart["total"], "subtotal": cart["subtotal"], "fee": cart["delivery_fee"],
                "count": str(cart["count"]), "day": day_words(chosen, today) if chosen else "",
                "slot": cart["fulfillment"]["slot_label"], "missing": ", ".join(missing),
                "minimum": str((cart.get("minimum_order") or {}).get("message") or ""),
            }.items() if v}
            view = self._cart_view(session)
            facts["cart"] |= {"promotion": view["promoted"]} if view["promoted"] else {}
            for sku, _, qty, total, _ in view["lines"]:
                facts.setdefault(sku, {}).update(in_cart=str(qty), in_cart_total=total)
            rows = [f"{sku} {name}: {qty} por {total}" + (f" ({short})" if short else "") for sku, name, qty, total, short in view["lines"]] + view["order"]
            rows.append("entrega ou retirada: " + (MODES.get(mode, "não escolhido"))
                        + f"; dia da sacola inteira: {day_words(chosen, today) if chosen else 'hoje, se nada for dito'}"
                        + f"; horário: {cart['fulfillment']['slot_label'] or 'não escolhido'}"
                        + (f"; endereço: {self._which(data['delivery_address']) if data.get('delivery_address') else 'não informado'}" if mode == "delivery" else "")
                        + f"; pagamento: {tools.PAYMENT_LABELS.get((data.get('payment') or {}).get('method'), 'não escolhido')}")
            notes = [f"{self._notes_read((i.get('meta') or {}).get('notes'))} ({i.get('name')})" for i in session.items if (i.get("meta") or {}).get("notes")]
            if data.get("order_notes") or notes:
                rows.append("observações: " + "; ".join([*notes, *([self._notes_read(data["order_notes"])] if data.get("order_notes") else [])]))
            if cart.get("minimum_order"):
                rows.append(f"pedido mínimo: {cart['minimum_order'].get('message') or cart['minimum_order']}")
            rows += [f"total: {cart['total']}", "falta para fechar: " + (", ".join(missing) or "nada")]
            lines.append("Sacola aberta, que ainda não é pedido (referência `cart`, campos " + ", ".join(f"`{k}`" for k in facts["cart"]) + "):\n  " + "\n  ".join(rows))
        saved = places.saved_addresses(self.ctx.conversation.customer_ref or "") if self.proven and mode != "pickup" else []
        if saved:
            choices["addresses"] = Choices("addresses", "Em qual endereço?", tuple(
                Option(f"address:{s.pk}", ": ".join(dict.fromkeys((places.saved_name(s), places.short_line(s))))) for s in saved))
            facts |= {f"address:{s.pk}": {"line": places.short_line(s)} for s in saved}
            lines.append("Endereços do cadastro (lista `addresses`; o campo `line` escreve qual é, que o cliente precisa ler): " + "; ".join(
                f"address:{s.pk}" + (f" = {self.as_read(places.saved_tag(s))}" if places.saved_tag(s) else "") for s in saved))
        if self.proven and mode != "pickup" and tools._shared_location(self.ctx) is not None:
            lines.append("O cliente mandou a localização dele: em `receive`, `address` aceita `location`.")
        if self.proven and tools._transfer_enabled() and tools.site_cart(self.ctx) is not None:
            lines.append("Há uma sacola dele aberta no site: `bring_site_cart` a traz para cá.")
        lines += [self._stock, "Outras listas: `days`, `modes` (" + ", ".join(modes) + "), `payments` (" + ", ".join(methods)
                  + f"; cobrados ao registrar, e o Pix sem pagamento em {ChannelConfig.for_channel(self.ctx.channel_ref).payment.timeout_minutes} minutos solta a reserva)."]
        for order in self.orders():
            ref = order["order_ref"]
            facts[ref] = {k: v for k, v in {
                "ref": ref, "state": order["line"], "received": order["received"], "due": order["due"],
                **self._closed_as(ref), "items": ", ".join(order["items"]), "link": order["tracking_url"], "made": order["created_at"]}.items() if v}
            lines.append(f"Pedido do cliente {ref}, feito {order['created_at']}. Situação: {order['stage']}. Pagamento: {order['money']}. A página dele diz: {order['title']}. {order['message']} "
                         f"Itens: {', '.join(order['items'])}. {'Para ' + facts[ref]['when'] + '. ' if 'when' in facts[ref] else ''}Total {facts[ref]['total']}. "
                         f"{'Falta pagar: `pay_order` manda o código ou o link. ' if order['needs_payment'] else ''}(campos `when`, `items`, `total`, `received`, `due`, `link`)")
        if not self.proven:
            facts["site"] = {"link": tools.public_site_url()}
            lines.append("O número desta conversa ainda não foi confirmado: sacola, pedidos e cadastro não abrem por aqui. Quem quer pedir "
                         "segue pelo site (`{site.link}`).")
        if self.proven and self.ctx.conversation.customer_name:
            facts["customer"] = {"name": self.ctx.conversation.customer_name.split()[0]}
            lines.append("O nome do cliente entra por `{customer.name}`; use pouco.")
        return Scene("\n".join(lines), facts, choices, about)

    @staticmethod
    def _closed_as(order: str) -> dict[str, str]:
        """O que se combinou num pedido, como o resumo da casa o diz: o total de agora, o dia e o horário."""
        made = Order.objects.get(ref=order)
        slot = (made.data or {}).get("delivery_time_slot")
        return {"total": money(effective_total_q(made)), "when": tools._summary_when(made.data.get("delivery_date"), tools._slot_label("", slot)) if slot else ""}

    def orders(self) -> list[dict]:
        """Os últimos pedidos desta pessoa, só com o número provado: ``line``, a frase de estado da página do pedido; ``stage`` e ``paid``, a
        situação e o pagamento numa palavra."""
        found = []
        for order in (tools.order_status(self.ctx).get("orders") or [])[:2] if self.proven else []:
            made = Order.objects.get(ref=order["order_ref"])
            owed = "não recebido" if made.status in Order.TERMINAL_STATUSES else "aguardando"
            paid = "devolvido" if get_payment_status(made) == "refunded" else "recebido" if has_sufficient_captured_payment(made) else owed
            received, due = (money(q) if q and paid == "aguardando" else "" for q in (payment.captured_balance_q(made), payment.balance_due_q(made)))
            limit = parse_datetime(str(order["deadline_at"] or "")) if order["needs_payment"] else None
            partly, until = f"já pago {received}, falta {due}" if received and due else "", f" até {calendar.format_deadline(limit)}" if limit else ""
            found.append(order | {
                "line": f"Pedido {made.ref}: {order['title']}{until and ',' + until}." + ("" if order["needs_payment"] else f" {order['message']}") + (f" Pagamento: {partly}." if partly else ""),
                "stage": STAGES.get(made.status, "registrado"), "paid": paid, "money": partly or paid + until, "received": received, "due": due if received else "",
                "sure": paid == "recebido" or made.status not in {Order.Status.NEW, *Order.TERMINAL_STATUSES} and not order["needs_payment"],
                "discounted": made.events.filter(type="concierge_discount").exists(),
                "day": str((made.data or {}).get("delivery_date") or ""), "delivery": (made.data or {}).get("fulfillment_type") == "delivery"})
        return found

    def has(self, sku: str, day: str) -> bool:
        """Se o item se vende nesse dia: o que a tela mostra, ou a consulta ao dia que ela não mostra."""
        return self.items[sku].get(f"quantity@{day}") != "0" if day in self.near else self._stock_on(sku, date.fromisoformat(day)) != 0

    @staticmethod
    def spoken(day: str) -> str:
        found, today = date.fromisoformat(day), timezone.localdate()
        return ("" if (found - today).days < 2 else "no " if found.weekday() > 4 else "na ") + day_name(found, today)

    def hours(self, day: str) -> str:
        found = date.fromisoformat(day)
        hours = calendar.selling_hours_for(found) if calendar.is_open_on(found) else None
        return f"{self.spoken(day).capitalize()} a loja {f'abre das {clock(hours[0].isoformat()[:5])} às {clock(hours[1].isoformat()[:5])}' if hours else 'não abre'}."

    def _missing(self, session, data: dict, cart: dict) -> list[str]:
        """O que a revisão da loja diria que falta, sem gravar revisão nenhuma."""
        mode, slot = data.get("fulfillment_type"), str(data.get("delivery_time_slot") or "")
        address, parts = data.get("delivery_address"), data.get("delivery_address_structured") or {}
        day, outside = tools._parse_date(str(data.get("delivery_date") or "")), mode == "delivery" and address and data.get("delivery_zone_error")
        details = places.missing_words(parts) or ([] if "complement" in parts else ["complement"]) if mode == "delivery" and address and not outside else []
        words = [MISSING.get(name, name) for name, lacks in (
            ("fulfillment_type", not mode), ("delivery_date", not data.get("delivery_date")), ("delivery_address", mode == "delivery" and not address),
            ("delivery_out_of_zone", outside), *((name, True) for name in details),
            ("delivery_time_slot", not slot), ("payment_method", not (data.get("payment") or {}).get("method"))) if lacks]
        if mode and slot and day and slot not in {str(s["ref"]) for s in self._slots(day, mode)}:
            words.append("outro horário: o escolhido não serve mais para esta sacola")
        if not cart["can_checkout"] and cart["checkout_block_reason"] and not outside:
            words.append(str(cart["checkout_block_reason"]))
        return words

    def _stock_on(self, sku: str, day: date | None) -> int | None:
        """Quantos dá para pôr na sacola; ``None`` quando o item não se conta."""
        day = day or timezone.localdate()
        found = next((i for i in self._catalogs([day])[day] if i.sku == sku), None)
        if found is None or not found.can_add_to_cart:
            return 0
        return None if found.available_qty is None else int(found.available_qty)

    def _cart_view(self, session) -> dict:
        """As linhas e o resumo pela apresentação da loja: promoção do produto na linha, desconto do pedido no resumo."""
        data = build_cart(session.session_key, self.ctx.channel_ref)
        ours = str(((session.data or {}).get("concierge_discount") or {}).get("coupon_code") or "")
        lines = [page._present_line(line, {}) for line in data.lines]
        summary, fee = page._summary(data), page._delivery_fee_display(data)
        order = [f"{'Desconto' if row.is_coupon and row.name == ours else page._present_discount_line(row).label}: -{money(row.amount_q)}"
                 for row in summary.order_discount_lines]
        order += [f"Taxa de entrega: {fee.lower() if fee == 'Grátis' else fee}"] if fee else []
        promoted = "; ".join(dict.fromkeys(f"{percent} ({promo})" for promo, percent in self._promoted(data).values()))
        return {"promoted": promoted, "order": [f"Subtotal: {money(summary.lines_subtotal_q)}", *order] if order else [], "total": money(data.grand_total_q),
                "lines": [(line.sku, line.name, line.qty,
                           line.line_total_display + (f" (antes {line.line_total_struck_display})" if line.line_total_struck_display else ""),
                           (line.availability_warning or "").lower()) for line in lines]}

    @staticmethod
    def _promoted(cart) -> dict[str, tuple[str, str]]:
        """Os itens da sacola em promoção: qual, e de quanto."""
        return {line.name: (line.discount_name, f"{round(100 - 100 * line.unit_price_q / line.list_price_q)}%")
                for line in cart.lines if line.discount_name and not line.discount_is_coupon and line.list_price_q}

    def _bag(self) -> dict:
        """A sacola como está: o dia dela e cada linha."""
        session = self._session()
        return {} if session is None or not session.items else {"day": cart_service.cart_date(session), **{sku: (name, qty, total.partition(" (antes")[0]) for sku, name, qty, total, _ in self._cart_view(session)["lines"]}}

    @staticmethod
    def _where(session) -> list[str]:
        """Para onde vai, na sacola e no resumo: o cliente lê o endereço, inclusive o que veio do cadastro."""
        data = session.data or {}
        line, extra = data.get("delivery_address"), str((data.get("delivery_address_structured") or {}).get("complement") or "")
        return [f"Endereço: {line}" + (f", {extra}" if extra and extra not in line else "")] if data.get("fulfillment_type") == "delivery" and line else []

    def _rows_read(self, rows: list[str], notes: tuple[str, ...] = ()) -> str:
        """As linhas como a IA as lê: que há restrição ela sabe, e qual não; do endereço, de onde veio. ``notes``: as observações que elas trazem."""
        def read(row: str) -> str:
            for note in filter(None, notes):
                row = row.replace(note, self._notes_read(note))
            return f"Endereço: ({self._which(row)}, escrito aqui para o cliente conferir)" if row.startswith("Endereço: ") else row

        return "\n".join(map(read, rows))

    def _which(self, line: str) -> str:
        """De onde veio este endereço, sem dizê-lo: do que o cliente escreveu na conversa, ou do cadastro."""
        written = [ref for ref, said in self.veil.known.items() if ref.startswith("endereço ") and _place(said) <= _place(line)]
        saved = [f"address:{s.pk}" for s in places.saved_addresses(self.ctx.conversation.customer_ref or "") if _place(places.short_line(s)) <= _place(line)]
        return f"{saved[0]}, do cadastro" if saved else f"[{written[-1]}], que ele escreveu" if written else "outro que ele informou"

    def _elsewhere(self, address: str) -> str:
        """O endereço que ele escreveu nesta fala, quando o escolhido do cadastro é outro lugar."""
        line = next((places.short_line(s) for s in places.saved_addresses(self.ctx.conversation.customer_ref or "") if f"address:{s.pk}" == address), "")
        return "" if not line or self.kept(line) else next(f"[{ref}]" for ref in reversed(REF.findall(self.as_read(self.said[-1]))) if ref.startswith("endereço "))

    def kept(self, line: str) -> bool:
        """O endereço que ele escreveu nesta fala, se escreveu algum, é este."""
        written = [ref for ref in REF.findall(self.as_read(self.said[-1])) if ref.startswith("endereço ")]
        return not written or _place(self.veil.known.get(written[-1], "")) <= _place(line)

    def _notes_read(self, notes: str) -> str:
        """A observação como a IA a lê: o que é pessoal vira referência, e que há restrição ela sabe; qual é, só a cozinha e o cliente."""
        return self.veil.hide(re.sub(rf"{ALLERGY}[^.]*\.", "(ele citou alergia ou restrição; a equipe lê qual é no pedido)", str(notes)))
