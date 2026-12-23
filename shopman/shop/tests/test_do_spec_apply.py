"""O ``apps update`` só sai por ``make deploy-spec-apply``, que parte do vivo e mantém os segredos.

17/12/2026: o arquivo do alpha foi aplicado direto, todo SECRET sem ``value`` subiu VAZIO e o deploy
618fd31b morreu no ``release``. Aqui o caminho novo roda contra um ``doctl`` falso, sem rede, com o vivo
daquela hora: as 10 criações e as 3 remoções do drift, nenhuma outra chave, todo ``EV[...]`` intacto.
"""

from __future__ import annotations

import copy
import importlib.util
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.varredura

_ROOT = Path(__file__).resolve().parents[3]
_SCRIPT = _ROOT / "scripts" / "do_spec_apply.py"
_ALPHA_SPEC = _ROOT / ".do" / "app.alpha-subdomains.yaml"
_spec = importlib.util.spec_from_file_location("check_do_spec_drift", _ROOT / "scripts" / "check_do_spec_drift.py")
drift = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(drift)

APP = "40b86e35-bafe-4a1a-a1b0-e124d3d9fd0f"
ACTIVE = "e8f97021"

#: O drift de 17/12 às 11:33Z, antes do update (`drift-chefe-antes-apply.txt`), literal.
_APP_KEYS = ("FOCUS_NFE_ENVIRONMENT", "MACHINE_API_BASE", "MACHINE_DETAILS_BASE", "MACHINE_FORMA_PAGAMENTO")
_OFFICE = ("BI__NUXT_PUBLIC_ORDERS_URL", "BI__NUXT_PUBLIC_PRODUCTION_URL", "NUXT_PUBLIC_RAIL_DEFAULT_STATE")
_FLOOR = ("NUXT_PUBLIC_RAIL_DEFAULT_STATE", "ORDERS__NUXT_PUBLIC_POS_URL")
CREATED_17_12 = {("", k) for k in (*_APP_KEYS, "MACHINE_TIMEOUT")} | {("operator-office", k) for k in _OFFICE}
CREATED_17_12 |= {("operator-floor", k) for k in _FLOOR}
_DEAD = ("CONCIERGE_TRIAGE_CLASSIFIER", "IFOOD_CANCELLATION_CODE", "SHOPMAN_INTENT_PILOT_PROVIDERS_APPROVED")
REMOVED_17_12 = {("", k) for k in _DEAD}
#: O sync do Merchant: ligado no vivo de 17/12 (lote l61), desligado no arquivo (DEV-2026-1380).
SWITCHED = ("", "IFOOD_MERCHANT_SYNC")


def _holders(spec: dict) -> dict[str, dict]:
    out = {"": spec}
    for section in drift.COMPONENT_SECTIONS:
        out |= {component["name"]: component for component in spec.get(section) or []}
    return out


def _envs(spec: dict) -> dict[tuple[str, str], dict]:
    return {
        (where, entry["key"]): entry for where, holder in _holders(spec).items() for entry in holder.get("envs") or []
    }


def _live_before_the_update_of_december_17() -> dict:
    """O vivo de 17/12 antes do update: o arquivo sem as 10 criações, com as 3 chaves mortas, e
    cada segredo com um cifrado próprio (é ele que tem de sobreviver)."""
    live = yaml.safe_load(_ALPHA_SPEC.read_text(encoding="utf-8"))
    for where, holder in _holders(live).items():
        holder["envs"] = [e for e in holder.get("envs") or [] if (where, e["key"]) not in CREATED_17_12]
        for entry in holder["envs"]:
            if drift.is_secret(entry):
                entry["value"] = f"EV[1:{where or 'app'}:{entry['key']}:cifrado]"
    live["envs"] += [{"key": key, "scope": "RUN_TIME", "value": "x"} for _, key in sorted(REMOVED_17_12)]
    next(e for e in live["envs"] if e["key"] == SWITCHED[1])["value"] = "1"
    return live


_FAKE_DOCTL = r"""#!{python}
import json, os, pathlib, shutil, sys
state = pathlib.Path(os.environ["FAKE_DOCTL_STATE"])
args = sys.argv[1:]
if args[:1] == ["--context"]:
    args = args[2:]
with open(state / "calls.log", "a") as log:
    log.write(" ".join(args) + "\n")
app = "{app}"
if args[:2] == ["databases", "list"]:
    if (state / "blind").exists():
        sys.exit(1)
    print("db")
elif args[:3] == ["apps", "spec", "get"]:
    print((state / "live.yaml").read_text())
elif args[:2] == ["apps", "get"]:
    print(json.dumps([{{"id": app, "active_deployment": {{"id": "{active}"}}}}]))
elif args[:2] == ["apps", "propose"]:
    print("[]")
elif args[:2] == ["apps", "update"]:
    shutil.copy(args[args.index("--spec") + 1], state / "applied.yaml")
    print(json.dumps([{{"id": app, "pending_deployment": {{"id": "novo-deploy"}}}}]))
elif args[:2] == ["apps", "get-deployment"]:
    print(json.dumps([{{"id": args[3], "phase": (state / "phase").read_text()}}]))
else:
    sys.exit(f"doctl falso: comando inesperado {{args}}")
"""


@pytest.fixture
def doctl(tmp_path):
    state, bin_dir, scripts = tmp_path / "state", tmp_path / "bin", tmp_path / "repo" / "scripts"
    for folder in (state, bin_dir, scripts):
        folder.mkdir(parents=True)
    # O script roda de uma cópia, para a saída ficar fora da raiz dele mesmo num tmp dentro do checkout.
    for script in (_SCRIPT, _ROOT / "scripts" / "check_do_spec_drift.py"):
        script.exists() and shutil.copy(script, scripts)
    fake = bin_dir / "doctl"
    fake.write_text(_FAKE_DOCTL.format(python=sys.executable, app=APP, active=ACTIVE), encoding="utf-8")
    fake.chmod(0o755)
    (state / "live.yaml").write_text(yaml.safe_dump(_live_before_the_update_of_december_17()), encoding="utf-8")
    (state / "phase").write_text("ACTIVE", encoding="utf-8")

    def run(*extra: str) -> tuple[int, str]:
        env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "FAKE_DOCTL_STATE": str(state)}
        command = [sys.executable, str(scripts / _SCRIPT.name), "--context", "shopman-do-app-admin", "--app", APP]
        command += ["--spec", str(_ALPHA_SPEC), "--out-dir", str(tmp_path / "saida"), "--poll", "0", *extra]
        out = subprocess.run(command, capture_output=True, text=True, env=env, check=False, cwd=tmp_path)
        return out.returncode, out.stdout + out.stderr

    run.state = state
    run.out_dir = tmp_path / "saida"
    return run


def _calls(state: Path) -> list[str]:
    return (state / "calls.log").read_text().splitlines()


def test_apply_keeps_every_secret_and_changes_only_the_declared_keys(doctl):
    code, out = doctl("--yes")
    assert code == 0, out
    applied = yaml.safe_load((doctl.state / "applied.yaml").read_text())
    live = _live_before_the_update_of_december_17()
    before, after = _envs(live), _envs(applied)

    secrets = {where_key: entry for where_key, entry in before.items() if drift.is_secret(entry)}
    assert len(secrets) > 40, "sem os segredos do vivo de 17/12 o aceite não prova nada"
    for where_key, entry in secrets.items():
        assert after.get(where_key) == entry, f"segredo {where_key} não ficou com o cifrado do vivo"

    assert set(after) - set(before) == CREATED_17_12
    assert set(before) - set(after) == REMOVED_17_12
    assert after.pop(SWITCHED) == {**before.pop(SWITCHED), "value": "0"}
    assert {k: v for k, v in after.items() if k in before} == {k: v for k, v in before.items() if k in after}
    file_envs = _envs(yaml.safe_load(_ALPHA_SPEC.read_text(encoding="utf-8")))
    assert {k: after[k] for k in CREATED_17_12} == {k: file_envs[k] for k in CREATED_17_12}

    def without_envs(spec: dict) -> dict:
        spec = copy.deepcopy(spec)
        for holder in _holders(spec).values():
            holder.pop("envs", None)
        return spec

    assert without_envs(applied) == without_envs(live)
    assert "EV[" not in out
    assert [c for c in _calls(doctl.state) if c.startswith("apps update")] == [
        f"apps update {APP} --spec {next(doctl.out_dir.glob('*-novo.*'))} -o json"
    ]


def test_without_yes_shows_the_summary_proposes_and_never_updates(doctl):
    code, out = doctl()
    assert code == 0, out
    lines = [line for line in out.splitlines() if re.match(r"  [+-] ", line)]
    assert len(lines) == 13, out
    assert "  ~ app: troca IFOOD_MERCHANT_SYNC = '0' (vivo '1')" in out
    for where, key in CREATED_17_12 | REMOVED_17_12:
        assert any(f"{where or 'app'}: " in line and key in line for line in lines), key
    assert "EV[" not in out
    assert f"Deployment ACTIVE agora: {ACTIVE}" in out
    calls = _calls(doctl.state)
    assert any(call.startswith("apps propose") for call in calls)
    assert not any(call.startswith("apps update") for call in calls)
    files = sorted(doctl.out_dir.iterdir())
    assert [path.name.rsplit("-", 1)[1].split(".")[0] for path in files] == ["antes", "novo"]
    assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in files)


def test_a_failed_deploy_prints_the_command_that_restores_the_spec_of_before(doctl):
    (doctl.state / "phase").write_text("ERROR", encoding="utf-8")
    code, out = doctl("--yes")
    assert code == 1, out
    before = next(doctl.out_dir.glob("*-antes.*"))
    assert f"doctl --context shopman-do-app-admin apps update {APP} --spec {before}" in out and ACTIVE in out
    assert yaml.safe_load(before.read_text()) == _live_before_the_update_of_december_17()


def test_dirty_drift_and_blind_token_refuse_before_propose_and_update(doctl):
    live = _live_before_the_update_of_december_17()
    live["envs"].append({"key": "ONLY_IN_THE_PANEL", "scope": "RUN_TIME", "value": "x"})
    (doctl.state / "live.yaml").write_text(yaml.safe_dump(live), encoding="utf-8")
    code, out = doctl("--yes")
    assert code == 1 and "ONLY_IN_THE_PANEL" in out, out
    (doctl.state / "blind").write_text("", encoding="utf-8")
    code, out = doctl("--yes")
    assert code == 2 and "leitura cega" in out, out
    assert not any(c.startswith(("apps propose", "apps update")) for c in _calls(doctl.state))
    assert not list(doctl.out_dir.glob("*-novo.*"))


class _ReadsLikeDoctl(yaml.SafeLoader):
    """Lê sem aspas como o doctl (go-yaml): `02119381000158`, que o YAML 1.1 do PyYAML deixa ser texto,
    é número lá, e o `apps propose` recusou o spec em 17/12 (`cannot unmarshal number ... envs.value`)."""


_ReadsLikeDoctl.add_implicit_resolver(
    "!numero-do-doctl",
    re.compile(r"^(?:[-+]?(?:\.[0-9]+|[0-9][0-9_]*(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?|0[xob][0-9a-fA-F_]+)$"),
    list("-+.0123456789"),
)
_ReadsLikeDoctl.add_constructor("!numero-do-doctl", lambda loader, node: ("número", loader.construct_scalar(node)))


def test_every_env_value_written_for_doctl_stays_the_same_string(doctl):
    """O spec de antes e o novo, relidos como o doctl lê, têm todo `envs[].value` str e com o texto do vivo:
    `'1'`, `'true'` e o CNPJ `'02119381000158'` do vivo, `'15'` e `'0'` dos deltas."""
    code, out = doctl()
    assert code == 0, out
    live = {k: e.get("value") for k, e in _envs(_live_before_the_update_of_december_17()).items()}
    assert {"1", "true", "02119381000158"} <= set(live.values()), "o vivo de exemplo perdeu os valores que enganam"
    written = {}
    for which in ("antes", "novo"):
        path = next(doctl.out_dir.glob(f"*-{which}.*"))
        text = path.read_text(encoding="utf-8")
        as_doctl = {k: e.get("value") for k, e in _envs(yaml.load(text, Loader=_ReadsLikeDoctl)).items()}
        not_text = sorted(k for k, value in as_doctl.items() if not isinstance(value, str | None))
        assert not_text == [], f"{path.name}: o doctl lê como número o value de {not_text}"
        written[which] = as_doctl
    assert written["antes"] == live
    novo = written["novo"]
    assert (novo[("", "MACHINE_TIMEOUT")], novo[SWITCHED], live[SWITCHED]) == ("15", "0", "1")
    assert {k: v for k, v in novo.items() if k in live and k != SWITCHED} == {
        k: v for k, v in live.items() if k in novo and k != SWITCHED
    }


#: A linha copiável que derrubou o deploy: `apps update ... --spec .do/app.<x>.yaml`, com contexto e id.
_APPLY_THE_FILE = re.compile(r"apps\s+update\b[^\n]*?--spec[\s=]+['\"]?(?:\./)?\.do/app\.[\w.-]*\.ya?ml")


def test_no_doc_makefile_or_script_recommends_applying_the_versioned_file():
    skip = {"node_modules", ".nuxt", ".output", ".git", "__pycache__"}
    files = [_ROOT / "Makefile", *_ROOT.glob("*.md")]
    for top in ("docs", "scripts", ".do", ".github", ".codex"):
        files += [p for p in (_ROOT / top).rglob("*") if p.is_file() and not skip & set(p.parts)]
    offenders = [
        f"{path.relative_to(_ROOT)}:{n}"
        for path in files
        for n, line in enumerate(path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1)
        if _APPLY_THE_FILE.search(line)
    ]
    assert offenders == [], "aplique pelo `make deploy-spec-apply`, nunca o arquivo direto"
    assert _APPLY_THE_FILE.search(f"doctl --context x apps update {APP} --spec .do/app.alpha-subdomains.yaml")


def test_drift_points_to_the_safe_path_and_not_to_the_file(tmp_path, capsys):
    (tmp_path / "vivo.yaml").write_text(yaml.safe_dump(_live_before_the_update_of_december_17()), encoding="utf-8")
    code = drift.main(["--spec", str(_ALPHA_SPEC), "--live-spec", str(tmp_path / "vivo.yaml")])
    out = capsys.readouterr().out
    assert code == 0 and "envs de app     : vivo=137 versionado=139" in out, out  # o [OK] que o Chefe viu
    assert "make deploy-spec-apply context=<ctx> app=<app-id>" in out
    assert "só pelo `make deploy-spec-apply`" in out
    assert "EV[" not in out
