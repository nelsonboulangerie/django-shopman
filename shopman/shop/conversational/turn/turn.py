"""O turno: a IA vê a tela, escolhe ações da loja e escreve; o código executa, confere e fecha."""
from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import replace
from pathlib import Path

from . import check, confer
from .types import Action, Block, Choices, Line, Mind, Option, Outcome, Reply, Request, Scene, Shop

INSTRUCTION = (Path(__file__).parent / "instruction.md").read_text(encoding="utf-8")
MAX_CALLS = 3
READS = 2  # quantas vezes se tenta ler o que o texto afirma
MAX_ACTIONS = 8
RECENT = 12  # falas cujos números a casa pode repetir
HISTORY = 8000  # letras de conversa que a IA lê; acima disto, o começo sai
SPEECH = 2000  # letras de uma fala só; acima disto, o meio sai
#: Quem age não é quem diz que o cliente aceitou: outra leitura, que só vê o que foi mostrado e o que ele escreveu.
ACCEPT = (Path(__file__).parent / "accept.md").read_text(encoding="utf-8").strip()

Result = tuple[str, dict, Outcome]


def _action_line(action: Action) -> str:
    args = [f'"{name}"{"" if arg.required else "?"}: {"|".join(arg.values) or arg.what or arg.kind}' for name, arg in action.args.items()]
    asks = " (só depois do sim do cliente à proposta)" if action.confirm else ""
    return f'- `{action.name}` {{{", ".join(args)}}}: {action.what}{asks}'


def system_text(shop: Shop) -> str:
    actions = "\n".join(_action_line(action) for action in shop.actions())
    return f"{INSTRUCTION}\n\n# Ações\n\n{actions}\n\n{shop.shelf()}\n\n# A casa\n\n{shop.voice()}"  # a voz é o que se lê por último


def _house_text(results: list[Result]) -> tuple[list[str], list[Block]]:
    """O que o código diz nesta mensagem: os textos da casa e os recibos, cada um como ficou por último."""
    said = {call["do"]: o.verbatim for _, call, o in results if o.verbatim}
    blocks: dict[str, Block] = {}
    for _, _, outcome in results:
        for block in outcome.blocks:
            blocks.pop(block.kind, None)
            blocks[block.kind] = block
    if any(o.handoff for _, _, o in results):  # a conversa saiu daqui: nada mais espera um sim
        blocks = {kind: block for kind, block in blocks.items() if not block.asks}
    if any(block.asks for block in blocks.values()):
        blocks.pop("cart", None)  # o resumo já mostra a sacola
    return list(said.values()), list(blocks.values())


def _quoted(text: str) -> str:
    """O que o cliente escreveu, entre aspas e numa linha só: é dado, e não consegue imitar a tela nem a casa."""
    text = text if len(text) <= SPEECH else f"{text[:SPEECH * 3 // 4]} (...) {text[-SPEECH // 4:]}"
    return json.dumps(text, ensure_ascii=False)


def accept_text(shown: str, last: str, said: str) -> str:
    """O que lê quem só diz se ele aceitou: o mostrado, a última mensagem da casa, se é outra, e a fala."""
    rows = [f"A casa mostrou:\n{json.dumps(shown, ensure_ascii=False)}"]
    if shown.strip() != last.strip():
        rows.append(f"A última mensagem inteira da casa, antes de ele escrever, foi:\n{json.dumps(last, ensure_ascii=False)}")
    return "\n\n".join([*rows, f"O cliente escreveu:\n{_quoted(said)}"])


def _talk(lines: list[Line]) -> str:
    """A conversa inteira, na ordem. O que passa do teto sai pelo começo, por falas inteiras."""
    rows = [f"Cliente: {_quoted(line.text)}" if line.who == "customer" else f"Casa: {line.text}" for line in lines]
    while len(rows) > 1 and sum(map(len, rows)) > HISTORY:
        rows.pop(0)
    return "\n".join([*(["(o começo da conversa não está aqui)"] if len(rows) < len(lines) else []), *rows])


def user_text(shop: Shop, scene: Scene, lines: list[Line], memory: dict, offered: dict | None, results: list[Result],
              problems: list[str], last_call: bool, standing: dict) -> str:
    text = f"# Conversa\n\n{_talk(lines)}\n\n# Tela agora\n\n{scene.text}\n"
    if memory.get("shown"):
        rows = "; ".join(f'{n}. {shop.as_read(o["label"])} [{o["ref"]}]' for n, o in enumerate(memory["shown"], 1))
        text += f"\nOpções que a casa mostrou na última mensagem: {rows}\n"
    if offered:
        shown = {key: value for key, value in offered.items() if key != "proof"}  # a prova do resumo é da loja: a IA não a lê
        text += f'\nProposta no ar (um "sim" do cliente aceita isto): {json.dumps(shown, ensure_ascii=False)}\n'
    for name, seen in standing.items():
        if not offered or offered["do"] != name:
            text += (f"\nMostrado antes e ainda de pé (`{name}`, se é isso que ele confirma agora, e não a última pergunta): "
                     f"{json.dumps(seen['by'], ensure_ascii=False)}\n")
    text += f"\nResponda à última fala do cliente: {_quoted(lines[-1].text)}\n"
    if results:
        rows = [f'{ref} {json.dumps(call, ensure_ascii=False)}: {"feito" if outcome.ok else "NÃO feito"}. {outcome.says} '
                f'{json.dumps(outcome.facts, ensure_ascii=False) if outcome.facts else ""}'.strip()
                for ref, call, outcome in results]
        text += "\n# O que as ações deste turno deram\n\n" + "\n".join(rows) + "\n"
        verbatim, blocks = _house_text(results)
        before = [*(block.read or block.text for block in blocks if not block.alone and not block.asks), *verbatim]
        after = [block.read or block.text for block in blocks if block.asks and not block.alone]
        after += [f"(numa mensagem separada, depois desta) {block.read or block.text}" for block in blocks if block.alone]
        if before or after:
            rows = [*before, "[aqui entra o seu `say`]", *after]
            text += ("\n# A mensagem que o cliente vai receber agora, já com o que o sistema escreve\n\n"
                     + "\n\n".join(rows) + "\n\n"
                     "Escreva em `say` só o que falta a ela, sem repetir nem anunciar o que já está ali. Se não falta nada, `say` vazio.\n")
    if problems:
        text += "\n# Corrija a resposta anterior, e mande-a inteira de novo\n\n" + "\n".join(f"- {p}" for p in problems) + "\n"
    text += "\nÉ a última resposta deste turno: se ainda falta fazer algo, vai com `enough`, já com o que dizer.\n" if last_call else ""
    return text + "\nResponda com o JSON, com `say` do jeito que a casa escreve."


def _parse(raw: str) -> dict:
    found = json.loads(raw[max(raw.find("{"), 0):raw.rfind("}") + 1] or "null")
    calls = [*(found.get("actions") or []), found.get("offer") or {"do": ""}] if isinstance(found, dict) else [None]
    if not all(isinstance(call, dict) and isinstance(call.get("do"), str) for call in calls):
        raise ValueError("fora do formato")
    return found


def _phrases(say) -> list[str]:
    """O texto da mensagem, frase a frase: a conferência é de cada uma."""
    found = [part.get("text") if isinstance(part, dict) else part for part in (say if isinstance(say, list) else [say])]
    return [phrase for text in found if isinstance(text, str) for phrase in re.split(r"(?<=[.!?])\s+|\n+", text.strip()) if phrase]


def _choices(show, scene: Scene) -> Choices | None:
    show = show[0] if isinstance(show, list) and len(show) == 1 and isinstance(show[0], str) and show[0] in scene.choices else show
    if isinstance(show, str) and show in scene.choices:
        found = scene.choices[show]
    elif isinstance(show, list):
        refs = [ref for ref in show if isinstance(ref, str) and scene.facts.get(ref, {}).get("name")]
        found = Choices("items", "", tuple(Option(ref, scene.facts[ref]["name"]) for ref in refs))
    else:
        return None
    return (replace(found, options=found.options[:1]) if found.more else found) if found.options else None


def _seen(outcome: Outcome) -> str:
    """O retrato do que o cliente viu: a impressão digital do próprio texto que terminou na pergunta."""
    return hashlib.sha256("\n".join(b.text for b in outcome.blocks if b.asks).encode()).hexdigest()


def _waits(action: Action, results: list[Result]) -> bool:
    """Uma coisa pedida antes desta não deu: esta espera, para o cliente não aceitar sem saber."""
    latest = {done["do"]: outcome.ok for _, done, outcome in results if "do" in done}
    return not all(latest.get(name, True) for name in action.after)


def _confirm(action: Action, call: dict, shop: Shop, scene: Scene, standing: dict, results: list[Result], accepts) -> tuple[dict, Outcome]:
    """O sim do cliente. Vale para o que ele viu, enquanto continuar igual, não importa o que se falou no meio, e quem o lê não é quem age.

    Mudou, nada foi mostrado, ou há dúvida: em vez de recusar, mostra como está agora, e o sim fica para a próxima mensagem.
    """
    seen = standing.get(action.name)
    known = {**seen["by"], **seen["offer"]} if seen else {}
    if any(known.get(key, value) != value for key, value in call.items() if key != "do"):
        seen = None  # ele fala de outra coisa, não da que está de pé
    takes = next(a.args for a in shop.actions() if a.name == action.preview)
    if not seen and any(arg.required and name not in call for name, arg in takes.items()):
        return call, Outcome(False, says="Nada que ele viu espera um sim. Mostre (a prévia, ou a proposta em `offer`) e pergunte.", internal=True)
    done, now = (seen["by"], shop.run(action.preview, seen["again"])) if seen and seen.get("again") else _run(seen["by"] if seen else {"do": action.preview, **{k: v for k, v in call.items() if k in takes}}, shop, scene, {}, results, accepts)
    answer = accepts(seen) if seen and now.ok and _seen(now) == seen["seen"] else ""
    if answer == "recusa":
        return call, Outcome(False, says="Ele não aceitou isto agora. Não faça nem insista: responda ao que ele escreveu.", internal=True)
    if answer != "aceita":
        return done, now
    del standing[action.name]
    given = {key: value for key, value in seen["offer"].items() if key != "proof"}
    proof = {"proof": now.offer["proof"]} if "proof" in now.offer else {}  # o texto é o mesmo que ele viu; a prova é a desta leitura
    made = shop.run(action.name, {key: value for key, value in {**given, **proof}.items() if key != "do"})
    return seen["by"] if made.offer else given, made  # mudou enquanto se lia o sim: a loja mostrou de novo, e isso é a prévia


def _given(action: Action, call: dict, shop: Shop) -> dict:
    """Os argumentos da ação. A quantidade pode vir como referência ao número que o cliente escreveu ("1.200" é mil e duzentos)."""
    found = {key: value for key, value in call.items() if key != "do"}
    for name in (name for name, value in found.items() if name in action.args and action.args[name].kind == "quantity" and isinstance(value, str)):
        if (number := re.sub(r"\.(?=\d{3}\b)", "", shop.as_written(found[name]).strip())).isdecimal():
            found[name] = int(number)
    return found


def _run(call: dict, shop: Shop, scene: Scene, standing: dict, results: list[Result], accepts) -> tuple[dict, Outcome]:
    """Uma ação pedida pela IA. O que não está no catálogo, na tela ou no que o cliente viu não acontece."""
    action = next((a for a in shop.actions() if a.name == call.get("do")), None)
    if action is None:
        return call, Outcome(False, says="Esta ação não existe.", internal=True)
    if action.confirm:
        return _confirm(action, call, shop, scene, standing, results, accepts)
    if any(done.get("do") == action.name and not o.ok and any(b.asks for b in o.blocks) for _, done, o in results):
        return call, Outcome(False, says="A casa já perguntou isto a ele: espere a resposta, e trate só do resto.", internal=True)
    given = _given(action, call, shop)
    problems = check.arguments(action, given, scene.facts, scene.choices)
    if problems:
        return call, Outcome(False, says="Pedido incompleto: " + "; ".join(problems) + ".", internal=True)
    given = {key: shop.as_written(value) if isinstance(value, str) else value for key, value in given.items()}
    lost = any(check.HIDDEN.search(value) for value in given.values() if isinstance(value, str))  # marca que a loja não sabe a qual trecho se refere
    return call, lost and shop.unclear(action.name, given) or shop.run(action.name, given)


def _offer(offer, shop: Shop, scene: Scene, standing: dict, results: list[Result]) -> tuple[dict | None, str]:
    """A proposta que a mensagem faz, se vale: ``(proposta, problema)``."""
    if not offer:
        return None, ""
    action = next((a for a in shop.actions() if isinstance(offer, dict) and a.name == offer.get("do")), None)
    if action is None:
        return None, "proposta que não vale: a ação proposta não existe"
    if any(outcome.offer and outcome.offer["do"] == action.name for _, _, outcome in results):
        return None, ""  # o texto da casa já faz esta proposta
    if action.preview:
        return (standing.get(action.name) or {}).get("offer"), ""  # vale a que ele viu
    given = _given(action, {k: v for k, v in offer.items() if v not in (None, "")}, shop)
    wrong = check.arguments(action, given, scene.facts, scene.choices)
    reason = "; ".join(wrong) or shop.refuses(action.name, given, scene)
    return (None, f"proposta que não vale: {reason}") if reason else ({"do": action.name, **given}, "")


def turn(lines: list[Line], shop: Shop, mind: Mind, memory: dict | None = None) -> Reply:
    """A resposta a uma fala. Erro nosso não vira silêncio: o cliente lê o que já foi feito, e uma pessoa assume."""
    results: list[Result] = []
    made: list[Outcome] = []
    fell: list[Exception] = []
    trace: dict = {"calls": [], "problems": [], "actions": []}  # o caminho até a resposta, escrito enquanto ela se faz

    def asked(request: Request) -> str:
        try:
            return mind(request)
        except Exception as failure:
            fell.append(failure)
            raise

    try:
        return _turn(lines, shop, asked, memory, results, made, trace)
    except Exception as failure:
        if failure in fell and not made:
            raise  # a IA caiu e nada aconteceu: quem hospeda tenta de novo ou passa à equipe
        person = shop.run("call_person", {"reason": "o atendimento parou no meio desta mensagem"})
        verbatim, blocks = _house_text([*results, ("", {"do": "call_person"}, person)])
        return Reply(parts=[o.says for o in made if o.says and not (o.verbatim or o.blocks or o.internal)], house=verbatim, blocks=blocks, handoff=person.handoff,
                     unfinished=_told(made), trace=trace | {"fallback": "person", "failure": repr(failure)[:300]})


def _told(made: list[Outcome]) -> str:
    return " ".join(o.says or "Feito." for o in made)


def _turn(lines: list[Line], shop: Shop, mind: Mind, memory: dict | None, results: list[Result], made: list[Outcome], trace: dict) -> Reply:
    memory = dict(memory or {})
    said = " ".join(line.text for line in lines[-RECENT:] if line.who == "customer")
    offered, standing = memory.get("offer"), {name: seen for name, seen in (memory.get("standing") or {}).items() if seen.get("read")}
    awaited = set(standing)  # o que ele já tinha visto, à espera do sim
    catalog = {action.name: action for action in shop.actions()}
    previews = {action.preview for action in catalog.values() if action.preview}
    problems: list[str] = []
    parts, show, offer, closed, reread = [], None, None, False, ""  # ``closed``: a IA terminou a resposta
    scene = shop.scene()
    if shop.answer(lines[-1].text) == "no":
        awaited.clear()  # acabou de dizer que não: a pergunta não se repete

    def note(call: dict, outcome: Outcome) -> None:
        results.append((f"R{len(results) + 1}", call, outcome))
        if outcome.ok and not catalog[call["do"]].reads:
            made.append(outcome)  # já aconteceu na loja: a IA pode cair, isto não se desfaz nem se cala
        trace["actions"].append({"ref": results[-1][0], "call": call, "ok": outcome.ok, "says": outcome.says})

    def read_yes(shown: str, before: str) -> str:
        """Ele aceitou ``shown``, que saiu na mensagem ``before``? ``aceita``, ``recusa`` ou qualquer outra coisa, que é dúvida."""
        user = accept_text(shown, before, lines[-1].text)
        try:
            raw = mind(Request(ACCEPT, user, "accept")) or ""
        except Exception:  # noqa: BLE001 - sem esta leitura é dúvida, e quem perguntou decide o que ela vale
            logging.getLogger(__name__).exception("turno: a leitura do sim falhou")
            raw = ""
        trace["calls"].append({"purpose": "accept", "system": len(ACCEPT), "user": len(user), "answer": len(raw)})
        return raw.strip().strip('."').lower()

    def accepts(seen: dict) -> str:
        """``aceita``, ``recusa`` ou qualquer outra coisa, que é dúvida."""
        if plain := shop.answer(lines[-1].text):  # só sim ou só não: vale para a pergunta que fechou a última mensagem, e para nenhuma outra
            return {"yes": "aceita", "no": "recusa"}[plain] if memory.get("asked") == seen["offer"]["do"] else "duvida"
        found = read_yes(seen["read"], next((line.text for line in reversed(lines[:-1]) if line.who == "house"), ""))
        if found == "recusa":
            awaited.clear()
        return found

    def unbacked(text: str, done: set[str]) -> tuple[dict[str, str], list[str] | None]:
        """O que o texto afirma e a loja não sustenta. A leitura que cai ou vem torta se repete uma vez; caiu de novo, o texto não sai: vem o que a casa diz no lugar."""
        ask = confer.request(shop.topics, lines[-1].text, shop.as_read(text), {ref for ref, fields in scene.facts.items() if "state" in fields})
        truth = shop.truth(done, *check.subjects(text, lines[-1].text, scene.facts), text)
        for _ in range(READS):
            raw = ""
            try:
                raw = mind(ask) or ""
                return confer.denied(raw, shop.topics, truth), None
            except (ValueError, TypeError, AttributeError, OSError) as failure:
                fell = type(failure).__name__
            finally:
                trace["calls"].append({"purpose": "confer", "system": len(ask.system), "user": len(ask.user), "answer": len(raw)})
        trace["confer"] = fell
        told = made or any(_house_text(results)) or any(not o.ok and o.says and not o.internal for _, _, o in results)
        return {}, [] if told else shop.unread(truth)  # o que a casa já tem a dizer nesta mensagem basta

    def closing() -> dict | None:
        """O resumo que falta mostrar: a sacola está completa, ele ainda não o viu como está, e nada mais nesta mensagem espera resposta."""
        call, outcomes = shop.due(), [(call["do"], o) for _, call, o in results if "do" in call]
        name = next((a for a in catalog.values() if call and a.preview == call["do"]), None)
        changed = name and any(o.ok and do in name.after for do, o in outcomes)
        busy = any(o.offer or o.handoff for _, o in outcomes) or name and _waits(name, results)
        return call if name and (name.name not in standing or changed) and not busy else None

    def house_duty() -> None:
        """O que a casa faz por esta fala e a IA não fez."""
        for call in shop.always():
            if not any(done["do"] == call["do"] and outcome.ok for _, done, outcome in results if "do" in done):
                note(call, shop.run(call["do"], {key: value for key, value in call.items() if key != "do"}))

    if promise := shop.promised():  # a casa cumpre o que escreveu, sem esperar a IA pedir; ele responde à oferta, e não ao resto da mensagem
        text, call, doubt = promise
        if not text or (found := read_yes(text, text)) == "aceita" or doubt and found != "recusa":
            note(call, shop.run(call["do"], {key: value for key, value in call.items() if key != "do"}))
    try:
        left = MAX_CALLS
        while left:
            left -= 1
            last = not left
            user = user_text(shop, scene, lines, memory, offered, results, problems, last, standing)
            system = system_text(shop)  # o mesmo texto, a não ser que uma ação tenha mudado o cardápio
            raw = mind(Request(system, user)) or ""
            trace["calls"].append({"system": len(system), "user": len(user), "answer": len(raw)})
            try:
                answer, problems = _parse(raw), []
            except (ValueError, TypeError, RecursionError):
                answer, problems = {}, ["a resposta não é um JSON no formato pedido"]
            calls = [{k: v for k, v in c.items() if v not in (None, "")} for c in answer.get("actions") or [] if isinstance(c, dict)][:MAX_ACTIONS]
            asked, before = {call.get("do") for call in calls}, len(results)
            if not (problems or last or reread) and (reread := shop.unheard(asked)):
                problems = [reread]
            if problems:
                trace["problems"].append(problems)
                continue
            # O sim e a prévia dele na mesma resposta são uma coisa só: com prévia de pé, o sim a refaz; sem, ela pergunta.
            calls = [c for c in calls if not any(standing[name]["by"] == c for name in asked & set(standing))
                     and not (c.get("do") in catalog and catalog[c["do"]].preview in asked and c["do"] not in standing)]
            late = [c for c in calls if c.get("do") in catalog and (asked | {duty["do"] for duty in shop.always()}) & set(catalog[c["do"]].after)]
            for group in ([c for c in calls if c not in late], late):
                for call in group:
                    action = catalog.get(call.get("do"))
                    if action and _waits(action, results if action.confirm else results[before:]):
                        note(call, Outcome(False, says="Outra coisa que ele pediu não deu certo: resolva com ele antes desta.", internal=True))
                    elif call.get("do") in previews and any(block.asks for _, made, o in results[before:] if made.get("do") != call["do"] for block in o.blocks):
                        note(call, Outcome(False, says="A mensagem já termina em uma pergunta: esta fica para depois da resposta dele. Diga isso.", internal=True))
                    else:
                        note(*_run(call, shop, scene, standing, results, accepts))
                house_duty()
            swapped = ({call.get("do") for _, call, _ in results[before:]} - asked) & previews  # pediu o sim, e saiu a pergunta: o que escreveu contava com o sim
            answer["say"] = None if swapped and last else answer.get("say")
            if (answer.get("enough") is True or last or not calls) and (call := closing()):
                note(call, shop.run(call["do"], {}))  # nada falta: a casa mostra e pergunta, sem pedir licença
            if len(results) > before:
                offered, parts, show, offer = None, [], None, None  # a proposta de uma pergunta vale uma vez
                scene = shop.scene()  # a tela como ficou, com os resultados citáveis como fatos
                scene.facts.update({ref: {k: str(v) for k, v in outcome.facts.items()} for ref, _, outcome in results})
                fresh = [outcome for _, _, outcome in results[before:]]
                asks = any(block.asks for outcome in fresh for block in outcome.blocks)  # a casa já mostra e pergunta
                if not all(o.ok or any(b.asks for b in o.blocks) for o in fresh) or not (answer.get("enough") is True or last or asks) or swapped and _phrases(answer.get("say")):
                    continue
                if not _phrases(answer.get("say")):
                    if any(o.blocks or o.verbatim for o in fresh):
                        closed = True
                        break
                    continue
            show = answer.get("show")
            about = scene.about | {ref: {v for given in call.values() for v in check._list(given)} for ref, call, _ in results}
            lists = {c.id: {str(n): o.label for n, o in enumerate(c.options)} for c in scene.choices.values()}
            said_parts = _phrases(answer.get("say"))
            passed = [o for _, _, o in results if o.handoff]
            said_parts = [part for part in said_parts if all(o.ok for o in passed) and not check.repeats(part, [b.text for b in _house_text(results)[1] if not b.asks])]  # parou no meio: só a casa fala
            parts, problems = check.message(said_parts, scene.facts, lists, about, said, lines[-1].text, answer.get("offer"))
            parts = [part for part in parts if part is not None]
            done = {call["do"] for _, call, o in results if o.ok and not o.offer and not catalog[call["do"]].reads}  # o que se fez: ver e perguntar não é fazer
            for n, part in enumerate(parts):
                parts[n], wrong = shop.edited(part, done)
                problems += wrong
            if any(part.endswith("?") for part in parts) and (passed or any(block.asks for block in _house_text(results)[1])):
                problems.append("a mensagem já termina na pergunta da casa, ou a conversa já é da equipe: responda sem perguntar")
            parts = [shop.as_written(part) for part in parts]
            problems += [f"não existe {ref}" for part in parts for ref in check.HIDDEN.findall(part)]
            if not said_parts and not any(_house_text(results)):
                problems.append("faltou escrever a resposta")
            offer, reason = _offer(answer.get("offer"), shop, scene, standing, results)
            if offer and memory.get("proposed") and any(offer["do"] in catalog[name].after for name in standing):
                reason = "você já ofereceu uma vez, e o resumo espera o sim: responda sem oferecer de novo"
            many = offer.get("quantity") if offer and not catalog[offer["do"]].preview else None  # a prévia já mostra a dela
            if many not in (None, 1) and str(many) not in check._numbers(" ".join(parts)) and not problems:
                reason = f"a pergunta não diz ao cliente que são {many}"  # o sim aceita o que ele leu
            problems += [reason] if reason else []
            wrong, instead = unbacked(" ".join(parts), done) if parts and not problems else ({}, None)
            if instead is not None:
                parts, show, offer = instead, None, None
            elif wrong:
                trace["denied"] = trace.get("denied", 0) + 1
                if trace["denied"] > 1 or last and trace["problems"]:  # insistiu: diz a loja, com a recusa desta fala ou o fato do assunto; sem nenhum, uma pessoa
                    parts, show, offer, trace["fallback"] = list(filter(None, dict.fromkeys(wrong.values()))), None, None, "facts"
                else:
                    problems = [f"o texto afirma, sobre {topic}, o que a loja não tem. " + (f"O que ela tem: {fact}" if fact else "Não diga; se importa para ele, pergunte à equipe") for topic, fact in wrong.items()]
            if not problems:
                closed = True
                break
            parts = []  # reprovada é reprovada inteira: nenhuma frase dela sobra
            trace["problems"].append(problems)
            left += last and len(trace["problems"]) - bool(reread) == 1  # a primeira reprovação veio na última: a IA reescreve uma vez
    except Exception as failure:  # a IA caiu, ou o que ela mandou derrubou o turno
        house_duty()
        if not made:
            raise
        parts, show, offer, trace["failure"] = [], None, None, type(failure).__name__
    house_duty()
    # Fecha: recibos, texto da casa, texto da IA, o que termina em pergunta, opções.
    outcomes = [outcome for _, _, outcome in results]
    verbatim, blocks = _house_text(results)
    handoff = next((o.handoff for o in outcomes if o.handoff), "")
    silent = not verbatim and (not blocks or "fallback" in trace)
    if not parts or not closed or "fallback" in trace:
        # Queda: o fato seco do domínio, a recusa inclusive; sem fato nenhum, uma pessoa.
        dry = {(call["do"], call.get("item")): o for _, call, o in results if not o.internal and not (o.ok and catalog[call["do"]].reads)}
        alone = silent or not closed and not any(block.asks for block in blocks)  # o resumo já conta tudo o que se fez
        told = {*verbatim, *(block.text for block in blocks)}  # o que já sai na mesma mensagem não se repete
        parts = [part for part in dict.fromkeys([*(o.says for o in dry.values() if not o.ok or alone and not (o.verbatim or o.blocks)), *parts]) if part and part not in told]
        before = next((line.text for line in reversed(lines[:-1]) if line.who == "house"), "")
        if parts and not verbatim and not blocks and all(part in before or shop.as_read(part) in before for part in parts):
            parts = []  # ele acabou de ler isto e perguntou de novo: repetir não responde, uma pessoa responde
        silent = silent and not parts
        trace["fallback"] = "person" if silent else "facts" if parts or not closed else ""
        if silent:
            outcome = shop.run("call_person", {"reason": "a conversa precisa de uma pessoa"})
            (verbatim, blocks), handoff = _house_text([*results, ("", {"do": "call_person"}, outcome)]), outcome.handoff
    choices = _choices(show, scene) if not handoff else None
    offer = next((o.offer for o in reversed(outcomes) if o.offer), None) or (offer if closed else None)  # a pergunta reprovada não saiu
    for _, call, outcome in results:
        for action in catalog.values():
            if not outcome.ok and call.get("do") in action.after:
                standing.pop(action.name, None)  # pediu uma mudança que não entrou: o que ele viu não é mais o que ele quer
            elif outcome.offer and outcome.offer["do"] == action.name and action.preview:
                standing[action.name] = {"offer": outcome.offer, "by": call, "again": outcome.again, "seen": _seen(outcome), "read": "\n".join(b.read or b.text for b in outcome.blocks if b.asks)}
    waiting = {name for name in awaited & set(standing) if not any(o.ok and call.get("do") in catalog[name].after for _, call, o in results)}  # mudou agora: não é o que ele viu
    single = len({o.offer["do"] for o in outcomes if o.offer}) == 1  # uma proposta só na mensagem: o "sim" é a ela, haja ou não texto da casa junto
    asked = next((o.offer["do"] for o in outcomes if o.offer and any(b.asks for b in o.blocks)), "") if single else ""
    if not (handoff or choices or offer or any(block.asks for block in blocks) or any(part.endswith("?") for part in parts)):
        asked = next((name for name in waiting if shop.still_open(name)), "")
        blocks += [Block("asks", left, asks=True)] if (left := shop.still_open(asked)) and not any(left in part for part in parts) else []
    settled = any(o.ok and call.get("do") in catalog and catalog[call["do"]].confirm for _, call, o in results)  # fechou: o próximo pedido começa do zero
    proposed = bool(offer and not catalog[offer["do"]].preview or memory.get("proposed") and not settled)
    left = {} if handoff else {"offer": offer, "standing": standing, "asked": asked, "proposed": proposed, "shown": [{"ref": o.ref, "label": o.label} for o in choices.options] if choices else []}
    return Reply(parts=parts, house=verbatim, choices=choices, blocks=blocks, handoff=handoff, memory=left, trace=trace,
                 unfinished="" if closed else _told(made))
