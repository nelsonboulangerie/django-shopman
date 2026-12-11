"""Aceite do reparo das lacunas da auditoria #4695 na ficha DEV-2026-284.

A auditoria do PR #4686 (árvore 990ec9060be2) mediu duas lacunas na ficha:

1. o contrato de `test_entrada_torta_reprova_por_assercao` não prometia a entrada pip da raiz
   válida seguida de uma que não é mapa, embora o aceite já cobrisse esse caso combinado;
2. as provas eram greps e pins e nenhuma exercia a cadeia instalada que sustenta o motivo da
   trava: o extra `s3` do `django-storages` puxa o `boto3`, o `boto3` puxa o `botocore`, e o
   `botocore` exige `python-dateutil<3`.

Este aceite falha por AssertionError no main de antes, onde o caso combinado não está no
contrato e a prova da cadeia não existe, e passa no PR, onde a ficha DEV-2026-284 promete o
caso e a prova 3 lê a cadeia pelo importlib.metadata.
"""

from __future__ import annotations

import ast
import importlib.metadata
import json
import re
import subprocess
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-284.md"
ACEITE_DO_DATEUTIL = RAIZ / "scripts/tests/test_travas_do_dependabot.py"
FICHA_DA_FRENTE = RAIZ / "docs/frentes/DEV-2026-1041.md"
ACEITE = "docs/tests/test_lacuna_4695.py"
CASO_COMBINADO = '{"updates": [{"package-ecosystem": "pip", "directory": "/"}, None]}'
MODULOS_DO_MOTIVO = {"importlib.metadata", "packaging.requirements"}
FERRAMENTAS_DE_REDE = (
    "pip install",
    "pip download",
    "curl ",
    "wget ",
    "git clone",
    "npm install",
    "urllib",
    "http.client",
    "socket",
    "requests",
    "httpx",
    "aiohttp",
    "ftplib",
    "smtplib",
    "websockets",
    "ssh ",
    "scp ",
    "/dev/tcp",
)


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"{caminho.relative_to(RAIZ)} não existe"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(caminho: Path) -> dict:
    linhas = _texto(caminho).splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _prova_da_cadeia() -> dict | None:
    """A prova da ficha DEV-2026-284 que exercita a cadeia instalada, se ela existe."""
    for prova in _cabecalho(FICHA)["provas"]:
        comando = prova.get("comando", "")
        if "importlib.metadata" in comando and "django-storages" in comando and "botocore" in comando:
            return prova
    return None


def _tortos() -> ast.Tuple | None:
    """A tupla TORTOS do aceite do dateutil, lida por AST (o texto não prova que o caso é exercitado)."""
    arvore = ast.parse(_texto(ACEITE_DO_DATEUTIL))
    for no in arvore.body:
        if isinstance(no, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "TORTOS" for t in no.targets):
            return no.value if isinstance(no.value, ast.Tuple) else None
    return None


def _imports(comando: str) -> set[str]:
    """Os módulos importados no comando, inclusive dentro de um `python -c`."""
    achados = re.findall(r"(?:from\s+([\w.]+)\s+import\s+|(?<!from )\bimport\s+([\w.]+))", comando)
    return {a or b for a, b in achados}


def test_lacuna_1_o_contrato_promete_a_entrada_pip_seguida_de_nao_mapa():
    texto = _texto(FICHA)
    assert CASO_COMBINADO in texto, "a ficha não promete o caso combinado da #4695"
    contrato = texto.split("## Contrato", 1)[1].split("## Constituição", 1)[0]
    assert CASO_COMBINADO in contrato, "o caso combinado está fora do contrato da ficha"
    tortos = _tortos()
    assert tortos is not None, "o aceite do dateutil não declara TORTOS como tupla"
    combinados = []
    for elemento in tortos.elts:
        if not isinstance(elemento, ast.Dict):
            continue
        chaves = [k.value for k in elemento.keys if isinstance(k, ast.Constant)]
        if "updates" not in chaves:
            continue
        valor = elemento.values[chaves.index("updates")]
        if (
            isinstance(valor, ast.List)
            and len(valor.elts) == 2
            and isinstance(valor.elts[0], ast.Name)
            and valor.elts[0].id == "PIP"
            and isinstance(valor.elts[1], ast.Constant)
            and valor.elts[1].value is None
        ):
            combinados.append(elemento)
    assert combinados, "o caso combinado não está em TORTOS: a ficha promete o que o aceite não exercita"


def test_lacuna_2_a_prova_exercita_a_cadeia_instalada():
    prova = _prova_da_cadeia()
    assert prova is not None, "a ficha não tem prova da cadeia instalada"
    comando = prova["comando"]
    for nome in ("django-storages", "boto3", "botocore", "python-dateutil"):
        assert nome in comando, f"a prova da cadeia não lê {nome}"
    importados = _imports(comando)
    assert importados, "a prova da cadeia não importa nada"
    assert importados <= MODULOS_DO_MOTIVO, (
        f"a prova da cadeia importa módulo fora da lista: {sorted(importados - MODULOS_DO_MOTIVO)}"
    )
    for ferramenta in FERRAMENTAS_DE_REDE:
        assert ferramenta not in comando, f"a prova da cadeia usa rede: {ferramenta}"
    proc = subprocess.run(["bash", "-c", comando], cwd=RAIZ, capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, (proc.stdout + proc.stderr)[-2000:]


def _codigo_do_python(comando: str) -> str:
    """O código do `python -c` da prova, sem o prefixo de shell."""
    achado = re.search(r'"\$PY" -c "(.*)"$', comando)
    assert achado is not None, comando
    return achado.group(1)


def _requisitos(metadado: dict[str, list[str]]):
    return metadado.get


def test_lacuna_3_a_prova_recusa_botocore_apenas_por_extra(monkeypatch):
    """#4946: se o boto3 só exigir botocore com um extra, a prova da cadeia tem de reprovar."""
    prova = _prova_da_cadeia()
    assert prova is not None, "a ficha não tem prova da cadeia instalada"
    monkeypatch.setattr(
        importlib.metadata,
        "requires",
        _requisitos(
            {
                "django-storages": ["boto3; extra == 's3'"],
                "boto3": ["botocore; extra == 'crt'"],
                "botocore": ["python-dateutil<3.0.0"],
            }
        ),
    )
    with pytest.raises(AssertionError):
        exec(_codigo_do_python(prova["comando"]), {})


def test_lacuna_3_a_prova_recusa_boto3_sem_o_extra_s3(monkeypatch):
    """#4946: marcador de ambiente não prova que o extra s3 é o que puxa o boto3."""
    prova = _prova_da_cadeia()
    assert prova is not None, "a ficha não tem prova da cadeia instalada"
    monkeypatch.setattr(
        importlib.metadata,
        "requires",
        _requisitos(
            {
                "django-storages": ["boto3; python_version >= '3'"],
                "boto3": ["botocore"],
                "botocore": ["python-dateutil<3.0.0"],
            }
        ),
    )
    with pytest.raises(AssertionError):
        exec(_codigo_do_python(prova["comando"]), {})


def test_lacuna_3_a_prova_aceita_a_cadeia_incondicional(monkeypatch):
    """A prova não pode reprovar a instalação normal, que é a que sustenta a trava."""
    prova = _prova_da_cadeia()
    assert prova is not None, "a ficha não tem prova da cadeia instalada"
    monkeypatch.setattr(
        importlib.metadata,
        "requires",
        _requisitos(
            {
                "django-storages": ["boto3; extra == 's3'"],
                "boto3": ["botocore>=1.44.12,<1.45.0"],
                "botocore": ["python-dateutil<3.0.0"],
            }
        ),
    )
    exec(_codigo_do_python(prova["comando"]), {})


def test_as_duas_lacunas_da_issue_4695_nao_se_repetem():
    comandos = (
        "grep -qF '{\"updates\": [{\"package-ecosystem\": \"pip\", \"directory\": \"/\"}, None]}' docs/frentes/DEV-2026-284.md",
        "sed -n '10,17p' docs/frentes/DEV-2026-284.md | grep -Eq 'importlib\\.metadata|metadata\\.requires|Requires-Dist'",
    )
    for comando in comandos:
        proc = subprocess.run(["bash", "-c", comando], cwd=RAIZ, capture_output=True, text=True)
        assert proc.returncode == 0, f"lacuna da #4695 segue viva: {comando}"


def test_a_frente_registra_as_lacunas_resolvidas():
    cabecalho = _cabecalho(FICHA_DA_FRENTE)
    assert cabecalho["id"] == "DEV-2026-1041"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["aceite"] == [ACEITE]
    assert len(cabecalho["tarefas"]) == 1
    tarefa = cabecalho["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    assert ACEITE in tarefa["pode_tocar"]
