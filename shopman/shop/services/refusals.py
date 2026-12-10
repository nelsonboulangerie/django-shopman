"""Recusas de domínio que nascem com frase para o operador.

O guarda O1 (``scripts/check_refusal_has_detail.py``) reprova resposta de erro
cujo ``detail`` é o texto de uma exceção genérica: ``str(ValueError(...))`` pode
ser ``invalid literal for int()`` ou um ``repr`` de lista, e o texto do Python
não é frase para a tela. Recusa que a casa desenhou para a pessoa tem nome, e é
esse nome que a camada HTTP captura e publica.

``OperatorRefusal`` é a base das recusas de operador: carrega a frase, um
``code`` estável para a tela decidir e, quando existe, a ``recovery`` com a
saída. As famílias que já existiam (``PosIntentError``, ``OrderStateConflict``)
herdam dela ou continuam sendo capturadas pelo nome próprio.
"""

from __future__ import annotations


class OperatorRefusal(ValueError):
    """Recusa de operador com frase, código estável e saída opcional.

    ``ValueError`` continua sendo a superclasse de propósito: todo chamador que
    já capturava ``ValueError`` segue funcionando, e o que muda é a camada HTTP,
    que passa a capturar o tipo nomeado.
    """

    def __init__(self, message: str, *, code: str = "", recovery: str = ""):
        super().__init__(message)
        self.message = str(message)
        self.code = code or "operator_refusal"
        self.recovery = recovery


def named_error_payload(exc: BaseException, *, code: str = "operator_refusal") -> dict:
    """O ``error`` do dialeto para uma recusa nomeada: código, frase e saída."""
    exc_code = str(getattr(exc, "code", "") or "")
    payload = {
        # O `code` genérico da base não apaga o código do domínio que chamou.
        "code": exc_code if exc_code and exc_code != "operator_refusal" else (code or "operator_refusal"),
        "message": str(exc),
    }
    recovery = str(getattr(exc, "recovery", "") or "")
    if recovery:
        payload["recovery"] = recovery
    return payload
