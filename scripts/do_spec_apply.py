#!/usr/bin/env python
"""O único caminho do ``doctl apps update``: parte do spec VIVO e mantém todo segredo (17/12/2026:
o arquivo do alpha aplicado direto subiu todo SECRET sem ``value`` VAZIO, deploy 618fd31b).

Vai o vivo (com o ``EV[...]`` de cada segredo) mais só os deltas COMUNS que o drift declara (cria,
apaga, troca). Recusa leitura cega e drift sujo, grava os specs em 0600 fora de checkout do git,
guarda o deployment ACTIVE, roda ``apps propose`` e só aplica com ``--yes``; se o deployment não
fica ACTIVE, imprime o comando que devolve o spec de antes. Os specs saem em JSON: em YAML o PyYAML
deixa ``02119381000158`` sem aspas, o doctl lê número e o ``apps propose`` recusou (17/12). Uso:
``make deploy-spec-apply context=shopman-do-app-admin app=<app-id> [yes=1]``.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_do_spec_drift as drift  # noqa: E402

#: Fora do repo, só do dono da máquina: o spec vivo traz o cifrado de todo segredo.
DEFAULT_OUT_DIR = Path.home() / ".shopman-spec-apply"
TERMINAL_PHASES = {"ACTIVE", "ERROR", "CANCELED", "SUPERSEDED"}


def declared_deltas(live: dict, versioned: dict) -> list[tuple[str, str, str, dict]]:
    """`(componente, ação, chave, entrada)` comuns e declarados; componente "" é env de app.

    A entrada é a do arquivo (cria, troca) ou a do vivo (apaga). Segredo nunca entra: o
    declarado só no arquivo se cria no painel."""
    live_app, file_app = drift.env_index(live), drift.env_index(versioned)
    found = [("", "cria", k, file_app[k]) for k in drift.EXPECTED_ONLY_VERSIONED if k in file_app and k not in live_app]
    found += [("", "apaga", k, live_app[k]) for k in drift.EXPECTED_ONLY_LIVE if k in live_app and k not in file_app]
    found += [
        ("", "troca", k, file_app[k])
        for k, (old, new, _why) in drift.EXPECTED_VALUE_DIVERGENCE.items()
        if (live_app.get(k, {}).get("value"), file_app.get(k, {}).get("value")) == (old, new)
    ]
    live_components, file_components = drift.service_env_index(live), drift.service_env_index(versioned)
    for name, declared in drift.EXPECTED_ONLY_VERSIONED_BY_SERVICE.items():
        in_live, in_file = live_components.get(name, {}), file_components.get(name, {})
        found += [(name, "cria", k, in_file[k]) for k in declared if k in in_file and k not in in_live]
    return sorted((d for d in found if not drift.is_secret(d[3])), key=lambda d: d[:3])


def apply_deltas(live: dict, deltas: list[tuple[str, str, str, dict]]) -> dict:
    """O vivo com os deltas. Toda outra entrada fica como veio, `EV[...]` incluído."""
    spec = copy.deepcopy(live)
    holders = {c["name"]: c for section in drift.COMPONENT_SECTIONS for c in spec.get(section) or []}
    for component, action, key, entry in deltas:
        holder = holders[component] if component else spec
        envs = holder.setdefault("envs", [])
        if action == "cria":
            envs.append(copy.deepcopy(entry))
        elif action == "apaga":
            holder["envs"] = [e for e in envs if e.get("key") != key]
        else:
            next(e for e in envs if e.get("key") == key)["value"] = entry["value"]
    return spec


def secrets(spec: dict) -> dict[tuple[str, str], dict]:
    out = {("app", key): entry for key, entry in drift.env_index(spec).items() if drift.is_secret(entry)}
    for name, envs in drift.component_env_index(spec).items():
        out |= {(name, key): entry for key, entry in envs.items() if drift.is_secret(entry)}
    return out


def _run(*args: str, context: str) -> subprocess.CompletedProcess:
    return subprocess.run(drift.doctl(*args, context=context), capture_output=True, text=True, check=False)


def _json(result: subprocess.CompletedProcess) -> dict:
    data = json.loads(result.stdout or "null") if result.returncode == 0 else None
    return (data[0] if isinstance(data, list) and data else data) or {}


def _write_private(path: Path, spec: dict) -> None:
    """JSON, nunca YAML: string sai sempre entre aspas e o doctl não adivinha tipo de ``value``."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(spec, handle, ensure_ascii=False, indent=2)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="apps update que parte do vivo e mantém os segredos")
    parser.add_argument("--context", required=True, help="contexto do doctl que lê databases")
    parser.add_argument("--app", required=True, help="UUID do app no App Platform")
    parser.add_argument("--spec", default=str(drift.DEFAULT_SPEC), help="spec versionado (fonte dos deltas)")
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR), help="onde gravar os specs (fora do repo)")
    parser.add_argument("--yes", action="store_true", help="aplica; sem ele, só o resumo e o propose")
    parser.add_argument("--poll", type=float, default=15.0, help="segundos entre leituras do deployment")
    parser.add_argument("--timeout", type=float, default=1800.0, help="segundos até desistir de acompanhar")
    args = parser.parse_args(argv)
    ctx, app = args.context, args.app

    out_dir = Path(args.out_dir).expanduser().resolve()
    if out_dir.is_relative_to(drift.REPO_ROOT) or any((d / ".git").exists() for d in (out_dir, *out_dir.parents)):
        print(f"⛔ {out_dir} fica num checkout do git (ou no repo), e o spec vivo traz o cifrado. Use outro --out-dir.")
        return 2
    if not drift.token_reads_databases(context=ctx):
        print(f"⛔ leitura cega: o contexto {ctx} não lê databases (29-30/09/2026). Use shopman-do-app-admin.")
        return 2
    try:
        live = drift.fetch_live_spec(app, context=ctx)
    except RuntimeError as exc:
        print(f"⛔ {exc}")
        return 2

    out_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    before_path, new_path = out_dir / f"{app}-{stamp}-antes.json", out_dir / f"{app}-{stamp}-novo.json"
    _write_private(before_path, live)
    if drift.main(["--spec", args.spec, "--live-spec", str(before_path)]) != 0:
        print("⛔ o drift não está limpo; nada foi aplicado. Segredo se troca no painel, nunca por aqui.")
        return 1

    deltas = declared_deltas(live, drift.load_spec(drift.REPO_ROOT / args.spec))
    result = apply_deltas(live, deltas)
    if secrets(result) != secrets(live):
        print("⛔ o spec novo mexeria em segredo; nada foi aplicado.")
        return 1
    print(
        f"\nApp {app}: {len(deltas)} mudanças em env comum; {len(secrets(live))} segredos ficam com o cifrado do vivo."
    )
    for component, action, key, entry in deltas:
        value = "" if action == "apaga" else f" = {entry.get('value')!r}"
        value += f" (vivo {drift.env_index(live)[key].get('value')!r})" if action == "troca" else ""
        print(f"  {'+-~'['cria apaga troca'.split().index(action)]} {component or 'app'}: {action} {key}{value}")
    if not deltas:
        print("Nada a aplicar: o vivo já é o arquivo.")
        return 0
    _write_private(new_path, result)
    print(f"Spec novo (0600): {new_path}\nSpec de antes (0600): {before_path}")

    active = (_json(_run("apps", "get", app, "-o", "json", context=ctx)).get("active_deployment") or {}).get("id")
    print(f"Deployment ACTIVE agora: {active or 'não lido'}")
    propose = _run("apps", "propose", "--spec", str(new_path), "--app", app, "-o", "json", context=ctx)
    if propose.returncode != 0:
        print(f"⛔ o App Platform recusou o spec novo no propose; nada foi aplicado.\n{propose.stderr.strip()}")
        return 1
    print("propose: o App Platform aceitou o spec novo.")
    if not args.yes:
        print(f"Nada foi aplicado. Para aplicar: make deploy-spec-apply context={ctx} app={app} yes=1")
        return 0

    update = _run("apps", "update", app, "--spec", str(new_path), "-o", "json", context=ctx)
    if update.returncode != 0:
        print(f"⛔ apps update recusado: {update.stderr.strip()}\n   Confira com make deploy-spec-drift context={ctx}.")
        return 1
    deployment = next(
        (
            got[field]["id"]
            for got in (_json(update), _json(_run("apps", "get", app, "-o", "json", context=ctx)))
            for field in ("pending_deployment", "in_progress_deployment")
            if (got.get(field) or {}).get("id")
        ),
        None,
    )
    phase, deadline = None, time.monotonic() + args.timeout
    while deployment and phase not in TERMINAL_PHASES and time.monotonic() < deadline:
        phase = _json(_run("apps", "get-deployment", app, deployment, "-o", "json", context=ctx)).get("phase")
        if phase not in TERMINAL_PHASES:
            time.sleep(args.poll)
    if phase == "ACTIVE":
        print(f"Deployment {deployment}: ACTIVE. Confira com make deploy-spec-drift context={ctx}.")
        return 0
    print(
        f"⛔ deployment {deployment or 'não achado'}: {phase or 'sem fase lida'}.\n"
        f"   Para devolver o spec de antes (o do deployment {active or '?'}):\n"
        f"   doctl --context {ctx} apps update {app} --spec {before_path}"
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
