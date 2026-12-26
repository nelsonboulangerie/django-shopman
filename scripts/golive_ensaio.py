#!/usr/bin/env python
"""Ferramentas do ENSAIO GERAL da virada: tudo fora do app vivo.

O roteiro é ``docs/runbooks/ensaio-geral-da-virada.md``. Três subcomandos, todos
só de arquivo (nenhum ``doctl``, nenhuma rede, nenhum ``apps update``):

``depois``
    Lê o spec guardado na abertura (``antes``) e escreve o spec como ele ficaria
    depois de o dono colar o delta do dia D (a tabela ``DELTA`` de
    ``scripts/golive_spec_delta.py``). Com ele o ensaio roda o delta, o
    ``production-readiness`` em modo alvo e o ``doctl apps propose`` (validação
    da DO, sem aplicar) contra o estado do dia D, sem o dia D ter acontecido.
    Segredo que o dia D troca vira marcador em texto (``ENSAIO-NAO-APLICAR-…``,
    tipo ``SECRET``); a chave publicável do Stripe vira ``pk_live_ENSAIO…``.

``reapontar``
    Escreve os dois arquivos do passo 4 do rollback de dado (cutover §0b): a
    ida, com o componente de banco do app renomeado (``postgres`` vira
    ``postgres-restaurado``) e apontando para o cluster restaurado, e toda
    referência ``${postgres.…}`` (o ``DATABASE_URL``) trocada para o nome novo;
    e a volta, que é o spec guardado. Trocar só o ``cluster_name`` não
    reaponta: no ensaio de 21/12 a referência continuou resolvendo para o pool
    do cluster original, o valor resolvido não mudou e nenhum contêiner
    reiniciou. Com o nome novo a referência muda de texto e de valor, e todo
    componente que a usa sobe de novo. O script recusa escrever se a diferença
    entre ida e volta passar do nome, do ``cluster_name`` e das referências.

``env``
    Escreve um arquivo ``export CHAVE='valor'`` com o env efetivo de um
    componente Django do spec (o do app, com o do componente por cima), para
    rodar ``manage.py check --deploy`` (SHOPMAN_E026/E027 inclusive) e o app
    localmente contra o banco restaurado. Segredo do spec nunca é lido: vira
    valor SINTÉTICO (não autentica em provedor nenhum) ou sai da lista, e as
    referências ``${...}`` do App Platform viram as URLs do ensaio.

Nenhum arquivo destes pode ser aplicado no app vivo. Os três se recusam a
escrever dentro do repositório: o ``antes`` tem segredos cifrados e o ``env``
tem valores sintéticos que não têm o que fazer num commit.

Saída: 0 escreveu; 2 entrada inválida (spec ilegível, caminho dentro do
repositório, componente inexistente, falta de argumento).
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import secrets
import shlex
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

try:
    import yaml
except ImportError as exc:  # pragma: no cover - o .venv da raiz tem PyYAML
    print("PyYAML ausente: rode com .venv/bin/python", file=sys.stderr)
    raise SystemExit(2) from exc

from scripts import golive_spec_delta as delta  # noqa: E402

#: Prefixo de todo valor que este script inventa. Quem achar isto num painel
#: sabe de onde veio e que não é credencial.
MARK = "ENSAIO-NAO-APLICAR"
HEADER = (
    "# ENSAIO GERAL DA VIRADA: gerado por scripts/golive_ensaio.py.\n"
    "# NUNCA aplicar no app vivo (doctl apps update / painel). Ver\n"
    "# docs/runbooks/ensaio-geral-da-virada.md.\n"
)

_REF = re.compile(r"\$\{[^}]+\}")

#: Segredos que o ``env`` não sintetiza: formato estruturado (certificado,
#: chave VAPID, DSN) ou efeito que o ensaio não quer (Sentry, SMTP). Sem eles o
#: ``check --deploy`` só avisa (W019 do VAPID) ou não olha.
_DROP_SECRETS = (
    "EFI_CERTIFICATE_PEM_BASE64",
    "EFI_CERTIFICATE_BASE64",
    "EFI_CERTIFICATE_PEM",
    "PURCHASE_NFE_CERTIFICATE_PFX_BASE64",
    "PURCHASE_NFE_CERTIFICATE_PASSWORD",
    "VAPID_PRIVATE_KEY",
    "VAPID_PUBLIC_KEY",
    "VAPID_CLAIMS_EMAIL",
    "SENTRY_DSN",
    "EMAIL_HOST_PASSWORD",
)

#: Segredos com formato fixo que o settings parseia.
_FIXED_SECRETS = {"SHOPMAN_PRIVACY_RECEIPT_HMAC_PREVIOUS_KEYS": "{}"}


class EnsaioError(RuntimeError):
    pass


# ── Escrita ──────────────────────────────────────────────────────────────────


def dump_spec(spec: dict) -> str:
    """O spec em JSON, depois do cabeçalho (comentário de YAML, que o doctl e o PyYAML ignoram).

    JSON, nunca YAML: todo texto sai entre aspas e nenhum leitor adivinha tipo de
    ``envs[].value``. O Dumper de antes adivinhava quando pôr aspas e errou em
    ``0o17``: texto para o PyYAML (YAML 1.1), número para o doctl, que recusa o
    spec inteiro ("cannot unmarshal number into ... envs.value"). O mesmo conserto
    do ``scripts/do_spec_apply.py`` (#5450).
    """
    return HEADER + json.dumps(spec, ensure_ascii=False, indent=2) + "\n"


def _guard_outside_repo(path: Path) -> Path:
    resolved = path.expanduser().resolve()
    if resolved == _ROOT or _ROOT in resolved.parents:
        raise EnsaioError(f"{path}: dentro do repositório. Escreva fora dele (ex.: ~/ensaio-virada/).")
    return resolved


def _write(path: str, text: str) -> Path:
    target = _guard_outside_repo(Path(path))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    target.chmod(0o600)
    return target


# ── depois ───────────────────────────────────────────────────────────────────


def _env_lists(spec: dict) -> list[list[dict]]:
    """A lista de env do app e a de cada componente Django (onde o delta olha)."""
    lists = [spec.setdefault("envs", [])]
    lists.extend(component.setdefault("envs", []) for component in delta.django_components(spec).values())
    return lists


def _set_everywhere(spec: dict, key: str, value: str, *, secret: bool = False) -> None:
    """Escreve ``key`` no env do app e por cima de todo override de componente."""
    touched = False
    for envs in _env_lists(spec):
        for entry in envs:
            if entry.get("key") == key:
                entry["value"] = value
                entry["type"] = "SECRET" if secret else "GENERAL"
                touched = True
    if not touched:
        entry = {"key": key, "scope": "RUN_AND_BUILD_TIME", "value": value}
        if secret:
            entry["type"] = "SECRET"
        spec["envs"].append(entry)


def _append_everywhere(spec: dict, key: str, item: str) -> None:
    """Acrescenta ``item`` à lista separada por vírgula de ``key``, sem tirar nada."""
    touched = False
    for envs in _env_lists(spec):
        for entry in envs:
            if entry.get("key") == key:
                parts = [p.strip() for p in str(entry.get("value") or "").split(",") if p.strip()]
                if item not in parts:
                    parts.append(item)
                entry["value"] = ",".join(parts)
                touched = True
    if not touched:
        spec["envs"].append({"key": key, "scope": "RUN_AND_BUILD_TIME", "value": item})


def _remove_everywhere(spec: dict, key: str) -> None:
    for envs in _env_lists(spec):
        envs[:] = [entry for entry in envs if entry.get("key") != key]


def apply_delta(antes: dict, canais: tuple[str, ...] = tuple(delta.CANAIS)) -> tuple[dict, list[str]]:
    """O spec como fica depois da gravação única do dia D com ``canais`` abrindo, e o que mudou."""
    if not delta.django_components(antes):
        raise EnsaioError("o spec não tem componente Django (run_command com manage.py/config.asgi)")
    depois = copy.deepcopy(antes)
    changes: list[str] = []
    findings = {f.row.key: f for f in delta.evaluate(antes, etapa="dia-d", canais=canais)}
    for row in delta.DELTA:
        finding = findings[row.key]
        rule = finding.rule
        if rule.kind == "rotated" and finding.status != "ok":
            _set_everywhere(depois, row.key, f"{MARK}-{row.key}", secret=True)
            changes.append(f"{row.key}: segredo novo (marcador)")
            continue
        if finding.status in {"ok", "depois"}:
            continue
        if rule.kind in {"equals", "equals_or_absent"}:
            _set_everywhere(depois, row.key, rule.value)
            changes.append(f"{row.key} = {rule.value}")
        elif rule.kind == "true":
            _set_everywhere(depois, row.key, "true")
            changes.append(f"{row.key} = true")
        elif rule.kind in {"off", "absent"}:
            _remove_everywhere(depois, row.key)
            changes.append(f"apagar {row.key}")
        elif rule.kind == "prefix":
            _set_everywhere(depois, row.key, f"{rule.value}{MARK.replace('-', '_')}")
            changes.append(f"{row.key} = {rule.value}… (marcador)")
        elif rule.kind == "includes":
            _append_everywhere(depois, row.key, rule.value)
            changes.append(f"{row.key}: acrescentar ,{rule.value}")
        else:
            # ``present`` faltando: o dia D não inventa valor. Fica [VIRAR] no
            # delta do depois, que é o achado do ensaio.
            changes.append(f"{row.key}: FALTA no spec (o ensaio não inventa)")
    return depois, changes


# ── reapontar ────────────────────────────────────────────────────────────────

#: Nome do componente de banco no spec da ida (passo 4 do §0b). Outro nome que o
#: de antes obriga o App Platform a resolver a referência de novo.
REPOINT_NAME = "postgres-restaurado"

#: Nome de componente do App Platform: minúsculas, dígitos e hífen, 2 a 32.
_COMPONENT_NAME = re.compile(r"^[a-z][a-z0-9-]{0,30}[a-z0-9]$")

#: Onde o App Platform aceita env: o app e cada tipo de componente.
_COMPONENT_KINDS = ("services", "workers", "jobs", "static_sites", "functions")


def _all_env_lists(spec: dict) -> list[tuple[str, list[dict]]]:
    """Toda lista de env do spec, com o rótulo de onde ela mora."""
    out = [("app", spec.get("envs") or [])]
    for kind in _COMPONENT_KINDS:
        for component in spec.get(kind) or []:
            out.append((str(component.get("name") or kind), component.get("envs") or []))
    return out


def _flat(node, prefix: str = ""):
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _flat(value, f"{prefix}.{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _flat(value, f"{prefix}[{index}]")
    else:
        yield prefix, node


def _changed_paths(a: dict, b: dict) -> set[str]:
    left, right = dict(_flat(a)), dict(_flat(b))
    return {key for key in left.keys() | right.keys() if left.get(key) != right.get(key)}


def repoint(
    antes: dict, *, cluster: str, database: str = "postgres", new_name: str = REPOINT_NAME
) -> tuple[dict, list[str]]:
    """O spec da ida do §0b e o que mudou.

    Renomeia o banco ``database`` para ``new_name``, aponta-o para ``cluster`` e troca
    ``${database.`` por ``${new_name.`` em toda env. Nada mais muda: o resto, os
    ``EV[...]`` inclusive, fica igual ao ``antes``.
    """
    cluster = cluster.strip()
    if not cluster:
        raise EnsaioError("--cluster vazio")
    if not _COMPONENT_NAME.match(new_name) or new_name == database:
        raise EnsaioError(f"--nome-novo {new_name!r} inválido: minúsculas, dígitos e hífen, diferente de {database!r}")
    novo = copy.deepcopy(antes)
    databases = novo.get("databases") or []
    if any(entry.get("name") == new_name for entry in databases):
        raise EnsaioError(f"o spec já tem banco chamado {new_name!r}: ele já está reapontado?")
    target = next((entry for entry in databases if entry.get("name") == database), None)
    if target is None:
        raise EnsaioError(f"o spec não tem banco chamado {database!r} no bloco databases")
    old_cluster = str(target.get("cluster_name") or "")
    if not old_cluster:
        raise EnsaioError(f"o banco {database!r} do spec não tem cluster_name (não é cluster gerenciado)")
    if old_cluster == cluster:
        raise EnsaioError(f"o banco {database!r} já aponta para {cluster!r}")
    index = databases.index(target)
    target["name"] = new_name
    target["cluster_name"] = cluster
    changes = [
        f"databases[{index}].name: {database} → {new_name}",
        f"databases[{index}].cluster_name: {old_cluster} → {cluster}",
    ]
    old_ref, new_ref = "${" + database + ".", "${" + new_name + "."
    for where, envs in _all_env_lists(novo):
        for entry in envs:
            value = entry.get("value")
            if isinstance(value, str) and old_ref in value:
                entry["value"] = value.replace(old_ref, new_ref)
                changes.append(f"{entry.get('key')} ({where}): {value} → {entry['value']}")
    if len(changes) == 2:
        raise EnsaioError(
            f"nenhuma env usa {old_ref}…}}: sem trocar a referência o app não muda de banco "
            "(ensaio de 21/12). Confira o DATABASE_URL do spec."
        )
    leftover = sorted(path for path, value in _flat(novo) if isinstance(value, str) and old_ref in value)
    if leftover:
        raise EnsaioError(f"referência a {database!r} fora das envs, o script não sabe trocar: {', '.join(leftover)}")
    allowed = {f".databases[{index}].name", f".databases[{index}].cluster_name"}
    allowed |= {
        path
        for path, value in _flat(novo)
        if path.endswith(".value") and isinstance(value, str) and new_ref in value
    }
    extra = _changed_paths(antes, novo) - allowed
    if extra:  # pragma: no cover - guarda do próprio script: só o nome, o cluster e as referências mudam
        raise EnsaioError(f"a ida mudaria mais do que o banco: {', '.join(sorted(extra))}")
    return novo, changes


def pools_required(spec: dict, *, name: str) -> list[str]:
    """Pools que as referências ``${name.<pool>.…}`` exigem no cluster novo."""
    pattern = re.compile(r"\$\{" + re.escape(name) + r"\.([A-Za-z0-9_-]+)\.[A-Z_]+\}")
    found = {
        match
        for _where, envs in _all_env_lists(spec)
        for entry in envs
        for match in pattern.findall(str(entry.get("value") or ""))
    }
    return sorted(found)


# ── env ──────────────────────────────────────────────────────────────────────


def _synthetic(key: str, envs: dict[str, dict]) -> str:
    if key in _FIXED_SECRETS:
        return _FIXED_SECRETS[key]
    token = secrets.token_hex(24)
    if key == "STRIPE_SECRET_KEY":
        publishable = str((envs.get("STRIPE_PUBLISHABLE_KEY") or {}).get("value", ""))
        mode = "live" if publishable.startswith("pk_live_") else "test"
        return f"sk_{mode}_ensaio_{token}"
    if key == "STRIPE_WEBHOOK_SECRET":
        return f"whsec_ensaio_{token}"
    return f"ensaio-sintetico-{token}"


def build_env(
    spec: dict,
    *,
    component: str,
    database_url: str,
    redis_url: str,
    efi_cert_path: str = "",
    extra_hosts: tuple[str, ...] = (),
) -> tuple[dict[str, str], dict[str, list[str]]]:
    """Env do processo ``component`` para rodar local; e o relato (só nomes)."""
    components = delta.django_components(spec)
    if component not in components:
        raise EnsaioError(f"componente Django {component!r} não está no spec (há: {', '.join(sorted(components))})")
    effective = delta.effective_envs(spec, components[component])
    out: dict[str, str] = {}
    report: dict[str, list[str]] = {"sintetico": [], "fora": [], "referencia": []}
    for key, entry in effective.items():
        value = str(entry.get("value", ""))
        if delta._is_secret(entry):
            if key in _DROP_SECRETS:
                report["fora"].append(key)
                continue
            out[key] = _synthetic(key, effective)
            report["sintetico"].append(key)
            continue
        if _REF.search(value):
            if key == "DATABASE_URL":
                out[key] = database_url
            elif key == "REDIS_URL":
                out[key] = redis_url
            else:
                report["fora"].append(key)
                continue
            report["referencia"].append(key)
            continue
        out[key] = value
    if any(key.startswith("EFI_CERTIFICATE") for key in effective):
        if not efi_cert_path:
            raise EnsaioError(
                "o spec tem certificado da Efí: passe --efi-cert-path com um PEM sintético "
                "(receita no runbook do ensaio, passo do check --deploy)"
            )
        out["EFI_CERTIFICATE_PATH"] = efi_cert_path
        report["sintetico"].append("EFI_CERTIFICATE_PATH")
    if extra_hosts:
        hosts = [h for h in out.get("DJANGO_ALLOWED_HOSTS", "").split(",") if h.strip()]
        out["DJANGO_ALLOWED_HOSTS"] = ",".join([*hosts, *extra_hosts])
    for key in ("DATABASE_URL", "REDIS_URL"):
        if key not in out:
            out[key] = database_url if key == "DATABASE_URL" else redis_url
            report["referencia"].append(key)
    return out, report


def render_env(values: dict[str, str], report: dict[str, list[str]], *, component: str) -> str:
    lines = [
        HEADER.rstrip("\n"),
        f"# Env efetivo do componente {component!r}. Segredos: SINTÉTICOS, nenhum vale em provedor.",
        f"# sintéticos: {', '.join(sorted(report['sintetico'])) or '-'}",
        f"# fora (formato estruturado ou efeito indesejado no ensaio): {', '.join(sorted(report['fora'])) or '-'}",
        f"# referências do App Platform trocadas pelas do ensaio: {', '.join(sorted(report['referencia'])) or '-'}",
    ]
    lines.extend(f"export {key}={shlex.quote(value)}" for key, value in sorted(values.items()))
    return "\n".join(lines) + "\n"


# ── CLI ──────────────────────────────────────────────────────────────────────


def _load(path: str) -> dict:
    try:
        data = yaml.safe_load(Path(path).expanduser().read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise EnsaioError(f"não consegui ler {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise EnsaioError(f"{path} não é um spec do App Platform")
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_depois = sub.add_parser("depois", help="spec do dia D, a partir do spec guardado (só arquivo)")
    p_depois.add_argument("--antes", required=True, help="spec guardado na abertura (doctl apps spec get)")
    p_depois.add_argument("--saida", required=True, help="arquivo a escrever, FORA do repositório")
    p_depois.add_argument(
        "--canais", type=delta.parse_canais, default=delta.CANAIS_DA_ABERTURA, help="canais que abrem (padrão: pdv)"
    )

    p_rep = sub.add_parser("reapontar", help="ida e volta do §0b: o app no cluster restaurado e de volta")
    p_rep.add_argument("--antes", required=True, help="spec vivo guardado no passo 1 (doctl apps spec get)")
    p_rep.add_argument("--cluster", required=True, help="nome do cluster restaurado (doctl databases list)")
    p_rep.add_argument("--banco", default="postgres", help="nome do banco no bloco databases (default: postgres)")
    p_rep.add_argument("--nome-novo", default=REPOINT_NAME, help=f"nome do banco na ida (default: {REPOINT_NAME})")
    p_rep.add_argument("--saida", required=True, help="spec da ida, FORA do repositório")
    p_rep.add_argument("--saida-volta", required=True, help="spec da volta (o guardado, em JSON), FORA do repositório")

    p_env = sub.add_parser("env", help="env de um componente, com segredos sintéticos, para rodar local")
    p_env.add_argument("--spec", required=True)
    p_env.add_argument("--componente", default="release")
    p_env.add_argument("--database-url", required=True, help="banco restaurado (local, porta do ensaio)")
    p_env.add_argument("--redis-url", required=True)
    p_env.add_argument("--efi-cert-path", default="", help="PEM sintético (openssl req -x509 …)")
    p_env.add_argument("--host-extra", action="append", default=[], help="host a somar ao DJANGO_ALLOWED_HOSTS")
    p_env.add_argument("--saida", required=True)

    args = parser.parse_args(argv)
    try:
        if args.cmd == "depois":
            depois, changes = apply_delta(_load(args.antes), args.canais)
            target = _write(args.saida, dump_spec(depois))
            print(f"escrevi {target} ({len(changes)} mudança(s) do dia D):")
            print("\n".join(f"  - {line}" for line in changes))
        elif args.cmd == "reapontar":
            paths = [Path(x).expanduser() for x in (args.antes, args.saida, args.saida_volta)]
            existing = [path for path in paths if path.exists()]
            if len({path.resolve() for path in paths}) < 3 or any(
                a.samefile(b) for i, a in enumerate(existing) for b in existing[i + 1 :]
            ):  # link simbólico ou físico para o mesmo arquivo: a volta apagaria a ida
                raise EnsaioError("--antes, --saida e --saida-volta têm de ser três arquivos diferentes")
            antes = _load(args.antes)
            ida, changes = repoint(antes, cluster=args.cluster, database=args.banco, new_name=args.nome_novo)
            target = _write(args.saida, dump_spec(ida))
            back = _write(args.saida_volta, dump_spec(antes))
            print(f"escrevi a ida em {target} ({len(changes)} mudanças, nada mais muda):")
            print("\n".join(f"  - {line}" for line in changes))
            pools = ", ".join(pools_required(ida, name=args.nome_novo)) or "nenhum"
            print(f"pool que o cluster restaurado tem de ter, com o mesmo nome: {pools}")
            print(f"escrevi a volta em {back}: o spec guardado, que desfaz as {len(changes)} mudanças")
        else:
            values, report = build_env(
                _load(args.spec),
                component=args.componente,
                database_url=args.database_url,
                redis_url=args.redis_url,
                efi_cert_path=args.efi_cert_path,
                extra_hosts=tuple(args.host_extra),
            )
            target = _write(args.saida, render_env(values, report, component=args.componente))
            print(
                f"escrevi {target}: {len(values)} variáveis, {len(report['sintetico'])} sintéticas, "
                f"{len(report['fora'])} fora"
            )
    except EnsaioError as exc:
        print(f"golive-ensaio: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
