"""A conferência antes do envio: correta, útil e aceitável, ou sai a alternativa segura.

A verificação de saída (``verify``) é estrutural: lastro por espaço, número sem fato, ação
sem recibo, regras da casa. A conferência junta três perguntas, todas antes de a resposta sair:

- **aceitável**: a verificação de saída não segurou (voz e regras da casa);
- **correta**: tem lastro e não inventa. A resposta montada por molde sobre o fato é correta
  por construção; a redigida (por modelo) não é, enquanto ninguém a conferir;
- **útil**: cumpre o contrato estrutural da resposta (``contract``): toda necessidade lida tem
  parte, nenhuma iniciativa comercial sem ``recommend`` elegível, nenhuma parte repete outra.
  **Útil não exige próximo passo** (cláusulas pétreas, 30/11/2026): "Indisponível." sozinho é
  resposta completa, e a oferta não pedida é defeito, não virtude. O contrato vale para TODA
  resposta, de molde ou não.

O juiz é uma porta (``ReplyJudge``): barato, opcional e falível. **Fica em sombra** por padrão
(v2 2.6: juiz automático só depois de medido contra pessoa): a palavra dele é registrada e não
decide nada. ``judge_mode="enforce"`` é para quando a medida existir. Valendo ou não, juiz que
cai é sem palavra, nunca "passou". Qualquer reprovação leva à alternativa segura, que o
adaptador escolhe, nunca ao erro.

``mode="shadow"`` em ``conferred`` confere e registra sem mudar o envio: é como a conferência
se mede antes de valer (régua antes do motor, v2 8.4).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol

from .contract import ReplyContract

Check = Literal["acceptable", "correct", "useful"]
Status = Literal["pass", "fail", "unavailable"]
JudgeAnswer = Literal["answers", "off_target", "contradicts"]


@dataclass(frozen=True, slots=True)
class JudgeVerdict:
    """A palavra do juiz: a resposta atende, fala de outra coisa, ou se contradiz."""

    answer: JudgeAnswer
    confidence: float | None = None


class ReplyJudge(Protocol):
    """Porta do juiz. Recebe só texto já redigido pelo adaptador; levanta exceção quando cai."""

    def judge(self, *, customer: str, reply: str, previous: str = "") -> JudgeVerdict: ...


@dataclass(frozen=True, slots=True)
class CheckResult:
    check: Check
    status: Status
    reason: str = ""


@dataclass(frozen=True, slots=True)
class Conference:
    """O veredito. ``send``: a candidata sai. ``fallback``: sai a alternativa segura."""

    decision: Literal["send", "fallback"]
    checks: tuple[CheckResult, ...]
    judge: JudgeVerdict | None = None
    contract: ReplyContract | None = None
    judge_mode: Literal["shadow", "enforce"] = "shadow"

    @property
    def failed(self) -> tuple[str, ...]:
        return tuple(f"{c.check}:{c.reason}" for c in self.checks if c.status != "pass")

    def as_record(self) -> dict:
        return {
            "decision": self.decision,
            "checks": {c.check: {"status": c.status, **({"reason": c.reason} if c.reason else {})} for c in self.checks},
            **({"contract": self.contract.as_record()} if self.contract and self.contract.findings else {}),
            **({"judge": {"answer": self.judge.answer, "confidence": self.judge.confidence,
                          "mode": self.judge_mode}} if self.judge else {}),
        }


def confer(
    *,
    customer: str,
    reply: str,
    held: bool,
    by_construction: bool,
    contract: ReplyContract,
    judge: ReplyJudge | None = None,
    previous: str = "",
    judge_mode: Literal["shadow", "enforce"] = "shadow",
) -> Conference:
    """Confere a candidata. Nunca levanta: o que cai vira ``unavailable`` e decide pelo lado seguro.

    ``held``: a verificação de saída segurou. ``by_construction``: todo fato da resposta saiu de
    lastro por molde (nada redigido). ``contract``: o contrato estrutural já conferido
    (``check_reply``). ``judge_mode``: em sombra, o juiz é consultado e registrado, sem decidir.
    """
    verdict: JudgeVerdict | None = None
    judge_status: Status = "unavailable"
    if judge is not None:
        try:
            verdict = judge.judge(customer=customer, reply=reply, previous=previous)
            judge_status = "pass" if verdict.answer == "answers" else "fail"
        except Exception:  # noqa: BLE001 — juiz que cai é "sem palavra", nunca "passou"
            verdict, judge_status = None, "unavailable"
    enforced = verdict if judge_mode == "enforce" else None

    acceptable = CheckResult("acceptable", "fail" if held else "pass", "held" if held else "")
    if enforced is not None and enforced.answer == "contradicts":
        correct = CheckResult("correct", "fail", "judge_contradicts")
    elif by_construction:
        correct = CheckResult("correct", "pass")
    elif judge_mode == "enforce" and judge_status == "pass":
        correct = CheckResult("correct", "pass", "judge")
    elif judge_mode == "enforce" and judge_status == "fail":
        correct = CheckResult("correct", "fail", "judge_rejected")
    else:
        correct = CheckResult("correct", "unavailable", "unconferred")
    if not contract.holds:
        # O motivo é o primeiro achado (necessidade, iniciativa, repetição); todos vão em ``contract``.
        useful = CheckResult("useful", "fail", contract.codes[0])
    elif enforced is not None and enforced.answer == "off_target":
        useful = CheckResult("useful", "fail", "judge_off_target")
    else:
        useful = CheckResult("useful", "pass")

    checks = (acceptable, correct, useful)
    decision: Literal["send", "fallback"] = "send" if all(c.status == "pass" for c in checks) else "fallback"
    return Conference(decision, checks, verdict, contract, judge_mode)


def conferred(conference: Conference, *, candidate: str, safe: Callable[[Conference], str],
              mode: Literal["shadow", "enforce"] = "shadow") -> str:
    """O texto que sai. Em sombra, sempre a candidata; valendo, a alternativa segura quando reprova.

    Se a alternativa segura também falhar ao ser montada, o erro sobe: a camada de cima
    trata turno que não fecha (para a equipe), e nada sai sem conferência.
    """
    if mode == "shadow" or conference.decision == "send":
        return candidate
    return safe(conference)


__all__ = ["CheckResult", "Conference", "JudgeVerdict", "ReplyJudge", "confer", "conferred"]
