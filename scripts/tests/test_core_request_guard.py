"""Pergunta ao dono que cita o Core só chega com laudo completo; afirmação sobre o Core passa (DEV-2026-1640)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

GUARD = Path(__file__).resolve().parents[1] / "core_request_guard.py"
REAL = "Autoriza corrigir no Core (Craftsman) a publicação de receita que apaga a perda de limpeza?"
LAUDO = """## O que o Core já oferece
packages/craftsman/book.py:2 publica a versão.
## De quem é o dado
Craftsman.
## Todos os chamadores
```
$ git grep -n publish
packages/craftsman/book.py:2:def publish
```
## Porta única na implementação
recipe_book.publish passa por tudo, mas não vê a perda.
Resolve: não
## Por que é geral
Toda casa que limpa insumo tem perda.
## O melhor argumento contra
Dá para gravar depois; mas a versão já saiu errada.
## Conclusão
Pedir: a perda se apaga dentro do Core.
"""


@pytest.fixture
def root(tmp_path):
    (tmp_path / "packages/craftsman").mkdir(parents=True)
    (tmp_path / "packages/craftsman/book.py").write_text("# livro\ndef publish(): ...\n")
    (tmp_path / "docs/coordination/laudos-core").mkdir(parents=True)
    return tmp_path


def _run(root, payload):
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(root), "HOME": str(root), "TMPDIR": str(root)}
    given = payload if isinstance(payload, str) else json.dumps(payload)
    done = subprocess.run([sys.executable, str(GUARD)], input=given, env=env, capture_output=True, text=True, timeout=10)
    return done.returncode, done.stdout, done.stderr


def _stop(root, text):
    return _run(root, {"hook_event_name": "Stop", "session_id": "s1", "last_assistant_message": text})


def _ask(root, question, *options):
    given = {"questions": [{"question": question, "options": [{"label": label} for label in options]}]}
    return _run(root, {"hook_event_name": "PreToolUse", "tool_name": "AskUserQuestion", "tool_input": given})


# Quem cita o Core na pergunta traz laudo, peça mudança ou não: o guarda não adivinha intenção.
@pytest.mark.parametrize("text", [
    REAL,
    "Achei a causa. Preciso mudar o Craftsman para guardar a perda. Autoriza?",
    "Peço sua autorização para incluir um campo em packages/stockman.",
    "**Posso mexer no Core para a ficha que não guarda a perda?**",
    "Posso alterar `packages/craftsman/book.py`?",
    # revisor, rodada 1
    "Pode me explicar por que o Core falhou?",
    "Posso abrir o Core para ler?",
    "Não tem como resolver a perda sem mexer no Core, autoriza?",
    "Não é necessário mudar o Core, só autorizar alterar packages/stockman?",
    "Corrijo no Core, ok?",
    "Devo mudar o Core para guardar a perda?",
    "Quer que eu mude o Core para guardar a perda?",
    "Vou corrigir o Core.\n\nVocê me autoriza a seguir com isso?",
    # revisor, rodada 2
    "Posso trocar a assinatura em packages/craftsman/book.py?",
    "Vou implementar isso no Core, autoriza?",
    "Posso colocar um campo no Core?",
    "Devo escrever no Core para guardar a perda?",
    "Vou gravar a perda no Core, autoriza?",
    "Posso tirar o campo do Core?",
    "Vou renomear o book.py no Core, autoriza?",
    "Mando um patch no Core, ok?",
    "Posso tocar em packages/stockman?",
    "O Core já resolve isso. Posso seguir sem mudar o Core?",
    f'O guarda barra a frase "{REAL}" quando falta o laudo.',
])
def test_a_pergunta_que_cita_o_core_sem_laudo_volta_com_o_que_falta(root, text):
    for code, _out, err in (_stop(root, text), _ask(root, text)):
        assert code == 2 and "não cita um laudo" in err and "MODELO.md" in err and "sem citar o Core" in err


def test_na_janela_basta_uma_opcao_citar_o_core(root):
    for options in (("Corrigir no Core", "Gravar na ficha"), ("Sim", "Não, sem mudar o Core")):
        code, _out, err = _ask(root, "O Pain aux Raisins leva brioche?", *options)
        assert code == 2 and "laudo" in err
    given = {"hook_event_name": "PreToolUse", "tool_name": "mcp__app__wrap_up", "tool_input": {"ask": REAL, "recap": "x"}}
    code, _out, err = _run(root, given)
    assert code == 2 and "laudo" in err


@pytest.mark.parametrize("text", [
    "Retiro o pedido. A mudança no Core não é necessária",
    "O Core é sagrado: mudança em packages/ só com autorização explícita do dono.",
    "Corrigi a ficha; nada no Core mudou.\n\nO teste passou.\n\nPosso seguir com o pão?",
    "O CPX leva 450 g de massa e 150 g de recheio. Pode confirmar?",
    "O score do Core Web Vitals caiu. Refs #12. Posso medir de novo?",
])
def test_afirmacao_sobre_o_core_e_pergunta_sem_ele_passam(root, text):
    assert _stop(root, text) == (0, "", "")


def test_a_pergunta_sobre_receita_passa(root):
    assert _ask(root, "O Pain aux Raisins leva brioche?", "Sim", "Não") == (0, "", "")


@pytest.mark.parametrize(("old", "new", "why"), [
    ("", "", ""),
    ("book.py:2 publica", "book.py:99 publica", "book.py:99 não existe"),
    ("recipe_book.publish passa", "packages/craftsman/sumiu.py:77 passa", "sumiu.py:77 não existe"),
    ("packages/craftsman/book.py:2 publica", "o livro publica", "arquivo:linha de packages/"),
    ("$ git grep -n publish\n", "", "comando"),
    ("## De quem é o dado\nCraftsman.\n", "## De quem é o dado\n<!-- a preencher -->\n", "falta a seção 'De quem é o dado'"),
    ("Resolve: não", "Resolve: sim", "não é para pedir"),
    ("Pedir: a perda", "Não pedir: a perda", "não é para pedir"),
])
def test_o_laudo_completo_passa_e_o_incompleto_diz_o_que_falta(root, old, new, why):
    (root / "docs/coordination/laudos-core/perda.md").write_text(LAUDO.replace(old, new) if old else LAUDO)
    code, _out, err = _stop(root, f'Laudo em "docs/coordination/laudos-core/perda.md".\n{REAL}')
    assert (code, why in err) == ((2, True) if why else (0, True)), err


def test_o_guarda_esta_ligado_antes_da_pergunta_e_no_fim_da_resposta():
    hooks = json.loads((GUARD.parents[1] / ".claude/settings.json").read_text())["hooks"]
    on = {event: [entry.get("matcher") for entry in hooks.get(event, []) if GUARD.name in str(entry)] for event in hooks}
    assert "AskUserQuestion" in str(on["PreToolUse"]) and on.get("Stop") == [None]


def test_nao_prende_a_sessao_e_nao_se_cala(root):
    assert [_stop(root, REAL)[0] for _ in range(3)] == [2, 2, 2]
    code, out, _err = _stop(root, REAL)
    assert code == 0 and "Desconsidere a pergunta" in json.loads(out)["systemMessage"]
    code, out, _err = _run(root, "isto não é json")
    assert code == 0 and "falhou" in json.loads(out)["systemMessage"]
