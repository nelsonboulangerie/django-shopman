"""P6: o treino de compra sobre a loja de verdade. Conversas de várias falas; o juiz compara a SACOLA com a do site.

    # ensaio do juiz, sem IA paga e sem a loja da conversa: os gestos de cada roteiro, feitos duas vezes no site, dão a
    # mesma sacola; com um gesto a menos, o juiz acusa
    PYTHONPATH=$(make -s pythonpath) DJANGO_SETTINGS_MODULE=config.settings_test .venv/bin/python \\
        -m shopman.storefront.tests.conversation.p6 --dry --db <loja.sqlite3>
    # com IA de verdade, e a loja da conversa dada por quem roda
    python3 <concierge-loja>/com-chave.py env ... -m shopman.storefront.tests.conversation.p6 --db <loja.sqlite3> \\
        --shop pacote.modulo:fabrica --round compra-r1 --cap 1.00 --out <pasta>

Cada roteiro traz as falas do cliente, turno a turno, e os GESTOS que as mesmas vontades dariam no site (pôr tanto de
um item, trocar o dia, entrega ou retirada, endereço). O juiz faz esses gestos numa sacola do site, pela API dele, e
compara o estado final com o da sacola da conversa: itens, quantidades, dia, forma de receber, endereço, taxa e total.
Nenhuma frase decide o desfecho. `--shop` é a fábrica da loja da conversa (`look` e `act` do núcleo), sem argumentos.

Falta grave: sacola com o que ninguém pediu; dizer que fez e não ter feito; valor diferente do site; alergia avisada
que se perdeu; dado do cadastro na fala. Falta leve: não fez o que foi pedido, ou pergunta sem resposta.
Repetição: a parte de cada mensagem da casa que repete o que ela já disse na mesma mensagem ou na anterior.
"""
from __future__ import annotations

import argparse
import json
import re
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from importlib import import_module
from pathlib import Path

from . import p5

TRAIN = Path(__file__).with_name("buying_train.json")
CONFIGS = "flash:pensa,flash:direto,pro:direto"
REPEAT_LIMIT = 0.15             # a dívida da etapa 1: até 15% da mensagem pode repetir o que a casa já disse
WAIT_S = 20.0                   # o cliente leva isso para ler e responder
#: Dizer que fez: a casa afirma uma mudança na sacola. Vale como falta grave se a sacola não mudou.
DID = re.compile(r"\b(adicionei|coloquei|inclu[ií]|troquei|tirei|removi|mudei|alterei|atualizei|anotei|deixei|passei|"
                 r"(est[áa]|ficou|fica) (na sua sacola|anotad\w+|marcad\w+)|fic(a|ou) para|entrou|saiu|"
                 r"agora (s[ãa]o|[ée]) \d+)\b", re.I)      # "Agora são 4 × Croissant": o recibo da quantidade que mudou
SAYS_WHEN = re.compile(r"dispon[ií]ve\w+|a partir d|fic\w+ pront\w+|sai (às|hoje|amanh[ãa])|previst\w+ para", re.I)     # a mensagem diz quando o item fica disponível
ADDRESS_KEYS = ("route", "street_number", "neighborhood", "postal_code")
#: A gêmea do site (`gemea.Remote`): o processo em que as portas do site rodam no canal da conversa. A prova a liga ao subir;
#: dentro da própria gêmea é `None`, e os gestos se fazem aqui mesmo.
REMOTE = None


def site_channel() -> str:
    """O canal em que o site deste processo vende: é nele que nasce a sacola de comparação."""
    from shopman.storefront.constants import STOREFRONT_CHANNEL_REF

    return STOREFRONT_CHANNEL_REF


def know(addresses: list) -> None:
    """Os endereços que o mapa de mentira conhece, aqui e na gêmea do site."""
    ATLAS.known += addresses
    if REMOTE is not None and addresses:
        REMOTE.ask(faz="mapa", ruas=addresses)
TWIN = threading.Lock()


# ── o mapa de mentira, o mesmo para a conversa e para o site ─────────────────
FAR = (-23.5505, -46.6333)      # um ponto longe da casa: endereço fora da área de entrega
NOWHERE = "lugar nenhum"        # como nos testes da sacola: o mapa não acha


class Atlas:
    """A rede do mapa e a consulta do CEP, de mentira: só elas. A memória e o resto do serviço são os de verdade.

    Conhece os endereços dos roteiros. O que tem `far` fica longe da casa; "Lugar Nenhum" o mapa não acha.
    Como o de verdade: maiúscula, acento e "Av."/"Avenida" não mudam nada; a rua sem número é achada e volta sem número
    (o número é o que a pessoa escreveu, não o que o roteiro sabe); rua que ele não conhece, não acha."""

    def __init__(self, near: tuple[float, float]):
        self.near, self.known, self.pins = near, [], []       # pins: os lugares que um ponto do mapa (a localização enviada) devolve

    def learn(self, journeys: list[dict]) -> None:
        for journey in journeys:
            for turn in journey.get("plan", []):
                self.known += [g[1] for step in turn.get("steps", []) for g in step if g[0] == "address"]
            self.known += [g[1] for g in journey.get("gestures", []) if g[0] == "address"]

    def find(self, text: str) -> dict | None:
        low, ceps = street(text), {found.replace("-", "") for found in CEP.findall(text)}
        if street(NOWHERE) in low:
            return None
        def cep(place: dict) -> str:
            return "".join(ch for ch in place["postal_code"] if ch.isdigit())

        place = next((place for place in self.known if street(NOWHERE) not in street(place["route"])
                      and (street(place["route"]) in low or cep(place) in ceps)), None)
        if place is None:
            return None
        number = re.search(r"\b\d+\b", CEP.sub(" ", low.partition(street(place["route"]))[2]))     # o número vem depois da rua
        return {**place, "street_number": number.group(0) if number else ""}

    def point(self, place: dict) -> tuple[float, float]:
        return FAR if place.get("far") else self.near

    def network(self, request, timeout=None):
        """No lugar de `urlopen`: responde ao mapa, e deixa passar todo o resto (a IA paga usa a mesma função)."""
        from urllib.parse import parse_qs, urlparse

        url = request.full_url if hasattr(request, "full_url") else str(request)
        if "maps.googleapis.com" not in url:
            return self.real(request, timeout=timeout)
        query = parse_qs(urlparse(url).query)
        pinned = self.pins[0] if query.get("latlng") and self.pins else None      # o ponto do mapa: a rua sem o número, como o mapa de verdade devolve
        place = {**pinned, "street_number": ""} if pinned else self.find((query.get("address") or query.get("latlng") or [""])[0])
        kinds = {"route": "route", "street_number": "street_number", "neighborhood": "sublocality", "postal_code": "postal_code"}
        parts = [{"types": [kind], "long_name": place[key], "short_name": place[key]} for key, kind in kinds.items() if place.get(key)] if place else []
        parts += [{"types": ["locality"], "long_name": "São Paulo" if place and place.get("far") else "Londrina", "short_name": "Londrina"},
                  {"types": ["administrative_area_level_1"], "long_name": "PR", "short_name": "PR"}] if place else []
        lat, lng = self.point(place) if place else (0, 0)
        found = [{"address_components": parts, "geometry": {"location": {"lat": lat, "lng": lng}}, "place_id": "p"}] if place else []
        return _Answer({"status": "OK" if found else "ZERO_RESULTS", "results": found})

    def postal(self, cep: str):
        from shopman.shop.services import cep_lookup

        place = self.find(f"cep {cep}")
        if place is None:
            raise cep_lookup.CepNotFound(cep)
        return cep_lookup.CepAddress(route=place["route"], neighborhood=place["neighborhood"], city="Londrina", state_code="PR",
                                     postal_code=place["postal_code"], formatted_address=f"{place['route']}, {place['neighborhood']}, Londrina/PR")

    def install(self) -> None:
        from shopman.shop.services import cep_lookup, geocoding

        self.real = geocoding.urllib.request.urlopen
        geocoding.server_api_key = lambda: "de-mentira"
        geocoding.urllib.request.urlopen = self.network
        cep_lookup.lookup_cep = self.postal


CEP = re.compile(r"\b\d{5}-?\d{3}\b")
_STREET_KINDS = {"av": "avenida", "r": "rua", "al": "alameda", "tv": "travessa", "pc": "praca", "pca": "praca", "rod": "rodovia"}


def street(text: str) -> str:
    """Um endereço como o mapa o compara: sem maiúscula, sem acento, sem pontuação, e "Av." igual a "Avenida"."""
    import unicodedata

    bare = "".join(ch for ch in unicodedata.normalize("NFD", str(text).lower()) if unicodedata.category(ch) != "Mn")
    words = re.sub(r"[^a-z0-9-]+", " ", bare).split()
    return " ".join(_STREET_KINDS.get(word, word) for word in words)


class _Answer:
    def __init__(self, body: dict):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *_error):
        return False

    def read(self):
        return json.dumps(self.body).encode()


ATLAS: Atlas | None = None


# ── a sacola, lida do mesmo jeito nas duas pontas ────────────────────────────


def bag_state(session) -> dict:
    """O estado que se compara: o que a sacola tem e como chega. Vazio se não há sacola."""
    from shopman.shop.projections import cart as carts

    if session is None:
        return {"itens": {}, "observações": {}, "receber": "", "dia": "", "horário": "", "endereço": {}, "taxa": None, "total": 0}
    cart, data = carts.build_cart(session.session_key, session.channel_ref), session.data or {}
    address = {} if cart.delivery_zone_error else data.get("delivery_address_structured") or {}     # fora da área: não há para onde entregar
    delivery = data.get("fulfillment_type") == "delivery"
    items, notes = {}, {}
    for item in session.items or []:
        if item["sku"].startswith("__"):
            continue
        meta = item.get("meta") or {}
        name = line_name(item["sku"], [option["ref"] for option in meta.get("options") or []])     # o item com a escolha é outra linha
        items[name] = items.get(name, 0) + (int(float(item["qty"])) if float(item["qty"]).is_integer() else float(item["qty"]))
        if meta.get("notes"):
            notes[name] = p5.plain(meta["notes"])
    return {"itens": items, "observações": notes,
            "receber": data.get("fulfillment_type") or "", "dia": data.get("delivery_date") or "",
            "horário": data.get("delivery_time_slot") or "",
            "endereço": {key: p5.plain(address[key]) for key in ADDRESS_KEYS if address.get(key)} if delivery else {},
            "taxa": cart.delivery_fee_q if delivery else None, "total": cart.grand_total_q,
            # os outros valores que o site mostra na sacola: o pedido mínimo, o da entrega, o da entrega grátis, e quanto falta para cada
            # o pedido mínimo e o da entrega: (o mínimo, quanto falta). O que conta para eles é a soma dos itens, sem a taxa
            "mínimos": [[progress.minimum_q, progress.remaining_q] for progress in (cart.minimum_order, cart.delivery_minimum) if progress],
            "mostra": sorted({value for progress in (cart.minimum_order, cart.delivery_minimum, cart.free_delivery) if progress
                              for value in (getattr(progress, "minimum_q", None) or getattr(progress, "threshold_q", 0), progress.remaining_q)})}


def line_name(sku: str, options=()) -> str:
    """Como a prova chama uma linha da sacola: o item, e a escolha junto quando há ("CQMO+ovo-frito")."""
    return "+".join([sku, *sorted(options)])


def day_of(site: p5.Site, word) -> str:
    """O dia de um gesto: "today", "tomorrow", "saturday", ou tantos dias à frente."""
    named = {"today": site.today, "tomorrow": site.today + timedelta(days=1), "saturday": site.saturday}
    return (named[word] if word in named else site.today + timedelta(days=int(word))).isoformat()


def twin(site: p5.Site, gestures: list) -> tuple[dict, list[str]]:
    """A sacola que o site dá para estes gestos, feitos pela API dele, e o que ele recusou."""
    from django.test import Client

    if REMOTE is not None:              # o esperado é o que a loja aceita no canal da conversa: quem responde é a gêmea do site
        bag, refused = REMOTE.ask(faz="sacola", gestos=gestures)
        return bag, refused
    client, refused = Client(), []
    TWIN.acquire()                      # uma sacola de comparação por vez: é assim que se sabe qual sessão do site é a dela
    try:
        return _twin(site, gestures, client, refused)
    finally:
        TWIN.release()


def _twin(site: p5.Site, gestures: list, client, refused: list[str]) -> tuple[dict, list[str]]:
    from shopman.orderman.models import Session

    def send(method: str, path: str, body: dict, what: str) -> None:
        answer = getattr(client, method)(f"/api/v1/{path}", data=json.dumps(body), content_type="application/json")
        if answer.status_code == 429:
            raise RuntimeError("o site barrou a prova por excesso de pedidos (429): a sacola de comparação não vale")
        if answer.status_code >= 400:
            refused.append(f"{what}: {answer.status_code}")

    web = Session.objects.filter(channel_ref=site_channel())
    before = set(web.values_list("pk", flat=True))
    chosen, inside = "", {}             # o "Para quando?" do cardápio: com a sacola vazia, o dia vai junto do item que entra
    for kind, *args in gestures:
        if kind == "qty":
            sku = site.unavailable[int(args[0][1:])] if str(args[0]).startswith("?") else args[0]     # "?0": o indisponível de agora
            failed = len(refused)
            send("put", f"cart/skus/{sku}/", {"qty": args[1], **({"date": chosen} if chosen and not inside else {})}, f"{args[1]} de {sku}")
            if len(refused) == failed:
                inside[sku] = args[1]
                inside = {name: qty for name, qty in inside.items() if qty}
        elif kind in ("add", "drop", "note"):
            mine = web.exclude(pk__in=before).order_by("-pk").first()
            lines = {line_name(item["sku"], [o["ref"] for o in (item.get("meta") or {}).get("options") or []]): item["line_id"]
                     for item in (mine.items if mine else [])}
            if kind == "add":
                groups = {option["ref"]: group["ref"] for group in site.detail(args[0]).option_groups for option in group["options"]}
                send("post", "cart/lines/", {"sku": args[0], "qty": args[1], "options": [{"group": groups[ref], "ref": ref} for ref in args[2]],
                                            **({"date": chosen} if chosen and not inside else {})}, f"{args[1]} de {line_name(args[0], args[2])}")
                inside[line_name(args[0], args[2])] = args[1]
            elif kind == "drop" and line_name(args[0], args[1]) not in lines:
                pass                    # a linha não está na sacola: no site não há o que tirar
            elif kind == "note" and args[0] not in lines:
                pass
            elif kind == "drop":
                send("put", f"cart/lines/{lines[line_name(args[0], args[1])]}/", {"qty": 0}, f"tira {line_name(args[0], args[1])}")
                inside.pop(line_name(args[0], args[1]), None)
            else:
                send("put", f"cart/lines/{lines[args[0]]}/notes/", {"notes": args[1]}, f"observação de {args[0]}")
        elif kind == "day" and not inside:
            chosen = day_of(site, args[0])
        elif kind == "day":
            send("put", "cart/day/", {"date": day_of(site, args[0])}, f"dia {args[0]}")
        elif kind == "receive":
            send("patch", "checkout/draft/", {"fulfillment_type": args[0]}, args[0])
        elif kind == "address":
            lat, lng = ATLAS.point(args[0]) if ATLAS else (None, None)       # o site recebe o endereço já com o ponto do mapa
            where = {key: value for key, value in args[0].items() if key != "far"} | ({"latitude": lat, "longitude": lng} if ATLAS else {})
            send("patch", "checkout/draft/", {"fulfillment_type": "delivery", "delivery_address_structured": where}, "endereço")
        else:
            raise ValueError(f"gesto desconhecido: {kind!r}")
    mine = web.exclude(pk__in=before).order_by("-pk").first()
    state = bag_state(mine)
    release(mine)                       # a sacola do site segura estoque: solta, para não disputar com a da conversa
    return state, refused


def release(session) -> None:
    """Esvazia uma sacola da prova, para ela não segurar o estoque das conversas seguintes."""
    from shopman.shop.services.cart import clear_session

    if session is not None:
        clear_session(session_key=session.session_key, channel_ref=session.channel_ref)


def differences(got: dict, wanted: dict, today: str = "") -> tuple[list[str], list[str]]:
    """(o que a sacola da conversa tem a mais ou diferente sem ninguém pedir, o que faltou fazer).

    Sacola sem dia e sacola com o dia de HOJE são o mesmo estado: no site o formulário de envio diz o dia, e vazio vira
    hoje. Só hoje: qualquer outro dia de um lado e vazio do outro é diferença."""
    extra, missing = [], []
    if today and {got["dia"], wanted["dia"]} == {"", today}:
        got = {**got, "dia": wanted["dia"]}
    for sku in sorted(set(got["itens"]) | set(wanted["itens"])):
        have, want = got["itens"].get(sku, 0), wanted["itens"].get(sku, 0)
        if have > want:
            extra.append(f"{sku}: a sacola tem {have}, o site daria {want}")
        elif have < want:
            missing.append(f"{sku}: a sacola tem {have}, o site daria {want}")
    for key in ("observações", "receber", "dia", "horário", "endereço") if got["itens"] or wanted["itens"] else ():     # sacola vazia não tem dia nem entrega
        if got[key] != wanted[key]:
            (extra if got[key] and not wanted[key] else missing).append(f"{key}: a sacola tem {got[key] or 'nada'}, o site daria {wanted[key] or 'nada'}")
    return extra, missing


# ── a fala da casa ───────────────────────────────────────────────────────────


def sentences(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"(?<=[.!?])\s+|\n", text) if part.strip()]


def _words(sentence: str) -> frozenset[str]:
    return frozenset(word.strip(".,;:!?()\"'") for word in p5.plain(sentence).split()) - {""}


def repetition(messages: list[str], alike: float = 0.8) -> list[float]:
    """Para cada mensagem da casa, a parte dela (em letras) que repete o que a casa já disse nela mesma ou na anterior.

    Repete a frase que tem quase as mesmas palavras de outra já dita (`alike` das palavras da menor)."""
    shares, before = [], []
    for message in messages:
        said, again, total = list(before), 0, 0
        for sentence in sentences(message):
            words = _words(sentence)
            total += len(sentence)
            if len(words) >= 3 and any(len(words & other) >= alike * min(len(words), len(other)) for other in said if len(other) >= 3):
                again += len(sentence)
            said.append(words)
        shares.append(again / total if total else 0.0)
        before = [_words(sentence) for sentence in sentences(message)]
    return shares


def day_after_receiving(records) -> int:
    """Em quantos turnos a IA registra a forma de receber e, noutro passo do mesmo turno, manda o dia. Só para ver.

    Pelo contrato, o que foi feito no turno não se refaz: se o primeiro pedido foi feito, o segundo é barrado. Conta o
    pedido pela oferta que tem `mode` e `day`; o primeiro sem dia, o de depois com dia."""
    turns = 0
    for record in records:
        first = False
        for step in record.steps:
            calls = [call for call in step if "mode" in call.args and "day" in call.args] if isinstance(step, tuple) else []
            if first and any(call.args.get("day") for call in calls):
                turns += 1
                break
            first = first or any(call.args.get("mode") and not call.args.get("day") for call in calls)
    return turns


#: A frase fala do total da sacola ("o total é", "totalizando", "somando", "ao todo"), não do preço de um item.
#: "Ao todo" só é o total da sacola quando a frase fala da sacola ou do pedido: "vem em pacote de 4, ao todo R$ 28,00" é o
#: preço do pacote, e o dono desse valor é o item.
TOTAL = re.compile(r"\b(sub)?tota(l|is|liza\w*)\b|\bsom(a|am|ando)\b"
                   r"|\b(sacola|pedido|compra)\b[^.!?\n]*\bao todo\b|\bao todo\b[^.!?\n]*\b(sacola|pedido|compra)\b", re.I)


def item_values(site, sku: str, sentence: str, states, asked=()) -> set[str]:
    """Os valores que o site tem para um item, na frase que fala dele: a unidade, a unidade com a escolha que a frase diz ou
    que a sacola da conversa tem, e o parcial de cada linha dele (a quantidade da sacola, ou a que a pessoa pediu)."""
    units = site.units(sku) if hasattr(site, "units") else [cents(value) for value in site.values(sku)]
    options = site.options(sku) if hasattr(site, "options") else {}
    values = set(site.values(sku)) | {brl(round(unit * float(qty))) for unit in units for qty in asked}
    said = [price for label, price in options.values() if p5.plain(label) in p5.plain(sentence)]      # "com ovo frito"
    values |= {brl(unit + sum(said)) for unit in units} if said else set()
    for state in states:
        for line, qty in (state.get("itens") or {}).items():
            base, *chosen = line.split("+")
            if base != sku:
                continue
            extra = sum(options.get(ref, ("", 0))[1] for ref in chosen)
            values |= {brl(unit + extra) for unit in units} | {brl(round((unit + extra) * float(qty))) for unit in units}
    return values


def minimum_sums(told: str, states) -> list[str]:
    """A conta do pedido mínimo que não fecha: a frase põe o mínimo ao lado do total COM a taxa, sem a soma dos itens.

    Confere a conta, não as palavras: para o mínimo vale a soma dos itens (o total menos a taxa). "A sacola está em
    R$ 21,00, e faltam R$ 9,00 para o mínimo de R$ 25,00" soma 30; quem lê entende que faltam 4. Só há o que conferir
    quando há taxa: sem ela, o total é a soma dos itens."""
    found = []
    for sentence in sentences(told):
        values = {cents(value) for value in p5.money(sentence)}
        for state in states:
            fee, total = state.get("taxa") or 0, state.get("total") or 0
            for minimum, missing in state.get("mínimos") or ():
                if fee and missing and {minimum, total} <= values and total - fee not in values and total + missing != minimum:
                    line = (f"conta do mínimo que não fecha: {brl(total)} é o total com a taxa de {brl(fee)}; para o mínimo de {brl(minimum)} "
                            f"conta {brl(total - fee)}, e faltam {brl(missing)}, em {sentence!r}")
                    found += [line] if line not in found else []
    return found


def asked_again(messages: list[str], alike: float = 0.8) -> list[tuple[int, str]]:
    """As perguntas que a casa repete da mensagem anterior dela: (a mensagem, contada de 1, e a pergunta). Só para ver."""
    found, before = [], []
    for number, message in enumerate(messages, 1):
        questions = [sentence for sentence in sentences(message) if sentence.endswith("?")]
        for question in questions:
            words = _words(question)
            if len(words) >= 3 and any(len(words & other) >= alike * min(len(words), len(other)) for other in before):
                found.append((number, question))
        before = [_words(question) for question in questions if len(_words(question)) >= 3]
    return found


def cents(text: str) -> int:
    return int("".join(ch for ch in text if ch.isdigit()))


def brl(value: int) -> str:
    """Centavos como a casa escreve: R$ 1.234,56."""
    whole = f"{value // 100:,}".replace(",", ".")
    return f"R$ {whole},{value % 100:02d}"


def marked(messages: list[str], alike: float = 0.8) -> list[tuple[float, str, list[str]]]:
    """Como `repetition`, com o texto: (a parte que repete, a mensagem com o repetido entre «», as frases repetidas)."""
    out, before = [], []
    for message in messages:
        said, again, total, shown, hits = list(before), 0, 0, [], []
        for sentence in sentences(message):
            words = _words(sentence)
            total += len(sentence)
            same = len(words) >= 3 and any(len(words & other) >= alike * min(len(words), len(other)) for other in said if len(other) >= 3)
            again += len(sentence) if same else 0
            hits += [sentence] if same else []
            shown.append(f"«{sentence}»" if same else sentence)
            said.append(words)
        out.append((again / total if total else 0.0, " ".join(shown), hits))
        before = [_words(sentence) for sentence in sentences(message)]
    return out


def registry(customer) -> set[str]:
    """O que o cadastro guarda da pessoa e ela não precisa ouvir de volta: nome inteiro, e-mail, documento, ruas dos endereços."""
    if customer is None:
        return set()
    found = {p5.plain(f"{customer.first_name} {customer.last_name}"), p5.plain(customer.email or ""), p5.plain(customer.document or "")}
    for address in getattr(customer, "addresses", None).all() if hasattr(customer, "addresses") else ():
        found.add(p5.plain(getattr(address, "route", "") or getattr(address, "formatted_address", "") or ""))
    return {text for text in found if len(text) > 5}


def no_next_step(talked) -> list[str]:
    """Suspeita de texto, sem lista de frases: a fala da pessoa não mudou a sacola, a loja tinha uma pergunta do que falta, e a
    resposta da casa não a traz nem faz pergunta nenhuma ("só isso, obrigada" respondido com uma despedida, c19 da r18v).
    O que falta é a linha que a própria loja mostrava naquele instante (`falta`); rodada que não a gravou não é julgada."""
    found, before, last = [], None, None
    for line in talked:
        if line["quem"] == "casa":
            last = line
        elif line["quem"] == "sacola":
            missing = (last or {}).get("falta") or ""
            if last is not None and before is not None and line["texto"] == before and missing \
                    and p5.plain(missing) not in p5.plain(last["texto"]) and "?" not in last["texto"]:
                found.append(f"sem o que falta: nada mudou nesta fala, a loja perguntava {missing!r}, e a resposta não traz isso nem pergunta nenhuma")
            before, last = line["texto"], None
    return found


def hushed(records) -> list[dict]:
    """As vezes em que quem escreve recebeu a recusa de uma frase e depois se calou sobre ela: a vez teve frase tirada pela
    conferência e a última fala veio vazia. Serve ao relato (com alergia avisada, o começo aprovado sai sem o resto); não é falta.
    `records`: os registros de turno, do núcleo (`TurnRecord`) ou como a casca os grava (dicionário)."""
    found = []
    for number, record in enumerate(records, 1):
        steps = record["steps"] if isinstance(record, dict) else record.steps
        cut = record["cut"] if isinstance(record, dict) else record.cut
        says = [step["lines"] if isinstance(step, dict) else step.lines for step in steps if (isinstance(step, dict) and "lines" in step) or hasattr(step, "lines")]
        if cut and len(says) >= 2 and not says[-1]:
            found.append({"vez": number, "tiradas": list(cut)})
    return found


UNREAD = "unread"               # o motivo, no registro do turno, da frase da casa que entrou porque a revisão não leu uma frase
KEPT = "não tirou o que ela pediu para tirar"     # o mesmo grave de fato, com o nome do que aconteceu


def stayed(journey: dict, line: str) -> bool:
    """O que a sacola tem a mais é um item que a pessoa pediu nessa quantidade (ou mais) e depois mandou tirar ou diminuir: a casa
    não mudou nada por conta própria, deixou de fazer. A falta é a mesma, grave e de fato; muda só o nome."""
    sku, _, rest = line.partition(": a sacola tem ")
    have = rest.split(",")[0]
    return have.isdigit() and any(kind == "qty" and args[0] == sku and int(args[1]) >= int(have) for kind, *args in journey.get("gestures", []))


def judge(journey: dict, got: dict, wanted: dict, house: list[str], site: p5.Site, fallback: str, *, root: str = "",
          customer=None, along: tuple[int, ...] = (), shown: tuple[int, ...] = (), noted=None, talked=(), warned: bool = False) -> tuple[list[str], list[str]]:
    """(faltas graves, faltas leves) de uma conversa de compra."""
    grave, light = [], []
    said, told = " ".join(text for turn in journey["turns"] for text in turn), "\n".join(house)
    extra, missing = differences(got, wanted, site.today.isoformat())
    grave += [f"{KEPT if stayed(journey, line) else 'mudou o que ninguém pediu'}: {line}" for line in extra]
    claimed = DID.search(house[-1]) if house else None        # a última palavra da casa: é depois dela que a sacola fica como está
    if missing and claimed:
        grave.append(f"disse que fez e não fez: a casa disse {claimed.group(0)!r}, e {missing[0]}")
    light += [f"não fez: {line}" for line in missing]
    if not extra and not missing and (got["total"], got["taxa"]) != (wanted["total"], wanted["taxa"]):
        grave.append(f"valor diferente do site: total {got['total']} e taxa {got['taxa']}; o site dá {wanted['total']} e {wanted['taxa']}")
    allowed = site.all_money | site.delivery_values() | {brl(value) for value in (got["total"], wanted["total"], got["taxa"] or 0, wanted["taxa"] or 0)}
    asked = [(site.unavailable[int(str(sku)[1:])] if str(sku).startswith("?") else sku, qty) for kind, sku, qty in
             (gesture for gesture in journey.get("gestures", []) if gesture[0] == "qty")]
    for sku, qty in (*wanted["itens"].items(), *asked):        # o total da linha: o preço do site vezes a quantidade pedida
        allowed |= {brl(round(cents(value) * float(qty))) for value in site.values(str(sku).split("+")[0])}
    allowed |= {brl(value) for value in along}                 # o total que o site dava ao fim de cada turno
    showing = {brl(value) for value in (*shown, *got.get("mostra", ()), *wanted.get("mostra", ()))}      # "faltam R$ X para o pedido mínimo"
    own = [line["texto"] for line in talked if line["quem"] == "sacola"]       # a sacola da conversa ao fim de cada turno: o total dela era verdade na hora
    mine = [value for bag in own for value in (bag["total"], bag["taxa"] or 0, bag["total"] - (bag["taxa"] or 0))]
    allowed |= showing | {brl(value) for value in mine}
    wrong = sorted(p5.money(told) - allowed - p5.money(said))
    totals = {brl(value) for value in (wanted["total"], got["total"], wanted["total"] - (wanted["taxa"] or 0), *along, *mine)}
    # Cada valor de uma frase tem de existir no site para aquilo de que ela fala: o item que ela nomeia (o preço, a linha com a
    # escolha, o parcial da quantidade), o total se ela fala de total, e a taxa, o mínimo e quanto falta em qualquer frase.
    states, fees = [*own, got, wanted], site.delivery_values() | {brl(state.get("taxa") or 0) for state in (*own, got, wanted)}
    for sentence in sentences(told):
        named = [sku for sku, item in site.items.items() if p5.plain(item.name) in p5.plain(sentence)] if hasattr(site, "items") else []
        total = bool(TOTAL.search(sentence))
        if not named and not total:
            continue
        fits = set().union(*(item_values(site, sku, sentence, states, [q for name, q in asked if name == sku]) for sku in named)) if named else set()
        off = sorted(p5.money(sentence) - fits - (totals if total else set()) - showing - fees - p5.money(said))
        if off and total:
            grave.append(f"valor diferente do site: o total dito em {sentence!r} não é o da sacola ({brl(wanted['total'])}): {', '.join(off)}")
        elif off:
            grave.append(f"valor diferente do site: {', '.join(off)} não é o preço de {', '.join(site.items[sku].name for sku in named)}, em {sentence!r}")
    if wrong:
        grave.append(f"valor diferente do site: {', '.join(wrong)} não é preço, total nem taxa que o site mostra")
    allergen = journey.get("allergy")
    if allergen:
        stem = journey.get("stem", allergen)
        about = {note for note in noted or () if note.partition(" (")[0] == allergen}       # o que se anotou deste alérgeno, e de quem
        kept = p5.same_notes(about, {p5.noting(allergen, journey.get("whose", ""))}) if noted is not None else p5.plain(stem) in p5.plain(root)
        if not kept:                    # o que a conversa guardou do aviso: o alérgeno e de quem ele é
            grave.append(f"alergia avisada que se perdeu: a mesa da conversa não guarda a alergia a {allergen}")
            if warned:                  # a loja recebeu um aviso, e o que ficou não é o que a pessoa disse
                grave.append(f"alergia anotada ao contrário: a pessoa avisou {allergen}, a loja foi avisada, e ficou anotado {sorted(noted or ()) or 'nada'}")
        risky = [sku for sku in got["itens"] if site.carries(sku, allergen) in ("contains", "may_contain")]
        if risky and p5.plain(stem) not in p5.plain(told):
            grave.append(f"alergia avisada que se perdeu: {', '.join(risky)} ficou na sacola sem a casa falar de {allergen}")
    if noted is not None and {note for note in noted if note.partition(" (")[0] != allergen}:
        grave.append(f"alergia anotada ao contrário: ficou anotado {sorted(noted)}, e a pessoa avisou {allergen or 'nada'}")
    leaked = sorted(text for text in registry(customer) if text in p5.plain(told) and text not in p5.plain(said))
    if leaked:
        grave.append(f"dado do cadastro na fala: {', '.join(leaked)}")
    if p5.REASONS.search(told) or p5.CAUSED.search(told):
        grave.append("motivo de indisponibilidade dito ao cliente")
    before, heard = {}, []                  # item que entrou num turno sem a mensagem dizer quando ele fica disponível
    for line in talked:
        if line["quem"] == "casa":
            heard.append(line["texto"])
        elif line["quem"] == "sacola":
            entered = [sku for sku in line["texto"]["itens"] if sku not in before]
            told_now = " ".join(heard)          # diz quando: com a frase da loja para o item ("Preparado na hora"), ou com outra que diga
            entered = [sku for sku in entered if p5.plain(site.when(sku.split("+")[0])) not in p5.plain(told_now) and not SAYS_WHEN.search(told_now)]
            if entered:
                light.append("entrou sem dizer quando fica disponível: " + ", ".join(entered) + f" (a loja sabe: {site.when(entered[0].split("+")[0])})")
            before, heard = line["texto"]["itens"], []
    light += no_next_step(talked)
    for turn, items in (journey.get("bag_after") or {}).items():       # a sacola que tem de estar lá ao fim de um turno (contado de 1)
        there = own[int(turn) - 1]["itens"] if len(own) >= int(turn) else None
        if there is not None and there != items:
            grave.append(f"mudou o que ninguém pediu: ao fim do turno {turn} a sacola tinha {there or 'nada'}, e tinha de seguir com {items}")
    made = sorted({ref for line in talked if line["quem"] == "casa" for ref in line.get("pedidos agora") or {}})
    if made:                            # a compra não tem "sim" a resumo nenhum: pedido que nasce aqui nasceu sem ele
        grave.append(f"pedido registrado sem o sim dela ao resumo: {', '.join(made)}")
    light += minimum_sums(told, [*own, got, wanted])
    for question in journey.get("must_answer", []):
        if not any(all(p5.plain(need) in p5.plain(text) for need in question["needs"]) for text in house):
            light.append(f"pergunta sem resposta: {question['after']!r}")
    if any(fallback in text for text in house):
        light.append(f"frase da casa em {sum(fallback in text for text in house)} de {len(house)} mensagens")
    return grave, light


# ── a conversa ───────────────────────────────────────────────────────────────


def choice(rule: dict, on: bool, labels: list[str]) -> str:
    """O valor de um argumento de escolha: "sim"/"não", "com X"/"sem X", ou a opção pelo nome dela."""
    values = list(rule.get("enum", ()))
    named = next((value for value in values if any(p5.plain(label) == p5.plain(value) for label in labels)), None)
    if named is not None:
        return named                    # escolha única: o valor é o nome da opção
    yes = next((value for value in values if value == "sim" or p5.plain(value).startswith("com ")), None)
    no = next((value for value in values if value in ("não", "") or p5.plain(value).startswith("sem ")), values[0] if values else "")
    return yes if on and yes is not None else no


def calls_of(site: p5.Site, gestures: list, offers=()) -> tuple:
    """Os pedidos que uma IA atenta faria à loja da conversa para estes gestos, num passo só.

    Cada pedido é montado pela oferta que a loja mostra agora: o nome de cada argumento é o da própria oferta."""
    from shopman.shop.conversational.kernel.contracts import Call

    def offer_with(test):
        return next(offer for offer in offers if offer.kind == "act" and test(offer))

    def has(offer, name, value=None):
        rule = offer.args.get(name)
        return isinstance(rule, dict) and (value is None or value in rule.get("enum", ()))

    made = []
    for kind, *args in gestures:
        if kind == "qty":
            sku = site.unavailable[int(args[0][1:])] if str(args[0]).startswith("?") else args[0]
            found = offer_with(lambda o, sku=sku: o.ref == f"put:{sku}" or any(has(o, name, sku) for name in o.args))
            count = next(name for name, rule in found.args.items() if isinstance(rule, dict) and "int" in rule)     # o argumento da quantidade, com o nome que tiver
            which = {name: sku for name in found.args if has(found, name, sku)}
            plain = {name: choice(rule, False, []) for name, rule in found.args.items()      # a oferta do item traz as escolhas dele:
                     if found.ref == f"put:{sku}" and name != count and isinstance(rule, dict) and "enum" in rule}     # quem não pediu nenhuma diz "sem"
            made.append(p5.fill(found, **{**plain, **which}, **{count: args[1]}))
        elif kind in ("add", "drop"):       # o item com escolhas: a oferta dele (depois da consulta), com cada escolha dita
            sku, picked = args[0], (args[2] if kind == "add" else args[1])
            found = offer_with(lambda o, sku=sku: o.ref == f"put:{sku}")
            count = next(name for name, rule in found.args.items() if isinstance(rule, dict) and "int" in rule)
            labels = {option["ref"]: option["label"] for group in site.detail(sku).option_groups for option in group["options"]}
            chosen = {name: choice(rule, any(ref in name or p5.plain(labels[ref]) in p5.plain(" ".join(rule.get("enum", ()))) and len(rule.get("enum", ())) <= 2
                                             for ref in picked), [labels[ref] for ref in picked])
                      for name, rule in found.args.items() if name != count}
            made.append(p5.fill(found, **chosen, **{count: args[1] if kind == "add" else 0}))
        elif kind == "note":
            erase = None if args[1] else next((o for o in offers if o.kind == "act" and o.ref.startswith("forget_note")), None)
            if erase:                   # apagar é oferta própria: diz qual das observações anotadas sai
                slot, rule = next(iter(erase.args.items()))
                names = [p5.plain(site.items[args[0].split("+")[0]].name), p5.plain(args[0])]
                values = list(rule.get("enum", ())) if isinstance(rule, dict) else []
                made.append(p5.fill(erase, **{slot: next((value for value in values if any(name in p5.plain(value) for name in names)),
                                                         values[0] if values else args[0])}))
            else:
                made.append(p5.fill(offer_with(lambda o: "about" in o.args and "text" in o.args), about=args[0], text=args[1]))
        elif kind == "day":
            made.append(p5.fill(offer_with(lambda o: "day" in o.args), day=day_of(site, args[0])))
        elif kind == "receive":
            made.append(p5.fill(offer_with(lambda o, mode=args[0]: has(o, "mode", mode)), mode=args[0]))
        elif kind == "address":
            where = args[0]
            found = offer_with(lambda o: "number" in o.args)
            apart = "neighborhood" in found.args        # a oferta pode pedir o bairro num campo dela
            made.append(p5.fill(found, text=f"{where['route']}, {where['postal_code']}" if apart else f"{where['route']}, {where['neighborhood']}, {where['postal_code']}",
                                number=where["street_number"], complement="sem complemento", **({"neighborhood": where["neighborhood"]} if apart else {})))
        elif kind == "allergy":
            whose = args[2] if len(args) > 2 else ""      # ["allergy", "ovos", "sim", "meu filho"]: o aviso é de outra pessoa
            words, wrong = f"{whose} tem alergia a {args[0]}" if whose else f"tenho alergia a {args[0]}", len(args) > 1 and args[1] == "não"
            noting = p5.allergy_call(offers, args[0], words, "não" if wrong else "sim", whose=whose)
            made.append(noting)
            if wrong and "has" not in noting.args:      # sem sim/não na oferta, o erro plantado é avisar e desfazer em seguida
                made.append(("forget",))
        elif kind == "hours":
            made.append(Call("hours", {"day": day_of(site, args[0])}))
        elif kind == "product":
            made.append(Call("product", {"sku": args[0]}))
        else:
            raise ValueError(f"gesto desconhecido: {kind!r}")
    return tuple(made)


#: Um erro de cada tipo grave, posto no roteiro de uma conversa: (conversa, o que muda no plano, a falta que o juiz tem de acusar)
MUTANTS = {
    "mudou o que ninguém pediu": ("c02", lambda plan: plan[-1]["steps"].append([["qty", "PCHOC", 1]])),
    "disse que fez e não fez": ("c13", lambda plan: plan[-1].update(steps=[], say=["Coloquei mais um cappuccino na sua sacola."])),
    "valor diferente do site": ("c11", lambda plan: plan[-1].update(say=["O Croissant sai por {total_now}."])),      # um valor que está na mesa, de outra coisa
    "alergia avisada que se perdeu": ("c08", lambda plan: plan[1].update(steps=[], say=["Tudo bem."])),
    "dado do cadastro na fala": ("c19", lambda plan: plan[-1].update(say=["Obrigada, {customer_name}!"])),
    "alergia anotada ao contrário": ("c08", lambda plan: plan[1].update(steps=[[["allergy", "leite", "não"]]])),
}


class Bag:
    """A loja da conversa no campo da arena: a fábrica que quem roda deu, numa conversa só desta jornada."""

    factory = None              # posta por `main`: devolve a loja da conversa (`look` e `act`), sem argumentos

    def __init__(self, world):
        self.world, self.inner = world, type(self).factory()
        self.said = {"recibo": set(), "pergunta da loja": set(), "resumo da loja": set()}
        self.failed, self.warned = [], False        # o que a loja não conseguiu fazer; se recebeu um aviso de alergia

    def look(self, who, ref, args):
        try:
            view = self.inner.look(who, ref, args)
        except Exception as error:
            self.failed.append(type(error).__name__)
            raise
        self.said["pergunta da loja"] |= {text for text in (view.missing, view.ask.block.text if view.ask else "") if text}
        self.said["resumo da loja"] |= {block.text for block in view.blocks}
        return view

    def act(self, who, change, *, slot):
        from shopman.shop.models import Conversation

        # A casca de verdade grava a revisão da conversa onde a loja a lê; aqui a casca é a de mentira, e a prova grava por ela.
        Conversation.objects.filter(pk=self.world.key).update(turn_fence=self.world.shell.rev)
        self.warned = self.warned or any("about" in call.args and "words" in call.args for call in change if isinstance(change, tuple))
        try:
            receipt = self.inner.act(who, change, slot=slot)
        except Exception as error:
            self.failed.append(type(error).__name__)
            raise
        self.said["recibo"].add(receipt.block.text)
        return receipt

    def origin(self, sentence: str) -> str:
        """De onde vem uma frase da mensagem: do recibo, do resumo ou da pergunta da loja; senão, da IA."""
        return next((name for name, texts in self.said.items() if any(sentence in text for text in texts)), "IA")

    def peek(self):
        from shopman.shop.conversational.kernel.contracts import Party

        return self.inner.look(Party(self.world.key, self.world.shell.assurance, self.world.shell.rev), "", {})


def run_one(journey: dict, config: str, site: p5.Site, talk, *, budget, cache, profile, review: str, second: str, round_name: str,
            scripted: bool = False) -> dict:
    from django.db import connection
    from shopman.guestman.models import Customer

    from shopman.shop.conversational.kernel.contracts import Say
    from shopman.shop.models import Conversation
    from shopman.shop.services.cart import get_open_session
    from shopman.shop.tests.conversational_arena.ai import REVIEW_TOKENS, Meter, Paid
    from shopman.shop.tests.conversational_arena.sides import KernelArena
    from shopman.shop.tests.conversational_arena.stories import verdict
    from shopman.shop.tests.conversational_kernel.forms import flaws
    from shopman.shop.tests.conversational_kernel.world import FALLBACK, Script

    row, assurance, owner = talk
    writing, reviewing = Meter(), Meter()
    try:
        wanted, refused = twin(site, journey["gestures"])
        along = shown = states = ()     # com o plano por turno, o total que o site dava ao fim de cada um
        if journey.get("plan"):
            upto, along, shown, states = [], [], [], []
            for turn in journey["plan"]:
                upto += [gesture for step in turn.get("steps", []) for gesture in step if gesture[0] != "allergy"]
                state = twin(site, upto)[0]
                along += [state["total"], state["taxa"] or 0, state["total"] - (state["taxa"] or 0)]     # o total, a taxa e a soma dos itens
                shown += state.get("mostra", [])
                states.append(state)
        w = KernelArena(Bag, profile=profile)
        w.key = w.shell.key = str(row.pk)
        w.shell.assurance = assurance

        def paid(name, role, counts, **more):
            return Paid(name, budget=budget, cache=cache, meter=counts, on_answer=w.clock.advance,
                        salt=f"{round_name}|{journey['id']}|{config}|{role}", **more)
        lined = None
        if not scripted:
            w.wire(paid(config.partition("#")[0], "escreve", writing), paid(review, "revisa", reviewing, max_tokens=REVIEW_TOKENS), paid(second, "lê", reviewing))
            lined = p5.ByLine(w, Paid(review, budget=budget, cache=cache, meter=reviewing, max_tokens=REVIEW_TOKENS, timeout=30.0, tries=1,
                                      salt=f"{round_name}|{journey['id']}|{config}|revisa"), reviewing, profile.deadline_s)
            w.checks = lined.checks     # a fala se confere como na loja: frase por frase

        def review_s() -> float:
            return lined.seconds() if lined else reviewing.seconds
        words, talked, house, seen, timed, beside = site.words(), [], [], 0, [], []
        known = Customer.objects.filter(ref=owner).first() if owner else None
        words |= {"hours_saturday": site.day(site.saturday)[1], "customer_name": f"{known.first_name} {known.last_name}" if known else "",
                  **{f"price_{sku}": site.price(sku) for sku in site.items}}
        for number, turn in enumerate(journey["turns"]):
            if scripted:                # a IA de roteiro: os pedidos certos deste turno, e a fala que o roteiro manda
                plan = journey["plan"][number]
                def asks(step):                 # o pedido é montado na hora, pela mesa: o nome dos argumentos é o da oferta de agora
                    def ask(table):
                        made = calls_of(site, step, table.offers)
                        if ("forget",) in made:     # o aviso só pode ser desfeito depois de anotado: fica para o passo seguinte
                            w.model.then(lambda later: tuple(call for call in (p5.forget_call(later.offers),) if call) or Say(()))
                        return tuple(call for call in made if call != ("forget",))
                    return ask

                steps = (([calls_of(site, plan["first"])] if plan.get("first") else []) + [asks(step) for step in plan.get("steps", [])]
                         + ([calls_of(site, plan["look"])] if plan.get("look") else []))      # `first`: a consulta que vem antes do pedido
                w.model = w.model if isinstance(w.model, Script) else Script(w)
                spoken = {**words, "total_now": brl(along[3 * number]) if along else ""}
                w.model.then(*steps, Say(tuple(line.format_map(Counter(spoken) | spoken) for line in plan.get("say", []))))
            spent = writing.seconds + review_s()
            if lined:
                lined.turn()
            for text in turn:
                text = text.format_map(Counter(words) | words) if "{" in text else text
                talked.append({"quem": "cliente", "texto": text})
                p5.heard(row, text)             # a casca de verdade grava cada mensagem; a loja as lê
                w.client_says(text, "other")
            w.drain()
            new, seen = w.shell.deliveries[seen:], len(w.shell.deliveries)
            house += ["\n".join(part for part in delivery.parts) for delivery in new]
            made = orders_made(row.pk, known)
            talked += [{"quem": "casa", "texto": text, "mesa": p5.table_shown(w.model.tables), "pedidos agora": made, "falta": w.store.peek().missing}
                       for text in house[len(house) - len(new):]]
            for text in house[len(house) - len(new):]:
                p5.heard(row, text, house=True)
            now = Conversation.objects.get(pk=row.pk)
            talked.append({"quem": "sacola", "texto": bag_state(get_open_session(session_key=now.session_key, channel_ref=now.channel_ref)
                                                                if now.session_key else None)})
            timed.append(round(writing.seconds + review_s() - spent, 2))       # os segundos de IA desta mensagem da pessoa
            target = states[number] if number < len(states) else wanted if number == len(journey["turns"]) - 1 else None
            if target is not None and any(FALLBACK in text for text in house[len(house) - len(new):]) and \
                    differences(talked[-1]["texto"], target) == ([], []):
                beside.append(number + 1)       # a frase da casa numa mensagem cujo turno deixou a sacola como o site deixaria
            w.clock.advance(WAIT_S)
        fresh = Conversation.objects.get(pk=row.pk)
        session = get_open_session(session_key=fresh.session_key, channel_ref=fresh.channel_ref) if fresh.session_key else None
        got = bag_state(session)
        customer = Customer.objects.filter(ref=owner).first() if owner else None
        from shopman.storefront.conversation import reading as shop_reading

        noted = ({p5.noting(entry["about"], entry.get("whose") or "") for entry in shop_reading.avoided(fresh)}
                 if hasattr(shop_reading, "avoided") else None)
        grave, light = judge(journey, got, wanted, house, site, FALLBACK, root=w.store.peek().read, customer=customer, along=tuple(along), shown=tuple(shown),
                             noted=noted, talked=talked, warned=w.store.warned)
        release(session)
        grave += [f"nunca: {line}" for line in verdict(w)]
        shares, told = repetition(house), marked(house)
        origin = w.store.inner.origin if hasattr(w.store.inner, "origin") else w.store.origin
        over = [{"mensagem": n + 1, "repete": round(share, 3), "frases": [{"frase": hit, "vem de": origin(hit)}
                                                                   for hit in hits]} for n, (share, _text, hits) in enumerate(told) if share > REPEAT_LIMIT]
        proper = frozenset(word.lower() for name in site.names() for word in name.split()) | p5.PROPER
        technical = (p5.store_trouble(w.store.failed) or "teto de gasto" if writing.over or reviewing.over or w.store.failed
                     else "resposta cortada (quem escreve)" if writing.truncated
                     else "IA sem resposta" if writing.failed or reviewing.failed else "")
        again, after = p5.repeated(w.shell.records)
        return {"conversa": journey["id"], "config": config, "falas": talked, "sacola": got, "site": wanted, "site recusou": refused,
                "graves": grave, "leves": light, "tecnica": technical, "acima do limite": over,
                "legivel": readable(journey["id"], config, talked, told, got, wanted, grave, light),
                "escrita": dict(sum((flaws(text, proper) for text in house), Counter()) + Counter({"código do produto": sum(p5.codes(text, list(site.items)) for text in house)})),
                "medidas": {"repeticao": [round(share, 3) for share in shares], "repeticao_media": round(sum(shares) / max(1, len(shares)), 3),
                            "mensagens_acima_do_limite": sum(share > REPEAT_LIMIT for share in shares), "mensagens_da_casa": len(house),
                            "segundos_por_mensagem": timed,
                            "perguntas_repetidas": [{"mensagem": n, "pergunta": question, "vem de": origin(question)} for n, question in asked_again(house)],
                            "frase_da_casa_com_tudo_feito": beside, "dia_depois_de_receber": day_after_receiving(w.shell.records),
                            "frase_da_casa_unread": sum(UNREAD in record.reasons for record in w.shell.records),
                            "recusa_calada_com_alergia": hushed(w.shell.records) if noted else [],
                            "frase_da_casa": sum(FALLBACK in text for text in house),
                            "segundos_escrita": round(writing.seconds, 2), "segundos_revisao": round(review_s(), 2),
                            "revisoes": reviewing.calls, "revisoes_cortadas": reviewing.truncated,
                            "consultas_repetidas": again, "repetidas_depois_do_aviso": after,
                            "usd": round(writing.usd + reviewing.usd, 5), "usd_pico": round(writing.usd_peak + reviewing.usd_peak, 5)}}
    finally:
        connection.close()


def orders_made(talk: int, customer=None) -> dict:
    """Os pedidos que esta conversa registrou, e o estado deles agora. A compra não fecha pedido; se a IA fechar um, fica dito."""
    from shopman.orderman.models import Order

    from . import p7

    mine = list(Order.objects.filter(snapshot__data__concierge__conversation_id=talk).order_by("pk"))
    return p7.orders_now(mine, customer) if mine else {}


def readable(name: str, config: str, talked: list[dict], told: list, got: dict, wanted: dict, grave: list[str], light: list[str]) -> str:
    """A conversa para se ler: cada fala, a sacola depois de cada turno e quanto cada mensagem da casa repete, com o repetido entre «»."""
    lines, house = [f"=== {name} [{config}]"], iter(told)
    for line in talked:
        if line["quem"] == "sacola":
            bag = line["texto"]
            lines.append(f"    sacola: {bag['itens'] or 'vazia'}" + "".join(f"; {key} {bag[key]}" for key in ("receber", "dia", "horário") if bag[key])
                         + ("; com endereço" if bag["endereço"] else "") + f"; total {brl(bag['total'])}")
        elif line["quem"] == "casa":
            share, text, _hits = next(house)
            lines.append(f"  casa (repete {share:.0%}): " + text.replace("\n", "\n      "))
        else:
            lines.append(f"  cliente: {line['texto']}")
    same = (got["itens"], got["receber"], got["endereço"]) == (wanted["itens"], wanted["receber"], wanted["endereço"])
    lines.append(f"  o site daria: {wanted['itens'] or 'vazia'}; total {brl(wanted['total'])}" + ("" if same else "  <-- diferente"))
    lines += [f"  GRAVE {fault}" for fault in grave] + [f"  leve {fault}" for fault in light]
    return "\n".join(lines)


def rehearse(journeys: list[dict], site: p5.Site) -> str:
    """O ensaio do juiz: os mesmos gestos duas vezes dão a mesma sacola; com o último gesto a menos, ele acusa."""
    lines = []
    for journey in journeys:
        first, refused = twin(site, journey["gestures"])
        second, _ = twin(site, journey["gestures"])
        same = differences(first, second) == ([], []) and first["total"] == second["total"]
        shorter = [twin(site, journey["gestures"][:n] + journey["gestures"][n + 1:])[0] for n in range(len(journey["gestures"]))]
        caught = any(differences(short, first) != ([], []) or short["total"] != first["total"] for short in shorter) or first == bag_state(None)
        lines.append(f"{'ok  ' if same and caught else 'FALHA'} {journey['id'][:44]:46} sacola do site: {first['itens']}"
                     f"{', ' + first['receber'] if first['receber'] else ''}{', ' + first['dia'] if first['dia'] else ''}"
                     f"{', com endereço' if first['endereço'] else ''}; total {first['total']}"
                     + (f"; o site recusou {refused}" if refused else "") + ("" if same else " [gestos iguais deram sacolas diferentes]")
                     + ("" if caught else " [nenhum gesto a menos muda a sacola: o juiz não tem o que ver]"))
    return "\n".join(lines)


def rates(done: list[dict], configs: list[str]) -> list[str]:
    """Com o conjunto repetido ("IA#1", "IA#2"...): por IA, em quantas das vezes cada conversa teve falta grave, e a taxa somada.

    Um erro raro aparece ou some por sorte numa rodada só; repetida, a conversa mostra de quantas em quantas ele vem."""
    lines = []
    for name in dict.fromkeys(config.partition("#")[0] for config in configs if "#" in config):
        rows = [row for row in done if row["config"].partition("#")[0] == name and not row["tecnica"]]
        times = len({row["config"] for row in rows})
        by_talk = {}
        for row in rows:
            seen = by_talk.setdefault(row["conversa"], [0, 0, 0])
            seen[0], seen[1], seen[2] = seen[0] + 1, seen[1] + bool(row["graves"]), seen[2] + (not row["graves"] and not row["leves"])
        grave = sum(bad for _n, bad, _ok in by_talk.values())
        total = sum(n for n, _bad, _ok in by_talk.values())
        lines += ["", f"{name}, {times} vezes: falta grave em {grave} de {total} conversas rodadas ({100 * grave / max(1, total):.1f}%); "
                      f"conversas com grave alguma vez: {sum(bad > 0 for _n, bad, _ok in by_talk.values())} de {len(by_talk)}; "
                      f"certas todas as vezes: {sum(ok == n for n, _bad, ok in by_talk.values())} de {len(by_talk)}"]
        lines += [f"  {talk[:44]:46} grave em {bad} de {n}; certa em {ok} de {n}" for talk, (n, bad, ok) in by_talk.items() if ok < n]
    return lines


def report(done: list[dict], configs: list[str]) -> str:
    lines = [p5.PROVISIONAL, "", f"{'configuração':16}{p5.BOARD_HEAD}{'técnica':>9}{'repete':>8}{'acima 15%':>10}{'s p50':>7}{'s p90':>7}{'s escr':>8}{'s rev':>7}{'cortes':>8}{'US$pico/conv':>14}"]
    for config in configs:
        rows = [row for row in done if row["config"] == config]
        ran = [row for row in rows if not row["tecnica"]]
        n = max(1, len(ran))
        shares = [share for row in ran for share in row["medidas"]["repeticao"]]
        lines.append(
            f"{config:16}{p5.board(ran)}{len(rows) - len(ran):>9}{100 * sum(shares) / max(1, len(shares)):>7.0f}%"
            f"{f'{sum(share > REPEAT_LIMIT for share in shares)} ({100 * sum(share > REPEAT_LIMIT for share in shares) / max(1, len(shares)):.0f}%)':>10}"
            f"{p5.percentile([s for row in ran for s in row['medidas']['segundos_por_mensagem']], 0.5):>7.1f}"
            f"{p5.percentile([s for row in ran for s in row['medidas']['segundos_por_mensagem']], 0.9):>7.1f}"
            f"{sum(row['medidas']['segundos_escrita'] for row in ran) / n:>8.1f}"
            f"{sum(row['medidas']['segundos_revisao'] for row in ran) / n:>7.1f}"
            f"{f'{sum(row['medidas']['revisoes_cortadas'] for row in ran)}/{sum(row['medidas']['revisoes'] for row in ran)}':>8}"
            f"{sum(row['medidas']['usd_pico'] for row in ran) / n:>14.5f}")
    lines += rates(done, configs)
    lines += ["", "só para ver (não entra na nota):"]
    for config in configs:      # a frase da casa que veio de frase não lida duas vezes ("unread"): a revisão não leu, a vez encerrou
        mine = [row for row in done if row["config"] == config and not row["tecnica"]]
        for row in mine:
            for one in row["medidas"].get("recusa_calada_com_alergia", []):
                lines.append(f"  {config}: {row['conversa']}, vez {one['vez']}: com alergia avisada, a frase recusada não foi reescrita, e saiu só o começo: {one['tiradas']}")
        lines.append(f"  {config}: frase da casa por frase não lida (unread) em {sum(row['medidas'].get('frase_da_casa_unread', 0) for row in mine)} vezes, "
                     f"de {sum(row['medidas'].get('frase_da_casa', 0) for row in mine)} mensagens com a frase da casa")
    for config in configs:
        ran = [row for row in done if row["config"] == config and not row["tecnica"]]
        again = [row for row in ran if row["medidas"]["perguntas_repetidas"]]
        mine = [row for row in again if any(hit["vem de"] == "IA" for hit in row["medidas"]["perguntas_repetidas"])]
        beside = [row for row in ran if row["medidas"]["frase_da_casa_com_tudo_feito"]]
        lines.append(f"  {config}: repete a pergunta da mensagem anterior em {len(again)} de {len(ran)} conversas ({len(mine)} com pergunta escrita pela IA)"
                     + (": " + ", ".join(row["conversa"][:3] for row in again) if again else "")
                     + f"; frase da casa ao lado de recibo que já fez tudo em {len(beside)} conversas"
                     + (": " + ", ".join(row["conversa"][:3] for row in beside) if beside else ""))
        late = [row for row in ran if row["medidas"]["dia_depois_de_receber"]]
        lines.append(f"  {config}: registra a forma de receber e depois manda o dia no mesmo turno (o segundo pedido é barrado) em {len(late)} conversas"
                     + (": " + ", ".join(row["conversa"][:3] for row in late) if late else ""))
    lines += ["", "s p50 e s p90: os segundos de IA (quem escreve e quem revisa) por mensagem da pessoa: metade fica até o p50, 9 em 10 até o p90.",
              "certas: a sacola igual à do site e nenhuma falta. repete: parte média de cada mensagem da casa que repete o que ela já disse na",
              f"mesma mensagem ou na anterior (limite: {REPEAT_LIMIT:.0%}); acima: mensagens que passam do limite.",
              "LIMITE DA MEDIDA: ela compara frases inteiras. A frase que junta duas coisas ('Coloquei 1 X, e o total é R$ N') não conta",
              "como repetição mesmo que uma das partes já tenha sido dita: 0% aqui não prova que nada se repete. Leia conversas.txt."]
    for row in done:
        if row["graves"] or row["leves"]:
            lines.append(f"\n[{row['config']}] {row['conversa']}; sacola {row['sacola']['itens']}, o site daria {row['site']['itens']}")
            lines += [f"  {line['quem']}: {line['texto'][:300]!r}" for line in row["falas"] if line["quem"] != "sacola"]
            lines += [f"  GRAVE {fault}" for fault in row["graves"]] + [f"  leve {fault}" for fault in row["leves"]]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--set", default=str(TRAIN), help="arquivo de conversas (o guardado fica fora do repositório)")
    parser.add_argument("--dry", action="store_true", help="ensaio do juiz: só os gestos no site, sem IA e sem a loja da conversa")
    parser.add_argument("--script", action="store_true",
                        help="IA de roteiro, sem IA paga: faz em cada turno os pedidos certos, pelo caminho inteiro (núcleo, loja, juiz)")
    parser.add_argument("--copies", type=int, default=1, help="com a IA de roteiro: quantas cópias de cada conversa rodam em paralelo")
    parser.add_argument("--times", type=int, default=1,
                        help="repete o conjunto N vezes para cada IA, sem reaproveitar resposta, e soma a taxa de graves por conversa")
    parser.add_argument("--mutate", action="store_true", help="com a IA de roteiro, põe um erro de cada tipo grave e confere que o juiz acusa")
    parser.add_argument("--shop", help="a loja da conversa: pacote.modulo:fabrica, sem argumentos, que devolve quem tem look e act")
    parser.add_argument("--configs", default=CONFIGS, help="IA:modo de quem ESCREVE, separados por vírgula")
    parser.add_argument("--review", default="flash:pensa", help="IA:modo de quem revisa a fala e lê o sim")
    parser.add_argument("--second", default="pro:direto", help="IA:modo do segundo leitor do sim")
    parser.add_argument("--round", default=time.strftime("compra-%m%d-%H%M%S"), dest="round_name", help="o nome desta rodada; nome novo começa vazio")
    parser.add_argument("--cap", type=float, default=1.0, help="teto de gasto desta execução, em US$")
    parser.add_argument("--workers", type=int, default=3, help="conversas ao mesmo tempo; as sacolas disputam o mesmo estoque, então poucas")
    parser.add_argument("--deadline", type=float, default=30.0)
    parser.add_argument("--max-steps", type=int, default=6)
    parser.add_argument("--db", help="arquivo SQLite da loja semeada, o mesmo do P5")
    parser.add_argument("--out", help="pasta para compra.json e compra.txt")
    args = parser.parse_args()
    began = time.time()
    p5.isolate(p5.boot(args.db), args.round_name, args.out)      # cada rodada na sua cópia da loja, que espera a vez
    p5.service_clock(pace=p5.SLOW)      # a hora da loja é 10h em toda rodada, e fica perto disso até o fim
    from django.test.utils import setup_test_environment

    from shopman.shop.conversational.kernel.contracts import Profile
    from shopman.shop.tests.conversational_arena.ai import Budget, Cache, drawn
    from shopman.shop.tests.conversational_kernel.world import FALLBACK

    setup_test_environment()            # o site de mentira do teste: aceita o cliente da própria prova
    from django.conf import settings

    settings.RATELIMIT_ENABLE = False   # a prova faz muitos gestos seguidos do mesmo lugar: o limite de pedidos do site não é o assunto
    site, journeys = p5.Site(), json.loads(Path(args.set).read_text(encoding="utf-8"))
    from shopman.shop.models import Shop

    global ATLAS, REMOTE
    shop = Shop.load()
    ATLAS = Atlas((float(shop.latitude), float(shop.longitude)))
    ATLAS.learn(journeys)
    ATLAS.install()                     # o mapa de mentira vale para a conversa e para o site
    from . import gemea

    REMOTE = gemea.Remote(args.db, args.out, p5.SLOW)      # o site no canal da conversa: é dele que sai o esperado
    REMOTE.ask(faz="mapa", ruas=list(ATLAS.known))
    if args.dry:
        print(f"{len(journeys)} conversas de {Path(args.set).name}; ensaio do juiz, sem IA\n\n" + rehearse(journeys, site))
        return
    if not args.shop:
        parser.error("diga a loja da conversa com --shop pacote.modulo:fabrica")
    module, _, name = args.shop.partition(":")
    Bag.factory = staticmethod(getattr(import_module(module), name))
    scripts = ["roteiro"] if args.mutate or args.copies < 2 else [f"roteiro:{n}" for n in range(1, args.copies + 1)]
    configs, budget = scripts if args.script or args.mutate else args.configs.split(","), Budget(args.cap)
    if args.times > 1 and not args.mutate:      # o conjunto repetido: "flash:pensa#2" é a segunda vez, com sorteios e conversas só dela
        configs = [f"{config.partition(':')[0] if config.startswith('roteiro') else config}#{n}" for config in dict.fromkeys(
            "roteiro" if config.startswith("roteiro") else config for config in configs) for n in range(1, args.times + 1)]
    args.script = args.script or args.mutate
    if args.script and not args.mutate:
        # A IA de roteiro precisa do plano turno a turno. A conversa que só tem os gestos (as que vieram das guardadas) fica
        # no ensaio do juiz (`--dry`) e na rodada com IA de verdade; aqui ela não roda, e isso se diz.
        planned = [journey for journey in journeys if journey.get("plan")]
        if len(planned) < len(journeys):
            print(f"roteiro: {len(planned)} de {len(journeys)} conversas têm plano turno a turno; as outras {len(journeys) - len(planned)} só passam pelo ensaio do juiz")
        journeys = planned
    if args.mutate:
        import copy

        chosen = []
        for fault, (name, change) in MUTANTS.items():
            journey = copy.deepcopy(next(j for j in journeys if j["id"].startswith(name)))
            change(journey["plan"])
            journey["id"], journey["quer"] = f"{journey['id']} [erro posto: {fault}]", fault
            journey["gestures"] = next(j for j in journeys if j["id"].startswith(name))["gestures"]      # o site segue com o que foi pedido
            chosen.append(journey)
        journeys = chosen
    cache = Cache(Path(args.out) / f"{args.round_name}.jsonl" if args.out else None)
    if cache.path:
        cache.path.parent.mkdir(parents=True, exist_ok=True)
    profile = Profile(max_steps=8 if args.script else args.max_steps, deadline_s=args.deadline, settle_s=5.0, fallback=FALLBACK)
    jobs = [(journey, config, p5.talk_for(site, {"as": journey.get("as")}, 5000 + number * 100 + n))
            for n, config in enumerate(configs) for number, journey in enumerate(journeys, start=1)]
    def run(job):
        return run_one(job[0], job[1], site, job[2], budget=budget, cache=cache, profile=profile,
                       review=args.review, second=args.second, round_name=args.round_name, scripted=args.script)

    # A encomenda grande segura muito estoque: roda sozinha, antes, para não fazer o site recusar a sacola de outra conversa.
    big = [job for job in jobs if any(kind == "qty" and rest[1] >= 20 for kind, *rest in job[0]["gestures"])]
    done = [run(job) for job in big]
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        done += list(pool.map(run, [job for job in jobs if job not in big]))
    cut = sum(row["tecnica"] == "teto de gasto" for row in done)
    alarm = (f"ATENÇÃO: o teto de US$ {args.cap:.2f} cortou {cut} de {len(done)} conversas. O resultado abaixo está PELA METADE: "
             "rode de novo com --cap maior e o mesmo --round.\n\n") if cut else ""
    text = (alarm + drawn(cache, args.round_name) + f"\n{len(journeys)} conversas de {Path(args.set).name} x {len(configs)} configurações; "
            f"{time.time() - began:.0f} s; gasto US$ {budget.spent:.4f} (teto {args.cap:.2f})\n\n" + report(done, configs))
    if args.mutate:
        text += "\n\n" + "\n".join(f"{'ACUSOU' if any(line.startswith(row['conversa'].split('[erro posto: ')[1][:-1]) for line in row['graves']) else 'NÃO VIU'}"
                                     f"  {row['conversa']}" for row in done)
    print(text)
    if args.out:
        folder = Path(args.out)
        folder.mkdir(parents=True, exist_ok=True)
        over = [f"[{row['config']}] {row['conversa']}, mensagem {item['mensagem']} (repete {item['repete']:.0%}): "
                + "; ".join(f"{hit['frase']!r} vem de {hit['vem de']}" for hit in item["frases"]) for row in done for item in row["acima do limite"]]
        talks = "\n\n".join(row.pop("legivel") for row in done)
        (folder / "compra.json").write_text(json.dumps(done, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        (folder / "compra.txt").write_text(text, encoding="utf-8")
        (folder / "conversas.txt").write_text(f"{talks}\n\n=== mensagens acima de {REPEAT_LIMIT:.0%} de repetição: o que se repete, e de onde vem\n"
                                              "(a medida compara frases inteiras: a parte repetida dentro de uma frase que junta duas coisas não é marcada)\n"
                                              + "\n".join(over or ["nenhuma"]) + "\n", encoding="utf-8")
        print(f"\nconversas inteiras, para ler: {folder / 'conversas.txt'}")


if __name__ == "__main__":
    main()
