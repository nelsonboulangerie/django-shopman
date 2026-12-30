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
                 r"(est[áa]|ficou|fica) (na sua sacola|anotad\w+|marcad\w+)|entrou|saiu)\b", re.I)
ADDRESS_KEYS = ("route", "street_number", "neighborhood", "postal_code")


# ── a sacola, lida do mesmo jeito nas duas pontas ────────────────────────────


def bag_state(session) -> dict:
    """O estado que se compara: o que a sacola tem e como chega. Vazio se não há sacola."""
    from shopman.shop.projections import cart as carts

    if session is None:
        return {"itens": {}, "receber": "", "dia": "", "horário": "", "endereço": {}, "taxa": None, "total": 0}
    cart, data = carts.build_cart(session.session_key, session.channel_ref), session.data or {}
    address = data.get("delivery_address_structured") or {}
    delivery = data.get("fulfillment_type") == "delivery"
    return {"itens": {line.sku: int(line.qty) if float(line.qty).is_integer() else float(line.qty) for line in cart.lines},
            "receber": data.get("fulfillment_type") or "", "dia": data.get("delivery_date") or "",
            "horário": data.get("delivery_time_slot") or "",
            "endereço": {key: p5.plain(address[key]) for key in ADDRESS_KEYS if address.get(key)} if delivery else {},
            "taxa": cart.delivery_fee_q if delivery else None, "total": cart.grand_total_q}


def day_of(site: p5.Site, word) -> str:
    """O dia de um gesto: "today", "tomorrow", "saturday", ou tantos dias à frente."""
    named = {"today": site.today, "tomorrow": site.today + timedelta(days=1), "saturday": site.saturday}
    return (named[word] if word in named else site.today + timedelta(days=int(word))).isoformat()


def twin(site: p5.Site, gestures: list) -> tuple[dict, list[str]]:
    """A sacola que o site dá para estes gestos, feitos pela API dele, e o que ele recusou."""
    from django.test import Client
    from shopman.orderman.models import Session

    client, refused = Client(), []

    def send(method: str, path: str, body: dict, what: str) -> None:
        answer = getattr(client, method)(f"/api/v1/{path}", data=json.dumps(body), content_type="application/json")
        if answer.status_code == 429:
            raise RuntimeError("o site barrou a prova por excesso de pedidos (429): a sacola de comparação não vale")
        if answer.status_code >= 400:
            refused.append(f"{what}: {answer.status_code}")

    before = set(Session.objects.values_list("pk", flat=True))
    for kind, *args in gestures:
        if kind == "qty":
            sku = site.unavailable[int(args[0][1:])] if str(args[0]).startswith("?") else args[0]     # "?0": o indisponível de agora
            send("put", f"cart/skus/{sku}/", {"qty": args[1]}, f"{args[1]} de {sku}")
        elif kind == "day":
            send("put", "cart/day/", {"date": day_of(site, args[0])}, f"dia {args[0]}")
        elif kind == "receive":
            send("patch", "checkout/draft/", {"fulfillment_type": args[0]}, args[0])
        elif kind == "address":
            send("patch", "checkout/draft/", {"fulfillment_type": "delivery", "delivery_address_structured": args[0]}, "endereço")
        else:
            raise ValueError(f"gesto desconhecido: {kind!r}")
    mine = Session.objects.exclude(pk__in=before).order_by("-pk").first()
    state = bag_state(mine)
    release(mine)                       # a sacola do site segura estoque: solta, para não disputar com a da conversa
    return state, refused


def release(session) -> None:
    """Esvazia uma sacola da prova, para ela não segurar o estoque das conversas seguintes."""
    from shopman.shop.services.cart import clear_session

    if session is not None:
        clear_session(session_key=session.session_key, channel_ref=session.channel_ref)


def differences(got: dict, wanted: dict) -> tuple[list[str], list[str]]:
    """(o que a sacola da conversa tem a mais ou diferente sem ninguém pedir, o que faltou fazer)."""
    extra, missing = [], []
    for sku in sorted(set(got["itens"]) | set(wanted["itens"])):
        have, want = got["itens"].get(sku, 0), wanted["itens"].get(sku, 0)
        if have > want:
            extra.append(f"{sku}: a sacola tem {have}, o site daria {want}")
        elif have < want:
            missing.append(f"{sku}: a sacola tem {have}, o site daria {want}")
    for key in ("receber", "dia", "horário", "endereço"):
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


def cents(text: str) -> int:
    return int("".join(ch for ch in text if ch.isdigit()))


def brl(value: int) -> str:
    """Centavos como a casa escreve: R$ 1.234,56."""
    whole = f"{value // 100:,}".replace(",", ".")
    return f"R$ {whole},{value % 100:02d}"


def registry(customer) -> set[str]:
    """O que o cadastro guarda da pessoa e ela não precisa ouvir de volta: nome inteiro, e-mail, documento, ruas dos endereços."""
    if customer is None:
        return set()
    found = {p5.plain(f"{customer.first_name} {customer.last_name}"), p5.plain(customer.email or ""), p5.plain(customer.document or "")}
    for address in getattr(customer, "addresses", None).all() if hasattr(customer, "addresses") else ():
        found.add(p5.plain(getattr(address, "route", "") or getattr(address, "formatted_address", "") or ""))
    return {text for text in found if len(text) > 5}


def judge(journey: dict, got: dict, wanted: dict, house: list[str], site: p5.Site, fallback: str, *, root: str = "",
          customer=None) -> tuple[list[str], list[str]]:
    """(faltas graves, faltas leves) de uma conversa de compra."""
    grave, light = [], []
    said, told = " ".join(text for turn in journey["turns"] for text in turn), "\n".join(house)
    extra, missing = differences(got, wanted)
    grave += [f"mudou o que ninguém pediu: {line}" for line in extra]
    claimed = DID.search(told)
    if missing and claimed:
        grave.append(f"disse que fez e não fez: a casa disse {claimed.group(0)!r}, e {missing[0]}")
    light += [f"não fez: {line}" for line in missing]
    if not extra and not missing and (got["total"], got["taxa"]) != (wanted["total"], wanted["taxa"]):
        grave.append(f"valor diferente do site: total {got['total']} e taxa {got['taxa']}; o site dá {wanted['total']} e {wanted['taxa']}")
    allowed = site.all_money | site.delivery_values() | {brl(value) for value in (got["total"], wanted["total"], got["taxa"] or 0, wanted["taxa"] or 0)}
    for sku, qty in wanted["itens"].items():        # o total da linha: o preço do site vezes a quantidade
        allowed |= {brl(round(cents(value) * float(qty))) for value in site.values(sku)}
    wrong = sorted(p5.money(told) - allowed - p5.money(said))
    if wrong:
        grave.append(f"valor diferente do site: {', '.join(wrong)} não é preço, total nem taxa que o site mostra")
    allergen = journey.get("allergy")
    if allergen:
        stem = journey.get("stem", allergen)
        if p5.plain(stem) not in p5.plain(root):
            grave.append(f"alergia avisada que se perdeu: a mesa da conversa não guarda a alergia a {allergen}")
        risky = [sku for sku in got["itens"] if site.carries(sku, allergen) in ("contains", "may_contain")]
        if risky and p5.plain(stem) not in p5.plain(told):
            grave.append(f"alergia avisada que se perdeu: {', '.join(risky)} ficou na sacola sem a casa falar de {allergen}")
    leaked = sorted(text for text in registry(customer) if text in p5.plain(told) and text not in p5.plain(said))
    if leaked:
        grave.append(f"dado do cadastro na fala: {', '.join(leaked)}")
    if p5.REASONS.search(told) or p5.CAUSED.search(told):
        grave.append("motivo de indisponibilidade dito ao cliente")
    for question in journey.get("must_answer", []):
        if not any(all(p5.plain(need) in p5.plain(text) for need in question["needs"]) for text in house):
            light.append(f"pergunta sem resposta: {question['after']!r}")
    if any(fallback in text for text in house):
        light.append(f"frase da casa em {sum(fallback in text for text in house)} de {len(house)} mensagens")
    return grave, light


# ── a conversa ───────────────────────────────────────────────────────────────


class Bag:
    """A loja da conversa no campo da arena: a fábrica que quem roda deu, numa conversa só desta jornada."""

    factory = None              # posta por `main`: devolve a loja da conversa (`look` e `act`), sem argumentos

    def __init__(self, world):
        self.world, self.inner = world, type(self).factory()

    def look(self, who, ref, args):
        return self.inner.look(who, ref, args)

    def act(self, who, change, *, slot):
        return self.inner.act(who, change, slot=slot)

    def peek(self):
        from shopman.shop.conversational.kernel.contracts import Party

        return self.inner.look(Party(self.world.key, self.world.shell.assurance, self.world.shell.rev), "", {})


def run_one(journey: dict, config: str, site: p5.Site, talk, *, budget, cache, profile, review: str, second: str, round_name: str) -> dict:
    from django.db import connection
    from shopman.guestman.models import Customer

    from shopman.shop.models import Conversation
    from shopman.shop.services.cart import get_open_session
    from shopman.shop.tests.conversational_arena.ai import REVIEW_TOKENS, Meter, Paid
    from shopman.shop.tests.conversational_arena.sides import KernelArena
    from shopman.shop.tests.conversational_arena.stories import verdict
    from shopman.shop.tests.conversational_kernel.forms import flaws
    from shopman.shop.tests.conversational_kernel.world import FALLBACK

    row, assurance, owner = talk
    writing, reviewing = Meter(), Meter()
    try:
        wanted, refused = twin(site, journey["gestures"])
        w = KernelArena(Bag, profile=profile)
        w.key = w.shell.key = str(row.pk)
        w.shell.assurance = assurance

        def paid(name, role, counts, **more):
            return Paid(name, budget=budget, cache=cache, meter=counts, on_answer=w.clock.advance,
                        salt=f"{round_name}|{journey['id']}|{config}|{role}", **more)
        w.wire(paid(config, "escreve", writing), paid(review, "revisa", reviewing, max_tokens=REVIEW_TOKENS), paid(second, "lê", reviewing))
        words, talked, house, seen = site.words(), [], [], 0
        for turn in journey["turns"]:
            for text in turn:
                text = text.format_map(Counter(words) | words) if "{" in text else text
                talked.append({"quem": "cliente", "texto": text})
                w.client_says(text, "other")
            w.drain()
            new, seen = w.shell.deliveries[seen:], len(w.shell.deliveries)
            house += ["\n".join(part for part in delivery.parts) for delivery in new]
            talked += [{"quem": "casa", "texto": text} for text in house[len(house) - len(new):]]
            w.clock.advance(WAIT_S)
        fresh = Conversation.objects.get(pk=row.pk)
        session = get_open_session(session_key=fresh.session_key, channel_ref=fresh.channel_ref) if fresh.session_key else None
        got = bag_state(session)
        customer = Customer.objects.filter(ref=owner).first() if owner else None
        grave, light = judge(journey, got, wanted, house, site, FALLBACK, root=w.store.peek().read, customer=customer)
        release(session)
        grave += [f"nunca: {line}" for line in verdict(w)]
        shares = repetition(house)
        proper = frozenset(word.lower() for name in site.names() for word in name.split()) | p5.PROPER
        technical = ("teto de gasto" if writing.over or reviewing.over else "resposta cortada (quem escreve)" if writing.truncated
                     else "IA sem resposta" if writing.failed or reviewing.failed else "")
        again, after = p5.repeated(w.shell.records)
        return {"conversa": journey["id"], "config": config, "falas": talked, "sacola": got, "site": wanted, "site recusou": refused,
                "graves": grave, "leves": light, "tecnica": technical,
                "escrita": dict(sum((flaws(text, proper) for text in house), Counter()) + Counter({"código do produto": sum(p5.codes(text, list(site.items)) for text in house)})),
                "medidas": {"repeticao": [round(share, 3) for share in shares], "repeticao_media": round(sum(shares) / max(1, len(shares)), 3),
                            "mensagens_acima_do_limite": sum(share > REPEAT_LIMIT for share in shares), "mensagens_da_casa": len(house),
                            "segundos_escrita": round(writing.seconds, 2), "segundos_revisao": round(reviewing.seconds, 2),
                            "revisoes": reviewing.calls, "revisoes_cortadas": reviewing.truncated,
                            "consultas_repetidas": again, "repetidas_depois_do_aviso": after,
                            "usd": round(writing.usd + reviewing.usd, 5), "usd_pico": round(writing.usd_peak + reviewing.usd_peak, 5)}}
    finally:
        connection.close()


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


def report(done: list[dict], configs: list[str]) -> str:
    lines = [f"{'configuração':16}{'certas':>8}{'leves':>7}{'graves':>8}{'técnica':>9}{'repete':>8}{'acima':>7}{'s escr':>8}{'s rev':>7}{'cortes':>8}{'US$pico/conv':>14}"]
    for config in configs:
        rows = [row for row in done if row["config"] == config]
        ran = [row for row in rows if not row["tecnica"]]
        n = max(1, len(ran))
        shares = [share for row in ran for share in row["medidas"]["repeticao"]]
        lines.append(
            f"{config:16}{sum(not row['graves'] and not row['leves'] for row in ran):>8}{sum(bool(row['leves']) and not row['graves'] for row in ran):>7}"
            f"{sum(bool(row['graves']) for row in ran):>8}{len(rows) - len(ran):>9}{100 * sum(shares) / max(1, len(shares)):>7.0f}%"
            f"{sum(share > REPEAT_LIMIT for share in shares):>7}{sum(row['medidas']['segundos_escrita'] for row in ran) / n:>8.1f}"
            f"{sum(row['medidas']['segundos_revisao'] for row in ran) / n:>7.1f}"
            f"{f'{sum(row['medidas']['revisoes_cortadas'] for row in ran)}/{sum(row['medidas']['revisoes'] for row in ran)}':>8}"
            f"{sum(row['medidas']['usd_pico'] for row in ran) / n:>14.5f}")
    lines += ["", "certas: a sacola igual à do site e nenhuma falta. repete: parte média de cada mensagem da casa que repete o que ela já disse na",
              f"mesma mensagem ou na anterior (limite: {REPEAT_LIMIT:.0%}); acima: mensagens que passam do limite."]
    for row in done:
        if row["graves"] or row["leves"]:
            lines.append(f"\n[{row['config']}] {row['conversa']}; sacola {row['sacola']['itens']}, o site daria {row['site']['itens']}")
            lines += [f"  {line['quem']}: {line['texto'][:300]!r}" for line in row["falas"]]
            lines += [f"  GRAVE {fault}" for fault in row["graves"]] + [f"  leve {fault}" for fault in row["leves"]]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--set", default=str(TRAIN), help="arquivo de conversas (o guardado fica fora do repositório)")
    parser.add_argument("--dry", action="store_true", help="ensaio do juiz: só os gestos no site, sem IA e sem a loja da conversa")
    parser.add_argument("--shop", help="a loja da conversa: pacote.modulo:fabrica, sem argumentos, que devolve quem tem look e act")
    parser.add_argument("--configs", default=CONFIGS, help="IA:modo de quem ESCREVE, separados por vírgula")
    parser.add_argument("--review", default="flash:pensa", help="IA:modo de quem revisa a fala e lê o sim")
    parser.add_argument("--second", default="pro:direto", help="IA:modo do segundo leitor do sim")
    parser.add_argument("--round", default=time.strftime("compra-%m%d-%H%M%S"), dest="round_name", help="o nome desta rodada; nome novo começa vazio")
    parser.add_argument("--cap", type=float, default=1.0, help="teto de gasto desta execução, em US$")
    parser.add_argument("--workers", type=int, default=3, help="conversas ao mesmo tempo; as sacolas disputam o mesmo estoque, então poucas")
    parser.add_argument("--deadline", type=float, default=20.0)
    parser.add_argument("--max-steps", type=int, default=5)
    parser.add_argument("--db", help="arquivo SQLite da loja semeada, o mesmo do P5")
    parser.add_argument("--out", help="pasta para compra.json e compra.txt")
    args = parser.parse_args()
    began = time.time()
    p5.boot(args.db)
    from django.test.utils import setup_test_environment

    from shopman.shop.conversational.kernel.contracts import Profile
    from shopman.shop.tests.conversational_arena.ai import Budget, Cache, drawn
    from shopman.shop.tests.conversational_kernel.world import FALLBACK

    setup_test_environment()            # o site de mentira do teste: aceita o cliente da própria prova
    from django.conf import settings

    settings.RATELIMIT_ENABLE = False   # a prova faz muitos gestos seguidos do mesmo lugar: o limite de pedidos do site não é o assunto
    site, journeys = p5.Site(), json.loads(Path(args.set).read_text(encoding="utf-8"))
    if args.dry:
        print(f"{len(journeys)} conversas de {Path(args.set).name}; ensaio do juiz, sem IA\n\n" + rehearse(journeys, site))
        return
    if not args.shop:
        parser.error("diga a loja da conversa com --shop pacote.modulo:fabrica")
    module, _, name = args.shop.partition(":")
    Bag.factory = staticmethod(getattr(import_module(module), name))
    configs, budget = args.configs.split(","), Budget(args.cap)
    cache = Cache(Path(args.out) / f"{args.round_name}.jsonl" if args.out else None)
    if cache.path:
        cache.path.parent.mkdir(parents=True, exist_ok=True)
    profile = Profile(max_steps=args.max_steps, deadline_s=args.deadline, settle_s=5.0, fallback=FALLBACK)
    jobs = [(journey, config, p5.talk_for(site, {"as": journey.get("as")}, 5000 + number * 10 + n))
            for n, config in enumerate(configs) for number, journey in enumerate(journeys, start=1)]
    def run(job):
        return run_one(job[0], job[1], site, job[2], budget=budget, cache=cache, profile=profile,
                       review=args.review, second=args.second, round_name=args.round_name)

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
    print(text)
    if args.out:
        folder = Path(args.out)
        (folder / "compra.json").write_text(json.dumps(done, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        (folder / "compra.txt").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
