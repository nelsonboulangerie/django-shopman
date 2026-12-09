"""A nota autorizada de um pedido de teste, gravada onde a autoridade mora (D-037, #3428).

Desde o ``FiscalDocument``, a chave em ``Order.data`` é só espelho: os handlers
de emissão e cancelamento leem o documento. Teste que precisa de "pedido com
nota" grava o documento por aqui, pelo mesmo serviço que a emissão usa.
"""

from __future__ import annotations

import hashlib

from shopman.fiscalman import services as fiscal_documents
from shopman.fiscalman.contracts import FiscalCancellationResult, FiscalDocumentResult
from shopman.fiscalman.models import FiscalDocument


def access_key_for(reference: str) -> str:
    """Uma chave de acesso de 44 dígitos, a mesma para a mesma referência.

    O documento só aceita chave de verdade (44 dígitos), e é única: provedor
    falso que devolve uma constante bateria na unicidade no segundo pedido.
    """
    digest = int(hashlib.sha256(reference.encode()).hexdigest(), 16)
    return "4126" + str(digest)[:40].rjust(40, "0")


def authorized_note(order, *, access_key: str, authorized_at: str | None = None, protocol: str = "135250000000000"):
    return fiscal_documents.record_authorized(
        order.ref,
        FiscalDocumentResult(
            success=True,
            access_key=access_key,
            protocol_number=protocol,
            authorization_date=authorized_at,
            status="authorized",
        ),
    )


def note_like_mirror(order, values: dict):
    """A nota que o teste antigo escrevia nas chaves ``nfce_*``, gravada no documento.

    Para o arranjo dos testes que montavam o pedido com o espelho: as mesmas
    chaves, o mesmo significado, agora onde a nota mora. Chave sem 44 dígitos
    vira a chave estável da referência (o documento só aceita chave de verdade),
    e a mesma chave fixa repetida em pedidos diferentes também: uma chave é uma nota.
    """
    key = "".join(ch for ch in str(values.get("nfce_access_key") or "") if ch.isdigit())
    taken = FiscalDocument.objects.filter(access_key=key).exclude(reference=order.ref).exists()
    if len(key) != 44 or taken:
        key = access_key_for(order.ref)
    document = fiscal_documents.record_authorized(
        order.ref,
        FiscalDocumentResult(
            success=True,
            access_key=key,
            document_number=values.get("nfce_number"),
            document_series=values.get("nfce_series"),
            protocol_number=str(values.get("nfce_protocol") or "135250000000000"),
            authorization_date=values.get("nfce_authorized_at") or None,
            danfe_url=str(values.get("nfce_danfe_url") or ""),
            qrcode_url=str(values.get("nfce_qrcode_url") or ""),
            xml_url=str(values.get("nfce_xml_url") or ""),
            status="authorized",
        ),
    )
    if values.get("nfce_cancelled"):
        document = fiscal_documents.record_cancelled(
            order.ref,
            FiscalCancellationResult(
                success=True, protocol_number=str(values.get("nfce_cancellation_protocol") or "135250000000999"),
            ),
        )
    return document
