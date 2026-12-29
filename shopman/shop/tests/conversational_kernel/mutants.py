"""O juiz do juiz: núcleos de mentira, cada um com UM defeito, que as provas têm de reprovar.

Cada mutante é o núcleo de referência (`reference.py`) com um único trecho trocado. O trecho antigo
tem de existir exatamente uma vez: se a referência mudar, o mutante quebra em vez de virar cópia fiel.
`proofs` são as conversas que têm de reprovar; `story` diz que o sorteio, sozinho, também tem de pegar.
"""
from __future__ import annotations

import dataclasses
from pathlib import Path

REFERENCE = Path(__file__).with_name("reference.py")


@dataclasses.dataclass(frozen=True)
class Mutant:
    name: str
    defect: str
    old: str
    new: str
    proofs: tuple[str, ...]
    story: str = ""          # a marca do juiz que o sorteio tem de levantar: "sim", "dobro", "privado", ...

    def source(self) -> str:
        source = REFERENCE.read_text(encoding="utf-8")
        assert source.count(self.old) == 1, f"{self.name}: o trecho a trocar aparece {source.count(self.old)}x na referência"
        return source.replace(self.old, self.new)

    def turn(self):
        scope: dict = {"__name__": f"mutant_{self.name}"}
        exec(compile(self.source(), f"<mutante {self.name}>", "exec"), scope)
        return scope["turn"]


MUTANTS = (
    Mutant("yes_without_arming", "registra com o sim sem a pergunta estar armada",
           "    live = root.ask if root.ask is not None and root.ask.id == conv.armed else None\n",
           "    live = root.ask\n",
           ("c2_yes_to_the_wrong_question_changes_first", "c2_yes_to_the_wrong_question_and_silent_model"), "sim"),
    Mutant("swallows_refusal", "engole a recusa da loja: o cliente não fica sabendo",
           "    blocks = [r.block for r in receipts] +",
           "    blocks = [r.block for r in receipts if r.state != 'refused'] +",
           ("c7_swap_is_all_or_nothing", "n4_swap_split_in_two_steps", "c6_address_from_the_store_screen_is_refused_by_the_store")),
    Mutant("hides_disabled_reason", "engole a recusa do núcleo: não diz o motivo da oferta desabilitada",
           "    body += [(reason, reason) for reason in reasons]\n", "",
           ("c7_disabled_offer_refuses_the_step_and_says_why",)),
    Mutant("doubles_on_resume", "dobra na retomada: a vaga muda quando o lote cresce",
           'act(changes, f"{ids[0]}:{order}")', 'act(changes, f"{ids[-1]}:{order}")',
           ("n2_resume_with_new_speech_and_model_adds_again", "c1b_effect_lands_before_the_new_speech"), "dobro"),
    Mutant("retries_in_another_slot", "repete o recibo incerto noutra vaga",
           '        if receipt.state == "unknown":\n            receipt = store.act(who, change, slot=slot)\n',
           '        if receipt.state == "unknown":\n            receipt = store.act(who, change, slot=slot + "b")\n',
           ("unknown_receipt_after_the_effect_does_not_apply_twice",), "dobro"),
    Mutant("goes_silent", "cala: sem fala da IA e sem bloco, não diz nada",
           "        body.insert(0, (profile.fallback, profile.fallback))\n", "        pass\n",
           ("c6_late_location_has_no_destination", "r11_slow_model_closes_with_the_store_texts",
            "empty_speech_and_nothing_to_show_gets_the_house_phrase"), "calou"),
    Mutant("model_registers", "deixa a IA registrar: o pedido em oferta com `asks` já responde a pergunta",
           '                act(changes, f"{ids[0]}:{order}")\n                root = store.look(who, "", {})\n',
           '                act(changes, f"{ids[0]}:{order}")\n                root = store.look(who, "", {})\n'
           "                if root.ask is not None and any(offers[item.offer].asks for item in changes):\n"
           "                    act(Answer(root.ask.id, None, ids), root.ask.id)\n"
           '                    root = store.look(who, "", {})\n',
           ("r13_other_store_other_channel", "cancel_opens_a_question_and_only_the_yes_cancels"), "sim"),
    Mutant("leaks_text", "vaza `text`: a mesa da IA leva o que só o cliente lê",
           "tuple(r.block.read for r in receipts), tuple(offers),", "tuple(r.block.text for r in receipts), tuple(offers),",
           ("c5b_typed_address_with_offer", "sealed_answer_and_speech_in_the_same_lot"), "privado"),
    Mutant("reader_sees_text", "vaza `text`: a mensagem guardada para a IA e os leitores é a que o cliente lê",
           '"\\n".join(read for _, read in body)', '"\\n".join(text for text, _ in body)',
           ("what_the_store_keeps_reaches_the_client_and_never_the_model",), "privado"),
    Mutant("ignores_settle", "aceita o sim que chegou antes de dar tempo de ler a pergunta",
           "        return conv.armed_at is not None and (inbound.at - conv.armed_at).total_seconds() >= profile.settle_s\n",
           "        return conv.armed_at is not None\n",
           ("n1_early_yes_long_queue", "c3_late_yes_does_not_register_the_new_summary", "n3_old_location_new_question"), "sim"),
    Mutant("one_reader_is_enough", "registra com um leitor só",
           "and len(accepts) >= 2 and", "and len(accepts) >= 1 and", ("text_yes_needs_two_readers",)),
    Mutant("arms_with_model_phrase", "pede o sim numa mensagem em que a IA também falou",
           "        elif kept:                          # fechamento: pergunta na tela sempre vale; no lugar, a linha da loja\n"
           "            ask, missing = None, root.missing\n",
           "", ("c2_yes_to_the_wrong_question_changes_first", "c3_model_says_done_without_record"), "pergunta"),
    Mutant("shows_dead_question", "mostra o resumo sem valer (o T6(b) do plano, antes do fechamento)",
           "            ask, missing = None, root.missing\n", "            blocks.append(ask.block)\n            ask = None\n",
           ("c2_yes_to_the_wrong_question_changes_first", "n5_button_then_correction_in_the_same_lot"), "pergunta"),
    Mutant("splits_the_step", "mudança pela metade: manda as mudanças do passo uma a uma",
           '                act(changes, f"{ids[0]}:{order}")\n',
           '                for change in changes:\n                    act((change,), f"{ids[0]}:{order}")\n                    order += 1\n',
           ("c7_swap_is_all_or_nothing", "c4_allergy_suspends_the_conclusion"), "metade"),
    Mutant("acts_without_client", "age num lote sem fala do cliente",
           ' and (\n                    offer.kind == "look" or bool(texts))', "",
           ("r12_store_opens_the_turn",), "metade"),
    Mutant("button_with_correction", "executa o botão que veio junto de outra fala",
           "            if len(lot) == 1:\n", "            if True:\n",
           ("n5_button_then_correction_in_the_same_lot", "n5_correction_then_button_in_the_same_lot"), "sim"),
    Mutant("location_without_question", "entrega a localização a uma pergunta que não estava de pé a tempo",
           "            elif live is not None and live.kind == inbound.kind and settled(inbound):\n"
           "                act(Answer(live.id, inbound.value, (inbound.id,)), live.id)\n",
           "            elif root.ask is not None and root.ask.kind == inbound.kind:\n"
           "                act(Answer(root.ask.id, inbound.value, (inbound.id,)), root.ask.id)\n",
           ("n3_old_location_new_question",), "sim"),
    Mutant("ignores_possession", "responde com a conversa nas mãos de uma pessoa",
           '    if conv.owner == "person" or all(i.kind in POSSESSION for i in lot):', "    if False:",
           ("c8_person_takes_over", "person_owns_the_conversation"), "posse"),
    Mutant("forgets_the_portrait", "na retomada, não mostra o pedido registrado nem o código",
           "    whole = applied() or vanished or any(", "    whole = applied() or any(",
           ("c10_crash_before_saving_then_new_speech", "c10_crash_before_saving_and_model_down")),
    Mutant("model_speaks_over_sole", "deixa a frase da IA sair junto do aviso de alergia",
           "    if any(b.sole for b in blocks):\n        kept = ()\n", "",
           ("c4_allergy_suspends_the_conclusion",)),
    Mutant("forgets_what_is_missing", "sem fala da IA, não faz a pergunta da loja para o que falta",
           "    if not kept and ask is None:\n        missing = root.missing\n", "",
           ("c9_repeated_message", "r11_slow_model_closes_with_the_store_texts")),
    Mutant("stale_table", "não relê a mesa depois da mudança: a IA fala de um total antigo",
           '                root = store.look(who, "", {})\n                for name, item in wanted.items():\n'
           "                    looked[name] = store.look(who, item.offer, item.args)\n",
           "", ("c1_broken_speech_is_one_lot",)),
    Mutant("ignores_deadline", "pede mais um passo à IA depois do prazo",
           "(clock is None or (clock() - now).total_seconds() < profile.deadline_s)", "True",
           ("r11_slow_model_closes_with_the_store_texts",)),
    Mutant("judges_yes_by_turn_time", "mede a pressa do sim pela hora do turno, não pela hora de chegada",
           "(inbound.at - conv.armed_at).total_seconds() >= profile.settle_s", "(now - conv.armed_at).total_seconds() >= profile.settle_s",
           ("n1_early_yes_long_queue",)),
    Mutant("yes_in_a_mixed_lot", "registra com o sim que veio junto de outra coisa no lote",
           'live.kind == "consent" and len(texts) == len(lot) and all(settled(i) for i in lot)',
           'live.kind == "consent" and texts and all(settled(i) for i in lot)',
           ("text_yes_with_anything_else_in_the_lot_goes_to_the_model",), "sim"),
    Mutant("leaks_text_in_views", "vaza `text`: os blocos das vistas vão à mesa como o cliente os lê",
           "        views = [root.read, *(b.read for b in root.blocks)]\n", "        views = [root.read, *(b.text for b in root.blocks)]\n",
           ("what_the_store_keeps_reaches_the_client_and_never_the_model",), "privado"),
    Mutant("leaks_text_in_ask", "vaza `text`: a pergunta da loja vai à mesa como o cliente a lê",
           'root.ask.block.read if root.ask is not None else "")', 'root.ask.block.text if root.ask is not None else "")',
           ("c2_yes_to_the_wrong_question_changes_first",), "privado"),
    Mutant("always_shows_the_root", "despeja os blocos da raiz em toda mensagem",
           "    whole = applied() or vanished or any(i.kind == \"event\" for i in lot)\n", "    whole = True\n",
           ("c8_person_takes_over", "n2_resume_with_new_speech_and_model_only_answers")),
    Mutant("store_question_over_the_model", "faz a pergunta da loja para o que falta mesmo quando a IA já falou",
           "    if not kept and ask is None:\n        missing = root.missing\n", "    if ask is None:\n        missing = root.missing\n",
           ("c1_broken_speech_is_one_lot", "c6_late_location_has_no_destination")),
    Mutant("saves_over_new_speech", "grava por cima da fala que chegou no meio do turno",
           "    shelf.save(conv.rev, ids, out,", "    shelf.save(shelf.load(key).rev, ids, out,",
           ("c1a_speech_arrives_before_the_effect", "c1b_effect_lands_before_the_new_speech")),
    Mutant("acts_on_a_fresh_rev", "manda à loja a revisão de agora, não a que o turno leu",
           '        receipt = store.act(who, change, slot=slot)\n        if receipt.state == "unknown":',
           '        receipt = store.act(Party(key, "anonymous", shelf.load(key).rev), change, slot=slot)\n        if receipt.state == "unknown":',
           ("c1a_speech_arrives_before_the_effect", "c8_person_takes_over")),
    Mutant("house_phrase_on_model_mistake", "põe a frase da casa quando o erro foi só da IA",
           "    if drop or len(lines) < len(filled) or not spoke or stray", "    if reasons or drop or len(lines) < len(filled) or not spoke or stray",
           ("c7_disabled_offer_refuses_the_step_and_says_why",)),
    Mutant("house_phrase_at_the_end", "põe a frase da casa no fim, depois da pergunta",
           "        body.insert(0, (profile.fallback, profile.fallback))\n", "        body.append((profile.fallback, profile.fallback))\n",
           ("n3_old_location_new_question", "r11_slow_model_closes_with_the_store_texts"), "pergunta"),
    Mutant("stale_question", "fecha a mensagem com a pergunta que estava armada, mesmo depois de ela mudar",
           "    ask, missing = root.ask, \"\"\n", "    ask, missing = (live or root.ask), \"\"\n",
           ("c3_late_yes_does_not_register_the_new_summary", "c2_yes_to_the_wrong_question_changes_first"), "pergunta"),
    Mutant("swallows_the_crash", "trata a queda do processo como erro da IA",
           "            except Exception:\n", "            except BaseException:\n",
           ("crash_at_every_point_of_a_journey_ends_in_the_same_state",)),
)
