"""Núcleo de referência das PROVAS: o turno do PLANO-3 com o cruzamento 1, no mínimo de linhas.

Não é o núcleo do produto e não vai ao autor dele. Existe para o juiz do juiz: as provas têm de passar
nele e reprovar em cada cópia com um defeito (`mutants.py` troca um trecho deste arquivo por vez).
"""
from __future__ import annotations

import dataclasses

from shopman.shop.conversational.kernel.contracts import Answer, Out, Party, Say, Table, TurnRecord

POSSESSION = ("took", "returned")


def turn(key, *, store, model, shelf, profile, clock, checks=(), readers=()) -> None:
    start = clock()
    conv = shelf.load(key)                                                              # T0
    lot = conv.pending
    if not lot:
        return
    ids = tuple(i.id for i in lot)
    if conv.owner == "person" or all(i.kind in POSSESSION for i in lot):                # T1
        shelf.save(conv.rev, ids, None, TurnRecord(at=start))
        return
    who = Party(key, conv.assurance, conv.rev)
    root = store.look(who, "", {})                                                      # T2
    live = root.ask if root.ask is not None and root.ask.id == conv.armed else None
    texts = tuple(i.text for i in lot if i.kind == "text")
    clients = [i for i in lot if i.kind not in ("event", *POSSESSION)]     # o que o cliente mandou: evento e posse não contam
    receipts = [receipt for _slot, receipt in conv.done]        # retomar é igual a não ter caído
    answered = {slot for slot, _receipt in conv.done}           # a resposta que já fez efeito não se manda de novo
    changes = sum(slot.startswith(f"{ids[0]}:") for slot in answered)       # mudanças que já fizeram efeito pelo lote
    wanted, looked, reasons, said, steps, acts, cut, refused = {}, {}, [], [], [], [], [], []
    lines, spoke, stray, pointed = (), True, False, set()

    def settled(inbound) -> bool:
        return conv.armed_at is not None and (inbound.at - conv.armed_at).total_seconds() >= profile.settle_s

    requested: dict = {}

    def act(change, slot):
        receipt = store.act(who, change, slot=slot)
        if receipt.state == "unknown":
            receipt = store.act(who, change, slot=slot)
        if isinstance(change, tuple):          # o pedido que gerou o recibo: quem escreve o vê ao lado, neste turno
            requested[len(receipts)] = "; ".join(f"{call.offer} {dict(sorted(call.args.items()))}" for call in change)
        receipts.append(receipt)
        acts.append((slot, receipt.state))
        return receipt

    def answer(ask, value, evidence):
        if ask not in answered:
            act(Answer(ask, value, evidence), ask)

    for inbound in lot:                                                                 # T3
        if inbound.kind == "text":
            said.append(inbound.text)
        elif inbound.kind == "choice":
            if len(clients) == 1:
                answer(inbound.ask, inbound.value, (inbound.id,))
            else:
                labels = dict(root.ask.options) if root.ask is not None and root.ask.id == inbound.ask else {}
                said.append(f"[{labels.get(inbound.value, inbound.value)}]")
        elif inbound.kind.startswith("sealed:"):
            asked = inbound.ask or (conv.armed if settled(inbound) else "")
            pointed.add(asked)
            if inbound.id in answered:                  # já fez efeito antes de uma queda: o recibo está na mesa
                continue
            if root.ask is not None and (root.ask.id, root.ask.kind) == (asked, inbound.kind):     # só à pergunta de pé, do mesmo tipo
                act(Answer(asked, inbound.value, (inbound.id,)), inbound.id)       # a vaga do dado é a entrada que o trouxe
                root = store.look(who, "", {})
            else:
                stray = True

    def table(writer: bool = False) -> Table:
        """A mesa. Só quem escreve (`writer`) vê o pedido ao lado do recibo: quem confere não, e nenhum número do pedido prova frase."""
        views = [root.read, *(b.read for b in root.blocks)]
        offers = list(root.offers)
        for view in looked.values():
            views += [view.read, *(b.read for b in view.blocks)]
            offers += view.offers
        reads = tuple(f"só você lê: você pediu {requested[n]}. Recibo: {r.block.read}" if writer and n in requested else r.block.read
                      for n, r in enumerate(receipts))
        return Table(tuple(said), conv.tail, tuple(views), (*reads, *refused), tuple(offers),
                     root.ask.block.read if root.ask is not None else "")

    def unsure() -> bool:
        return any(r.state == "unknown" for r in receipts)

    def applied() -> bool:
        return any(r.state == "applied" for r in receipts)

    passed: list = []                           # as frases que a conferência aprovou neste turno, na ordem: não se perdem

    def conferred(spoken):
        """As frases que podem sair, e por que as outras não: fato que não existe, ou conferência que tirou."""
        filled = list(spoken)                  # a IA escreve o valor; nada é preenchido
        sole = any(b.sole for b in (*root.blocks, *(r.block for r in receipts)))
        going = tuple(f"só você lê: já vai na mensagem: {line}" for line in passed)      # quem confere vê o que já foi aprovado
        shown = dataclasses.replace(table(), results=(*table().results, *going))
        drop = frozenset() if sole else frozenset().union(*(frozenset(check(tuple(spoken), shown)) for check in checks))
        kept = tuple(line for n, line in enumerate(filled) if line and n not in drop)
        return kept, [spoken[n] for n, line in enumerate(filled) if not line or n in drop]

    verdicts = []
    if live is not None and live.kind == "consent" and texts and len(texts) == len(clients) and all(settled(i) for i in clients):   # T4
        verdicts = [reader(conv.shown, texts) for reader in readers] if len(readers) >= 2 else []
    sides = {verdict[0] for verdict in verdicts if verdict is not None}
    replied = bool(verdicts) and None not in verdicts and len(sides) == 1      # todos do mesmo lado: aceitou, ou recusou
    if replied:
        answer(live.id, sides.pop(), tuple(i.id for i in clients))             # por escrito, True aceita e False recusa
    more = any(verdict[1] for verdict in verdicts if verdict is not None)
    if (not replied or more) and (said or any(i.kind == "event" for i in lot)):     # T5: há fala por ler, ou evento
        spoke = False
        tries = 0
        done: set = set()                       # de quê já se fez mudança neste turno
        while tries < profile.max_steps and (clock() - start).total_seconds() < profile.deadline_s:
            tries += 1
            try:
                step = model.step(table(writer=True))
            except ValueError:                  # a resposta veio fora da forma: a IA tem outra ida, sabendo por quê
                refused.append("só você lê: a resposta veio fora da forma. Responda com pedidos ou com frases.")
                continue
            except Exception:
                break
            steps.append(step)
            if isinstance(step, Say):
                root = store.look(who, "", {})          # a raiz é relida antes de conferir a fala
                nothing = not (receipts or root.ask is not None or root.missing or any(view.blocks for view in looked.values())
                               or any(b.sole for b in root.blocks) or any(i.kind == "event" for i in lot))
                if not step.lines and nothing:          # calar com a casa sem nada a dizer: a mensagem sairia vazia
                    refused.append("só você lê: nada foi enviado: a mensagem sairia vazia. Escreva uma fala.")
                    continue
                checked = table()
                fresh = tuple(line for line in step.lines if line not in passed)       # a aprovada não volta à conferência
                partial, bad = conferred(fresh) if fresh else ((), [])
                root = store.look(who, "", {})          # a mensagem sai da mesa que conferiu a fala: se a casa mudou, nada passou
                for name, item in wanted.items():
                    looked[name] = store.look(who, item.offer, item.args)
                if step.lines and table() != checked:
                    passed.clear()
                    refused.append("só você lê: nada foi enviado: a casa mudou enquanto você falava. Leia a mesa e escreva a fala de novo.")
                    continue
                head = fresh[: next((n for n, line in enumerate(fresh) if line in bad), len(fresh))]       # o começo aprovado, até a primeira recusada
                passed += [line for line in head if line not in passed]         # o que vem depois dela cai: pode ter ficado órfão
                if not bad:
                    lines, spoke = tuple(passed), True
                    break
                cut += bad
                refused.append(f"só você lê: recusado, a fala não saiu: {bad}")       # a fala volta à IA com o motivo
                continue
            offers = {o.ref: o for o in table().offers}
            shut = [item for item in step if item.offer in offers and offers[item.offer].asks and not offers[item.offer].enabled]
            moving = [item for item in step if item.offer in offers and offers[item.offer].kind != "look" and item not in shut]
            waiting = shut if moving else []    # a oferta que só pergunta e ainda não vale espera pela mudança que veio com ela
            valid = True
            for item in step:
                offer = offers.get(item.offer)
                if item in waiting:
                    continue
                if offer is not None and not offer.enabled:
                    reasons.append((item.offer, offer.reason))
                valid = valid and offer is not None and offer.enabled and _fits(offer.args, item.args) and (
                    offer.kind == "look" or (bool(said) and not unsure()))      # depois de um recibo incerto, só consulta
            if not valid:
                reasons.extend((item.offer, offers[item.offer].reason) for item in waiting)
                continue
            def about(item, offers=offers):     # de quê é o pedido: a oferta e os argumentos que não são o resultado
                return item.offer, repr(sorted((name, value) for name, value in item.args.items() if name not in offers[item.offer].sets))

            again = [item for item in step if offers[item.offer].kind != "look" and about(item) in done]
            if again:                           # o que já foi feito neste turno não se refaz, nem com outro resultado: nada chega à loja
                refused.extend(f"só você lê: {item.offer} já foi feito agora. Peça só o resto, ou responda à pessoa." for item in again)
                continue
            if all((item.offer, repr(sorted(item.args.items()))) in wanted for item in step):
                refused.append("só você lê: este pedido é repetido: a resposta já está na mesa.")
                continue
            for item in step:                   # as consultas rodam primeiro
                if offers[item.offer].kind == "look":
                    wanted[(item.offer, repr(sorted(item.args.items())))] = item
                    looked[(item.offer, repr(sorted(item.args.items())))] = store.look(who, item.offer, item.args)
            asked = tuple(item for item in step if offers[item.offer].kind != "look" and item not in waiting)
            if asked:                           # as mudanças vão juntas, na vaga seguinte à última que fez efeito
                if act(asked, f"{ids[0]}:{changes + 1}").state == "applied":
                    changes += 1
                root = store.look(who, "", {})
                for name, item in wanted.items():
                    looked[name] = store.look(who, item.offer, item.args)
            if asked and acts[-1][1] == "applied":          # só o que a loja fez: o recusado pode ser pedido de novo
                done.update(about(item) for item in asked)
                passed.clear()                  # a casa mudou: a frase aprovada antes pode ter ficado falsa. Só consultar não a derruba
            if waiting:                         # a mudança se fez: só agora se olha a oferta que esperava. Se ainda falta algo, a casa diz o quê
                now = {o.ref: o for o in table().offers}
                if not all(item.offer in now and now[item.offer].enabled for item in waiting):      # se já vale, a pergunta da loja está de pé
                    reasons.extend((item.offer, now[item.offer].reason) for item in waiting if item.offer in now and not now[item.offer].enabled)
        if not spoke:
            lines = tuple(passed)               # o turno acabou sem uma fala inteira: sai o que a conferência aprovou

    root = store.look(who, "", {})                                                      # T6
    spoke = spoke or bool(lines)                # o que foi aprovado sai, e a frase da casa não vem no lugar
    kept = tuple(lines) if spoke else ()        # nada aprovado: a frase da casa fica no lugar da fala
    asked_now = {slot for slot in (*answered, *(slot for slot, _state in acts)) if not slot.startswith(f"{ids[0]}:")}
    gone = {conv.armed, *asked_now, *pointed} - {"", root.ask.id if root.ask is not None else ""}
    whole = bool(gone) or any(i.kind == "event" for i in lot)       # uma pergunta da loja deixou de estar de pé, ou a loja abriu o turno
    consulted = [b for view in looked.values() for b in view.blocks]      # o que a casa manda com uma consulta: vai depois da fala
    house = [b for b in root.blocks if whole or b.sole]
    if any(b.sole for b in (*house, *consulted, *(r.block for r in receipts))):
        kept = ()
    ask = root.ask
    short = False
    if ask is not None and ask.kind == "consent" and "?" in "".join(kept):
        ask = None                          # uma mensagem, uma pergunta: a IA perguntou, e o resumo espera
    elif ask is not None and ask.kind == "consent" and kept and ask.id == conv.armed:
        short = True                        # a IA só respondeu, e a pergunta é a que a pessoa acabou de ler: volta a última linha dela
    told = [r.block for r in receipts if not (ask is not None and r.topic and r.topic == ask.topic)]     # o que a pergunta já conta não sai ao lado dela
    blocks = list(dict.fromkeys((*told, *house)))       # cada recibo sai uma vez
    # A pergunta do que falta: sai se a IA calou; se a IA falou, sai só quando algo mudou neste turno, ela não perguntou nada
    # e a última mensagem ainda não a trazia. Se a IA perguntou, a da casa espera.
    waits = root.ask is not None        # o resumo que espera a vez dele: a casa diz que ainda não registrou
    # A casa sempre fecha com o que falta, menos quando algo mudou de verdade neste turno e a mensagem anterior já terminou com
    # essa mesma pergunta. O recibo que diz que nada mudou não conta como mudança. Se a IA perguntou, a da casa espera.
    changed = any(r.state == "applied" and r.moved for r in receipts)
    asked_before = bool(root.missing) and conv.shown.rstrip().endswith(root.missing)
    spared = changed and asked_before
    missing = root.missing if ask is None and (waits or ("?" not in "".join(kept) and not spared)) else ""
    # A ordem da mensagem: a loja conta, a IA fala, a loja pergunta. A frase da casa sai no lugar da fala da IA; se a fala
    # passou inteira na conferência, ela sai, e a frase da casa vem depois dela.
    # A recusa da oferta fechada fala com a pessoa enquanto a mesa traz aquele motivo: se ele sumiu ou virou outro, fica só para a IA.
    final = {o.ref: o for o in table().offers}
    holds = [reason for ref, reason in reasons if ref in final and not final[ref].enabled and final[ref].reason == reason]
    tells = [(reason, reason) for reason in dict.fromkeys(holds)] + [(b.text, b.read) for b in blocks]
    asks = ([(missing, missing)] if missing else []) + ([(ask.block.text.split("\n")[-1], ask.block.read.split("\n")[-1]) if short else (ask.block.text, ask.block.read)] if ask is not None else [])
    speech = [(" ".join(kept), " ".join(kept))] if kept else []
    after = [(b.text, b.read) for b in dict.fromkeys(consulted) if b not in blocks]
    why = [name for name, bad in (("sem fala", not spoke), ("sem destino", stray),
                                  ("incerto", any(r.state == "unknown" for r in receipts)), ("vazia", not (tells or speech or after or asks))) if bad]
    body = tells + speech + ([(profile.fallback, profile.fallback)] if why else []) + after + asks
    out = Out(tuple(text for text, _ in body), "\n".join(read for _, read in body), ask)
    record = TurnRecord(at=start, steps=tuple(steps), acts=tuple(acts), cut=tuple(cut), reasons=tuple(why))
    shelf.save(conv.rev, ids, out, record)                                              # T8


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


