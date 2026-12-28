"""Operator identification via PIN or badge for backstage surfaces.

Thin policy layer over doorman's generic ``PinCredential``: which staff users may
operate, and resolving/verifying a credential (PIN typed, or badge scanned) for a
given permission. No credential storage lives here — credentials belong to
doorman. Shared across every operational surface (POS/KDS/orders/production).

Modelo de autorização (D1-B, 21/08/2026): **uma identidade só**. Quem prova o PIN
ou passa o crachá vira a sessão (``login``), e é contra essa pessoa que toda
permissão é conferida. O dispositivo é reconhecido por confiança de dispositivo
(``backstage.station_trust``), que diz de onde a requisição veio e não concede nada.

Existiu aqui um par ``set_active_operator``/``resolve_active_operator_user`` que
guardava um segundo sujeito num dicionário de sessão, ao lado da conta logada.
Duas identidades significam que sempre há um caminho que pergunta para a errada —
foi assim que o balcão logado como ``admin`` deu chave-mestra a quem chegasse.
"""

from __future__ import annotations

import logging

from django.contrib.auth import get_user_model
from shopman.doorman.models import PinCredential
from shopman.utils.formatting import format_clock

from shopman.backstage.permissions import can_audit_cash

logger = logging.getLogger(__name__)

User = get_user_model()

OPERATE_POS = "cashman.operate_pos"
ADJUST_SHIFT = "cashman.adjust_shift"

#: O PIN da casa tem EXATAMENTE 4 dígitos (dono, 22/11/2026, #3223: "já estava
#: decidido"). A regra mora aqui e não no doorman: o doorman sabe só o mínimo
#: (``DOORMAN.PIN_MIN_LENGTH``), e todo PIN que esta casa grava passa por esta
#: camada (troca, reset, PIN provisório, ``set_operator_pin``). O PIN antigo, de
#: até 8, continua abrindo até a troca, que é obrigatória (``backstage.0101``).
OPERATOR_PIN_DIGITS = 4


def validate_operator_pin(raw_pin: str) -> str:
    """O PIN novo, se tem exatamente :data:`OPERATOR_PIN_DIGITS` dígitos; senão recusa."""
    from shopman.doorman.models import PinCredentialError

    pin = str(raw_pin or "").strip()
    if len(pin) != OPERATOR_PIN_DIGITS or not pin.isdigit():
        raise PinCredentialError(f"O PIN tem {OPERATOR_PIN_DIGITS} dígitos.")
    return pin


def pin_digits(user) -> int | None:
    """O PIN desta pessoa é de 4 fixos? :data:`OPERATOR_PIN_DIGITS`, ou ``None``.

    É a marca que deixa o teclado enviar sozinho no último dígito. Toda credencial
    que existia antes da regra nasceu com troca obrigatória (``backstage.0101``), e
    todo PIN gravado depois passa por :func:`validate_operator_pin` ou é o
    provisório (que também pede troca). Então a credencial SEM troca pendente é,
    por construção, de 4 fixos. Sem credencial, ou com troca pendente, ``None``:
    o teclado segue com o Confirmar, e o PIN antigo de 6 continua entrando.
    """
    try:
        credential = user.pin_credential
    except (PinCredential.DoesNotExist, AttributeError):
        # silêncio-deliberado: sem credencial não há PIN; o teclado segue com o Confirmar
        return None
    if not credential.pin_hash or credential.must_change:
        return None
    return OPERATOR_PIN_DIGITS


def operator_card(user) -> dict:
    """Projeção pública de um operador — o que a tela pode mostrar dele.

    Sobreviveu à queda da Opção C porque nunca foi parte dela: é o cartão que a
    antessala usa no seletor de quem destrava e que o PDV usa no chip de quem
    está operando. O que mudou é de onde vem o argumento — antes, do dicionário
    de sessão do "operador ativo"; hoje, de ``request.user``, que É o operador.
    """
    return {
        "id": user.pk,
        "username": user.get_username(),
        "name": user.get_full_name().strip() or user.get_username(),
        # O teclado envia sozinho no último dígito de quem tem PIN de 4 fixos (#3223).
        "pin_digits": pin_digits(user),
    }


def eligible_operators(*, perm: str = OPERATE_POS):
    """Active staff users with a credential who may operate the given surface.

    ``perm`` filters to the surface's permission (default POS). Pass ``None`` for
    every credentialed staff operator (the per-action gate enforces the rest).

    Superusuário entra na lista quando tem PIN cadastrado: ver ``_eligible``.
    """
    from shopman.backstage.permissions import surface_perm_codes

    qs = User.objects.filter(is_staff=True, is_active=True, pin_credential__isnull=False)
    codes = surface_perm_codes(perm)
    if codes:
        # ``a|b``: quem tem qualquer uma das permissões da superfície.
        allowed = User.objects.none()
        for code in codes:
            allowed = allowed | User.objects.with_perm(
                code,
                is_active=True,
                backend="django.contrib.auth.backends.ModelBackend",
            )
        qs = qs.filter(pk__in=allowed.values("pk"))
    return qs.order_by("first_name", "username").distinct()


def _eligible(user, perm: str | None) -> bool:
    if user is None or not user.is_active or not user.is_staff:
        return False
    # Superusuário destrava por PIN e por crachá como qualquer operador, e assina
    # "Quem autoriza?". O destrave é ``login()`` de verdade como a pessoa: a sessão
    # cicla e nada do operador anterior atravessa. O PIN é individual, guardado em
    # HMAC, com limite de tentativas e bloqueio. O risco que sobra (alguém ver o
    # dono digitar) é o mesmo de qualquer gerente. O risco concreto era o PIN
    # compartilhado do seed, e esse continua fechado: ``setup_operators`` não dá
    # PIN nem crachá ao superusuário, o dono cadastra o dele. Continuam recusando
    # superusuário a emissão de PIN e crachá por outra pessoa (``ensure_may_issue_credential``) e o
    # ``station_trust.autonomous_operator_for`` (terminal autônomo nunca age como
    # superusuário).
    from shopman.backstage.permissions import has_surface_perm

    return has_surface_perm(user, perm)


def _verify_with_perm(user, raw_pin: str, perm: str | None) -> bool:
    if not _eligible(user, perm):
        return False
    try:
        cred = user.pin_credential
    except PinCredential.DoesNotExist:
        # silêncio-deliberado: sem credencial, o PIN não confere
        return False
    return cred.verify(raw_pin)


def is_eligible_operator(user, *, required_perm: str | None = OPERATE_POS) -> bool:
    """True if ``user`` may operate with ``required_perm`` (sem olhar o PIN)."""
    return _eligible(user, required_perm)


def pin_locked_until(user):
    """Até quando o PIN de ``user`` está bloqueado por tentativas, ou ``None``."""
    if user is None:
        return None
    try:
        cred = user.pin_credential
    except PinCredential.DoesNotExist:
        # silêncio-deliberado: sem credencial não há bloqueio
        return None
    return cred.locked_until if cred.is_locked else None


def pin_locked_message(locked_until) -> str:
    """A frase do PIN bloqueado: até que horas, e quem resolve antes disso.

    Uma frase só para a trava, a troca de PIN e o "Perdi meu crachá". Antes do
    beta de 05/11 a trava respondia "Identificação inválida." também para o PIN
    CERTO de quem estava bloqueado, e a pessoa seguia tentando, o que estende o
    bloqueio (ele é progressivo).
    """

    hora = format_clock(locked_until)
    return f"PIN bloqueado por tentativas até {hora}. Peça a um gerente para desbloquear."


def verify_operator_pin(user, raw_pin: str, *, required_perm: str | None = OPERATE_POS) -> bool:
    """True if ``user`` is an eligible operator (for ``required_perm``) and the PIN matches."""
    return _verify_with_perm(user, raw_pin, required_perm)


def resolve_operator_by_badge(raw_token: str, *, required_perm: str | None = OPERATE_POS):
    """Resolve the operator whose badge matches, eligible for ``required_perm``, or None.

    The badge is a possession-based alternative to typing the PIN (a barcode on the
    operator's crachá). Eligibility (active/staff/perm) is enforced here.
    """
    user = PinCredential.resolve_by_badge(raw_token)
    return user if _eligible(user, required_perm) else None


def unlock_refusal_detail(target_user, *, badge: bool) -> str:
    """A frase da recusa do destrave, dita a quem está no balcão.

    "Identificação inválida." não dizia se foi o PIN, nem que a trava vem depois
    de poucas tentativas (beta 05/11/2026, PDV-24). O PIN errado diz quantas
    restam; a conta travada diz que esperar resolve. Lida DEPOIS da verificação,
    que já contou a falha.
    """
    if badge:
        return "Crachá não reconhecido. Passe de novo ou digite o PIN."
    return wrong_pin_detail(target_user)


def wrong_pin_detail(user, *, lead: str = "PIN incorreto.") -> str:
    """A frase de quem errou o PIN dele mesmo: o fato e quantas tentativas restam.

    Uma frase só para as três portas em que a pessoa digita o próprio PIN (destrave,
    troca de PIN, "Perdi meu crachá"): as três contam para a mesma trava, e só o
    destrave dizia quantas restavam (#2382, PDV-20). A conta é do doorman
    (``PinCredential.attempts_remaining``). Lida DEPOIS da verificação, que já
    contou a falha.
    """
    try:
        credential = PinCredential.objects.get(user=user) if user is not None else None
    except PinCredential.DoesNotExist:
        credential = None
    if credential is None:
        return f"{lead} Confira e tente de novo."
    if credential.is_locked:
        return "PIN travado por excesso de tentativas. Aguarde alguns minutos ou chame o gerente."
    remaining = credential.attempts_remaining
    if remaining == 1:
        return f"{lead} Resta 1 tentativa antes da trava."
    if remaining > 1:
        return f"{lead} Restam {remaining} tentativas antes da trava."
    return f"{lead} Confira e tente de novo."


#: Quem assina o fechamento de um lote com falta de insumo (decisão 3 do dono,
#: D-042): a Gerente e o Dono, escolhidos da lista, cada um com o próprio PIN.
OVERRIDE_PRODUCTION_SHORTAGE = "backstage.override_production_shortage"


def shortage_authorizers() -> list[dict]:
    """A lista de quem pode autorizar a falta de insumo, para o operador escolher."""
    return [operator_card(user) for user in eligible_operators(perm=OVERRIDE_PRODUCTION_SHORTAGE)]


def shortage_authorizer(username: str):
    """O usuário que ainda pode autorizar a falta, ou ``None``."""
    user = User.objects.filter(username=str(username or "").strip()).first()
    return user if _eligible(user, OVERRIDE_PRODUCTION_SHORTAGE) else None


def verify_shortage_authorizer_pin(user, raw_pin: str) -> bool:
    """True se ``user`` pode autorizar a falta e o PIN é o dele."""
    return _verify_with_perm(user, raw_pin, OVERRIDE_PRODUCTION_SHORTAGE)


# ── PIN self-service (change) + manager reset ────────────────────────────────

MANAGE_OPERATORS = "cashman.manage_operators"


class PinChangeError(ValueError):
    """A self-service PIN change/reset failed, with a stable ``code`` for the UI."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def forced_pin_change_enabled() -> bool:
    """A loja exige a troca do PIN temporário antes de operar? (``Shop.operator_pin_forced_change``).

    Interruptor da loja, não do doorman: o doorman guarda o fato (``must_change``) e
    a casa decide se cobra. Desligado (testes antes da abertura, decisão do dono de
    21/12/2026), o temporário vale como PIN; religado na véspera do go-live, quem não
    trocou é cobrado no próximo destrave. Sem loja cadastrada, vale o padrão: exige.
    """
    from shopman.shop.models import Shop

    shop = Shop.load()
    return True if shop is None else bool(shop.operator_pin_forced_change)


def pin_must_change(user) -> bool:
    """Whether ``user`` was handed a temp PIN and must rotate it before operating."""
    if user is None:
        return False
    try:
        must_change = bool(user.pin_credential.must_change)
    except PinCredential.DoesNotExist:
        # silêncio-deliberado: sem credencial não há PIN provisório para trocar
        return False
    return must_change and forced_pin_change_enabled()


def resolve_target_for_pin_change(request, operator_id=None):
    """De quem é o PIN que está sendo trocado: o ``operator_id`` explícito, ou quem está logado.

    O id explícito atende a troca forçada da tela de identificação (PIN temporário
    como "atual"), quando ainda não há ninguém logado. Não é escalada: a troca
    continua exigindo provar o PIN atual daquele operador.
    """
    raw_id = str(operator_id or "").strip()
    if raw_id:
        return User.objects.filter(pk=raw_id, is_active=True, is_staff=True).first()
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated and user.is_staff:
        return user
    return None


def change_own_pin(user, current_pin: str, new_pin: str) -> None:
    """Prove the current PIN and rotate to a new one (self-service).

    Proving ``current_pin`` *is* the authorization — you can only rotate a PIN you
    already know. A wrong current PIN counts toward lockout (brute-force defense).
    ``set_pin`` clears ``must_change``, so a real rotation satisfies a forced change.
    Raises :class:`PinChangeError` (wrong/locked/no credential) or
    :class:`PinCredentialError` (new PIN violates policy).
    """
    if user is None:
        raise PinChangeError("no_credential", "Operador não identificado.")
    try:
        cred = user.pin_credential
    except PinCredential.DoesNotExist:
        raise PinChangeError(
            "no_credential", "Você ainda não tem um PIN. Peça ao gerente para provisionar."
        ) from None
    if cred.is_locked:
        raise PinChangeError("locked", pin_locked_message(cred.locked_until))
    if not cred.verify(current_pin):
        raise PinChangeError("invalid_current", wrong_pin_detail(user, lead="PIN atual incorreto."))
    # Trocar pelo mesmo PIN não é troca: a tela diria "PIN atualizado" e nada mudou
    # (beta 05/11, PDV-26). Conferido DEPOIS de provar o atual, para a recusa não
    # virar um oráculo do PIN de ninguém.
    if new_pin.strip() == current_pin.strip():
        raise PinChangeError("same_pin", "Escolha um PIN diferente do atual.")
    # O novo tem 4 dígitos (#3223); o doorman confere o resto (só dígitos) no set_pin.
    cred.set_pin(validate_operator_pin(new_pin))


def _generate_temp_pin() -> str:
    """A random numeric temp PIN with the house length (:data:`OPERATOR_PIN_DIGITS`)."""
    import secrets

    return "".join(secrets.choice("0123456789") for _ in range(OPERATOR_PIN_DIGITS))


def ensure_may_issue_credential(actor, target_user) -> None:
    """Quem pede pode emitir o PIN ou o crachá DESTA pessoa? Senão, :class:`PinChangeError`.

    ``cashman.manage_operators`` (a Gerente) cuida da credencial da equipe, não da de
    quem pode mais do que ela: PIN e crachá são pessoais e assinam em nome da pessoa.
    Uma régua só para reset, primeiro PIN e crachá. A própria pessoa cuida da sua;
    ``actor`` ausente não é ninguém.
    """
    if actor is not None and actor.pk == target_user.pk:
        return
    if getattr(target_user, "is_superuser", False):
        code = "superuser_target"
        detail = (
            "Esta conta administra o sistema: o PIN e o crachá dela só a própria pessoa "
            'cria. O PIN, em "Criar ou trocar meu PIN"; o crachá, em "Emitir crachá".'
        )
    elif can_audit_cash(target_user) and not (actor is not None and can_audit_cash(actor)):
        # O Dono desta casa é quem confere o caixa, a mesma régua da senha na trava.
        code = "owner_target"
        detail = (
            "Esta conta é do Dono: o PIN e o crachá dela só outro Dono ou quem "
            "administra o sistema pode emitir."
        )
    else:
        return
    logger.error(
        "Credencial de operador recusada: a conta de destino pode mais do que quem pediu.",
        extra={"target": getattr(target_user, "username", "?"), "refusal": code},
    )
    raise PinChangeError(code, detail)


def record_credential_change(actor, operator, message: str) -> None:
    """Deixa no histórico do Admin quem mexeu na credencial de quem, e quando.

    É onde se compara, depois, o que foi feito com quem estava trabalhando. Vai para o
    ``LogEntry`` do Django, o histórico que o próprio Admin já mostra: sem model novo,
    sem migração, e visível onde alguém procuraria.
    """
    from django.contrib.admin.models import CHANGE, LogEntry
    from django.contrib.contenttypes.models import ContentType

    # `create` direto, não o helper: `log_action` saiu do Django e o substituto
    # (`log_actions`) mudou de assinatura entre versões.
    LogEntry.objects.create(
        user_id=actor.pk,
        content_type=ContentType.objects.get_for_model(operator),
        object_id=str(operator.pk),
        object_repr=operator.get_username(),
        action_flag=CHANGE,
        change_message=message,
    )


def reset_operator_pin(target_user, *, temp_pin: str | None = None, actor=None) -> str:
    """Manager reset: set a temp PIN on ``target_user`` and force a change on first use.

    Returns the temp PIN (generated when not supplied) — shown to the manager once,
    never stored in plaintext. The gate (``manage_operators``) is the caller's; whether
    ``actor`` may touch THIS person is :func:`ensure_may_issue_credential`. Raises
    :class:`PinChangeError` on a bad target or :class:`PinCredentialError` when a
    supplied temp PIN violates policy.
    """
    if target_user is None or not getattr(target_user, "is_active", False):
        raise PinChangeError("no_target", "Operador não encontrado.")
    ensure_may_issue_credential(actor, target_user)
    temp = validate_operator_pin(temp_pin) if (temp_pin or "").strip() else _generate_temp_pin()
    PinCredential.validate_raw(temp)  # policy check before writing (raises PinCredentialError)
    PinCredential.set_for(target_user, temp, must_change=True)
    return temp


def operators_without_pin():
    """Quem é da equipe e ainda não tem PIN: fora de toda trava e sem linha para o "Resetar PIN"."""
    return User.objects.filter(
        is_staff=True, is_active=True, is_superuser=False, pin_credential__isnull=True
    ).order_by("first_name", "username")


def issue_first_pin(target_user, *, actor=None) -> str:
    """O primeiro PIN (o temporário do reset), conferido e gravado sob a trava da pessoa.

    Dois gerentes ao mesmo tempo não geram dois PINs (o segundo invalidaria o já
    entregue), e quem saiu da equipe depois de aberto o diálogo não ganha nenhum.
    """
    from django.db import transaction

    pk = getattr(target_user, "pk", None)
    with transaction.atomic():
        alvo = User.objects.select_for_update().filter(pk=pk).first()  # o estado de agora, travado
        if alvo is None or not operators_without_pin().filter(pk=pk).exists():
            if PinCredential.objects.filter(user_id=pk).exists():
                raise PinChangeError("already_has_pin", "Esta pessoa já tem PIN: use Resetar PIN na lista.")
            raise PinChangeError("not_team", "Esta pessoa não está na equipe ativa.")
        return reset_operator_pin(alvo, actor=actor)


def issue_operator_badge(target_user, *, actor) -> str:
    """Sorteia o crachá de ``target_user`` e devolve o código, uma vez.

    O crachá anterior deixa de valer. A mesma régua do PIN
    (:func:`ensure_may_issue_credential`): os dois abrem a mesma sessão.
    """
    if target_user is None or not getattr(target_user, "is_active", False):
        raise PinChangeError("no_target", "Esta conta está desativada. Reative a pessoa antes de emitir o crachá.")
    ensure_may_issue_credential(actor, target_user)
    return PinCredential.issue_badge(target_user)


def issue_own_temp_pin(user) -> str:
    """Gera um PIN temporário para QUEM PEDIU, e só para essa pessoa.

    É a porta de entrada do dono no balcão. O superusuário destrava por PIN, mas
    não tinha como ganhar um: o app no ar não tem console (``set_operator_pin``
    não serve), o Admin não cria credencial à mão e ``reset_operator_pin`` recusa
    alvo superusuário — de propósito, porque ali quem pede é o gerente e quem
    recebe o PIN em claro é outra pessoa.

    Aqui não existe "outra pessoa": o alvo é sempre o próprio ``user``, que já
    provou a senha para chegar ao Admin. Por isso não há escalada, e a mesma
    regra serve para superusuário e para qualquer staff. O PIN nasce com
    ``must_change``: a tela de bloqueio obriga a troca no primeiro destrave, e o
    número que apareceu na tela deixa de valer.

    Levanta :class:`PinChangeError` (``not_operator``) para conta inativa ou sem
    ``is_staff`` — quem não é operador não ganha PIN de balcão.
    """
    if user is None or not getattr(user, "is_active", False) or not getattr(user, "is_staff", False):
        raise PinChangeError("not_operator", "Só uma conta ativa da equipe pode ter PIN.")
    temp = _generate_temp_pin()
    PinCredential.set_for(user, temp, must_change=True)
    return temp
