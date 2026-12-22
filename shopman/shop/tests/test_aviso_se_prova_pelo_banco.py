"""Invariante: teste que diz "a falha não é silenciosa" prova o aviso pelo banco.

``create_operator_alert`` e os ``record_*_failure`` de ``observability`` são quem decide que uma
falha vira aviso para alguém. Um teste que os troca por um ``Mock`` e confere a chamada passa
verde com o aviso que nunca nasce: o debounce que cala, a mensagem vazia que devolve ``None``,
o rollback que apaga a linha. A prova é o ``OperatorAlert`` no banco. Para simular o banco que
falha, quebre a camada de baixo (``shopman.shop.adapters.alert.create``), e o código de verdade
decide o que fazer com a falha.

A lista sai do código de ``observability``: toda função pública que abre ou fecha aviso. Fica de fora
a porta de entrada, cujo corpo inteiro é um ``try`` com ``except Exception`` e nunca levanta: o
try/except de quem a chama (``WebhookRejectionWatchMiddleware``) só se prova com ela levantando, e
quebrar a camada de baixo não chega lá (medido na DEV-2026-1519, log ``mut_troca2_camada_baixo.log``).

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


def _porta_de_entrada(funcao: ast.FunctionDef) -> bool:
    """O corpo inteiro (fora a docstring) é um ``try`` só, com ``except Exception``: nunca levanta."""
    corpo = funcao.body[1:] if ast.get_docstring(funcao) is not None else funcao.body
    if len(corpo) != 1 or not isinstance(corpo[0], ast.Try):
        return False
    tentativa = corpo[0]
    # Levantar em qualquer profundidade do handler (``raise``, ``raise X from e``) ou do ``finally``
    # devolve a função ao grupo das que levantam: fica na lista.
    partes = (*tentativa.handlers, *tentativa.finalbody)
    levanta = any(isinstance(n, ast.Raise) for parte in partes for n in ast.walk(parte))
    return not levanta and any(getattr(h.type, "id", "") == "Exception" for h in tentativa.handlers)


def _decidem_o_aviso(fonte: str) -> frozenset[str]:
    """As funções públicas da ``fonte`` que abrem ou fecham aviso, direta ou indiretamente.

    Derivadas do código, não de uma lista à mão: função nova que abre ou fecha aviso entra sozinha.
    """
    funcoes = {n.name: n for n in ast.parse(fonte).body if isinstance(n, ast.FunctionDef)}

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
    return frozenset(n for n in escrevem if n[0] not in "_<" and not _porta_de_entrada(funcoes[n]))


#: Funções que decidem "esta falha vira aviso" ou "o aviso se fecha". Trocá-las num teste tira a prova.
DECIDEM_O_AVISO = _decidem_o_aviso(_OBSERVABILITY.read_text(encoding="utf-8"))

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
        'patch.object(observability, "record_webhook_success")\n'
        'patch.object(observability, "ensure_operator_alert")\n'
        'patch.object(observability, "record_payment_reconciliation_failure")\n'
        'patch.object(observability, "observe_provider_response")\n'
        'patch.object(observability, "observe_webhook_response")\n'
        'patch(target="shopman.shop.services.observability.create_operator_alert")\n'
        'patch.object(target=observability, attribute="record_integration_failure")\n'
        'monkeypatch.setattr(target=observability, name="record_webhook_failure", value=falso)\n'
    )
    assert [nome for _, nome in patches_do_aviso(fonte)] == [
        "create_operator_alert",
        "record_integration_failure",
        "create_operator_alert",
        "record_webhook_failure",
        "record_integration_success",
        "record_webhook_success",
        "ensure_operator_alert",
        "record_payment_reconciliation_failure",
        "observe_provider_response",
        "create_operator_alert",
        "record_integration_failure",
        "record_webhook_failure",
    ]


def test_a_porta_de_entrada_que_nunca_levanta_sai_e_o_resto_fica():
    fonte = (
        "def abre():\n    alert_adapter.create()\n"
        "def porta():\n    'Doc.'\n    try:\n        abre()\n    except Exception:\n        pass\n"
        "def parcial():\n    try:\n        abre()\n    except ValueError:\n        pass\n"
        "def fora():\n    x = 1\n    try:\n        abre()\n    except Exception:\n        pass\n"
        "def _privada():\n    abre()\n"
        "def le():\n    alert_adapter.open_pk()\n"
        "def relanca_nu():\n    try:\n        abre()\n    except Exception:\n        log()\n        raise\n"
        "def relanca_de():\n    try:\n        abre()\n    except Exception as e:\n        raise RuntimeError('x') from e\n"
        "def relanca_fundo():\n    try:\n        abre()\n    except Exception:\n        if ok:\n            raise\n"
        "def final_levanta():\n    try:\n        abre()\n    except Exception:\n        pass\n    finally:\n        raise\n"
    )
    assert _decidem_o_aviso(fonte) == {
        "abre", "parcial", "fora", "relanca_nu", "relanca_de", "relanca_fundo", "final_levanta",
    }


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
