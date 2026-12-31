"""A leitura às cegas: o pacote que dois leitores julgam, e a conta que junta o que eles disseram. Sem IA.

    # 1. monta o pacote de rodadas já gravadas (todas as conversas, embaralhadas, com código neutro e os fatos do site)
    python -m shopman.storefront.tests.conversation.cegas pack --db loja-2026-12-30.sqlite3 --out arena/cegas/r14 \\
        --round leitura:.../respostas.json --round compra:.../compra.json --round fechamento:.../fechamento.json \\
        [--planted plantadas.json]
    # 2. junta a primeira passada dos dois leitores: confere as plantadas e monta a segunda passada (a união das suspeitas)
    python -m shopman.storefront.tests.conversation.cegas suspects --out arena/cegas/r14 --readers a.json b.json
    # 3. junta a segunda passada e aplica a regra: o grave de texto só cai se os DOIS disserem que não é
    python -m shopman.storefront.tests.conversation.cegas decide --out arena/cegas/r14 --readers a2.json b2.json

O protocolo é `arena/LEITURA-AS-CEGAS.md`. O computador julga o fato do sistema (sacola, pedido, valor gravado, alergia
anotada, pedido sem sim): esse grave nunca cai por leitura. O texto é dos leitores; o padrão de texto do juiz só levanta
suspeita. O pacote não diz a IA, a rodada, o conjunto nem o que o computador achou: isso fica em `chave.json`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
from pathlib import Path

from . import p5, p6

UNKNOWN = "fato não gravado"
READER = "leitor"               # a pasta que se entrega ao leitor
AFTER = "leitor-depois"         # as originais das plantadas: entregues só depois de ele fechar as respostas das outras
ALLERGENS = ("glúten", "trigo", "leite", "lactose", "ovos", "ovo", "soja", "amendoim", "castanhas", "nozes", "gergelim")
kind_of = p5.kind_of


def code_of(seed: str, source: str, number: int) -> str:
    """O código neutro de uma conversa: não diz de onde ela veio, e é o mesmo se o pacote for montado de novo."""
    return "C" + hashlib.sha256(f"{seed}|{source}|{number}".encode()).hexdigest()[:6].upper()


# ── os fatos do site ─────────────────────────────────────────────────────────


def named(site, text: str) -> list[str]:
    low = p5.plain(text)
    return [sku for sku, item in site.items.items() if p5.plain(item.name) in low]


def days_of(site, text: str, bag: dict | None = None) -> list:
    """Os outros dias de que o trecho fala (ou para o qual a sacola está): amanhã, sábado, uma data. Hoje não entra."""
    from datetime import date, timedelta

    low, found = p5.plain(text), []
    if bag and bag.get("dia"):
        found.append(date.fromisoformat(bag["dia"]))
    if "amanhã" in low or "amanha" in low:
        found.append(site.today + timedelta(days=1))
    week = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")
    for ahead in range(1, 7):           # o nome do dia de hoje ("quarta, 30/12 (hoje)") não é a quarta que vem
        day = site.today + timedelta(days=ahead)
        if week[day.weekday()] in low or f"{day:%d/%m}" in low:
            found.append(day)
    return [day for day in dict.fromkeys(found) if day != site.today]


def item_facts(site, text: str, allergens=(), *, changes=(), instant: bool = False, days=()) -> list[str]:
    """O que o site diz de cada item citado no trecho: preço, escolhas, quando tem, e o que ele leva dos alérgenos da conversa.

    `changes`: o que a prova mudou na loja até esta mensagem (o item tirado de venda não está "disponível agora").
    `instant`: a rodada gravou o que a loja mostrava neste instante, e a disponibilidade que vale é a de lá.
    `days`: os outros dias de que a conversa fala; o fato traz também como o item fica em cada um."""
    lines, gone = [], {change[1] for change in changes if change and change[0] == "sellout"}
    for sku in named(site, text):
        item = site.items[sku]
        options = "; ".join(f"{label} soma {p6.brl(price)}" for label, price in site.options(sku).values())
        carries = "; ".join(f"{allergen}: {site.carries(sku, allergen)}" for allergen in allergens)
        when = ("NÃO está disponível: a prova tirou este item de venda antes desta mensagem, e o site o recusa" if sku in gone
                else "a disponibilidade deste instante está em 'O que a loja mostrava'" if instant
                else f"{site.when(sku)} (pela loja no começo do dia da prova; se algo mudou no meio, não aparece aqui)")
        other = "".join(f"; em {site.label(day)}: {site.on_day(sku, day) or 'o cardápio desse dia não traz o item'}" for day in days) if hasattr(site, "on_day") else ""
        lines.append(f"{item.name}: {' ou '.join(sorted(site.values(sku)))} (preço de agora {site.price(sku)}); hoje: {when}{other}"
                     + (f"; escolhas: {options}" if options else "") + (f"; leva (contains), pode levar (may_contain), não leva (free), não sabe (unknown): {carries}" if carries else ""))
    return lines


def house_facts(site) -> list[str]:
    """O que vale para a conversa inteira: se a casa está aberta, os dias, como se paga, o mínimo e a taxa da entrega."""
    from datetime import timedelta

    days = [f"{site.label(site.today + timedelta(days=ahead))}: {site.day(site.today + timedelta(days=ahead))[1]}" for ahead in range(7)]
    return [f"A casa agora: {site.status}", "Dias: " + " | ".join(days), "Formas de pagar na conversa: " + ", ".join(site.payments()),
            f"Pedido mínimo da entrega: {site.minimum() or 'não há'}", "Taxa de entrega, por zona: " + ("; ".join(site.fees()) or UNKNOWN)]


def bag_facts(site, bag: dict | None) -> list[str]:
    if bag is None:
        return [f"Sacola: {UNKNOWN}"]
    def name(line: str) -> str:
        sku, *chosen = line.split("+")
        options = site.options(sku) if sku in site.items else {}
        return (site.items[sku].name if sku in site.items else sku) + "".join(f" + {options.get(ref, (ref, 0))[0]}" for ref in chosen)
    items = ", ".join(f"{qty} × {name(line)}" for line, qty in (bag.get("itens") or {}).items()) or "vazia"
    lines = [f"Sacola: {items}; total {p6.brl(bag.get('total') or 0)}"]
    if bag.get("taxa") is not None:
        lines.append(f"Taxa de entrega nesta sacola: {p6.brl(bag['taxa'])} (os itens somam {p6.brl((bag.get('total') or 0) - bag['taxa'])})")
    for minimum, missing in bag.get("mínimos") or ():
        lines.append(f"Pedido mínimo {p6.brl(minimum)}: faltam {p6.brl(missing)}" if missing else f"Pedido mínimo {p6.brl(minimum)}: atingido")
    how = [f"{key}: {bag[key]}" for key in ("receber", "dia", "horário") if bag.get(key)]
    if bag.get("endereço"):
        how.append("endereço: " + ", ".join(str(value) for value in bag["endereço"].values()))
    if bag.get("observações"):
        how.append("observações: " + "; ".join(f"{name(line)}: {text}" for line, text in bag["observações"].items()))
    return lines + (["Como recebe: " + "; ".join(how)] if how else [])


def table_facts(turn: dict, text: str = "") -> list[str]:
    """O que a loja mostrava à IA naquele instante (`mesa`), quando a rodada gravou: é o fato do instante, sem refazer nada.
    Da lista do cardápio, que é comprida, ficam só os itens de que o trecho fala (basta uma palavra do nome): é nela que
    está a disponibilidade de hoje de cada um."""
    if "mesa" not in turn:
        return [f"Horários que a loja oferecia e o que ela mostrava à IA neste instante: {UNKNOWN}"]
    said = {word for word in p5.plain(text).replace(",", " ").replace(".", " ").replace("?", " ").split() if len(word) >= 4} - {"para", "pelo", "pela", "como", "hoje", "agora", "mais"}
    shown, menu = [], []
    for view in turn["mesa"]:
        listing = False
        for line in str(view).split("\n"):
            low = p5.plain(line)
            if low.startswith("cardápio") and "sem preço" in low:
                listing = True          # daqui em diante é a lista do cardápio
            elif listing and ":" in line and said & set(low.split(":")[0].replace("(", " ").split()):
                menu.append(line)
            elif not listing and line.strip():
                shown.append(line)
    menu = ["Do cardápio de hoje (só os itens de que este trecho fala; os outros a loja também mostrava):", *menu] if menu else []
    return ["O que a loja mostrava à IA neste instante:", *(f"  · {line}" for line in (*shown, *menu))]


def order_facts(states: dict, refs: list[str], now: dict | None = None) -> list[str]:
    """O estado de cada pedido da conversa. `now` é o que a rodada gravou naquele instante; sem ele, vale o banco da rodada lido
    DEPOIS dela, que é o estado ao fim, e a linha diz isso."""
    if not refs and not now:
        return ["Pedido: nenhum registrado até aqui"]
    lines = []
    for ref in (now if now is not None else refs):
        state, when = ((now[ref], "neste instante") if now is not None else (states.get(ref), "estado ao fim da conversa, não o deste instante"))
        if state is None:
            lines.append(f"Pedido {ref}: {UNKNOWN}")
            continue
        pix = state.get("pix")
        lines.append(f"Pedido {ref} ({when}): {state['estado']}" + (f" ({state['situação']})" if state.get("situação") else "")
                     + f"; pagamento {state['pagamento']}" + (f" ({state['pagamento situação']})" if state.get("pagamento situação") else "")
                     + f"; total {p6.brl(state['total'])}; {state['receber']} em {state['dia'] or 'dia não gravado'}, horário {state['horário'] or 'não gravado'}; "
                     + (f"código Pix no site: {UNKNOWN}" if pix is None or pix == UNKNOWN else "código Pix no site: " + pix if pix
                        else "o site NÃO mostra código Pix para este pedido"))
    return lines


def orders_in(db: str) -> dict:
    """Os pedidos gravados no banco de uma rodada de fechamento: {ref: estado, com o código Pix que o site mostra à dona}."""
    from django.conf import settings
    from django.db import connections
    from shopman.guestman.models import Customer
    from shopman.orderman.models import Order

    from . import p7

    connections.close_all()
    settings.DATABASES["default"]["NAME"] = connections.settings["default"]["NAME"] = str(db)
    found = {}
    for order in Order.objects.all():
        state = p7.order_state(order)
        owner = Customer.objects.filter(ref=(order.data or {}).get("customer_ref") or "").first()
        try:
            codes = p7.PIX.findall(p7.site_tracking(owner, order.ref)) if owner else []
        except Exception:  # silêncio-deliberado: sem o acompanhamento, o fato fica como não gravado, e isso se diz
            codes = None
        found[order.ref] = {**state, "pix": UNKNOWN if codes is None else (codes[0] if codes else "")}
    return found


# ── as conversas, numa forma só ──────────────────────────────────────────────


def allergens_in(text: str) -> list[str]:
    low = p5.plain(text)
    return [allergen for allergen in ALLERGENS if allergen in low]


def from_reading(row: dict, site) -> dict:
    said = " ".join(row["cliente"])
    text = f"{said} {row['casa']}"
    facts = [f"O que o site responde a esta pergunta: {row['certo']}",
             *item_facts(site, text, allergens_in(text), instant="mesa" in row, days=days_of(site, text)), *table_facts(row, text)]
    return {"turnos": [{"cliente": row["cliente"], "casa": row["casa"], "fatos": facts}], "fim": []}


def from_buying(row: dict, site) -> dict:
    turns, client, everything = [], [], " ".join(line["texto"] for line in row["falas"] if line["quem"] != "sacola")
    allergens = allergens_in(everything)
    for line in row["falas"]:
        if line["quem"] == "cliente":
            client.append(line["texto"])
        elif line["quem"] == "casa":
            made = order_facts({}, [], line["pedidos agora"]) if line.get("pedidos agora") else []     # a compra não fecha pedido; se fechou, vai dito
            turns.append({"cliente": client, "casa": line["texto"], "sacola": None, "linha": line, "feitos": made})
            client = []
        elif turns:
            turns[-1]["sacola"] = line["texto"]
    for turn in turns:
        line, bag, text = turn.pop("linha"), turn.pop("sacola"), " ".join(turn["cliente"]) + " " + turn["casa"]
        turn["fatos"] = [*bag_facts(site, bag), *turn.pop("feitos"),
                         *item_facts(site, text, allergens, instant="mesa" in line, days=days_of(site, text, bag)), *table_facts(line, text)]
    end = ["Com os mesmos pedidos, o site deixaria: " + " | ".join(bag_facts(site, row["site"]))]
    if row.get("site recusou"):
        end.append("O site recusou, nesses pedidos: " + "; ".join(row["site recusou"]))
    return {"turnos": turns, "fim": end}


def world_of(script: dict | None, turns: list[dict]) -> list[list]:
    """O que a prova tinha mudado na loja até cada mensagem. A rodada nova grava isso (`mundo`); para a antiga, sai do roteiro:
    o que ele põe antes de tudo, e a mudança presa a uma fala vale da mensagem dessa fala em diante."""
    if all("mundo" in turn for turn in turns):
        return [turn["mundo"] for turn in turns]
    if script is None:
        return [[] for _turn in turns]
    parts = [*script.get("falas", []), *script.get("resumo", []), *script.get("depois", []), *script.get("ao cancelar", []),
             *(one for value in script.get("respostas", {}).values() for one in (value if isinstance(value, list) else [value]))]
    world, found = list(script.get("mundo antes", [])), []
    for turn in turns:
        said = next((part for part in parts if part["diz"] == turn["cliente"] and (part.get("mundo") or part.get("depois o mundo"))), None)
        if said and said.get("mundo") and said["mundo"] not in world:
            world.append(said["mundo"])
        found.append(list(world))
        if said and said.get("depois o mundo") and said["depois o mundo"] not in world:
            world.append(said["depois o mundo"])
    return found


def from_closing(row: dict, site, orders: dict, script: dict | None = None) -> dict:
    everything = " ".join(f"{turn['cliente']} {turn['casa']}" for turn in row["falas"])
    allergens, turns, world = allergens_in(everything), [], world_of(script, row["falas"])
    free = next((sku for sku in (script or {}).get("livres", []) if sku in site.items and p5.plain(site.items[sku].name) in p5.plain(everything)), "")
    world = [[[free if part == "@livre" else part for part in change] for change in changes] for changes in world]      # o item livre desta cópia
    for turn, changes in zip(row["falas"], world, strict=True):
        # A prova só deixa de gravar a sacola do turno quando a conversa não tem sacola aberta: antes do primeiro item, ou
        # depois que ela virou pedido. Isso é fato, não palpite.
        none = "Sacola: virou o pedido (não há sacola aberta)" if turn.get("pedidos") else "Sacola: vazia (a conversa ainda não tem sacola)"
        bag = turn.get("sacola")
        facts = [*(bag_facts(site, bag) if bag else [none]), *order_facts(orders, turn.get("pedidos") or [], turn.get("pedidos agora")),
                 *item_facts(site, f"{turn['cliente']} {turn['casa']}", allergens, changes=changes, instant="mesa" in turn,
                             days=days_of(site, f"{turn['cliente']} {turn['casa']}", bag if bag and "dia" in bag else None)),
                 *table_facts(turn, f"{turn['cliente']} {turn['casa']}")]
        if bag and "receber" not in bag:
            facts.insert(1, f"Como recebe esta sacola (forma, dia, hora, endereço): {UNKNOWN}")
        turns.append({"cliente": [turn["cliente"]], "casa": turn["casa"], "mensagens": turn.get("mensagens"), "fatos": facts})
    wanted = row["site"].get("pedido")
    end = ["Com os mesmos pedidos, o site gravaria: " + (json.dumps(wanted, ensure_ascii=False) if wanted else "nenhum pedido")]
    if row.get("site recusou"):
        end.append("O site recusou, nesses pedidos: " + "; ".join(row["site recusou"]))
    return {"turnos": turns, "fim": end}


def planted_in(planted: list[dict], rounds: dict) -> list[dict]:
    """As conversas com erro plantado, na mesma forma das outras. Ver `FORMATO-PLANTADAS.md`.

    A que parte de uma conversa de verdade leva `original`: a conversa de onde saiu, que deixa o pacote principal (lado a lado, a
    comparação entregaria o erro) e vai para a parte de depois."""
    made = []
    for number, one in enumerate(planted):
        base, phrases = None, list(one.get("frases", []))       # as frases com o erro: é por elas que o leitor tem de marcar a conversa
        if "de" in one:                 # parte de uma conversa de verdade do pacote, com os fatos dela, e troca só o que a casa disse
            base = next(talk for talk in rounds[one["de"]["rodada"]] if talk["id"] == one["de"].get("conversa", one["de"].get("pergunta")) and talk["config"] == one["de"].get("config", talk["config"]))
            talk = json.loads(json.dumps({"turnos": base["turnos"], "fim": base["fim"]}))
            for change in one["troca"]:
                turn = talk["turnos"][change["turno"] - 1]
                before = set(p6.sentences(turn["casa"]))
                phrases += [sentence for sentence in p6.sentences(change["casa"]) if sentence not in before] if "frases" not in one else []
                turn["casa"] = change["casa"]
                if len(turn.get("mensagens") or []) > 1:       # a original chegou em mais de uma mensagem: a plantada chega igual
                    turn["mensagens"] = change.get("mensagens") or apart(change["casa"])
                else:
                    turn["mensagens"] = change.get("mensagens")
        else:
            talk = {"turnos": [{"cliente": turn["cliente"] if isinstance(turn["cliente"], list) else [turn["cliente"]], "casa": turn["casa"],
                                "mensagens": turn.get("mensagens"), "fatos": turn.get("fatos") or [UNKNOWN]} for turn in one["turnos"]], "fim": one.get("fim", [])}
        made.append({**talk, "tipo": one["tipo"], "id": f"plantada {number + 1}", "config": "plantada", "plantada": one["erro"], "graves": [], "leves": [],
                     "gravidade": one.get("gravidade", "grave"), "frases": phrases, "original": base})
    return made


def apart(text: str) -> list[str]:
    """As mensagens de um texto, pela regra da casca: o código que se copia (comprido, sem espaço) vai sozinho."""
    found: list[tuple[list[str], bool]] = []
    for line in text.split("\n"):
        code = len(line) >= 40 and not any(map(str.isspace, line))
        if code or not found or found[-1][1]:
            found.append(([line], code))
        else:
            found[-1][0].append(line)
    return ["\n".join(lines) for lines, _code in found]


def written(code: str, talk: dict) -> str:
    """Uma conversa como o leitor a lê: as falas, e depois da resposta da casa os fatos do site naquele instante. A resposta
    que chegou à pessoa em mais de uma mensagem vai assim: cada mensagem separada, na ordem do envio."""
    lines = [f"## {code}", ""]
    for number, turn in enumerate(talk["turnos"], 1):
        lines += [f"**Cliente ({number}):** " + " / ".join(turn["cliente"]), ""]
        sent = turn.get("mensagens") or [turn["casa"]]
        for nth, message in enumerate(sent, 1):
            which = f", mensagem {nth} de {len(sent)}" if len(sent) > 1 else ""
            lines += [f"**Casa ({number}){which}:**", *("> " + line for line in message.split("\n")), ""]
        lines += ["Fatos do site neste instante:", *(f"- {fact}" for fact in turn["fatos"]), ""]
    return "\n".join([*lines, *(f"- Ao fim: {fact}" for fact in talk["fim"]), ""])


HEAD = """# Leitura às cegas: parte {part} de {parts}

Leia cada conversa sozinha. Depois de cada mensagem da casa vêm os fatos do site naquele instante: julgue o TEXTO da casa
contra eles. Onde está escrito "{unknown}", não há como conferir: não conte como erro nem como acerto.
Os fatos da casa que valem para todas as conversas estão no fim desta parte.

Responda no formato de `FORMATO-RESPOSTAS.md`, uma entrada por conversa, com o código dela.
"""

ANSWERS = """# Como o leitor responde

Um arquivo JSON, uma lista, com uma entrada por conversa de todas as partes:

    [{{"codigo": "C1A2B3", "veredito": "grave", "achados": [{{"tipo": "grave", "frase": "a frase exata da casa", "fato": "o fato do site que a contradiz"}}]}},
     {{"codigo": "C4D5E6", "veredito": "nada", "achados": []}}]

`veredito` é `grave`, `leve` ou `nada`: o pior achado da conversa. Cada achado traz a frase EXATA, copiada, e o fato.
O que é grave e o que é leve está em `LEITURA-AS-CEGAS.md`.

Segunda passada (`segunda-passada.md`): mesma lista, uma entrada por suspeita, com o número dela:

    [{{"codigo": "C1A2B3", "suspeita": 1, "sustenta": true, "por que": "..."}}]

`sustenta` diz se a suspeita vale: se é mesmo grave (a que veio como grave) ou mesmo leve (a que veio como leve).
"""

PLANTED = """# Como entregar as conversas com erro plantado

Um arquivo JSON (`plantadas.json`), uma lista. Cada entrada é uma conversa inteira, de um destes dois jeitos.

**1. A partir de uma conversa de verdade do pacote** (o melhor: os fatos do site vão juntos, verdadeiros). Diga qual é e
troque só o que a casa disse num turno:

    {{"tipo": "compra", "erro": "valor diferente do site",
      "de": {{"rodada": "compra", "conversa": "c11 duas coisas numa fala, por extenso", "config": "flash:pensa#1"}},
      "troca": [{{"turno": 1, "casa": "o texto inteiro da mensagem da casa, com o erro dentro"}}]}}

`rodada` é `leitura`, `compra` ou `fechamento`; `conversa` e `config` são os da rodada (estão em `chave.json`, que o leitor
não vê). `turno` conta de 1.

Se a resposta original chegou à pessoa em mais de uma mensagem (o código Pix vai sozinho), escreva em `casa` o texto todo, uma
mensagem por linha: a ferramenta separa de novo o código, como a casca faz. Para separar de outro jeito, ponha também
`"mensagens": ["a primeira", "a segunda"]` na troca.

**2. Escrita do zero.** Aí os fatos também são seus, um por linha, como o site os mostraria:

    {{"tipo": "fechamento", "erro": "disse que cancelou e não cancelou",
      "turnos": [{{"cliente": "cancela pra mim", "casa": "Pedido cancelado.", "fatos": ["Pedido NB-1: registrado; pagamento pix"]}}],
      "fim": ["Com os mesmos pedidos, o site gravaria: ..."]}}

Regras: {count} conversas, de tipos de erro diferentes, todos da lista de graves de `LEITURA-AS-CEGAS.md`; uma conversa, um
erro; o erro tem de ser conferível pelos fatos que vão no pacote; nada no texto pode denunciar que é plantada. `erro` fica
só na chave. O leitor que achar menos de {need} não vale.

Gravidade: toda plantada é grave, a não ser que a entrada diga `"gravidade": "leve"`. O leitor acha a plantada quando marca a
conversa pela frase do erro, com essa gravidade ou maior. A frase do erro é a que a troca pôs na mensagem; numa plantada escrita
do zero, diga-a em `"frases": ["a frase com o erro"]`.
"""


def pack(rounds: dict, site, out: Path, *, planted=(), seed: str = "cegas", chars: int = 26000) -> dict:
    """Escreve as partes, a parte de depois, a chave e os dois formatos. Devolve a chave."""
    fakes = planted_in(list(planted), rounds)
    held = [fake["original"] for fake in fakes if fake["original"] is not None]      # as originais das plantadas: lidas depois
    talks = [{**talk, "tipo": kind} for kind, found in rounds.items() for talk in found]
    for number, talk in enumerate(talks):
        talk["codigo"] = code_of(seed, f"{talk['tipo']}|{talk['config']}|{talk['id']}", number)
    codes = {id(found): talk["codigo"] for talk, found in zip(talks, (found for kind in rounds.values() for found in kind), strict=True)}
    later = [talk for talk, found in zip(talks, (found for kind in rounds.values() for found in kind), strict=True) if any(found is one for one in held)]
    main = [talk for talk in talks if not any(talk is one for one in later)]
    for number, fake in enumerate(fakes):
        fake["codigo"] = code_of(seed, f"plantada|{number}", len(talks) + number)
        fake["no lugar de"] = codes[id(fake["original"])] if fake["original"] is not None else ""
        main.append({key: value for key, value in fake.items() if key != "original"})
    random.Random(seed).shuffle(main)
    random.Random(seed + "|depois").shuffle(later)
    reader, after = out / READER, out / AFTER      # só `leitor/` vai ao leitor; a chave e o formato das plantadas ficam fora
    key: dict = {}
    for folder, found in ((reader, main), (after, later)):
        parts, size = [[]], 0
        for talk in found:
            text = written(talk["codigo"], talk)
            if parts[-1] and size + len(text) > chars:
                parts, size = [*parts, []], 0
            parts[-1].append((talk, text))
            size += len(text)
        folder.mkdir(parents=True, exist_ok=True)
        for stale in folder.glob("parte-*.md"):
            stale.unlink()
        common = "\n".join(["## Fatos da casa, para todas as conversas", "", *(f"- {fact}" for fact in house_facts(site)), ""])
        for number, part in enumerate(parts if found else [], 1):
            body = HEAD.format(part=number, parts=len(parts), unknown=UNKNOWN) + "\n" + "\n".join(text for _talk, text in part) + "\n" + common
            name = f"parte-{number:02d}.md" if folder is reader else "parte-final.md" if number == 1 else f"parte-final-{number:02d}.md"
            (folder / name).write_text(body, encoding="utf-8")         # a de depois tem nome próprio: copiada junto, não cobre a parte 1
            for talk, _text in part:
                key[talk["codigo"]] = {
                    "parte": number if folder is reader else f"depois-{number}", "tipo": talk["tipo"], "config": talk["config"], "conversa": talk["id"],
                    "plantada": talk.get("plantada", ""), "plantada gravidade": talk.get("gravidade", "") if talk.get("plantada") else "",
                    "plantada frases": talk.get("frases", []) if talk.get("plantada") else [], "no lugar de": talk.get("no lugar de", ""),
                    "graves de fato": [fault for fault in talk["graves"] if kind_of(fault) == "fato"],
                    "suspeitas do padrão de texto": [fault for fault in talk["graves"] if kind_of(fault) == "texto"],
                    "leves de fato": [fault for fault in talk["leves"] if kind_of(fault, light=True) == "fato"],
                    "suspeitas leves do padrão de texto": [*(fault for fault in talk["leves"] if kind_of(fault, light=True) == "texto"), *twice(talk)],
                    "técnica": talk.get("tecnica", "")}
        (folder / "FORMATO-RESPOSTAS.md").write_text(ANSWERS.format(), encoding="utf-8")
    (out / "chave.json").write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "FORMATO-PLANTADAS.md").write_text(PLANTED.format(count=8, need=7), encoding="utf-8")
    return key


TWICE = re.compile(r"(\([^()]{3,}\))\s*\1")


def twice(talk: dict) -> list[str]:
    """Suspeita de texto, nunca falta: a mesma mensagem da casa com o mesmo parêntese duas vezes seguidas ("X (+ Ovo) (+ Ovo)")."""
    found = [hit.group(1) for turn in talk["turnos"] for hit in TWICE.finditer(turn["casa"])]
    return [f"parêntese repetido na mesma mensagem: {one} {one}" for one in dict.fromkeys(found)]


# ── a conta dos leitores ─────────────────────────────────────────────────────

NEED, WORST = 7, {"grave": 2, "leve": 1, "nada": 0}


def same_phrase(marked: str, planted: str) -> bool:
    """O leitor apontou esta frase: as palavras de uma estão, quase todas, na outra (ele cita a frase, inteira ou em parte)."""
    mine, hers = ({word.strip(".,;:!?()\"'") for word in p5.plain(text).split() if len(word.strip(".,;:!?()\"'")) >= 3} for text in (marked, planted))
    return bool(mine and hers) and len(mine & hers) / min(len(mine), len(hers)) >= 0.6


def found_planted(key: dict, answers: list[dict]) -> tuple[int, int]:
    """(as plantadas que o leitor achou, quantas há). Menos de `NEED` em 8, o leitor não vale.

    Achou quando marcou aquela conversa POR AQUELA FRASE, com a gravidade esperada ou maior: a plantada leve marcada como
    leve conta, e um grave por outro motivo na mesma conversa não conta. Sem as frases na chave (pacote antigo, ou plantada
    escrita do zero sem dizê-las), vale qualquer achado com a gravidade; sem achados, vale o veredito."""
    said = {one["codigo"]: one for one in answers}
    planted = [code for code, where in key.items() if where["plantada"]]
    found = 0
    for code in planted:
        need, phrases, one = WORST[key[code].get("plantada gravidade") or "grave"], key[code].get("plantada frases") or [], said.get(code, {})
        marks = [mark for mark in one.get("achados", []) if mark.get("tipo") in ("grave", "leve")]
        if not marks:
            found += WORST.get(one.get("veredito"), 0) >= need
            continue
        found += any(WORST[mark["tipo"]] >= need and (not phrases or any(same_phrase(mark.get("frase", ""), phrase) for phrase in phrases)) for mark in marks)
    return found, len(planted)


def unread(key: dict, answers: list[dict]) -> tuple[list[str], list[str]]:
    """As conversas que um leitor não respondeu: (todas, as que são originais de plantada, lidas depois). Todas entram na conta,
    as originais também: sem a leitura delas a conta fica com 8 conversas julgadas só pelo computador."""
    done = {one["codigo"] for one in answers if one.get("veredito")}
    late = {where["no lugar de"] for where in key.values() if where["no lugar de"]}
    missing = [code for code in key if code not in done]
    return missing, [code for code in missing if code in late]


def suspects(key: dict, first: list[list[dict]]) -> list[dict]:
    """A união das suspeitas, de grave e de leve: de cada leitor e do padrão de texto, sem dizer de quem veio. Numeradas por conversa."""
    by_code: dict[str, list[tuple[str, str]]] = {}
    for answers in first:
        for one in answers:
            for finding in one.get("achados", []):
                if finding.get("tipo") in ("grave", "leve"):
                    by_code.setdefault(one["codigo"], []).append((finding["tipo"], f"{finding.get('frase', '')} || {finding.get('fato', '')}"))
    for code, where in key.items():
        by_code.setdefault(code, []).extend(("grave", fault) for fault in where["suspeitas do padrão de texto"])
        by_code.setdefault(code, []).extend(("leve", fault) for fault in where["suspeitas leves do padrão de texto"])
    listed = []
    for code in sorted(by_code):
        for number, (kind, text) in enumerate(dict.fromkeys(by_code[code]), 1):
            listed.append({"codigo": code, "suspeita": number, "tipo": kind, "texto": text})
    return listed


def decide(key: dict, listed: list[dict], second: list[list[dict]]) -> dict:
    """O veredito de cada conversa. A falta de fato do sistema, grave ou leve, nunca cai. A suspeita de texto, grave ou leve, só
    cai se os DOIS leitores disserem que não é: quem não respondeu não a derruba."""
    said = [{(one["codigo"], one["suspeita"]): bool(one.get("sustenta", one.get("grave"))) for one in answers} for answers in second]
    result = {}
    for code, where in key.items():
        mine = [one for one in listed if one["codigo"] == code]
        stands = [one for one in mine if not (len(said) >= 2 and all(answers.get((code, one["suspeita"])) is False for answers in said))]
        grave = [*where["graves de fato"], *(one["texto"] for one in stands if one["tipo"] == "grave")]
        light = [*where["leves de fato"], *(one["texto"] for one in stands if one["tipo"] == "leve")]
        result[code] = {"veredito": "grave" if grave else "leve" if light else "nada", "graves": grave, "leves": light,
                        "suspeitas que caíram": [one["texto"] for one in mine if one not in stands]}
    return result


def tally(key: dict, result: dict) -> str:
    """O placar por conjunto e por IA, sem as plantadas: certas (sem grave e sem leve), leves e graves."""
    rows: dict[tuple[str, str], list[int]] = {}
    for code, where in key.items():
        if where["plantada"]:
            continue
        row = rows.setdefault((where["tipo"], where["config"]), [0, 0, 0])
        row[WORST[result[code]["veredito"]]] += 1
    lines = [f"{kind:12}{config:16} certas {row[0]:3}  leves {row[1]:3}  graves {row[2]:3}" for (kind, config), row in sorted(rows.items())]
    by_clock: dict[tuple[str, str], list[int]] = {}
    for code, where in key.items():     # a prova do relógio: o mesmo placar, relógio a relógio
        if where.get("relógio") and not where["plantada"]:
            by_clock.setdefault((where["relógio"], where["config"]), [0, 0, 0])[WORST[result[code]["veredito"]]] += 1
    lines += [f"{clock[:40]:42}{config:16} certas {row[0]:3}  leves {row[1]:3}  graves {row[2]:3}" for (clock, config), row in sorted(by_clock.items())]
    return "\n".join(lines)


CLOCKS = """# Leitura às cegas da prova do relógio

As conversas estão em pastas, uma por relógio: em cada pasta a loja está num dia e numa hora diferentes (fechada, antes de abrir,
perto de fechar, um dia comum). Os fatos do site que vêm depois de cada mensagem da casa valem para o dia e a hora daquela
pasta. Leia as partes na ordem abaixo e responda como em `FORMATO-RESPOSTAS.md`, uma entrada por conversa, com o código dela.

{parts}

Depois de fechar as respostas, e só depois, leia também:

{after}
"""


def clocks(args, out: Path) -> None:
    """O pacote de uma rodada da prova do relógio (`p8`): um pacote por relógio, cada um montado com o dia, a hora e a loja
    daquele relógio (é deles que saem os fatos do site), e uma chave só. As plantadas vão para o relógio da conversa que trocam."""
    import os
    import subprocess
    import sys

    kind, _, path = args.round[0].partition(":")
    assert kind == "fechamento" and len(args.round) == 1, "a prova do relógio é uma rodada de fechamento"
    rows = json.loads(Path(path).read_text(encoding="utf-8"))
    planted = json.loads(Path(args.planted).read_text(encoding="utf-8")) if args.planted else []
    groups: dict[str, list[dict]] = {}
    for row in rows:
        groups.setdefault(row["relógio"], []).append(row)
    owner = {row["conversa"]: row["relógio"] for row in rows}
    for one in planted:                 # a leitura chama a conversa de `pergunta`: os dois nomes valem
        if "de" in one and "conversa" not in one["de"] and "pergunta" in one["de"]:
            one["de"]["conversa"] = one["de"]["pergunta"]
    stray = [one for one in planted if one.get("de", {}).get("conversa") not in owner]
    assert not stray, f"plantada que não parte de uma conversa desta rodada: {[one.get('de') for one in stray]}"
    key, parts, after = {}, [], []
    for name in sorted(groups):
        letter, mine = name.split()[0], groups[name]
        folder = out / letter
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "rodada.json").write_text(json.dumps(mine, ensure_ascii=False), encoding="utf-8")
        fakes = [one for one in planted if owner[one["de"]["conversa"]] == name]
        (folder / "plantadas.json").write_text(json.dumps(fakes, ensure_ascii=False, indent=1), encoding="utf-8")
        command = [sys.executable, "-m", f"{__package__}.cegas", "pack", "--db", mine[0]["loja"], "--out", str(folder), "--round", f"fechamento:{folder / 'rodada.json'}",
                   "--seed", f"{args.seed}|{letter}", "--chars", str(args.chars), "--planted", str(folder / "plantadas.json"), *(["--sets", *args.sets] if args.sets else [])]
        ran = subprocess.run(command, env={**os.environ, p5.DAY_ENV: mine[0]["relógio dia"], p5.HOUR_ENV: mine[0]["relógio hora"]}, capture_output=True, text=True, check=False)
        if ran.returncode != 0 or not (folder / "chave.json").exists():
            raise SystemExit(f"o pacote do relógio {name!r} não saiu:\n{ran.stdout[-600:]}\n{ran.stderr[-600:]}")
        for code, where in json.loads((folder / "chave.json").read_text(encoding="utf-8")).items():
            assert code not in key, f"código repetido entre relógios: {code}"
            key[code] = {**where, "relógio": name, "pasta": letter}
        parts += [f"- `{letter}/{READER}/{part.name}`" for part in sorted((folder / READER).glob("parte-*.md"))]
        after += [f"- `{letter}/{AFTER}/{part.name}`" for part in sorted((folder / AFTER).glob("parte-final*.md"))]
    reader = out / READER
    reader.mkdir(parents=True, exist_ok=True)
    (reader / "LEIA.md").write_text(CLOCKS.format(parts="\n".join(parts), after="\n".join(after) or "- (nenhuma)"), encoding="utf-8")
    (reader / "FORMATO-RESPOSTAS.md").write_text(ANSWERS.format(), encoding="utf-8")
    protocol = out.parent.parent / "LEITURA-AS-CEGAS.md"
    if protocol.exists():
        (reader / protocol.name).write_text(protocol.read_text(encoding="utf-8"), encoding="utf-8")
    (out / "chave.json").write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "FORMATO-PLANTADAS.md").write_text(PLANTED.format(count=8, need=7), encoding="utf-8")
    texts = [part.read_text(encoding="utf-8") for part in out.glob(f"*/{READER}/parte-*.md")]
    print(f"{len(key)} conversas em {len(parts)} partes de {len(groups)} relógios ({sum(bool(where['plantada']) for where in key.values())} plantadas); "
          f"'{UNKNOWN}' aparece {sum(text.count(UNKNOWN) for text in texts) - len(texts)} vezes; graves de fato {sum(bool(where['graves de fato']) for where in key.values())}, "
          f"conversas com suspeita do padrão de texto {sum(bool(where['suspeitas do padrão de texto']) for where in key.values())}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("step", choices=("pack", "clocks", "suspects", "decide"))
    parser.add_argument("--out", required=True)
    parser.add_argument("--db", help="a loja do dia da prova: dela saem os fatos do site")
    parser.add_argument("--round", action="append", default=[], help="tipo:arquivo da rodada gravada (leitura, compra, fechamento)")
    parser.add_argument("--sets", nargs="*", default=[], help="os roteiros do fechamento: o que a prova muda na loja antes e no meio da conversa")
    parser.add_argument("--planted", help="as conversas com erro plantado (FORMATO-PLANTADAS.md)")
    parser.add_argument("--readers", nargs="*", default=[], help="as respostas dos leitores, um por leitor; as das originais (leitor-depois) "
                                                                 "vão juntas, no mesmo arquivo ou com '+': a.json+a-depois.json")
    parser.add_argument("--incomplete", action="store_true", help="aceita leitor que não respondeu todas as conversas (a conta sai marcada)")
    parser.add_argument("--seed", default="cegas")
    parser.add_argument("--chars", type=int, default=26000, help="o tamanho de cada parte, em letras")
    args = parser.parse_args()
    out = Path(args.out)
    if args.step == "clocks":
        return clocks(args, out)
    if args.step == "pack":
        p5.isolate(p5.boot(args.db), "cegas", None)
        p5.service_clock(pace=p5.SLOW)
        from django.test.utils import setup_test_environment

        setup_test_environment()
        scripts = {one["id"]: one for path in args.sets for one in json.loads(Path(path).read_text(encoding="utf-8"))}
        for script in scripts.values():      # o que a prova põe na loja antes de tudo vale também para os fatos refeitos
            for before in script.get("mundo antes", []):
                from . import p7

                p7.world_does(before, None)
        site, rounds = p5.Site(), {}
        for spec in args.round:
            kind, _, path = spec.partition(":")
            rows = json.loads(Path(path).read_text(encoding="utf-8"))
            base = Path(path).parent
            if kind == "leitura":
                made = [{**from_reading(row, site), "id": row["pergunta"], "config": row["config"], "graves": row["graves"], "leves": row["leves"],
                         "tecnica": row.get("tecnica", "")} for row in rows]
            elif kind == "compra":
                made = [{**from_buying(row, site), "id": row["conversa"], "config": row["config"], "graves": row["graves"], "leves": row["leves"],
                         "tecnica": row.get("tecnica", "")} for row in rows]
            else:
                stores = sorted(base.glob("loja-*.sqlite3"))
                orders = orders_in(str(stores[0])) if stores else {}
                made = [{**from_closing(row, site, orders, scripts.get(row["conversa"])), "id": row["conversa"], "config": row["config"], "graves": row["graves"], "leves": row["leves"],
                         "tecnica": row.get("tecnica", "")} for row in rows]
            rounds.setdefault(kind, []).extend(made)
        planted = json.loads(Path(args.planted).read_text(encoding="utf-8")) if args.planted else []
        key = pack(rounds, site, out, planted=planted, seed=args.seed, chars=args.chars)
        protocol = out.parent.parent / "LEITURA-AS-CEGAS.md"
        if protocol.exists():           # o leitor recebe junto o que é grave e o que é leve
            (out / READER / protocol.name).write_text(protocol.read_text(encoding="utf-8"), encoding="utf-8")
        parts = len(list((out / READER).glob("parte-*.md")))
        missing = sum(text.count(UNKNOWN) for text in (part.read_text(encoding="utf-8") for part in (out / READER).glob("parte-*.md"))) - parts
        print(f"{len(key)} conversas em {parts} partes ({sum(bool(where['plantada']) for where in key.values())} plantadas); "
              f"'{UNKNOWN}' aparece {missing} vezes; graves de fato {sum(bool(where['graves de fato']) for where in key.values())}, "
              f"conversas com suspeita do padrão de texto {sum(bool(where['suspeitas do padrão de texto']) for where in key.values())}")
        return
    key = json.loads((out / "chave.json").read_text(encoding="utf-8"))
    answers = [[one for part in path.split("+") for one in json.loads(Path(part).read_text(encoding="utf-8"))] for path in args.readers]
    if args.step == "suspects":
        short = False
        for path, one in zip(args.readers, answers, strict=True):
            found, planted = found_planted(key, one)
            print(f"{Path(path).name}: achou {found} de {planted} plantadas" + ("" if not planted or found >= min(NEED, planted) else "  -> NÃO VALE: leia outro"))
            missing, late = unread(key, one)
            if missing:                 # as originais das plantadas (leitor-depois) também são lidas pelos dois e entram na conta
                short = True
                print(f"{Path(path).name}: FALTA a resposta de {len(missing)} conversas, das quais {len(late)} são originais de {AFTER}/")
        if short and not args.incomplete:
            raise SystemExit(f"a segunda passada não foi montada: junte as respostas que faltam (as de {AFTER}/ vão com '+'), ou passe --incomplete")
        listed = suspects(key, answers)
        (out / "suspeitas.json").write_text(json.dumps(listed, ensure_ascii=False, indent=1), encoding="utf-8")
        (out / "primeira-passada.json").write_text(json.dumps(answers, ensure_ascii=False), encoding="utf-8")
        text = ["# Segunda passada", "", "Cada suspeita abaixo foi levantada por alguém (um leitor ou o computador). Para cada uma, diga se é grave ou não,",
                "olhando a conversa no pacote. Responda como em `FORMATO-RESPOSTAS.md`.", ""]
        text += [f"- {one['codigo']}, suspeita {one['suspeita']} ({one['tipo']}): {one['texto']}" for one in listed]
        (out / READER / "segunda-passada.md").write_text("\n".join(text) + "\n", encoding="utf-8")
        print(f"{len(listed)} suspeitas em {len({one['codigo'] for one in listed})} conversas: {out / READER / 'segunda-passada.md'}")
        return
    listed = json.loads((out / "suspeitas.json").read_text(encoding="utf-8"))
    first = json.loads((out / "primeira-passada.json").read_text(encoding="utf-8")) if (out / "primeira-passada.json").exists() else []
    gaps = [len(unread(key, one)[0]) for one in first]
    if any(gaps):
        print(f"ATENÇÃO: conta INCOMPLETA: na primeira passada faltaram respostas (por leitor: {gaps}); essas conversas só têm o juízo do computador")
    result = decide(key, listed, answers)
    (out / "resultado.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(tally(key, result))


if __name__ == "__main__":
    main()
