"""DEV-2026-1407: corrigido o corpo do PR, rodar de novo o job Quality basta, sem commit vazio.

O rerun da CI reaproveita o payload do evento, que guarda o corpo da hora do push. As travas do corpo no Quality
(Compromissos e a prova vermelho-verde do trilho rápido) decidem pelo corpo VIVO do PR, lido pela API. Cada teste
monta o ambiente do passo como o runner o monta num rerun: as expressões `${{ }}` do próprio workflow resolvidas
contra um payload com o corpo ANTIGO, e um `gh` falso no PATH que responde o corpo CORRIGIDO.
"""

from __future__ import annotations

import json
import os
import re
import stat
from pathlib import Path

import pytest
import yaml

from scripts import check_commitments as guard
from scripts import prova_vermelho_verde as pvv

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-210).
EXERCISES = (".github/workflows/runtime-gate.yml",)

WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/runtime-gate.yml"
NUMERO = 77
TITULO = "fix(caixa): troco"
ANTIGO = "Compromisso: nenhum\n"  # PR de correção sem a linha da origem: a T6 reprova
CORRIGIDO = "Compromisso: nenhum\nOrigem do defeito: externo\n"
EXPRESSAO = re.compile(r"\$\{\{\s*([\w.]+)\s*\}\}")


def _payload(base_sha: str, titulo: str = TITULO) -> dict:
    return {"pull_request": {"number": NUMERO, "title": titulo, "body": ANTIGO, "base": {"sha": base_sha},
                             "created_at": "2026-12-06T10:00:00Z", "user": {"login": "pablo"}}}


def _resolve(texto: str, evento: dict) -> str:
    def valor(m: re.Match[str]) -> str:
        caminho = m.group(1)
        if caminho == "github.token":
            return "token-falso"
        no = evento
        for chave in caminho.removeprefix("github.event.").split("."):
            no = no[chave]
        return str(no)
    return EXPRESSAO.sub(valor, texto)


def _ambiente_do_passo(nome: str, evento: dict, monkeypatch) -> None:
    """O ambiente que o runner dá ao passo `nome` do Quality num rerun do evento `pull_request`."""
    passos = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["quality"]["steps"]
    (passo,) = [p for p in passos if (p.get("name") or "").startswith(nome)]
    for herdado in ("PR_BODY", "PR_TITLE", "PR_NUMBER", "PR_BASE_SHA", "GITHUB_REF"):
        monkeypatch.delenv(herdado, raising=False)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("GITHUB_REPOSITORY", "dono/repo")
    for chave, texto in (passo.get("env") or {}).items():
        monkeypatch.setenv(chave, _resolve(str(texto), evento))


@pytest.fixture
def gh_falso(tmp_path, monkeypatch):
    """Um `gh` no PATH que responde `pr view` com o corpo corrigido; `falha()` o faz sair 1."""
    pasta = tmp_path / "bin"
    pasta.mkdir()
    log, resposta = tmp_path / "gh.log", tmp_path / "gh.json"
    resposta.write_text(json.dumps({"body": CORRIGIDO, "title": TITULO}), encoding="utf-8")
    gh = pasta / "gh"
    gh.write_text(f'#!/bin/sh\necho "$@" >> "{log}"\n[ "$1 $2" = "pr view" ] || exit 3\n'
                  f'[ -f "{tmp_path}/falha" ] && {{ echo "HTTP 502" >&2; exit 1; }}\ncat "{resposta}"\n')
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{pasta}{os.pathsep}{os.environ.get('PATH', '')}")

    class Gh:
        def chamadas(self) -> str:
            return log.read_text(encoding="utf-8") if log.exists() else ""

        def falha(self) -> None:
            (tmp_path / "falha").write_text("1")

        def responde(self, corpo: str, titulo: str) -> None:
            resposta.write_text(json.dumps({"body": corpo, "title": titulo}), encoding="utf-8")
    return Gh()


def _raiz(tmp_path: Path) -> Path:
    raiz = tmp_path / "repo"
    for pasta in ("docs/frentes", "docs/coordination/commitments"):
        (raiz / pasta).mkdir(parents=True)
    return raiz


def _compromissos(raiz: Path) -> int:
    return guard.main(["--root", str(raiz), "--pr-body-env", "--no-fail-overdue", "--pr-created", "2026-12-06"])


def test_compromissos_no_rerun_decide_pelo_corpo_corrigido(tmp_path, monkeypatch, gh_falso):
    raiz = _raiz(tmp_path)
    monkeypatch.delenv("GITHUB_EVENT_NAME", raising=False)
    monkeypatch.setenv("PR_TITLE", TITULO)
    monkeypatch.setenv("PR_BODY", ANTIGO)
    assert _compromissos(raiz) == 1, "o corpo antigo reprova: sem isso o teste não prova nada"

    _ambiente_do_passo("Compromissos:", _payload(""), monkeypatch)
    assert _compromissos(raiz) == 0, "no rerun, a trava leu o corpo do payload, não o corrigido"
    assert f"pr view {NUMERO}" in gh_falso.chamadas()


def test_compromissos_no_rerun_decide_pelo_titulo_vivo(tmp_path, monkeypatch, gh_falso):
    """O PR renomeado para `fix:` vira correção: sem a linha da origem, a T6 reprova pelo título vivo."""
    gh_falso.responde(ANTIGO, "fix(caixa): ajuste")
    _ambiente_do_passo("Compromissos:", _payload("", titulo="docs(caixa): ajuste"), monkeypatch)
    assert _compromissos(_raiz(tmp_path)) == 1, "no rerun, a trava leu o título do payload, não o renomeado"


def test_prova_vermelho_verde_no_rerun_le_o_corpo_corrigido(monkeypatch, gh_falso):
    lidos: list[str] = []
    monkeypatch.setattr(pvv, "provar", lambda root, corpo, base: (lidos.append(corpo), ([], []))[1])
    _ambiente_do_passo("Trilho rápido: o aceite falha", _payload("abc123"), monkeypatch)
    assert pvv.main([]) == 0
    assert lidos == [CORRIGIDO], "no rerun, a prova leu o corpo do payload, não o corrigido"


def test_sem_ler_o_corpo_vivo_as_duas_travas_reprovam(tmp_path, monkeypatch, gh_falso):
    gh_falso.falha()
    monkeypatch.setattr(pvv, "provar", lambda root, corpo, base: ([], []))
    _ambiente_do_passo("Trilho rápido: o aceite falha", _payload("abc123"), monkeypatch)
    assert pvv.main([]) == 2, "sem o corpo vivo a prova não pode sair verde"
    _ambiente_do_passo("Compromissos:", _payload(""), monkeypatch)
    assert _compromissos(_raiz(tmp_path)) == 1
