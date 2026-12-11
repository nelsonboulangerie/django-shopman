"""Aceite do reparo da lacuna da auditoria #4731 na ficha DEV-2026-293.

A auditoria do PR #4729 (árvore bf2668935cce) mediu uma lacuna: a ficha prometia a
migração do `sku_state.py` para `running_low_thresholds`, mas nenhum aceite percorria
o serviço de verdade; os testes de aviso de estoque substituíam `sku_state.resolve`
por um dublê. Se o executor esquecesse o `sku_state.py`, o `AttributeError` seria
engolido pelo `try/except` do aviso e a mensagem nunca sairia.

O #4719 migrou o `sku_state.py`. A ficha histórica DEV-2026-293 fica como está: as
provas dela medem o estado anterior ao #4719. Este aceite falha por `AssertionError`
no main de antes porque a ficha do reparo, DEV-2026-1045, ainda não existe; no PR, ela
declara o teste real `test_stock_alert_path_resolves_the_real_sku_state` e o serviço
que ele trava. O teste real passa no main (a migração já está lá) e fica como trava
contra a volta do campo removido.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1045.md"
ACEITE = "docs/tests/test_lacunas_4731.py"
TESTE = "shopman/storefront/tests/test_stock_alerts.py"
NOME = "test_stock_alert_path_resolves_the_real_sku_state"
SERVICO = RAIZ / "shopman/storefront/services/sku_state.py"


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _arvore() -> ast.Module:
    try:
        return ast.parse(_texto(RAIZ / TESTE))
    except SyntaxError as exc:
        raise AssertionError(f"o teste real não é Python válido: {exc}") from exc


def _funcao(nome: str = NOME) -> ast.FunctionDef:
    arvore = _arvore()
    for node in ast.walk(arvore):
        if isinstance(node, ast.FunctionDef) and node.name == nome:
            return node
    raise AssertionError(f"o teste real {nome} não existe")


def _chamadas(funcao: ast.FunctionDef) -> list[ast.Call]:
    return sorted(
        (node for node in ast.walk(funcao) if isinstance(node, ast.Call)),
        key=lambda node: (node.lineno, node.col_offset),
    )


def _nome(chamada: ast.Call) -> str:
    if isinstance(chamada.func, ast.Name):
        return chamada.func.id
    if isinstance(chamada.func, ast.Attribute):
        return chamada.func.attr
    return ""


def _roda_o_teste_real() -> subprocess.CompletedProcess:
    """Executa o teste real na árvore do aceite; no main de antes o arquivo não existe."""
    assert (RAIZ / TESTE).is_file(), f"falta {TESTE}"
    caminhos = [str(RAIZ)]
    pacotes = RAIZ / "packages"
    if pacotes.is_dir():
        caminhos.extend(sorted(str(pasta) for pasta in pacotes.iterdir() if pasta.is_dir()))
    env = {
        **os.environ,
        "DATABASE_URL": "",
        "DJANGO_SETTINGS_MODULE": "config.settings_test",
        "PYTHONPATH": os.pathsep.join([*caminhos, os.environ.get("PYTHONPATH", "")]),
    }
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", f"{TESTE}::{NOME}"],
        cwd=RAIZ,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )


def _cria_saldo(chamada: ast.Call) -> bool:
    alvo = chamada.func
    return (
        isinstance(alvo, ast.Attribute)
        and alvo.attr == "create"
        and isinstance(alvo.value, ast.Attribute)
        and alvo.value.attr == "objects"
        and isinstance(alvo.value.value, ast.Name)
        and alvo.value.value.id == "Quant"
    )


def test_a_ficha_declara_o_teste_real_do_sku_state():
    cabecalho = _cabecalho(_texto(FICHA))
    assert TESTE in cabecalho["tarefas"][0]["pode_tocar"], (
        "a ficha DEV-2026-1045 não declara o teste real no pode_tocar"
    )
    prosa = _texto(FICHA)
    assert NOME in prosa, "a ficha não nomeia o teste real do sku_state"
    assert "#4731" in prosa, "a ficha não cita a lacuna que o teste fecha"
    assert "sem dubl" in prosa, "a ficha não diz que o teste não usa dublê"


def test_o_servico_le_a_regua_do_sku_e_nao_o_campo_removido():
    texto = _texto(SERVICO)
    assert "catalog_context.running_low_thresholds" in texto, "o sku_state não lê a régua do SKU"
    assert "stock.low_stock_threshold" not in texto, "o sku_state ainda lê o campo removido"


def test_o_teste_real_percorre_o_aviso_sem_substituir_o_sku_state():
    proc = _roda_o_teste_real()
    assert proc.returncode == 0, (
        "o teste real falhou:\n"
        f"{proc.stdout[-1500:]}\n{proc.stderr[-1500:]}"
    )
    chamadas = _chamadas(_funcao())
    nomes = [_nome(chamada) for chamada in chamadas]
    assert "notify_back_in_stock" in nomes, "o teste real não percorre o aviso de estoque"
    assert "_deliver_queued" in nomes, "o teste real não entrega a mensagem"
    assert "assert_called_once" in nomes, "o teste real não prova a entrega"
    assert any(_cria_saldo(chamada) for chamada in chamadas), (
        "o teste real não cria saldo de verdade"
    )
    assert nomes.index("notify_back_in_stock") < nomes.index("_deliver_queued"), (
        "o teste real entrega antes de avaliar o aviso"
    )
    corpo = ast.get_source_segment(_texto(RAIZ / TESTE), _funcao()) or ""
    assert 'patch("shopman.storefront.services.sku_state.resolve"' not in corpo, (
        "o teste real ainda substitui o sku_state.resolve por dublê"
    )


def test_a_frente_e_o_aceite_estao_registrados():
    cabecalho = _cabecalho(_texto(FICHA))
    assert cabecalho["id"] == "DEV-2026-1045"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["aceite"] == [ACEITE]
    tarefa = cabecalho["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    for caminho in (ACEITE, TESTE):
        assert caminho in tarefa["pode_tocar"], f"{caminho} fora do pode_tocar"
    compromisso = json.loads(
        _texto(RAIZ / "docs/coordination/commitments/DEV-2026-1045.json")
    )
    assert compromisso["estado"] == "FEITO"
    assert "#4731" in compromisso["prova"]
