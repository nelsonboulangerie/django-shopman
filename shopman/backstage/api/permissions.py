"""Quem pode o quê numa superfície de operador.

**Uma identidade, não duas.** A pessoa que se identificou por PIN ou crachá É a
sessão: ``request.user`` é o operador, e ``has_perm`` responde direto. Não há
"conta do dispositivo" com permissões próprias para conferir depois.

Foi assim que o buraco fechou. Até 21/08/2026 existiam duas identidades — a
sessão do dispositivo (no staging, o ``admin`` superusuário) e o operador ativo
guardado num dicionário de sessão — e a permissão era conferida ora contra uma,
ora contra a outra. Como ``is_superuser`` curto-circuita ``has_perm``, os caminhos
que ainda perguntavam ao dispositivo davam chave-mestra a quem chegasse no balcão; e
o cookie de ``.boulangerie.com.br`` levava essa mesma sessão para o Admin na aba
ao lado.

O dispositivo continua sendo reconhecido — mas por CONFIANÇA DE DISPOSITIVO
(``backstage.station_trust``), que diz de onde a requisição veio e não concede
nada. Uma chave que só abre a antessala: com ela, a tela de identificação
aparece; sem uma pessoa identificada, nenhuma leitura passa.

**Duas espécies de estação**, e a segunda não é exceção à regra acima:

* **atendida** — o balcão. Tem gente na frente, e não faz nada sem PIN.
* **autônoma** — o totem. Não há quem digite PIN, então ela age em NOME PRÓPRIO,
  com uma conta declarada no ``Terminal.metadata`` e cujas permissões são dados
  do deployment. Continua valendo que o dispositivo não concede nada: quem concede é
  a conta, e o gate a trata como trata qualquer operador.

  ⚠️ E ela só age na superfície de **Produção**. O cookie de estação vale em
  ``.boulangerie.com.br`` inteiro, então o mesmo tablet que é kiosk de Produção
  leva a confiança para o PDV na aba ao lado. A trava de superfície vive em
  ``station_trust.is_production_surface``, roda dentro de ``station_operator`` —
  por onde todo caminho passa — e é o que impede a conta do totem de virar
  operador no balcão. Sem ela, a estação autônoma reabriria o buraco de 20/08
  com outro nome.
"""

from __future__ import annotations

import logging

from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import BasePermission

from shopman.backstage.station_trust import is_trusted_station, station_operator

logger = logging.getLogger(__name__)

#: Código estável da recusa por estação sem ninguém identificado. A superfície
#: REAGE a ele (sobe a tela de identificação) em vez de casar a mensagem em
#: português, que muda com a copy. Sem um código, a tela só sabia "403" —
#: indistinguível de falta de permissão — e seguia desenhando um PDV vazio
#: enquanto toda leitura era negada.
STATION_LOCKED_CODE = "station_locked"

_MSG_LOCKED = "Estação travada. Identifique-se com PIN ou crachá."
_MSG_FORBIDDEN = "Acesso restrito a operadores."
_MSG_SEM_PERMISSAO = "Operador sem permissão para esta ação."


def deny_production_capability(capability: str, *, detail: str = "") -> None:
    """Return the typed denial contract consumed by every production client.

    ``detail`` troca a frase genérica pela regra da casa quando ela tem nome
    ("Cancelar lote é com o gerente."); o envelope e o código não mudam.
    """
    raise PermissionDenied(
        {
            "detail": detail or "Operador sem capacidade para esta ação de produção.",
            "error": {
                "code": "forbidden",
                "capability": capability,
                "recovery": {
                    "action": "request_access",
                    "label": "Solicitar acesso a um gestor",
                },
            },
        },
        code="forbidden",
    )


def _recusa_travada():
    """Levanta a recusa da estação travada — com código, e sem passar pelo DRF.

    Um gate que só devolve ``False`` deixa o DRF escolher a exceção, e ele
    escolhe pelo estado da AUTENTICAÇÃO: requisição sem ninguém logado vira
    ``NotAuthenticated``, com a mensagem genérica de credencial ausente. Só que
    a estação travada é EXATAMENTE isso — dispositivo reconhecido, ninguém logado —
    então o código que a tela usa para subir a identificação se perdia justo no
    caso para o qual ele existe. Levantar aqui preserva mensagem e código.
    """
    raise PermissionDenied(_MSG_LOCKED, code=STATION_LOCKED_CODE)


def _recusa_sem_permissao():
    """Levanta a recusa por falta de permissão — pelo mesmo motivo da de cima.

    O totem age em nome próprio (``_operador`` resolve a conta pelo
    ``Terminal.metadata``), mas **não passa por authenticator nenhum**: não há
    sessão, porque não há quem digite PIN. Devolver ``False`` aqui deixava o DRF
    aplicar a mesma heurística de autenticação e trocar a recusa por
    ``NotAuthenticated`` — o totem identificado, e sem permissão, recebia
    "As credenciais de autenticação não foram fornecidas".

    Isso já custava a MENSAGEM certa. Passou a custar mais quando o
    ``not_authenticated`` ganhou ``error.code`` (WP-00 Bloco E): a superfície
    reage ao código, e reagiria oferecendo login a um dispositivo que não tem
    login — um caminho que não leva a lugar nenhum.

    Para o operador logado nada muda: ali o DRF já escolhia ``PermissionDenied``
    com esta mesma mensagem. O que muda é que a escolha deixa de depender do
    estado da autenticação para depender do que a recusa É.
    """
    raise PermissionDenied(_MSG_SEM_PERMISSAO)


def _recusa_se_capability_travada(request, capabilities) -> None:
    """A sessão pode estar viva e só ESTA superfície estar trancada."""
    from shopman.backstage.services import operator_session

    if any(operator_session.is_capability_locked(request, code) for code in capabilities):
        _recusa_travada()


def _recusa_se_dispositivo_bloqueado(request) -> None:
    """O Bloquear da Central fecha também o que não tem permissão de superfície.

    Busca, avisos, notificações e a própria Central não declaram capability: para elas
    vale só o bloqueio do dispositivo inteiro.
    """
    from shopman.backstage.services import operator_session

    if operator_session.is_device_locked(request):
        _recusa_travada()


def _capability_travada(request, code: str) -> bool:
    """A superfície está travada, sozinha ou pelo Bloquear do dispositivo (V6-KIT)."""
    from shopman.backstage.services import operator_session

    return operator_session.is_capability_locked(request, code)


def _operador(request):
    """Quem está operando nesta requisição. Uma pergunta, um dono.

    Em geral é simplesmente quem está logado: a pessoa que provou PIN, crachá ou
    senha VIROU a sessão. Há um segundo caso, e ele é uma decisão de desenho, não
    uma exceção: a estação AUTÔNOMA (o totem) não tem ninguém na frente para
    digitar PIN, então ela age em nome próprio, com uma conta que é dela.

    A conta do totem entra em ``request.user`` — e não num segundo lugar ao lado
    dele — porque foi a existência de dois sujeitos que abriu o buraco de 20/08:
    sempre havia um caminho que perguntava para o errado. Aqui a atribuição
    (``_actor``, ``Entry.operator``) sai certa de graça, e o gate de permissão
    trata o totem como trata qualquer operador: pelo que a conta dele PODE.
    """
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated and user.is_staff:
        return user

    totem = station_operator(request)
    if totem is not None:
        # `request.user` é o sujeito que o resto da requisição vai ler. O DRF
        # aceita a atribuição e propaga para o request do Django.
        request.user = totem
        return totem
    return None


class IsBackstageOperator(BasePermission):
    """Alguém identificado, e que é da casa.

    Recusa de dois jeitos, de propósito: LEVANTA ``station_locked`` quando a
    requisição vem de uma estação reconhecida e ninguém se identificou (o balcão
    de manhã), e devolve ``False`` quando nem isso. A tela precisa distinguir
    "peça o PIN" de "você não deveria estar aqui".

    O dispositivo bloqueado pela Central recusa com o mesmo ``station_locked``. A view
    que precisa responder assim mesmo (o próprio Bloquear, a assinatura de push)
    declara ``answers_locked_device = True``.
    """

    message = _MSG_FORBIDDEN

    def has_permission(self, request, view) -> bool:
        if _operador(request) is not None:
            if not getattr(view, "answers_locked_device", False):
                _recusa_se_dispositivo_bloqueado(request)
            return True
        if is_trusted_station(request):
            _recusa_travada()
        return False


class HasBackstagePermission(BasePermission):
    """Confere uma permissão declarada na view, contra QUEM ESTÁ OPERANDO.

    A view declara ``required_permission = "backstage.operate_kds"`` — ou uma
    tupla, e aí TODAS são exigidas (ex.: o painel de caixa do B.I.:
    ``("backstage.view_bi", "cashman.audit_shift")``, porque apuração de caixa é
    mais restrita que o resto do B.I.). Sem declaração, basta ser da casa.

    Não há mais o ramo da "Opção C" (resolver um operador ativo guardado na
    sessão e conferir contra ele): a sessão É do operador, então ``has_perm``
    pergunta para a pessoa certa por construção — e não existe caminho que
    esqueça de perguntar, que era como o buraco nascia.

    As duas recusas LEVANTAM, em vez de devolver ``False``: estação travada com
    ``station_locked``, falta de permissão com a mensagem própria. Devolver
    ``False`` entrega a escolha da exceção ao DRF, que decide pelo estado da
    autenticação e não pelo que a recusa é — e o totem, que opera sem sessão,
    recebia as duas recusas travestidas de credencial ausente.
    """

    message = _MSG_FORBIDDEN

    def has_permission(self, request, view) -> bool:
        self.message = _MSG_FORBIDDEN
        operador = _operador(request)
        if operador is None:
            if is_trusted_station(request):
                _recusa_travada()
            return False
        # Antes das permissões: a view que não declara nenhuma ("basta ser da casa")
        # não tem capability para travar, e o dispositivo bloqueado vale para ela.
        _recusa_se_dispositivo_bloqueado(request)
        perms = _required_codes(getattr(view, "required_permission", None))
        _recusa_se_capability_travada(request, perms)
        if not all(operador.has_perm(code) for code in perms):
            _recusa_sem_permissao()
        return True


class HasAnyBackstagePermission(BasePermission):
    """Como ``HasBackstagePermission``, mas basta UMA das permissões declaradas.

    A view declara ``any_permission = ("backstage.operate_kds",
    "cashman.operate_pos")``. Existe para o gesto que duas telas legítimas
    fazem com a mesma régua de servidor — o "Pronto" da estação sem tela, que
    a Saída (KDS) e o PDV dão. O critério de QUAL ticket pode ser concluído
    mora no serviço, não aqui: aqui se decide só quem está operando.
    """

    message = _MSG_FORBIDDEN

    def has_permission(self, request, view) -> bool:
        operador = _operador(request)
        if operador is None:
            if is_trusted_station(request):
                _recusa_travada()
            return False
        _recusa_se_dispositivo_bloqueado(request)
        perms = _required_codes(getattr(view, "any_permission", None))
        if not perms:
            return True
        permitted = tuple(code for code in perms if operador.has_perm(code))
        if not permitted:
            _recusa_sem_permissao()
        if all(_capability_travada(request, code) for code in permitted):
            _recusa_travada()
        return True


class HasOrderBoardAccess(BasePermission):
    """O quadro do Gestor e os gestos da Saída: quem gerencia pedidos ou quem expede.

    SUITE-UX §15/§16: a Saída da Cozinha virou a coluna Saída do Gestor, e quem a
    operava com ``backstage.operate_kds`` continua operando, sem ganhar o resto
    do Gestor. Esta classe decide só QUEM entra; o que quem só expede pode fazer
    em cada pedido é régua do serviço (``operator_orders.expedite_refusal``) e
    sai nas ações da projeção.

    A trava é a do Gestor (``shop.manage_orders``, a primeira das alternativas
    que a superfície pede): travar o Gestor tranca o quadro para os dois, e a
    trava da Cozinha não tranca o Gestor.
    """

    message = _MSG_FORBIDDEN

    def has_permission(self, request, view) -> bool:
        from shopman.backstage.permissions import ORDER_BOARD_PERMISSIONS

        operador = _operador(request)
        if operador is None:
            if is_trusted_station(request):
                _recusa_travada()
            return False
        if not any(operador.has_perm(code) for code in ORDER_BOARD_PERMISSIONS):
            _recusa_sem_permissao()
        _recusa_se_capability_travada(request, ORDER_BOARD_PERMISSIONS[:1])
        return True


class HasProductionCapability(BasePermission):
    """Authorize one explicit production capability against the active actor.

    The resolved object is attached to the request so the view serializes and
    enforces the same decision.  Permission caches remain request-scoped: a
    revoked Django grant is observed on the next refresh or action.
    """

    message = "Operador sem capacidade para esta ação de produção."

    def has_permission(self, request, view) -> bool:
        operador = _operador(request)
        if operador is None:
            if is_trusted_station(request):
                _recusa_travada()
            return False

        _recusa_se_capability_travada(request, ("backstage.operate_production",))

        from shopman.backstage.projections.production import resolve_production_access
        from shopman.backstage.station_trust import station_ref

        access = resolve_production_access(
            operador,
            trusted_station_ref=station_ref(request),
        )
        request.production_access = access
        capability = str(getattr(view, "required_production_capability", "can_access_board"))
        if not getattr(access, capability, False):
            deny_production_capability(capability)
        return True


class HasMarketingCapability(BasePermission):
    """Capability gate do Marketing com transição legada deny-safe.

    Views declaram ``permission_map`` por método HTTP. A antiga
    ``shop.manage_campaigns`` só mantém leitura/edição/preview durante a janela
    de migração; nunca autoriza aprovação, publicação, fire, teste ou config.
    Cada decisão divergente é registrada sem payload nem PII para comparação do
    modo de auditoria antes de a permissão ampla sair do runtime.
    """

    message = _MSG_FORBIDDEN
    legacy_permission = "shop.manage_campaigns"
    legacy_safe_permissions = frozenset({
        "shop.view_marketing",
        "shop.edit_marketing_campaigns",
        "shop.edit_marketing_templates",
        "shop.preview_marketing_audience",
    })

    def has_permission(self, request, view) -> bool:
        self.message = _MSG_FORBIDDEN
        operador = _operador(request)
        if operador is None:
            if is_trusted_station(request):
                _recusa_travada()
            return False

        resolver = getattr(view, "get_required_permissions", None)
        declared = resolver(request) if callable(resolver) else getattr(
            view, "required_permission", None
        )
        required = _required_codes(declared)
        _recusa_se_capability_travada(request, ("shop.view_marketing",))
        missing = tuple(code for code in required if not operador.has_perm(code))
        if not missing:
            return True

        has_legacy = operador.has_perm(self.legacy_permission)
        safe_fallback = has_legacy and set(required).issubset(self.legacy_safe_permissions)
        decision = "legacy_safe_allow" if safe_fallback else "deny"
        reason = "legacy_permission" if has_legacy else "missing_capability"
        logger.info(
            "marketing.authorization_diff decision=%s reason=%s actor=%s "
            "method=%s path=%s required=%s",
            decision,
            reason,
            operador.pk,
            request.method,
            request.path,
            ",".join(required),
        )
        if safe_fallback:
            return True

        from shopman.shop.services.marketing_security import record_security_denial

        record_security_denial(actor=operador, reason_code=reason)

        self.message = "Operador sem capacidade para esta ação de Marketing."
        return False


class IsTrustedStation(BasePermission):
    """A requisição vem de um dispositivo que a loja reconhece — e só isso.

    É o gate da ANTESSALA: listar quem pode destravar, mostrar o estado da trava,
    receber o PIN. Nada além disso, e nada que mexa em dinheiro, estoque ou
    pedido.

    Precisa existir porque, com uma identidade só, o balcão travado não tem
    ninguém logado: exigir sessão aqui tornaria o destrave inalcançável e a loja
    não abriria de manhã. Quem já está identificado também passa — o operador
    troca de turno sem o dispositivo deixar de ser confiável.
    """

    message = "Este dispositivo não é uma estação da loja."

    def has_permission(self, request, view) -> bool:
        # `_operador` PRIMEIRO, e a ordem é o bug: com `is_trusted_station` na
        # frente, o `or` curto-circuita e a estação autônoma nunca resolve a
        # própria conta — a antessala responderia "travada" a um totem que não
        # tem quem digite PIN.
        return bool(_operador(request) is not None or is_trusted_station(request))


def _required_codes(perm) -> tuple[str, ...]:
    """``None`` → nada exigido; string → uma; tupla/lista → todas."""
    if perm is None:
        return ()
    if isinstance(perm, str):
        return (perm,)
    return tuple(perm)


class CanViewOperatorAlerts(BasePermission):
    """Qualquer persona de operador que possa ver alertas.

    Embrulha o predicado canônico ``can_view_operator_alerts`` (da casa + alguma
    capacidade de operador) para os endpoints de alerta compartilharem a mesma
    regra do badge da sidebar.
    """

    message = _MSG_FORBIDDEN

    def has_permission(self, request, view) -> bool:
        from shopman.backstage.permissions import can_view_operator_alerts

        operador = _operador(request)
        if operador is None or not can_view_operator_alerts(operador):
            return False
        _recusa_se_dispositivo_bloqueado(request)
        return True
