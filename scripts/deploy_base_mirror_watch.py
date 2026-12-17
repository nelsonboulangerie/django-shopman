#!/usr/bin/env python3
"""O mirror.gcr.io ainda serve cada base que o deploy fixa nos Dockerfiles? Vigia diária (#5386, DEV-2026-1347).

O espelho é cache e pode descartar um digest. Pergunta ao registro, só leitura e sem login: índice, manifesto
linux/amd64 e config respondem 200. `check` grava os problemas e sai 1; `report` leva o resultado à issue fixa de
label `alerta` (padrão do #5373): vermelho abre ou comenta, verde fecha, cancelado não mexe. Só stdlib.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from issue_aberta import criar_issue, gh_cli, issue_aberta

DOCKERFILES = ("Dockerfile", "surfaces/Dockerfile.surface", "surfaces/Dockerfile.operator-group")
ACCEPT = ", ".join(f"application/vnd.{t}+json" for t in (
    "oci.image.index.v1", "docker.distribution.manifest.list.v2", "oci.image.manifest.v1",
    "docker.distribution.manifest.v2"))
TITLE = "Espelho do Google sem uma imagem base fixada do deploy"


def fetch(url: str) -> tuple[int, bytes]:
    """GET de leitura com três tentativas para erro de rede, 429 e 5xx; 404 e 401 voltam na hora."""
    for tentativa in range(3):
        try:
            req = urllib.request.Request(url, headers={"Accept": ACCEPT})
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            status = exc.code
            if status != 429 and status < 500:
                return status, b""
        except urllib.error.URLError:
            status = 0
        time.sleep(5 * (tentativa + 1))
    return status, b""


def pinned_refs(root: Path) -> list[str]:
    """Toda referência `mirror.gcr.io/...@sha256:` fora de comentário (a diretiva `# syntax=` conta)."""
    linhas = (linha for name in DOCKERFILES for linha in (root / name).read_text(encoding="utf-8").splitlines()
              if re.match(r"\s*#\s*syntax\s*=", linha, re.I) or not linha.lstrip().startswith("#"))
    return sorted(set(re.findall(r"mirror\.gcr\.io/[^\s@]+@sha256:[0-9a-f]+", "\n".join(linhas))))


def check_ref(ref: str, get) -> str | None:
    """O que falta no espelho para `ref`, ou None se o índice, o manifesto amd64 e o config respondem 200."""
    host, rest = ref.split("/", 1)
    name, digest = rest.split("@", 1)
    base = f"https://{host}/v2/{name.rsplit(':', 1)[0]}"
    status, body = get(f"{base}/manifests/{digest}")
    if status != 200:
        return f"índice respondeu {status}"
    manifest = json.loads(body)
    if "manifests" in manifest:
        amd64 = next((m["digest"] for m in manifest["manifests"]
                      if m.get("platform", {}).get("os") == "linux"
                      and m["platform"].get("architecture") == "amd64"), None)
        if amd64 is None:
            return "índice sem linux/amd64"
        status, body = get(f"{base}/manifests/{amd64}")
        if status != 200:
            return f"manifesto linux/amd64 respondeu {status}"
        manifest = json.loads(body)
    status, _ = get(f"{base}/blobs/{manifest['config']['digest']}")
    return None if status == 200 else f"config respondeu {status}"


def check(root: Path, get) -> list[str]:
    refs = pinned_refs(root)
    if not refs:
        return ["- nenhuma base do mirror.gcr.io nos Dockerfiles: a vigia não tem o que conferir."]
    return [f"- `{ref}`: {problema}" for ref in refs if (problema := check_ref(ref, get))]


def reconcile(result: str, report: Path, gh, run_url: str, assignee: str = "") -> str:
    """Aplica o resultado do job da vigia à issue fixa e diz o que fez."""
    if result not in ("failure", "success"):
        return f"resultado {result or 'vazio'}: nada a fazer"
    aberta = issue_aberta(gh, TITLE)
    if result == "success":
        if aberta is None:
            return "verde, sem issue: nada a fazer"
        n = str(aberta["number"])
        gh("issue", "comment", n, "--body", f"O espelho voltou a servir todas as bases fixadas: {run_url}. Fechando.")
        gh("issue", "close", n)
        return f"issue #{n} fechada"
    try:
        problemas = json.loads(report.read_text(encoding="utf-8"))["problems"]
    except (OSError, ValueError, KeyError):
        problemas = ["- o relatório não saiu: o job caiu antes dele. A causa está no log do run."]
    body = "\n".join([
        f"O mirror.gcr.io não serve tudo o que o deploy fixa nos Dockerfiles: {run_url}",
        "",
        *problemas,
        "",
        "O próximo deploy que construir essa imagem falha ao puxar a base. O que fazer: fixar nos Dockerfiles um",
        "digest que o espelho serve (o tag atual da mesma imagem), no mesmo PR que troca os build-args dos gates.",
        "Esta issue fecha sozinha quando a vigia diária voltar ao verde. DEV-2026-1347.",
    ])
    if aberta is not None:
        gh("issue", "comment", str(aberta["number"]), "--body", body)
        return f"issue #{aberta['number']} comentada"
    criar_issue(gh, TITLE, "alerta", body, assignee)
    return "issue aberta"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("acao", choices=("check", "report"))
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--report", type=Path, default=Path("deploy-base-mirror.json"))
    parser.add_argument("--result", default="", help="needs.<job>.result da vigia (só no report)")
    args = parser.parse_args(argv)
    if args.acao == "report":
        print(reconcile(args.result, args.report, gh_cli, os.environ["RUN_URL"], os.environ.get("ASSIGNEE", "")))
        return 0
    problemas = check(args.root, fetch)
    args.report.write_text(json.dumps({"problems": problemas}, ensure_ascii=False, indent=2), encoding="utf-8")
    for linha in problemas:
        print(f"::error title=Espelho das bases::{linha}")
    print("\n".join(problemas) or "o espelho serve todas as bases fixadas")
    return 1 if problemas else 0


if __name__ == "__main__":
    raise SystemExit(main())
