"""Aceite da DEV-2026-172, tarefa 3: o revisor leva o modelo da configuração e a Constituição.

Escrito antes do código (§3.4 da spec do esquema): falha hoje e o arquivo se chama `pendente_test_*`,
fora do `make test`. A tarefa 5 o renomeia para `test_*` quando o código passa.
Sem Django: roda com ``-p no:django``.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import revisor  # noqa: E402

SPEC_COM = (
    "# Spec\n\n## Constituição\nTrecho-citado-da-lei: ### O1. Toda recusa diz o que aconteceu e o que resolve.\n"
    "Segunda-linha-da-lei: ### K1. Todo gesto deixa um fato.\n\n"
    "## Outra\nfim-da-spec\n"
)


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=revisor.ROOT, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def rodada(tmp_path, monkeypatch):
    """`cmd_rodar` com um `dsh` falso que grava os argumentos e a ordem que recebeu."""
    head, arvore = _git("rev-parse", "HEAD"), _git("rev-parse", "HEAD^{tree}")
    monkeypatch.setattr(revisor, "gh", lambda *a: json.dumps(
        {"headRefOid": head, "baseRefOid": head, "title": "t", "body": ""}))
    monkeypatch.setattr(revisor, "SAIDA", tmp_path / "saida")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-teste-" + "3" * 20)
    resposta = json.dumps({"pr": 7, "arvore": arvore, "revisor": "deepseek", "veredito": "APROVA",
                           "aceite_rodado": {"comando": "-", "resultado": "passou"}, "achados": []})
    dsh = tmp_path / "dsh"
    dsh.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" > '{tmp_path}/args.txt'\n"
                   f"cp .revisor/ordem.md '{tmp_path}/ordem.md'\ncat <<'FIM'\n{resposta}\nFIM\n")
    dsh.chmod(0o755)
    monkeypatch.setattr(revisor, "DSH", str(dsh))
    return tmp_path


def _regra_da_gravidade(ordem: str) -> bool:
    """Violar invariante citada e `importante` na mesma frase (mesmo parágrafo), não soltos no arquivo."""
    return any("violar invariante citada" in p.lower() and "importante" in p.lower()
               for p in ordem.split("\n\n"))


def _modelo_do_argv(rodada: Path) -> str | None:
    """O modelo que o `dsh` recebeu de verdade: `--model X` ou `--model=X` (uma linha por argumento)."""
    argv = (rodada / "args.txt").read_text(encoding="utf-8").splitlines()
    for i, arg in enumerate(argv):
        if arg == "--model" and i + 1 < len(argv):
            return argv[i + 1]
        if arg.startswith("--model="):
            return arg.split("=", 1)[1]
    return None


def _configurar(monkeypatch, tmp_path: Path, config: dict) -> None:
    arquivo = tmp_path / "revisor.json"
    arquivo.write_text(json.dumps({"revisor": "deepseek", "reserva": "codex", **config}), encoding="utf-8")
    monkeypatch.setattr(revisor, "CONFIG", arquivo)


def _rodar(tmp_path: Path, spec_texto: str) -> int:
    spec = tmp_path / "spec.md"
    spec.write_text(spec_texto, encoding="utf-8")
    args = type("A", (), {"pr": 7, "revisor": "deepseek", "spec": spec, "sem_publicar": True, "cego": False})
    return revisor.cmd_rodar(args)


def test_o_comando_do_dsh_leva_o_modelo_da_configuracao_e_o_veredito_o_grava(rodada, monkeypatch):
    _configurar(monkeypatch, rodada, {"modelo_deepseek": "deepseek-modelo-de-teste"})
    assert _rodar(rodada, "spec") == 0
    assert _modelo_do_argv(rodada) == "deepseek-modelo-de-teste"
    veredito = next((rodada / "saida").glob("7-*.json")).read_text(encoding="utf-8")
    assert "deepseek-modelo-de-teste" in veredito
    dado = json.loads(veredito)  # o que o `veredito` publicaria: valida pelo mesmo caminho e esquema
    assert dado.get("modelo") == "deepseek-modelo-de-teste"
    assert revisor.validar(dado, pr=7, arvore=_git("rev-parse", "HEAD^{tree}")) == []
    esquema = json.loads(revisor.SCHEMA.read_text(encoding="utf-8"))
    assert set(dado) <= set(esquema["properties"])


def test_sem_modelo_na_configuracao_o_padrao_e_o_flash(rodada, monkeypatch):
    _configurar(monkeypatch, rodada, {})
    assert _rodar(rodada, "spec") == 0
    assert _modelo_do_argv(rodada) == "deepseek-flash"
    dado = json.loads(next((rodada / "saida").glob("7-*.json")).read_text(encoding="utf-8"))
    assert dado.get("modelo") == "deepseek-flash"


def test_o_revisor_json_do_repositorio_declara_o_flash():
    config = json.loads(revisor.CONFIG.read_text(encoding="utf-8"))
    assert config.get("modelo_deepseek") == "deepseek-flash"


def test_a_ordem_traz_a_secao_constituicao_da_spec_e_a_regra_da_gravidade(rodada, monkeypatch):
    _configurar(monkeypatch, rodada, {})
    assert _rodar(rodada, SPEC_COM) == 0
    ordem = (rodada / "ordem.md").read_text(encoding="utf-8")
    assert "Trecho-citado-da-lei: ### O1. Toda recusa diz o que aconteceu e o que resolve." in ordem
    assert _regra_da_gravidade(ordem)
    assert "Segunda-linha-da-lei: ### K1. Todo gesto deixa um fato." in ordem  # a seção inteira, não a 1ª linha
    assert "fim-da-spec" not in ordem  # só a seção, não a spec toda


def test_spec_sem_a_secao_nao_leva_texto_de_lei_mas_a_regra_continua(rodada, monkeypatch):
    _configurar(monkeypatch, rodada, {})
    assert _rodar(rodada, "# Spec\n\n## Jornada\nTexto-que-nao-entra-na-ordem.\n") == 0
    ordem = (rodada / "ordem.md").read_text(encoding="utf-8")
    assert "Texto-que-nao-entra-na-ordem" not in ordem
    assert "Trecho-citado-da-lei" not in ordem
    assert _regra_da_gravidade(ordem)
