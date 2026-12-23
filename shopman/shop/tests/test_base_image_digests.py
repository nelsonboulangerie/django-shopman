"""Imagens base fixadas por digest, e a CI construindo com o MESMO digest.

O tag (``python:3.12-slim``) anda sozinho: o build de hoje e o de amanhã podem sair
de bases diferentes sem nenhum commit. O digest ``@sha256`` fixa a imagem exata. O
deploy puxa pelo espelho do Google (``mirror.gcr.io``), e a CI troca só o REGISTRO
(espelho no GHCR, ``ci-image-mirror.yml``), nunca a imagem: se o build-arg da CI
carregar outro digest, a CI prova uma base que o deploy não usa.
"""

from __future__ import annotations

import pathlib
import re

import pytest

pytestmark = pytest.mark.varredura

ROOT = pathlib.Path(__file__).resolve().parents[3]
DOCKERFILES = ("Dockerfile", "surfaces/Dockerfile.surface", "surfaces/Dockerfile.operator-group")
WORKFLOWS = ("runtime-gate.yml", "surfaces-gate.yml", "operator-groups-gate.yml")
_DIGEST = r"@sha256:[0-9a-f]{64}$"


def _bare(ref: str) -> str:
    """``registro/caminho/nome:tag@sha256:...`` → ``nome:tag@sha256:...`` (o digest não tem ``/``)."""
    return ref.rsplit("/", 1)[-1]


def _pinned_bases() -> dict[str, str]:
    """``nome:tag`` → a referência inteira (registro e digest) de cada base dos Dockerfiles."""
    pinned: dict[str, str] = {}
    for name in DOCKERFILES:
        source = (ROOT / name).read_text()
        syntax = re.search(r"^# syntax=(\S+)$", source, re.M)
        assert syntax and re.search(_DIGEST, syntax.group(1)), f"{name}: frontend sem digest"
        refs = [syntax.group(1)]
        for arg in re.findall(r"^ARG (?:PYTHON|NODE)_IMAGE=(\S+)$", source, re.M):
            assert re.search(_DIGEST, arg), f"{name}: base {arg} sem digest"
            refs.append(arg)
        for ref in refs:
            base = _bare(ref).split("@", 1)[0]
            assert pinned.setdefault(base, ref) == ref, f"{base} com referências diferentes entre Dockerfiles"
    return pinned


def test_dockerfile_bases_are_pinned_by_digest():
    assert set(_pinned_bases()) == {"dockerfile:1", "python:3.12-slim", "node:22-alpine"}


def test_ci_mirror_build_args_carry_the_same_digest():
    pinned = _pinned_bases()
    seen = 0
    for workflow in WORKFLOWS:
        source = (ROOT / ".github" / "workflows" / workflow).read_text()
        for ref in re.findall(r"(?:IMAGE|SYNTAX)=ghcr\.io/nelsonboulangerie/ci-mirror/(\S+)", source):
            base = ref.split("@", 1)[0]
            assert base in pinned, f"{workflow}: {base} não é base de Dockerfile"
            assert ref == _bare(pinned[base]), f"{workflow}: {ref} diverge do Dockerfile ({pinned[base]})"
            seen += 1
    assert seen >= 6


def test_deploy_pulls_buildkit_from_the_google_mirror_not_docker_hub():
    """O BuildKit do deploy vem do mirror.gcr.io (DEV-2026-1335): o pull anônimo no Docker Hub parou o deploy."""
    import yaml

    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "deploy-images.yml").read_text())
    buildx = [
        step for job in workflow["jobs"].values() for step in job.get("steps", [])
        if str(step.get("uses", "")).startswith("docker/setup-buildx-action")
    ]
    assert buildx, "o deploy não monta o Buildx"
    for step in buildx:
        opts = str((step.get("with") or {}).get("driver-opts", "")).split()
        images = [opt for opt in opts if opt.startswith("image=")]
        assert images == ["image=mirror.gcr.io/moby/buildkit:buildx-stable-1"], f"BuildKit fora do espelho: {step}"


def test_deploy_pulls_base_images_from_the_google_mirror_not_docker_hub():
    """As bases do deploy vêm do mirror.gcr.io (DEV-2026-1344, #5381), como o BuildKit.

    O deploy constrói com os defaults dos Dockerfiles. Default sem registro é o Docker Hub,
    e o pull anônimo lá parou o deploy em 16/12/2026. O espelho serve o mesmo digest.
    """
    import yaml

    mirror = {
        "python:3.12-slim": "mirror.gcr.io/library/",
        "node:22-alpine": "mirror.gcr.io/library/",
        "dockerfile:1": "mirror.gcr.io/docker/",
    }
    for base, ref in _pinned_bases().items():
        assert ref == mirror[base] + _bare(ref), f"{base} fora do espelho do Google: {ref}"

    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "deploy-images.yml").read_text())
    for job in workflow["jobs"].values():
        for step in job.get("steps", []):
            if str(step.get("uses", "")).startswith("docker/build-push-action"):
                args = str((step.get("with") or {}).get("build-args", ""))
                assert not re.search(r"^\s*(\w+_IMAGE|BUILDKIT_SYNTAX)=", args, re.M), f"o deploy troca a base: {args}"
