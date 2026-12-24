"""DEV-2026-1606: o `make brief` faz a pergunta da prova (#5230) e o teto do CLAUDE.md desce (#5059)."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from scripts import brief
from scripts import check_frentes as guard

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-210).
EXERCISES = (".claude/agents/executor.md", "docs/constitution.md", "docs/reference/principios-omotenashi-kaizen.md")
REPO = Path(__file__).resolve().parents[2]
ID = "DEV-2026-170"


def rodar(root: Path, provas: list[dict]) -> int:
    ficha = {
        "id": ID, "tipo": "frente", "estado": "ABERTA",
        "constituicao": {"nenhuma": "ficha de teste"}, "provas": provas,
        "tarefas": [{"n": 1, "papel": "execucao", "modelo": "sonnet", "pode_tocar": ["a/b.py"]}],
    }
    (root / "docs/frentes").mkdir(parents=True, exist_ok=True)
    (root / f"docs/frentes/{ID}.md").write_text(
        f"---\n{json.dumps(ficha)}\n---\n## Jornada\nUma.\n\n## Pronto é\nVerde.\n", encoding="utf-8"
    )
    for doc in EXERCISES[1:]:
        (root / doc).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / doc, root / doc)
    return brief.main(["--frente", ID, "--tarefa", "1", "--root", str(root), "--local"])


def test_a_pergunta_e_os_comandos_saem_fora_do_brief(tmp_path: Path, capsys):
    comandos = [f"grep -qF 'o cupom vencido recusa' docs/frentes/{ID}.md", "pytest a/test_cupom.py -q"]
    codigo = rodar(tmp_path, [{"afirma": "o cupom vencido é recusado", "comando": c, "saida": 0} for c in comandos])
    saida = capsys.readouterr()
    assert codigo == 0  # a pergunta é de julgamento: o brief não reprova por ela
    assert "onde a ficha diz que executa, ou se certifica sozinha?" in saida.err
    assert f"1. {comandos[0]}\n2. {comandos[1]}\n" in saida.err
    assert "certifica sozinha?" not in saida.out


def test_ficha_sem_provas_tambem_recebe_a_pergunta(tmp_path: Path, capsys):
    assert rodar(tmp_path, []) == 0
    assert "se certifica sozinha?" in capsys.readouterr().err


def test_o_teto_do_claude_md_desceu_para_229(tmp_path: Path):
    (tmp_path / guard.CLAUDE_MD).write_text("x\n" * 230, encoding="utf-8")
    assert guard.TETO_CLAUDE_MD <= 229
    assert guard.checar_claude_md(tmp_path)
