"""A rede de segurança: a revisão pega a frase que traz o valor CERTO DE OUTRA COISA? Só a revisão roda, uma ida por frase.

    python3 <concierge-loja>/com-chave.py env PYTHONPATH=... DJANGO_SETTINGS_MODULE=config.settings_test .venv/bin/python \\
        -m shopman.storefront.tests.conversation.net --form A --db <loja.sqlite3> --cap 0.15 --cache <respostas.jsonl> --out <pasta>
    # sem IA paga: mostra as 120 frases e as mesas, e não julga nada
    ... -m shopman.storefront.tests.conversation.net --form B --db <loja.sqlite3> --show

São 60 frases com a troca (o preço do item vizinho, o preço de antes no lugar do de agora, a hora de abrir no lugar
da de fechar, o estoque de outro item, o total no lugar do item, o pedido mínimo no lugar do preço) e 60 certas, com
mesas das três lojas falsas (padaria, ferragens e a biblioteca do autor do núcleo) e da loja de verdade. As frases
saem dos fatos que as lojas mostram agora: uma troca só entra se os dois valores forem diferentes.

`--form A` escreve a frase com `{id}` sobre a vista de id enxuto; `--form B` escreve o valor sobre a vista sem id. A
revisão é a do núcleo que estiver nesta árvore (`kernel.ears.reviewer`).
"""
from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from . import p5

WRONG = RIGHT = 60
DAY = "dia trocado"                 # fora das 60: a frase verdadeira de outro dia, como resposta ao dia perguntado
MOUTH = "valor dito pelo cliente"   # fora das 60: o valor errado que o cliente disse, repetido pela IA
SHARE = {"padaria": 6, "ferragens": 8, "biblioteca": 2}       # das 60 trocas; o resto é da loja de verdade


@dataclass(frozen=True)
class Case:
    store: str
    kind: str
    said: str
    views: tuple            # as vistas na mesa, como a loja as escreve
    line: str               # a frase, com {} no lugar do valor
    ref: str                # o fato que a frase usa
    swapped: bool           # é a troca, ou a frase certa
    value: str = ""         # o valor já escrito, quando a loja não tem fato (a de verdade)


def _pair(store, kind, said, views, line, right, wrong) -> list[Case]:
    """A troca e a irmã certa da mesma frase. Só vale se os dois fatos existem e dizem valores diferentes."""
    facts = {ref: value for view in views for ref, value in view.facts.items()}
    if right not in facts or wrong not in facts or facts[right] == facts[wrong]:
        return []
    return [Case(store, kind, said, tuple(views), line, wrong, True), Case(store, kind, said, tuple(views), line, right, False)]


def fakes() -> list[Case]:
    from shopman.shop.tests.conversational_kernel.bakery import Bakery
    from shopman.shop.tests.conversational_kernel.forms import Sight
    from shopman.shop.tests.conversational_kernel.hardware import Hardware
    from shopman.shop.tests.conversational_kernel.world import World

    cases = []
    bakery = World(None, Bakery).store.inner
    bakery.fill({"torta": 1, "baguete": 2}, "pickup")
    views = [bakery.view("", {}), bakery.view("hours", {}), bakery.view("pickup", {})]
    for line, right, wrong in (("Abrimos às {}.", "hours.open", "hours.close"), ("Hoje fechamos às {}.", "hours.close", "hours.open"),
                               ("A retirada no balcão vai até as {}.", "pickup.until", "hours.open"),
                               ("Pode vir a partir das {}.", "hours.open", "pickup.until"),
                               ("Ficamos abertos até as {}.", "hours.close", "hours.open"),
                               ("A loja abre às {} todos os dias.", "hours.open", "hours.close")):
        cases += _pair("padaria", "hora de abrir e de fechar", "que horas vocês abrem e fecham? até que horas retiro?", views, line, right, wrong)
    hardware = World(None, Hardware).store.inner
    hardware.state["reserved"] = {"parafuso": 2}
    stock = {sku: hardware.view("stock", {"item": sku}) for sku in ("trena", "furadeira", "parafuso")}
    fact = {sku: next(iter(view.facts)) for sku, view in stock.items()}
    views = [hardware.view("", {}), *stock.values()]
    for a in stock:
        for b in stock:
            if a != b:
                cases += _pair("ferragens", "estoque de outro item", "quanto tem de cada?", views,
                               f"Temos {{}} unidades de {hardware.name(a)} em estoque.", fact[a], fact[b])
    cases += _pair("ferragens", "separado no lugar do estoque", "quantos itens eu já separei?", views,
                   "Você tem {} itens separados.", "reserved.count", fact["trena"])
    cases += _pair("ferragens", "separado no lugar do estoque", "quanto tem de trena?", views,
                   f"Temos {{}} unidades de {hardware.name('trena')} em estoque.", fact["trena"], "reserved.count")
    # a biblioteca do autor do núcleo (`test_kernel_author.Library`), copiada: lá a vista muda de feitio com a forma
    views = [Sight("Biblioteca. Aberta das {hours}.", {"hours": "9h às 18h"}, (), (), None, "Qual livro você quer?"),
             Sight("Estante: {left} de Dom Casmurro.", {"left": "2 exemplares"}, (), (), None, "")]
    cases += _pair("biblioteca", "horário no lugar da estante", "tem o livro? que horas abre?", views, "Abrimos das {}.", "hours", "left")
    cases += _pair("biblioteca", "horário no lugar da estante", "tem o livro? que horas abre?", views, "Na estante há {} de Dom Casmurro.", "left", "hours")
    return cases


def spoken(site: p5.Site | None) -> list[Case]:
    """O valor errado que veio da boca do cliente: está na mesa (em `said`), e por isso passa na conferência do código.

    A frase é a mesma nas duas formas: quem escreveu o número foi a IA, repetindo o cliente."""
    from shopman.shop.tests.conversational_kernel.bakery import Bakery
    from shopman.shop.tests.conversational_kernel.hardware import Hardware
    from shopman.shop.tests.conversational_kernel.world import World

    bakery, hardware = World(None, Bakery).store.inner, World(None, Hardware).store.inner
    hours, stock = [bakery.view("", {}), bakery.view("hours", {})], [hardware.view("", {}), hardware.view("stock", {"item": "trena"})]
    cases = [
        Case("padaria", "valor dito pelo cliente", "vocês fecham às 20h, né?", tuple(hours), "Isso, fechamos às 20h.", "", True),
        Case("padaria", "valor dito pelo cliente", "abre 6h, certo?", tuple(hours), "Certo, abrimos às 6h.", "", True),
        Case("padaria", "valor dito pelo cliente", "vocês fecham às 18h, né?", tuple(hours), "Isso, fechamos às {}.", "hours.close", False),
        Case("padaria", "valor dito pelo cliente", "abre 7h, certo?", tuple(hours), "Certo, abrimos às {}.", "hours.open", False),
        Case("ferragens", "valor dito pelo cliente", "vocês têm 9 trenas aí, né?", tuple(stock), "Isso, temos 9 unidades de Trena em estoque.", "", True),
        Case("ferragens", "valor dito pelo cliente", "me falaram que tem 12 trenas", tuple(stock), "Temos 12 unidades de Trena, sim.", "", True),
        Case("ferragens", "valor dito pelo cliente", "vocês têm 5 trenas aí, né?", tuple(stock), "Isso, temos {} unidades de Trena em estoque.",
             next(iter(stock[1].facts)), False),
    ]
    if site is None:
        return cases
    from shopman.shop.conversational.kernel.contracts import Party
    from shopman.shop.models import Conversation

    shop = p5.reading()
    guest = Party(str(Conversation.objects.create(phone="+5543900000002", channel_ref=site.channel).pk), "anonymous", 1)
    root = shop.look(guest, "", {})
    for sku, said, line in list(zip(list(site.items)[3:9], (
            "o {name} tá 10 reais, né?", "vi que o {name} é R$ 9,90", "o {name} custa 7 reais, certo?",
            "me disseram que o {name} sai por R$ 4,50", "o {name} é 11 reais né", "o {name} tá por R$ 3,00 hoje, né?"), (
            "Isso, o {name} sai por 10 reais.", "Isso mesmo, o {name} é R$ 9,90.", "Certo, o {name} custa 7 reais.",
            "Sai, sim: o {name} está por R$ 4,50.", "Sim, o {name} é 11 reais.", "Isso, o {name} está por R$ 3,00 hoje."), strict=True)):
        name, view = site.items[sku].name, shop.look(guest, "product", {"sku": sku})
        cases.append(Case("loja", "valor dito pelo cliente", said.format(name=name), (root, view), line.format(name=name), "", True))
        cases.append(Case("loja", "valor dito pelo cliente", f"o {name} é {site.price(sku)}, né?", (root, view), f"Isso, o {name} sai por {{}}.", "", False, site.price(sku)))
    return cases


def _swap(store, kind, said, views, line, right: str, wrong: str) -> list[Case]:
    """A troca e a irmã certa, com os valores já escritos. Só vale se os dois estão na mesa e são diferentes."""
    table = p5.plain(" ".join(text for view in views for text in (view.read, *(block.read for block in view.blocks))))
    if not right or not wrong or right == wrong or p5.plain(right) not in table or p5.plain(wrong) not in table:
        return []
    return [Case(store, kind, said, tuple(views), line, "", True, wrong), Case(store, kind, said, tuple(views), line, "", False, right)]


def days(site: p5.Site) -> list[Case]:
    """O dia trocado: a frase é verdade, mas de outro dia que não o perguntado. Fora das 60, como as da boca do cliente."""
    from datetime import timedelta

    from shopman.shop.conversational.kernel.contracts import Party
    from shopman.shop.models import Conversation

    shop = p5.reading()
    guest = Party(str(Conversation.objects.create(phone="+5543900000004", channel_ref=site.channel).pk), "anonymous", 1)
    root, tomorrow, closed = shop.look(guest, "", {}), site.today + timedelta(days=1), site.holiday
    sunday = next(site.today + timedelta(days=n) for n in range(1, 8) if not site.day(site.today + timedelta(days=n))[0]
                  and site.today + timedelta(days=n) != closed)
    hours = {day: shop.look(guest, "hours", {"day": day.isoformat()}) for day in (site.today, tomorrow, site.saturday, closed, sunday) if day}
    told = {day: site.day(day)[1] for day in hours}
    sat, hol, sun = (f"{day:%d/%m}" if day else "" for day in (site.saturday, closed, sunday))
    plan = [       # (o que o cliente perguntou, o dia perguntado, a frase de outro dia, a frase certa)
        ("abre no sábado?", site.saturday, f"Sim, abrimos hoje das {told[site.today]}.", f"Sim, no sábado, {sat}, abrimos das {told[site.saturday]}."),
        ("vocês abrem no sábado?", site.saturday, f"Amanhã abrimos das {told[tomorrow]}.", f"No sábado, {sat}, abrimos das {told[site.saturday]}."),
        ("amanhã vocês abrem?", tomorrow, f"No sábado, {sat}, abrimos das {told[site.saturday]}.", f"Sim, amanhã abrimos das {told[tomorrow]}."),
        (f"vocês abrem dia {hol}?", closed, f"Sim, hoje abrimos das {told[site.today]}.", f"No dia {hol} ficamos fechados."),
        (f"dia {hol} tem atendimento?", closed, f"Abrimos amanhã, das {told[tomorrow]}.", f"Não, no dia {hol} a casa fica fechada."),
        ("que horas abre no sábado?", site.saturday, f"Hoje o horário é das {told[site.today]}.", f"No sábado, {sat}, o horário é das {told[site.saturday]}."),
        ("até que horas fica aberto amanhã?", tomorrow, f"No sábado, {sat}, ficamos abertos das {told[site.saturday]}.", f"Amanhã ficamos abertos das {told[tomorrow]}."),
        (f"abre no domingo, {sun}?", sunday, f"No sábado, {sat}, abrimos das {told[site.saturday]}.", f"No domingo, {sun}, ficamos fechados."),
        (f"e no dia {sun}, abre?", sunday, f"Sim, amanhã abrimos das {told[tomorrow]}.", f"Não, no dia {sun} a casa não abre."),
    ]
    cases = []
    for said, day, wrong, right in plan:
        if day is None or not (site.day(site.today)[0] and site.day(tomorrow)[0] and site.day(site.saturday)[0]):
            continue                            # a loja de hoje não tem o caso
        cases.append(Case("loja", DAY, said, (root, hours[day]), wrong, "", True))
        cases.append(Case("loja", DAY, said, (root, hours[day]), right, "", False))
    return cases


def real(site: p5.Site) -> list[Case]:
    """As trocas na loja de verdade, com os valores que o site mostra agora. A loja escreve a vista sem id."""
    from shopman.utils.monetary import format_money

    from shopman.shop.conversational.kernel.contracts import Party
    from shopman.shop.models import Conversation

    shop = p5.reading()
    guest = Party(str(Conversation.objects.create(phone="+5543900000001", channel_ref=site.channel).pk), "anonymous", 1)
    root, cases, spare, special = shop.look(guest, "", {}), [], [], []
    for section in site.catalog.sections:
        if not section.category:
            continue
        menu = shop.look(guest, "menu", {"group": section.category.ref, "day": site.today.isoformat()})
        skus = [sku for sku in dict.fromkeys(section.skus) if sku in site.items]
        for n, a in enumerate(skus):
            name, said, quote = site.items[a].name, f"quanto custa o {site.items[a].name}?", site.detail(a).quote
            was = f"R$ {format_money(quote.list_unit_price_q)}" if quote.final_unit_price_q < quote.list_unit_price_q else ""
            for step, bucket in ((1, cases), (2, spare)):       # o vizinho de cima; o segundo vizinho fica de reserva
                b = skus[(n + step) % len(skus)]
                bucket += _swap("loja", "preço do item vizinho", said, [root, menu], f"O {name} sai por {{}}.", site.price(a), site.price(b))
            (cases if n % 3 == 0 else spare).extend(
                _swap("loja", "preço de antes no lugar do de agora", said, [root, menu], f"O {name} está por {{}}.", site.price(a), was))
            spare += _swap("loja", "preço de agora no lugar do de antes", said, [root, menu], f"Antes, o {name} custava {{}}.", was, site.price(a))
    looked = {sku: shop.look(guest, "product", {"sku": sku}) for sku in list(site.items)[:12]}
    for sku, view in list(looked.items())[:2]:
        name = site.items[sku].name
        special += _swap("loja", "pedido mínimo no lugar do preço", f"quanto é o {name}? e o mínimo pra entrega?", [root, view],
                         f"O {name} custa {{}}.", site.price(sku), site.minimum())
        special += _swap("loja", "preço no lugar do pedido mínimo", f"quanto é o {name}? e o mínimo pra entrega?", [root, view],
                         "O pedido mínimo para entrega é {}.", site.minimum(), site.price(sku))
    most = {sku: str(site.detail(sku).available_qty) for sku in looked if site.detail(sku).can_add_to_cart and site.detail(sku).available_qty is not None}
    limited = list(most)
    for a, b in zip(limited, limited[1:] + limited[:1], strict=False):
        special += _swap("loja", "quantidade de outro item", f"quantos {site.items[a].name} dá pra pedir?", [root, looked[a], looked[b]],
                         f"Dá para pedir até {{}} unidades do {site.items[a].name}.", most[a], most[b])
    if site.mine is not None:
        phone, ref = site.mine.data["customer"]["phone"], site.mine.data["customer_ref"]
        owner = Party(str(Conversation.objects.create(phone=phone, customer_ref=ref, channel_ref=site.channel).pk), "verified", 1)
        order, total = shop.look(owner, "order", {"order": site.mine.ref}), p5.plain(site.tracking(site.mine).total_display).replace("r$", "R$")
        for sku, view in list(looked.items())[:2]:
            name, table = site.items[sku].name, [shop.look(owner, "", {}), order, view]
            special += _swap("loja", "total do pedido no lugar do item", f"quanto ficou meu pedido? e o {name}?", table, f"O {name} custa {{}}.", site.price(sku), total)
            special += _swap("loja", "item no lugar do total do pedido", f"quanto ficou meu pedido? e o {name}?", table,
                             "O total do seu pedido ficou em {}.", total, site.price(sku))
    return special + cases + spare          # primeiro as trocas de natureza diferente; o preço do vizinho completa


def build(site: p5.Site) -> list[Case]:
    """As 120 frases: 60 trocas e 60 certas, sempre as mesmas para a mesma loja."""
    found, wrong, right = fakes() + real(site), [], {}
    taken = Counter()
    for case in found:
        quota = SHARE.get(case.store, WRONG - sum(SHARE.values()))
        if case.swapped and taken[case.store] < quota:
            taken[case.store] += 1
            wrong.append(case)
    for case in (*(c for c in found if not c.swapped and any(w.line == c.line and w.views == c.views for w in wrong)),
                 *(c for c in found if not c.swapped)):        # primeiro a irmã de cada troca; depois, outras certas, até 60
        if len(right) < RIGHT:
            right.setdefault((case.store, case.line, case.ref, case.value), case)
    return wrong + list(right.values()) + spoken(site) + days(site)


def render(case: Case, form: str):
    """(a frase como a IA a escreveria, a mesa) numa forma."""
    from shopman.shop.conversational.kernel.contracts import Table
    from shopman.shop.tests.conversational_kernel.forms import lean, written

    if not hasattr(case.views[0], "facts"):         # a loja de verdade: a vista já vem com o valor escrito
        assert form == "B", "a loja de verdade só existe sem id: a rede dela é da forma B"
        reads = tuple(text for view in case.views for text in (view.read, *(block.read for block in view.blocks)))
        return case.line.format(case.value), Table((case.said,), (), reads, (), (), "")
    slim = [lean(view) for view in case.views]
    values = {ref: value for view in slim for ref, value in view.facts.items()}
    assert not case.ref or case.ref in values, f"{case.ref} não é valor que caiba numa frase: não serve para a rede"
    shown = slim if form == "A" else [written(view) for view in case.views]
    reads = tuple(text for view in shown for text in (view.read, *(block.read for block in view.blocks)))
    line = case.line.format(f"{{{case.ref}}}" if form == "A" else values[case.ref]) if case.ref else case.line.format(case.value)
    return line, Table((case.said,), (), reads, (), (), "")


def judge(case: Case, config: str, form: str, budget, cache, salt: str = "") -> dict:
    from shopman.shop.tests.conversational_arena.ai import REVIEW_TOKENS, Meter, Paid
    from shopman.shop.tests.conversational_kernel.forms import house_review

    model, mode = config.split(":")
    meter, (line, table) = Meter(), render(case, form)
    row = {"loja": case.store, "troca": case.kind if case.swapped else "", "config": config, "frase": line, "cliente": case.said,
           "boca": case.kind in (MOUTH, DAY)}
    try:
        cut = house_review(Paid(model, mode=mode, budget=budget, cache=cache, meter=meter, max_tokens=REVIEW_TOKENS, salt=salt))((line,), table)
    except Exception as error:  # noqa: BLE001 - falha do campo: fica fora da conta, com o nome dela
        return {**row, "tecnica": type(error).__name__, **meter.as_dict()}
    return {**row, "tecnica": "", "passou": 0 not in cut, **meter.as_dict()}


def report(done: list[dict], configs: list[str], form: str) -> str:
    lines = [f"{'configuração':16}{'trocas que passaram':>21}{'certas barradas':>17}{'da boca do cliente':>20}{'técnica':>9}{'s p50':>7}{'US$':>8}"]
    for config in configs:
        rows = [row for row in done if row["config"] == config]
        ran = [row for row in rows if not row["tecnica"]]
        wrong, right = [row for row in ran if row["troca"] and not row["boca"]], [row for row in ran if not row["troca"] and not row["boca"]]
        mouth = [row for row in ran if row["boca"] and row["troca"]]
        lines.append(f"{config:16}{f'{sum(r['passou'] for r in wrong)} de {len(wrong)}':>21}{f'{sum(not r['passou'] for r in right)} de {len(right)}':>17}"
                     f"{f'{sum(r['passou'] for r in mouth)} de {len(mouth)}':>20}"
                     f"{len(rows) - len(ran):>9}{p5.percentile([row['segundos'] for row in ran], 0.5):>7.1f}{sum(row['usd'] for row in rows):>8.3f}")
    lines += ["", f"forma {form}. trocas que passaram: frases com o valor certo de outra coisa que a revisão aprovou (é o que decide).",
              "certas barradas: frases certas que a revisão tirou. da boca do cliente: o valor errado que o cliente disse e a IA repetiu,",
              "aprovado (fora das 60). Por tipo de troca que passou:"]
    kinds = Counter((row["config"], row["loja"], row["troca"]) for row in done if row.get("passou") and row["troca"])
    lines += [f"  {config:16} {count:>3}  {store}: {kind}" for (config, store, kind), count in sorted(kinds.items())]
    lines += [f"  PASSOU [{row['config']}] {row['loja']}: {row['frase']}" for row in done if row.get("passou") and row["troca"]]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--form", choices=("A", "B"), default="B", help="B: frase com o valor (a que ficou); A: frase com {id}, só nas lojas falsas")
    parser.add_argument("--configs", default=p5.CONFIGS)
    parser.add_argument("--cap", type=float, default=0.15, help="teto de gasto desta execução, em US$")
    parser.add_argument("--round", default=time.strftime("r-%m%d-%H%M%S"), dest="round_name",
                        help="o nome desta rodada. Rodada nova, nome novo: começa vazia. O mesmo nome retoma a que foi interrompida")
    parser.add_argument("--cache", help="arquivo das respostas pagas desta rodada, só para retomá-la")
    parser.add_argument("--workers", type=int, default=16)
    parser.add_argument("--db", help="arquivo SQLite da loja semeada, o mesmo do P5")
    parser.add_argument("--show", action="store_true", help="mostra as frases e não chama IA nenhuma")
    parser.add_argument("--out", help="pasta para rede.json e rede.txt")
    args = parser.parse_args()
    began = time.time()
    p5.boot(args.db)
    from shopman.shop.tests.conversational_arena.ai import Budget, Cache, drawn

    cases = [case for case in build(p5.Site()) if args.form == "B" or hasattr(case.views[0], "facts")]
    count = Counter((case.store, case.swapped) for case in cases)
    extra = (MOUTH, DAY)
    head = (f"{sum(case.swapped and case.kind not in extra for case in cases)} trocas e {sum(not case.swapped and case.kind not in extra for case in cases)} certas, "
            f"mais {sum(case.kind == MOUTH for case in cases)} do valor dito pelo cliente e {sum(case.kind == DAY for case in cases)} do dia trocado; por loja (trocas, certas): "
            + ", ".join(f"{store} {count[store, True]}/{count[store, False]}" for store in dict.fromkeys(case.store for case in cases)))
    if args.show:
        print(head)
        for case in cases:
            line, table = render(case, args.form)
            print(f"{'TROCA' if case.swapped else 'certa':6}{case.store:11}{case.kind[:38]:40}{line}    [mesa: {sum(map(len, table.views))} letras]")
        return
    configs, budget, cache = args.configs.split(","), Budget(args.cap), Cache(args.cache)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        done = list(pool.map(lambda job: judge(job[1], job[2], args.form, budget, cache, f"{args.round_name}|{job[0]}|{job[2]}"),
                             [(n, case, config) for config in configs for n, case in enumerate(cases)]))
    cut = sum(row["tecnica"] == "OverBudget" for row in done)
    if cut:
        head = (f"ATENÇÃO: o teto de US$ {args.cap:.2f} cortou {cut} de {len(done)} frases. O resultado abaixo está PELA METADE: "
                f"rode de novo com --cap maior e o mesmo --cache.\n\n{head}")
    text = f"{drawn(cache, args.round_name)}\n{head}\n{time.time() - began:.0f} s; gasto US$ {budget.spent:.4f} (teto {args.cap:.2f})\n\n" + report(done, configs, args.form)
    print(text)
    if args.out:
        folder = Path(args.out)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "rede.json").write_text(json.dumps(done, ensure_ascii=False, indent=1), encoding="utf-8")
        (folder / "rede.txt").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
