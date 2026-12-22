"""Invariante: teste que diz "a falha não é silenciosa" prova o aviso pelo banco.

``create_operator_alert`` e os ``record_*_failure`` de ``observability`` são quem decide que uma
falha vira aviso para alguém. Um teste que os troca por um ``Mock`` e confere a chamada passa
verde com o aviso que nunca nasce: o debounce que cala, a mensagem vazia que devolve ``None``,
o rollback que apaga a linha. A prova é o ``OperatorAlert`` no banco. Para simular o banco que
falha, quebre a camada de baixo (``shopman.shop.adapters.alert.create``), e o código de verdade
decide o que fazer com a falha.

Varre os testes de ``shopman/``, ``config/`` e ``packages/``. ``DIVIDA`` é a lista do que ainda não cabe:
só encolhe (quem conserta baixa o número; número acima do medido reprova também).
"""

from __future__ import annotations

import ast
from pathlib import Path

_REPO = Path(__file__).resolve().parents[3]
_OBSERVABILITY = _REPO / "shopman/shop/services/observability.py"
#: A escrita do aviso na camada de baixo (``shopman.shop.adapters.alert``): abre, revisa ou fecha.
_ESCREVE_O_AVISO = frozenset({"create", "revise", "resolve", "resolve_matching", "resolve_pk"})


def _decidem_o_aviso() -> frozenset[str]:
    """As funções públicas de ``observability`` que abrem ou fecham aviso, direta ou indiretamente.

    Derivadas do código, não de uma lista à mão: função nova que abre ou fecha aviso entra sozinha.
    """
    funcoes = {
        n.name: n for n in ast.parse(_OBSERVABILITY.read_text(encoding="utf-8")).body if isinstance(n, ast.FunctionDef)
    }

    def chama(funcao: ast.FunctionDef) -> set[str]:
        alvos = set()
        for node in ast.walk(funcao):
            func = getattr(node, "func", None)
            if isinstance(func, ast.Name) and func.id in funcoes:
                alvos.add(func.id)
            elif isinstance(func, ast.Attribute) and getattr(func.value, "id", "") == "alert_adapter":
                alvos.add("<escreve>" if func.attr in _ESCREVE_O_AVISO else "")
        return alvos

    grafo = {nome: chama(funcao) for nome, funcao in funcoes.items()}
    escrevem = {"<escreve>"}
    while novas := {nome for nome, alvos in grafo.items() if nome not in escrevem and alvos & escrevem}:
        escrevem |= novas
    return frozenset(nome for nome in escrevem if nome[0] not in "_<")


#: Funções que decidem "esta falha vira aviso" ou "o aviso se fecha". Trocá-las num teste tira a prova.
DECIDEM_O_AVISO = _decidem_o_aviso()

#: Dívida declarada, por arquivo: quantos patches ainda restam. Só encolhe.
DIVIDA: dict[str, int] = {}

_RAIZES = ("shopman", "config", "packages")
_TROCAM = frozenset({"patch", "object", "setattr"})
_ALVOS_NOMEADOS = frozenset({"target", "attribute", "name"})


def _e_teste(path: Path) -> bool:
    return "tests" in path.parts or path.name.startswith("test_") or path.name == "conftest.py"


def _nome_trocado(node: ast.Call) -> str:
    func = node.func
    nome = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
    if nome not in _TROCAM:
        return ""
    # Posicional ou nomeado: patch(target=...), patch.object(x, attribute=...), setattr(x, name=...).
    alvos = [*node.args[:2], *(k.value for k in node.keywords if k.arg in _ALVOS_NOMEADOS)]
    for arg in alvos:
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            alvo = arg.value.rsplit(".", 1)[-1]
            if alvo in DECIDEM_O_AVISO:
                return alvo
    return ""


def patches_do_aviso(source: str) -> list[tuple[int, str]]:
    """(linha, função) de cada troca de uma função que decide o aviso."""
    sitios = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            nome = _nome_trocado(node)
            if nome:
                sitios.append((node.lineno, nome))
    return sorted(sitios)


def _medir() -> dict[str, list[tuple[int, str]]]:
    achados: dict[str, list[tuple[int, str]]] = {}
    for raiz in _RAIZES:
        for path in sorted((_REPO / raiz).rglob("*.py")):
            if not _e_teste(path) or path == Path(__file__).resolve():
                continue
            sitios = patches_do_aviso(path.read_text(encoding="utf-8"))
            if sitios:
                achados[path.relative_to(_REPO).as_posix()] = sitios
    return achados


def test_o_detector_ve_as_formas_de_trocar_a_funcao_do_aviso():
    fonte = (
        'patch("shopman.shop.services.observability.create_operator_alert")\n'
        'mock.patch.object(observability, "record_integration_failure")\n'
        'monkeypatch.setattr(observability, "create_operator_alert", falso)\n'
        'monkeypatch.setattr("shopman.shop.handlers.x.record_webhook_failure", falso)\n'
        'patch("shopman.shop.adapters.alert.create", side_effect=RuntimeError("banco"))\n'
        'patch.object(observability, "record_integration_success")\n'
        'patch(target="shopman.shop.services.observability.create_operator_alert")\n'
        'patch.object(target=observability, attribute="record_integration_failure")\n'
        'monkeypatch.setattr(target=observability, name="record_webhook_failure", value=falso)\n'
    )
    assert [nome for _, nome in patches_do_aviso(fonte)] == [
        "create_operator_alert",
        "record_integration_failure",
        "create_operator_alert",
        "record_webhook_failure",
        "create_operator_alert",
        "record_integration_failure",
        "record_webhook_failure",
    ]


def test_nenhum_teste_troca_quem_decide_o_aviso_fora_da_divida():
    achados = _medir()
    novos = {
        arquivo: sitios
        for arquivo, sitios in achados.items()
        if len(sitios) > DIVIDA.get(arquivo, 0)
    }
    assert not novos, (
        "Teste que troca quem decide o aviso passa verde com o aviso que nunca nasce. "
        "Prove pelo banco (OperatorAlert criado ou ausente); para simular a falha do banco, "
        "quebre shopman.shop.adapters.alert.create. Sítios: "
        + "; ".join(f"{arquivo}:{','.join(str(linha) for linha, _ in s)}" for arquivo, s in novos.items())
    )


def test_a_divida_so_encolhe():
    achados = _medir()
    sobra = {
        arquivo: (teto, len(achados.get(arquivo, ())))
        for arquivo, teto in DIVIDA.items()
        if len(achados.get(arquivo, ())) < teto
    }
    assert not sobra, f"Dívida paga: baixe DIVIDA para o medido (arquivo: (teto, medido)): {sobra}"
