"""As portas da Saída da Cozinha que ficaram sem chamador saíram (DEV-2026-1399).

O "Pronto" e o "Reimprimir" da estação sem tela, por pedido, moravam em
``kds/expedition/<pk>/printed-stations/<ref>/done/`` e ``.../reprint/``. Desde o
#5446 e o #5452 o cartão do Gestor faz os dois por ``orders/<ref>/station-ready/``
e ``orders/<ref>/station-reprint/``, com chave de idempotência, pelos mesmos
serviços. Nenhuma superfície chamava as portas antigas: antes do go-live, o que
não tem uso sai. As portas com chamador ficam: as do cartão do Gestor, as do PDV
(``kds/printed-tickets/<pk>/done|reprint/``) e o recall da Cozinha
(``kds/tickets/<pk>/recall/``).
"""

from __future__ import annotations

from django.urls import NoReverseMatch, Resolver404, resolve, reverse

PORTAS_MORTAS = {
    "api-backstage-kds-exit-printed-station-done": "/api/v1/backstage/kds/expedition/1/printed-stations/lanches/done/",
    "api-backstage-kds-exit-printed-station-reprint": "/api/v1/backstage/kds/expedition/1/printed-stations/lanches/reprint/",
}

PORTAS_VIVAS = {
    "/api/v1/backstage/orders/WEB-1/station-ready/": "api-backstage-order-station-ready",
    "/api/v1/backstage/orders/WEB-1/station-reprint/": "api-backstage-order-station-reprint",
    "/api/v1/backstage/orders/WEB-1/station-recall/": "api-backstage-order-station-recall",
    "/api/v1/backstage/kds/printed-tickets/1/done/": "api-backstage-kds-printed-ticket-done",
    "/api/v1/backstage/kds/printed-tickets/1/reprint/": "api-backstage-kds-printed-ticket-reprint",
    "/api/v1/backstage/kds/tickets/1/recall/": "api-backstage-kds-ticket-recall",
}


def _url_name(path: str) -> str | None:
    try:
        return resolve(path).url_name
    except Resolver404:
        return None


def _reverses(name: str) -> bool:
    try:
        reverse(name, args=[1, "lanches"])
    except NoReverseMatch:
        return False
    return True


def test_as_portas_da_saida_sem_chamador_nao_existem():
    assert {path: _url_name(path) for path in PORTAS_MORTAS.values()} == dict.fromkeys(PORTAS_MORTAS.values())
    assert [name for name in PORTAS_MORTAS if _reverses(name)] == []


def test_as_portas_com_chamador_ficam():
    assert {path: _url_name(path) for path in PORTAS_VIVAS} == PORTAS_VIVAS
