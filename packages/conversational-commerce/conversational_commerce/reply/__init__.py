"""Resposta com prova (F6): moldes, lastro por afirmação e a verificação de saída.

Especificação: ``spec/06-reply.md``.
"""

from .compose import Composed, PartSpec, UnresolvedReference, compose, plain, render_part
from .conference import CheckResult, Conference, JudgeVerdict, ReplyJudge, confer, conferred
from .contract import ContractFinding, ReplyContract, ReplyPart, check_reply, text_only
from .evidence import Evidence
from .ladder import Attempt, Draft, Drafter, LadderPolicy, LadderResult, climb, numbers_outside
from .templates import GENERIC_TEMPLATES, TEMPLATES_BY_ID, SlotSpec, Template
from .verify import EFFECT_MOVES, Finding, PhraseRule, RenderedClaim, RenderedPart, Segment, VerifyResult, verify

__all__ = [
    "Attempt",
    "Draft",
    "Drafter",
    "LadderPolicy",
    "LadderResult",
    "climb",
    "numbers_outside",
    "CheckResult",
    "ContractFinding",
    "ReplyContract",
    "ReplyPart",
    "check_reply",
    "text_only",
    "Conference",
    "JudgeVerdict",
    "ReplyJudge",
    "confer",
    "conferred",
    "EFFECT_MOVES",
    "GENERIC_TEMPLATES",
    "TEMPLATES_BY_ID",
    "Composed",
    "UnresolvedReference",
    "Evidence",
    "Finding",
    "PartSpec",
    "PhraseRule",
    "RenderedClaim",
    "RenderedPart",
    "Segment",
    "SlotSpec",
    "Template",
    "VerifyResult",
    "compose",
    "plain",
    "render_part",
    "verify",
]
