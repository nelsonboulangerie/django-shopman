"""
Shopman adapters — swappable backends resolved at runtime.

Resolution order for get_adapter():
  1. Shop.integrations (DB — Admin-configurável, sobreescreve tudo)
  2. Settings (SHOPMAN_<TYPE>_ADAPTERS — deploy-level config)
  3. Built-in defaults

Usage:
    from shopman.shop.adapters import get_adapter

    adapter = get_adapter("payment", method="pix")
    adapter = get_adapter("notification")
    adapter = get_adapter("stock")
    adapter = get_adapter("fiscal")
"""

import logging
from importlib import import_module

from django.conf import settings

logger = logging.getLogger(__name__)

# Mapping from adapter type → settings key
_SETTINGS_MAP = {
    "payment": "SHOPMAN_PAYMENT_ADAPTERS",
    "notification": "SHOPMAN_NOTIFICATION_ADAPTERS",
    "stock": "SHOPMAN_STOCK_ADAPTER",
    "fiscal": "SHOPMAN_FISCAL_ADAPTER",
    "catalog": "SHOPMAN_CATALOG_ADAPTER",
    "production": "SHOPMAN_PRODUCTION_ADAPTER",
    "customer": "SHOPMAN_CUSTOMER_ADAPTER",
    "courier": "SHOPMAN_COURIER_ADAPTER",
    "marketing_delivery": "SHOPMAN_MARKETING_DELIVERY_ADAPTERS",
}

# Defaults when settings are absent
_DEFAULTS = {
    # ⚠️ Pagamento não tem default. "Ninguém configurou gateway" não pode
    # resolver silenciosamente para o simulador: era assim que um deploy sem
    # SHOPMAN_CARD_ADAPTER caía no payment_mock e dava pedido por pago sem
    # cobrar. Sem adapter, `payment.initiate` grava o erro e o pedido para —
    # que é o comportamento certo de um sistema de dinheiro sem gateway.
    "payment": {
        "pix": None,
        "card": None,
        "cash": None,
        "external": None,
    },
    "notification": {
        "console": "shopman.shop.adapters.notification_console",
    },
    "stock": "shopman.shop.adapters.stock",
    "fiscal": None,
    "catalog": "shopman.shop.adapters.catalog",
    "production": "shopman.shop.adapters.production",
    "customer": "shopman.shop.adapters.customer",
    "courier": None,
    "marketing_delivery": {},
}


#: O valor que DESLIGA uma forma de pagamento online, escrito na env do adapter
#: (``SHOPMAN_CARD_ADAPTER=disabled``). Vazio ou ausente não desliga: isso é
#: esquecimento, e o check de deploy continua reprovando.
PAYMENT_METHOD_DISABLED = "disabled"

#: Só estas duas se desligam: as cobranças hospedadas (cartão da loja e link do
#: balcão). O Pix não tem este interruptor, e a maquininha não passa por aqui.
_METHODS_THAT_TURN_OFF = frozenset({"card", "link"})


def _settings_value(adapter_type: str):
    """O que o deploy declarou para este tipo de adapter; ``None`` quando não declarou."""
    key = _SETTINGS_MAP.get(adapter_type)
    return getattr(settings, key, None) if key else None


def payment_method_disabled(method) -> bool:
    """O deploy declarou esta forma de pagamento desligada?

    Quem oferece uma forma ao cliente ou ao operador lê isto pela lista única do
    canal (``ChannelConfig.payment.available_methods``). Vence
    ``Shop.integrations``: o check de deploy dispensa as credenciais com base
    neste valor, então um adapter escolhido no Admin não religa a forma.
    """
    name = str(method or "").strip().lower()
    declared = _settings_value("payment")
    if name not in _METHODS_THAT_TURN_OFF or not isinstance(declared, dict):
        return False
    return str(declared.get(name) or "").strip().lower() == PAYMENT_METHOD_DISABLED


def _resolve_module(dotted_path):
    """Import and return a module from a dotted path string."""
    if dotted_path is None:
        return None
    return import_module(dotted_path)


def _shop_integrations_value(adapter_type: str):
    """Valor bruto de ``Shop.integrations[adapter_type]``; ``None`` quando a camada não responde."""
    from shopman.shop.models import Shop

    shop = Shop.load()
    if not shop or not shop.integrations:
        return None
    return shop.integrations.get(adapter_type)


def _from_shop_integrations(adapter_type: str, method=None):
    """Read adapter config from Shop.integrations (Admin-configurable, highest priority)."""
    try:
        value = _shop_integrations_value(adapter_type)
        if value is None:
            return None, False
        # Found a value — now resolve it
        if isinstance(value, dict):
            path, _ = _method_value(value, adapter_type, method)
            return _resolve_module(path), True
        else:
            return _resolve_module(value), True
    except Exception:
        logger.error(
            "get_adapter.shop_integrations_unreadable adapter_type=%s method=%s: "
            "a escolha do Admin foi ignorada e o adapter do settings assumiu",
            adapter_type,
            method,
            exc_info=True,
        )
        # A escolha do gestor em ``Shop.integrations`` tem prioridade máxima, e
        # perdê-la é trocar de gateway/emissor sem ninguém saber. Seguimos para
        # o settings (o adapter do deploy), mas em ERROR, que chega ao Sentry:
        # degradação de configuração de dinheiro nunca é ``debug``.
        return None, False


# Tipos em que pedir um método que não está configurado NÃO pode cair no
# primeiro adapter disponível do dicionário. Pagamento é o caso óbvio: pedir
# "card" numa config que só define "pix" devolvia o adapter do Pix, calado —
# e um operador editando `Shop.integrations["payment"]` no Admin (JSON livre,
# prioridade máxima) consegue exatamente isso. Método não configurado é None.
_NO_METHOD_FALLBACK = {"payment", "marketing_delivery"}


def _method_value(mapping: dict, adapter_type: str, method):
    """Escolhe o caminho do método dentro de um dict de configuração.

    Devolve ``(path, resolved)``. ``resolved=False`` significa "esta camada não
    respondeu" — quem chama decide se desce para a próxima.
    """
    if method and method in mapping:
        return mapping[method], True
    if method and adapter_type in _NO_METHOD_FALLBACK:
        # Método desconhecido num tipo sensível: ausência é ausência.
        logger.warning(
            "get_adapter: método %r não configurado para %r — sem adapter.",
            method, adapter_type,
        )
        return None, True
    if "default" in mapping:
        return mapping["default"], True
    for path in mapping.values():
        if path is not None:
            return path, True
    return None, True


def get_adapter(adapter_type, method=None, channel=None):
    """
    Resolve an adapter module by type and optional method.

    Resolution order:
      1. Shop.integrations (DB — Admin-configurável)
      2. Settings (SHOPMAN_<TYPE>_ADAPTERS)
      3. Built-in defaults

    Returns the imported module, or None if the adapter is explicitly disabled.
    """
    if adapter_type == "payment" and payment_method_disabled(method):
        return None

    # 1. Shop.integrations (Admin-configurable, overrides everything)
    adapter, found = _from_shop_integrations(adapter_type, method)
    if found:
        return adapter

    # 2. Settings
    setting_value = _settings_value(adapter_type)

    if setting_value is not None:
        if isinstance(setting_value, dict):
            path, _ = _method_value(setting_value, adapter_type, method)
            return _resolve_module(path)
        else:
            return _resolve_module(setting_value)

    # 3. Defaults
    default = _DEFAULTS.get(adapter_type)
    if default is None:
        return None
    if isinstance(default, dict):
        path, _ = _method_value(default, adapter_type, method)
        return _resolve_module(path)
    return _resolve_module(default)


def configured_methods(adapter_type) -> tuple[str, ...]:
    """Métodos com caminho declarado na camada que ``get_adapter`` consultaria.

    Segue a mesma ordem de ``get_adapter`` (Shop.integrations → settings →
    defaults) e devolve só as chaves com caminho preenchido: chave com ``None``
    é método explicitamente desligado. Serve a quem precisa percorrer os métodos
    ligados sem pedir, um a um, os que a configuração deixou de fora — pedir um
    método ausente continua sendo aviso em ``get_adapter``.

    Declarado não quer dizer disponível: credencial e probe de cada adapter
    continuam sendo conferidos por quem o usa.
    """
    try:
        value = _shop_integrations_value(adapter_type)
    except Exception:
        logger.debug("configured_methods: DB lookup failed for %s", adapter_type, exc_info=True)
        value = None
    if value is None:
        value = _settings_value(adapter_type)
    if value is None:
        value = _DEFAULTS.get(adapter_type)
    if not isinstance(value, dict):
        return ()
    return tuple(method for method, path in value.items() if path)
