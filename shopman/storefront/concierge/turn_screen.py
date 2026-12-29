"""A loja como o turno a vê: as projections da Loja, em texto com marcadores. O que é pessoal a IA lê como marca (``turn_veil``)."""
from __future__ import annotations

import math
import re
from datetime import date, timedelta

from django.utils import formats, timezone
from django.utils.dateparse import parse_datetime
from shopman.offerman.service import CatalogService
from shopman.orderman.models import Order
from shopman.utils.formatting import format_clock
from shopman.utils.monetary import format_money

from shopman.shop.config import ChannelConfig
from shopman.shop.conversational.turn import Choices, Option, Scene
from shopman.shop.models import Shop
from shopman.shop.policies.order_payment import conversation_payment_methods
from shopman.shop.projections.cart import build_cart
from shopman.shop.services import business_calendar as calendar
from shopman.shop.services import cart as cart_service
from shopman.shop.services.channel_policy import resolve_channel_policy
from shopman.shop.services.channel_switch import is_channel_active
from shopman.shop.services.copy_assist import brand_voice
from shopman.storefront.presentation import cart as page
from shopman.storefront.presentation.catalog import build_catalog
from shopman.storefront.presentation.public_information import build_public_faq
from shopman.storefront.presentation.status import payment_method_label

from . import address as places
from . import tools, verification
from .turn_veil import ADDRESS, Veil

DAYS_AHEAD = 4
#: O que falta para fechar, como a revisão da loja o nomeia, em palavras.
MISSING = {
    "items": "itens", "payment_method": "forma de pagamento", "fulfillment_type": "entrega ou retirada",
    "delivery_time_slot": "horário", "delivery_address": "endereço da entrega", "delivery_date": "dia",
    "delivery_address_details": "parte do endereço", "delivery_out_of_zone": "endereço dentro da área de entrega", "customer_phone": "telefone", "complement": "complemento do endereço, se tiver",
}
#: A situação do pedido numa palavra; antes destas, ele só está registrado.
STAGES = {"preparing": "em preparo", "ready": "pronto", "dispatched": "saiu", "delivered": "entregue", "completed": "entregue", "cancelled": "cancelado", "returned": "devolvido"}
NEAR = {0: "hoje", 1: "amanhã"}
MODES = {"delivery": "Entrega", "pickup": "Retirada"}
MENU, OTHER_TIME = 5, "Se preferir outro horário, é só dizer."  # mais opções que isto não cabem numa mensagem
#: Como a restrição que o cliente contou fica na observação do pedido.
ALLERGY = "Alergia ou restrição citada pelo cliente: "
#: O nome dela no que o sigilo guarda: a conversa a guarda, em cada pedido dela.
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


def packs(name: str, qty) -> str:
    """O item que o cardápio vende em pacote ("pc. 4un."), contado também em unidades: é o que o cliente confere antes do sim."""
    each = re.search(r"\bpc\.? ?(\d+) ?un", name)
    return f" ({qty} {'pacote' if int(qty) == 1 else 'pacotes'} com {each[1]}: {int(qty) * int(each[1])} unidades)" if each and int(qty) else ""


def money(value_q) -> str:
    return f"R$ {format_money(int(value_q or 0))}"


def day_name(day: date, today: date) -> str:
    """O dia como se fala: hoje, amanhã, quarta (30/12)."""
    return NEAR.get((day - today).days) or f"{weekday(day)}, {day:%d/%m}"


def _place(text: str) -> set[str]:
    """As palavras que dizem onde é: o nome da rua e os números."""
    return {word for word in re.findall(r"\w+", places._fold(text)) if word.isdigit() or len(word) > 3} - {"avenida", "alameda", "travessa", "numero"}


#: O que tem número e não é o da casa: o CEP e o complemento. Só para comparar dois endereços; o que se grava é a resposta inteira dele.
_NOT_HOUSE = re.compile(r"\b(?:\d{5}-?\d{3}|(?:ap(?:to?|artamento)?|bl(?:oco)?|sala|casa|torre|lote|quadra)\.? ?[\da-z]{1,4}|\d{1,2} ?[oa]? andar)\b")


def _street(said: str) -> set[str]:
    """O que um trecho dele diz de rua e número, sem CEP nem complemento; vazio, se não traz número de rua ("no trabalho", "apto 12")."""
    found = re.match(r"\D*\d+", _NOT_HOUSE.sub(",", places._fold(said)))
    return _place(found[0]) if found else set()


def _is_there(said: str, line: str) -> bool:
    """O trecho fala deste endereço: o mesmo número e, se diz a rua, palavra dela."""
    numbers, words = ({word for word in _street(said) if word.isdigit() is digits} for digits in (True, False))
    return bool(numbers) and numbers <= _place(line) and (not words or bool(words & _place(line)))


def tax_id_line(data: dict) -> list[str]:
    """O CPF ou CNPJ da nota, para ele conferir sem o número inteiro na conversa."""
    number = str((data.get("fiscal") or {}).get("tax_id") or "")
    return [f"{'CPF' if len(number) == 11 else 'CNPJ'} na nota: final {number[-2:]}"] if number else []


def weekday(day: date) -> str:
    return formats.date_format(day, "l").lower().removesuffix("-feira")


def day_words(day: date, today: date) -> str:
    near, full = NEAR.get((day - today).days), f"{formats.date_format(day, 'l').lower()}, {formats.date_format(day, 'd/m')}"
    return f"{near} ({full})" if near else full


#: A voz da casa termina com uma ordem para quem pede um texto só (``copy_assist``). Não é voz: aqui a resposta é o objeto do turno.
ONE_TEXT = re.compile(r"\s*Responda APENAS com o texto pedido[^.]*\.")


def catalog_for(channel_ref: str, day: date, session=None) -> tuple:
    """O cardápio de um dia, como a sacola ``session`` (ou nenhuma) o pode pedir. O dia vai sempre dito: sem ele, a loja responde o maior número de qualquer dia próximo."""
    return tuple({item.sku: item for item in build_catalog(channel_ref=channel_ref, target_date=day, session=session).items}.values())


class Screen:
    def __init__(self, ctx, said: list[str], veil: Veil | None = None) -> None:
        self.ctx = ctx
        self.said = said  # as falas do cliente, como ele escreveu
        self.veil = veil or Veil()  # o que a IA lê no lugar do que é pessoal
        self.as_read, self.as_written = self.veil.cover, self.veil.restore  # o texto da casa; as palavras dele passam por ``hide``
        #: O número provado (ADR-050): sem ele, nem pedido, nem endereço, nem nome desta pessoa aparecem.
        self.proven = tools.proven(ctx)
        #: Desligado no Gestor, ou a casa em só leitura: aqui se informa, e nada se vende nem se muda. A trava de verdade é a do registro.
        self.off = not is_channel_active(ctx.channel_ref) or self.proven and not tools.may_change(ctx)
        self._shelf = None
        self.sent, self.limited = False, []  # se o link ou o código para pagar vai nesta resposta; o que a loja recusou nesta fala
        self._was, self._cited = self._bag(), set()  # a sacola no começo desta fala, e os itens de que ela tratou

    def voice(self) -> str:
        return (f"{VOICE.format(house=Shop.load().name)}\n\nComo a casa escreve (vale para o texto de `say`; a sua resposta continua sendo o objeto JSON):\n\n"
                f"{ONE_TEXT.sub('', brand_voice())}")

    def _session(self):
        """A sacola desta conversa, só com o número provado: a que ficou aberta de antes pode ser de outra pessoa."""
        return tools.shown_session(self.ctx)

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
        choose = {item.sku for item in plain if any(group["min"] for group in item.option_groups)}
        rows, self.items = [], {}
        for item in plain:
            adjustment = item.quote.adjustments[0] if item.quote.adjustments else None
            facts = {"name": item.name, "price": money(item.quote.final_unit_price_q),
                     "size": (item.unit_weight_label or "").replace("peça de ", ""), "about": (item.short_description or "").rstrip("."),
                     "promotion": str(adjustment.badge_label or adjustment.label) if adjustment else ""}
            rows.append(" | ".join(part for part in (
                item.sku, item.name, facts["price"], facts["size"], facts["promotion"] and f"promoção: {facts['promotion']}",
                "precisa de uma escolha que se faz pelo site (`send_link`)" if item.sku in choose else "",
                facts["about"], "acha-se por: " + ", ".join(item.tags) if item.tags else "") if part))
            self.items[item.sku] = {k: v for k, v in facts.items() if v}
        others = sorted(p.name for p in CatalogService.search(limit=1000) if p.sku not in self.items)
        faq = build_public_faq(channel_ref=self.ctx.channel_ref, shop=Shop.load())
        self.answers = {f"faq:{entry.ref}": {"answer": entry.answer, "question": entry.question} for entry in faq}
        self._shelf = (
            "# Cardápio\n\nReferência | nome | preço | tamanho | descrição | palavras que levam a ele, que não são o nome dele. Campos para marcador: `name`, `price`, `size`, "
            "`promotion`. Quantos há em cada dia está na tela, que muda a cada mensagem.\n\n" + "\n".join(rows)
            + "\n\nExistem na casa, mas não se vendem por aqui: " + ", ".join(others)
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
            now = next((found[sku] for found in by_day.values() if sku in found), None)
            price = money(now.quote.final_unit_price_q) if now else facts["price"]
            cells = [] if sku in choose else ["não" if fields.get(f"quantity@{day}") == "0" else " ".join(p for p in (fields.get(f"quantity@{day}", "tem"), f"({fields[f'hour@{day}']})" if f"hour@{day}" in fields else "") if p)
                     for day, fields in there.items()]
            if price != facts["price"]:
                facts["price"] = price  # o preço nesta sacola, quando é outro
                cells.append(f"preço nesta sacola: {price}")
            elif set(cells) <= {"não"} or set(cells) <= {"tem"}:
                if cells:
                    (none if "não" in cells else always).append(sku)
                continue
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
        choices, about = {}, {}
        waits = ChannelConfig.for_channel(self.ctx.channel_ref).payment.timeout_minutes
        facts["now"] = {"hour": format_clock(now), "pix": f"{waits} minutos"}
        lines = [f"Agora: {day_words(today, today)}, {facts['now']['hour']}. A loja está "
                 f"{'aberta' if calendar.current_business_state().is_open else 'fechada'}."]
        if self.off:
            lines.append("A loja desligou os pedidos por esta conversa agora: nada entra na sacola, e pedido não se registra nem se muda por aqui. "
                         "Se ele quer pedir, diga isso; quem segue com ele é a equipe.")
        rows, open_days = [], calendar.available_dates(max_count=DAYS_AHEAD)
        for offset in range(8):
            day = today + timedelta(days=offset)
            hours = calendar.selling_hours_for(day) if calendar.is_open_on(day) else None
            span = f"{format_clock(hours[0])} às {format_clock(hours[1])}" if hours else "fechada"
            facts[day.isoformat()] = {"day": day_name(day, today), "on": self.spoken(day.isoformat()), "weekday": weekday(day), "date": f"{day:%d/%m}", "hours": span}
            rows.append(f"{day.isoformat()} {day_words(day, today)}: {span}")
        lines.append("Dias (referência, dia, funcionamento; campos `day`, `on` (o dia já com no ou na) e `hours`):\n  " + "\n  ".join(rows))
        choices["days"] = Choices("days", "Para que dia?", tuple(Option(d.isoformat(), day_words(d, today)) for d in open_days))
        modes = [m for m in MODES if m in resolve_channel_policy(self.ctx.channel_ref).fulfillment_types]
        choices["modes"] = Choices("modes", f"Seria para {' ou '.join(MODES[m].lower() for m in modes)}?", tuple(Option(m, MODES[m]) for m in modes))
        methods = self.payments()
        choices["payments"] = Choices("payments", "Como gostaria de pagar?", tuple(Option(*method) for method in methods.items()))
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
                choices |= {name: Choices(name, "Que horário?", tuple(Option(ref, label) for ref, label in slots), OTHER_TIME if len(slots) > MENU else "") for name in names}
            name = "times:DIA" + ("" if len(options) == len(shown) else f":{options[0]}")
            lines.append(f"Horários de {' e '.join(MODES[o].lower() for o in options)} para {', '.join(day_words(d, today) for d in days)}: "
                         f"{'; '.join(label[:1].lower() + label[1:] for _, label in slots)} (para mostrar, lista `{name}`, como `{name.replace('DIA', str(days[0]))}`)")
        if cart is None:
            lines.append(("Sacola: vazia." if self.proven else "Sacola: não abre por aqui.") + (f" Dia escolhido: {day_words(chosen, today)}." if chosen else "")
                         + (f" Observação: {self._notes_read(data['order_notes'])}" if data.get("order_notes") else ""))
        else:
            missing = self._missing(session, data, cart)
            facts["cart"] = {k: v for k, v in {
                "total": cart["total"], "fee": cart["delivery_fee"],
                "count": str(cart["count"]), "day": day_words(chosen, today) if chosen else "",
                "slot": cart["fulfillment"]["slot_label"], "missing": ", ".join(missing),
                "minimum": str((cart.get("minimum_order") or {}).get("message") or ""),
            }.items() if v}
            view = self._cart_view(session)
            facts["cart"] |= {k: v for k, v in (("promotion", view["promoted"]), ("subtotal", view["subtotal"]), ("adjusted", "; ".join(view["order"]))) if v}
            for sku, _, qty, total, _ in view["lines"]:
                facts.setdefault(sku, {}).update(in_cart=str(qty), in_cart_total=total)
            rows = [f"{sku} {name}: {qty} por {total}" + (f" ({short})" if short else "") for sku, name, qty, total, short in view["lines"]] + view["order"]
            rows.append("entrega ou retirada: " + (MODES.get(mode, "não escolhido"))
                        + f"; dia da sacola inteira: {day_words(chosen, today) if chosen else 'hoje, se nada for dito'}"
                        + f"; horário: {cart['fulfillment']['slot_label'] or 'não escolhido'}"
                         + (f"; endereço: {self._which(data['delivery_address']) if data.get('delivery_address') else 'não informado'}" if mode == "delivery" else "")
                         + f"; pagamento: {methods.get((data.get('payment') or {}).get('method'), 'não escolhido')}")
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
                  + f"; cobrados ao registrar, e o Pix sem pagamento em {waits} minutos solta a reserva)."]
        if asked := verification.current(self.ctx.conversation):
            facts["team"] = {"until": verification.promised_label(asked)}
            lines.append(f"A equipe já está com a pergunta dele, e a casa disse que responde até {facts['team']['until']}. Ele leu isso: não anuncie de novo.")
        for order in self.orders():
            ref = order["order_ref"]
            can = [tools.OFFER_GESTURES[a["ref"]] for a in order["actions"] if a.get("enabled") and a["ref"] in tools.OFFER_GESTURES]
            facts[ref] = {k: v for k, v in {
                "ref": ref, "state": order["line"], "received": order["received"], "due": order["due"], "until": order["until"], "mode": MODES["delivery" if order["delivery"] else "pickup"],
                "total": order["total"], "when": order["when"], "items": ", ".join(order["items"]), "link": order["tracking_url"], "made": order["created_at"]}.items() if v}
            lines.append(f"Pedido do cliente {ref}, feito {order['created_at']}. Situação: {order['stage']}. Pagamento: {order['money']}. A página dele diz: {order['title']}. {order['message']} "
                         f"Itens: {', '.join(order['items'])}. {facts[ref]['mode'] + ': ' + order['when'] + '. ' if order['when'] else ''}Total {order['total']}. "
                         f"{'Falta pagar: `pay_order` manda o código ou o link. ' if order['needs_payment'] else ''}"
                         f"Neste pedido, por aqui, só dá para: {', '.join(can) or 'nada'}; não ofereça outra mudança, que é com a equipe. (campos `when`, `items`, `total`, `received`, `due`, `until`, `link`)")
        if not self.proven:
            facts["site"] = {"link": tools.public_site_url()}
            lines.append("O número desta conversa ainda não foi confirmado: sacola, pedidos e cadastro não abrem por aqui. Quem quer pedir "
                         "segue pelo site (`{site.link}`).")
        if self.proven and self.ctx.conversation.customer_name:
            facts["customer"] = {"name": self.ctx.conversation.customer_name.split()[0]}
            lines.append("O nome do cliente entra por `{customer.name}`; use pouco.")
        else:
            lines.append("Aqui não há o nome do cliente. Nice é o seu nome, o de quem atende.")
        return Scene("\n".join(lines), facts, choices, about)

    def orders(self) -> list[dict]:
        """Os últimos pedidos desta pessoa, só com o número provado: ``line``, a frase de estado da página do pedido; ``stage`` e ``paid``, a
        situação e o pagamento numa palavra."""
        found = []
        for order in (tools.order_status(self.ctx).get("orders") or [])[:2] if self.proven else []:
            limit = parse_datetime(str(order["deadline_at"] or "")) if order["needs_payment"] else None
            left = max(0, math.ceil((limit - timezone.now()).total_seconds() / 60)) if limit else 0
            until = calendar.format_deadline(limit) + (f" (falta{'m' * (left > 1)} {left} minuto{'s' * (left > 1)})" if 0 < left < 60 else "") if limit else ""
            partly = f"já pago {order['received']}, falta {order['due']}" if order["due"] else ""
            found.append(order | {
                "line": f"Pedido {order['order_ref']}: {order['title']}{until and ', até ' + until}." + ("" if order["needs_payment"] else f" {order['message']}") + (f" Pagamento: {partly}." if partly else ""),
                "stage": STAGES.get(order["status"], "registrado"), "money": partly or order["paid"] + (until and " até " + until), "until": until,
                "sure": order["paid"] == "recebido" or order["status"] not in {Order.Status.NEW, *Order.TERMINAL_STATUSES} and not order["needs_payment"]})
        return found

    def payments(self) -> dict[str, str]:
        """As formas de pagamento desta conversa, com o nome que a Loja dá a cada uma. O que não está aqui não vale."""
        return {method: payment_method_label(method) for method in conversation_payment_methods(self.ctx.channel_ref)}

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
        return f"{self.spoken(day).capitalize()} a loja {f'abre das {format_clock(hours[0])} às {format_clock(hours[1])}' if hours else 'não abre'}."

    def _missing(self, session, data: dict, cart: dict) -> list[str]:
        """O que a revisão da loja diria que falta, sem gravar revisão nenhuma."""
        mode, slot = data.get("fulfillment_type"), str(data.get("delivery_time_slot") or "")
        address, parts = data.get("delivery_address"), data.get("delivery_address_structured") or {}
        day, outside = tools._parse_date(str(data.get("delivery_date") or "")), mode == "delivery" and address and data.get("delivery_zone_error")
        details = places.missing_words(parts) or ([] if "complement" in parts else ["complement"]) if mode == "delivery" and address and not outside else []
        words = [MISSING.get(name, name) for name, lacks in (
            ("fulfillment_type", not mode), ("delivery_date", not data.get("delivery_date")), ("delivery_address", mode == "delivery" and not address),
            ("delivery_out_of_zone", outside), *((name, True) for name in details),
            ("delivery_time_slot", not slot), ("payment_method", (data.get("payment") or {}).get("method") not in self.payments())) if lacks]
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
        subtotal = money(summary.lines_subtotal_q) if order else ""
        return {"promoted": promoted, "subtotal": subtotal, "order": [f"Subtotal: {subtotal}", *order] if order else [], "total": money(data.grand_total_q),
                "lines": [(line.sku, line.name, line.qty,
                           line.line_total_display + (f" (antes {line.line_total_struck_display})" if line.line_total_struck_display else "") + packs(line.name, line.qty),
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
        rows = [f"Endereço: {line}" + (f", {extra}" if extra and extra not in line else "")] if data.get("fulfillment_type") == "delivery" and line else []
        return rows + tax_id_line(data)

    def _rows_read(self, rows: list[str], notes: tuple[str, ...] = ()) -> str:
        """As linhas como a IA as lê: que há restrição ela sabe, e qual não; do endereço, de onde veio. ``notes``: as observações que elas trazem."""
        def read(row: str) -> str:
            for note in filter(None, notes):
                row = row.replace(note, self._notes_read(note))
            row = re.sub(r"^(CPF|CNPJ) na nota: final .*", r"\1 na nota: anotado", row)
            return f"Endereço: ({self._which(row)}, escrito aqui para o cliente conferir)" if row.startswith("Endereço: ") else row

        return "\n".join(map(read, rows))

    def _which(self, line: str) -> str:
        """De onde veio este endereço, sem dizê-lo: do que o cliente escreveu na conversa, ou do cadastro."""
        written = any(mark == ADDRESS and _is_there(said or "", line) for marks in self.veil.marks for mark, said in marks)
        saved = [f"address:{s.pk}" for s in places.saved_addresses(self.ctx.conversation.customer_ref or "") if _place(places.short_line(s)) <= _place(line)]
        return f"{saved[0]}, do cadastro" if saved else f"{ADDRESS}, que ele escreveu" if written else "outro que ele informou"

    def kept(self, line: str) -> bool:
        """O endereço que ele escreveu nesta fala, se escreveu algum, é este."""
        written = [said for mark, said in (self.veil.marks or [[]])[-1] if mark == ADDRESS and _street(said or "")]
        return not written or _is_there(written[-1], line)

    def _notes_read(self, notes: str) -> str:
        """A observação como a IA a lê: o que é pessoal vira marca, e que há restrição ela sabe; qual é, só a cozinha e o cliente."""
        return self.veil.hide(re.sub(rf"{ALLERGY}[^.]*\.", "(ele citou alergia ou restrição; a equipe lê qual é no pedido)", str(notes)))
