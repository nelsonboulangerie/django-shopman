"""Núcleo de referência das PROVAS: o turno T0 a T8 do PLANO-3, com o fechamento do Chefe, no mínimo de linhas.

Não é o núcleo do produto e não vai ao autor dele. Existe para o juiz do juiz: as provas têm de passar
nele e reprovar em cada cópia com um defeito (`mutants.py` troca um trecho deste arquivo por vez).
"""
from __future__ import annotations

from datetime import datetime

from shopman.shop.conversational.kernel.contracts import Answer, Out, Party, Say, Table

POSSESSION = ("took", "returned")


def turn(key, *, store, model, shelf, profile, now: datetime, checks=(), accepts=(), clock=None) -> None:
    conv = shelf.load(key)                                                              # T0
    lot = conv.pending
    if not lot:
        return
    ids = tuple(i.id for i in lot)
    if conv.owner == "person" or all(i.kind in POSSESSION for i in lot):                # T1
        shelf.save(conv.rev, ids, None, {"turn": "possession"})
        return
    who = Party(key, "anonymous", conv.rev)
    root = store.look(who, "", {})                                                      # T2
    live = root.ask if root.ask is not None and root.ask.id == conv.armed else None
    texts = tuple(i.text for i in lot if i.kind == "text")
    receipts, wanted, looked, reasons, said = [], {}, {}, [], []
    lines, spoke, stray = (), True, False

    def settled(inbound) -> bool:
        return conv.armed_at is not None and (inbound.at - conv.armed_at).total_seconds() >= profile.settle_s

    def act(change, slot):
        receipt = store.act(who, change, slot=slot)
        if receipt.state == "unknown":
            receipt = store.act(who, change, slot=slot)
        receipts.append(receipt)

    for inbound in lot:                                                                 # T3
        if inbound.kind == "text":
            said.append(inbound.text)
        elif inbound.kind == "choice":
            if len(lot) == 1:
                act(Answer(inbound.ask, inbound.value, (inbound.id,)), inbound.ask)
            else:
                labels = dict(root.ask.options) if root.ask is not None and root.ask.id == inbound.ask else {}
                said.append(f"[{labels.get(inbound.value, inbound.value)}]")
        elif inbound.kind.startswith("sealed:"):
            if inbound.ask:
                act(Answer(inbound.ask, inbound.value, (inbound.id,)), inbound.ask)
            elif live is not None and live.kind == inbound.kind and settled(inbound):
                act(Answer(live.id, inbound.value, (inbound.id,)), live.id)
            else:
                stray = True

    def table() -> Table:
        views = [root.read, *(b.read for b in root.blocks)]
        offers = list(root.offers)
        for view in looked.values():
            views += [view.read, *(b.read for b in view.blocks)]
            offers += view.offers
        return Table(tuple(said), conv.tail, tuple(views), tuple(r.block.read for r in receipts), tuple(offers),
                     root.ask.block.read if root.ask is not None else "")

    def applied() -> bool:
        return any(r.state == "applied" for r in receipts)

    if (live is not None and live.kind == "consent" and len(texts) == len(lot) and all(settled(i) for i in lot)   # T4
            and len(accepts) >= 2 and all(accept(conv.shown, texts) for accept in accepts)):
        act(Answer(live.id, None, ids), live.id)
    elif any(i.kind in ("text", "event") for i in lot):                                 # T5
        spoke, steps, order = False, 0, 0
        while steps < profile.max_steps and (clock is None or (clock() - now).total_seconds() < profile.deadline_s):
            if root.ask is not None and root.ask.kind == "consent" and applied():
                spoke = True                # quem apresenta o resumo é só a loja: o turno nem pede a fala
                break
            steps += 1
            try:
                step = model.step(table())
            except Exception:
                break
            if isinstance(step, Say):
                lines, spoke = step.lines, True
                break
            offers = {o.ref: o for o in table().offers}
            valid = True
            for item in step:
                offer = offers.get(item.offer)
                if offer is not None and not offer.enabled and offer.reason not in reasons:
                    reasons.append(offer.reason)
                valid = valid and offer is not None and offer.enabled and _fits(offer.args, item.args) and (
                    offer.kind == "look" or bool(texts))
            if any(item.offer not in offers or offers[item.offer].kind != "look" for item in step):
                order += 1                      # toda mudança pedida conta, recusada ou não: a vaga não muda na retomada
            if not valid:
                continue
            for item in step:                   # as consultas rodam primeiro
                if offers[item.offer].kind == "look":
                    wanted[(item.offer, repr(sorted(item.args.items())))] = item
                    looked[(item.offer, repr(sorted(item.args.items())))] = store.look(who, item.offer, item.args)
            changes = tuple(item for item in step if offers[item.offer].kind != "look")
            if changes:                         # as mudanças vão juntas, numa vaga estável; depois a mesa é relida
                act(changes, f"{ids[0]}:{order}")
                root = store.look(who, "", {})
                for name, item in wanted.items():
                    looked[name] = store.look(who, item.offer, item.args)

    root = store.look(who, "", {})                                                      # T6
    facts = dict(root.facts)
    for view in looked.values():
        facts.update(view.facts)
    filled = tuple(_fill(line, facts) for line in lines)
    lines = tuple(line for line in filled if line)
    drop = frozenset().union(*(check(lines, table()) for check in checks)) if lines else frozenset()   # T7
    kept = tuple(line for n, line in enumerate(lines) if n not in drop)
    blocks = [r.block for r in receipts] + [b for view in looked.values() for b in view.blocks]
    vanished = bool(conv.armed) and (root.ask is None or root.ask.id != conv.armed)
    whole = applied() or vanished or any(i.kind == "event" for i in lot)
    blocks += [b for b in root.blocks if whole or b.sole]
    if any(b.sole for b in blocks):
        kept = ()
    ask, missing = root.ask, ""
    if ask is not None and ask.kind == "consent":
        if applied():
            kept = ()
        elif kept:                          # fechamento: pergunta na tela sempre vale; no lugar, a linha da loja
            ask, missing = None, root.missing
    if not kept and ask is None:
        missing = root.missing
    body = [(" ".join(kept), " ".join(kept))] if kept else []
    body += [(reason, reason) for reason in reasons]
    body += [(b.text, b.read) for b in blocks]
    if missing:
        body.append((missing, missing))
    if ask is not None:
        body.append((ask.block.text, ask.block.read))
    if drop or len(lines) < len(filled) or not spoke or stray or any(r.state == "unknown" for r in receipts) or not body:
        body.insert(0, (profile.fallback, profile.fallback))
    out = Out(tuple(text for text, _ in body), "\n".join(read for _, read in body), ask)
    shelf.save(conv.rev, ids, out, {"turn": "answered", "applied": applied()})          # T8


def _fits(schema, args) -> bool:
    if set(schema) != set(args):
        return False
    for name, rule in schema.items():
        value = args[name]
        if "enum" in rule and value not in rule["enum"]:
            return False
        if "int" in rule and not (type(value) is int and rule["int"][0] <= value <= rule["int"][1]):
            return False
        if "text" in rule and not (isinstance(value, str) and len(value) <= rule["text"]):
            return False
    return True


def _fill(line: str, facts) -> str:
    """A frase com cada `{id}` trocado pelo fato; vazia se algum id não existe na mesa."""
    out, rest = "", line
    while "{" in rest:
        head, _, rest = rest.partition("{")
        name, closed, rest = rest.partition("}")
        if not closed or name not in facts:
            return ""
        out += head + facts[name]
    return out + rest
