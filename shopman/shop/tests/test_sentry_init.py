"""Com SENTRY_DSN, o Sentry SOBE de verdade com a nossa barreira de privacidade.

O init mora num try/except (sem sentry-sdk, a aplicação não pode cair). O efeito
colateral é que uma opção que o SDK deixou de aceitar desliga o error tracking em
silêncio: foi o que o sentry-sdk 3 faria com `send_default_pii` (TypeError engolido,
só um aviso no log; #3724, 29/11). Este teste sobe as settings num processo à parte,
com um DSN que não resolve (`.invalid`: nada sai da máquina), e exige o cliente ativo.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

PROBE = """
import json, os
import django
django.setup()
import sentry_sdk
client = sentry_sdk.get_client()
options = client.options if client.is_active() else {}
print(json.dumps({
    "active": client.is_active(),
    "before_send": getattr(options.get("before_send"), "__name__", None),
    "max_request_body_size": options.get("max_request_body_size"),
    "user_info": (options.get("data_collection") or {}).get("user_info"),
}))
"""


def test_com_dsn_o_sentry_sobe_com_a_barreira_de_privacidade():
    env = {
        **os.environ,
        "SENTRY_DSN": "https://chave@o0.ingest.invalid/1",
        "DJANGO_SETTINGS_MODULE": "config.settings",
        "DJANGO_DEBUG": "1",
        "SENTRY_AGENT_HINTS": "0",
    }
    out = subprocess.run([sys.executable, "-c", PROBE], env=env, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    state = json.loads(out.stdout.strip().splitlines()[-1])
    assert state["active"], "SENTRY_DSN setado e o Sentry não subiu: error tracking desligado em silêncio"
    assert state["before_send"] == "_strip_query_string"
    assert state["max_request_body_size"] == "never"
    assert state["user_info"] is False
