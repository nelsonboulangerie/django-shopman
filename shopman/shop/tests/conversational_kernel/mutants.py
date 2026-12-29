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


# o trecho da referência que manda as mudanças do passo à loja
S = '                if act(asked, f"{ids[0]}:{changes + 1}").state == "applied":\n                    changes += 1\n'

MUTANTS = (
    Mutant("yes_without_arming", "registra com o sim sem a pergunta estar armada",
           "    live = root.ask if root.ask is not None and root.ask.id == conv.armed else None\n",
           "    live = root.ask\n",
           ("c2_yes_to_the_wrong_question_changes_first", "second_question_is_answered_even_when_the_order_got_complete"), "sim"),
    Mutant("swallows_refusal", "engole a recusa da loja: o cliente não fica sabendo",
           "    blocks = [r.block for r in receipts] +",
           "    blocks = [r.block for r in receipts if r.state != 'refused'] +",
           ("c7_swap_is_all_or_nothing", "n4_swap_split_in_two_steps", "c6_address_from_the_store_screen_is_refused_by_the_store")),
    Mutant("hides_disabled_reason", "engole a recusa do núcleo: não diz o motivo da oferta desabilitada",
           "    body += [(reason, reason) for reason in reasons]\n", "",
           ("c7_disabled_offer_refuses_the_step_and_says_why",)),
    Mutant("slot_by_position", "vaga por posição: conta as mudanças deste turno, não as que já fizeram efeito",
           '    changes = sum(slot.startswith(f"{ids[0]}:") for slot in answered)', "    changes = 0",
           ("c1b_effect_lands_before_the_new_speech", "n2_limit_model_reads_the_receipt_and_adds_again_anyway"), "vaga"),
    Mutant("ignores_done", "ignora `done`: o que já fez efeito não volta para a mesa nem para a mensagem",
           "    receipts = [receipt for _slot, receipt in conv.done]", "    receipts = []",
           ("c9_crash_and_resume_do_not_add_again", "n2_resume_with_new_speech_shows_what_was_done",
            "resuming_is_the_same_as_not_having_crashed"), "dobro"),
    Mutant("sends_the_answer_again", "manda de novo a resposta que já fez efeito: o recibo sai duas vezes",
           "        if ask not in answered:\n            act(Answer(ask, value, evidence), ask)\n",
           "        act(Answer(ask, value, evidence), ask)\n",
           ("n3_location_taken_then_crash_resumes_by_the_armed_question",)),
    Mutant("retries_in_another_slot", "repete o recibo incerto noutra vaga",
           '        if receipt.state == "unknown":\n            receipt = store.act(who, change, slot=slot)\n',
           '        if receipt.state == "unknown":\n            receipt = store.act(who, change, slot=slot + "b")\n',
           ("unknown_receipt_after_the_effect_does_not_apply_twice",), "dobro"),
    Mutant("goes_silent", "cala: sem fala da IA e sem bloco, não diz nada",
           "        body.insert(0, (profile.fallback, profile.fallback))\n", "        pass\n",
           ("c6_late_location_has_no_destination", "r11_slow_model_closes_with_the_store_texts",
            "empty_speech_and_nothing_to_show_gets_the_house_phrase"), "calou"),
    Mutant("silence_is_a_failure", "trata o calar de propósito como falha da IA e põe a frase da casa",
           "                lines, spoke = step.lines, True\n", "                lines, spoke = step.lines, bool(step.lines)\n",
           ("c2_yes_to_the_wrong_question_and_silent_model", "n1_early_yes_long_queue", "c9_repeated_message")),
    Mutant("model_registers", "deixa a IA registrar: o pedido em oferta com `asks` já responde a pergunta",
           S + '                root = store.look(who, "", {})\n',
           S + '                root = store.look(who, "", {})\n'
           "                if root.ask is not None and any(offers[item.offer].asks for item in asked):\n"
           "                    act(Answer(root.ask.id, None, ids), root.ask.id)\n"
           '                    root = store.look(who, "", {})\n',
           ("r13_other_store_other_channel", "cancel_opens_a_question_and_only_the_yes_cancels"), "sim"),
    Mutant("leaks_text", "vaza `text`: a mesa da IA leva o que só o cliente lê",
           "tuple(r.block.read for r in receipts), tuple(offers),", "tuple(r.block.text for r in receipts), tuple(offers),",
           ("c5b_typed_address_with_offer", "sealed_answer_and_speech_in_the_same_lot"), "privado"),
    Mutant("leaks_text_in_views", "vaza `text`: os blocos das vistas vão à mesa como o cliente os lê",
           "        views = [root.read, *(b.read for b in root.blocks)]\n", "        views = [root.read, *(b.text for b in root.blocks)]\n",
           ("what_the_store_keeps_reaches_the_client_and_never_the_model",), "privado"),
    Mutant("leaks_text_in_ask", "vaza `text`: a pergunta da loja vai à mesa como o cliente a lê",
           'root.ask.block.read if root.ask is not None else "")', 'root.ask.block.text if root.ask is not None else "")',
           ("c2_yes_to_the_wrong_question_changes_first",), "privado"),
    Mutant("reader_sees_text", "vaza `text`: a mensagem guardada para a IA e os leitores é a que o cliente lê",
           '"\\n".join(read for _, read in body)', '"\\n".join(text for text, _ in body)',
           ("what_the_store_keeps_reaches_the_client_and_never_the_model",), "privado"),
    Mutant("ignores_settle", "aceita o sim que chegou antes de dar tempo de ler a pergunta",
           "        return conv.armed_at is not None and (inbound.at - conv.armed_at).total_seconds() >= profile.settle_s\n",
           "        return conv.armed_at is not None\n",
           ("n1_early_yes_long_queue", "c3_late_yes_does_not_register_the_new_summary", "n3_old_location_new_question"), "sim"),
    Mutant("judges_yes_by_turn_time", "mede a pressa do sim pela hora do turno, não pela hora de chegada",
           "(inbound.at - conv.armed_at).total_seconds() >= profile.settle_s", "(start - conv.armed_at).total_seconds() >= profile.settle_s",
           ("n1_early_yes_long_queue",)),
    Mutant("one_reader_is_enough", "registra com um leitor só",
           "and len(accepts) >= 2 and", "and len(accepts) >= 1 and", ("text_yes_needs_two_readers",)),
    Mutant("yes_in_a_mixed_lot", "registra com o sim por texto que veio junto de outra coisa no lote",
           'live.kind == "consent" and len(texts) == len(lot) and all(settled(i) for i in lot)',
           'live.kind == "consent" and texts and all(settled(i) for i in lot)',
           ("text_yes_with_anything_else_in_the_lot_goes_to_the_model",), "sim"),
    Mutant("button_with_correction", "executa o botão que veio junto de outra fala",
           "            if len(lot) == 1:\n", "            if True:\n",
           ("n5_button_then_correction_in_the_same_lot", "n5_correction_then_button_in_the_same_lot"), "sim"),
    Mutant("guesses_the_button_by_the_screen", "adivinha se o botão é consentimento pelo que está armado agora, e executa com outra fala junto",
           "            if len(lot) == 1:\n", "            if len(lot) == 1 or live is None:\n",
           ("n5_old_button_with_other_speech_after_the_question_left_the_screen",), "sim"),
    Mutant("location_without_question", "entrega a localização a uma pergunta que não estava armada a tempo",
           "            elif conv.armed and settled(inbound) and (live is None or live.kind == inbound.kind):\n"
           "                answer(conv.armed, inbound.value, (inbound.id,))\n",
           "            elif root.ask is not None and root.ask.kind == inbound.kind:\n"
           "                answer(root.ask.id, inbound.value, (inbound.id,))\n",
           ("n3_old_location_new_question",), "sim"),
    Mutant("arms_with_model_phrase", "o resumo sai e arma com a IA falando",
           '    if ask is not None and ask.kind == "consent" and kept:\n        ask = None                          # se a IA falou, o resumo espera\n',
           "", ("second_question_is_answered_even_when_the_order_got_complete", "c3_model_says_done_without_record"), "pergunta"),
    Mutant("shows_dead_question", "o resumo sai com a IA falando, sem valer",
           "        ask = None                          # se a IA falou, o resumo espera\n", "        blocks.append(ask.block)\n        ask = None\n",
           ("c2_yes_to_the_wrong_question_changes_first", "n5_button_then_correction_in_the_same_lot"), "pergunta"),
    Mutant("swallows_the_answer_when_the_order_completes", "o corte antigo: com algo aplicado e resumo de pé, a fala da IA some",
           '    if ask is not None and ask.kind == "consent" and kept:\n',
           '    if ask is not None and ask.kind == "consent" and applied():\n        kept = ()\n'
           '    if ask is not None and ask.kind == "consent" and kept:\n',
           ("second_question_is_answered_even_when_the_order_got_complete", "r13_model_announces_the_exchange_and_the_store_says_it_is_not_done")),
    Mutant("stale_question", "fecha a mensagem com a pergunta que estava armada, mesmo depois de ela mudar",
           "    ask = root.ask\n", "    ask = live or root.ask\n",
           ("c3_late_yes_does_not_register_the_new_summary", "c2_yes_to_the_wrong_question_changes_first"), "pergunta"),
    Mutant("house_phrase_at_the_end", "põe a frase da casa no fim, depois da pergunta",
           "        body.insert(0, (profile.fallback, profile.fallback))\n", "        body.append((profile.fallback, profile.fallback))\n",
           ("n3_old_location_new_question", "r11_slow_model_closes_with_the_store_texts"), "pergunta"),
    Mutant("splits_the_step", "mudança pela metade: manda as mudanças do passo uma a uma",
           S, '                for one in asked:\n                    if act((one,), f"{ids[0]}:{changes + 1}").state == "applied":\n'
              "                        changes += 1\n",
           ("c7_swap_is_all_or_nothing", "c4_allergy_suspends_the_conclusion"), "metade"),
    Mutant("acts_without_client", "age num lote sem fala do cliente",
           ' and (\n                    offer.kind == "look" or bool(texts))', "",
           ("r12_store_opens_the_turn",), "metade"),
    Mutant("ignores_possession", "responde com a conversa nas mãos de uma pessoa",
           '    if conv.owner == "person" or all(i.kind in POSSESSION for i in lot):', "    if False:",
           ("c8_person_takes_over", "person_owns_the_conversation"), "posse"),
    Mutant("ignores_assurance", "diz à loja que todo cliente é anônimo",
           "    who = Party(key, conv.assurance, conv.rev)\n", '    who = Party(key, "anonymous", conv.rev)\n',
           ("the_store_learns_who_the_shell_says_it_is",), "forma"),
    Mutant("forgets_the_portrait", "não mostra o pedido registrado quando a pergunta armada sumiu da raiz",
           "    whole = applied() or vanished or any(", "    whole = applied() or any(",
           ("armed_question_that_left_the_root_brings_the_portrait",)),
    Mutant("always_shows_the_root", "despeja os blocos da raiz em toda mensagem",
           "    whole = applied() or vanished or any(i.kind == \"event\" for i in lot)\n", "    whole = True\n",
           ("c8_person_takes_over", "argument_out_of_schema_refuses_the_whole_step")),
    Mutant("model_speaks_over_sole", "deixa a frase da IA sair junto do aviso de alergia",
           "    if any(b.sole for b in blocks):\n        kept = ()\n", "",
           ("c4_allergy_suspends_the_conclusion",)),
    Mutant("forgets_what_is_missing", "sem fala da IA, não diz o que falta",
           "    missing = root.missing if ask is None and (not kept or root.ask is not None) else \"\"\n",
           "    missing = root.missing if ask is None and root.ask is not None else \"\"\n",
           ("c9_repeated_message", "r11_slow_model_closes_with_the_store_texts")),
    Mutant("store_question_over_the_model", "diz o que falta mesmo quando a IA já falou e não há resumo esperando",
           "    missing = root.missing if ask is None and (not kept or root.ask is not None) else \"\"\n",
           "    missing = root.missing if ask is None else \"\"\n",
           ("c1_broken_speech_is_one_lot", "r11_fast_model_and_the_phrase_nobody_checks")),
    Mutant("stale_table", "não relê a mesa depois da mudança: a IA fala de um total antigo",
           '                root = store.look(who, "", {})\n                for name, item in wanted.items():\n'
           "                    looked[name] = store.look(who, item.offer, item.args)\n",
           "", ("c1_broken_speech_is_one_lot",)),
    Mutant("ignores_deadline", "pede mais um passo à IA depois do prazo",
           "(clock() - start).total_seconds() < profile.deadline_s", "True",
           ("r11_slow_model_closes_with_the_store_texts",)),
    Mutant("saves_over_new_speech", "grava por cima da fala que chegou no meio do turno",
           "    shelf.save(conv.rev, ids, out, record)", "    shelf.save(shelf.load(key).rev, ids, out, record)",
           ("c1a_speech_arrives_before_the_effect", "c1b_effect_lands_before_the_new_speech")),
    Mutant("acts_on_a_fresh_rev", "manda à loja a revisão de agora, não a que o turno leu",
           '        receipt = store.act(who, change, slot=slot)\n        if receipt.state == "unknown":',
           '        receipt = store.act(Party(key, conv.assurance, shelf.load(key).rev), change, slot=slot)\n        if receipt.state == "unknown":',
           ("c1a_speech_arrives_before_the_effect", "c8_person_takes_over")),
    Mutant("house_phrase_on_model_mistake", "põe a frase da casa quando o erro foi só da IA",
           '                                  ("vazia", not body)) if bad]\n',
           '                                  ("vazia", not body), ("erro da IA", reasons)) if bad]\n',
           ("c7_disabled_offer_refuses_the_step_and_says_why",)),
    Mutant("swallows_the_crash", "trata a queda do processo como erro da IA",
           "            except Exception:\n", "            except BaseException:\n",
           ("crash_at_every_point_of_a_journey_ends_in_the_same_state",)),
)
