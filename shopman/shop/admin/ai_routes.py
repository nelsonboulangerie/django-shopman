"""As rotas de IA da loja na página Integrações: uma lista por função, sem JSON (#2843).

``Shop.ai_routes`` continua sendo a fonte (``shopman.shop.ai`` lê dali): esta página só
troca o campo JSON por duas listas por função, a conexão e o modelo, e mostra ao lado se a
função está pronta, com o motivo que ``ai.explain`` daria. Rota que aponta para conexão
inativa, sem chave ou não liberada vira aviso no topo, com o botão que resolve.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlparse

from django import forms
from django.urls import reverse
from django.utils.html import format_html
from shopman.utils import unfold_component
from unfold.widgets import UnfoldAdminSelectWidget, UnfoldAdminTextareaWidget

from shopman.shop import ai
from shopman.shop.services.ai_pricing import LLM_PRICES

#: A rota que vale para a função sem rota própria (nunca para o Jev, de outro formato).
DEFAULT_ROUTE = "default"
ROUTE_KEYS = (DEFAULT_ROUTE, *ai.PURPOSES)

ROUTE_LABELS = {DEFAULT_ROUTE: "Padrão: as funções sem rota própria", **ai.PURPOSES}

#: O fornecedor de cada família de modelo da tabela de preços: modelo de um não roda na
#: conexão do outro. O nome é o do domínio do provedor; o endereço mesmo só a porta conhece.
MODEL_VENDORS = {"claude-": "anthropic", "deepseek-": "deepseek"}

#: O que só a conversa com o cliente escolhe além do modelo. Quem confere a resposta pensa sempre, e por isso não está aqui.
VOICE = "ai_route_conversation_voice"
THINKING = {key: f"ai_route_{key}_thinking" for key in ("conversation", "conversation_second")}
THINKING_CHOICES = [("", "O padrão do modelo"), ("disabled", "Responde direto, sem pensar antes")]


def connection_field(key: str) -> str:
    return f"ai_route_{key}_connection"


def model_field(key: str) -> str:
    return f"ai_route_{key}_model"



def _protocol(key: str) -> str:
    from shopman.shop.models import AIProtocol

    return AIProtocol.JEV if key in ai.JEV_PURPOSES else AIProtocol.ANTHROPIC


def form_fields() -> dict[str, forms.Field]:
    """Os campos da página. As opções dependem das conexões e entram no ``__init__``."""
    fields: dict[str, forms.Field] = {}
    for key in ROUTE_KEYS:
        fields[connection_field(key)] = forms.ChoiceField(
            label=ROUTE_LABELS[key],
            required=False,
            choices=(),
            widget=UnfoldAdminSelectWidget,
        )
        fields[model_field(key)] = forms.ChoiceField(
            label="Modelo",
            required=False,
            choices=(),
            widget=UnfoldAdminSelectWidget,
        )
        if key in THINKING:
            fields[THINKING[key]] = forms.ChoiceField(
                label="Raciocínio", required=False, choices=THINKING_CHOICES, widget=UnfoldAdminSelectWidget)
        if key == "conversation":
            fields[VOICE] = forms.CharField(
                label="Voz de quem escreve ao cliente", required=False, widget=UnfoldAdminTextareaWidget(attrs={"rows": 6}),
                help_text="Como a Concierge nova fala. Vale só para a conversa: a voz do catálogo e dos anúncios fica em Marca e aparência. "
                          "Vazia, ela não atende, e a conversa vai para a equipe.")
    return fields


def field_names() -> tuple[str, ...]:
    return tuple(form_fields())


def _routes_of(instance) -> dict:
    routes = getattr(instance, "ai_routes", None)
    return routes if isinstance(routes, dict) else {}


def _connection_label(connection, key: str) -> str:
    notes = []
    if not connection.api_key_last4:
        notes.append("sem chave")
    if key in ai.CUSTOMER_TEXT_PURPOSES and not connection.customer_text_approved:
        notes.append("não liberada para mensagem de cliente")
    suffix = f" ({', '.join(notes)})" if notes else ""
    return f"{connection.name} · {connection.ref}{suffix}"


def _empty_connection_label(key: str) -> str:
    if key == DEFAULT_ROUTE:
        return "Sem rota padrão: a única conexão ativa"
    if key in ai.JEV_PURPOSES:
        return "Sem rota própria: a única conexão Jev ativa"
    return "Sem rota própria: a rota padrão"


def connection_choices(key: str, current: str) -> list[tuple[str, str]]:
    """Só conexão ativa do formato da função; a gravada que saiu da lista fica, marcada."""
    from shopman.shop.models import AIConnection

    active = AIConnection.objects.filter(is_active=True, protocol=_protocol(key)).order_by("name", "ref")
    choices = [("", _empty_connection_label(key))]
    choices += [(connection.ref, _connection_label(connection, key)) for connection in active]
    if current and current not in {ref for ref, _label in choices}:
        choices.append((current, f"{current} ({why_unusable(key, current)})"))
    return choices


def model_choices(key: str, current: str) -> list[tuple[str, str]]:
    """Os modelos com preço conhecido e os das conexões ativas do formato."""
    from shopman.shop.models import AIConnection

    known = [] if key in ai.JEV_PURPOSES else list(LLM_PRICES)
    known += [
        model
        for model in AIConnection.objects.filter(is_active=True, protocol=_protocol(key))
        .exclude(model="")
        .order_by("model")
        .values_list("model", flat=True)
        .distinct()
        if model not in known
    ]
    if current and current not in known:
        known.append(current)
    return [("", "O modelo da conexão"), *((model, model) for model in known)]


#: O nome curto de cada formato, para dizer qual é o da conexão e qual a função pede.
PROTOCOL_NAMES = {"anthropic": "Anthropic", "jev": "Jev"}


def why_unusable(key: str, ref: str) -> str:
    """A causa que vale para ESTA conexão: não existe mais, é de outro formato, ou está inativa.

    ``ai.explain`` junta as três numa frase só ("que não existe, está inativa ou é de outro
    formato"), e quem lê teria de adivinhar qual. Aqui a conexão é lida e a causa é uma.
    """
    from shopman.shop.models import AIConnection

    connection = AIConnection.objects.filter(ref=ref).first()
    if connection is None:
        return "não existe mais"
    wanted = _protocol(key)
    if connection.protocol != wanted:
        have = PROTOCOL_NAMES.get(connection.protocol, connection.protocol)
        return f"é do formato {have}, não {PROTOCOL_NAMES.get(wanted, wanted)}"
    if not connection.is_active:
        return "está inativa"
    return "não pode ser usada"


def _route_ref(purpose: str) -> str:
    """A conexão da rota que vale para a função: a dela, ou a padrão (nunca para o Jev)."""
    routes = _routes_of(_shop())
    for key in (purpose, DEFAULT_ROUTE):
        route = routes.get(key)
        if key == DEFAULT_ROUTE and purpose in ai.JEV_PURPOSES:
            continue
        if isinstance(route, dict) and route.get("connection"):
            return str(route["connection"])
    return ""


def concrete_reason(purpose: str, reason: str) -> str:
    """O motivo de ``ai.explain`` com a causa concreta e sem a chave interna da função."""
    ref = _route_ref(purpose)
    if ref and f"aponta para a conexão '{ref}'" in reason:
        return f"a rota aponta para a conexão '{ref}', que {why_unusable(purpose, ref)}"
    reason = reason.replace(f"a rota de IA '{purpose}' aponta", "a rota aponta")
    # O caminho escrito sai: o botão ao lado já leva lá. O formato sai com o nome, não a chave.
    reason = reason.replace(" (Admin → Conexões de IA)", "")
    reason = reason.replace("; diga qual usar em Loja → rotas de IA", "; escolha qual na lista desta função")
    for key, name in PROTOCOL_NAMES.items():
        reason = reason.replace(f"no formato {key}", f"no formato {name}")
    return reason


def set_initial(form) -> None:
    """Preenche opções e valores gravados. Página sem estes campos não é tocada."""
    if connection_field(DEFAULT_ROUTE) not in form.fields:
        return
    routes = _routes_of(form.instance)
    for key in ROUTE_KEYS:
        route = routes.get(key) if isinstance(routes.get(key), dict) else {}
        connection = str(route.get("connection") or "")
        model = str(route.get("model") or "")
        form.fields[connection_field(key)].choices = connection_choices(key, connection)
        form.fields[connection_field(key)].initial = connection
        form.fields[model_field(key)].choices = model_choices(key, model)
        form.fields[model_field(key)].initial = model
        if key in THINKING:
            kind = str((route.get("thinking") or {}).get("type") or "")
            form.fields[THINKING[key]].choices = THINKING_CHOICES + ([] if kind in dict(THINKING_CHOICES) else [(kind, kind)])
            form.fields[THINKING[key]].initial = kind
        # A situação da função, embaixo da lista dela (o Unfold mostra o texto de ajuda com ``safe``).
        form.fields[connection_field(key)].help_text = status_html(key)
    form.fields[VOICE].initial = (routes.get("conversation") or {}).get("voice", "")


def _model_vendor(model: str) -> str:
    for prefix, vendor in MODEL_VENDORS.items():
        if model.startswith(prefix) and model in LLM_PRICES:
            return vendor
    return ""


def _vendor_of_host(host: str) -> str:
    """O nome do provedor pelo domínio do endereço: o rótulo antes do sufixo."""
    labels = host.lower().split(".")
    return labels[-2] if len(labels) >= 2 else ""


def _known_vendors() -> dict[str, str]:
    """Provedor → host, dos endereços que a porta de IA conhece (``ai.EXTRAS_BY_HOST``)."""
    return {_vendor_of_host(host): host for host in ai.EXTRAS_BY_HOST}


def _connection_vendor(connection) -> str:
    """O provedor da conexão. Endereço vazio é o padrão da porta: o host que aceita todos os extras."""
    host = urlparse((connection.base_url or "").strip()).hostname or ""
    if not host:
        host = next((known for known, extras in ai.EXTRAS_BY_HOST.items() if extras == ai.EXTRAS), "")
    return _vendor_of_host(host)


def clean(form, cleaned_data: dict) -> None:
    """Modelo sem conexão não tem efeito; modelo de um fornecedor não roda na conexão de outro."""
    from shopman.shop.models import AIConnection

    if connection_field(DEFAULT_ROUTE) not in form.fields:
        return
    if cleaned_data.get(VOICE) and not cleaned_data.get(connection_field("conversation")):
        form.add_error(VOICE, "Escolha a conexão de quem escreve ao cliente: a voz é gravada junto com ela.")
    for key in ROUTE_KEYS:
        ref = cleaned_data.get(connection_field(key)) or ""
        model = cleaned_data.get(model_field(key)) or ""
        if model and not ref:
            form.add_error(
                model_field(key),
                "Escolha a conexão desta função antes do modelo. Sem conexão própria, a função "
                "usa a rota padrão inteira, com o modelo dela.",
            )
            continue
        if not (ref and model):
            continue
        connection = AIConnection.objects.filter(ref=ref).first()
        vendor = _model_vendor(model)
        have = _connection_vendor(connection) if connection is not None else ""
        known = _known_vendors()
        # Só provedores que a porta conhece: endereço fora da tabela pode servir qualquer modelo.
        if vendor and have in known and have != vendor:
            form.add_error(
                model_field(key),
                f"O modelo {model} não roda na conexão {connection.name} ({known[have]}). "
                "Escolha um modelo dessa conexão, ou outra conexão.",
            )


def build(form) -> dict:
    """``Shop.ai_routes`` a partir das listas. Chaves que a página não conhece ficam como estão."""
    routes = {
        key: (dict(value) if isinstance(value, dict) else value) for key, value in _routes_of(form.instance).items()
    }
    if connection_field(DEFAULT_ROUTE) not in form.fields:
        return routes
    for key in ROUTE_KEYS:
        ref = form.cleaned_data.get(connection_field(key)) or ""
        model = form.cleaned_data.get(model_field(key)) or ""
        if not ref:
            routes.pop(key, None)
            continue
        route = routes.get(key) if isinstance(routes.get(key), dict) else {}
        route["connection"] = ref
        if model:
            route["model"] = model
        else:
            route.pop("model", None)
        kind = form.cleaned_data.get(THINKING.get(key), "")
        if key in THINKING and kind != (route.get("thinking") or {}).get("type", ""):
            route["thinking"] = {"type": kind}
        if key == "conversation":
            route["voice"] = form.cleaned_data.get(VOICE)
        routes[key] = {name: value for name, value in route.items() if value not in ("", {"type": ""})}
    return routes


# ── Prontidão ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Readiness:
    key: str
    ready: bool
    text: str
    fix_label: str = ""
    fix_url: str = ""


def _fix_for(purpose: str) -> tuple[str, str]:
    """O botão que resolve o motivo: a conexão a acertar, ou o campo desta página."""
    from shopman.shop.models import AIConnection

    route = _routes_of(_shop()).get(purpose) or _routes_of(_shop()).get(DEFAULT_ROUTE) or {}
    ref = str(route.get("connection") or "") if isinstance(route, dict) else ""
    connection = AIConnection.objects.filter(ref=ref).first() if ref else None
    if connection is None and not ref:
        candidates = list(AIConnection.objects.filter(is_active=True, protocol=_protocol(purpose))[:2])
        connection = candidates[0] if len(candidates) == 1 else None
        if len(candidates) > 1:
            return "Escolher a conexão", f"#id_{connection_field(purpose)}"
    if connection is not None:
        return f"Abrir a conexão {connection.name}", reverse("admin:shop_aiconnection_change", args=[connection.pk])
    return "Cadastrar uma conexão de IA", reverse("admin:shop_aiconnection_add")


def _shop():
    from shopman.shop.models import Shop

    return Shop.load()


def readiness(purpose: str) -> Readiness:
    """Pronta, com a conexão e o modelo que vão de fato; ou o motivo de ``ai.explain``."""
    from shopman.shop.ai_governor import AIBudgetExceeded, AIDisabled

    try:
        resolved = ai.resolve(purpose)
    except (AIDisabled, AIBudgetExceeded) as stopped:
        return Readiness(purpose, False, str(stopped), "Ajustar o freio de IA", "#id_ai_limits")
    except ai.AINotConfigured as reason:
        label, url = _fix_for(purpose)
        text = concrete_reason(purpose, str(reason))
        return Readiness(purpose, False, text, label, url)
    from shopman.shop.models import AIConnection

    name = AIConnection.objects.filter(ref=resolved.ref).values_list("name", flat=True).first() or resolved.ref
    return Readiness(purpose, True, f"Pronta: {name} · {resolved.model}")


def status_html(purpose: str) -> str:
    if purpose == DEFAULT_ROUTE:
        return format_html(
            '<span class="text-base-500 dark:text-base-400">{}</span>',
            "Vale para cada função com “Sem rota própria”. A situação de cada uma aparece embaixo dela.",
        )
    state = readiness(purpose)
    if state.ready:
        return format_html('<span class="font-medium text-green-700 dark:text-green-400">{}</span>', state.text)
    button = unfold_component(
        "unfold/components/button.html",
        href=state.fix_url,
        variant="default",
        size="sm",
        children=format_html("{}", state.fix_label),
    )
    return format_html(
        '<span class="flex flex-col gap-2 items-start">'
        '<span class="font-medium text-red-700 dark:text-red-400">Parada: {}.</span>{}</span>',
        state.text,
        button,
    )


def warnings() -> list[dict]:
    """Um aviso por motivo, com as funções que ele para e o botão que resolve.

    Só funções com rota gravada (a dela ou a padrão): função que nunca foi ligada não é
    defeito, e a linha dela já diz que está parada.
    """
    routes = _routes_of(_shop())
    grouped: dict[tuple[str, str, str], list[str]] = {}
    for purpose in ai.PURPOSES:
        has_route = isinstance(routes.get(purpose), dict) or (
            purpose not in ai.JEV_PURPOSES and isinstance(routes.get(DEFAULT_ROUTE), dict)
        )
        if not has_route:
            continue
        state = readiness(purpose)
        if state.ready:
            continue
        grouped.setdefault((state.text, state.fix_label, state.fix_url), []).append(ai.PURPOSES[purpose].split(":")[0])
    return [
        {
            "functions": ", ".join(functions),
            "reason": reason,
            "message": format_html(
                # Texto à esquerda, botão à direita (empilha no celular): o mesmo lugar em todo aviso.
                '<span class="flex flex-col gap-2 items-start lg:flex-row lg:items-center">'
                '<span class="grow">A IA está parada em {}: {}.</span><span class="shrink-0">{}</span></span>',
                ", ".join(functions),
                reason,
                unfold_component(
                    "unfold/components/button.html",
                    href=url,
                    variant="default",
                    size="sm",
                    children=format_html("{}", label),
                ),
            ),
        }
        for (reason, label, url), functions in grouped.items()
    ]
