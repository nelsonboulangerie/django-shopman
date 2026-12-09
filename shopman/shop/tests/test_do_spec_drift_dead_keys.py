"""As chaves que saíram do código e o vivo ainda tem: remoção declarada, não drift (DEV-2026-285).

A #3554 (24/11) mediu cinco envs só no app vivo, que um ``apps update`` com o
arquivo apagaria. Hoje nenhum código lê nenhuma delas: os PRs #2306, #2833 e
#2207 as tiraram do código e do arquivo, mas não declararam a remoção no drift,
e o relatório nunca fechava. As três comuns viram remoção declarada; as duas
secretas voltam ao arquivo sem valor. A declaração só vale enquanto nada as lê:
se alguém voltar a ler uma delas, este teste cai.

O segundo caso é o inverso, no nível de serviço: os atalhos do B.I. estão no
arquivo (``test_nuxt_deploy_config.py``) e faltam no vivo. A declaração é do
``operator-office`` e de mais nenhum serviço.
"""

from __future__ import annotations

import copy
import importlib.util
import re
from pathlib import Path

import yaml

_ROOT = Path(__file__).resolve().parents[3]
_SCRIPT = _ROOT / "scripts" / "check_do_spec_drift.py"
_ALPHA = _ROOT / ".do" / "app.alpha-subdomains.yaml"
_spec = importlib.util.spec_from_file_location("check_do_spec_drift_dead_keys", _SCRIPT)
drift = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(drift)

#: Valor comum, sem segredo: a remoção pelo update é a querida.
#: Chave → o PR que a tirou do código.
DEAD_KEYS = {
    "CONCIERGE_TRIAGE_CLASSIFIER": "#2833",
    "IFOOD_CANCELLATION_CODE": "#2207",
    "SHOPMAN_INTENT_PILOT_PROVIDERS_APPROVED": "#2306",
}
#: Segredo: fica no arquivo sem valor, para o update não apagar a cópia cifrada do
#: painel enquanto ninguém confere a Conexão de IA do alpha.
DEAD_SECRETS = ("AI_ASSIST_API_KEY", "JEV_API_KEY")
BI_SHORTCUTS = ("BI__NUXT_PUBLIC_PRODUCTION_URL", "BI__NUXT_PUBLIC_ORDERS_URL")


def _env(key: str, value: str = "x") -> dict:
    return {"key": key, "scope": "RUN_TIME", "type": "GENERAL", "value": value}


def _alpha() -> dict:
    return yaml.safe_load(_ALPHA.read_text(encoding="utf-8"))


def test_dead_keys_are_declared_with_the_pr_that_removed_them():
    for key, pr in DEAD_KEYS.items():
        reason = drift.EXPECTED_ONLY_LIVE.get(key, "")
        assert "nenhum código lê" in reason, key
        assert re.search(rf"{pr}\b", reason), key


def test_dead_secrets_stay_in_the_file_without_value():
    app_envs = {entry["key"]: entry for entry in _alpha()["envs"]}
    for key in DEAD_SECRETS:
        assert app_envs[key] == {"key": key, "scope": "RUN_TIME", "type": "SECRET"}, key
        assert key not in drift.EXPECTED_ONLY_LIVE, key


def test_dead_keys_are_not_in_the_alpha_spec_at_any_level():
    spec = _alpha()
    keys = {entry["key"] for entry in spec.get("envs", [])}
    for section in drift.COMPONENT_SECTIONS:
        for component in spec.get(section, []) or []:
            keys |= {entry["key"] for entry in component.get("envs", []) or []}
    assert not keys & set(DEAD_KEYS)


def test_no_code_reads_the_dead_keys():
    """Entre aspas (env, getattr) ou como atributo do settings, fora de teste."""
    names = "|".join((*DEAD_KEYS, *DEAD_SECRETS))
    reads = re.compile(rf"[\"']({names})[\"']|settings\.({names})\b")
    offenders = [
        str(path.relative_to(_ROOT))
        for top in ("config", "shopman", "packages")
        for path in (_ROOT / top).rglob("*.py")
        if "/tests/" not in path.as_posix() and reads.search(path.read_text(encoding="utf-8", errors="ignore"))
    ]
    assert offenders == []


def test_dead_keys_only_in_the_live_app_are_not_drift():
    problems, expected = drift.compare(
        {key: _env(key) for key in DEAD_KEYS},
        {},
        label="envs de app",
        expected_only_live=drift.EXPECTED_ONLY_LIVE,
    )
    assert problems == []
    assert len(expected) == len(DEAD_KEYS)


def test_bi_shortcuts_are_declared_only_for_operator_office():
    versioned = {key: _env(key) for key in BI_SHORTCUTS}
    declared = drift.EXPECTED_ONLY_VERSIONED_BY_SERVICE["operator-office"]
    problems, expected = drift.compare({}, versioned, label="serviço operator-office", expected_only_versioned=declared)
    assert problems == []
    assert len(expected) == len(BI_SHORTCUTS)

    third = {**versioned, "BI__NUXT_PUBLIC_NEW_URL": _env("BI__NUXT_PUBLIC_NEW_URL")}
    problems, _ = drift.compare({}, third, label="serviço operator-office", expected_only_versioned=declared)
    assert any("BI__NUXT_PUBLIC_NEW_URL" in line for line in problems)

    other = drift.EXPECTED_ONLY_VERSIONED_BY_SERVICE.get("operator-floor")
    problems, _ = drift.compare({}, versioned, label="serviço operator-floor", expected_only_versioned=other)
    assert any("nasceriam" in line for line in problems)


def test_main_is_clean_against_the_live_app_of_december_9(tmp_path, capsys):
    """O vivo de 09/12, montado do arquivo: as três comuns a mais, os dois atalhos a menos."""
    live = copy.deepcopy(_alpha())
    live["envs"] = [*live["envs"], *(_env(key) for key in DEAD_KEYS)]
    office = next(service for service in live["services"] if service["name"] == "operator-office")
    office["envs"] = [entry for entry in office["envs"] if entry["key"] not in BI_SHORTCUTS]
    live_path = tmp_path / "vivo.yaml"
    live_path.write_text(yaml.safe_dump(live), encoding="utf-8")

    code = drift.main(["--spec", str(_ALPHA), "--live-spec", str(live_path)])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "SUMIRIAM" not in out
