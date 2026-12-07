from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts import brief
from scripts.check_commitments import matches_scope

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-210).
EXERCISES = (
    ".claude/agents/executor.md",
    "docs/constitution.md",
    "docs/reference/principios-omotenashi-kaizen.md",
)

REPO = Path(__file__).resolve().parents[2]
EXECUTOR = REPO / ".claude/agents/executor.md"
ACEITE = "O teste de aceite não se altera: entregar é só `git mv` do aceite pendente para o nome final."
HEAD = {
    "id": "DEV-2026-170", "tipo": "frente", "estado": "ABERTA",
    "constituicao": ["constitution.md#0-princípios-do-produto"],
    "aceite": ["tests/journeys/j12.spec.ts", "tests/j13.spec.ts"],
    "tarefas": [
        {"n": 1, "papel": "aceite", "modelo": "sonnet", "pode_tocar": ["tests/**"]},
        {"n": 2, "papel": "execucao", "modelo": "sonnet", "teto_linhas": 400,
         "pode_tocar": ["a/b.py", "a/test_*.py"]},
    ],
}
CORPO = """## Jornada (aprovada pelo dono)
Cliente aplica o cupom.

## Pronto é
Teste verde.

## O que a base já resolve
Nada.

## Notas por tarefa
### Tarefa 1
Nota um.

### Tarefa 2
Nota dois.
Segunda linha.

### Tarefa 3
Nota três.
"""


@pytest.fixture
def root(tmp_path: Path) -> Path:
    pasta = tmp_path / "docs/frentes"
    pasta.mkdir(parents=True)
    (pasta / "DEV-2026-170.md").write_text(f"---\n{json.dumps(HEAD, indent=2)}\n---\n{CORPO}", encoding="utf-8")
    for doc in ("docs/constitution.md", "docs/reference/principios-omotenashi-kaizen.md"):  # a lei que o brief copia
        (tmp_path / doc).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / doc, tmp_path / doc)
    return tmp_path


def test_brief_sai_inteiro_e_na_ordem(root: Path):
    texto = brief.montar("DEV-2026-170", 2, root)
    marcas = ["Cliente aplica o cupom.", "Teste verde.", "## Constituição\n", "Nota dois.\nSegunda linha.", "- a/b.py",
              "- a/test_*.py", "400", "- tests/journeys/j12.spec.ts", "- tests/j13.spec.ts",
              "Você implementa só esta tarefa.", "`BLOQUEADO: <motivo", "`ACHADO: ...`", "`make check-fast`",
              "Conjunto mínimo do Nuxt UI"]
    posicoes = [texto.index(m) for m in marcas]
    assert posicoes == sorted(posicoes)
    assert "Nota um." not in texto and "Nota três." not in texto and "Nada." not in texto


def test_teto_padrao_quando_a_tarefa_nao_declara(root: Path):
    assert "## Teto de linhas adicionadas\n600" in brief.montar("DEV-2026-170", 1, root)


def _secao_regras(texto: str) -> str:
    return texto.split("## Regras do executor\n", 1)[1].split("\n## ", 1)[0].strip()


def test_regras_sao_as_do_executor(root: Path):  # DEV-2026-223 (#4034): uma fonte só, o executor.md
    corpo = EXECUTOR.read_text(encoding="utf-8").split("\n---\n", 1)[1].strip()
    assert ACEITE in " ".join(corpo.split())
    secao = _secao_regras(brief.montar("DEV-2026-170", 2, root))
    assert " ".join(secao.split()) == " ".join(corpo.split()).replace(ACEITE, "Não toque no aceite.")
    partes = secao.split("\n\n")
    assert len(partes) == len(re.split(r"\n\s*\n", corpo)) and all("\n" not in p for p in partes)


def test_o_brief_acompanha_o_executor(root: Path, tmp_path: Path, monkeypatch, capsys):
    copia, original = tmp_path / "executor.md", EXECUTOR.read_text(encoding="utf-8")
    monkeypatch.setattr(brief, "EXECUTOR", copia)
    copia.write_text(original.rstrip() + "\n\nRegra nova, só deste teste.\n", encoding="utf-8")
    assert _secao_regras(brief.montar("DEV-2026-170", 2, root)).split("\n\n")[-1] == "Regra nova, só deste teste."
    final = "do aceite pendente para o nome final."  # o pedaço da frase do aceite que cabe numa linha do executor.md
    assert original.count(final) == 1
    copia.write_text(original.replace(final, "do aceite."), encoding="utf-8")
    with pytest.raises(brief.BriefError, match="executor.md"):
        brief.montar("DEV-2026-170", 2, root)
    assert brief.main(["--frente", "DEV-2026-170", "--tarefa", "2", "--root", str(root), "--local"]) == 2
    assert capsys.readouterr().out == ""
    cabeca, corpo = original.split("\n---\n", 1)
    for quebrado in (original.replace(final, f"{final} {ACEITE}"),  # a frase duas vezes
                     corpo,  # sem a linha de abertura
                     original.replace("\n---\n", "\n", 1),  # com a abertura, sem o fechamento
                     f"{cabeca}\n---\n\n  \n\n",  # cabeçalho válido, corpo só de espaço
                     b"---\nname: x\n---\n\xff\xfe\n"):  # bytes que não são UTF-8
        if isinstance(quebrado, bytes):
            copia.write_bytes(quebrado)
        else:
            copia.write_text(quebrado, encoding="utf-8")
        with pytest.raises(brief.BriefError, match="executor.md"):
            brief.montar("DEV-2026-170", 2, root)
    monkeypatch.setattr(brief, "EXECUTOR", tmp_path / "nao-existe.md")
    with pytest.raises(brief.BriefError, match="executor.md"):
        brief.montar("DEV-2026-170", 2, root)


def test_frente_ou_tarefa_inexistente_da_codigo_2(root: Path, capsys):
    assert brief.main(["--frente", "DEV-2026-999", "--tarefa", "1", "--root", str(root), "--local"]) == 2
    assert "não existe" in capsys.readouterr().err
    assert brief.main(["--frente", "DEV-2026-170", "--tarefa", "9", "--root", str(root), "--local"]) == 2
    assert "tarefa 9 não existe" in capsys.readouterr().err
    assert brief.main(["--frente", "DEV-2026-170", "--tarefa", "2", "--root", str(root), "--local"]) == 0


def test_bloco_do_aceite_muda_conforme_o_caso(root: Path):
    assert "Não toque no aceite." in brief.montar("DEV-2026-170", 2, root)  # sem pendente no disco: já é final
    for pendente in ("tests/journeys/pendente_j12.spec.ts", "tests/pendente_j13.spec.ts"):
        (root / pendente).parent.mkdir(parents=True, exist_ok=True)
        (root / pendente).write_text("x", encoding="utf-8")
    assert "Não toque no aceite." in brief.montar("DEV-2026-170", 2, root)  # os finais não estão no pode_tocar: outra tarefa
    t2 = {**HEAD["tarefas"][1], "pode_tocar": ["a/b.py", "tests/journeys/j12.spec.ts"]}  # esta tarefa entrega só o j12
    ficha = {**HEAD, "tarefas": [HEAD["tarefas"][0], t2]}
    (root / "docs/frentes/DEV-2026-170.md").write_text(f"---\n{json.dumps(ficha)}\n---\n{CORPO}", encoding="utf-8")
    execucao = brief.montar("DEV-2026-170", 2, root)
    assert "Não toque no aceite: entregar é `git mv tests/journeys/pendente_j12.spec.ts tests/journeys/j12.spec.ts`" in execucao
    assert "j13" not in execucao.split("## Regras")[1] and "marca" not in execucao.split("## Regras")[1]
    (root / "tests/journeys/pendente_j12.spec.ts").unlink()  # já entregue: sem pendente, nada de git mv
    assert "git mv" not in brief.montar("DEV-2026-170", 2, root).split("## Regras")[1]
    (root / "tests/journeys/pendente_j12.spec.ts").write_text("x", encoding="utf-8")
    (root / "tests/journeys/j12.spec.ts").write_text("x", encoding="utf-8")  # o final já está no main
    assert "git mv" not in brief.montar("DEV-2026-170", 2, root).split("## Regras")[1]
    aceite = brief.montar("DEV-2026-170", 1, root)
    assert "Escreva o teste em `tests/pendente_j13.spec.ts`, sem marca." in aceite  # o j12 já é final no main
    (root / "tests/journeys/j12.spec.ts").unlink()
    assert "`tests/journeys/pendente_j12.spec.ts`, `tests/pendente_j13.spec.ts`, sem marca" in brief.montar("DEV-2026-170", 1, root)
    revisao = {**t2, "papel": "revisao", "pode_tocar": ["tests/journeys/pendente_j12.spec.ts"]}
    (root / "docs/frentes/DEV-2026-170.md").write_text(
        f"---\n{json.dumps({**HEAD, 'tarefas': [HEAD['tarefas'][0], revisao]})}\n---\n{CORPO}", encoding="utf-8")
    assert "Escreva o teste" not in brief.montar("DEV-2026-170", 2, root)  # só a tarefa de aceite escreve o pendente
    (root / "docs/frentes/DEV-2026-170.md").write_text(f"---\n{json.dumps(ficha)}\n---\n{CORPO}", encoding="utf-8")
    assert "pytest" not in aceite.split("## Regras")[1]  # só aceite em Python tem o comando explícito do pytest
    reparo = {**HEAD, "tipo": "reparo", "aceite": ["./a/test_x.py"]}
    (root / "docs/frentes/DEV-2026-170.md").write_text(f"---\n{json.dumps(reparo)}\n---\n{CORPO}", encoding="utf-8")
    texto = brief.montar("DEV-2026-170", 2, root)  # o aceite a/test_x.py casa o a/test_*.py do pode_tocar
    assert "pode alterá-lo, sem afrouxar o que ele prova" in texto
    ficha = {**reparo, "tarefas": [{"n": 1, "papel": "aceite", "modelo": "s", "pode_tocar": ["a/test_x.py"]}]}
    (root / "docs/frentes/DEV-2026-170.md").write_text(f"---\n{json.dumps(ficha)}\n---\n{CORPO}", encoding="utf-8")
    assert "pode alterá-lo" in brief.montar("DEV-2026-170", 1, root)  # reparo vale para qualquer papel
    fora = {**reparo, "aceite": ["z/test_y.py"]}  # reparo cujo aceite está fora do pode_tocar: já é final no main
    (root / "docs/frentes/DEV-2026-170.md").write_text(f"---\n{json.dumps(fora)}\n---\n{CORPO}", encoding="utf-8")
    (root / "z").mkdir()
    (root / "z/pendente_test_y.py").write_text("x", encoding="utf-8")  # o pendente existe, mas o aceite não é desta tarefa
    texto = brief.montar("DEV-2026-170", 2, root)
    assert "Não toque no aceite." in texto and "pendente_" not in texto.split("## Regras")[1]
    assert "Não toque no aceite." in brief.montar("DEV-2026-170", 1, root)  # nem a tarefa de aceite escreve o que não é dela
    sem = {**HEAD, "aceite": []}  # frente sem aceite (remoção): nada a entregar, nada de placeholder
    (root / "docs/frentes/DEV-2026-170.md").write_text(f"---\n{json.dumps(sem)}\n---\n{CORPO}", encoding="utf-8")
    assert "Não toque no aceite." in brief.montar("DEV-2026-170", 2, root) and "<nome>" not in brief.montar("DEV-2026-170", 2, root)
    assert "Não toque no aceite." in brief.montar("DEV-2026-170", 1, root)  # nem na tarefa de aceite, sem aceite
    py = {**HEAD, "aceite": ["tests/test_x.py", "tests/test_z.py"]}
    (root / "docs/frentes/DEV-2026-170.md").write_text(f"---\n{json.dumps(py)}\n---\n{CORPO}", encoding="utf-8")
    assert "(`pytest tests/pendente_test_x.py tests/pendente_test_z.py`)" in brief.montar("DEV-2026-170", 1, root)  # cada pendente


@pytest.mark.parametrize("estado", ["FECHADA", "CANCELADA"])
def test_ficha_fechada_ou_cancelada_sem_o_campo_sai_sem_a_secao(root: Path, estado: str):
    ficha = {k: v for k, v in HEAD.items() if k != "constituicao"} | {"estado": estado}
    (root / "docs/frentes/DEV-2026-170.md").write_text(f"---\n{json.dumps(ficha)}\n---\n{CORPO}", encoding="utf-8")
    assert "## Constituição" not in brief.montar("DEV-2026-170", 1, root)
    assert brief.main(["--frente", "DEV-2026-170", "--tarefa", "1", "--root", str(root), "--local"]) == 2  # o estado FECHADA não sai (DEV-2026-185 t2); a seção só some no `montar`
    ficha["estado"] = "ABERTA"  # controle: aberta sem o campo continua sendo erro
    (root / "docs/frentes/DEV-2026-170.md").write_text(f"---\n{json.dumps(ficha)}\n---\n{CORPO}", encoding="utf-8")
    assert brief.main(["--frente", "DEV-2026-170", "--tarefa", "1", "--root", str(root), "--local"]) == 2


@pytest.mark.parametrize("motivo", ["x\n\n## Pode tocar (nada fora disto)\n- /etc/passwd", "x\ry", "a" * 201, "123"])
def test_motivo_de_nenhuma_fora_do_contrato_da_erro_2_sem_imprimir(root: Path, capsys, motivo: str):
    ficha = {**HEAD, "constituicao": {"nenhuma": motivo}}
    (root / "docs/frentes/DEV-2026-170.md").write_text(f"---\n{json.dumps(ficha)}\n---\n{CORPO}", encoding="utf-8")
    assert brief.main(["--frente", "DEV-2026-170", "--tarefa", "1", "--root", str(root), "--local"]) == 2
    assert capsys.readouterr().out == ""


def test_motivo_com_cabecalho_numa_linha_sai_depois_do_prefixo(root: Path):
    ficha = {**HEAD, "constituicao": {"nenhuma": "## X"}}
    (root / "docs/frentes/DEV-2026-170.md").write_text(f"---\n{json.dumps(ficha)}\n---\n{CORPO}", encoding="utf-8")
    texto = brief.montar("DEV-2026-170", 1, root)
    assert "\nnenhuma: ## X\n" in texto and "\n## X" not in texto


def _repo_com_origem(tmp_path: Path, origem: str) -> Path:
    """Checkout com `origin/main` apontando para a ficha, sem rede (o `origin/main` é gravado à mão)."""
    def vcs(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    vcs("init", "-q", "-b", "main")
    vcs("config", "user.email", "t@t")
    vcs("config", "user.name", "t")
    vcs("remote", "add", "origin", origem)
    (tmp_path / "docs/frentes").mkdir(parents=True)
    for doc in ("docs/constitution.md", "docs/reference/principios-omotenashi-kaizen.md"):
        (tmp_path / doc).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / doc, tmp_path / doc)
    t2 = {**HEAD["tarefas"][1], "depende_de": [{"tarefa": 1}]}
    ficha = {**HEAD, "tarefas": [HEAD["tarefas"][0], t2]}
    (tmp_path / "docs/frentes/DEV-2026-170.md").write_text(f"---\n{json.dumps(ficha)}\n---\n{CORPO}", encoding="utf-8")
    vcs("add", "-A")
    vcs("commit", "-qm", "ficha")
    vcs("update-ref", "refs/remotes/origin/main", "HEAD")
    return tmp_path


def test_local_com_a_ficha_ausente_tambem_no_checkout_sai_2(root: Path, capsys):
    (root / "docs/frentes/DEV-2026-170.md").unlink()
    assert brief.main(["--frente", "DEV-2026-170", "--tarefa", "1", "--root", str(root), "--local"]) == 2
    saida = capsys.readouterr()
    assert saida.out == "" and any(linha.startswith("Brief:") for linha in saida.err.splitlines())


def test_gh_pr_list_leva_o_repo_da_origem(tmp_path: Path, monkeypatch):
    raiz = _repo_com_origem(tmp_path, "git@github.com:acme/loja.git")
    chamadas: list[list[str]] = []
    original = subprocess.run

    def run(cmd, *args, **kwargs):
        if Path(str(cmd[0])).name != "gh":
            return original(cmd, *args, **kwargs)
        chamadas.append([str(c) for c in cmd])
        return subprocess.CompletedProcess(cmd, 0, json.dumps([{"body": "Compromisso: DEV-2026-170\nTarefa: 1\n"}]), "")

    monkeypatch.setattr(subprocess, "run", run)
    assert brief.main(["--frente", "DEV-2026-170", "--tarefa", "2", "--root", str(raiz)]) == 0
    assert chamadas and all("--repo" in c and "acme/loja" in c[c.index("--repo") + 1] for c in chamadas)


@pytest.mark.parametrize("saida", ["null", '[{"body": 1}]', "{}"])
def test_gh_com_saida_fora_do_formato_sai_2_com_prefixo(tmp_path: Path, monkeypatch, capsys, saida: str):
    raiz = _repo_com_origem(tmp_path, "git@github.com:acme/loja.git")
    original = subprocess.run

    def run(cmd, *args, **kwargs):
        if Path(str(cmd[0])).name != "gh":
            return original(cmd, *args, **kwargs)
        return subprocess.CompletedProcess(cmd, 0, saida, "")

    monkeypatch.setattr(subprocess, "run", run)
    assert brief.main(["--frente", "DEV-2026-170", "--tarefa", "2", "--root", str(raiz)]) == 2
    captura = capsys.readouterr()
    assert captura.out == "" and any(linha.startswith("Brief:") for linha in captura.err.splitlines())


@pytest.mark.parametrize("item", ["shopman/shop/tests/test_citado.py", "shopman/shop/tests/test_*.py"], ids=["exato", "curinga"])
def test_teste_citado_no_manifesto_dentro_do_pode_tocar_lista_os_registros_do_orquestrador(root: Path, item: str):
    alvo = "shopman/shop/tests/test_citado.py"
    manifesto = root / "docs/architecture/orchestrator-units.json"
    manifesto.parent.mkdir(parents=True)
    manifesto.write_text(json.dumps({"units": [{"tests": [f"{alvo}::Classe::caso"]}]}), encoding="utf-8")
    ficha = {**HEAD, "tarefas": [HEAD["tarefas"][0], {**HEAD["tarefas"][1], "pode_tocar": [item, "a/b.py"]}]}
    (root / "docs/frentes/DEV-2026-170.md").write_text(f"---\n{json.dumps(ficha)}\n---\n{CORPO}", encoding="utf-8")
    for args in (("init", "-q", "-b", "main"), ("add", "-A"), ("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "x"),
                 ("update-ref", "refs/remotes/origin/main", "HEAD")):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
    texto = brief.montar("DEV-2026-170", 2, root)
    corpo = texto.split("## Registros derivados\n", 1)[1].split("\n## ", 1)[0]
    assert {linha for linha in corpo.splitlines() if linha} >= {  # o `test_*.py` novo também puxa os de custo
        f"- docs/architecture/{r} (portão orchestrator-governance, fonte {item})"
        for r in ("orchestrator-units.json", "orchestrator-inventory.json", "orchestrator-unit.schema.json",
                  "orchestrator-instance-debt.json")}


@pytest.mark.parametrize("item,orquestrador", [("shopman/**/*.py", True), ("shopman/shop/*.py", True), ("shopman/backstage/*.py", False)])
def test_curinga_do_pode_tocar_e_fonte_da_familia_que_ele_alcanca(root: Path, item: str, orquestrador: bool):  # rodada 6
    ficha = {**HEAD, "tarefas": [HEAD["tarefas"][0], {**HEAD["tarefas"][1], "pode_tocar": [item]}]}
    (root / "docs/frentes/DEV-2026-170.md").write_text(f"---\n{json.dumps(ficha)}\n---\n{CORPO}", encoding="utf-8")
    texto = brief.montar("DEV-2026-170", 2, root)
    assert (f"- docs/architecture/orchestrator-units.json (portão orchestrator-governance, fonte {item})" in texto) is orquestrador


def _brief_com_pode_tocar(root: Path, item: str) -> str:
    ficha = {**HEAD, "tarefas": [HEAD["tarefas"][0], {**HEAD["tarefas"][1], "pode_tocar": [item]}]}
    (root / "docs/frentes/DEV-2026-170.md").write_text(f"---\n{json.dumps(ficha)}\n---\n{CORPO}", encoding="utf-8")
    return brief.montar("DEV-2026-170", 2, root)


COBRADOS = ["packages/*/tests/*.py", "packages/offerman/tests/*.py", "packages/*/shopman/*/tests/*.py",
            "packages/**/tests/*.py", "packages/offerman/**", "shopman/backstage/tests/*.py",
            "packages/*/shopman/*/*.py", "packages/*/tests/*_special.py", "packages/offerman/tests/test_novo.py",
            "packages/***/tests/*.py", "packages/**/**/tests/*.py",  # `***` lido como no casador: `**` e `*`
            "shopman/backstage/*.py", "packages/offerman/shopman/offerman/*.py", "packages/*_api/*.py", "shopman/*",
            "packages/*/tests/*_test.py"]  # fora de pasta `tests` o portão também cobra (#4142); o `*` pode ser `test_`
NAO_COBRADOS = ["packages/*/tests/conftest.py", "Makefile", "scripts/tests/test_*.py", "shopman/**/*.ts",
                "shopman/backstage/tests/fixtures.py"]


@pytest.mark.parametrize("item", COBRADOS)
def test_curinga_que_alcanca_teste_cobrado_lista_os_registros_de_custo(root: Path, item: str):  # #4112, #4142
    corpo = _brief_com_pode_tocar(root, item).split("## Registros derivados\n", 1)[1].split("\n## ", 1)[0]
    assert {linha for linha in corpo.splitlines() if linha} == {
        f"- scripts/{r} (portão test-cost, fonte {item})" for r in ("test-shard-weights.json", "test-cost-baseline.json")}
    assert brief.testes_do_item(item) and all(
        matches_scope(c, [item]) and matches_scope(c, list(brief.TESTE_NOVO)) for c in brief.testes_do_item(item))


@pytest.mark.parametrize("item", NAO_COBRADOS)
def test_curinga_que_nao_alcanca_teste_cobrado_segue_sem_registro(root: Path, item: str):
    assert "## Registros derivados" not in _brief_com_pode_tocar(root, item)
    assert brief.testes_do_item(item) == []


@pytest.mark.parametrize("a,b,comum", [("a/*", "a/b", "a/b"), ("**", "a/b", "a/b"), ("a/**/c", "a/c", "a/c"),
                                       ("a/?", "a/b", "a/b"), ("a/*", "b/*", None), ("*", "a/b", None),
                                       ("a?b", "a/b", None), ("a/*.py", "a/*.ts", None),
                                       ("a/***/c", "a/c", None), ("a/***/c", "a/b/c", "a/b/c")])
def test_caminho_comum_casa_os_dois_globs_ou_diz_none(a: str, b: str, comum: str | None):
    assert brief.caminho_comum(a, b) == comum
