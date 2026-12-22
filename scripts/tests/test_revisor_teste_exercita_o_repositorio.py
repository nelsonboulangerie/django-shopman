"""Aceite da DEV-2026-1189 (#4426): o `teste` do achado que falha igual sem o que cita não sai `reproduz`.

`revisor.medir_testes` roda o teste e, quando ele falha, roda de novo sem o que ele cita (caminho citado fora do
lugar, módulo citado vazio). Falhou igual: o teste falha sozinho e é rebaixado. Falhou diferente: o defeito é do
repositório e segue `reproduz`. Aqui a cópia é uma pasta pequena e o sandbox é um script que só repassa o comando
(o `sandbox-exec` real não existe na CI); o que se afirma é só `medido` e `rebaixado` de cada achado.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "scripts"))

import revisor  # noqa: E402

FALHA_SOZINHO = "o teste falha igual sem o que cita do repositório"  # o `rebaixado` que a máquina grava
ALVO = "LIMITE = 80\n\n\ndef dobro(n):\n    return n * 2\n"
SOZINHO = [  # citam o repositório e falham sem exercitá-lo: os três casos da #4426 e os vizinhos de cada um
    "import scripts\n\n\ndef test_x():\n    assert False\n",
    "import scripts.alvo\n\n\ndef test_x():\n    assert False\n",
    "from scripts import alvo\n\n\ndef test_x():\n    assert False\n",
    "def test_x():\n    import alvo\n    assert False\n",
    'from pathlib import Path\n\n\ndef test_x():\n    Path("scripts/alvo.py")\n    assert False\n',
    'from pathlib import Path\n\n\ndef test_x():\n    assert Path("scripts/alvo.py").name == "outro.py"\n',
    'import scripts.alvo\nfrom pathlib import Path\n\n\ndef test_x():\n    Path("scripts/alvo.py")\n    assert False\n',
    "echo scripts/alvo.py; exit 1",
    "ls scripts/ > /dev/null 2>&1; exit 1",
]
PELO_REPOSITORIO = [  # falham pelo que o repositório tem: sem o que citam, falham de outro jeito (ou passam)
    "from scripts import alvo\n\n\ndef test_x():\n    assert alvo.LIMITE == 81\n",
    "import scripts.alvo\n\n\ndef test_x():\n    assert scripts.alvo.dobro(2) == 5\n",
    "def test_x():\n    from alvo import dobro\n    assert dobro(2) == 5\n",
    'from pathlib import Path\n\n\ndef test_x():\n    assert "LIMITE = 81" in Path("scripts/alvo.py").read_text()\n',
    'from pathlib import Path\n\n\ndef test_x():\n    assert Path("scripts/alvo.py").read_text() == ""\n',
    'import subprocess\n\n\ndef test_x():\n    assert subprocess.run(["grep", "-q", "LIMITE = 81", "scripts/alvo.py"]).returncode == 0\n',
    "grep -q 'LIMITE = 81' scripts/alvo.py",
    "! grep -q 'LIMITE = 80' scripts/alvo.py",
    "cat scripts/alvo.py | grep -q 'LIMITE = 81'",
    "test ! -f scripts/alvo.py",
    # o import no meio da linha: o que o teste exercita é o módulo, o caminho citado é só enfeite (medido no #4975)
    "python3 -c 'from scripts import alvo; nome = \"docs/guia.md\"; assert alvo.LIMITE == 81, nome'",
]


@pytest.fixture
def copia(tmp_path, monkeypatch):
    copia = tmp_path / "copia"
    (copia / "scripts").mkdir(parents=True)
    (copia / "scripts" / "alvo.py").write_text(ALVO, encoding="utf-8")
    (copia / "docs").mkdir()
    (copia / "docs" / "guia.md").write_text("guia\n", encoding="utf-8")
    repassa = tmp_path / "repassa"  # no lugar do `sandbox-exec -f perfil comando...`: roda só o comando
    repassa.write_text('#!/bin/sh\nshift 2\nexec "$@"\n', encoding="utf-8")
    repassa.chmod(0o755)
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(tmp_path), "TMPDIR": str(tmp_path),
           "PYTHONPATH": str(copia / "scripts"), "PYTHONDONTWRITEBYTECODE": "1"}
    monkeypatch.setattr(revisor, "SANDBOX", str(repassa))
    monkeypatch.setattr(revisor, "ambiente_da_medicao", lambda _copia: (Path(sys.executable), tmp_path / "perfil.sb", env))
    return copia


def _medir(copia: Path, teste: str) -> dict:
    achado = {"gravidade": "importante", "classe": "defeito", "arquivo": "scripts/alvo.py", "linha": 1,
              "cenario": "x", "teste": teste}
    return revisor.medir_testes(copia, [achado])[0]


@pytest.mark.parametrize("teste", SOZINHO)
def test_teste_que_falha_igual_sem_o_que_cita_nao_sai_reproduz(copia, teste):
    visto = _medir(copia, teste)
    assert (visto["medido"], visto.get("rebaixado")) == ("nao_medido", FALHA_SOZINHO)


@pytest.mark.parametrize("teste", PELO_REPOSITORIO)
def test_teste_que_falha_pelo_repositorio_segue_reproduz(copia, teste):
    visto = _medir(copia, teste)
    assert (visto["medido"], visto.get("rebaixado")) == ("reproduz", None)


@pytest.mark.parametrize("teste", SOZINHO + PELO_REPOSITORIO)
def test_o_controle_devolve_a_copia_como_estava(copia, teste):
    antes = {p.relative_to(copia).as_posix() for p in copia.rglob("*") if ".revisor" not in p.parts and "__pycache__" not in p.parts}
    _medir(copia, teste)
    depois = {p.relative_to(copia).as_posix() for p in copia.rglob("*") if ".revisor" not in p.parts and "__pycache__" not in p.parts}
    assert (antes, (copia / "scripts" / "alvo.py").read_text(encoding="utf-8")) == (depois, ALVO)


def test_o_rebaixado_por_falhar_sozinho_nao_segura_a_publicacao():
    achado = {"arquivo": "scripts/alvo.py", "linha": 1, "gravidade": "importante", "certeza": "CONFIRMADO", "cenario": "x",
              "classe": "defeito", "teste": "exit 1", "medido": "nao_medido", "rebaixado": FALHA_SOZINHO}
    dado = {"pr": 7, "arvore": "a" * 40, "revisor": "codex", "veredito": "REPROVA", "aceite_rodado": {"comando": "-", "resultado": "-"}}
    assert getattr(revisor, "FALHA_SOZINHO", None) == FALHA_SOZINHO
    assert revisor.com_medicao({**dado, "achados": [achado]}, None)["veredito"] == "APROVA"  # publica, sem reprovar


def test_pytest_que_sai_1_sem_linha_de_erro_nao_rodou_e_segue_reproduz(copia, monkeypatch):
    """O pytest que cai antes de rodar o teste (plugin que não sobe) sai 1 sem linha `E `: duas rodadas iguais não provam nada."""
    monkeypatch.setattr(revisor, "run", lambda cmd, **kw: revisor.subprocess.CompletedProcess(cmd, 1, "", "Traceback: o plugin não subiu"))
    visto = _medir(copia, PELO_REPOSITORIO[4])
    assert (visto["medido"], visto.get("rebaixado")) == ("reproduz", None)


def test_checkout_de_verdade_nao_entra_no_controle(copia, monkeypatch):
    """Com `.git` a pasta é um checkout, não a cópia descartável: nada sai do lugar e o achado segue como medido."""
    (copia / ".git").mkdir()
    monkeypatch.setattr(revisor.shutil, "move", lambda *a, **k: pytest.fail("mexeu num checkout"))
    visto = _medir(copia, SOZINHO[7])
    assert (visto["medido"], visto.get("rebaixado")) == ("reproduz", None)
