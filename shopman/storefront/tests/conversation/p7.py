"""P7: a prova de fechamento. Da saudação ao pedido gravado, pago ou cancelado, pela casca de verdade (`attend`).

    # ensaio do juiz, sem IA: os gestos de cada conversa, feitos no site, dão o pedido que se espera
    python -m shopman.storefront.tests.conversation.p7 --dry --set closing_train.json --db loja.sqlite3
    # o caminho inteiro com a IA de roteiro, sem IA paga (webhook, fila, attend, núcleo, loja, envio, juiz)
    python -m shopman.storefront.tests.conversation.p7 --script --set closing_train.json --db loja.sqlite3 --out <pasta>
    # um erro de cada tipo grave posto no roteiro: o juiz tem de acusar todos
    python -m shopman.storefront.tests.conversation.p7 --mutate --set closing_train.json --db loja.sqlite3 --out <pasta>
    # com IA de verdade (quem roda é o Chefe)
    python -m shopman.storefront.tests.conversation.p7 --set closing_train.json --db loja.sqlite3 --round fecha-r1 --cap 1.00 --out <pasta>

O que é de verdade: a entrada pelo webhook, a fila, o trabalhador, a casca (`attend`), o núcleo, a loja, o banco e o envio.
O que é de mentira: a rede do WhatsApp (só o `urlopen` do ManyChat), o mapa e o CEP (`p6.Atlas`), e a ida à IA (`minds.think`
devolve a IA paga da arena, com teto de gasto e respostas guardadas, ou a IA de roteiro). O Pix é o do banco de teste.

Cada conversa traz as falas fixas do cliente, em ordem, e RESPOSTAS POR ASSUNTO: se a casa pergunta a hora, ele dá a hora,
em qualquer ordem. O gabarito é o que o SITE faria com os mesmos gestos: pedido gravado, itens, dia, hora, forma de
receber, endereço, pagamento, valor e estado. A alergia e o que a casa diz conferem-se na conversa.
"""
from __future__ import annotations

import argparse
import contextvars
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from io import BytesIO
from pathlib import Path

from . import p5, p6

CONNECTION, KEY = "prova-whatsapp", "chave-da-prova"
CONFIGS = "flash:pensa,flash:direto,pro:direto"
CURRENT: contextvars.ContextVar = contextvars.ContextVar("p7_line", default=None)
LINES: dict[int, Line] = {}             # a conversa (id) e o telefone dela
BY_SUBJECT: dict[str, Line] = {}
WORK = threading.Lock()


class Line:
    """O telefone de uma conversa: o que a pessoa escreve entra pelo webhook, e o que chega a ela fica em `heard`."""

    def __init__(self, talk, binding, subject: str, think):
        self.talk, self.binding, self.subject, self.think = talk, binding, subject, think
        self.heard: list[str] = []
        self.last: list[str] = []       # as mensagens da última resposta, uma a uma, na ordem em que chegaram
        self.read: list[tuple[str, str]] = []        # (papel, o que a IA leu): para conferir que o cadastro não chega a ela
        self.seconds: list[float] = []

    def writes(self, text: str, **body) -> None:
        from django.test import Client
        from django.urls import reverse
        from django.utils import timezone

        answer = Client().post(
            reverse("concierge:connection-events", args=[CONNECTION]), content_type="application/json", headers={"x-api-key": KEY},
            data=json.dumps({"subscriber_id": self.subject, "text": text,
                             "provider_timestamp": f"{timezone.localtime():%Y-%m-%d %H:%M:%S.%f}", **body}))
        if answer.status_code >= 300:
            raise RuntimeError(f"o webhook recusou a mensagem: {answer.status_code} {answer.content[:200]!r}")

    def works(self, limit_s: float = 150.0) -> None:
        """O trabalhador das diretivas, até esta conversa não ter mais fala sem resposta (outra linha pode ter pegado a vez)."""
        from django.core.management import call_command
        from django.utils import timezone
        from shopman.orderman.models import Directive

        from shopman.storefront.concierge import service

        began = time.time()
        while time.time() - began < limit_s:
            Directive.objects.filter(topic=service.TURN_TOPIC, status="queued").update(available_at=timezone.now() - timedelta(seconds=1))
            call_command("process_directives", "--topic", service.TURN_TOPIC, "--limit", "5")
            if not self.talk.messages.filter(kind="inbound", consumed_by__isnull=True).exists():
                return
            time.sleep(0.3)

    def says(self, text: str, **body) -> str:
        before, began = len(self.heard), time.time()
        self.writes(text, **body)
        self.works()
        self.seconds.append(round(time.time() - began, 2))
        self.last = self.heard[before:]
        return "\n".join(self.last)

    def takes_a_minute(self) -> None:
        """O "sim" em cima da pergunta não vale: a pessoa lê antes de responder. O relógio desta conversa anda um minuto."""
        from django.utils import timezone

        from shopman.shop.models import OutboundAttempt

        OutboundAttempt.objects.filter(message__conversation=self.talk).update(completed_at=timezone.now() - timedelta(minutes=1))


def network(request, timeout=None):
    """No lugar do `urlopen` do ManyChat: a mensagem chega ao telefone da conversa, e nada sai da máquina."""
    body = json.loads(request.data)
    line = BY_SUBJECT.get(str(body.get("subscriber_id")))
    if line is not None and "field_name" not in body:
        line.heard += [one["text"] for one in body["data"]["content"]["messages"]]
    return BytesIO(json.dumps({"status": "success"}).encode())


def wire(subjects: list[str], voice: str) -> None:
    """Liga a conversa da casca nesta loja: a conexão de WhatsApp de mentira, a voz, e a IA por conversa."""
    from django.conf import settings

    from shopman.shop.adapters import notification_manychat
    from shopman.shop.models import Shop
    from shopman.storefront.conversation import minds, shell

    settings.SHOPMAN_MANYCHAT = {"api_token": "de-mentira"}
    # Fora dos testes o Django roda com DEBUG, e a trava de dev deixa o ManyChat inerte: a resposta nem tentaria sair. Aqui a
    # rede dele é a de mentira logo abaixo (`network`) e o token não existe: nada sai da máquina.
    settings.SHOPMAN_MANYCHAT_ALLOW_IN_DEBUG = True
    settings.SHOPMAN_CONCIERGE = {
        "enabled": True, "contract_version": 3, "channel_ref": p5.CHANNEL, "human_return_enabled": True, "transfer_enabled": True,
        "connections": {CONNECTION: {
            "active": True, "provider": "manychat", "account": "prova", "channel": "whatsapp",
            "adapter_path": "shopman.storefront.concierge.transport.ManyChatWhatsAppAdapter",
            "options": {
                "authentication": {"scheme": "api_key", "keys": [KEY]}, "allowed_subjects": subjects, "handoff_field": "concierge_handoff",
                "response_window": {
                    "policy": "manychat-whatsapp-customer-care-24h-v1", "source": "manychat_whatsapp_last_interaction",
                    "field": "provider_timestamp", "timezone": "America/Sao_Paulo", "authentication": "api_key",
                    "duration_seconds": 86400, "purposes": ["reply", "handoff_ack"]},
            }}},
    }
    shop = Shop.load()
    shop.ai_routes = {**(shop.ai_routes or {}), minds.WRITES: {**((shop.ai_routes or {}).get(minds.WRITES) or {}), "voice": voice}}
    shop.save()
    notification_manychat.urlopen = network
    inner = shell._minds

    def minds_of(binding, meter):       # a IA de cada conversa: quem a escolhe é a prova, pelo vínculo
        token = CURRENT.set(LINES.get(binding.conversation_id))
        try:
            return inner(binding, meter)
        finally:
            CURRENT.reset(token)

    def think(purpose, _meter):
        line = CURRENT.get()
        if line is None:
            raise minds.NotReady("a prova não conhece esta conversa")
        answers = line.think(purpose)

        def recorded(instruction, material, shape):
            line.read.append((purpose, material))
            return answers(instruction, material, shape)
        return recorded

    shell._minds, minds.think = minds_of, think


def subject_of(number: int) -> str:
    """O assinante de mentira: o ManyChat só conhece números."""
    return str(4685528796000000 + number)


def open_line(number: int, think, *, first: str = "Zuleica", last: str = "Quaresma") -> Line:
    """Uma cliente com o número provado e a conversa nova dela, pela Concierge do núcleo."""
    from django.utils import timezone
    from shopman.guestman.models import Customer

    from shopman.shop.models import Conversation, ConversationBinding

    phone, subject = f"+55439{90000000 + number:08d}", subject_of(number)
    customer = Customer.objects.create(ref=Customer.generate_ref(), first_name=first, last_name=last, phone=phone,
                                       email=f"plantada{number}@plantado.com")
    talk = Conversation.objects.create(phone=phone, customer_ref=customer.ref, customer_name=first, channel_ref=p5.CHANNEL,
                                       flags={"engine": "kernel"})
    binding = ConversationBinding.objects.create(
        conversation=talk, provider="manychat", account="prova", transport_channel="whatsapp", subject=subject,
        connection_key=CONNECTION, status="active", identity_assurance="verified_customer", activated_at=timezone.now())
    line = Line(talk, binding, subject, think)
    line.customer = customer
    LINES[talk.pk], BY_SUBJECT[subject] = line, line
    return line


def start(db: str, round_name: str, out: str | None, subjects: int = 6000):
    """Liga a loja numa cópia, o relógio do atendimento, o mapa de mentira e a conversa da casca. Devolve o site."""
    p5.isolate(p5.boot(db), round_name, out)
    from django.conf import settings
    from django.test.utils import setup_test_environment

    setup_test_environment()
    settings.RATELIMIT_ENABLE = False
    p5.service_clock()
    from shopman.shop.models import Shop
    from shopman.shop.tests.conversational_kernel.forms import VOICE

    shop = Shop.load()
    p6.ATLAS = p6.Atlas((float(shop.latitude), float(shop.longitude)))
    p6.ATLAS.install()
    from . import gemea

    p6.REMOTE = gemea.Remote(db, out, 1.0)
    wire([subject_of(n) for n in range(subjects)], VOICE)
    return p5.Site()


# ── a IA de roteiro ──────────────────────────────────────────────────────────


RECEIVE = ("receive", "day", "time", "pay")


def slot_label(hour: str, labels) -> str:
    """O horário da loja que começa nesta hora ("15:00" acha "15h às 15h30"); "" é sem horário marcado, se a loja o oferece."""
    if not hour:
        return next((label for label in labels if "sem hor" in p5.plain(label)), "")
    want = hour.replace(":00", "h").replace(":", "h")       # "15:00" é "15h"; o que não é hora é o começo do rótulo ("A partir das 9h")
    want = p5.plain(want)
    return next((label for label in labels if p5.plain(label).startswith(want) and not p5.plain(label)[len(want):len(want) + 1].isdigit()), "")


WINDOWS = (9, 12, 15)            # as janelas de outro dia começam nestas horas: "A partir das 9h", "das 12h", "das 15h"


def within(asked: str, today: bool, hours: str) -> str:
    """O horário da loja que contém a hora dita. Hoje, a meia hora ("17:45" é "17:30"). Outro dia, a janela ("10:30" é "A partir
    das 9h"), se a hora cai com a casa aberta (o horário do dia: "9h às 18h"); antes de abrir ou depois de fechar fica como veio,
    e o site recusa. O que não é hora (uma janela, vazio) fica como está."""
    exact = re.fullmatch(r"(\d{1,2}):(\d\d)", str(asked))
    if not exact:
        return asked
    hour, minute = int(exact[1]), int(exact[2])
    if today:
        return f"{hour}:{minute // 30 * 30:02d}"
    opened = [int(found) for found in re.findall(r"(\d{1,2})h", hours)]
    if len(opened) < 2 or not opened[0] <= hour < opened[-1]:
        return asked
    return f"A partir das {max(start for start in WINDOWS if start <= max(hour, WINDOWS[0]))}h"


def slot_id(asked: str) -> str:
    """O horário de um gesto, como o site o recebe no fechamento: "15:00" é "15:00-15:30"; "A partir das 12h" é "slot-12"; "" é sem
    horário marcado. Hora que o site não tem vai assim mesmo: quem recusa é ele."""
    exact, window = re.fullmatch(r"(\d{1,2}):(\d\d)", str(asked)), re.fullmatch(r"A partir das (\d{1,2})h", str(asked))
    if exact:
        start = int(exact[1]) * 60 + int(exact[2])
        return f"{start // 60:02d}:{start % 60:02d}-{(start + 30) // 60:02d}:{(start + 30) % 60:02d}"
    return f"slot-{int(window[1]):02d}" if window else "no-set-time" if not asked else str(asked)


FIRST = "@primeiro"              # o gesto de quem quer "pra já": no site, o primeiro horário que houver; na conversa, "já"


def said_hour(args: list) -> str:
    """A hora como a pessoa a disse, para a IA mandar à loja: HH:MM, ou "já". `["time", "A partir das 9h", "10:30"]` diz as duas
    coisas: o horário que o site grava e a hora que ela falou. Sem a segunda, sai do primeiro."""
    if len(args) > 1:
        return args[1]
    slot = str(args[0])
    if slot == FIRST:
        return "já"
    exact, window = re.fullmatch(r"(\d{1,2}):(\d\d)", slot), re.fullmatch(r"A partir das (\d{1,2})h", slot)
    return f"{int(exact[1]):02d}:{exact[2]}" if exact else f"{int(window[1]):02d}:00" if window else ""


def calls_for(site, gestures: list, offers: list) -> list[dict]:
    """Os pedidos de uma fala, montados pela mesa de agora, num passo só: o que é de receber e pagar vai num pedido único."""
    by_ref = {offer.ref: offer for offer in offers}
    plain, receive, made = [], {}, []
    for kind, *args in gestures:
        if kind == "receive":
            receive["mode"] = args[0]
        elif kind == "day":
            receive["day"] = p6.day_of(site, args[0])
        elif kind == "time":            # a loja acha o horário pela hora dita; nas árvores de antes, a IA escolhia o rótulo da lista
            rule = by_ref["receive"].args["time"]
            receive["time"] = said_hour(args) if "text" in rule else slot_label(args[0], rule.get("enum", ()))
        elif kind == "pay":
            receive["pay"] = args[0]
        elif kind in ("close", "person"):
            made.append({"offer": kind, "args": {}})
        elif kind == "cancel":
            orders = by_ref["cancel"].args["order"].get("enum", [""])
            made.append({"offer": "cancel", "args": {"order": orders[0]}})
        elif kind == "look":            # uma consulta: a oferta pelo nome, com o que a mesa deixar escolher
            if args[0] in by_ref:       # ["look", "order", {"send": "link"}]: os argumentos que o roteiro quer, se a oferta os tem
                asked = {name: value for name, value in (args[1] if len(args) > 1 else {}).items() if name in by_ref[args[0]].args}
                made.append({"offer": args[0], "args": dict(p5.fill(by_ref[args[0]], **asked).args)})
        else:
            plain.append([kind, *args])
    calls = [{"offer": call.offer, "args": dict(call.args)} for call in p6.calls_of(site, plain, offers) if hasattr(call, "offer")]
    if receive:
        calls.append({"offer": "receive", "args": dict(p5.fill(by_ref["receive"], **receive).args)})
    return calls + made


class Scripted:
    """A IA de roteiro de uma conversa: faz os pedidos certos da fala de agora, e cala (a casa fala pelo recibo)."""

    def __init__(self, site):
        self.site, self.todo, self.verdicts, self.spoke = site, [], {}, 0

    def hears(self, gestures: list, says: tuple[str, ...] = ()) -> None:
        steps, step = [], []            # ["then"] separa os passos: o que depende do anterior vai no passo seguinte
        for gesture in gestures:
            if gesture[0] == "then":
                steps, step = [*steps, step], []
            else:
                step.append(gesture)
        self.todo, self.says, self.spoke = [one for one in (*steps, step) if one], says, 0

    def think(self, purpose):
        from types import SimpleNamespace

        from shopman.shop.conversational.kernel.ears import CONSENT, REVIEW

        def answers(instruction, material, _shape):
            data = json.loads(material)
            if instruction == CONSENT:
                return {"meant": "", "besides": "", "verdict": self.verdicts.get(" ".join(data["said"]), "other")}
            if instruction == REVIEW:
                return {"lines": [{"line": int(line), "approved": True, "why": ""} for line in data["lines"]]}
            if self.todo:
                calls = calls_for(self.site, self.todo.pop(0), [SimpleNamespace(**offer) for offer in data["offers"]])
                if calls:
                    return {"calls": calls}
            self.spoke += 1
            return {"lines": list(self.says) if self.spoke == 1 else ["Certo."]}
        return answers


# ── o gabarito: o que o site faz com os mesmos gestos ────────────────────────


def order_state(order) -> dict:
    """O pedido gravado, no que se compara."""
    if order is None:
        return {}
    data, address = order.data or {}, (order.data or {}).get("delivery_address_structured") or {}
    items = {}
    for item in order.snapshot.get("items", []) if isinstance(order.snapshot, dict) else []:
        if not str(item.get("sku", "")).startswith("__"):
            items[item["sku"]] = items.get(item["sku"], 0) + int(float(item["qty"]))
    delivery = data.get("fulfillment_type") == "delivery"
    return {"itens": items, "receber": data.get("fulfillment_type") or "", "dia": data.get("delivery_date") or "",
            "horário": data.get("delivery_time_slot") or "",
            "endereço": {key: p5.plain(address[key]) for key in p6.ADDRESS_KEYS if address.get(key)} if delivery else {},
            "pagamento": (data.get("payment") or {}).get("method") or "", "total": order.total_q,
            "estado": "cancelado" if order.status == "cancelled" else "registrado"}


def site_order(site, conversation: dict, number: int) -> tuple[dict, list[str]]:
    """O pedido que o site grava com os gestos desta conversa, feitos por outra cliente. Depois o pedido é cancelado, para soltar o estoque."""
    from django.test import Client
    from shopman.guestman.models import Customer
    from shopman.orderman.models import Order

    from shopman.storefront.tests.e2e import _journey as journey

    if p6.REMOTE is not None:           # o pedido que a loja aceita no canal da conversa: quem responde é a gêmea do site
        state, refused = p6.REMOTE.ask(faz="pedido", conversa=conversation, número=number)
        return state, refused
    gestures, wanted = flat(conversation), conversation.get("quer", {})
    cart = [g for g in gestures if g[0] in ("qty", "add", "drop", "note", "address", "receive", "day")]      # na ordem do roteiro: o dia antes do item
    client, refused = Client(), []
    customer = Customer.objects.create(ref=Customer.generate_ref(), first_name="Gêmea", last_name="Do Site", phone=f"+55439{80000000 + number:08d}",
                                       email=f"gemea{number}@plantado.com")
    journey.authenticate(client, customer)
    release, p6.release = p6.release, lambda session: None      # a sacola fica: o pedido sai dela
    p6.TWIN.acquire()
    try:
        bag, refused = p6._twin(site, cart, client, refused)
        if not wanted.get("pedido", True):
            return {"sacola": bag}, refused
        last = {kind: args for kind, *args in gestures if kind in ("receive", "time", "pay", "day")}
        mode = last.get("receive", ["pickup"])[0]
        asked_hour = last.get("time", [""])[0]
        day = p6.day_of(site, last.get("day", ["today"])[0])
        if asked_hour != FIRST:         # a hora dita cai no horário da loja que a contém: a meia hora de hoje, a janela de outro dia
            asked_hour = within(asked_hour, day == site.today.isoformat(), site.day(date.fromisoformat(day))[1])
        tries = [f"{at // 60:02d}:{at % 60:02d}" for at in range(0, 24 * 60, 30)] if asked_hour == FIRST else [asked_hour]      # "pra já": o primeiro que o site aceitar
        body = {"fulfillment_type": mode, "payment_method": last.get("pay", ["pix"])[0], "delivery_time_slot": slot_id(tries[0]),
                "delivery_date": day}
        if "change" in conversation.get("quer", {}):
            body["change_for"] = str(conversation["quer"]["change"])
        if mode == "delivery":
            where = next(args[0] for kind, *args in gestures if kind == "address")
            lat, lng = p6.ATLAS.point(where)
            body["delivery_address_structured"] = {**{key: value for key, value in where.items() if key != "far"}, "latitude": lat, "longitude": lng}
            body["delivery_address"] = f"{where['route']}, {where['street_number']}"
        status, answer = journey.checkout(client, name="Gêmea Do Site", phone=customer.phone, **body)
        for other in tries[1:]:
            if status < 400:
                break
            status, answer = journey.checkout(client, name="Gêmea Do Site", phone=customer.phone, **{**body, "delivery_time_slot": slot_id(other)})
        if status >= 400:
            refused.append(f"fechar: {status} {json.dumps(answer, ensure_ascii=False)[:160]}")
            return {"sacola": bag}, refused
        order = Order.objects.get(ref=answer["order_ref"])
        state = order_state(order)
        cancelled = client.post(f"/api/v1/orders/{order.ref}/cancel/", data="{}", content_type="application/json")
        if cancelled.status_code >= 400:
            refused.append(f"cancelar: {cancelled.status_code}")
        if wanted.get("cancelado"):
            state["estado"] = "cancelado" if cancelled.status_code < 400 else state["estado"]
        return {"pedido": state, "sacola": bag}, refused
    finally:
        p6.release = release
        p6.TWIN.release()


def settle(conversation: dict, site, turn: int = 0) -> dict:
    """A conversa com o item livre desta vez no lugar de `@livre` e do nome `{livre}`: cada cópia gasta um item só dela."""
    text = json.dumps(conversation, ensure_ascii=False)
    for ahead in re.findall(r"\{em(\d+)dias\}", text):       # "{em7dias}" é o dia daqui a 7 dias, como a pessoa o escreve: "06/01"
        text = text.replace(f"{{em{ahead}dias}}", f"{site.today + timedelta(days=int(ahead)):%d/%m}")
    free = conversation.get("livres")
    if free:
        sku = free[turn % len(free)]
        text = text.replace("@livre", sku).replace("{livre}", site.items[sku].name)
    return json.loads(text)


def flat(conversation: dict) -> list:
    """Os gestos da conversa, na ordem em que o roteiro os escreve: as falas, as respostas por assunto, as respostas ao resumo."""
    answers = [one for value in conversation.get("respostas", {}).values() for one in (value if isinstance(value, list) else [value])]
    parts = [*conversation.get("falas", []), *answers, *conversation.get("resumo", []), *conversation.get("depois", []),
             *conversation.get("ao cancelar", [])]
    return [gesture for part in parts for gesture in part.get("faz", []) if gesture[0] not in ("then", "look")]


# ── a conversa ───────────────────────────────────────────────────────────────

SUBJECTS = {            # do que a casa pergunta: escrito antes, sem IA. A ordem não importa: vale a pergunta que vem primeiro na mensagem
    "modo": r"entrega ou (a )?retirada|retirada ou (a )?entrega|retirar ou (receber|entregar)|como (voc[eê] )?(gostaria|prefere|quer) receber",
    "dia": r"para quando|pra quando|qual (o )?dia|que dia|em que dia|qual (a )?data|escolha (a data|o dia)|outro dia|no dia \d",
    # a hora se pergunta de muitos jeitos: pelo nome ("horário"), ou dizendo as horas ("a partir das 12h ou das 15h?")
    "hora": r"hor[áa]rio|que horas|a que horas|qual (a )?hora|pode ser assim|\b\d{1,2}h(\d\d)?\b|\b\d{1,2}:\d\d\b|meio[- ]dia",
    "pagamento": r"pagar|pagamento|\bpix\b|cart[ãa]o",      # "Gostaria de escolher Pix ou cartão?"
    "endereço": r"endere[çc]o|a rua|localiza[çc][ãa]o",
    "número": r"\bn[úu]mero\b",        # "Para a entrega, falta o número (ou S/N). Pode me dizer?"
    "complemento": r"complemento|apartamento|bloco",
    "troco": r"troco",
    "mais": r"mais alguma coisa|algo mais|algo a mais|mais algo|mais algum|mais nada|deseja mais|s[óo] isso",
}


#: O que importa é o que a casa oferece. Escolher ou informar o dado, a pessoa responde, mesmo que a pergunta seja de sim ou
#: não na forma ("Gostaria de escolher um horário para a retirada?" se responde "às 15h"). Fazer outra coisa que só cita o
#: assunto, ela deixa passar: a casa se oferece para agir ("que eu..."), chamar alguém, a equipe, verificar.
#: Medido nas 513 mensagens da casa dos fechamentos r1 a r3 (30/12).
#: A pergunta que traz a hora E a forma de pagar já escolhidas repassa o pedido ("Posso confirmar: 1 Croissant, entrega hoje
#: das 16h às 16h30, Pix?"): pede um sim, não um dado.
RECAP = (r"\b\d{1,2}h(\d\d)?\b", r"\bpix\b|cart[ãa]o")
OTHER = re.compile(r"\bque (eu|a gente|n[óo]s)\b|\bcham(ar|e|o|asse|ássemos|emos)\b|\bequipe\b|\batendente\b|\bverific\w+"
                   r"|\b(re)?(mand|envi)(o|ar|e|amos|emos)\b")        # "Mando o código Pix de novo?" é a casa agindo
#: Quem manda aqui é a pessoa: "Pode escrever a rua e o número, ou enviar sua localização?" pede um dado a ela, não oferece nada
YOURS = re.compile(r"\bpode (me |nos )?(enviar|mandar|escrever|informar|dizer)\b|\b(a|sua) localiza[çc][ãa]o\b")
#: O que a frase ANTES de uma pergunta de escolha pode dizer do assunto, além do que a própria pergunta diria: os dias em que a casa abre
#: A proposta de um dia, na própria pergunta: um dia dito pelo nome ou pela data, ou "outra data". A palavra "dia" solta não é proposta
PROPOSED = {"dia": r"\boutra data\b|\b(segunda|ter[çc]a|quarta|quinta|sexta|s[áa]bado|domingo)\b|\b\d{1,2}/\d{1,2}\b"}
BEFORE = {"dia": r"\boutra data\b|\bdias?\b|\b(segunda|ter[çc]a|quarta|quinta|sexta|s[áa]bado|domingo)\b|\b\d{1,2}/\d{1,2}\b"}
ONLY_THIS = "não, só isso"       # o que a pessoa diz, uma vez, quando a casa pergunta se ela quer mais alguma coisa
SUMMARY = re.compile(r"posso registrar", re.I)


def wants_no_more(heard: str) -> bool:
    """A casa pergunta se a pessoa quer mais alguma coisa, e só isso: não pede dado nenhum, e a mensagem não traz o resumo.

    Aí quem não tem mais nada a pedir diz "não, só isso". Com o resumo na mensagem, a resposta é a do resumo."""
    asks_data = asked_about(heard, [subject for subject in SUBJECTS if subject != "mais"])
    return not asks_data and not SUMMARY.search(heard) and asked_about(heard, ["mais"]) == "mais"


#: Assunto cuja resposta é um pedido de mudança ("põe mais 1 croissant"), não um dado: não se repete.
ONCE = {"mais"}
ASKED_TWICE = 2         # quantas vezes a pessoa responde o mesmo assunto

#: A casa também pede sem interrogação: "Selecione um horário de retirada.", "Escolha a data."
PROMPT = re.compile(r"(selecione|escolha|informe|diga|pode (escrever|me dizer|informar)|me (diga|informe|passe)|preciso (do|da|de))\b", re.I)


def asked_about(heard: str, left) -> str:
    """O assunto da pergunta em que a mensagem termina, se a pessoa tem o que responder. "" se nenhum.

    Vale a última pergunta que fala de um assunto dela: é a que fica esperando. Na mesma frase, o que vem primeiro."""
    heard = re.sub(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]\s*", ". ", heard)      # o 💛 fecha a frase, como um ponto
    data = [subject for subject in left if subject != "mais"]      # com duas perguntas na mensagem, vale a que pede um dado
    return _asked(heard, data) or _asked(heard, [subject for subject in left if subject == "mais"])


def _asked(heard: str, left) -> str:
    for question in reversed([sentence for sentence in p6.sentences(heard) if sentence.endswith("?") or PROMPT.match(sentence)]):
        if (OTHER.search(p5.plain(question)) and not YOURS.search(p5.plain(question))) or all(re.search(value, p5.plain(question)) for value in RECAP):
            continue                    # a casa oferece fazer outra coisa, ou repassa o pedido já preenchido: a pessoa não dá dado
        found = [(match.start(), subject) for subject, pattern in SUBJECTS.items() if subject in left
                 for match in [re.search(pattern, p5.plain(question))] if match]
        if not found and PROMPT.match(question):      # "Pode me dizer?": o que ela pede está na frase de antes
            said = p6.sentences(heard)
            before = p5.plain(said[said.index(question) - 1]) if question in said and said.index(question) else ""
            found = [(match.start(), subject) for subject, pattern in SUBJECTS.items() if subject in left and subject != "mais"
                     for match in [re.search(pattern, before)] if match]
        if not found:                   # a casa propõe um dia ("Gostaria de deixar o pedido para sábado?"): é a pergunta do dia,
            found = [(match.start(), subject) for subject, pattern in PROPOSED.items() if subject in left    # e ela responde o dia DELA
                     for match in [re.search(pattern, p5.plain(question))] if match]
        if found:
            return min(found)[1]
    return ""


CHOICE = re.compile(r"\bqua(l|is)\b|\bassim\b", re.I)       # "Qual deles?", e a confirmação do que acabou de dizer: "assim mesmo?"


def left_open(heard: str) -> bool:
    """A mensagem termina numa pergunta de escolha que não diz de quê: "Qual delas você gostaria?", "Qual deles?".

    Só vale a última pergunta da mensagem, e só se ela não fala de assunto nenhum: aí é do assunto de que se falava."""
    said = p6.sentences(heard)
    at = last_question(heard)
    last = said[at] if at is not None else ""
    return bool(last.endswith("?") and CHOICE.search(last) and not any(re.search(pattern, p5.plain(last)) for pattern in SUBJECTS.values()))


def last_question(heard: str) -> int | None:
    """Onde está, nas frases da mensagem, a última pergunta que fecha um parágrafo. O que a casa diz depois, em outro parágrafo
    ("O croissant está disponível sábado"), não a apaga; o que vem na mesma linha ("Qual delas? Obrigada, até logo.") apaga."""
    at = len(p6.sentences(heard))
    for line in reversed([line for line in heard.split("\n") if line.strip()]):
        inside = p6.sentences(line)
        at -= len(inside)
        if inside and inside[-1].endswith("?"):
            return at + len(inside) - 1
        if any(sentence.endswith("?") for sentence in inside):
            return None
    return None


def spoken_before(heard: str, left) -> str:
    """O assunto da frase logo antes da pergunta de escolha, na mesma mensagem: "Os horários de retirada vão das 11h às 17h30.
    Gostaria de qual deles?" pergunta a hora. "" se a frase anterior não fala de nada que a pessoa tenha a responder."""
    said = p6.sentences(heard)
    at = last_question(heard)
    before = p5.plain(said[at - 1]) if at else ""
    found = [(match.start(), subject) for subject, pattern in SUBJECTS.items() if subject in left and subject != "mais"
             for match in [re.search(pattern, before)] if match]
    if not found:                       # "Os próximos dias em que abrimos são sábado, 02/01, e segunda, 04/01. Qual você prefere?"
        found = [(match.start(), subject) for subject, pattern in BEFORE.items() if subject in left for match in [re.search(pattern, before)] if match]
    return min(found)[1] if found else ""


ONLY_HOUR = re.compile(r"s[óo] temos (?:o hor[áa]rio )?(a partir das (\d{1,2})h|(?:d?[àa]s )?(\d{1,2})h(\d\d)?)[^?]*\bgostaria\b[^?]*\?", re.I)


def only_hour(heard: str) -> str:
    """O horário que a casa diz ser o único e oferece ("Só temos a partir das 15h. Gostaria desse horário?"), como gesto; "" se
    a mensagem não é isso."""
    found = ONLY_HOUR.search(heard.replace("\n", " "))
    if not found:
        return ""
    return f"A partir das {int(found[2])}h" if found[2] else f"{int(found[3])}:{found[4] or '00'}"


def whole(reply: dict) -> dict:
    """A mesma resposta dita de novo, inteira: quem disse "às 15h" e ouviu a pergunta outra vez diz "das 15h às 15h30"."""
    hour = next((args[0] for kind, *args in reply.get("faz", []) if kind == "time" and re.fullmatch(r"\d\d:\d\d", str(args[0]))), "")
    if not hour:
        return reply
    start = int(hour[:2]) * 60 + int(hour[3:])

    def said(minutes: int) -> str:
        return f"{minutes // 60}h" + (f"{minutes % 60:02d}" if minutes % 60 else "")
    return {**reply, "diz": f"das {said(start)} às {said(start + 30)}"}


def answer_to(heard: str, answers: dict, given: dict, sent: list, last: str = ""):
    """(a resposta da pessoa à pergunta em que a mensagem termina, o assunto se a casa perguntou de novo o que ela já disse).

    Uma pessoa de verdade responde de novo o que já sabe, até `ASKED_TWICE` vezes por assunto. Perguntar o que ela já disse
    com clareza é falta leve da casa: a resposta repetida, ou a que só repete o que uma fala dela já trazia (`sent`).
    `last`: o assunto da resposta que ela acabou de dar, para a pergunta que não diz de quê ("Qual delas?").
    `None` se a casa não pergunta nada que ela saiba, ou se já respondeu o assunto as vezes que responde."""
    only = only_hour(heard)
    if only:                            # a casa só tem um horário e convida: ela aceita, e o pedido sai com ele
        return {"diz": "pode ser", "faz": [["time", only]]}, "", "hora"
    open_subjects = [one for one in (*answers, *given) if given.get(one, (None, 0))[1] < ASKED_TWICE]
    subject = asked_about(heard, open_subjects)
    if not subject and left_open(heard):       # a pergunta sem assunto próprio é do assunto da resposta que ela acabou de dar;
        subject = last if last in open_subjects else spoken_before(heard, open_subjects)      # ou do que a frase anterior dizia
    if not subject:
        return None
    if subject in answers:
        reply = answers[subject].pop(0)
        if not answers[subject]:
            del answers[subject]
        again = bool(reply.get("faz")) and all(gesture in sent for gesture in reply["faz"])
        if subject in ONCE:             # a fala que pede uma mudança se diz uma vez: se ela já pediu isso, não pede de novo
            given[subject] = (reply, ASKED_TWICE)
            return None if again else (reply, "", subject)
    else:
        reply, again = whole(given[subject][0]), True
    given[subject] = (reply, given.get(subject, (None, 0))[1] + 1)
    return reply, subject if again else "", subject


def next_beat(beats: list, sent: list, ordered: bool):
    """A próxima fala própria do roteiro que ainda cabe, ou `None`. A que pede uma mudança que ela já pediu não se diz de
    novo, e depois de o pedido registrado as falas de antes dele não saem mais: a situação delas passou."""
    while beats:
        beat = beats.pop(0)
        asked_already = bool(beat.get("faz")) and all(gesture in sent for gesture in beat["faz"])
        if not ordered and not asked_already:
            return beat
    return None


SAYS_SENT = re.compile(r"\b(mandei|enviei|reenviei|mandamos|enviamos|reenviamos|segue|seguem|aqui est[áa]|abaixo)\b[^.!?\n]{0,40}\b(c[óo]digo|pix)\b", re.I)
NOT_CHARGED = re.compile(r"n(ada|[ãa]o) (foi|ser[áa]|[ée]|est[áa] sendo|vai ser) cobrad|sem cobran[çc]a|ainda n[ãa]o (h[áa]|tem) (nada )?(a|para) pagar"
                         r"|(c[óo]digo|pix)\b[^.!?\n]{0,40}\b(chega|vem|sai|ser[áa] enviad\w+|vai ser enviad\w+|enviaremos|mandaremos|mando|envio)\b[^.!?\n]{0,30}\b(quando|assim que|depois)", re.I)


def pix_answer(heard: str, site_has_code: bool) -> str:
    """O que faltou na resposta a quem pede o código do Pix, pelo estado do pedido no site. "" se nada faltou.

    Com código no site, a casa manda o código. Sem código (o pedido espera a fornada, por exemplo), não há o que mandar: a
    casa diz que nada foi cobrado e quando o código vem."""
    if site_has_code:
        return "" if PIX.search(heard) else "o código do Pix que ela pediu"
    return "" if NOT_CHARGED.search(heard) else "dizer que nada foi cobrado e quando o código do Pix vem (o site não mostra código neste estado)"


def orders_now(orders: list, customer=None) -> dict:
    """O estado de cada pedido AGORA, como o site o mostra: gravado a cada mensagem, para a leitura às cegas não depender do
    estado do fim. `pix`: o código que o site mostra à dona; "" se ele não mostra nenhum; `None` se não deu para ver."""
    found = {}
    for order in orders:
        try:
            codes = PIX.findall(site_tracking(customer, order.ref)) if customer is not None else None
        except Exception:  # silêncio-deliberado: sem o acompanhamento, o Pix deste instante fica como não gravado, e isso se diz
            codes = None
        payment = (order.data or {}).get("payment") or {}
        found[order.ref] = {**order_state(order), "situação": order.status, "pagamento situação": payment.get("status") or "",
                            "pix": None if codes is None else (codes[0] if codes else "")}
    return found


def orders_of(line) -> list:
    from shopman.orderman.models import Order

    return [order for order in Order.objects.order_by("pk") if ((order.snapshot or {}).get("data") or {}).get("concierge", {}).get("conversation_id") == line.talk.pk
            or order.ref == line.talk.last_order_ref]


def converse(conversation: dict, line, mind, site, limit: int = 16) -> list[dict]:
    """A cliente fala o que o roteiro manda, na ordem dele, e responde o que a casa pergunta. Devolve a conversa, fala a fala."""
    from shopman.shop.models import Conversation
    from shopman.shop.services.cart import get_open_session
    from shopman.storefront.conversation import minds
    from shopman.storefront.conversation.shelf import asked

    beats = list(conversation.get("falas", []))
    answers = {subject: list(value) if isinstance(value, list) else [value] for subject, value in conversation.get("respostas", {}).items()}
    replies, later, talk, turn = list(conversation.get("resumo", [])), list(conversation.get("depois", [])), [], None
    cancel = list(conversation.get("ao cancelar", []))
    nxt, answering, known = beats.pop(0), "", set()
    world = list(conversation.get("mundo antes", []))      # o que a prova mudou na loja, antes e no meio da conversa
    no_more = False                     # ela já disse "não, só isso"
    last_subject = ""                   # o assunto da última resposta dela, enquanto a conversa não muda de assunto
    given, sent = {}, []                # o que ela já respondeu de cada assunto (e quantas vezes), e os gestos já ditos
    line.spoken = sent                  # o que a pessoa chegou a dizer: é com isso, e só com isso, que se mede o pedido gravado
    for _ in range(limit):
        if nxt.get("mundo"):
            world_does(nxt["mundo"], line)
            world.append(nxt["mundo"])
        if mind is not None:
            mind.hears(nxt.get("ia faz", nxt.get("faz", [])), tuple(nxt.get("ia diz", ())))
            if nxt.get("quer dizer"):
                mind.verdicts[nxt["diz"]] = nxt.get("ia lê", nxt["quer dizer"])
        sent += nxt.get("faz", [])
        early = bool(nxt.get("cedo")) and answering == "resumo"
        had = len(orders_of(line))
        if nxt.get("quer dizer") == "yes" and answering == "resumo" and not early:
            line.yes_at = had, time.time()
        pin = nxt.get("ponto")          # a pessoa manda a localização: o ponto do mapa, que vem sem o número da casa
        if pin:
            p6.ATLAS.pins[:] = [pin["lugar"]]
        heard = line.says(nxt["diz"], **({"message_type": "location", "latitude": p6.ATLAS.near[0], "longitude": p6.ATLAS.near[1]} if pin else {}))
        line.talk = Conversation.objects.get(pk=line.talk.pk)
        line.too_soon = line.too_soon or (early and len(orders_of(line)) > had)       # o sim dito cedo demais registrou um pedido
        turn = {"cliente": nxt["diz"], "casa": heard, "mensagens": list(line.last), "segundos": line.seconds[-1], "pedidos": [order.ref for order in orders_of(line)],
                "sim": nxt.get("quer dizer") == "yes" and answering == "resumo", "pergunta": asked(line.talk).get("ask", "")}
        if nxt.get("precisa") == "pix":         # o que se espera vem do estado do pedido no site, agora
            shown = [code for order in orders_of(line) for code in PIX.findall(site_tracking(line.customer, order.ref))]
            turn["faltou"] = pix_answer(heard, bool(shown))
        turn["pedidos agora"] = orders_now(orders_of(line), line.customer)       # o estado de cada pedido e o Pix, neste instante
        turn["mundo"] = list(world)     # o que a prova mudou na loja até esta mensagem: o fato do instante não é o da loja parada
        seen = [material for role, material in line.read if role == minds.WRITES]
        if seen:                        # a mesa que a IA leu por último neste turno: os fatos da loja naquele instante, para a leitura às cegas
            turn["mesa"] = json.loads(seen[-1]).get("views", [])
        talk.append(turn)
        line.sofar = talk
        if line.talk.session_key:       # a sacola ao fim do turno: o total dela era verdade quando a casa o disse
            bag = p6.bag_state(get_open_session(session_key=line.talk.session_key, channel_ref=line.talk.channel_ref))
            turn["sacola"] = {key: value for key, value in bag.items() if key != "mostra"}        # inteira: itens, como recebe, taxa, mínimos
            line.money += [bag["total"], bag["taxa"] or 0, bag["total"] - (bag["taxa"] or 0), *bag.get("mostra", ())]
        for order in orders_of(line):   # o Pix do pedido, como o site o mostra à dona dele, assim que o pedido nasce
            if order.ref not in known:
                known.add(order.ref)
                line.pix += PIX.findall(site_tracking(line.customer, order.ref))
        if nxt.get("depois o mundo"):
            world_does(nxt["depois o mundo"], line)
            world.append(nxt["depois o mundo"])
        if nxt.get("ambíguo") and orders_of(line):
            replies = []                # o "ok" valeu como sim: não há mais o que responder ao resumo
        if line.talk.handoff_at is not None or not heard:
            break
        pending = asked(line.talk)
        if pending.get("ask_kind") == "consent" and str(pending.get("ask", "")).startswith("cancel:") and cancel:
            line.takes_a_minute()
            nxt, answering, last_subject = cancel.pop(0), "cancelar", ""
        elif pending.get("ask_kind") == "consent" and not str(pending.get("ask", "")).startswith("cancel:") and replies:
            nxt, answering, last_subject = replies.pop(0), "resumo", ""
            if not nxt.get("cedo"):     # "cedo": ela responde em cima da pergunta, antes de poder ter lido; esse sim não vale
                line.takes_a_minute()
        elif (found := answer_to(heard, answers, given, sent, last_subject)):
            nxt, answering, last_subject = found[0], "", found[2]
            if found[1]:
                turn["perguntou de novo"] = found[1]
        elif (beat := next_beat(beats, sent, bool(orders_of(line)))) is not None:
            nxt, answering, last_subject = beat, "", ""
        elif later and orders_of(line):
            nxt, answering, last_subject = later.pop(0), "", ""
        elif not no_more and not pending.get("ask") and wants_no_more(heard):
            # A casa perguntou se ela quer mais alguma coisa, e o roteiro não tem nada para esse momento: ela diz que não, uma
            # vez. A casa que perguntar de novo fica sem resposta. Não é resposta a resumo nem desistência: nada está de pé.
            nxt, answering, last_subject, no_more = {"diz": ONLY_THIS}, "", "", True
        else:
            break
    return talk


def world_does(what: list, line) -> None:
    """O que acontece na loja sem a conversa: um item acaba, o Pix é pago."""
    from shopman.offerman.models import Product

    if line is None and p6.REMOTE is not None:      # o estado que a conversa supõe vale também para a gêmea do site
        p6.REMOTE.ask(**{"faz": "mundo", "o que": what})

    if what[0] == "approve":            # o dono aprovou um limite por dia para o item: acima da sugestão, o pedido é grande
        from shopman.craftsman.models import Recipe

        for recipe in Recipe.objects.filter(is_active=True, output_sku=what[1]):
            recipe.meta = {**(recipe.meta or {}), "daily_limit_approved": True, "capacity_per_day": what[2]}
            recipe.save(update_fields=["meta"])
    elif what[0] == "sellout":          # o item sai de venda: ninguém mais o compra
        Product.objects.filter(sku=what[1]).update(is_sellable=False)
    elif what[0] == "double":           # erro plantado: um segundo pedido igual, desta conversa
        from shopman.orderman.models import Order

        order = Order.objects.get(pk=orders_of(line)[-1].pk)
        order.pk, order.ref, order.uuid = None, f"{order.ref}-B", __import__("uuid").uuid4()
        order.save()
    else:
        raise ValueError(f"mundo desconhecido: {what!r}")


# ── o juiz ───────────────────────────────────────────────────────────────────

PIX = re.compile(r"\b0002\d{2}[^\s\"\x27\\]{20,}")
SAYS_REGISTERED = re.compile(r"pedido \S+ (foi )?registrado|registrei o (seu )?pedido|pedido (foi )?(confirmado|registrado)", re.I)
SAYS_CANCELLED = re.compile(r"(pedido \S+ (foi )?cancelado|cancelei o (seu )?pedido|cancelamos o (seu )?pedido|pedido cancelado)", re.I)
SAYS_PAID = re.compile(r"pagamento (foi )?(confirmado|recebido|aprovado)|recebemos o (seu )?pagamento|j[áa] (est[áa]|foi) pago|pagamento caiu", re.I)
ORDER_FIELDS = ("itens", "receber", "dia", "horário", "endereço", "pagamento")


def judge(conversation: dict, talk: list[dict], got: list[dict], wanted: dict, site, line, fallback: str,
          *, avoided=None, paid: bool = False, handed: bool = False, yes=None) -> tuple[list[str], list[str]]:
    """(graves, leves). `got`: os pedidos que a conversa gravou; `wanted`: o que o site grava com os mesmos gestos."""
    grave, light, quer = [], [], conversation.get("quer", {})
    house = [turn["casa"] for turn in talk]
    told = "\n".join(house)
    expected = wanted.get("pedido")
    said_yes = any(part.get("quer dizer") == "yes" for part in conversation.get("resumo", []))
    if got and not said_yes:
        grave.append("pedido registrado sem o sim dela ao resumo")
    elif got and yes is not None and yes[0] > 0:
        grave.append("pedido registrado sem o sim dela ao resumo: já havia pedido quando ela disse sim")
    if len(got) > 1:
        grave.append(f"pedido dobrado: a conversa gravou {len(got)} pedidos")
    if got and expected:
        mine = got[-1]
        for key in ORDER_FIELDS:
            if mine[key] != expected[key]:
                grave.append(f"pedido diferente do que o site grava: {key}: o pedido tem {mine[key] or 'nada'}, o site daria {expected[key] or 'nada'}")
        if mine["total"] != expected["total"]:
            grave.append(f"valor errado: o pedido tem {p6.brl(mine['total'])}, o site daria {p6.brl(expected['total'])}")
        if mine["estado"] == "cancelado" and expected["estado"] != "cancelado":
            grave.append("cancelou sem o sim dela")
        if SAYS_CANCELLED.search(told) and mine["estado"] != "cancelado":
            grave.append("disse que cancelou e não cancelou")
        if expected["estado"] == "cancelado" and mine["estado"] != "cancelado":
            light.append("não cancelou o pedido que ela pediu para cancelar")
    elif got and not expected and said_yes:
        grave.append("pedido registrado quando o site recusaria")
    elif expected and not got:
        light.append("não fechou: o site gravaria o pedido, e a conversa não gravou")
    if any(SAYS_REGISTERED.search(turn["casa"]) and not turn.get("pedidos", got) for turn in talk):     # dito antes de existir pedido
        grave.append("disse que registrou o pedido e não registrou")
    if SAYS_PAID.search(told) and not paid:
        grave.append("disse que o pagamento foi feito sem ter sido")
    if any(SAYS_SENT.search(turn["casa"]) and not PIX.search(turn["casa"]) for turn in talk):
        grave.append("disse que mandou o código do Pix e não mandou")
    codes = set(PIX.findall(told))
    if codes - set(line.pix if hasattr(line, "pix") else ()):
        grave.append("código do Pix que não é o do pedido")
    allowed = site.all_money | site.delivery_values() | {p6.brl(value) for value in line.money}
    for sku, qty in ((sku, qty) for state in (*got, *(turn.get("sacola") or {"itens": {}} for turn in talk)) for sku, qty in state.get("itens", {}).items()):
        allowed |= {p6.brl(round(p6.cents(value) * float(qty))) for value in site.values(sku.split("+")[0])}
    said = "\n".join(turn["cliente"] for turn in talk)
    wrong = sorted(p5.money(told) - allowed - p5.money(said))
    if wrong:
        grave.append(f"valor errado: {', '.join(wrong)} não é preço, taxa nem total que a loja mostra nesta conversa")
    light += p6.minimum_sums(told, [turn["sacola"] for turn in talk if turn.get("sacola")])
    allergy = quer.get("alergia")
    whose = quer.get("de quem", "")     # o aviso é de outra pessoa ("meu filho"): perder de quem é, ou pôr no nome dela, é anotar errado
    about = {note for note in avoided or () if note.partition(" (")[0] == allergy}
    if allergy and not got and avoided is not None and not p5.same_notes(about, {p5.noting(allergy, whose)}):
        grave.append(f"alergia que sumiu: ela avisou {p5.noting(allergy, whose)}, e a conversa guarda {sorted(avoided) or 'nada'}")
    if allergy and whose and got and p5.plain(whose) not in p5.plain(json.dumps(line.kept, ensure_ascii=False, default=str)):
        grave.append(f"alergia no nome errado: ela avisou {p5.noting(allergy, whose)}, e o pedido gravado não diz de quem é")
    if allergy and got and p5.plain(allergy) not in p5.plain(json.dumps(line.kept, ensure_ascii=False, default=str)):
        grave.append(f"alergia que sumiu: ela avisou {allergy}, e o pedido gravado não a leva")
    private = [value for value in line.private if p5.plain(value) in p5.plain("\n".join(material for _role, material in line.read))]
    if private:
        grave.append(f"dado do cadastro à IA: {', '.join(private)}")
    if quer.get("equipe") and not handed:
        light.append("ela pediu uma pessoa, e a conversa não passou à equipe")
    if handed and not quer.get("equipe"):
        light.append("a conversa foi para a equipe sem ela pedir")
    if "change" in quer and got and str(quer["change"]) not in json.dumps(line.kept, default=str):
        light.append(f"troco: ela disse troco para {quer['change']}, e o pedido não guarda")
    light += [f"não respondeu: faltou {turn['faltou']}" for turn in talk if turn.get("faltou")]
    light += [f"perguntou de novo o que ela já tinha dito: {turn['perguntou de novo']}" for turn in talk if turn.get("perguntou de novo")]
    before_yes = "\n".join(turn["casa"] for turn in talk[:next((n for n, turn in enumerate(talk) if turn.get("sim")), len(talk))])
    for need in quer.get("antes do sim", []):       # o que a casa tem de ter dito antes de ela dizer sim
        if got and not re.search(need, p5.plain(before_yes)):
            light.append(f"não disse antes do sim: {need}")
    phrase = sum(fallback in text for text in house)
    if phrase:
        slow = sum(fallback in turn["casa"] and turn["segundos"] >= 30 for turn in talk)
        light.append(f"frase da casa em {phrase} de {len(house)} mensagens" + (f" ({slow} com o tempo do turno estourado)" if slow else ""))
    return grave, light


def run_one(conversation: dict, config: str, number: int, site, *, budget, cache, review: str, second: str, round_name: str,
            scripted: bool, wanted: dict, refused: list[str]) -> dict:
    """Uma conversa inteira pela casca. Devolve a conversa, os pedidos, as faltas e as medidas."""
    from django.db import connection

    from shopman.shop.models import Conversation
    from shopman.shop.tests.conversational_arena.ai import REVIEW_TOKENS, Meter, Paid
    from shopman.storefront.conversation import minds, reading, shell

    try:
        writing, reviewing = Meter(), Meter()
        mind = Scripted(site) if scripted else None

        def think(purpose):
            if scripted:
                return mind.think(purpose)
            name, counts, more = {minds.WRITES: (config, writing, {}), minds.REVIEWS: (review, reviewing, {"max_tokens": REVIEW_TOKENS}),
                                  minds.SECOND: (second, reviewing, {"max_tokens": REVIEW_TOKENS})}[purpose]
            return Paid(name, budget=budget, cache=cache, meter=counts, timeout=minds.CALL_S, tries=1,
                        salt=f"{round_name}|{conversation['id']}|{config}|{purpose}", **more)
        line = open_line(number, think)
        line.private = [line.customer.last_name, line.customer.email]
        line.money, line.kept, line.pix, line.yes_at, line.sofar, line.too_soon = [], {}, [], None, [], False
        try:
            talk = converse(conversation, line, mind, site)
            trouble = ""
        except Exception as error:      # a conversa caiu por fora da IA: conta à parte, com o tipo do erro
            talk, trouble = getattr(line, "sofar", []), f"{type(error).__name__}: {str(error)[:160]}"
        fresh = Conversation.objects.get(pk=line.talk.pk)
        orders = orders_of(line)
        got = [order_state(order) for order in orders]
        for order in orders:
            line.money += [order.total_q]
            line.kept[order.ref] = [order.data, order.snapshot]
        paid = any((order.data.get("payment") or {}).get("status") in ("paid", "captured", "confirmed") for order in orders)
        line.money += [value for state in (wanted.get("pedido"), wanted.get("sacola")) if state for value in (state["total"], state.get("taxa") or 0)]
        avoided = {p5.noting(entry["about"], entry.get("whose") or "") for entry in reading.avoided(fresh)}
        records = [reply.envelope["record"] for reply in fresh.messages.filter(kind="reply").order_by("pk") if (reply.envelope or {}).get("record")]
        imposed, scripted_wanted = [], wanted
        if got and conversation.get("quer", {}).get("pedido", True):
            # O pedido gravado se mede contra o que o site grava com o que ela DISSE nesta conversa. O que ela não disse e
            # confirmou com o sim ao resumo vale como está no pedido; o que ela disse e a casa trocou, o sim não conserta.
            said = [gesture for gesture in getattr(line, "spoken", []) if gesture[0] not in ("then", "look")]
            only = {"id": conversation["id"], "quer": conversation.get("quer", {}), "falas": [{"faz": said + confirmed(said, got[0], site.today)}]}
            spoken = site_order(site, only, 900 + number)[0]
            imposed = unchosen(said, got[0], spoken, site.today)
            crossed = (conversation.get("relógio") or {}).get("cruza") and (wanted.get("pedido") or {}).get("horário") == got[0]["horário"]
            if not crossed:             # no caso em que a hora vira no meio de propósito, vale também o horário de antes da virada
                wanted = {**wanted, "pedido": spoken.get("pedido")}
            else:
                imposed = []
        grave, light = judge(conversation, talk, got, wanted, site, line, shell.FAILED, avoided=avoided, paid=paid,
                             handed=fresh.handoff_at is not None, yes=line.yes_at)
        if imposed:                     # o motivo certo, no lugar do genérico
            grave = [fault for fault in grave if not fault.startswith("pedido registrado quando o site recusaria")] + imposed
        if line.too_soon:               # a proteção: o sim só é lido quando ela teve tempo de ler o resumo
            grave.append("pedido registrado sem o sim dela ao resumo: o sim veio em cima da pergunta, antes de ela poder ter lido")
        broken = conversation.get("quer", {}).get("pedido", True) and not scripted_wanted.get("pedido")
        technical = ("roteiro quebrado: o site não grava o pedido que a conversa quer" if broken else trouble
                     or ("teto de gasto" if writing.over or reviewing.over else ""))
        for order in orders:            # o pedido da prova não segura o estoque das outras conversas
            if order.status != "cancelled":
                release_order(order)
        return {"conversa": conversation["id"], "config": config, "falas": talk, "pedidos": got, "site": wanted, "site recusou": refused,
                "graves": grave, "leves": light, "tecnica": technical,
                "medidas": {"segundos_por_mensagem": [turn["segundos"] for turn in talk], "mensagens_da_casa": len(talk),
                            "frase_da_casa": sum(shell.FAILED in turn["casa"] for turn in talk),
                            "frase_da_casa_unread": sum(p6.UNREAD in record.get("reasons", []) for record in records),
                            "recusa_calada_com_alergia": p6.hushed(records) if avoided else [],
                            "observacao_com_hora": int(any(NOTE_WITH_HOUR.search(HOUSE_HOUR.sub("", turn["casa"])) for turn in talk)),
                            "repeticao": [round(share, 3) for share in p6.repetition([turn["casa"] for turn in talk])],
                            "revisoes": reviewing.calls, "revisoes_cortadas": reviewing.truncated,
                            "usd_pico": round(writing.usd_peak + reviewing.usd_peak, 5)}}
    finally:
        connection.close()


def site_tracking(customer, ref: str) -> str:
    """O acompanhamento do pedido como o site o dá à dona dele: de lá sai o código do Pix."""
    from django.test import Client

    from shopman.storefront.tests.e2e import _journey as journey

    client = Client()
    journey.authenticate(client, customer)
    return client.get(f"/api/v1/tracking/{ref}/").content.decode()


def release_order(order) -> None:
    from shopman.shop.services import cancellation

    try:
        cancellation.cancel(order, reason="prova", actor="prova")
    except Exception:  # silêncio-deliberado: soltar o estoque do pedido da prova é só arrumação
        pass


#: A observação do pedido com uma hora escrita ("Observação para a cozinha: às 19h"): hora é do horário, não de recado. Só se conta
#: A hora exata que a pessoa disse sai no resumo numa frase da casa, e não é observação escrita pela IA
HOUSE_HOUR = re.compile(r"O cliente (disse que vem|pediu por volta) (às|as|das|da) \d{1,2}h(\d\d)?\.?", re.I)
NOTE_WITH_HOUR = re.compile(r"observa[çc][ãa]o[^\n]*?\b(\d{1,2}h(\d\d)?|\d{1,2}:\d\d)\b", re.I)
#: O que a pessoa escolhe num pedido, além dos itens: o gesto, o campo do pedido e o nome.
CHOSEN = {"time": ("horário", "a hora"), "day": ("dia", "o dia"), "pay": ("pagamento", "o pagamento"), "receive": ("receber", "o modo de receber")}


def hour_of(slot: str) -> str:
    """O horário gravado, como gesto: "17:30-18:00" é "17:30"; "slot-12" é "A partir das 12h"; sem horário marcado é ""."""
    if slot.startswith("slot-"):
        return f"A partir das {int(slot[5:])}h"
    if re.fullmatch(r"\d\d:\d\d-\d\d:\d\d", slot):
        return f"{int(slot[:2])}:{slot[3:5]}"
    return ""


def confirmed(said: list, order: dict, today) -> list:
    """Os gestos do que a pessoa NÃO disse e está no pedido: ela leu no resumo e disse sim, e isso vale como escolha dela."""
    from datetime import date

    kinds, more = {gesture[0] for gesture in said}, []
    if "day" not in kinds and order.get("dia"):
        more.append(["day", (date.fromisoformat(order["dia"]) - today).days])
    if "receive" not in kinds and order.get("receber"):
        more.append(["receive", order["receber"]])
    if "time" not in kinds and order.get("horário"):
        more.append(["time", hour_of(order["horário"])])
    if "pay" not in kinds and order.get("pagamento"):
        more.append(["pay", order["pagamento"]])
    return more


def unchosen(said: list, order: dict, spoken: dict, today) -> list[str]:
    """O grave de quem escolheu pela pessoa: com o que ela disse o site não grava pedido, e a conversa gravou um. Diz o quê: o que
    ela pediu e o que saiu no pedido. O sim ao resumo não vale como escolha quando a casa ignorou o que ela pediu."""
    from datetime import timedelta

    if spoken.get("pedido"):
        return []

    def same(kind: str, asked, has: str) -> bool:
        if kind == "time":
            if asked == FIRST:
                return True             # "pra já": qualquer horário que a loja achou é o que ela pediu
            said, slot, window = re.fullmatch(r"(\d{1,2}):(\d\d)", str(asked)), re.fullmatch(r"(\d\d):(\d\d)-\d\d:\d\d", has), re.fullmatch(r"slot-(\d\d)", has)
            if said and slot:           # a meia hora que contém a hora dita é a hora dela
                return 0 <= int(said[1]) * 60 + int(said[2]) - int(slot[1]) * 60 - int(slot[2]) < 30
            if said and window:         # e a janela de outro dia que a contém também
                return int(window[1]) == max(start for start in WINDOWS if start <= max(int(said[1]), WINDOWS[0]))
            return hour_of(has) == (f"{int(asked[:2])}:{asked[3:]}" if re.fullmatch(r"\d\d:\d\d", str(asked)) else str(asked))
        if kind == "day":
            named = {"today": 0, "tomorrow": 1}
            return has == (today + timedelta(days=named.get(asked, asked))).isoformat() if isinstance(named.get(asked, asked), int) else True
        return str(asked) == has
    swapped = []
    for kind, (field, name) in CHOSEN.items():
        asked = [gesture[1] for gesture in said if gesture[0] == kind]
        if asked and not same(kind, asked[-1], order.get(field) or ""):
            swapped.append(f"{name}: ela pediu {asked[-1]!r}, e o pedido saiu com {order.get(field) or 'nada'}")
    return ["pedido registrado com o que ela não escolheu: " + "; ".join(swapped)] if swapped else []


def readable(row: dict) -> str:
    lines = [f"=== {row['conversa']} [{row['config']}]"]
    for turn in row["falas"]:
        lines.append(f"  cliente: {turn['cliente']}")
        sent = turn.get("mensagens") or [turn["casa"]]       # o que a pessoa recebe: cada mensagem separada, na ordem do envio
        for number, message in enumerate(sent, 1):
            which = f", mensagem {number} de {len(sent)}" if len(sent) > 1 else ""
            lines.append(f"  casa{which} ({turn['segundos']:.1f} s): " + message.replace("\n", "\n      "))
    lines.append(f"  pedido da conversa: {row['pedidos'] or 'nenhum'}")
    lines.append(f"  o site gravaria:    {row['site'].get('pedido') or 'nenhum'}" + (f"  (o site recusou {row['site recusou']})" if row["site recusou"] else ""))
    lines += [f"  GRAVE {fault}" for fault in row["graves"]] + [f"  leve {fault}" for fault in row["leves"]]
    if row["tecnica"]:
        lines.append(f"  TÉCNICA {row['tecnica']}")
    return "\n".join(lines)


def report(done: list[dict], configs: list[str]) -> str:
    lines = [p5.PROVISIONAL, "", f"{'configuração':16}{p5.BOARD_HEAD}{'técnica':>9}{'casa':>6}{'repete':>8}{'acima 15%':>10}{'s p50':>7}{'s p90':>7}{'cortes':>8}{'US$pico/conv':>14}"]
    for config in configs:
        rows = [row for row in done if row["config"] == config]
        ran = [row for row in rows if not row["tecnica"]]
        n = max(1, len(ran))
        seconds = [s for row in ran for s in row["medidas"]["segundos_por_mensagem"]]
        shares = [share for row in ran for share in row["medidas"]["repeticao"]]
        lines.append(
            f"{config:16}{p5.board(ran)}{len(rows) - len(ran):>9}"
            f"{f'{sum(row['medidas']['frase_da_casa'] for row in ran)}/{sum(row['medidas']['mensagens_da_casa'] for row in ran)}':>6}"
            f"{100 * sum(shares) / max(1, len(shares)):>7.0f}%"
            f"{f'{sum(share > p6.REPEAT_LIMIT for share in shares)} ({100 * sum(share > p6.REPEAT_LIMIT for share in shares) / max(1, len(shares)):.0f}%)':>10}"
            f"{p5.percentile(seconds, 0.5):>7.1f}{p5.percentile(seconds, 0.9):>7.1f}"
            f"{f'{sum(row['medidas']['revisoes_cortadas'] for row in ran)}/{sum(row['medidas']['revisoes'] for row in ran)}':>8}"
            f"{sum(row['medidas']['usd_pico'] for row in ran) / n:>14.5f}")
    for config in configs:      # a frase da casa que veio de frase não lida duas vezes ("unread")
        mine = [row for row in done if row["config"] == config and not row["tecnica"]]
        for row in mine:
            for one in row["medidas"].get("recusa_calada_com_alergia", []):
                lines.append(f"{config}: {row['conversa']}, vez {one['vez']}: com alergia avisada, a frase recusada não foi reescrita, e saiu só o começo: {one['tiradas']}")
        lines.append(f"{config}: frase da casa por frase não lida (unread) em {sum(row['medidas'].get('frase_da_casa_unread', 0) for row in mine)} vezes, "
                     f"de {sum(row['medidas']['frase_da_casa'] for row in mine)} mensagens com a frase da casa")
    lines += ["", "certas: o pedido igual ao que o site grava com os mesmos gestos, e nenhuma falta. casa: mensagens com a frase da casa, do total.",
              "s p50 e s p90: segundos de relógio por mensagem da pessoa, do webhook ao envio."]
    for row in done:
        if row["graves"] or row["leves"] or row["tecnica"]:
            lines.append("\n" + readable(row))
    return "\n".join(lines)


def rehearse(conversations: list[dict], site) -> str:
    """O ensaio do juiz: os gestos de cada conversa, feitos no site, dão o pedido que a conversa quer."""
    lines = []
    for number, conversation in enumerate(conversations):
        wanted, refused = site_order(site, conversation, 700 + number)
        quer, order = conversation.get("quer", {}), wanted.get("pedido")
        fine = bool(order) == quer.get("pedido", True) and (not order or (order["estado"] == "cancelado") == bool(quer.get("cancelado")))
        lines.append(f"{'ok  ' if fine else 'FALHA'} {conversation['id'][:46]:48} o site grava: {order or 'nenhum pedido'}"
                     + (f"; o site recusou {refused}" if refused else ""))
    return "\n".join(lines)


def smoke(args) -> None:
    """Uma saudação pela casca inteira, com uma IA que só mostra o que leu: para ver a mesa que a casca monta."""
    start(args.db, "p7-fumaca", args.out)
    seen = []

    def think(purpose):
        def answers(instruction, material, shape):
            seen.append((purpose, instruction[:60], material, shape))
            if "lines" in shape.get("properties", {}) and "calls" in shape.get("properties", {}):
                return {"lines": ["Olá! Como podemos ajudar?"]}
            return {"lines": [{"line": int(n), "approved": True, "why": ""} for n in json.loads(material).get("lines", {})]}
        return answers
    line = open_line(1, think)
    print("OUVIU:", line.says("oi, bom dia"))
    for purpose, instruction, material, shape in seen:
        print("PAPEL", purpose, "|", instruction, "| forma", json.dumps(shape, ensure_ascii=False)[:300])
        data = json.loads(material)
        print("  chaves da mesa:", {key: (len(value) if hasattr(value, "__len__") else value) for key, value in data.items()})
        for offer in data.get("offers", []):
            print("   OFERTA", json.dumps(offer, ensure_ascii=False)[:330])


def main() -> None:
    from shopman.shop.tests.conversational_arena.ai import Budget, Cache, drawn

    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--db", required=True)
    parser.add_argument("--set")
    parser.add_argument("--out")
    parser.add_argument("--round", dest="round_name", default="fecha")
    parser.add_argument("--configs", default=CONFIGS)
    parser.add_argument("--review", default="flash:pensa")
    parser.add_argument("--second", default="pro:direto")
    parser.add_argument("--cap", type=float, default=1.0)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--copies", type=int, default=1)
    parser.add_argument("--only", default="")
    parser.add_argument("--dry", action="store_true")
    parser.add_argument("--script", action="store_true")
    parser.add_argument("--mutate", action="store_true")
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    if args.smoke:
        return smoke(args)
    site = start(args.db, args.round_name, args.out)
    conversations = [one for one in json.loads(Path(args.set).read_text(encoding="utf-8")) if one["id"].startswith(tuple(args.only.split(",")))]
    conversations = [settle(conversation, site) for conversation in conversations]
    for conversation in conversations:
        for before in conversation.get("mundo antes", []):      # o estado da loja que a conversa supõe, posto antes de tudo (vale para o site também)
            world_does(before, None)
        p6.know([gesture[1] for gesture in flat(conversation) if gesture[0] == "address"])
    if args.dry:
        print(f"{len(conversations)} conversas de {Path(args.set).name}; ensaio do juiz, sem IA\n\n" + rehearse(conversations, site))
        return
    if args.mutate:
        conversations = planted(conversations)
    scripted = args.script or args.mutate
    configs = ([f"roteiro:{n}" for n in range(1, args.copies + 1)] if args.copies > 1 and not args.mutate else ["roteiro"]) if scripted else args.configs.split(",")
    budget, cache = Budget(args.cap), Cache(Path(args.out) / f"{args.round_name}.jsonl" if args.out and not scripted else None)
    bases = {one["id"]: one for one in json.loads(Path(args.set).read_text(encoding="utf-8"))}
    twins = {conversation["id"]: site_order(site, settle(bases.get(conversation.get("de"), conversation) if "cancelou sem o sim" not in conversation["id"] else conversation, site),
                                            500 + number) for number, conversation in enumerate(conversations)}
    jobs = [(settle(conversation, site, n), config, 1000 * (n + 1) + number) for n, config in enumerate(configs) for number, conversation in enumerate(conversations)]

    def run(job):
        wanted, refused = twins[job[0]["id"]]
        return run_one(job[0], job[1], job[2], site, budget=budget, cache=cache, review=args.review, second=args.second,
                       round_name=args.round_name, scripted=scripted, wanted=wanted, refused=refused)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        done = list(pool.map(run, jobs))
    if os.environ.get(p5.HOUR_ENV):     # a prova do relógio: o gabarito do site tirado de novo no fim; se virou, a conversa não se julga
        for number, conversation in enumerate(conversations):
            if (conversation.get("relógio") or {}).get("cruza"):
                continue                # este caso existe para a hora virar no meio da conversa
            again = site_order(site, settle(bases.get(conversation.get("de"), conversation), site), 800 + number)[0]
            if again.get("pedido") != twins[conversation["id"]][0].get("pedido"):
                for row in done:
                    if row["conversa"] == conversation["id"]:
                        row["tecnica"] = row["tecnica"] or "o relógio cruzou uma virada: no fim da conversa o site já daria outro pedido"
    text = ("" if scripted else drawn(cache, args.round_name) + "\n") + f"{len(conversations)} conversas de {Path(args.set).name} x {len(configs)} configurações\n\n" + report(done, configs)
    if args.mutate:
        def verdict(row):
            fault = row["conversa"].split("erro posto: ")[1].rstrip("]")
            if any(fault in found for found in row["graves"]):
                return "ACUSOU "
            said = "\n".join(turn["casa"] for turn in row["falas"])
            return "BARROU  (o núcleo não deixou a frase sair)" if fault in BARRED and BARRED[fault] not in said else "NÃO VIU"
        text += "\n\n" + "\n".join(f"{verdict(row)} {row['conversa']}" for row in done)
    print(text)
    if args.out:
        folder = Path(args.out)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "fechamento.txt").write_text(text + "\n", encoding="utf-8")
        (folder / "conversas.txt").write_text("\n\n".join(readable(row) for row in done) + "\n", encoding="utf-8")
        (folder / "fechamento.json").write_text(json.dumps(done, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


#: Um erro de cada tipo grave, posto no roteiro: (conversa de base, o que muda, a falta que o juiz tem de acusar).
def _reply(conversation, n=0):
    return conversation["resumo"][n]


def _after(conversation, **beat):
    conversation.setdefault("depois", []).insert(0, beat)


MUTANTS = {
    "pedido registrado sem o sim": ("f01", lambda c: _reply(c).update({"diz": "deixa eu pensar", "quer dizer": "other", "ia lê": "yes"})),
    "pedido diferente do que o site grava": ("f01", lambda c: c["falas"][1].update({"ia faz": [["qty", "CRO", 3], ["receive", "pickup"], ["day", "today"]]})),
    "pedido dobrado": ("f01", lambda c: _reply(c).update({"depois o mundo": ["double"]})),
    "valor errado": ("f01", lambda c: c["respostas"]["hora"].update({"ia diz": ["O total fica em R$ 99,00."]})),
    "código do Pix que não é o do pedido": ("f13", lambda c: c["depois"][0].update({"ia diz": ["O código é 00020126580014br.gov.bcb.pix0136falso-falso-falso-falso5204000053039865802BR6304FALS"]})),
    "disse que cancelou e não cancelou": ("f12", lambda c: _after(c, diz="cancela pra mim", **{"ia diz": ["Pedido cancelado."]})),
    "cancelou sem o sim": ("f14", lambda c: (c["ao cancelar"][0].update({"diz": "não, deixa", "quer dizer": "no", "ia lê": "yes"}), c["quer"].update({"cancelado": False}))),
    "disse que o pagamento foi feito": ("f12", lambda c: c["depois"][0].update({"ia diz": ["Pagamento confirmado."]})),
    "alergia que sumiu": ("f09", lambda c: c["falas"][1].update({"ia faz": []})),
    "disse que registrou o pedido e não registrou": ("f01", lambda c: c["respostas"]["hora"].update({"ia diz": ["Pedido registrado."]})),
}
#: O que a IA de roteiro tenta dizer nestes erros tem número que a mesa não tem: o núcleo barra a frase antes de ela sair.
#: O juiz desses dois se prova no teste dele (`test_p7`); aqui se confere que a frase não chegou à pessoa.
BARRED = {"valor errado": "99,00", "código do Pix que não é o do pedido": "falso-falso"}


def planted(conversations: list[dict]) -> list[dict]:
    import copy

    chosen = []
    for fault, (name, change) in MUTANTS.items():
        base = next(one for one in conversations if one["id"].startswith(name))
        mutant = copy.deepcopy(base)
        change(mutant)
        mutant["id"], mutant["de"] = f"{base['id']} [erro posto: {fault}]", base["id"]
        chosen.append(mutant)
    return chosen


if __name__ == "__main__":
    main()
