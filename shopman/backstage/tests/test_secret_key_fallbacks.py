"""A troca da DJANGO_SECRET_KEY não derruba as sessões já abertas.

O Django já sabe aceitar chaves antigas: ``SECRET_KEY_FALLBACKS`` é lido ao
validar sessão, cookie assinado e token. O que faltava era o deployment
conseguir declarar as chaves antigas sem tocar no código: o settings lia só
``DJANGO_SECRET_KEY`` e deixava o fallback sempre vazio.

O aceite importa o settings de produção num subprocesso (o settings lê o
ambiente no import) e confere que a env vira a lista do Django. No main de
antes a chave não existe e o valor lido é ``None``: o teste falha por
assertion. Com o conserto, a chave atual assina o novo e a antiga continua
abrindo o que já estava na mão de quem está logado.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CURRENT = "chave-atual-de-teste-com-tamanho-suficiente-para-nao-alarmar"
OLD = "chave-antiga-que-ainda-abre-as-sessoes-de-ontem"


def _read_settings(*, fallbacks: str | None) -> dict:
    env = os.environ.copy()
    env.update(
        DJANGO_SETTINGS_MODULE="config.settings",
        DJANGO_DEBUG="true",
        DJANGO_ALLOWED_HOSTS="testserver",
        DJANGO_SECRET_KEY=CURRENT,
        SENTRY_DSN="",
    )
    env.pop("DJANGO_SECRET_KEY_FALLBACKS", None)
    if fallbacks is not None:
        env["DJANGO_SECRET_KEY_FALLBACKS"] = fallbacks
    code = (
        "import json, django; django.setup();"
        "from django.conf import settings;"
        "print(json.dumps({"
        "'secret': settings.SECRET_KEY,"
        "'fallbacks': getattr(settings, 'SECRET_KEY_FALLBACKS', None),"
        "}))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(out.stdout)


def test_django_secret_key_fallbacks_vem_da_env_uma_por_linha():
    payload = _read_settings(fallbacks=f"{OLD}\noutra-chave-antiga")

    assert payload == {
        "secret": CURRENT,
        "fallbacks": [OLD, "outra-chave-antiga"],
    }


def test_varias_chaves_em_json_na_mesma_linha():
    payload = _read_settings(fallbacks=f'["{OLD}", "outra-chave-antiga"]')

    assert payload["fallbacks"] == [OLD, "outra-chave-antiga"]


def test_chave_com_virgula_nao_e_partida_em_duas():
    """Vírgula numa chave é caractere da chave, não separador de lista."""
    antiga_com_virgula = "parte-um-super-secreta,parte-dois-tambem-secreta"
    payload = _read_settings(fallbacks=antiga_com_virgula)

    assert payload["fallbacks"] == [antiga_com_virgula]


def test_sem_a_env_o_settings_nao_aceita_chave_antiga():
    payload = _read_settings(fallbacks=None)

    assert payload == {"secret": CURRENT, "fallbacks": []}
