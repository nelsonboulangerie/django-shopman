"""Aceite da DEV-2026-185, tarefa 4 (`revisor.py`, schema, configuração, ordem do revisor): achado com teste e auditoria.

Afirma só o código de saída, os campos do registro e do status `revisor` publicado e o `auditor`. O `gh` e o estouro
do teto entram por dublê no `subprocess.run` (o `gh` do PATH sai 97), o modelo por `chamar_revisor`; medição e provas
usam o `sandbox-exec` real e pulam sem ele. A ficha auditada é um commit solto (sem ref) sobre o HEAD.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import revisor  # noqa: E402
from check_frentes import cabecalho  # noqa: E402

RUN_ORIGINAL = subprocess.run
PR, PEND = 7, "t/pendente_test_x.py"
FICHA_ID = "DEV-2099-001"
FICHA = f"docs/frentes/{FICHA_ID}.md"
MARCA_ESTOURO = "# estoura-185"
VERDE = {"afirma": "o revisor existe", "comando": "test -f scripts/revisor.py", "saida": 0}
VERMELHA = {"afirma": "um arquivo que não existe", "comando": "test -f scripts/nao_existe_185.py", "saida": 0}
PASSA = "grep -q 'def t4' scripts/revisor.py"  # cita caminho do repositório e sai 0
FALHA = "grep -q 'def_que_nao_existe_185' scripts/revisor.py"  # cita caminho do repositório e sai 1
PYTEST_FALHA = ("# scripts/check_frentes.py\nfrom scripts import check_frentes\n\n\n"
                "def test_reproduz():\n    assert check_frentes.TETO_CHEFE == 81\n")
SANDBOX_REAL = pytest.mark.skipif(
    not (Path(revisor.SANDBOX).exists() and (revisor.checkouts()[0] / ".venv/bin/python").exists()),
    reason=f"sem {revisor.SANDBOX} ou sem a .venv da raiz: a medição e as provas usam o sandbox real do macOS")


def _git(*args: str, env: dict | None = None, entrada: str | None = None) -> str:
    return RUN_ORIGINAL(["git", *args], cwd=revisor.ROOT, check=True, capture_output=True, text=True,
                        env=env, input=entrada).stdout.strip()


HEAD = _git("rev-parse", "HEAD")


def commit_sobre(pai: str, arquivos: dict[str, str], tmp: Path) -> str:
    """Um commit solto (sem ref) com `arquivos` sobre `pai`: o PR que a auditoria revisa."""
    env = {**os.environ, "GIT_INDEX_FILE": str(tmp / f"indice-{uuid.uuid4().hex}"), "GIT_AUTHOR_NAME": "t",
           "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    _git("read-tree", pai, env=env)
    for caminho, texto in arquivos.items():
        blob = _git("hash-object", "-w", "--stdin", entrada=texto)
        _git("update-index", "--add", "--cacheinfo", f"100644,{blob},{caminho}", env=env)
    return _git("commit-tree", _git("write-tree", env=env), "-p", pai, "-m", "fixture do aceite DEV-2026-185", env=env)


def ficha(estado: str, provas: list[dict], contrato: str = "Entrada: `x` inteiro; vazio recusa.") -> str:
    dado = {"id": FICHA_ID, "tipo": "frente", "estado": estado, "constituicao": {"nenhuma": "fixture do aceite"},
            "provas": provas, "tarefas": [{"n": 1, "papel": "execucao", "modelo": "sonnet", "pode_tocar": ["scripts/x.py"]}]}
    return f"---\n{json.dumps(dado, indent=2)}\n---\n## Jornada\nx\n\n## Pronto é\ny\n\n## Contrato\n{contrato}\n"


class Mundo:
    """Dublê do `subprocess.run`: responde o `gh` com o PR `head`/`base`, guarda comentário e status publicados,
    e estoura o teto do comando que leva `MARCA_ESTOURO` enquanto `estourar`. O resto vai ao `subprocess.run` real."""

    def __init__(self, head: str = HEAD, base: str = HEAD, statuses: tuple = ()):
        self.head, self.base, self.arvore = head, base, _git("rev-parse", f"{head}^{{tree}}")
        self.statuses, self.comentarios, self.estourar, self.tetos = list(statuses), [], False, []
        self.files = [f for f in _git("diff", "--name-only", base, head).splitlines() if f] or ["scripts/revisor.py"]

    def gh(self, *args: str) -> str:
        a = [str(x) for x in args]
        if a[:2] == ["pr", "view"]:
            return json.dumps({"number": PR, "headRefOid": self.head, "baseRefOid": self.base, "title": "t", "body": "",
                               "files": [{"path": f} for f in self.files], "author": {"login": "pablo"},
                               "createdAt": "2026-12-05T09:00:00Z", "headRefName": "x", "state": "OPEN"})
        if a[:2] == ["pr", "comment"]:
            self.comentarios.append(a[a.index("--body") + 1])
            return ""
        if a[:1] == ["api"]:
            if "-X" in a:
                campos = dict(x.split("=", 1) for x in a if re.match(r"^(state|context|description)=", x))
                self.statuses.append(campos)
                return "{}"
            caminho = next(x for x in a[1:] if x.startswith("repos/"))
            if "--jq" in a and ".commit.tree.sha" in a:
                return self.arvore
            if caminho.endswith(("/status", "/statuses")):
                return json.dumps({"statuses": self.statuses} if caminho.endswith("/status") else self.statuses)
        raise AssertionError(f"gh inesperado no dublê: {a}")

    def __call__(self, cmd, *args, **kwargs):
        partes = [str(x) for x in cmd] if isinstance(cmd, (list, tuple)) else [str(cmd)]
        if partes and Path(partes[0]).name == "gh":
            return subprocess.CompletedProcess(cmd, 0, self.gh(*partes[1:]), "")
        if self.estourar and any(MARCA_ESTOURO in p for p in partes):
            self.tetos.append(kwargs.get("timeout"))
            raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout") or 300)
        return RUN_ORIGINAL(cmd, *args, **kwargs)

    def estados(self) -> list[str]:
        return [s.get("state") for s in self.statuses if s.get("context") == revisor.CONTEXTO]

    def publicado(self) -> dict:
        return json.loads(re.search(r"```json\n(.*)\n```", self.comentarios[-1], re.DOTALL).group(1))


def achado(classe: str, teste: str, gravidade: str = "importante", **extra) -> dict:
    return {"arquivo": "scripts/revisor.py", "linha": 1, "gravidade": gravidade, "certeza": "CONFIRMADO",
            "cenario": "entrada concreta, saída errada", "classe": classe, "teste": teste, **extra}


def resposta(arvore: str, achados: list[dict], nome: str) -> dict:
    """O JSON do modelo, com as chaves de topo que o schema declara (o veredito coerente com a regra antiga)."""
    grave = any(a["gravidade"] == "importante" and a["certeza"] == "CONFIRMADO" for a in achados)
    dado = {"pr": PR, "arvore": arvore, "revisor": nome, "veredito": "REPROVA" if grave else "APROVA",
            "aceite_rodado": {"comando": "-", "resultado": "-"}, "achados": achados}
    return {k: v for k, v in dado.items() if k in json.loads(revisor.SCHEMA.read_text(encoding="utf-8"))["properties"]}


class Modelo:
    def __init__(self, mundo: Mundo, achados: list[dict] = (), fora: tuple[str, ...] = ()):
        self.mundo, self.achados, self.fora, self.chamados = mundo, list(achados), fora, []

    def __call__(self, nome, copia, *args, **kwargs):
        self.chamados.append(nome)
        if nome in self.fora:
            raise revisor.Indisponivel(f"{nome} saiu com 1: fora do ar")
        return json.dumps(resposta(self.mundo.arvore, self.achados, nome))


@pytest.fixture
def cena(tmp_path: Path, monkeypatch):
    falso = tmp_path / "bin"
    falso.mkdir()
    (falso / "gh").write_text("#!/bin/sh\necho 'gh real chamado no teste' >&2\nexit 97\n")
    (falso / "gh").chmod(0o755)
    monkeypatch.setenv("PATH", f"{falso}:{os.environ['PATH']}")
    monkeypatch.setattr(revisor, "SAIDA", tmp_path / "saida")
    spec = tmp_path / "spec.md"
    spec.write_text("spec\n", encoding="utf-8")

    def montar(achados: list[dict] = (), fora: tuple[str, ...] = (), **mundo) -> tuple[Mundo, Modelo]:
        m = Mundo(**mundo)
        modelo = Modelo(m, achados, fora)
        monkeypatch.setattr(subprocess, "run", m)
        monkeypatch.setattr(revisor, "chamar_revisor", modelo)
        return m, modelo

    return montar, spec, tmp_path


def principal(*argv: str) -> int:
    try:
        return revisor.main(list(argv))
    except SystemExit as exc:  # subcomando ou opção que ainda não existe: erro de uso
        return exc.code if isinstance(exc.code, int) else 2


def rodar(spec: Path, publicar: bool = False) -> int:
    return principal("rodar", "--pr", str(PR), "--spec", str(spec), *([] if publicar else ["--sem-publicar"]))


def registro(tmp: Path) -> dict:
    arquivos = [p for p in (tmp / "saida").glob("*.json") if not p.name.endswith(".meta.json") and "interino" not in p.name]
    assert len(arquivos) == 1, arquivos
    return json.loads(arquivos[0].read_text(encoding="utf-8"))


# ── Resposta do modelo: `classe` e `teste` obrigatórios; `medido` é da máquina ──


def test_o_schema_do_modelo_exige_classe_e_teste_e_nao_tem_medido():
    item = json.loads(revisor.SCHEMA.read_text(encoding="utf-8"))["properties"]["achados"]["items"]
    assert {"classe", "teste"} <= set(item["required"])
    assert sorted(item["properties"]["classe"]["enum"]) == ["defeito", "lacuna"]
    assert item["properties"]["teste"]["type"] == "string"
    assert "medido" not in item["properties"] and "rebaixado" not in item["properties"]


def test_resposta_com_classe_e_teste_vale_e_sem_eles_e_recusada(cena):
    montar, spec, _ = cena
    montar([achado("defeito", "", gravidade="menor")])
    assert rodar(spec) == 0
    sem = {k: v for k, v in achado("defeito", "").items() if k not in ("classe", "teste")}
    montar([sem])
    assert rodar(spec) == 3  # resposta inválida duas vezes: nada publicado


# ── Veredito: REPROVA se e só se `importante` `defeito` medido `reproduz` ou `maquina`; lacuna não reprova no código ──


@pytest.mark.parametrize("o_achado,medido", [
    (achado("lacuna", ""), None),  # importante e CONFIRMADO, mas lacuna: em PR de código nunca reprova
    (achado("lacuna", FALHA), None),
    (achado("defeito", FALHA, gravidade="menor"), None),  # menor não se mede nem reprova
    (achado("defeito", ""), "nao_medido"),  # importante sem teste: não se mede, não reprova
], ids=["lacuna_sem_teste", "lacuna_com_teste", "defeito_menor", "defeito_sem_teste"])
def test_lacuna_menor_e_defeito_sem_teste_nao_reprovam_pr_de_codigo(cena, o_achado, medido):
    montar, spec, tmp = cena
    montar([o_achado])
    assert rodar(spec) == 0
    assert medido is None or registro(tmp)["achados"][0].get("medido") == medido


@SANDBOX_REAL
@pytest.mark.parametrize("teste,medido,codigo", [
    (FALHA, "reproduz", 1), (PASSA, "nao_reproduz", 0), (PYTEST_FALHA, "reproduz", 1),
    ("echo sem-caminho; exit 1", "nao_medido", 0),  # não cita caminho nem módulo do repositório: rebaixado
], ids=["bash_falha", "bash_passa", "pytest_falha", "sem_caminho"])
def test_a_maquina_roda_o_teste_no_sandbox_e_so_o_defeito_visto_reprova(cena, teste, medido, codigo):
    montar, spec, tmp = cena
    montar([achado("defeito", teste)])
    assert rodar(spec) == codigo
    visto = registro(tmp)["achados"][0]
    assert visto.get("medido") == medido and (medido != "nao_medido" or visto.get("rebaixado"))


def test_achado_da_medicao_do_pendente_e_defeito_medido_pela_maquina(cena, monkeypatch):
    montar, spec, tmp = cena
    montar()
    monkeypatch.setattr(revisor, "medir_pr", lambda *a, **k: ([], "pendentes: ok", {}))
    assert rodar(spec) == 0
    monkeypatch.setattr(revisor, "medir_pr", lambda *a, **k: ([revisor.achado_medido(PEND, "saida_0")], "x", {PEND: ""}))
    assert rodar(spec) == 1
    medido = next(a for a in registro(tmp)["achados"] if a["arquivo"] == PEND)
    assert medido.get("classe") == "defeito" and medido.get("medido") == "maquina"


@SANDBOX_REAL
def test_medicao_que_estoura_nao_publica_e_a_mesma_arvore_roda_de_novo(cena):
    montar, spec, _ = cena
    mundo, _ = montar([achado("defeito", f"{PASSA} {MARCA_ESTOURO}")])
    mundo.estourar = True
    assert rodar(spec, publicar=True) == 3
    assert mundo.tetos == [300] and mundo.comentarios == [] and mundo.estados() == []
    mundo.estourar = False
    assert rodar(spec, publicar=True) == 0
    assert len(mundo.comentarios) == 1 and mundo.estados() == ["success"]


# ── Publicação única por árvore, pelas duas entradas ──


def _veredito_em_arquivo(tmp: Path, mundo: Mundo, achados: list[dict]) -> Path:
    arquivo = tmp / "veredito.json"
    arquivo.write_text(json.dumps({**resposta(mundo.arvore, [], "interino-claude"), "achados": achados}), encoding="utf-8")
    return arquivo


@pytest.mark.parametrize("estado", ["success", "failure"])
def test_arvore_com_veredito_publicado_recusa_rodar_e_veredito(cena, estado):
    montar, spec, tmp = cena
    mundo, _ = montar(statuses=())
    mundo.statuses.append({"context": revisor.CONTEXTO, "state": estado, "description": f"codex · árvore {mundo.arvore}"})
    assert rodar(spec, publicar=True) == 3
    assert principal("veredito", "--pr", str(PR), "--arquivo", str(_veredito_em_arquivo(tmp, mundo, []))) == 3
    assert mundo.comentarios == [] and len(mundo.statuses) == 1


def test_status_de_outro_contexto_nao_impede_publicar(cena):
    montar, spec, tmp = cena
    mundo, _ = montar(statuses=({"context": "ci", "state": "success", "description": "x"},))
    assert rodar(spec, publicar=True) == 0
    assert len(mundo.comentarios) == 1 and mundo.estados() == ["success"]


@SANDBOX_REAL
def test_veredito_do_arquivo_descarta_o_medido_do_modelo_e_refaz_a_medicao(cena):
    montar, _, tmp = cena
    mundo, _ = montar()
    falso = achado("defeito", PASSA, medido="reproduz")  # o modelo diz que reproduz; a máquina vê que passa
    arquivo = _veredito_em_arquivo(tmp, mundo, [falso])
    assert principal("veredito", "--pr", str(PR), "--arquivo", str(arquivo)) == 0
    assert mundo.estados() == ["success"] and mundo.publicado()["achados"][0].get("medido") == "nao_reproduz"


# ── Modo auditoria: a ficha mudada é o produto revisado ──


def test_o_auditor_e_codex_depois_deepseek_nunca_claude():
    assert json.loads(revisor.CONFIG.read_text(encoding="utf-8")).get("auditor") == ["codex", "deepseek"]


def pr_da_ficha(tmp: Path, antes: str | None, depois: str) -> dict:
    base = commit_sobre(HEAD, {FICHA: antes}, tmp) if antes is not None else HEAD
    return {"base": base, "head": commit_sobre(base, {FICHA: depois}, tmp)}


@SANDBOX_REAL
def test_auditoria_com_provas_verdes_e_lacuna_importante_reprova(cena):
    montar, spec, tmp = cena
    lacuna = {**achado("lacuna", ""), "arquivo": FICHA, "cenario": "a entrada vazia não tem resultado no contrato"}
    _, modelo = montar([lacuna], **pr_da_ficha(tmp, None, ficha("PRONTA", [VERDE])))
    assert rodar(spec) == 1
    assert modelo.chamados[0] == "codex" and "opus" not in modelo.chamados


@SANDBOX_REAL
@pytest.mark.parametrize("antes,depois", [
    (ficha("PRONTA", [VERDE]), ficha("PRONTA", [VERDE], "Entrada: vazio recusa.")),  # conteúdo
    (ficha("RASCUNHO", [VERDE]), ficha("PRONTA", [VERDE])),  # leva a PRONTA, só pelo estado
], ids=["conteudo", "leva_a_pronta"])
def test_auditoria_com_provas_verdes_e_sem_achado_aprova_pelo_auditor(cena, antes, depois):
    montar, spec, tmp = cena
    _, modelo = montar([], **pr_da_ficha(tmp, antes, depois))
    assert rodar(spec) == 0
    assert modelo.chamados == ["codex"]


@SANDBOX_REAL
def test_auditoria_prova_com_saida_diferente_da_declarada_e_defeito_da_maquina(cena):
    montar, spec, tmp = cena
    montar([], **pr_da_ficha(tmp, ficha("PRONTA", [VERDE]), ficha("PRONTA", [VERDE, VERMELHA])))
    assert rodar(spec) == 1
    medido = [a for a in registro(tmp)["achados"] if a.get("medido") == "maquina"]
    assert medido and all(a.get("classe") == "defeito" and a["gravidade"] == "importante" for a in medido)


def test_auditoria_com_codex_e_deepseek_fora_nao_publica_e_nao_cai_para_claude(cena):
    montar, spec, tmp = cena
    mundo, modelo = montar([], fora=("codex", "deepseek"), **pr_da_ficha(tmp, ficha("PRONTA", [VERDE]),
                                                                       ficha("PRONTA", [VERDE], "Entrada: vazio recusa.")))
    assert rodar(spec, publicar=True) == 3
    assert "opus" not in modelo.chamados and mundo.comentarios == [] and mundo.estados() == []


def test_so_o_estado_de_pronta_a_aberta_nao_e_auditoria(cena):
    montar, spec, tmp = cena
    _, modelo = montar([], **pr_da_ficha(tmp, ficha("PRONTA", [VERDE]), ficha("ABERTA", [VERDE])))
    assert rodar(spec) == 0
    assert modelo.chamados[0] == "deepseek"  # a `ordem` de sempre


# ── T4: o PR só de docs que muda ficha deixa de ser isento ──


@pytest.mark.parametrize("antes,depois,isento", [
    (ficha("PRONTA", [VERDE]), ficha("PRONTA", [VERDE], "Entrada: vazio recusa."), False),  # conteúdo
    (None, ficha("PRONTA", [VERDE]), False),  # ficha nova já PRONTA
    (ficha("RASCUNHO", [VERDE]), ficha("PRONTA", [VERDE]), False),  # leva a PRONTA
    (ficha("PRONTA", [VERDE]), ficha("ABERTA", [VERDE]), True),  # só o estado, adiante
    (ficha("ABERTA", [VERDE]), ficha("NO_AR", [VERDE]), True),
], ids=["conteudo", "nova_ja_pronta", "leva_a_pronta", "pronta_a_aberta", "aberta_a_no_ar"])
def test_t4_sem_veredito_recusa_a_ficha_auditada_e_isenta_so_o_estado_adiante(tmp_path, antes, depois, isento):
    mundo = Mundo(**pr_da_ficha(tmp_path, antes, depois))
    recusa = revisor.t4(PR, mundo.gh)
    assert (recusa is None) if isento else (recusa is not None)


def test_t4_libera_a_ficha_auditada_com_aprova_da_arvore(tmp_path):
    mundo = Mundo(**pr_da_ficha(tmp_path, ficha("PRONTA", [VERDE]), ficha("PRONTA", [VERDE], "Entrada: vazio recusa.")))
    mundo.statuses.append({"context": revisor.CONTEXTO, "state": "success", "description": f"codex · árvore {mundo.arvore}"})
    assert revisor.t4(PR, mundo.gh) is None


# ── provar --frente: as provas da ficha do checkout, no sandbox, sem modelo ──


@SANDBOX_REAL
def test_provar_sai_0_so_se_todas_as_provas_batem(monkeypatch):
    provas = cabecalho((revisor.ROOT / "docs/frentes/DEV-2026-185.md").read_text(encoding="utf-8"))["provas"]
    monkeypatch.setattr(revisor, "chamar_revisor", lambda *a, **k: pytest.fail("provar não chama modelo"))
    assert principal("provar", "--frente", "DEV-2026-185") == 0
    alvo = provas[0]["comando"]

    def troca(cmd, *args, **kwargs):  # dublê do sandbox: a primeira prova sai 1
        if any(alvo in str(p) for p in (cmd if isinstance(cmd, (list, tuple)) else [cmd])):
            return subprocess.CompletedProcess(cmd, 1, "", "")
        return RUN_ORIGINAL(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", troca)
    assert principal("provar", "--frente", "DEV-2026-185") != 0


def test_a_ordem_do_revisor_nomeia_os_campos_novos():
    ordem = revisor.ordem_do_revisor()
    assert all(f"`{campo}`" in ordem for campo in ("classe", "teste", "defeito", "lacuna"))
