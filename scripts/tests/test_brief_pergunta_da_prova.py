"""DEV-2026-1606: o `make brief` faz a pergunta da prova (#5230) e o teto do CLAUDE.md desce (#5059)."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from scripts import brief
from scripts import check_frentes as guard

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-210).
EXERCISES = (".claude/agents/executor.md", "docs/constitution.md", "docs/reference/principios-omotenashi-kaizen.md")
REPO = Path(__file__).resolve().parents[2]
ID = "DEV-2026-170"
FICHA = f"docs/frentes/{ID}.md"
LEDGER = f"docs/coordination/commitments/{ID}.json"


def rodar(root: Path, provas: list[dict]) -> int:
    ficha = {
        "id": ID, "tipo": "frente", "estado": "ABERTA",
        "constituicao": {"nenhuma": "ficha de teste"}, "provas": provas,
        "tarefas": [{"n": 1, "papel": "execucao", "modelo": "sonnet", "pode_tocar": ["a/b.py"]}],
    }
    (root / "docs/frentes").mkdir(parents=True, exist_ok=True)
    (root / FICHA).write_text(
        f"---\n{json.dumps(ficha)}\n---\n## Jornada\nUma.\n\n## Pronto é\nVerde.\n", encoding="utf-8"
    )
    for doc in EXERCISES[1:]:
        (root / doc).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / doc, root / doc)
    return brief.main(["--frente", ID, "--tarefa", "1", "--root", str(root), "--local"])


def prova(afirma: str, comando: str) -> dict:
    return {"afirma": afirma, "comando": comando, "saida": 0}


@pytest.mark.parametrize("comando", [
    f"grep -qF 'o cupom vencido recusa' {FICHA}",
    f"F={FICHA}; test -f \"$F\" && grep -q 'vencido' {FICHA}",
    f"! grep -q 'aceita' {LEDGER} && cat {FICHA} | grep -q 'recusa'",
])
def test_prova_que_se_certifica_sozinha_nao_despacha(tmp_path: Path, capsys, comando: str):
    codigo = rodar(tmp_path, [prova("o cupom vencido é recusado", comando)])
    saida = capsys.readouterr()
    assert codigo == 2
    assert saida.out == ""
    assert "prova 1 se certifica sozinha" in saida.err


def test_a_pergunta_aparece_fora_do_brief_e_aponta_as_provas_que_so_leem(tmp_path: Path, capsys):
    codigo = rodar(tmp_path, [
        prova("a ficha está aberta e o compromisso citado", f"grep -q ABERTA {FICHA}"),  # fala da própria ficha
        prova("o cupom vencido é recusado", "pytest a/test_cupom.py -q"),
        prova("o preço sai em centavos", f"grep -q _q a/b.py {FICHA}"),  # lê código além da ficha
        prova("o serviço roda", "grep -q x a/b.py && python3 scripts/x.py"),
        prova("a conta fecha", 'test "$(python3 scripts/x.py)" = 1'),
        prova("a saída bate", f"grep -q x {FICHA}\npytest a/test_cupom.py"),
    ])
    saida = capsys.readouterr()
    assert codigo == 0
    assert "onde a ficha diz que executa, ou se certifica sozinha?" in saida.err
    assert "só leem texto: 1, 3 (de 6)" in saida.err
    assert "certifica sozinha?" not in saida.out


def test_ficha_sem_provas_tambem_recebe_a_pergunta(tmp_path: Path, capsys):
    assert rodar(tmp_path, []) == 0
    assert "se certifica sozinha?" in capsys.readouterr().err


def test_o_teto_do_claude_md_desceu_para_229(tmp_path: Path):
    (tmp_path / guard.CLAUDE_MD).write_text("x\n" * 230, encoding="utf-8")
    assert guard.TETO_CLAUDE_MD <= 229
    assert guard.checar_claude_md(tmp_path)
