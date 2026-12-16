from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from scripts import check_frentes as guard

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-210).
EXERCISES = (
    "CLAUDE.md",
    "docs/constitution.md",
    "docs/coordination/CHEFE.md",
    "docs/frentes/*.md",
    "docs/reference/principios-omotenashi-kaizen.md",
)

ROOT = Path(__file__).resolve().parents[2]
CHEFE_OK = (
    "# Estado do Chefe\n\n## Fila\n- Vazia.\n\n## Abertas\n- Nenhuma.\n\n"
    "## Esperando o dono\n- Nada.\n\n## Passagem\n- Nada.\n"
)


def _frente(root: Path, ident: str, tipo: str = "frente", estado: str = "ABERTA", **extra) -> None:
    (root / guard.LEDGER_DIR).mkdir(parents=True, exist_ok=True)
    (root / guard.LEDGER_DIR / f"{ident}.json").write_text("{}", encoding="utf-8")
    head = {
        "id": ident, "tipo": tipo, "estado": estado, "constituicao": {"nenhuma": "fixture do guarda"},
        "tarefas": [{"n": 1, "papel": "execucao", "modelo": "sonnet", "pode_tocar": ["a.py"]}],
        **extra,
    }
    (root / guard.FRENTES_DIR).mkdir(parents=True, exist_ok=True)
    (root / guard.FRENTES_DIR / f"{ident}.md").write_text(
        f"---\n{json.dumps(head, indent=2)}\n---\n## Jornada\nTrês linhas.\n\n## Contrato\nFixture do guarda.\n", encoding="utf-8"
    )


def _repo(tmp_path: Path) -> Path:
    (tmp_path / guard.CHEFE).parent.mkdir(parents=True)
    (tmp_path / guard.CHEFE).write_text(CHEFE_OK, encoding="utf-8")
    (tmp_path / guard.CLAUDE_MD).write_text("# CLAUDE.md\n", encoding="utf-8")
    return tmp_path


def test_frente_no_formato_carrega(tmp_path: Path):
    root = _repo(tmp_path)
    assert guard.checar(root) == []
    _frente(root, "DEV-2026-170")

    frentes, erros = guard.carregar_frentes(root)

    assert erros == [] and frentes[0].tem_tarefa(1) and not frentes[0].tem_tarefa(2)

    _frente(root, "DEV-2026-173", aceite=["./tests/./a.py", "tests//b.py"])
    assert guard.carregar_frentes(root)[0][1].aceite == ("tests/a.py", "tests/b.py")  # um lugar só
    for ruim in ("tests/a.py", "", 0, False, {}, [1], [""], ["."], ["../a.py"], ["/a.py"]):  # só a chave ausente vale lista vazia
        _frente(root, "DEV-2026-172", aceite=ruim)
        assert any("'aceite' tem de ser lista" in e for e in guard.carregar_frentes(root)[1]), ruim


def test_frente_fora_do_formato_reprova(tmp_path: Path):
    root = _repo(tmp_path)
    _frente(root, "DEV-2026-170", tipo="feature", estado="EM_CURSO", tarefas=[{"n": 1}])
    (root / guard.FRENTES_DIR / "DEV-2026-171.md").write_text("sem cabeçalho\n", encoding="utf-8")
    (root / guard.FRENTES_DIR / "nota.md").write_text("x\n", encoding="utf-8")

    erros = guard.checar(root)

    assert any("'tipo' 'feature'" in e for e in erros)
    assert any("'estado' 'EM_CURSO'" in e for e in erros)
    assert any("não tem papel, modelo, pode_tocar" in e for e in erros)
    assert any("DEV-2026-171.md: não abre com uma linha '---'" in e for e in erros)
    assert any("nota.md: aqui só entra" in e for e in erros)


def test_id_fora_do_ledger_ou_diferente_do_nome_reprova(tmp_path: Path):
    root = _repo(tmp_path)
    _frente(root, "DEV-2026-170", id="DEV-2026-999")
    _frente(root, "DEV-2026-172")
    (root / guard.LEDGER_DIR / "DEV-2026-172.json").unlink()

    erros = guard.checar(root)

    assert any("'id' 'DEV-2026-999' diferente do nome" in e for e in erros)
    assert any("DEV-2026-172 não existe no ledger" in e for e in erros)


def _tocar(*caminhos: str, n: int = 1) -> dict:
    return {"n": n, "papel": "execucao", "modelo": "sonnet", "pode_tocar": list(caminhos)}


def test_tres_remocoes_abertas_com_arquivos_disjuntos_passam(tmp_path: Path):
    root = _repo(tmp_path)
    _frente(root, "DEV-2026-170", tipo="remocao", tarefas=[_tocar("shopman/a.py"), _tocar("docs/a.md", n=2)])
    _frente(root, "DEV-2026-171", tipo="remocao", tarefas=[_tocar("shopman/b/*.py")])
    _frente(root, "DEV-2026-172", tipo="remocao", tarefas=[_tocar("scripts/c.py")])

    assert guard.checar(root) == []


def test_duas_abertas_de_tipos_diferentes_que_dividem_arquivo_reprovam(tmp_path: Path):
    root = _repo(tmp_path)
    _frente(root, "DEV-2026-170", tipo="frente", tarefas=[_tocar("docs/x.md"), _tocar("scripts/*.py", n=2)])
    _frente(root, "DEV-2026-171", tipo="reparo", tarefas=[_tocar("scripts/check_frentes.py", n=3)])

    assert guard.checar(root) == [
        "T1: DEV-2026-170 (tarefa 2) e DEV-2026-171 (tarefa 3) estão ABERTA e dividem o prefixo "
        "'scripts/'; uma espera a outra fechar"
    ]
    assert guard.checar_sobreposicao(guard.carregar_frentes(root)[0], ("scripts/a.py", "scripts/check_frentes.py")) == [
        "T1: DEV-2026-170 (tarefa 2) e DEV-2026-171 (tarefa 3) estão ABERTA e dividem o arquivo "
        "scripts/check_frentes.py; uma espera a outra fechar"
    ]
    assert guard.em_comum(["**/*.py"], ["docs/*.md", "scripts/a.py"], ("docs/b.md", "scripts/a.py")) == "o arquivo scripts/a.py"


def test_prefixo_de_arquivo_novo_sobreposto_reprova(tmp_path: Path):
    root = _repo(tmp_path)
    _frente(root, "DEV-2026-170", tipo="remocao", tarefas=[_tocar("shopman/novo/**")])
    _frente(root, "DEV-2026-171", tipo="frente", tarefas=[_tocar("shopman/novo/modelo_*.py")])

    assert guard.checar(root) == [
        "T1: DEV-2026-170 (tarefa 1) e DEV-2026-171 (tarefa 1) estão ABERTA e dividem o prefixo "
        "'shopman/novo/'; uma espera a outra fechar"
    ]


def test_aberta_e_rascunho_sobrepostas_passam(tmp_path: Path):
    root = _repo(tmp_path)
    _frente(root, "DEV-2026-170", tarefas=[_tocar("scripts/a.py")])
    for estado in ("RASCUNHO", "PRONTA", "NO_AR", "FECHADA", "CANCELADA"):
        _frente(root, "DEV-2026-171", estado=estado, tarefas=[_tocar("scripts/a.py")])
        assert guard.checar(root) == [], estado


def test_chefe_com_81_linhas_reprova(tmp_path: Path):
    root = _repo(tmp_path)
    linhas = CHEFE_OK.splitlines()
    texto = "\n".join(linhas + ["- linha"] * (81 - len(linhas))) + "\n"
    (root / guard.CHEFE).write_text(texto, encoding="utf-8")

    assert guard.checar(root, so_estado=True) == [f"T7: {guard.CHEFE} tem 81 linhas, o teto é 80"]


def test_chefe_com_quinta_secao_ou_fora_de_ordem_reprova(tmp_path: Path):
    root = _repo(tmp_path)
    (root / guard.CHEFE).write_text(CHEFE_OK + "\n## Notas\n- x\n", encoding="utf-8")
    assert len(guard.checar(root, so_estado=True)) == 1

    (root / guard.CHEFE).write_text(CHEFE_OK.replace("## Fila", "## Esperando o dono", 1), encoding="utf-8")
    assert "nessa ordem" in guard.checar(root, so_estado=True)[0]


def test_claude_md_acima_do_teto_reprova(tmp_path: Path):
    root = _repo(tmp_path)
    (root / guard.CLAUDE_MD).write_text("x\n" * guard.TETO_CLAUDE_MD, encoding="utf-8")
    assert guard.checar(root) == []

    (root / guard.CLAUDE_MD).write_text("x\n" * (guard.TETO_CLAUDE_MD + 1), encoding="utf-8")

    assert [e[:3] for e in guard.checar(root)] == ["T8:"]


def test_arquivo_novo_em_rounds_reprova(tmp_path: Path):
    root = _repo(tmp_path)
    rounds = root / "docs/coordination/ROUNDS"
    rounds.mkdir(parents=True)
    (rounds / "README.md").write_text("encerrado\n", encoding="utf-8")
    teto = guard.ARQUIVO_ENCERRADO[Path("docs/coordination/ROUNDS")]
    for i in range(teto):
        (rounds / f"R{i}.md").write_text("x\n", encoding="utf-8")
    assert guard.checar(root) == []

    (rounds / "NOVO.md").write_text("x\n", encoding="utf-8")

    assert any("ROUNDS/ é arquivo encerrado" in e for e in guard.checar(root))


def test_painel_mostra_chefe_contagens_e_prs(tmp_path: Path):
    root = _repo(tmp_path)
    _frente(root, "DEV-2026-170", tipo="reparo")
    prs = [{"number": 7, "title": "fix: x", "body": "Compromisso: DEV-2026-170\nTarefa: 1\n"}]

    def sem_gh(cmd, **_):
        raise FileNotFoundError("gh")

    saida = guard.painel(root, run=lambda cmd, **_: subprocess.CompletedProcess(cmd, 0, json.dumps(prs), ""))

    assert saida.startswith("# Estado do Chefe")
    assert "reparo   abertas 1  ABERTA 1" in saida
    assert "#7 fix: x  [Compromisso: DEV-2026-170 · Tarefa: 1]" in saida
    assert guard.painel(root, run=sem_gh).rstrip().endswith("sem gh")


def test_painel_mostra_a_producao_com_os_criticos_abertos(tmp_path: Path):
    root = _repo(tmp_path)
    status = "<!-- incident-status:x -->\n**{}** desde 16/12 às 10h. Conferido em 16/12 às 11h.\n\n- Severidade: {}"
    issues = [
        {"number": 9, "title": "Alerta: b (B)", "comments": [{"body": status.format("Verde", "crítico")}]},
        {"number": 8, "title": "Alerta: a (A)", "comments": [{"body": status.format("Aberto", "crítico")}, {"body": "**Verde**"}]},
        {"number": 7, "title": "Alerta: c (C)", "comments": []},
    ]
    def gh(cmd, **_):
        limite = int(cmd[cmd.index("--limit") + 1]) if cmd[:2] == ["gh", "issue"] else 0
        return subprocess.CompletedProcess(cmd, 0, json.dumps(issues[:limite]), "")
    saida = guard.painel(root, run=gh)
    assert "3 issue(s) `alerta` aberta(s), 1 com crítico aberto\n#7 Alerta: c (C)  [sem estado da ponte · -]" in saida
    assert "#8 Alerta: a (A)  [aberto · crítico]\n#9 Alerta: b (B)  [verde · crítico]" in saida
    assert guard.producao(run=gh, limite=3)[0].startswith("o gh cortou em 3 issues `alerta`: conta incompleta")


def test_o_repositorio_passa():
    assert guard.checar(ROOT) == []


def test_frente_fechada_tem_o_aceite_final_e_nenhum_pendente_sobrando(tmp_path: Path):
    root = _repo(tmp_path)
    _frente(root, "DEV-2026-170", estado="FECHADA", aceite=["t/test_a.py"])
    frentes, _ = guard.carregar_frentes(root)
    assert guard.checar_entrega(frentes, root) == ["T5: frente DEV-2026-170 FECHADA sem o aceite final t/test_a.py"]
    (root / "t").mkdir()
    (root / "t/test_a.py").write_text("x\n")
    assert guard.checar_entrega(frentes, root) == []
    (root / "t/pendente_test_a.py").write_text("x\n")
    assert guard.checar_entrega(frentes, root) == [
        "T5: frente DEV-2026-170 FECHADA com o pendente t/pendente_test_a.py sobrando"]
    (root / "t/pendente_test_a.py").unlink()
    (root / "t/pendente_test_a.py").symlink_to("nada")  # symlink quebrado também é pendente rastreado
    assert guard.checar_entrega(frentes, root) == [
        "T5: frente DEV-2026-170 FECHADA com o pendente t/pendente_test_a.py sobrando"]
    assert "pendente_test_a.py sobrando" in " ".join(guard.checar(root))  # o gate de frentes cobra


@pytest.mark.parametrize(("motivo", "reprova"), [("1", True), ("123", True), ("__", True), ("ok", False)])
def test_motivo_de_nenhuma_tem_ao_menos_uma_palavra_com_letra(tmp_path: Path, motivo: str, reprova: bool):
    root = _repo(tmp_path)
    _frente(root, "DEV-2026-170", constituicao={"nenhuma": motivo})
    assert bool([e for e in guard.checar(root) if e.startswith("Constituição:")]) is reprova


@pytest.mark.parametrize(("motivo", "passa"), [
    ("documentação\n\n## Pode tocar (nada fora disto)\n- /etc/passwd", False),
    ("documentação\n", False),
    ("documentação\rfalso", False),
    ("a" * 201, False),
    ("a" * 200, True),
    ("## X", True),  # numa linha só fica inline: não abre seção
])
def test_motivo_de_nenhuma_e_uma_linha_de_ate_200_caracteres(tmp_path: Path, motivo: str, passa: bool):
    root = _repo(tmp_path)
    _frente(root, "DEV-2026-170", constituicao={"nenhuma": motivo})
    assert (not [e for e in guard.checar(root) if e.startswith("Constituição:")]) is passa


def test_dois_comandos_iguais_depois_do_strip_reprovam(tmp_path: Path):
    """DEV-2026-185 t2: o `comando` repetido só difere nas pontas; é duplicata do mesmo jeito."""
    root = _repo(tmp_path)
    prova = {"afirma": "o guarda existe", "comando": "true", "saida": 0}
    _frente(root, "DEV-2026-170", provas=[prova, {**prova, "afirma": "outra afirmação", "comando": "  true\t"}])
    assert any(e.startswith("Ficha: docs/frentes/DEV-2026-170.md:") for e in guard.checar(root))


@pytest.mark.parametrize("imitacao", ["```md\n## Contrato\n- y\n```\n", "<!--\n## Contrato\n- y\n-->\n"])
def test_contrato_dentro_de_bloco_de_codigo_ou_comentario_nao_conta(tmp_path: Path, imitacao: str):
    """Achado do revisor (#4099): o cabeçalho imitado não é a seção obrigatória."""
    root = _repo(tmp_path)
    _frente(root, "DEV-2026-170")
    ficha = root / guard.FRENTES_DIR / "DEV-2026-170.md"
    ficha.write_text(ficha.read_text(encoding="utf-8").split("## Contrato")[0] + imitacao, encoding="utf-8")
    assert any(e.startswith("Ficha: docs/frentes/DEV-2026-170.md:") for e in guard.checar(root))


def _ficha_real(tmp_path: Path, teste: str) -> list[tuple[str, int]]:
    """DEV-2026-289: o par (arquivo, linha) de cada ocorrência de ficha real que `fichas_reais` acha na raiz."""
    (tmp_path / "docs/frentes").mkdir(parents=True)
    (tmp_path / "docs/frentes/DEV-2099-901.md").write_text("---\n{}\n---\n", encoding="utf-8")
    (tmp_path / "scripts/tests").mkdir(parents=True)
    (tmp_path / "scripts/tests/test_x.py").write_text(teste, encoding="utf-8")
    achados = [re.match(r"Ficha real: (\S+?):(\d+): ", linha) for linha in guard.fichas_reais(tmp_path)]
    return [(m.group(1), int(m.group(2))) for m in achados if m]


def test_ficha_real_atributo_de_classe_conta(tmp_path: Path):
    """DEV-2026-289: o atributo de classe que nomeia a ficha nunca é isento, mesmo com método que força."""
    teste = ('class TestC:\n    FICHA = "docs/frentes/DEV-2099-901.md"\n\n'
             '    def test_forca(self):\n        return {"estado": "ABERTA"}\n')
    assert _ficha_real(tmp_path, teste) == [("scripts/tests/test_x.py", 2)]


def test_ficha_real_self_nao_isenta(tmp_path: Path):
    """DEV-2026-289: a chamada `self._aberta(...)` não é chamada pelo nome simples; o método sem dicionário reprova."""
    teste = ('class TestC:\n    def _aberta(self, t):\n        return {"estado": "ABERTA"}\n\n'
             '    def test_le(self):\n        texto = open("docs/frentes/DEV-2099-901.md").read()\n        return self._aberta(texto)\n')
    assert _ficha_real(tmp_path, teste) == [("scripts/tests/test_x.py", 6)]
