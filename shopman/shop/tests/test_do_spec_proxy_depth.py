"""O template de produção declara a profundidade do proxy confiável.

Atrás do balanceador da DigitalOcean, sem ``DOORMAN_TRUSTED_PROXY_DEPTH`` o
Doorman conta o IP do balanceador no limite de tentativas de login, e todo
visitante cai no mesmo balde. O spec do alpha (mesma topologia de balanceador)
declara o valor medido; o template de produção precisa declarar o mesmo número.

Este é o check de deploy que reprova o template de produção sem a env: ele lê o
arquivo versionado e falha por assertion quando a única forma da chave é a
linha comentada. Não importa o código da aplicação, só o contrato do spec.
"""

from __future__ import annotations

import pathlib

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[3]
PRODUCTION_SPEC = ROOT / ".do" / "app.subdomains.yaml"
ALPHA_SPEC = ROOT / ".do" / "app.alpha-subdomains.yaml"
KEY = "DOORMAN_TRUSTED_PROXY_DEPTH"


def _app_envs(path: pathlib.Path) -> dict[str, dict]:
    spec = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {entry["key"]: entry for entry in spec.get("envs") or [] if entry.get("key")}


def test_production_template_declares_trusted_proxy_depth():
    production = _app_envs(PRODUCTION_SPEC)
    alpha = _app_envs(ALPHA_SPEC)

    assert KEY in production, (
        ".do/app.subdomains.yaml sem DOORMAN_TRUSTED_PROXY_DEPTH: o limite de "
        "tentativas conta o IP do balanceador, não o do visitante"
    )
    entry = production[KEY]
    assert entry.get("scope") == "RUN_TIME", f"{KEY} precisa ser RUN_TIME"
    assert entry.get("type") == "GENERAL", f"{KEY} precisa ser GENERAL"

    alpha_value = alpha[KEY].get("value")
    assert alpha_value == "2", (
        f"o spec do alpha declara {KEY}={alpha_value!r}; a topologia de balanceador "
        "mudou e o valor de produção precisa ser medido de novo"
    )
    assert entry.get("value") == alpha_value, (
        f"{KEY} em produção é {entry.get('value')!r}; o alpha (mesma topologia de "
        f"balanceador) declara {alpha_value!r}"
    )
