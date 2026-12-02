"""Placar da resposta às perguntas frequentes: a FAQ direta contra a IA a partir das FAQs (WP-18).

Pedido do dono (20/11/2026): "podemos inclusive dar uma chance à IA para responder mesmo as
perguntas frequentes, diretamente baseada nas nossas FAQs ... Vale o teste e comparar".

- **Braço A (``faq``)**: a resposta de hoje, a pergunta frequente que melhor casa com a fala
  (a mesma busca da Concierge), servida como está.
- **Braço B (``model``)**: a IA compõe a resposta usando SÓ as perguntas frequentes
  publicadas, citando quais usou. Sem pergunta frequente que cubra, ela diz que vai
  verificar e não inventa (a Concierge nunca afirma falso).
- **Braço C (``engine``)**, o da reconstrução (O5): a fala pelo motor da Nice. O leitor dá os
  atos (``ask_info`` com o assunto, ``ask_hours``), a porta de conhecimento do Shopman devolve a
  pergunta frequente publicada e o molde ``inform.faq`` cita o texto dela, inteiro; o horário sai
  do relógio da casa. Ninguém redige: nem ``answer_with_model``, nem a Nice. Sem ``--paid``, a
  leitura é a do caso (``reading`` do golden), e nada chama a IA; com ``--paid``, o leitor de
  verdade (``NiceReader``) lê a fala.

O verificador é sem modelo: toda referência citada existe; todo número, hora, data e valor
da resposta aparece nas respostas citadas; responder sem citar é invenção. Uma invenção
reprova o braço. Ninguém julga o tom por código: o placar imprime as respostas para leitura.
"""

from __future__ import annotations

import json
import logging
import pathlib
import time
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

from .faq_answer import (  # noqa: E402,F401  (o motor mora em faq_answer; o placar o reexporta)
    MAX_TOKENS,
    Answer,
    _fold,
    answer_with_model,
    build_request,
    cited_verbatim,
    held_by_jev,
    inventions,
)

GOLDEN_FAQ_PATH = pathlib.Path(__file__).with_name("golden_faq.json")
ARMS = ("faq", "model", "engine")
READ_TIMEOUT_S = 20.0




def load_golden(path=None) -> list[dict]:
    return list(json.loads(pathlib.Path(path or GOLDEN_FAQ_PATH).read_text(encoding="utf-8"))["cases"])


@dataclass
class Scored:
    case: dict
    answer: Answer
    expected: list[set]
    exact: bool
    covered: bool
    extra: list[str]
    invented: list[str]
    #: O texto diz o que a pergunta pede (``mentions`` do caso)? ``None``: o caso não diz.
    says: bool | None = None


@dataclass
class Report:
    arm: str
    model: str = ""
    drafts: bool = False
    live_refs: list[str] = field(default_factory=list)
    rows: list[Scored] = field(default_factory=list)
    stopped: str = ""
    #: Com ``jev_check``: os casos em que o Jev reprovou a resposta da IA (e valeu o texto das FAQs citadas).
    jev_held: list[str] | None = None

    def render(self, *, show: int = 30) -> str:
        total = len(self.rows)
        exact = sum(r.exact for r in self.rows)
        covered = sum(r.covered for r in self.rows)
        extra = sum(bool(r.extra) for r in self.rows)
        invented = [r for r in self.rows if r.invented]
        none_cases = [r for r in self.rows if not any(r.expected)]
        verified = sum(not r.answer.refs for r in none_cases)
        lines = [
            f"Braço: {self.arm}" + (f" ({self.model})" if self.model else ""),
            f"{total} perguntas · FAQs na rodada: {len(self.live_refs)}"
            + (" (públicas + rascunhos, só no teste)" if self.drafts else " (só as públicas)")
            + f": {', '.join(self.live_refs)}",
            f"  Resposta certa (as FAQs certas, nem mais nem menos)   {exact}/{total}",
            f"  Pergunta coberta por inteiro                           {covered}/{total}",
            f"  Texto vizinho (FAQ que não responde a pergunta)        {extra}",
            f"  Sem FAQ que cubra: disse que vai verificar             {verified}/{len(none_cases)}",
            f"  INVENÇÃO (reprova o braço)                             {len(invented)}",
        ]
        timed = sorted(r.answer.ms for r in self.rows if r.answer.ms)
        if timed:
            p95 = timed[min(len(timed) - 1, int(round(0.95 * (len(timed) - 1))))]
            lines.append(f"  Tempo da resposta: p50 {timed[len(timed) // 2]:.0f} ms, p95 {p95:.0f} ms")
        errors = [r for r in self.rows if r.answer.error]
        if errors:
            lines.append("  Falhas (a resposta caiu na FAQ direta): " + ", ".join(sorted({r.answer.error for r in errors})))
        judged = [r for r in self.rows if r.says is not None]
        if judged:
            lines.append(f"  O texto diz o que foi perguntado (palavras do caso)     {sum(r.says for r in judged)}/{len(judged)}"
                         + "".join(f"\n    não disse: {r.case['ref']}" for r in judged if not r.says))
        if self.jev_held is not None:
            lines.append(f"  Conferência do Jev: reprovou {len(self.jev_held)} (valeu o texto das FAQs citadas; sem citação, a direta)"
                         + (f": {', '.join(self.jev_held)}" if self.jev_held else ""))
        if self.stopped:
            lines.append(f"  ⚠ {self.stopped}")
        if invented:
            lines.append("Invenções:")
            lines += [f"  {r.case['ref']}: {', '.join(r.invented)}" for r in invented]
        misses = [r for r in self.rows if not r.exact]
        if misses:
            lines.append(f"Erros ({len(misses)}):")
            for r in misses[:show]:
                expected = " + ".join("/".join(sorted(p)) or "nenhuma" for p in r.expected)
                lines.append(f"  {r.case['ref']} \"{r.case['text'][:60]}\": esperado {expected}, saiu {', '.join(r.answer.refs) or 'nenhuma'}")
        lines.append("Respostas (para ler o tom):")
        for r in self.rows[:show]:
            text = " ".join((r.answer.text or "(vou verificar)").split())
            lines.append(f"  {r.case['ref']}: {text[:220]}")
        return "\n".join(lines)


def live_faq(channel_ref: str, *, include_drafts: bool = False) -> list:
    """As perguntas que valem na rodada: as públicas e, com ``include_drafts``, os rascunhos.

    Os rascunhos entram SÓ no placar (dono, 20/11/2026: "ok, pode fazer assim"); nada é
    publicado nem chega ao cliente. Publicar continua sendo dele, no Admin.
    """
    from shopman.shop.models import FAQEntry, Shop
    from shopman.storefront.presentation.public_information import FAQItemProjection, build_public_faq

    shop = Shop.load()
    items = list(build_public_faq(channel_ref=channel_ref, shop=shop)) if shop else []
    if include_drafts:
        items += [
            FAQItemProjection(ref=f"curated-{entry.ref}", question=entry.question.strip(), answer=entry.answer.strip())
            for entry in FAQEntry.objects.filter(is_published=False).order_by("position", "id")
            if entry.question.strip() and entry.answer.strip()
        ]
    return items


def answer_direct(text: str, *, channel_ref: str, faqs: list) -> Answer:
    """Braço A: a pergunta frequente que melhor casa, servida como está (a busca de hoje)."""
    from shopman.shop.models import Shop
    from shopman.storefront.presentation.public_information import search_public_faq

    from .tools import _public_search_terms

    started = time.perf_counter()
    query = " ".join(_public_search_terms(text))
    found = search_public_faq(query, channel_ref=channel_ref, shop=Shop.load(), limit=1, items=faqs) if query else ()
    elapsed = (time.perf_counter() - started) * 1000
    if not found:
        return Answer(refs=[], ms=elapsed)
    return Answer(refs=[found[0].ref], text=found[0].answer, ms=elapsed)


CHANNEL_TENANT = "faq-eval"


def _scripted(case: dict):
    """O leitor do caso: os atos de ``reading`` no formato do motor, sem IA."""
    from conversational_commerce.testing.journeys.runner import ScriptedModel

    from shopman.shop.conversational.clock import ShopmanClock

    acts = [{"act": act["act"], "fields": {"topic": act["topic"]} if act.get("topic") else {}}
            for act in case.get("reading") or ()]
    clock = ShopmanClock(_ctx())
    return ScriptedModel(clock, {f"text:{case['text']}": {"acts": acts or [{"act": "unknown", "fields": {}}]}})


def _ctx():
    from conversational_commerce.ports import TrustedContext

    return TrustedContext(tenant=CHANNEL_TENANT, environment="live", subject="customer-faq-eval")


def engine_for(channel_ref: str, faqs: list, model_port):
    """O motor da Nice em memória: as portas falsas do pacote, com a LEITURA do Shopman (a porta de
    conhecimento sobre as FAQs da rodada) e o relógio da casa. Nada é gravado e nenhuma mensagem sai."""
    from conversational_commerce.contracts import IdentityEvidence
    from conversational_commerce.engine import Engine, Ports
    from conversational_commerce.engine.state import Subject
    from conversational_commerce.testing.fakes import FakeWorld

    from shopman.shop.conversational.clock import ShopmanClock
    from shopman.shop.conversational.commerce_read import ShopmanCommerceRead
    from shopman.storefront.presentation.public_information import PublicFAQKnowledge

    from .profile import build_profile
    from .turn_framework import NiceRules, nice_templates

    world = FakeWorld()
    world.channel.name = channel_ref
    ports = Ports.from_world(world)
    ports.commerce_read = ShopmanCommerceRead(channel_ref=channel_ref, knowledge_source=PublicFAQKnowledge(faqs))
    ports.clock = ShopmanClock(_ctx())
    ports.model = model_port

    evidence = IdentityEvidence(kind="transport_subject", ref=_ctx().subject, assurance="transported")

    def subject_of(ctx, event):
        return Subject(subject_ref=ctx.subject, identity_evidence=(evidence,))

    return Engine(ports, build_profile(environment="live"), rules=NiceRules(), subject_of=subject_of,
                  house_templates=nice_templates(), house_voice_only=True)


#: O molde do horário pelo relógio responde a parte do horário (a referência ``hours`` do golden).
HOURS_TEMPLATE_PREFIX = "inform.hours"


def answer_by_engine(case: dict, *, channel_ref: str, faqs: list, reader=None) -> Answer:
    """Braço C: a fala pelo motor. As referências são as perguntas frequentes que o molde citou (o fato de
    conhecimento de cada parte ``inform.faq``) e ``hours`` quando o relógio respondeu."""
    from conversational_commerce.contracts import Known

    started = time.perf_counter()
    engine = engine_for(channel_ref, faqs, reader or _scripted(case))
    message = {"id": f"faq-{case['ref']}", "from": "addr-faq-eval", "conversation": f"conv-{case['ref']}",
               "content_ref": f"text:{case['text']}"}
    try:
        result = engine.turn(_ctx(), message)
    except Exception as exc:  # noqa: BLE001 - o placar mede; a queda vira linha do relatório
        logger.warning("concierge.faq_eval.engine_failed case=%s", case["ref"], exc_info=True)
        return Answer(refs=[], error=type(exc).__name__, ms=(time.perf_counter() - started) * 1000)
    elapsed = (time.perf_counter() - started) * 1000
    template_ids = tuple(result.reply.template_ids) if result.reply is not None else ()
    facts = result.snapshot.facts if result.snapshot is not None else {}
    refs = []
    if "inform.faq" in template_ids:
        refs += [str(fact.value.get("topic")) for key, fact in facts.items()
                 if key.startswith("knowledge.") and isinstance(fact, Known)]
    if any(str(t).startswith(HOURS_TEMPLATE_PREFIX) for t in template_ids):
        refs.append("hours")
    text = result.text or ""
    held = "" if text else ",".join(f.code for f in result.reply.verification.findings) if result.reply else "sem resposta"
    uncovered = text if "verify_with_staff" in result.chosen_moves else ""
    return Answer(refs=list(dict.fromkeys(refs)), text=text, uncovered=uncovered,
                  error=f"segurada: {held}" if held else "", ms=elapsed)


def score(case: dict, answer: Answer, *, live: set, faqs: list, check_invention: bool) -> Scored:
    # A FAQ que não está publicada agora não responde nada: o certo é verificar.
    expected = [set(part) & live for part in case["parts"]]
    got = set(answer.refs)
    needed = [part for part in expected if part]
    covered = all(part & got for part in needed)
    allowed = set().union(*expected) if expected else set()
    extra = sorted(got - allowed)
    exact = covered and not extra and (bool(needed) or not got)
    # Por inteiro: a parte que nenhuma FAQ cobre também foi tratada (dita como "vou
    # verificar"), e não silenciada. Pergunta toda sem FAQ: não respondeu nada.
    has_uncovered_part = any(not part for part in expected)
    covered = covered and (not has_uncovered_part or (not needed and not got) or bool(answer.uncovered.strip()))
    mentions = [str(m) for m in case.get("mentions") or []]
    says = all(_fold(m) in _fold(answer.text) for m in mentions) if mentions else None
    return Scored(
        case=case, answer=answer, expected=expected, exact=exact, covered=covered, extra=extra,
        invented=inventions(answer, faqs) if check_invention else [], says=says,
    )


def run(
    cases: list[dict], *, arm: str, channel_ref: str, client=None, model: str = "", budget=None,
    include_drafts: bool = False, jev_check: bool = False,
) -> Report:
    from . import metrics

    faqs = live_faq(channel_ref, include_drafts=include_drafts)
    live = {f.ref for f in faqs}
    if arm == "engine":
        # Pelo motor, o horário responde pelo relógio da casa, nunca por pergunta frequente: vale sempre.
        live.add("hours")
    report = Report(arm=arm, model=model, live_refs=sorted(live), drafts=include_drafts,
                    jev_held=[] if jev_check and arm == "model" else None)
    for index, case in enumerate(cases):
        if budget is not None and (reason := budget.stop_reason(measured=index, total=len(cases))):
            report.stopped = reason
            break
        if arm == "faq":
            answer = answer_direct(case["text"], channel_ref=channel_ref, faqs=faqs)
        elif arm == "engine":
            reader = None
            if client is not None:
                from shopman.shop.models import Conversation

                from .model_reader import NiceReader

                # A conversa de memória, sem sacola: o leitor lê sem gravar nada (como o ``concierge_eval``).
                reader = NiceReader(client=client, model=model, conversation=Conversation(channel_ref=channel_ref),
                                    lines_of=lambda _conversation: [])
            answer = answer_by_engine(case, channel_ref=channel_ref, faqs=faqs, reader=reader)
        else:
            meter = metrics.TurnMeter()
            answer = answer_with_model(case["text"], faqs=faqs, client=meter.wrap(client, "faq"), model=model)
            usage = meter.as_usage()
            answer.cost_usd = usage.get("cost_usd")
            if budget is not None:
                budget.charge(usage.get("cost_usd"))
            if report.jev_held is not None and not answer.error and held_by_jev(answer, faqs):
                # O caminho vivo (``intents._faq_by_model``): reprovada, vale o texto das FAQs
                # que a IA citou; sem nenhuma citada, a FAQ direta.
                report.jev_held.append(case["ref"])
                verbatim = cited_verbatim(answer, faqs)
                answer = verbatim if verbatim.refs else answer_direct(case["text"], channel_ref=channel_ref, faqs=faqs)
        report.rows.append(score(case, answer, live=live, faqs=faqs, check_invention=arm == "model"))
    return report
