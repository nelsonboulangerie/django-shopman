"""Trilho rápido pré-go-live da esteira (DEV-2026-308).

Prova, com repositórios git de verdade em pasta temporária: a ficha `"trilho": "rapido"` tem forma própria; as
travas T2/T3/T5 aceitam ficha, aceite e código num PR só, com a ficha FECHADA e o compromisso FEITO; a prova
vermelho-verde fica verde só quando o aceite falha por assertion no main e passa no PR; a tag `go-live-v1` desliga
tudo; o revisor da rodada 2 em diante só bloqueia achado anterior ou linha do interdiff.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from scripts import brief, check_commitments, check_frentes, prova_vermelho_verde, revisor
from scripts.check_frentes import Frente

# O que o teste lê do checkout sem importar: nada; tudo nasce na pasta temporária.
EXERCISES = ()

ID = "DEV-2099-001"
ACEITE = "pkg/tests/test_soma.py"
TAREFA = {"n": 1, "papel": "execucao", "modelo": "haiku", "pode_tocar": ["pkg/*.py", "pkg/tests/test_soma.py"]}


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True).stdout.strip()


def cabecalho(**extra) -> dict:
    return {"id": ID, "tipo": "reparo", "estado": "FECHADA", "trilho": "rapido", "aceite": [ACEITE],
            "constituicao": {"nenhuma": "fixture do trilho"}, "tarefas": [dict(TAREFA)], **extra}


def ficha(root: Path, **extra) -> None:
    (root / "docs/coordination/commitments").mkdir(parents=True, exist_ok=True)
    (root / f"docs/coordination/commitments/{ID}.json").write_text("{}", encoding="utf-8")
    (root / "docs/frentes").mkdir(parents=True, exist_ok=True)
    (root / f"docs/frentes/{ID}.md").write_text(
        f"---\n{json.dumps(cabecalho(**extra), indent=2)}\n---\n## Jornada\nUma linha.\n\n## Pronto é\nO aceite verde.\n",
        encoding="utf-8")


# ── A forma da ficha e a vigência ──


def test_ficha_rapida_no_formato_carrega(tmp_path: Path):
    ficha(tmp_path)
    frentes, erros = check_frentes.carregar_frentes(tmp_path)
    assert erros == []
    assert frentes[0].trilho == "rapido"


@pytest.mark.parametrize(("extra", "trecho"), [
    ({"tipo": "frente"}, "só em 'tipo' reparo"),
    ({"tarefas": [dict(TAREFA, papel="aceite")]}, "uma tarefa só, de papel execucao"),
    ({"aceite": ["pkg/tests/soma.spec.js"]}, "test_*.py"),
    ({"aceite": ["pkg/tests/a.test.ts"]}, "test_*.py"),  # vitest só de superfície (surfaces/<app>/…)
    ({"aceite": ["outro/tests/test_x.py"]}, "fora do pode_tocar"),
    ({"trilho": "turbo"}, "'trilho' 'turbo'"),
])
def test_ficha_rapida_fora_da_forma_reprova(tmp_path: Path, extra: dict, trecho: str):
    ficha(tmp_path, **extra)
    _, erros = check_frentes.carregar_frentes(tmp_path)
    assert any(trecho in e for e in erros), erros


def test_ficha_rapida_com_aceite_vitest_de_superficie_carrega(tmp_path: Path):
    ts = "surfaces/pos-nuxt/tests/unit/troco.test.ts"
    ficha(tmp_path, aceite=[ts], tarefas=[dict(TAREFA, pode_tocar=["surfaces/pos-nuxt/**"])])
    _, erros = check_frentes.carregar_frentes(tmp_path)
    assert erros == []


def test_ficha_rapida_fechada_cita_a_constituicao(tmp_path: Path):
    ficha(tmp_path)
    texto = (tmp_path / f"docs/frentes/{ID}.md").read_text(encoding="utf-8").replace('"constituicao"', '"_sem"')
    (tmp_path / f"docs/frentes/{ID}.md").write_text(texto, encoding="utf-8")
    assert check_frentes.checar_constituicao(tmp_path)


def test_a_tag_go_live_desliga_o_trilho(tmp_path: Path):
    git(tmp_path, "init", "-q")
    git(tmp_path, "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q", "--allow-empty", "-m", "x")
    assert check_frentes.trilho_rapido_vigente(tmp_path) is True
    git(tmp_path, "tag", "go-live-v1")
    assert check_frentes.trilho_rapido_vigente(tmp_path) is False


def test_git_que_falha_conta_como_tag_presente(tmp_path: Path):
    assert check_frentes.trilho_rapido_vigente(tmp_path / "nao-existe") is False


# ── T2, T3, T5 no PR único ──

CORPO = f"Compromisso: {ID}\nTarefa: 1\nOrigem do defeito: externo\n"
ARQUIVOS = [f"docs/frentes/{ID}.md", f"docs/coordination/commitments/{ID}.json", ACEITE, "pkg/soma.py"]


def frente(estado: str = "FECHADA", trilho: str = "rapido") -> Frente:
    return Frente(ID, "reparo", estado, (dict(TAREFA),), (ACEITE,), trilho)


def t2(frentes: list[Frente], *, vigente: bool = True, files: list[str] = ARQUIVOS, feitos=frozenset({ID})) -> list[str]:
    novo = ((None, None), (None, "blob"))  # o aceite nasce no PR: no rito, a T5 recusaria
    return check_commitments.check_task(CORPO, [ID], created=None, files=files, frentes=frentes, added={},
                                        entrega={ACEITE: novo}, vigente=vigente, feitos=feitos)


def test_pr_unico_do_trilho_rapido_passa():
    assert t2([frente()]) == []


def test_sem_a_vigencia_o_mesmo_pr_cai_no_rito():
    erros = t2([frente()], vigente=False)
    assert erros and erros[0].startswith("T2: frente se abre e muda em PR só de docs")


def test_ficha_do_rito_junto_com_codigo_continua_barrada():
    assert t2([frente(trilho="rito")])[0].startswith("T2: frente se abre")


def test_trilho_rapido_fecha_no_merge():
    erros = t2([frente("ABERTA")], feitos=frozenset())
    assert any("entra FECHADA" in e for e in erros) and any("entra FEITO" in e for e in erros)


def test_trilho_rapido_nao_abre_escopo():
    assert any(e.startswith("T3: outro/x.py fora do pode_tocar") for e in t2([frente()], files=[*ARQUIVOS, "outro/x.py"]))


def test_ficha_rapida_fora_do_diff_nao_vale_para_outro_pr():
    erros = t2([frente()], files=["pkg/soma.py"])
    assert erros and erros[0].startswith("T2: PR de código sem 'Compromisso:' de uma frente ABERTA")


def test_outra_ficha_no_diff_continua_barrada():
    assert t2([frente()], files=[*ARQUIVOS, "docs/frentes/DEV-2099-002.md"])[0].startswith("T2: frente se abre")


# ── A prova vermelho-verde, de ponta a ponta ──

ERRADO = "def soma(a, b):\n    return a - b\n"
CERTO = "def soma(a, b):\n    return a + b\n"
ACEITE_BOM = "from pkg.soma import soma\n\n\ndef test_soma():\n    assert soma(2, 2) == 4\n"


def repo_com_pr(tmp_path: Path, aceite: str, conserto: str = CERTO) -> tuple[Path, str]:
    root = tmp_path / "repo"
    (root / "pkg/tests").mkdir(parents=True)
    (root / "Makefile").write_text("pythonpath: ; @echo \"$(CURDIR)\"\n", encoding="utf-8")
    (root / "pkg/__init__.py").write_text("", encoding="utf-8")
    (root / "pkg/soma.py").write_text(ERRADO, encoding="utf-8")
    git(root, "init", "-q", "-b", "main")
    git(root, "add", ".")
    git(root, "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q", "-m", "base")
    base = git(root, "rev-parse", "HEAD")
    git(root, "checkout", "-q", "-b", "conserto")
    ficha(root)
    (root / "pkg/soma.py").write_text(conserto, encoding="utf-8")
    (root / ACEITE).write_text(aceite, encoding="utf-8")
    git(root, "add", ".")
    git(root, "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q", "-m", "pr")
    return root, base


@pytest.fixture(autouse=True)
def _fora_da_ci(monkeypatch):
    monkeypatch.delenv("GITHUB_REF", raising=False)


def test_aceite_que_falha_no_main_e_passa_no_pr_prova(tmp_path: Path):
    root, base = repo_com_pr(tmp_path, ACEITE_BOM)
    falhas, linhas = prova_vermelho_verde.provar(root, CORPO, base)
    assert falhas == [], falhas
    assert any(linha.startswith("vermelho") and "AssertionError" in linha for linha in linhas)


def test_aceite_que_passa_no_main_fica_vermelho(tmp_path: Path):
    root, base = repo_com_pr(tmp_path, "def test_nada():\n    assert True\n")
    falhas, _ = prova_vermelho_verde.provar(root, CORPO, base)
    assert len(falhas) == 1 and "passa no main de antes" in falhas[0]


def test_erro_de_import_nao_prova(tmp_path: Path):
    aceite = "from pkg.soma import soma, nova\n\n\ndef test_soma():\n    assert soma(2, 2) == 4\n"
    root, base = repo_com_pr(tmp_path, aceite, CERTO + "\n\ndef nova():\n    return 1\n")
    falhas, _ = prova_vermelho_verde.provar(root, CORPO, base)
    assert len(falhas) == 1 and "não é falha por assertion" in falhas[0]


def test_aceite_que_nao_passa_no_pr_fica_vermelho(tmp_path: Path):
    root, base = repo_com_pr(tmp_path, ACEITE_BOM, conserto=ERRADO + "# sem conserto\n")
    falhas, _ = prova_vermelho_verde.provar(root, CORPO, base)
    assert any("no HEAD do PR" in f for f in falhas)


def test_com_a_tag_nada_se_prova_e_o_rito_volta(tmp_path: Path):
    root, base = repo_com_pr(tmp_path, "def test_nada():\n    assert True\n")
    git(root, "tag", "go-live-v1")
    falhas, linhas = prova_vermelho_verde.provar(root, CORPO, base)
    assert falhas == [] and "go-live-v1" in linhas[0]
    assert t2([frente()], vigente=check_frentes.trilho_rapido_vigente(root))[0].startswith("T2: frente se abre")


def test_pr_sem_ficha_rapida_nao_tem_o_que_provar(tmp_path: Path):
    root, base = repo_com_pr(tmp_path, ACEITE_BOM)
    falhas, linhas = prova_vermelho_verde.provar(root, "Compromisso: nenhum\n", base)
    assert falhas == [] and "nada a provar" in linhas[0]


# ── Brief ──


def test_brief_do_trilho_rapido_manda_aceite_e_conserto_juntos(tmp_path: Path):
    git(tmp_path, "init", "-q")
    texto = brief.aceite_por_caso(frente(), dict(TAREFA), tmp_path)
    assert "num PR só" in texto and ACEITE in texto
    brief.conferir(cabecalho(estado="RASCUNHO"), ID, dict(TAREFA), tmp_path)  # não recusa: a ficha vai no PR


# ── Revisor convergente ──

INTERDIFF = "+++ b/pkg/soma.py\n@@ -2 +2,2 @@\n-x\n+y\n+z\n"


def achado(arquivo: str, linha: int, gravidade: str = "importante", cenario: str = "c") -> dict:
    return {"arquivo": arquivo, "linha": linha, "gravidade": gravidade, "certeza": "CONFIRMADO", "cenario": cenario,
            "classe": "defeito", "teste": ""}


def test_linhas_mudadas_le_o_lado_do_head():
    assert revisor.linhas_mudadas(INTERDIFF) == {"pkg/soma.py": {2, 3}}


def test_rodada_convergente_so_bloqueia_anterior_ou_interdiff():
    conv = {"anteriores": [achado("pkg/a.py", 40)], "mudadas": revisor.linhas_mudadas(INTERDIFF)}
    dado = {"achados": [achado("pkg/soma.py", 3), achado("pkg/a.py", 45, cenario="[anterior 1] c"), achado("pkg/b.py", 9),
                        achado("pkg/c.py", 1, "menor"), achado("pkg/a.py", 41, cenario="[anterior 2] c")]}
    saida = [a["gravidade"] for a in revisor.convergir(dado, conv)["achados"]]
    assert saida == ["importante", "importante", "menor", "menor", "menor"]
    assert revisor.convergir(dado, conv)["achados"][2]["cenario"].startswith(revisor.FORA_DO_ESCOPO)


def test_so_o_veredito_publicado_pelo_dono_conta():
    def gh(*args):
        corpo = "Revisor x: **REPROVA**\n```json\n" + json.dumps(
            {"pr": 7, "arvore": "a" * 40, "revisor": "codex", "veredito": "REPROVA",
             "aceite_rodado": {"comando": "c", "resultado": "r"}, "achados": [achado("pkg/a.py", 1)]}) + "\n```\n"
        return json.dumps([[{"body": corpo, "author_association": "NONE"}, {"body": corpo, "author_association": "OWNER"}]])

    assert len(revisor.vereditos_publicados(7, gh)) == 1


def test_ficha_rapida_nao_vira_auditoria():
    texto = f"---\n{json.dumps(cabecalho())}\n---\n"
    rapidas, fichas = revisor.separar_rapidas({f"docs/frentes/{ID}.md": texto, "docs/frentes/DEV-2099-002.md": "x"}, True)
    assert rapidas == {ID} and list(fichas) == ["docs/frentes/DEV-2099-002.md"]
    assert revisor.separar_rapidas({f"docs/frentes/{ID}.md": texto}, False)[0] == frozenset()


def test_tag_so_no_remoto_tambem_desliga(tmp_path: Path):
    """Achado do revisor no #4847: um clone sem tags não via a tag do `origin`."""
    remoto, semente, clone = tmp_path / "remoto.git", tmp_path / "semente", tmp_path / "clone"
    subprocess.run(["git", "init", "--bare", "-q", str(remoto)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(semente)], check=True)
    git(semente, "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q", "--allow-empty", "-m", "base")
    git(semente, "remote", "add", "origin", str(remoto))
    git(semente, "push", "-q", "origin", "main")
    subprocess.run(["git", "clone", "-q", "--no-tags", str(remoto), str(clone)], check=True)
    assert check_frentes.trilho_rapido_vigente(clone) is True
    git(semente, "tag", "go-live-v1")
    git(semente, "push", "-q", "origin", "go-live-v1")
    assert git(clone, "tag", "--list") == ""
    assert check_frentes.trilho_rapido_vigente(clone) is False


def test_achado_anterior_deslocado_pelo_interdiff_continua_importante():
    """Achado do revisor no #4847: 30 linhas inseridas acima do defeito não o tiram do escopo."""
    interdiff = "+++ b/pkg/a.py\n@@ -2,0 +3,30 @@\n" + "+x\n" * 30
    conv = {"anteriores": [achado("pkg/a.py", 10)], "mudadas": revisor.linhas_mudadas(interdiff),
            "blocos": revisor.blocos(interdiff)}
    saida = revisor.convergir({"achados": [achado("pkg/a.py", 41, cenario="[anterior 1] c"),
                                           achado("pkg/a.py", 90, cenario="[anterior 1] c")]}, conv)
    assert [a["gravidade"] for a in saida["achados"]] == ["importante", "menor"]
    assert revisor.linha_de_hoje(10, conv["blocos"]["pkg/a.py"]) == 40


def test_achado_novo_perto_de_um_anterior_nao_vira_continuacao():
    """Achado do revisor no #4847 (rodada 2): sem a marca `[anterior N]`, a proximidade não basta."""
    anterior = achado("pkg/a.py", 10, cenario="cupom vencido aplica")
    novo = achado("pkg/a.py", 11, cenario="estoque negativo é aceito")
    dado = revisor.convergir({"achados": [novo]}, {"anteriores": [anterior], "mudadas": {}, "blocos": {}})
    assert dado["achados"][0]["gravidade"] == "menor"


# ── Aceite vitest de superfície (DEV-2026-313) ──


def _superficie(root: Path, app: str, estende: bool) -> Path:
    pasta = root / "surfaces" / app
    pasta.mkdir(parents=True)
    (pasta / "nuxt.config.ts").write_text('export default { extends: ["../operator-kit"] }' if estende else "{}",
                                          encoding="utf-8")
    (root / "surfaces/operator-kit").mkdir(parents=True, exist_ok=True)
    return pasta


def test_vitest_instala_a_layer_e_o_app_so_onde_falta(tmp_path: Path):
    pasta = _superficie(tmp_path, "pos-nuxt", estende=True)
    (pasta / "node_modules").mkdir()
    chamadas = []

    def run(cmd, **kw):
        chamadas.append((cmd, Path(kw["cwd"])))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    prova_vermelho_verde.instalar(tmp_path, "pos-nuxt", run)
    assert chamadas == [(["npm", "ci", "--no-audit", "--no-fund"], tmp_path / "surfaces/operator-kit")]


def test_vitest_app_que_nao_estende_a_layer_instala_so_ele(tmp_path: Path):
    _superficie(tmp_path, "storefront-nuxt", estende=False)
    assert prova_vermelho_verde.pastas_node(tmp_path, "storefront-nuxt") == [tmp_path / "surfaces/storefront-nuxt"]


def test_vitest_npm_ci_que_falha_e_ambiente_nunca_verde(tmp_path: Path):
    _superficie(tmp_path, "storefront-nuxt", estende=False)
    with pytest.raises(prova_vermelho_verde.Ambiente):
        prova_vermelho_verde.instalar(tmp_path, "storefront-nuxt",
                                      lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "ERESOLVE"))


def test_vitest_a_base_pega_o_node_modules_do_head_por_hardlink(tmp_path: Path):
    head, base = tmp_path / "head", tmp_path / "base"
    _superficie(head, "pos-nuxt", estende=True)
    _superficie(base, "pos-nuxt", estende=True)
    for pasta in ("surfaces/operator-kit", "surfaces/pos-nuxt"):
        (head / pasta / "node_modules").mkdir()
        (head / pasta / "node_modules" / "marcador.txt").write_text("ok")
    prova_vermelho_verde.emprestar(base, head, "pos-nuxt")
    for pasta in ("surfaces/operator-kit", "surfaces/pos-nuxt"):
        destino = base / pasta / "node_modules"
        assert destino.is_dir() and not destino.is_symlink()
        assert os.path.samefile(destino / "marcador.txt", head / pasta / "node_modules" / "marcador.txt")


def test_vitest_prepara_o_nuxt_da_base_com_o_ambiente_de_desenvolvimento(tmp_path: Path):
    app = _superficie(tmp_path, "production-nuxt", estende=True)
    chamadas = []

    def run(cmd, **kw):
        chamadas.append((cmd, kw))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    prova_vermelho_verde.preparar_nuxt(tmp_path, "production-nuxt", run)

    assert len(chamadas) == 1
    comando, kwargs = chamadas[0]
    assert comando == ["npx", "--no-install", "nuxt", "prepare"]
    assert kwargs["cwd"] == app
    assert kwargs["env"]["NUXT_SHOPMAN_ENVIRONMENT"] == "development"


@pytest.mark.parametrize(("tipo", "prova"), [
    ("AssertionError", True),
    ("TypeError", False),  # o código quebrou por outro motivo: não prova o defeito
    ("Error", False),  # vitest: arquivo que não carrega (import) vira falha de tipo Error
])
def test_vitest_so_a_falha_do_expect_prova(tmp_path: Path, tipo: str, prova: bool):
    xml = tmp_path / "junit.xml"
    xml.write_text(f"""<testsuites><testsuite name="a" tests="1" failures="1" errors="0" skipped="0">
<testcase name="t"><failure message="x" type="{tipo}">stack</failure></testcase></testsuite></testsuites>""",
                   encoding="utf-8")
    assert (prova_vermelho_verde.vermelho(1, prova_vermelho_verde.resultado(xml)) is None) is prova
