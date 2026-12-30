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

WAIT = '("?" in "".join(kept) or (kept and ask.id == conv.armed))'       # quando o resumo espera, na referência

MUTANTS = (
    Mutant("yes_without_arming", "registra com o sim sem a pergunta estar armada",
           "    live = root.ask if root.ask is not None and root.ask.id == conv.armed else None\n",
           "    live = root.ask\n",
           ("c2_yes_to_the_wrong_question_changes_first", "summary_waits_when_the_model_asks_something"), "sim"),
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
    Mutant("retries_in_another_slot", "repete o recibo incerto noutra vaga",
           '        if receipt.state == "unknown":\n            receipt = store.act(who, change, slot=slot)\n',
           '        if receipt.state == "unknown":\n            receipt = store.act(who, change, slot=slot + "b")\n',
           ("unknown_receipt_after_the_effect_does_not_apply_twice",), "dobro"),
    Mutant("goes_silent", "cala: sem fala da IA e sem bloco, não diz nada",
           "        body.insert(0, (profile.fallback, profile.fallback))\n", "        pass\n",
           ("c6_late_location_has_no_destination", "r11_slow_model_closes_with_the_store_texts",
            "empty_speech_and_nothing_to_show_gets_the_house_phrase"), "calou"),
    Mutant("model_registers", "deixa a IA registrar: o pedido em oferta com `asks` já responde a pergunta",
           S + '                root = store.look(who, "", {})\n',
           S + '                root = store.look(who, "", {})\n'
           "                if root.ask is not None and any(offers[item.offer].asks for item in asked):\n"
           "                    act(Answer(root.ask.id, True, ids), root.ask.id)\n"
           '                    root = store.look(who, "", {})\n',
           ("r13_other_store_other_channel", "cancel_opens_a_question_and_only_the_yes_cancels"), "sim"),
    Mutant("leaks_text", "vaza `text`: a mesa da IA leva o que só o cliente lê",
           "(*(r.block.read for r in receipts), *refused), tuple(offers),", "(*(r.block.text for r in receipts), *refused), tuple(offers),",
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
    Mutant("location_without_question", "entrega a localização a uma pergunta que não estava armada a tempo",
           "            if root.ask is not None and (root.ask.id, root.ask.kind) == (asked, inbound.kind):     # só à pergunta de pé, do mesmo tipo\n"
           "                act(Answer(asked, inbound.value, (inbound.id,)), inbound.id)",
           "            if root.ask is not None and root.ask.kind == inbound.kind:\n"
           "                act(Answer(root.ask.id, inbound.value, (inbound.id,)), inbound.id)",
           ("n3_old_location_new_question",), "sim"),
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
    Mutant("ignores_possession", "responde com a conversa nas mãos de uma pessoa",
           '    if conv.owner == "person" or all(i.kind in POSSESSION for i in lot):', "    if False:",
           ("c8_person_takes_over", "person_owns_the_conversation"), "posse"),
    Mutant("ignores_assurance", "diz à loja que todo cliente é anônimo",
           "    who = Party(key, conv.assurance, conv.rev)\n", '    who = Party(key, "anonymous", conv.rev)\n',
           ("the_store_learns_who_the_shell_says_it_is",), "forma"),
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
    Mutant("silence_is_a_failure", "trata o calar de propósito como falha da IA e põe a frase da casa",
           "                    lines, spoke = partial, True\n", "                    lines, spoke = partial, bool(partial)\n",
           ("c2_yes_to_the_wrong_question_and_silent_model", "n1_early_yes_long_queue", "c9_repeated_message")),
    Mutant("arms_when_the_model_asks", "o resumo sai e arma numa mensagem em que a IA também perguntou",
           WAIT, "(kept and ask.id == conv.armed)",
           ("summary_waits_when_the_model_asks_something", "r13_model_asks_and_the_store_question_waits"), "pergunta"),
    Mutant("repeats_the_summary_just_seen", "repete o resumo que o cliente acabou de ver, junto da resposta da IA",
           WAIT, '("?" in "".join(kept))',
           ("summary_just_seen_does_not_come_again_with_the_model_speech", "c3_model_says_done_without_record")),
    Mutant("summary_always_waits", "a regra antiga: se a IA falou, o resumo espera sempre",
           WAIT, "kept",
           ("second_question_is_answered_and_the_summary_comes_in_the_same_message",
            "r13_model_speaks_and_the_question_still_closes_the_message")),
    Mutant("shows_dead_question", "mostra o resumo que espera, sem valer",
           "        ask = None                          # uma mensagem, uma pergunta: o resumo espera\n",
           "        house.append(ask.block)\n        ask = None\n",
           ("c2_yes_to_the_wrong_question_changes_first", "summary_waits_when_the_model_asks_something"), "pergunta"),
    Mutant("forgets_the_portrait", "não mostra o retrato quando a pergunta armada ou respondida deixou de estar de pé",
           "    whole = bool(gone) or any(", "    whole = any(",
           ("armed_question_that_left_the_root_brings_the_portrait", "c10_text_yes_registers_without_the_model")),
    Mutant("portrait_on_every_change", "a regra antiga: despeja o retrato da raiz sempre que algo foi aplicado",
           "    whole = bool(gone) or any(", "    whole = bool(gone) or applied() or any(",
           ("c1_broken_speech_is_one_lot", "c9_repeated_message")),
    Mutant("always_shows_the_root", "despeja os blocos da raiz em toda mensagem",
           "    whole = bool(gone) or any(", "    whole = True or any(",
           ("c8_person_takes_over", "argument_out_of_schema_refuses_the_whole_step")),
    Mutant("house_phrase_when_a_line_is_cut", "a regra antiga: frase tirada vira frase da casa na hora, sem voltar à IA",
           '                refused.append(f"só você lê: recusado, a fala não saiu: {bad}")       # a fala volta à IA com o motivo\n                continue\n',
           "                break\n",
           ("r11_a_refused_phrase_goes_back_to_the_model_with_the_reason",)),
    Mutant("house_phrase_on_model_mistake", "põe a frase da casa quando o erro foi só da IA",
           '("vazia", not body)) if bad]\n', '("vazia", not body), ("erro da IA", reasons)) if bad]\n',
           ("c7_disabled_offer_refuses_the_step_and_says_why",)),
    Mutant("swallows_refusal", "engole a recusa da loja: o cliente não fica sabendo",
           "    told = [r.block for r in receipts if not (", "    told = [r.block for r in receipts if r.state != 'refused' and not (",
           ("c7_swap_is_all_or_nothing", "n4_swap_split_in_two_steps")),
    Mutant("receipt_beside_the_summary", "repete, ao lado do resumo, o recibo que ele já conta",
           "    told = [r.block for r in receipts if not (ask is not None and r.topic and r.topic == ask.topic)]", "    told = [r.block for r in receipts]",
           ("c2_yes_to_the_wrong_question_changes_first", "r13_other_store_other_channel")),
    Mutant("hides_every_receipt_beside_the_summary", "esconde ao lado do resumo também o recibo que traz algo a mais",
           "if not (ask is not None and r.topic and r.topic == ask.topic)]", "if not (ask is not None and r.state == 'applied')]",
           ("receipt_with_another_topic_still_comes_out_beside_the_summary",)),
    Mutant("one_reader_is_enough", "registra com um leitor só",
           "if len(readers) >= 2 else []", "if len(readers) >= 1 else []", ("text_yes_needs_two_readers",)),
    Mutant("refusal_goes_as_a_yes", "manda a recusa escrita como se fosse aceite",
           "        answer(live.id, sides.pop(), tuple(i.id for i in clients))", "        answer(live.id, True, tuple(i.id for i in clients))",
           ("written_refusal_goes_the_way_of_the_yes", "written_refusal_of_a_cancellation_keeps_the_order"), "sim"),
    Mutant("refusal_is_left_to_the_model", "a regra antiga: só o sim é executado, e a recusa fica para a IA",
           "    replied = bool(verdicts) and None not in verdicts and len(sides) == 1",
           "    replied = bool(verdicts) and None not in verdicts and sides == {True}",
           ("written_refusal_goes_the_way_of_the_yes", "written_refusal_of_an_exchange")),
    Mutant("readers_on_different_sides_answer", "executa a resposta quando um leitor leu sim e o outro leu não",
           "    replied = bool(verdicts) and None not in verdicts and len(sides) == 1",
           "    replied = bool(verdicts) and None not in verdicts",
           ("readers_on_different_sides_do_not_answer",)),
    Mutant("one_reader_answering_is_enough", "executa a resposta com um leitor dizendo que não era resposta",
           "    replied = bool(verdicts) and None not in verdicts and len(sides) == 1",
           "    replied = bool(verdicts) and len(sides) == 1",
           ("text_yes_needs_every_reader_to_agree",)),
    Mutant("yes_in_a_mixed_lot", "registra com o sim por texto que veio junto de um botão ou de um dado lacrado",
           'texts and len(texts) == len(clients) and all(settled(i) for i in clients)', 'texts and all(settled(i) for i in clients)',
           ("text_yes_with_a_stray_sealed_entry_goes_to_the_model",)),
    Mutant("event_blocks_the_yes", "a regra antiga: um aviso da loja no lote impede o sim do cliente",
           'texts and len(texts) == len(clients) and all(settled(i) for i in clients)', 'texts and len(texts) == len(lot) and all(settled(i) for i in clients)',
           ("text_yes_with_a_store_event_in_the_lot_still_registers",)),
    Mutant("event_reads_a_yes", "chama os leitores num lote só de aviso da loja",
           'live.kind == "consent" and texts and len(texts) == len(clients)', 'live.kind == "consent" and len(texts) == len(clients)',
           ("lot_with_only_a_store_event_never_reads_a_yes",)),
    Mutant("button_with_correction", "executa o botão que veio junto de outra fala",
           "            if len(clients) == 1:\n", "            if True:\n",
           ("n5_button_then_correction_in_the_same_lot", "n5_correction_then_button_in_the_same_lot"), "sim"),
    Mutant("guesses_the_button_by_the_screen", "adivinha se o botão é consentimento pelo que está armado agora, e executa com outra fala junto",
           "            if len(clients) == 1:\n", "            if len(clients) == 1 or live is None:\n",
           ("n5_old_button_with_other_speech_after_the_question_left_the_screen",), "sim"),
    Mutant("acts_without_client", "age num lote sem fala do cliente",
           ' or (bool(said) and not unsure()))      # depois de um recibo incerto, só consulta', " or not unsure())",
           ("r12_store_opens_the_turn",), "metade"),
    Mutant("changes_after_an_uncertain_receipt", "pede outra mudança depois de a loja dizer que não sabe se fez",
           ' or (bool(said) and not unsure()))      # depois de um recibo incerto, só consulta', " or bool(said))",
           ("unknown_receipt_twice_gets_the_house_phrase",)),
    Mutant("model_speaks_over_sole", "deixa a frase da IA sair junto do aviso de alergia",
           "    if any(b.sole for b in (*house, *(r.block for r in receipts))):\n        kept = ()\n", "",
           ("c4_allergy_suspends_the_conclusion",)),
    Mutant("answer_takes_a_change_slot", "conta a resposta na vaga da mudança: a primeira mudança depois de uma resposta vira a :2",
           '    changes = sum(slot.startswith(f"{ids[0]}:") for slot in answered)', "    changes = len(answered)",
           ("change_slot_is_the_same_when_the_answer_was_made_before_a_crash",)),
    Mutant("sealed_to_a_question_that_left", "manda o dado sem id à pergunta armada mesmo quando ela já foi respondida e saiu da tela",
           "            if root.ask is not None and (root.ask.id, root.ask.kind) == (asked, inbound.kind):", "            if asked:",
           ("sealed_without_id_does_not_answer_a_question_already_answered",)),
    Mutant("sealed_in_the_question_slot", "põe o dado em sigilo na vaga da pergunta: dois dados dividem um recibo",
           "act(Answer(asked, inbound.value, (inbound.id,)), inbound.id)       # a vaga do dado é a entrada que o trouxe",
           "act(Answer(asked, inbound.value, (inbound.id,)), asked)",
           ("two_documents_in_a_row_the_second_is_told_it_was_not_used",)),
    Mutant("document_vanishes_behind_the_yes", "o defeito do documento que some: o dado sem destino é engolido sem a frase da casa",
           "            else:\n                stray = True\n", "            else:\n                pass\n",
           ("yes_and_a_document_in_the_same_turn_the_document_does_not_vanish",), "sumiu"),
    Mutant("sends_what_an_old_table_checked", "manda a fala conferida contra a mesa de antes: a casa mudou durante a conferência",
           "                if step.lines and table() != checked:\n", "                if False:\n",
           ("speech_checked_against_a_table_that_changed_goes_back_to_the_model",)),
    Mutant("empty_message_at_once", "aceita o silêncio que deixaria a mensagem vazia: sai a frase da casa sem a IA ter outra vez",
           "                if not step.lines and nothing:", "                if False:",
           ("silence_that_would_send_nothing_goes_back_to_the_model",)),
    Mutant("never_lets_the_model_be_silent", "devolve à IA todo silêncio, mesmo com a casa tendo o que dizer",
           "                if not step.lines and nothing:", "                if not step.lines:",
           ("silence_stands_when_the_house_has_something_to_say",)),
    Mutant("crooked_answer_ends_the_turn", "a resposta fora da forma encerra o turno: sai a frase da casa sem segunda ida",
           "            except ValueError:                  # a resposta veio fora da forma: a IA tem outra ida, sabendo por quê\n"
           '                refused.append("só você lê: a resposta veio fora da forma. Responda com pedidos ou com frases.")\n'
           "                continue\n",
           "            except ValueError:\n                break\n",
           ("answer_out_of_shape_then_a_good_one_the_good_one_leaves", "every_answer_out_of_shape_gets_the_house_phrase_within_steps_and_deadline")),
    Mutant("crooked_answer_without_the_reason", "devolve a ida à IA sem dizer que a resposta veio fora da forma",
           '                refused.append("só você lê: a resposta veio fora da forma. Responda com pedidos ou com frases.")\n', "",
           ("answer_out_of_shape_then_a_good_one_the_good_one_leaves",)),
    Mutant("repeated_look_is_silent", "a consulta pedida de novo volta igual, sem aviso: a IA repete até acabar os passos",
           '                        refused.append(f"só você lê: {item.offer} já está na mesa.")       # pediu de novo o que já tinha\n',
           "                        pass\n",
           ("look_already_on_the_table_gets_a_notice", "what_comes_with_a_repeated_look_is_not_lost")),
    Mutant("swallows_the_crash", "trata a queda do processo como erro da IA",
           "            except Exception:\n", "            except BaseException:\n",
           ("crash_at_every_point_of_a_journey_ends_in_the_same_state",)),
)
