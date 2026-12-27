"""
Machine courier adapter — despacho de entregadores via API da Machine (Gaudium).

A Machine (api.taximachine.com.br) é a plataforma por trás da central de
entregas usada pelo estabelecimento. Este adapter é a ÚNICA borda HTTP com a
Machine: dinheiro entra/sai daqui já convertido para centavos (`_q`) — a API
fala float em reais (`estimativa_valor`, `final_value`) e nenhum float de
dinheiro cruza esta borda.

Auth: HTTP Basic (usuário de integração) + header `api-key`. Permissão
"API - Entrega" no usuário. Config em settings.SHOPMAN_MACHINE.

Contrato: API de Integração **v1, entregas** (OpenAPI em
docs.machine.global/pages/v1/openapi-entregas.json). Base de produção
``https://api.taximachine.com.br/api/integracao``; homologação
``https://api-vendas.taximachine.com.br/api/integracao`` (mesma API Key). Os
detalhes moram em ``<base>/v1/request/{id}``. Tabela endereço a endereço em
docs/plans/DELIVERY-EXTERNAL-LOGISTICS-PLAN.md.

Status de solicitação (letra crua; labels só na projection):
  D distribuindo · G aguardando aceite · P pendente · A aceita · S em espera ·
  E em andamento (coletou) · F finalizada · N não atendida · C cancelada ·
  U agrupada. Terminais: F, N, C.
"""

from __future__ import annotations

import logging
import re
from base64 import b64encode
from dataclasses import dataclass
from datetime import UTC, timedelta
from urllib.parse import quote

import requests
from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from shopman.shop.protocols import DeliveryCapabilities, RideState

logger = logging.getLogger(__name__)

#: Letras de status terminais — a corrida não muda mais depois delas.
TERMINAL_STATUSES = frozenset({"F", "N", "C"})

#: Fases em que a corrida ainda pode ser cancelada (antes da coleta). O ``T``
#: (a central trocando de entregador) é procura, como o ``D``.
CANCELLABLE_STATUSES = frozenset({"D", "G", "P", "T", "A", "S"})

# ── Motivo do cancelamento, por fase ────────────────────────────────
#
# ``POST /cancelar`` exige ``motivo_id``, e o motivo aceito depende da letra da
# corrida (OpenAPI v1 da TaOn, usuário de empresa): antes do aceite só o 10;
# depois do aceite, a lista abaixo; fora disso a central devolve o erro 102.
# Um motivo fixo por deployment fazia o cancelamento antes do aceite falhar
# sempre (issue #2463): o motivo é da fase, não da configuração.

#: Letras em que ninguém aceitou a corrida ainda.
BEFORE_ACCEPT_STATUSES = frozenset({"D", "T", "P", "G"})

#: O único motivo que a central aceita antes do aceite.
CANCEL_REASON_BEFORE_ACCEPT = 10

#: Os motivos que a central aceita depois do aceite (``A``/``S``).
CANCEL_REASONS_AFTER_ACCEPT = frozenset({1, 2, 6, 12, 18, *range(32, 42)})

#: O que o operador escolhe na confirmação, depois do aceite (os rótulos moram
#: na projeção, ``order_queue.COURIER_CANCEL_REASONS``): 12 o entregador não
#: está vindo, 37 está demorando demais, 40 não consegui falar com o entregador.
CANCEL_REASON_OPERATOR_DEFAULT = 12
CANCEL_REASONS_OPERATOR = (12, 37, 40)

#: O pedido foi cancelado pela casa e a corrida já tinha entregador.
CANCEL_REASON_ORDER_CANCELLED = 33

#: Código de erro da central para "este motivo não vale nesta fase".
CANCEL_REASON_REFUSED_CODE = 102

#: Quem pede o cancelamento, quando não é o operador escolhendo um motivo.
CANCEL_INTENT_OPERATOR = "operator"
CANCEL_INTENT_ORDER_CANCELLED = "order_cancelled"


def cancel_reason_for(status: str, intent=CANCEL_INTENT_OPERATOR) -> int:
    """O ``motivo_id`` que a central aceita para cancelar a corrida nesta letra.

    ``intent`` é o motivo escolhido pelo operador (inteiro da lista de depois do
    aceite) ou quem pede (``"operator"``, ``"order_cancelled"``). Antes do
    aceite a escolha não importa: a central só aceita o 10.
    """
    if (status or "").strip().upper() in BEFORE_ACCEPT_STATUSES:
        return CANCEL_REASON_BEFORE_ACCEPT
    if type(intent) is int and intent in CANCEL_REASONS_AFTER_ACCEPT:
        return intent
    if intent == CANCEL_INTENT_ORDER_CANCELLED:
        return CANCEL_REASON_ORDER_CANCELLED
    return CANCEL_REASON_OPERATOR_DEFAULT

#: User-Agent próprio. A borda da Machine recusa o padrão do `requests`
#: (`python-requests/x.y`) com 403 e uma página HTML, nos dois ambientes; com qualquer
#: outro, a chamada chega à API. Medido em 01/10/2026 com a chave de produção: o mesmo
#: pedido devolveu 403 HTML como `python-requests/2.32.3` e JSON como `curl/8`.
#: O endereço de contato é o da loja deste deployment (``SHOPMAN_STOREFRONT_BASE_URL``),
#: nunca um domínio escrito aqui.
USER_AGENT_PRODUCT = "Shopman/1.0"


def user_agent() -> str:
    base = (getattr(settings, "SHOPMAN_STOREFRONT_BASE_URL", "") or "").strip()
    return f"{USER_AGENT_PRODUCT} (+{base})" if base else USER_AGENT_PRODUCT


class CourierError(Exception):
    """Falha na chamada à Machine.

    ``transient=True`` (timeout, rede, 5xx) → o chamador pode re-tentar
    (Directive re-agenda). ``transient=False`` (4xx) → erro de dados/config,
    re-tentar não resolve.
    """

    def __init__(self, message: str, *, transient: bool, outcome_unknown: bool | None = None,
                 codes: tuple[int, ...] = (), grouped_into: str = "",
                 status_code: int | None = None, answer: CourierAnswer | None = None):
        super().__init__(message)
        self.transient = transient
        self.outcome_unknown = transient if outcome_unknown is None else outcome_unknown
        #: Os códigos de erro que a central devolveu no envelope (``errors[].code``).
        self.codes = tuple(codes)
        #: A corrida que absorveu esta (recusa 97, ``solicitacao_agrupadora_id``), ou vazio.
        self.grouped_into = str(grouped_into or "")
        #: O HTTP da borda, quando houve resposta (404 na v1 de detalhes, 429 etc.).
        self.status_code = status_code
        #: O que a central respondeu (:func:`read_answer`), já limpo; ``None`` quando nada chegou.
        self.answer = answer


#: A TaOn juntou a corrida a outra: a leitura recusa e diz qual é a agrupadora.
#: Medido em 08/12/2026 (corrida 802562465): ``{code: 97, message: 'Solicitação foi
#: agrupada, realize o filtro pela solicitação agrupadora', solicitacao_agrupadora_id}``.
GROUPED_ERROR_CODE = 97


def _grouped_into(errors) -> str:
    """O id da corrida agrupadora na primeira entrada 97 de ``errors``, ou vazio."""
    for error in errors or []:
        if not isinstance(error, dict) or str(error.get("code")).strip() != str(GROUPED_ERROR_CODE):
            continue
        value = str(error.get("solicitacao_agrupadora_id") or "").strip()
        if value:
            return value
    return ""


#: Espera quando a TaOn limita as chamadas (HTTP 429) e não diz por quanto tempo.
RATE_LIMIT_DEFAULT_SECONDS = 30

#: Teto da espera pedida pela TaOn: um ``Retry-After`` absurdo não some com a corrida.
RATE_LIMIT_MAX_SECONDS = 300


class CourierRateLimited(CourierError):
    """A TaOn limitou as chamadas (HTTP 429): a chamada NÃO foi aplicada.

    Transitório e de resultado conhecido (nada aconteceu do lado de lá): quem
    chama espera ``retry_after`` segundos e tenta de novo. Não é falha de
    leitura nem de despacho, e por isso não vira aviso ao operador.
    """

    def __init__(self, message: str, *, retry_after: int, answer: CourierAnswer | None = None):
        super().__init__(message, transient=True, outcome_unknown=False, answer=answer)
        self.retry_after = retry_after


def _retry_after_seconds(value) -> int:
    """``Retry-After`` em segundos (número ou data HTTP), dentro do teto."""
    text = str(value or "").strip()
    seconds: float | None = None
    try:
        seconds = float(text)
    except ValueError:
        from email.utils import parsedate_to_datetime

        try:
            moment = parsedate_to_datetime(text) if text else None
        except (TypeError, ValueError):
            moment = None
        if moment is not None:
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=UTC)
            seconds = (moment - timezone.now()).total_seconds()
    if seconds is None or seconds != seconds:  # sem cabeçalho, ilegível ou NaN
        return RATE_LIMIT_DEFAULT_SECONDS
    return int(min(max(seconds, 1), RATE_LIMIT_MAX_SECONDS))


@dataclass(frozen=True)
class CourierEstimate:
    value_q: int
    minutes: float
    km: float


@dataclass(frozen=True)
class CourierDispatchResult:
    courier_ref: str
    inert: bool = False


# ── O que a central respondeu ───────────────────────────────────────

#: Chaves em que a central fala com a casa. De qualquer outra, o rastro guarda só o tipo.
_TALK_KEYS = frozenset({"success", "status", "code", "message", "mensagem", "errors", "erros", "mensagens"})
_NAME_PARTICLES = frozenset({"da", "das", "de", "do", "dos"})


@dataclass(frozen=True)
class CourierAnswer:
    """A resposta da central já classificada, sem credencial e sem dado do cliente.

    ``outcome``: ``ok`` (trouxe conteúdo), ``empty`` (sucesso sem conteúdo),
    ``refused`` (disse não), ``notice`` (só ``mensagens``, sem dizer se fez),
    ``limited`` (HTTP 429) ou ``unreadable`` (5xx ou corpo que não é JSON).
    """

    outcome: str
    ride: str = ""
    reasons: tuple[str, ...] = ()
    trace: str = ""
    codes: tuple[int, ...] = ()
    grouped_into: str = ""


def read_answer(status_code: int, payload, text: str = "", sent: dict | None = None) -> CourierAnswer:
    """O único lugar que diz o que uma resposta da central significa, para toda pergunta a ela.

    ``erros`` é recusa em qualquer HTTP: a documentação da v2 (``POST /entregas``)
    descreve recusa com HTTP 200, ``success: true`` e só ``erros`` ou ``mensagens``.
    A da v1, que usamos, não descreve o caso: ler o mesmo formato aqui é inferência.
    """
    body = payload if isinstance(payload, dict) else {}
    parts = [body.get("response"), body.get("data"), payload]
    boxes = [part for part in parts if isinstance(part, dict)]
    said_no = [box.get(key) for box in boxes for key in ("erros", "errors")]
    notices = [box.get("mensagens") for box in boxes]
    if status_code == 429:
        outcome = "limited"
    elif status_code >= 500 or (not isinstance(payload, (dict, list)) and status_code < 400):
        outcome = "unreadable"
    elif status_code >= 400 or not body.get("success", True) or any(said_no):
        outcome = "refused"
    elif any(_has_content(part) for part in parts):
        outcome = "ok"
    else:
        outcome = "notice" if any(notices) else "empty"
    # O código vem de onde a recusa vier: o cancelamento reconhece o 102 por ele e reenvia com o motivo da fase.
    errors = [item for value in said_no for item in (value if isinstance(value, list) else [value])]
    said = [*said_no, *notices]
    if outcome != "ok" and not any(said):
        said = [box.get(key) for box in boxes for key in ("message", "mensagem")]
    items = [item for value in said for item in (value if isinstance(value, list) else [value])]
    texts = [item.get("message") or item.get("mensagem") or item.get("code") if isinstance(item, dict) else item for item in items]
    reasons = tuple(dict.fromkeys(scrub(str(t).strip(), sent)[:200] for t in texts if t and str(t).strip()))
    ride = next((str(box["id_mch"]) for box in boxes if box.get("id_mch")), "")
    shown = f"corpo não é JSON ({len(text)} caracteres)" if payload is None else _shape(payload, sent)
    return CourierAnswer(outcome, ride, reasons, f"HTTP {status_code} {shown}"[:1000], _error_codes(errors), _grouped_into(errors))


def _has_content(part) -> bool:
    """Há algo além do envelope e da fala da central?"""
    if isinstance(part, dict):
        return any(value for key, value in part.items() if key not in _TALK_KEYS | {"response", "data"} or
                   (key == "status" and value != "success"))
    return bool(part)


def _shape(value, sent: dict | None, key: str = "") -> str:
    """Chaves e tipos da resposta; o conteúdo só no que a central fala e no id da corrida, e limpo."""
    if isinstance(value, dict):
        return "{" + ", ".join(f"{scrub(str(k), sent)}: {_shape(v, sent, str(k))}" for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(_shape(item, sent, key) for item in value[:6]) + (", …]" if len(value) > 6 else "]")
    if value is None or isinstance(value, bool) or key in _TALK_KEYS or key.startswith("id_mch"):
        return repr(scrub(value, sent) if isinstance(value, str) else value)
    return f"<{type(value).__name__}>"


def hide_credentials(text: str) -> str:
    """O texto sem o valor exato das nossas credenciais: a parte da máscara que não estraga data nem id."""
    cfg = _cfg()
    keys = {str(cfg.get(name) or "") for name in ("username", "password", "api_key")}
    keys |= {b64encode(f"{cfg.get('username')}:{cfg.get('password')}".encode()).decode()} | {quote(k, safe="") for k in keys}
    for value in sorted(filter(None, keys), key=len, reverse=True):
        # A chave de até 3 letras só sai como palavra inteira; as outras, até coladas em outro texto.
        text = re.sub(rf"(?<!\w){re.escape(value)}(?!\w)" if len(value) < 4 else re.escape(value), "<credencial>", text)
    return text


def scrub(text: str, sent: dict | None = None) -> str:
    """O ponto único por onde passa todo texto da central antes de recibo, tela, aviso e log.

    Tira o valor exato das nossas credenciais, e-mail, número com jeito de telefone
    ou CPF, e o que mandamos do cliente (``sent``).
    """
    text = hide_credentials(text)
    text = re.sub(r"[^\s'\"]+@[^\s'\"]+", "<e-mail>", text)
    text = re.sub(r"\+?\(?\d[\d\s().-]{8,}\d", "<número>", text)
    for stop in (sent or {}).get("paradas") or []:
        names = set(str(stop.get("nome_cliente_parada") or "").split()) - _NAME_PARTICLES
        values = {str(value or "").strip() for key, value in stop.items() if key != "id_externo"}
        values |= {value.rstrip(" 0123456789,") for value in values} | names
        for value in sorted((v for v in values if len(v) >= 2), key=len, reverse=True):
            # Nome de 2 letras só com a caixa que mandamos: "Li" sai, "li" fica.
            text = re.sub(rf"(?<!\w){re.escape(value)}(?!\w)", "<dado do cliente>", text,
                          flags=re.IGNORECASE if len(value) > 2 else 0)
    return text


def _cfg() -> dict:
    return getattr(settings, "SHOPMAN_MACHINE", {}) or {}


def request_timeout() -> int:
    """Quantos segundos a central tem para conectar e, de novo, para responder."""
    return int(_cfg().get("timeout") or 15)


def _base_url() -> str:
    return str(_cfg().get("base_url") or "https://api.taximachine.com.br/api/integracao").rstrip("/")


def _details_base() -> str:
    return str(_cfg().get("details_base") or "https://api.taximachine.com.br/api/integracao/v1").rstrip("/")


def _to_q(value) -> int:
    """Converte valor decimal em reais (float da API) para centavos int."""
    if value in (None, ""):
        return 0
    try:
        return int(round(float(value) * 100))
    except (TypeError, ValueError):
        # O preço da corrida que a central mandou não se lê e vale zero.
        logger.warning("courier_machine.money_unreadable raw=%r", value)
        return 0


def _inert() -> bool:
    from ._external import inert

    if inert("SHOPMAN_MACHINE_ALLOW_IN_DEBUG"):
        logger.info("Machine externo inerte (trava dev/seed)")
        return True
    return False


def _error_codes(errors) -> tuple[int, ...]:
    codes = []
    for error in errors if isinstance(errors, list) else []:
        try:
            codes.append(int(error.get("code")))
        except (AttributeError, TypeError, ValueError):  # silêncio-deliberado: erro sem código numérico não tem código a somar
            continue
    return tuple(codes)


def is_configured() -> bool:
    cfg = _cfg()
    return bool(cfg.get("username") and cfg.get("password") and cfg.get("api_key"))


def _request(method: str, path: str, *, base: str | None = None, params: dict | None = None,
             json_body: dict | None = None) -> dict:
    """Chamada autenticada à Machine. Retorna o dict `response` do envelope (:func:`_call`)."""
    payload, _answer = _call(method, path, base=base, params=params, json_body=json_body)
    if not isinstance(payload, dict) or "success" not in payload:
        return payload
    response = payload.get("response")
    if not isinstance(response, (dict, list)):
        # A v2 envelopa em ``data``; a v1 detalhes responde o objeto direto.
        response = payload.get("data")
    return response if isinstance(response, (dict, list)) else {}


def _fields(path: str, params: dict) -> dict:
    """A leitura que responde um objeto; lista (o vazio da central às vezes é ``[]``) não traz campo nenhum."""
    response = _request("GET", path, params=params)
    return response if isinstance(response, dict) else {}


def _call(method: str, path: str, *, base: str | None = None, params: dict | None = None,
          json_body: dict | None = None) -> tuple[dict, CourierAnswer]:
    """Chamada autenticada à Machine: o corpo e o que ele significa (:func:`read_answer`).

    Só volta com ``ok`` ou ``empty``; o resto sobe em :class:`CourierError`, seja qual for a pergunta.

    Envelope da API: `{"success": true, "response": {...}}` ou
    `{"success": false, "errors": [{code, message}]}`.
    """
    cfg = _cfg()
    if not is_configured():
        raise CourierError("Machine não configurada (username/password/api_key)", transient=False)

    url = f"{base or _base_url()}{path}"
    try:
        resp = requests.request(
            method,
            url,
            params=params,
            json=json_body,
            auth=(cfg["username"], cfg["password"]),
            headers={"api-key": cfg["api_key"], "User-Agent": user_agent()},
            timeout=request_timeout(),
        )
    except requests.RequestException as exc:
        raise CourierError(f"Machine indisponível: {scrub(str(exc), json_body)}", transient=True) from exc

    try:
        payload = resp.json()
    except ValueError:  # silêncio-deliberado: sem JSON é um dos casos que ``read_answer`` classifica
        payload = None
    answer = read_answer(resp.status_code, payload, resp.text or "", json_body)

    if answer.outcome == "limited":
        retry_after = _retry_after_seconds(resp.headers.get("Retry-After"))
        logger.warning(
            "courier.rate_limited path=%s retry_after=%s remaining=%s reset=%s",
            path, retry_after, resp.headers.get("X-RateLimit-Remaining"), resp.headers.get("X-RateLimit-Reset"),
        )
        raise CourierRateLimited(
            f"A TaOn limitou as chamadas (HTTP 429). Nova tentativa em {retry_after} s.", retry_after=retry_after,
            answer=answer,
        )
    if answer.outcome in ("ok", "empty"):
        return payload, answer
    detail = " ".join([*(f"[{code}]" for code in answer.codes), "; ".join(answer.reasons)]).strip() or answer.trace
    refused = answer.outcome == "refused"
    raise CourierError(f"Machine {'recusou' if refused else 'não confirmou'} ({resp.status_code}): {detail}",
                       transient=resp.status_code >= 500, outcome_unknown=not refused, codes=answer.codes,
                       grouped_into=answer.grouped_into, status_code=resp.status_code, answer=answer)


#: Campo do endereço no nosso lado → sufixo do parâmetro da Machine no
#: GET /estimarSolicitacao (``endereco_partida``, ``bairro_desejado``...). Na
#: API de entregas v1 os quatro são obrigatórios nos dois pontos; a coordenada
#: é opcional e só refina.
_ESTIMATE_ADDRESS_FIELDS = (
    ("street", "endereco"),
    ("neighborhood", "bairro"),
    ("city", "cidade"),
    ("state", "estado"),
)


def _estimate_params(point: dict, suffix: str) -> dict:
    params = {f"lat_{suffix}": point["lat"], f"lng_{suffix}": point["lng"]}
    for ours, theirs in _ESTIMATE_ADDRESS_FIELDS:
        value = str(point.get(ours) or "").strip()
        if value:
            params[f"{theirs}_{suffix}"] = value
    return params


def estimate(*, pickup: dict, dropoff: dict, with_return: bool = False,
             stops: list[dict] | None = None) -> CourierEstimate | None:
    """Cota a corrida (GET /estimarSolicitacao).

    ``pickup``/``dropoff``: dicts com ``lat``/``lng`` e o endereço
    (``street``, ``neighborhood``, ``city``, ``state``), que a API de entregas
    exige. ``with_return``: a corrida volta à loja (``com_retorno``), o mesmo
    ``retorno`` que a abertura vai pedir. ``stops``: as paradas ANTES do
    destino, na ordem do percurso (``lat``/``lng``), para a corrida com várias
    entregas (``latlng_paradas``: "lat,lng|lat,lng"; o separador entre latitude
    e longitude não está na documentação e espera a homologação). Retorna None
    quando inerte, sem coordenadas ou sem valor na resposta: a cotação é sempre best-effort.
    """
    if _inert():
        return None
    if not all([pickup.get("lat"), pickup.get("lng"), dropoff.get("lat"), dropoff.get("lng")]):
        return None
    params = {**_estimate_params(pickup, "partida"), **_estimate_params(dropoff, "desejado")}
    if with_return:
        params["com_retorno"] = "true"
    if stops:
        params["latlng_paradas"] = "|".join(f"{stop['lat']},{stop['lng']}" for stop in stops)
    response = _fields("/estimarSolicitacao", params)
    if response.get("estimativa_valor") in (None, ""):
        return None  # sem valor não há cotação: zero seria "de graça"
    return CourierEstimate(
        value_q=_to_q(response.get("estimativa_valor")),
        minutes=float(response.get("estimativa_minutos") or 0),
        km=float(response.get("estimativa_km") or 0),
    )


def dispatch(payload: dict) -> CourierDispatchResult:
    """Abre a corrida (POST /abrirSolicitacao). Retorna o identificador da corrida.

    A TaOn o chama ``id_mch`` (campo dela, que só vive aqui); dentro da casa ele é o
    ``ride_ref`` do bloco ``courier``.

    ``payload`` é o corpo pronto da Machine (montado por
    ``shopman.shop.services.courier.build_machine_payload``).
    """
    if _inert():
        return CourierDispatchResult(courier_ref="", inert=True)
    try:
        _payload, answer = _call("POST", "/abrirSolicitacao", json_body=payload)
    except CourierError as exc:
        if exc.answer is None or exc.answer.outcome not in ("refused", "notice"):
            raise
        if not exc.answer.ride:
            # Aqui ``mensagens`` sem o número também é recusa: é o que a documentação descreve.
            raise CourierError(f"A central não abriu a corrida: {'; '.join(exc.answer.reasons) or exc.answer.trace}",
                               transient=False, codes=exc.codes, status_code=exc.status_code, answer=exc.answer) from exc
        answer = exc.answer  # com número de corrida ela existe, mesmo com reclamação junto
    if answer.ride:
        return CourierDispatchResult(courier_ref=answer.ride)
    raise CourierError("A central respondeu sem o número da corrida.", transient=False, outcome_unknown=True, answer=answer)


LISTING_LIMIT = 100  # o teto de linhas da listagem (documentação da v1)


#: O formato de data do filtro, medido em produção em 27/12/2026: a TaOn só aceitou a hora em UTC com ``Z``.
#: O ISO com ``-03:00`` e a hora da loja sem fuso, em que ela mesma responde, foram recusados (código 24).
LISTING_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def listing_window(since, stamp: str = LISTING_FORMAT) -> dict:
    """O filtro de data da listagem, de ``since`` até agora, com um dia de folga de cada lado por causa do fuso.

    Terminado em ``Z``, o formato leva a hora em UTC. Outro ``stamp`` é da sonda, que mede os demais.
    """
    zone, slack = UTC if stamp.endswith("Z") else None, timedelta(days=1)
    return {"data_hora_solicitacao_min": timezone.localtime(since - slack, zone).strftime(stamp),
            "data_hora_solicitacao_max": timezone.localtime(timezone.now() + slack, zone).strftime(stamp),
            "limite": LISTING_LIMIT}


def listed_rows(payload) -> list[dict] | None:
    """As linhas de uma listagem aceita, ou ``None`` quando o corpo não é uma lista de corridas."""
    rows = payload.get("response", payload.get("data")) if isinstance(payload, dict) else payload
    rows = [] if rows is None else rows  # sem corrida, a resposta vem sem a lista (documentado na v2)
    return rows if isinstance(rows, list) and all(isinstance(row, dict) for row in rows) else None


def listed_at(row: dict):
    """Quando a corrida da listagem abriu: a hora ``_utc`` ou, sem ela, a da loja, que vem sem fuso. ``None``: não se lê."""
    try:
        moment = parse_datetime(str(row.get("data_hora_solicitacao_utc") or row.get("data_hora_solicitacao") or ""))
    except ValueError:  # silêncio-deliberado: data impossível é hora que não se lê
        return None
    return timezone.make_aware(moment) if moment is not None and timezone.is_naive(moment) else moment


def find_rides(order_refs, *, since, exclude=()) -> tuple[list[str], bool]:
    """As corridas destes pedidos na listagem v1 (só GET), e se a lista prova que não há outra.

    Casa o ``numero_pedido`` da parada, que é a ref mandada em ``id_externo``
    (:func:`ride_stops`). Tenta a janela de data (:func:`listing_window`) e depois a
    lista sem data, que em produção traz as 100 corridas mais antigas. ``exclude``: as
    corridas que o pedido já conhece. Só prova a lista inteira, sem corrida aberta sem
    número, e que mostre alguma corrida do período pedido: vazia ou só com corrida antiga,
    ela é igual à de um filtro que a TaOn leu errado ou ignorou. A corrida destes pedidos que vier sem ``id`` entra vazia: ela existe, e não dá para vincular.
    """
    if _inert():
        return [], False
    wanted = {str(ref) for ref in order_refs}
    for params in (listing_window(since), {"limite": LISTING_LIMIT}):
        try:
            payload, answer = _call("GET", "/solicitacao", params=params)
        except CourierRateLimited as exc:
            logger.warning("courier.listing_unreadable rate_limited error=%s", exc)
            return [], False
        except CourierError as exc:
            logger.warning("courier.listing_unreadable error=%s", exc)
            continue
        rows = listed_rows(payload)
        if rows is None:
            logger.warning("courier.listing_unreadable response=%s", answer.trace)
            continue
        recent = any(opened and opened >= since - timedelta(days=1) for opened in map(listed_at, rows))
        found, doubtful = [], not recent or len(rows) >= LISTING_LIMIT
        for row in rows:
            stops = [stop for stop in row.get("paradas") or [] if isinstance(stop, dict)]
            numbers = {_text(stop.get("numero_pedido")) for stop in stops}
            blank = not numbers or "" in numbers
            status = _status_letter(row.get("status_solicitacao"))
            ride = _text(row.get("id"))
            if ride and ride in exclude or status in TERMINAL_STATUSES - {"F"}:
                continue  # a que o pedido já conhece, ou a que acabou sem levar o pedido
            if wanted <= numbers:
                found.append(ride)
            elif wanted & numbers or blank and status != "F":
                doubtful = True
        if found or not doubtful:
            return found, not doubtful
    return [], False


def get_status(courier_ref: str) -> str:
    """Status atual da corrida (GET /solicitacaoStatus) — letra crua ("" se inerte)."""
    if _inert():
        return ""
    response = _fields("/solicitacaoStatus", {"id_mch": courier_ref})
    return str(response.get("status") or "")


def get_details(courier_ref: str) -> dict:
    """Detalhes da corrida: v1 ``request/{id}`` e, se ela der 404, a v2.

    A v1 responde 404 nesta conta (medido em 08/12/2026) e a v2
    ``entregas/{id}/detalhes`` responde o mesmo detalhe; o valor final e a
    distância percorrida só existem na v2. As duas respostas passam por
    :func:`snapshot_from_details`, que é a única normalização.
    """
    if _inert():
        return {}
    try:
        return _request("GET", f"/request/{courier_ref}", base=_details_base())
    except CourierError as exc:
        if exc.status_code != 404:
            raise
    # A v2 é a mesma conta com ``/api/v2/integracao`` (a sonda já a lê assim).
    return _request("GET", f"/entregas/{courier_ref}/detalhes",
                    base=_base_url().replace("/api/integracao", "/api/v2/integracao"))


# ── Leitura da corrida (o que o polling aplica) ─────────────────────

#: ``status_label``/``full_code`` da Machine → letra de estado. Os eventos
#: (``ARRIVED_AT_LOCATION``, ``STOP_FINISHED``...) não são estado e ficam de fora.
_LABEL_TO_STATUS = {
    "DISTRIBUTING": "D",
    "WAITING_ACCEPTANCE": "G",
    "PENDING": "P",
    "ON_HOLD": "S",
    "NOT_SERVED": "N",
    "ACCEPTED": "A",
    "IN_PROGRESS": "E",
    "CANCELLED": "C",
    "FINISHED": "F",
    "GROUPED": "U",
}

RIDE_STATUSES = frozenset(_LABEL_TO_STATUS.values())

#: O que a TaOn sabe fazer (DEV-2026-030, contrato em ``shopman.shop.protocols``).
CAPABILITIES = DeliveryCapabilities(
    quote=True,
    multi_stop=4,
    cancel_reasons=True,
    customer_tracking=True,
    push_status=True,
    door_charge=True,
    needs_return=True,
    assign=False,
)

#: Letra da TaOn → estado da casa. A letra crua continua no bloco (``status``); este é o
#: vocabulário que serve a qualquer serviço. ``S`` (em espera) é corrida aceita, ainda
#: sem coleta.
RIDE_STATES: dict[str, RideState] = {
    "D": RideState.SEARCHING,
    "G": RideState.SEARCHING,
    "P": RideState.SEARCHING,
    "U": RideState.GROUPED,
    "T": RideState.REASSIGNING,
    "A": RideState.ASSIGNED,
    "S": RideState.ASSIGNED,
    "E": RideState.ON_ROUTE,
    "F": RideState.DONE,
    "N": RideState.NOT_SERVED,
    "C": RideState.CANCELLED,
}


def ride_state(status: str) -> RideState | None:
    """O estado da casa para a letra da TaOn, ou None para letra desconhecida."""
    return RIDE_STATES.get(str(status or "").strip().upper())


#: O que a letra diz a mais que o estado da casa: ``G`` ainda procura, mas já ofereceu
#: a corrida a alguém; ``S`` já aceitou, mas termina outra entrega antes de vir. "Na
#: loja" é a chegada (``progress.arrived_pickup_at``), não o ``S``.
STATUS_DETAILS: dict[str, str] = {
    "G": "Aguardando aceite",
    "S": "Entregador vem após outra entrega",
}


def status_detail(status: str) -> str:
    """A nuance da letra da TaOn sobre o estado da casa, ou ""."""
    return STATUS_DETAILS.get(str(status or "").strip().upper(), "")

#: Ordem da leitura. Medido no alpha em 13/10/2026: ``/solicitacaoStatus``
#: devolveu 400 ``[67] O usuário informado não pode realizar essa operação.``
#: em toda batida da primeira corrida real, e o status ficou parado em D. As
#: outras duas vias leem a mesma corrida; a que responder vence e é lembrada.
READ_VIAS = ("details", "listing", "status")

_READ_VIA_CACHE_KEY = "courier:machine:read_via"


def _text(value) -> str:
    return "" if value in (None, "") else str(value).strip()


def _number(value) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        # O número que a central mandou não se lê: o prazo derivado dele some.
        logger.warning("courier_machine.number_unreadable raw=%r", value)
        return None


def _iso_plus_seconds(iso: str, seconds: float | None) -> str:
    if not iso or seconds is None:
        return ""
    from datetime import timedelta

    from django.utils.dateparse import parse_datetime

    moment = parse_datetime(iso.replace("Z", "+00:00")) if isinstance(iso, str) else None
    if moment is None:
        return ""
    return (moment + timedelta(seconds=seconds)).isoformat()


def _status_letter(*candidates) -> str:
    for candidate in candidates:
        code = _text(candidate).upper()
        if code in RIDE_STATUSES:
            return code
        if code in _LABEL_TO_STATUS:
            return _LABEL_TO_STATUS[code]
    return ""


def _driver(name, phone, plate, model, color="") -> dict | None:
    driver = {
        "name": _text(name),
        "phone": _text(phone),
        "vehicle_plate": _text(plate),
        "vehicle_model": _text(model),
        "vehicle_color": _text(color),
    }
    return driver if driver["name"] else None


def driver_from(payload: dict) -> dict | None:
    """O entregador de um corpo da TaOn (aviso de aceite ou ``GET /request/{id}``).

    A doc manda o veículo à parte, em ``vehicle{model, color, vehicle_plate}``; o
    ``driver`` traz nome e telefone. Antes só se lia ``driver.vehicle_*``, que a
    TaOn não manda, e a placa e a cor se perdiam (revisão das Entregas, TAON-14).
    ``driver.vehicle_*`` segue como segunda via.
    """
    payload = payload if isinstance(payload, dict) else {}
    raw = payload.get("driver") if isinstance(payload.get("driver"), dict) else {}
    vehicle = payload.get("vehicle") if isinstance(payload.get("vehicle"), dict) else {}
    if not vehicle and isinstance(raw.get("vehicle"), dict):
        vehicle = raw["vehicle"]
    return _driver(
        raw.get("name"),
        raw.get("phone"),
        vehicle.get("vehicle_plate") or vehicle.get("plate") or raw.get("vehicle_plate"),
        vehicle.get("model") or raw.get("vehicle_model"),
        vehicle.get("color") or raw.get("vehicle_color"),
    )


def driver_photo_url(payload: dict) -> str:
    """O endereço da foto do entregador no corpo da TaOn (só ``https``), ou vazio."""
    payload = payload if isinstance(payload, dict) else {}
    raw = payload.get("driver") if isinstance(payload.get("driver"), dict) else {}
    url = _text(raw.get("photo_url") or payload.get("photo_url"))
    return url if url.startswith("https://") else ""


def snapshot_from_details(payload: dict) -> dict:
    """``GET /v1/request/{id}`` → a leitura normalizada da corrida.

    ``progress.accept_eta_seconds`` é o "tempo até o local de coleta" do painel
    da TaOn no aceite; ``pickup_arrival`` é a chegada à loja;
    ``start_trip`` é a coleta; ``estimated_duration_minutes`` é a viagem.
    """
    payload = payload if isinstance(payload, dict) else {}
    progress = payload.get("progress") if isinstance(payload.get("progress"), dict) else {}
    finished = payload.get("finished") if isinstance(payload.get("finished"), dict) else {}
    cancellations = [c for c in payload.get("cancellation") or [] if isinstance(c, dict)]

    status = _status_letter(payload.get("short_code"), payload.get("full_code"))
    if not status:
        # Código de evento (chegada, parada) no lugar do estado: o progresso diz qual é.
        # ``cancellation[]`` NÃO prova corrida cancelada: a desistência de um
        # entregador entra ali e a TaOn segue procurando outro. Cancelada, só
        # quando a letra lida é C. E com desistência na lista o aceite do
        # andamento pode ser de quem saiu: sem letra, outra via responde.
        if _text(finished.get("finished_at")):
            status = "F"
        elif _text(progress.get("start_trip")):
            status = "E"
        elif _text(progress.get("accepted_at")) and not cancellations:
            status = "A"

    accepted_at = _text(progress.get("accepted_at"))
    eta_seconds = _number(progress.get("accept_eta_seconds"))
    final_value = finished.get("final_value")
    # A v2 diz a distância percorrida; a v1 só a estimativa. A percorrida vale
    # mais para o custo e para o B.I.; a estimativa fica como queda.
    traveled_km = progress.get("traveled_distance_km")
    if traveled_km in (None, ""):
        traveled_km = payload.get("traveled_distance_km")
    if traveled_km in (None, ""):
        traveled_km = finished.get("traveled_distance_km")
    cancelled = cancellations[-1] if cancellations else {}
    return {
        "status": status,
        "driver": driver_from(payload),
        "progress": {
            "accepted_at": accepted_at,
            "pickup_eta_at": _iso_plus_seconds(accepted_at, eta_seconds),
            "pickup_eta_minutes": round(eta_seconds / 60) if eta_seconds is not None else None,
            "pickup_km": _number(progress.get("accept_eta_km")),
            "near_pickup_at": _text(progress.get("arrival_at_surroundings")),
            "arrived_pickup_at": _text(progress.get("pickup_arrival")),
            "picked_up_at": _text(progress.get("start_trip")),
            "trip_minutes": _number(progress.get("estimated_duration_minutes")),
            "trip_km": _number(traveled_km) if traveled_km not in (None, "")
            else _number(progress.get("estimated_distance_km")),
            "finished_at": _text(finished.get("finished_at")),
            "cancelled_at": _text(cancelled.get("cancelled_at")),
            "cancelled_reason": _text(cancelled.get("cancelled_reason")),
        },
        "final_value_q": _to_q(final_value) if final_value not in (None, "") else None,
    }


def snapshot_from_listing(row: dict) -> dict:
    """Uma linha de ``GET /solicitacao?id=`` → a mesma leitura normalizada.

    A listagem não traz a estimativa de chegada à coleta; traz o aceite, a
    chegada ao local, o início, o entregador e o valor.
    """
    row = row if isinstance(row, dict) else {}
    final = row.get("valor_corrida")
    finished_at = _text(row.get("data_hora_finalizacao_utc"))
    return {
        "status": _status_letter(row.get("status_solicitacao")),
        "driver": _driver(row.get("nome_condutor"), row.get("telefone_condutor"),
                          row.get("placa_veiculo"), row.get("veiculo"), row.get("cor_veiculo")),
        "progress": {
            "accepted_at": _text(row.get("data_hora_aceite_utc")),
            "pickup_eta_at": "",
            "pickup_eta_minutes": None,
            "pickup_km": _number(row.get("distancia_coleta_km")),
            "near_pickup_at": "",
            "arrived_pickup_at": _text(row.get("data_hora_chegada_local_utc")),
            "picked_up_at": _text(row.get("data_hora_inicio")),
            "trip_minutes": None,
            "trip_km": None,
            "finished_at": finished_at,
            "cancelled_at": _text(row.get("data_hora_cancelamento_utc")),
            "cancelled_reason": "",
        },
        "final_value_q": _to_q(final) if finished_at and final not in (None, "") else None,
    }


def _listing_row(courier_ref: str) -> dict:
    """A linha da corrida na listagem v1 (``GET /solicitacao?id=``)."""
    rows = _request("GET", "/solicitacao", params={"id": courier_ref})
    rows = rows if isinstance(rows, list) else [rows]
    row = next((r for r in rows if isinstance(r, dict) and _text(r.get("id")) == str(courier_ref)), None)
    if row is None:
        raise CourierError(f"A listagem não trouxe a corrida {courier_ref}", transient=False)
    return row


def ride_stops(courier_ref: str) -> list[dict]:
    """As paradas da corrida pela listagem v1: ``[{parada_id, numero_pedido, link_rastreio, codigo_confirmacao}]``.

    Medido pela sonda do Admin em 16/12/2026 (#4564): na corrida agrupadora
    802562401 cada parada traz o ``id`` e o ``numero_pedido`` igual à ref do
    pedido que a casa mandou como ``id_externo``; na v2 o ``external_id`` vem
    sempre ``null`` e não serve. Na corrida que a própria TaOn abriu o
    ``numero_pedido`` vem vazio. Lista vazia se inerte.
    """
    if _inert():
        return []
    stops = _listing_row(courier_ref).get("paradas")
    return [
        {
            "parada_id": _text(stop.get("id")),
            "numero_pedido": _text(stop.get("numero_pedido")),
            "link_rastreio": _text(stop.get("link_rastreio_pedido")),
            "codigo_confirmacao": stop.get("codigo_confirmacao"),
        }
        for stop in (stops if isinstance(stops, list) else [])
        if isinstance(stop, dict)
    ]


def _read_via(via: str, courier_ref: str) -> dict:
    if via == "details":
        return snapshot_from_details(get_details(courier_ref))
    if via == "listing":
        return snapshot_from_listing(_listing_row(courier_ref))
    return {"status": _status_letter(get_status(courier_ref)), "driver": None, "progress": {}, "final_value_q": None}


def read_ride(courier_ref: str) -> dict:
    """Lê a corrida pela primeira via que responder (só GET).

    Devolve ``{status, driver, progress, final_value_q, via}``; ``{}`` quando
    inerte. Levanta :class:`CourierError` só quando as três vias falham, com o
    erro de cada uma: é esse fato que o polling mostra ao operador.
    """
    if _inert():
        return {}
    from django.core.cache import cache

    preferred = cache.get(_READ_VIA_CACHE_KEY)
    order = [preferred, *[v for v in READ_VIAS if v != preferred]] if preferred in READ_VIAS else list(READ_VIAS)
    errors: list[CourierError] = []
    for via in order:
        try:
            snapshot = _read_via(via, courier_ref)
        except CourierRateLimited:
            # Sob limite, tentar as outras vias só gasta mais cota: quem lê espera.
            raise
        except CourierError as exc:
            if exc.grouped_into:
                # A TaOn já disse onde ler: a corrida foi juntada a outra.
                raise
            errors.append(exc)
            continue
        if not snapshot.get("status"):
            errors.append(CourierError(f"{via}: resposta sem status", transient=False))
            continue
        cache.set(_READ_VIA_CACHE_KEY, via, 3600)
        if errors:
            logger.warning("courier.read_fallback ride_ref=%s via=%s antes=%s", courier_ref, via,
                           " | ".join(str(e) for e in errors))
        return {**snapshot, "via": via}
    raise CourierError(
        " | ".join(str(e) for e in errors) or "Nenhuma leitura da corrida respondeu.",
        transient=any(e.transient for e in errors),
    )


def get_position(courier_ref: str) -> dict | None:
    """Posição do entregador (GET /posicaoCondutor). None fora da fase ativa."""
    if _inert():
        return None
    response = _fields("/posicaoCondutor", {"id_mch": courier_ref})
    lat, lng = response.get("lat_condutor"), response.get("lng_condutor")
    if lat is None or lng is None:
        return None
    return {"lat": float(lat), "lng": float(lng)}


def cancel_confirmed(payload) -> bool:
    """O corpo diz que cancelou: ``response.status: "success"``, sem aviso junto (documentado na v1)."""
    response = payload.get("response") if isinstance(payload, dict) else None
    return isinstance(response, dict) and response.get("status") == "success" and not (
        response.get("mensagens") or payload.get("mensagens"))


def cancel(courier_ref: str, *, reason_id: int) -> bool:
    """Cancela a corrida (POST /cancelar). Só antes de F/N/C.

    ``reason_id`` é obrigatório e depende da letra da corrida
    (:func:`cancel_reason_for`); com o motivo da fase errada a central devolve
    o erro 102, que sobe em ``CourierError.codes``.

    A documentação confirma com ``response.status: "success"``. Qualquer outra
    resposta que não recuse é ambígua: só vale como cancelada se a listagem já
    mostra a corrida assim; senão sobe sem resultado confirmado, e quem chama
    avisa a pessoa.
    """
    if _inert():
        return True
    try:
        payload, answer = _call("POST", "/cancelar", json_body={"id_mch": courier_ref, "motivo_id": int(reason_id)})
    except CourierError as exc:
        if exc.answer is None or exc.answer.outcome != "notice":
            raise
        payload, answer = {}, exc.answer
    if cancel_confirmed(payload):
        return True
    try:
        letter = snapshot_from_listing(_listing_row(courier_ref))["status"]
    except CourierError as exc:
        logger.warning("courier.cancel_not_confirmed ride_ref=%s listing=%s", courier_ref, exc)
        letter = ""
    if letter == "C":
        return True
    raise CourierError(f"A central não confirmou o cancelamento: {answer.trace}", transient=False,
                       outcome_unknown=True, answer=answer)


def tracking_links(courier_ref: str) -> list[dict]:
    """Links de rastreio por parada (GET /obterLinkRastreio/:id).

    Retorna ``[{parada_id, link_rastreio, codigo_confirmacao}]`` (lista vazia
    se inerte ou indisponível). O OpenAPI v1 de entregas documenta a resposta
    como um objeto só, ``{"link": ...}``; a coleção original trazia a lista por
    parada. O objeto único vira UMA entrada sem ``parada_id``: serve à corrida de
    um pedido e, numa corrida com várias paradas, não casa com nenhum
    (``courier.link_for_order``, falha fechada) até a homologação dizer qual é.
    """
    if _inert():
        return []
    response = _request("GET", f"/obterLinkRastreio/{courier_ref}")
    if isinstance(response, dict) and response.get("link"):
        return [{"parada_id": "", "link_rastreio": str(response["link"]), "codigo_confirmacao": None}]
    return response if isinstance(response, list) else []


def list_webhooks() -> list[dict]:
    """Webhooks cadastrados (GET /listarWebhook, só leitura).

    Em 01/10/2026 a produção respondeu ``{"webhooks": [], "quantidade_webhooks": 0}``.
    """
    if _inert():
        return []
    response = _request("GET", "/listarWebhook")
    items = response.get("webhooks") if isinstance(response, dict) else response
    return [item for item in (items or []) if isinstance(item, dict)]


def register_webhook(url: str, *, kind: str) -> bool:
    """Cadastra a URL de webhook na Machine (POST /cadastrarWebhook).

    ``kind``: "status" ou "posicao". Usado só na homologação, via
    ``manage.py machine_register_webhook``.
    """
    if kind not in ("status", "posicao"):
        raise ValueError(f"kind inválido: {kind!r} (use 'status' ou 'posicao')")
    _request(
        "POST",
        "/cadastrarWebhook",
        json_body={"tipo": kind, "url": url, "responsabilidade": "solicitante"},
    )
    return True
