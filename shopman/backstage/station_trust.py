"""De que balcão esta requisição veio — e por que isso não dá permissão nenhuma.

Duas identidades convivem numa superfície de operador, e confundi-las é o defeito
que a auditoria de 20/08 encontrou:

* a **ESTAÇÃO** é o dispositivo: o balcão, o totem. Ela responde "de onde", nunca
  "quem pode". Uma estação confiável não abre caixa, não autoriza sangria e não
  vê apuração — ela só permite que a tela de identificação apareça.
* o **OPERADOR** é a pessoa, e é dele toda permissão.

Até 21/08/2026 a estação era uma sessão Django comum, e no staging essa sessão
era o ``admin`` — superusuário. Como ``is_superuser`` curto-circuita ``has_perm``,
qualquer pessoa em frente ao balcão tinha, na prática, chave-mestra; e como o
cookie vale em ``.boulangerie.com.br``, a mesma sessão abria o Admin na aba ao
lado. O buraco não era de permissão mal configurada: era de identidade trocada.

A confiança de dispositivo do ``doorman`` resolve isso porque separa as duas
coisas fisicamente. O dispositivo carrega um cookie HttpOnly durável, revogável por
dispositivo no Admin, com ``label``/``ip_address``/``last_used_at`` para
auditoria. Ninguém digita senha de manhã, e não há credencial em URL nem em
histórico de navegador.

O provisionamento é o mesmo do quadro de menu (``shop/menuboard_access.py``), que
já roda em produção: alguém com permissão abre a tela UMA vez naquele dispositivo, e
a resposta grava a confiança. Nada de token em URL, nada de re-digitar a cada
duas semanas.
"""

from __future__ import annotations

import logging

from django.db import transaction
from shopman.doorman.models import SubjectType

logger = logging.getLogger("shopman.backstage.station_trust")

#: Quem pode transformar um dispositivo em estação confiável. É ato de gestão — quem
#: provisiona decide que aquele balcão passa a poder pedir identificação — e por
#: isso não é a permissão de operar, é a de gerir operadores.
PROVISION_PERM = "cashman.manage_operators"

#: Estação ATENDIDA: tem gente na frente, e não faz nada sem PIN ou crachá. É o
#: balcão, e é o default de qualquer terminal que não diga o contrário.
ATTENDED = "attended"

#: Estação AUTÔNOMA: o totem. Não há ninguém para digitar PIN, então ela age em
#: NOME PRÓPRIO — com uma conta de operador que é dela, e cujas permissões são
#: dados do deployment, não código.
#:
#: A diferença com o desenho que a D1-B derrubou é o que a conta pode: aquela era
#: o ``admin`` superusuário e dava chave-mestra a quem chegasse; esta tem o que a
#: loja lhe conceder, e recusar superusuário aqui é regra, não recomendação.
AUTONOMOUS = "autonomous"

#: A ÚNICA superfície onde uma estação autônoma age: a API de Produção.
#:
#: ⚠️ Isto é o controle de segurança, não um enfeite — e o motivo é o cookie.
#: ``SHOPMAN_OPERATOR_COOKIE_DOMAIN`` é ``.boulangerie.com.br``: o cookie de
#: confiança tem nome por terminal, mas o DOMÍNIO é o pai (e os apps moram todos em
#: ``sistema.boulangerie.com.br/<caminho>``). O mesmo tablet que é kiosk de Produção,
#: ao abrir ``sistema.boulangerie.com.br/pdv/``, leva o cookie junto —
#: e sem esta trava ``_operador()`` resolveria a conta do totem lá também, dando
#: as permissões dela no balcão. É a forma exata do buraco de 20/08 que este
#: módulo existe para fechar: identidade trocada, cookie válido no domínio
#: inteiro.
#:
#: **Por que o PREFIXO DE ROTA e não outra coisa.** Este é o único discriminador
#: que o SERVIDOR possui e o cliente não pode afirmar sobre si: é a MESMA string
#: que o roteador do Django usou para escolher a view que está rodando. Se o
#: caminho começa por aqui, quem responde é uma view de Produção — isso se
#: confere lendo ``shopman/backstage/api/urls.py``, e um teste de varredura
#: prende as duas pontas. O host servido não serve (todas as superfícies falam
#: com ``api.boulangerie.com.br``, e Host é cabeçalho do cliente); um cabeçalho
#: posto pelo BFF não serve (o navegador alcança a API direto e o forja).
#:
#: **Por que só Produção, e por que NÃO existe aqui um campo genérico de
#: superfície.** Cada superfície a mais é uma conta com poder permanente num
#: dispositivo físico, num prédio onde qualquer pessoa alcança o dispositivo. O KDS
#: tem gente na frente (a decisão de 17/09 foi trava por ociosidade + sessão de
#: operador deslizante, que é o caminho ATENDIDO); o PDV mexe em dinheiro.
#: Estender esta lista é revisão de segurança própria, com o dono, não uma
#: constante a mais.
PRODUCTION_API_PREFIX = "/api/v1/backstage/production/"


def is_production_surface(request) -> bool:
    """A requisição é da superfície de Produção? Falha FECHADO.

    Superfície que não reconhecemos = atendida = pede PIN. Um caminho vazio, um
    request de teste sem ``path_info``, uma rota nova que ninguém pensou em
    conferir: todos caem do lado seguro, que é o lado onde o totem não age.

    Compara ``path_info`` (não ``path``) porque é contra ele que o Django
    resolve a URL: se o projeto ganhasse um ``SCRIPT_NAME``, ``path`` teria o
    prefixo de montagem e ``path_info`` continuaria sendo o que casou o padrão.
    Comparar a string que NÃO decide o despacho seria comparar outra pergunta.
    """
    caminho = getattr(request, "path_info", "") or getattr(request, "path", "") or ""
    return str(caminho).startswith(PRODUCTION_API_PREFIX)


def station_cookie_name(workstation_ref: str) -> str:
    """O nome do cookie de estação daquele posto — uma pergunta, um dono.

    O ``doorman`` sanitiza o ``ref`` dentro do nome. Montá-lo à mão aqui
    (``f"{base}_{ref}"``) funcionava por acaso enquanto todo terminal se chamou
    ``pdv-main``, e erraria no primeiro ref com espaço ou acento — a revogação
    apagaria um cookie que não existe e o dispositivo seguiria confiável.
    """
    from shopman.doorman.services.device_trust import DeviceTrustService

    return DeviceTrustService.cookie_name_for(SubjectType.STATION, workstation_ref)


def station_ref(request) -> str:
    """O ``Terminal.ref`` da estação confiável desta requisição, ou ``""``.

    Só devolve uma identidade inequívoca. Dois vínculos válidos exigem reparar
    o provisionamento; a ordem dos cookies nunca escolhe a gaveta.
    """
    refs = {
        device.subject_id
        for nome, device in _present_station_bindings(request)
        if nome == station_cookie_name(device.subject_id)
    }
    return next(iter(refs)) if len(refs) == 1 else ""


def pos_station_readiness(request) -> dict:
    """Este dispositivo pode cobrar? A MESMA régua das mutações de dinheiro do PDV.

    A leitura do quadro escolhe uma gaveta mesmo sem estação (``strict=False``), para
    o balcão não ficar em branco; quem recusa é a mutação (`_terminal_do_pedido`).
    Sem esta resposta a tela mostrava o caixa aberto, deixava montar a comanda inteira
    e só recusava no Pagamento ("Não calculado", depois o aviso vermelho). Com ela, a
    tela diz na chegada o que falta e oferece vincular.

    ``reason``: ``""`` (pronto), ``"none"`` (nenhum vínculo de estação), ``"ambiguous"``
    (mais de um) ou ``"inactive"`` (o vínculo aponta para um caixa desligado ou que
    não é caixa do PDV).
    """
    from shopman.cashman.models import Terminal

    refs = {
        device.subject_id
        for nome, device in _present_station_bindings(request)
        if nome == station_cookie_name(device.subject_id)
    }
    if not refs:
        return {"ready": False, "reason": "none"}
    if len(refs) > 1:
        return {"ready": False, "reason": "ambiguous"}
    ref = next(iter(refs))
    if not Terminal.objects.filter(ref=ref, is_active=True).exists():
        return {"ready": False, "reason": "inactive"}
    return {"ready": True, "reason": ""}


def station_device_id(request) -> str:
    """O ``TrustedDevice.pk`` da estação desta requisição, ou ``""``.

    ``station_ref`` diz o BALCÃO; dois tablets no mesmo terminal dão o mesmo
    ref. Este é o DISPOSITIVO. Mesma regra de inequívoco: dois vínculos, nenhum.
    """
    devices = {
        str(device.pk)
        for nome, device in _present_station_bindings(request)
        if nome == station_cookie_name(device.subject_id)
    }
    return next(iter(devices)) if len(devices) == 1 else ""


#: Piso de "parado": sem uso nestes dias corridos, o dispositivo não conta no aviso.
#: Vale sozinho só enquanto o posto não tem histórico; com histórico, a janela são
#: os últimos ``IDLE_OPERATING_DAYS`` dias em que o posto operou (``idle_cutoff``).
IDLE_FLOOR_DAYS = 7

#: Quantos dias de operação DO POSTO um dispositivo pode ficar sem uso e ainda
#: contar como "neste balcão". Dia de operação é dia com entrada no posto, lido da
#: trilha de acesso (``SignInEvent.station_ref``): férias e folga não contam.
IDLE_OPERATING_DAYS = 7


def idle_cutoff(workstation_ref: str, oldest=None):
    """A partir de quando um dispositivo deste posto conta como em uso.

    A janela é aprendida do ritmo do posto: começa no dia em que ele operou pela
    ``IDLE_OPERATING_DAYS``-ésima vez, contando de hoje para trás (com menos dias
    na trilha, no mais antigo deles). Nunca é mais curta que ``IDLE_FLOOR_DAYS``
    dias corridos, que é o que vale sem histórico. Um posto que ficou fechado três
    semanas não acha parado o tablet que esperou as férias com ele. ``oldest`` (o
    uso mais antigo entre os dispositivos) dentro do piso dispensa ler a trilha.
    """
    from datetime import datetime, timedelta

    from django.db.models.functions import TruncDate
    from django.utils import timezone

    from shopman.backstage.models import SignInEvent, SignInOutcome

    now = timezone.now()
    floor = now - timedelta(days=IDLE_FLOOR_DAYS)
    if oldest is not None and oldest >= floor:
        return floor
    tz = timezone.get_current_timezone()
    days = list(
        SignInEvent.objects.filter(
            station_ref=str(workstation_ref or "").strip(),
            outcome=SignInOutcome.SUCCESS,
        )
        .annotate(day=TruncDate("created_at", tzinfo=tz))
        .order_by("-day")
        .values_list("day", flat=True)
        .distinct()[:IDLE_OPERATING_DAYS]
    )
    if not days:
        return floor
    learned = timezone.make_aware(datetime.combine(days[-1], datetime.min.time()), tz)
    return min(floor, learned)


def _last_activity(device):
    return device.last_used_at or device.created_at


def trusted_station_devices(workstation_ref: str) -> list:
    """Os dispositivos com confiança VÁLIDA neste posto, em uso ou parados.

    É a lista de custódia: o que pode ser desvinculado. A pergunta "quantos
    dividem este caixa" é ``active_station_devices``.
    """
    from shopman.doorman.models import TrustedDevice

    ref = str(workstation_ref or "").strip()
    if not ref:
        return []
    return [device for device in TrustedDevice.active_for(SubjectType.STATION, ref) if device.is_valid]


def active_station_devices(workstation_ref: str) -> list:
    """Os dispositivos EM USO neste posto, do mais recente ao mais antigo.

    Vários dispositivos no mesmo balcão é postura decidida (D-007): dividem a
    gaveta e o turno. Isto não recusa nada; é o que torna isso visível. Conta só
    quem foi usado desde ``idle_cutoff``: o navegador de teste esquecido há
    semanas não divide gaveta nenhuma, e contá-lo fazia o aviso pedir confirmação
    à toa (21/12/2026, 7 confiáveis e 1 em uso). O parado segue confiável; se
    voltar, o próprio uso o põe de volta na conta (``verify_token`` grava
    ``last_used_at``).
    """
    devices = trusted_station_devices(workstation_ref)
    if not devices:
        return []
    cutoff = idle_cutoff(workstation_ref, min(_last_activity(device) for device in devices))
    return [device for device in devices if _last_activity(device) >= cutoff]


def idle_station_devices(workstation_ref: str) -> list:
    """Os confiáveis deste posto que NÃO contam no aviso, por estarem parados."""
    devices = trusted_station_devices(workstation_ref)
    if not devices:
        return []
    cutoff = idle_cutoff(workstation_ref, min(_last_activity(device) for device in devices))
    return [device for device in devices if _last_activity(device) < cutoff]


def presented_station_device_ids(request) -> set:
    """Os ``TrustedDevice.pk`` que ESTE navegador apresentou como estação."""
    return {device.pk for _nome, device in _present_station_bindings(request)}


def _station_cookie_names(request) -> list[str]:
    """Cookies que se apresentam como estação, válidos ou não.

    A resposta de reparo precisa apagar também lixo expirado/corrompido. O nome
    sozinho nunca autentica nada; ele serve apenas para limitar a limpeza ao
    namespace de estação, sem tocar em cliente ou quadro.
    """
    from shopman.doorman.conf import doorman_settings

    base = doorman_settings.DEVICE_TRUST_STATION_COOKIE_NAME
    return sorted(nome for nome in request.COOKIES if nome.startswith(f"{base}_"))


def _present_station_bindings(request):
    """Vínculos válidos cujos tokens ESTE navegador apresentou.

    O ``subject_id`` vem da linha autenticada no banco, nunca do sufixo do cookie.
    Isso evita escolher terminal por ordem de cookies e também lida corretamente
    com refs sanitizados no nome (espaço/acento). Tokens de outros tipos são
    ignorados: um cookie renomeado não transforma cliente ou quadro em estação.
    """
    from shopman.doorman.conf import doorman_settings
    from shopman.doorman.models import TrustedDevice

    if not doorman_settings.DEVICE_TRUST_ENABLED:
        return []

    verified = {}
    bindings = []
    for nome in _station_cookie_names(request):
        token = request.COOKIES.get(nome)
        if not token:
            continue
        if token not in verified:
            verified[token] = TrustedDevice.verify_token(token)
        device = verified[token]
        if device is not None and device.subject_type == SubjectType.STATION:
            bindings.append((nome, device))
            # O ``verify_token`` renovou o registro; o cookie acompanha na resposta,
            # senão o navegador o apagaria no prazo da emissão (DeviceTrustRenewalMiddleware).
            from shopman.doorman.services.device_trust import DeviceTrustService

            DeviceTrustService.mark_renewal(request, nome, token)
    return bindings


def station_workstation(request):
    """O POSTO de trabalho desta requisição (``backstage.Workstation``), ou ``None``.

    ``station_ref`` é a identidade do cookie; isto é o posto que ela nomeia, com nome
    e tipo para a tela. Posto desativado responde ``None`` (desativar já desvincula os
    dispositivos; isto cobre a corrida). A gaveta NÃO se resolve por aqui: ela é do
    ``Terminal`` com o mesmo ref, e só o posto Caixa tem um.
    """
    from shopman.backstage.services.workstations import get_active

    return get_active(station_ref(request))


def is_trusted_station(request) -> bool:
    """Esta requisição vem de um dispositivo que a loja reconhece?"""
    return bool(station_ref(request))


def _station_config(terminal_ref: str) -> dict:
    """O bloco ``station`` do ``Terminal.metadata`` daquele ref, ou ``{}``."""
    from shopman.cashman.models import Terminal

    terminal = Terminal.objects.filter(ref=terminal_ref, is_active=True).first()
    if terminal is None:
        return {}
    bloco = (terminal.metadata or {}).get("station")
    return bloco if isinstance(bloco, dict) else {}


def terminal_mode(terminal_ref: str) -> str:
    """``ATTENDED`` ou ``AUTONOMOUS`` para AQUELE terminal.

    Sem terminal, ou com um valor que não reconhecemos, a resposta é ``ATTENDED``.
    O default fecha a porta: um modo escrito errado no JSON não pode transformar
    um balcão em dispositivo que age sozinho.
    """
    if not terminal_ref:
        return ATTENDED
    modo = str(_station_config(terminal_ref).get("mode") or "").strip().lower()
    return AUTONOMOUS if modo == AUTONOMOUS else ATTENDED


def station_mode(request) -> str:
    """``ATTENDED`` ou ``AUTONOMOUS`` para a estação desta requisição."""
    return terminal_mode(station_ref(request))


def eligible_station_operators():
    """As contas que ``autonomous_operator_for`` ACEITA — a mesma pergunta, em lista.

    Existe para o Admin não oferecer o que o servidor vai recusar. Os três
    filtros são os mesmos, na mesma ordem de importância: da casa (``is_staff``),
    ligada (``is_active``) e **nunca superusuária** — ver
    ``autonomous_operator_for`` para o porquê do terceiro.

    Uma função só, dois consumidores, para que a tela não possa contradizer o
    gate. Quando as duas listas saem de lugares diferentes, elas divergem — e a
    divergência aparece como "salvei e não funciona", sem nada escrito em tela.
    """
    from django.contrib.auth import get_user_model

    return list(
        get_user_model()
        .objects.filter(is_active=True, is_staff=True, is_superuser=False)
        .order_by("username")
    )


def autonomous_operator_for(terminal_ref: str):
    """A conta em cujo nome AQUELE terminal age, ou ``None``.

    Tudo aqui falha fechado, e cada recusa tem uma razão vivida:

    * estação atendida, ou sem conta declarada → ``None``. O balcão continua
      pedindo PIN; nenhum dispositivo ganha identidade por omissão.
    * conta inexistente, inativa ou fora da casa → ``None``. Desativar a conta do
      totem no Admin é como se desliga um totem, e tem de bastar.
    * conta SUPERUSUÁRIA → ``None``, e um aviso no log. Era exatamente esse o
      buraco de 20/08: um dispositivo logado como ``admin``, ``is_superuser``
      curto-circuitando ``has_perm``, e o cookie levando a sessão para o Admin na
      aba ao lado. Um totem com chave-mestra é o mesmo defeito com outro nome.

    O que a conta PODE fazer não se decide aqui: são as permissões que a loja lhe
    conceder.

    ⚠️ Esta função responde sobre o TERMINAL, não sobre a requisição: ela não
    sabe de que superfície o pedido veio, e por isso não pode ser o gate. Quem
    fecha a porta da superfície é ``station_operator`` logo abaixo. O Admin usa
    esta aqui justamente porque quer saber o que está CONFIGURADO, e mostrar
    isso ao lado do campo que o resolve.
    """
    if terminal_mode(terminal_ref) != AUTONOMOUS:
        return None
    username = str(_station_config(terminal_ref).get("operator") or "").strip()
    if not username:
        return None

    from django.contrib.auth import get_user_model

    conta = get_user_model().objects.filter(
        username=username, is_active=True, is_staff=True
    ).first()
    if conta is None:
        return None
    if conta.is_superuser:
        logger.error(
            "Estação autônoma aponta para conta SUPERUSUÁRIA — recusada.",
            extra={"station": terminal_ref, "account": username},
        )
        return None
    return conta


def is_station_account(user) -> bool:
    """Esta conta é a de alguma estação? A pergunta é sobre a CONTA, não sobre a requisição.

    Responde ``True`` quando algum terminal ativo declara ``user`` como a conta em
    cujo nome age (``Terminal.metadata["station"]["operator"]``), qualquer que seja o
    modo escrito ali. Falha FECHADO de propósito: um modo digitado errado não pode
    devolver a uma conta de dispositivo o poder de escrever, e alguém que entre por
    senha com a conta do totem continua sendo o totem.

    Existe para a Produção (WP-F16, P1-27): a conta da estação só lê, qualquer que
    seja o grupo em que a loja a puser. Ver ``resolve_production_access``.
    """
    username = str(getattr(user, "username", "") or "").strip()
    if not username or not getattr(user, "is_authenticated", False):
        return False

    from shopman.cashman.models import Terminal

    for metadata in Terminal.objects.filter(is_active=True).values_list("metadata", flat=True):
        bloco = (metadata or {}).get("station") if isinstance(metadata, dict) else None
        if isinstance(bloco, dict) and str(bloco.get("operator") or "").strip() == username:
            return True
    return False


def station_operator(request):
    """A conta em cujo nome uma estação AUTÔNOMA age NESTA requisição, ou ``None``.

    Duas perguntas, nesta ordem, e a primeira é a trava de superfície:

    1. **a requisição é da Produção?** Se não, ``None`` — e o balcão, o KDS e
       qualquer rota que não seja de Produção seguem pedindo PIN, ainda que o
       cookie de estação autônoma esteja ali. Ver ``PRODUCTION_API_PREFIX`` para
       o porquê: o cookie vale no domínio inteiro, então sem esta linha a conta
       do totem operaria no PDV na aba ao lado.
    2. **o terminal está declarado autônomo, com uma conta que o servidor
       aceita?** Se não, ``None``.

    A trava vem PRIMEIRO de propósito. É a única barreira que não depende de
    configuração da loja estar certa: mesmo com o JSON perfeito e a conta
    perfeita, fora da Produção a resposta é ``None``.
    """
    if not is_production_surface(request):
        return None
    ref = station_ref(request)
    if not ref:
        return None
    return autonomous_operator_for(ref)


@transaction.atomic
def provision(request, response, workstation_ref: str):
    """Vincula ESTE dispositivo ao posto ``workstation_ref`` (``backstage.Workstation``).

    Chamado a partir de uma tela que já exigiu ``PROVISION_PERM``: quem provisiona
    está logado e autorizado, e é esse ato — não o cookie — que carrega a decisão.
    Depois disso o dispositivo não precisa mais de ninguém logado para exibir a tela
    de identificação.

    Idempotente: não grava uma segunda linha de ``TrustedDevice`` se a confiança
    daquele terminal já existe naquele navegador.

    Também é a reparação explícita do caso legado em que o navegador acumulou
    dois vínculos. Só os tokens apresentados por ESTE request são revogados; os
    demais dispositivos do mesmo terminal continuam ativos. A escolha vem do
    ``workstation_ref`` validado pela view autorizada — nunca da ordem dos cookies.
    """
    from shopman.doorman.conf import doorman_settings
    from shopman.doorman.models import TrustedDevice
    from shopman.doorman.services.device_trust import DeviceTrustService

    ref = str(workstation_ref or "").strip()
    if not ref:
        raise ValueError("estação precisa de um posto")

    if not doorman_settings.DEVICE_TRUST_ENABLED:
        return response

    canonical_name = station_cookie_name(ref)
    bindings = _present_station_bindings(request)
    kept = next(
        (
            device
            for nome, device in bindings
            if nome == canonical_name and device.subject_id == ref
        ),
        None,
    )

    presented_ids = {device.pk for _nome, device in bindings}
    if presented_ids:
        # O lock faz revogação + criação/retensão uma única troca observável no
        # banco. O filtro pelos PKs apresentados é o limite de escopo do dispositivo.
        locked = {
            device.pk: device
            for device in TrustedDevice.objects.select_for_update().filter(
                pk__in=presented_ids
            )
        }
        if kept is not None:
            kept = locked.get(kept.pk)
            if kept is not None and not kept.is_valid:
                kept = None
        revoke_ids = presented_ids - ({kept.pk} if kept is not None else set())
        TrustedDevice.objects.filter(pk__in=revoke_ids, is_active=True).update(
            is_active=False,
        )

    for nome in _station_cookie_names(request):
        if kept is None or nome != canonical_name:
            response.delete_cookie(nome)

    if kept is not None:
        return response

    DeviceTrustService.trust(
        response=response,
        subject_type=SubjectType.STATION,
        subject_id=ref,
        request=request,
    )
    return response


@transaction.atomic
def revoke(request, response, workstation_ref: str):
    """Desvincula ESTE dispositivo daquele posto.

    O dispositivo perdido continua revogável pelo Admin (é lá que a lista de
    dispositivos vive); isto é o caminho local, para quem está com a máquina na
    mão — desativar um quiosque que vai sair da loja, por exemplo.
    """
    from shopman.doorman.models import TrustedDevice

    ref = str(workstation_ref or "").strip()
    nome = station_cookie_name(ref)
    token = request.COOKIES.get(nome)
    if token:
        dispositivo = TrustedDevice.verify_token(token)
        if (
            dispositivo is not None
            and dispositivo.subject_type == SubjectType.STATION
            and dispositivo.subject_id == ref
        ):
            dispositivo.revoke()
    response.delete_cookie(nome)
    return response
