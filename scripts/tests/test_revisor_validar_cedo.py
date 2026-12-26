"""Aceite da DEV-2026-185, tarefa 4 (`revisor.py`, schema, configuração, ordem do revisor): achado com teste e auditoria.

Afirma só o código de saída, os campos do registro e do status `revisor` publicado e o `auditor`. O `gh` e o estouro
do teto entram por dublê no `subprocess.run` (o `gh` do PATH sai 97), o modelo por `chamar_revisor`; medição e provas
usam o `sandbox-exec` real e pulam sem ele. A ficha auditada é um commit solto (sem ref) sobre o HEAD.

Tabela de classes (item do contrato: classe → teste[caso]); ✓ passa, ✗ reprova. Prefixo dos testes: `test_`.
schema: exige `classe` e `teste`, `classe` em {defeito, lacuna}, `teste` string, sem `medido` → o_schema_do_modelo_exige_classe_e_teste_e_nao_tem_medido
resposta: válida ✓; sem as duas, sem `teste`, `classe` fora do enum, `teste` nulo: 3 → resposta_com_classe_e_teste_vale_e_sem_eles_e_recusada[sem_as_duas, sem_teste, classe_fora, teste_nulo]
medição, quem se mede: lacuna sem e com teste, defeito menor, defeito importante sem teste não reprovam → lacuna_menor_e_defeito_sem_teste_nao_reprovam_pr_de_codigo[*]
medição, executor: `bash -c` falha e passa; pytest falha, passa e coleta (onde o `bash -c` erraria) → a_maquina_roda_o_teste_no_sandbox_e_so_o_defeito_visto_reprova[bash_falha, bash_passa, pytest_falha, pytest_passa, pytest_coleta]
medição, citação: sem caminho nem módulo, por `bash` e por pytest (`nao_medido`, `rebaixado`); só módulo (`reproduz`) → a_maquina_roda_...[sem_caminho, pytest_sem_caminho, pytest_so_modulo]
medição, teste vazio: só espaço não se mede nem reprova → a_maquina_roda_o_teste_no_sandbox_e_so_o_defeito_visto_reprova[so_espaco]
pendente medido: passa antes e pendente ausente saem `defeito`, `maquina`, e reprovam → achado_da_medicao_do_pendente_e_defeito_medido_pela_maquina[passa_antes, pendente_ausente]
pendente medido × `veredito --arquivo`: zero achados do modelo, aceite ausente: publica REPROVA com o `defeito` `maquina` → veredito_do_arquivo_sem_achado_do_modelo_mede_o_pendente
segurar a publicação: estouro (teto 300) sozinho e junto com achado que reproduz: 3, depois publica → medicao_que_estoura_nao_publica_e_a_mesma_arvore_roda_de_novo[so_ele, com_um_que_reproduz]
segurar a publicação: sandbox ausente, intérprete ausente: 3, depois publica → ambiente_indisponivel_nao_publica_e_depois_publica[sandbox, interprete]
segurar a publicação: erro de coleta não segura → erro_de_coleta_nao_segura_a_publicacao
publicação única: `revisor` success, failure: `rodar` e `veredito` recusam (3), `--sem-publicar` roda → arvore_com_veredito_publicado_recusa_rodar_e_veredito[success, failure]
publicação única: outro contexto, `revisor` pending não impedem → status_de_outro_contexto_nao_impede_publicar[outro, pending]
`veredito --arquivo`: o `medido` do modelo mente nos dois sentidos e a máquina refaz → veredito_do_arquivo_descarta_o_medido_do_modelo_e_refaz_a_medicao[diz_reproduz, diz_nao_reproduz]
`veredito --arquivo` × registro inválido: achado com `teste` e sem `classe` não publica (como a resposta inválida no `rodar`) → veredito_do_arquivo_com_registro_invalido_nao_publica
gatilho da auditoria (conteúdo × estado): conteúdo em PRONTA, ABERTA, RASCUNHO; nova PRONTA, RASCUNHO; leva a PRONTA, volta a PRONTA; conteúdo e estado juntos ✗ na T4 → t4_sem_veredito_recusa_a_ficha_auditada_e_isenta_so_o_estado_adiante[conteudo, conteudo_aberta, conteudo_rascunho, nova_ja_pronta, nova_rascunho, leva_a_pronta, volta_a_pronta, conteudo_e_estado]
gatilho da auditoria: só o estado adiante, arquivo de `docs/frentes/` fora de `DEV-*.md`: isento → t4_sem_veredito_...[pronta_a_aberta, aberta_a_no_ar, fora_de_dev]
gatilho da auditoria em `rodar`: conteúdo PRONTA, ABERTA, leva a PRONTA, conteúdo e estado: auditor codex → auditoria_com_provas_verdes_e_sem_achado_aprova_pelo_auditor[conteudo_pronta, conteudo_aberta, leva_a_pronta, conteudo_e_estado]
gatilho da auditoria em `rodar`: só PRONTA para ABERTA usa a `ordem` de sempre → so_o_estado_de_pronta_a_aberta_nao_e_auditoria
provas na auditoria: verdes com `saida` 0 e 1 ✓ (acima); sai 1 declarada 0, sai 0 declarada 1 ✗ `defeito` `maquina` → auditoria_prova_com_saida_diferente_da_declarada_e_defeito_da_maquina[sai_1_declarada_0, sai_0_declarada_1]
provas na auditoria: a vermelha na segunda de duas fichas mudadas ✗ → auditoria_roda_as_provas_de_cada_ficha_mudada
auditor: `["codex", "deepseek"]` → o_auditor_e_codex_depois_deepseek_nunca_claude
auditor: codex fora usa o deepseek → auditoria_com_codex_fora_usa_o_deepseek
auditor: os dois fora, 3 sem publicar e sem Claude → auditoria_com_codex_e_deepseek_fora_nao_publica_e_nao_cai_para_claude
lacuna na auditoria: importante ✗, menor ✓ → auditoria_com_provas_verdes_e_lacuna_importante_reprova[importante-1, menor-0]
T4 com veredito: `success` da árvore libera a ficha auditada → t4_libera_a_ficha_auditada_com_aprova_da_arvore
provar: todas batem 0; uma não bate ≠ 0; sem modelo → provar_sai_0_so_se_todas_as_provas_batem
prosa (só nomes de campo): `revisor.md` e o último parágrafo do `executor.md` → a_ordem_do_revisor_nomeia_os_campos_novos
registros no brief: fonte do orquestrador e item de teste listados, logo depois do `pode_tocar` → brief_lista_os_registros_derivados_logo_depois_do_pode_tocar
registros no brief: sem registro, sem seção → brief_sem_registro_derivado_nao_tem_a_secao
fora do aceite (entregue à t4 pela ficha): ficha apagada no PR entra em auditoria, só pelo modelo (não há provas a rodar)
fora do aceite (entregue à t4 pela ficha): teste citado no manifesto dentro do `pode_tocar` lista os quatro registros do orquestrador no brief
"""
from __future__ import annotations

import functools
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

import brief  # noqa: E402
import revisor  # noqa: E402
from check_frentes import cabecalho  # noqa: E402

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-210).
EXERCISES = (
    ".claude/agents/executor.md",
    ".claude/agents/revisor.md",
    "docs/constitution.md",
    "docs/frentes/DEV-2026-185.md",
    "docs/reference/principios-omotenashi-kaizen.md",
    "scripts/revisor.json",
    "scripts/revisor.schema.json",
)
HEAVY = "cada rodar do revisor copia a árvore inteira pelo git archive, e este teste chama o rodar muitas vezes (DEV-2026-210)"

RUN_ORIGINAL = subprocess.run
PR, PEND = 7, "t/pendente_test_x.py"
FICHA_ID = "DEV-2099-001"
FICHA = f"docs/frentes/{FICHA_ID}.md"
FICHA_2 = "docs/frentes/DEV-2099-002.md"
MARCA_ESTOURO = "# estoura-185"
VERDE = {"afirma": "o revisor existe", "comando": "test -f scripts/revisor.py", "saida": 0}
VERMELHA = {"afirma": "um arquivo que não existe", "comando": "test -f scripts/nao_existe_185.py", "saida": 0}
FALSO_1 = {"afirma": "o false sai 1", "comando": "false", "saida": 1}  # saída declarada diferente de 0, que bate
TROCADA = {"afirma": "o true declarado com 1", "comando": "true", "saida": 1}  # a saída trocada: não bate
PASSA = "grep -q 'def t4' scripts/revisor.py"  # cita caminho do repositório e sai 0
FALHA = "grep -q 'def_que_nao_existe_185' scripts/revisor.py"  # cita caminho do repositório e sai 1
PYTEST_FALHA = ("# scripts/check_frentes.py\nfrom scripts import check_frentes\n\n\n"
                "def test_reproduz():\n    assert check_frentes.TETO_CHEFE == 81\n")
# Os dois abaixo separam o pytest do `bash -c`: no bash, os dois saem diferente de 0 (seriam `reproduz`).
PYTEST_PASSA = "from pathlib import Path\n\n\ndef test_passa_so_no_pytest():\n    assert Path('scripts/revisor.py').is_file()\n"
PYTEST_COLETA = "import modulo_que_nao_existe_185\n\n\ndef test_x():\n    assert open('scripts/revisor.py')\n"
PYTEST_SO_MODULO = "from scripts import check_frentes\n\n\ndef test_reproduz():\n    assert check_frentes.TETO_CHEFE == 81\n"
PYTEST_SEM_CAMINHO = "def test_sem_caminho():\n    assert False\n"
# Nada roda `git` no import: a cópia do revisor não tem `.git`. A medição de verdade grava na cópia inteira: cópia nova (#4208).
SANDBOX_REAL = pytest.mark.usefixtures("sandbox_real", "copia_nova")


@pytest.fixture
def sandbox_real() -> None:
    if not (Path(revisor.SANDBOX).exists() and (revisor.checkouts()[0] / ".venv/bin/python").exists()):
        pytest.skip(f"sem {revisor.SANDBOX} ou sem a .venv da raiz: a medição e as provas usam o sandbox real do macOS")


def _git(*args: str, env: dict | None = None, entrada: str | None = None) -> str:
    return RUN_ORIGINAL(["git", *args], cwd=revisor.ROOT, check=True, capture_output=True, text=True,
                        env=env, input=entrada).stdout.strip()


@functools.cache
def cabeca() -> str:
    """O HEAD do repositório, lido só quando um caso precisa (nunca no import)."""
    assert (revisor.ROOT / ".git").exists(), "sem .git: este caso usa o histórico do repositório"
    return _git("rev-parse", "HEAD")


def commit_sobre(pai: str, arquivos: dict[str, str], tmp: Path) -> str:
    """Um commit solto (sem ref) com `arquivos` sobre `pai`: o PR que a auditoria revisa."""
    env = {**os.environ, "GIT_INDEX_FILE": str(tmp / f"indice-{uuid.uuid4().hex}"), "GIT_AUTHOR_NAME": "t",
           "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    _git("read-tree", pai, env=env)
    for caminho, texto in arquivos.items():
        blob = _git("hash-object", "-w", "--stdin", entrada=texto)
        _git("update-index", "--add", "--cacheinfo", f"100644,{blob},{caminho}", env=env)
    return _git("commit-tree", _git("write-tree", env=env), "-p", pai, "-m", "fixture do aceite DEV-2026-185", env=env)


def ficha(estado: str, provas: list[dict], contrato: str = "Entrada: `x` inteiro; vazio recusa.", ident: str = FICHA_ID) -> str:
    dado = {"id": ident, "tipo": "frente", "estado": estado, "constituicao": {"nenhuma": "fixture do aceite"},
            "provas": provas, "tarefas": [{"n": 1, "papel": "execucao", "modelo": "sonnet", "pode_tocar": ["scripts/x.py"]}]}
    return f"---\n{json.dumps(dado, indent=2)}\n---\n## Jornada\nx\n\n## Pronto é\ny\n\n## Contrato\n{contrato}\n"


class Mundo:
    """Dublê do `subprocess.run`: responde o `gh` com o PR `head`/`base`, guarda comentário e status publicados,
    e estoura o teto do comando que leva `MARCA_ESTOURO` enquanto `estourar`. O resto vai ao `subprocess.run` real."""

    def __init__(self, head: str | None = None, base: str | None = None, statuses: tuple = ()):
        head, base = head or cabeca(), base or cabeca()
        self.head, self.base, self.arvore = head, base, _git("rev-parse", f"{head}^{{tree}}")
        self.statuses, self.comentarios, self.estourar, self.tetos = list(statuses), [], False, []
        self.issues, self.issue_falha, self.abertas, self.comentarios_issue = [], False, [], []
        self.listas = []  # os argumentos de cada `issue list`
        self.files = [f for f in _git("diff", "--name-only", base, head).splitlines() if f] or ["scripts/revisor.py"]

    def gh(self, *args: str) -> str:
        a = [str(x) for x in args]
        if a[:2] == ["pr", "view"]:
            return json.dumps({"number": PR, "headRefOid": self.head, "baseRefOid": self.base, "title": "t", "body": "",
                               "files": [{"path": f} for f in self.files], "author": {"login": "pablo"},
                               "createdAt": "2026-12-05T09:00:00Z", "headRefName": "x", "state": "OPEN", "commits": [{"oid": self.head}]})
        if a[:2] == ["issue", "list"]:
            self.listas.append(a)
            return json.dumps(self.abertas)
        if a[:2] == ["issue", "create"]:
            if self.issue_falha:
                raise subprocess.CalledProcessError(1, ["gh", *a])
            self.issues.append(a)
            return "https://github.com/x/y/issues/9"
        if a[:2] == ["issue", "comment"]:
            if self.issue_falha:
                raise subprocess.CalledProcessError(1, ["gh", *a])
            self.comentarios_issue.append(a)
            return ""
        if a[:2] == ["api", "graphql"]:  # nenhum force-push no PR do dublê: uma página vazia
            return json.dumps([{"data": {"repository": {"pullRequest": {"timelineItems": {"nodes": []}}}}}])
        if a[:2] == ["pr", "comment"]:
            self.comentarios.append(a[a.index("--body") + 1])
            return ""
        if a[:1] == ["api"] and any(x.endswith("/comments?per_page=100") for x in a):  # sem veredito anterior: rodada 1
            return json.dumps([[]])
        if a[:1] == ["api"]:
            if "-X" in a:
                campos = dict(x.split("=", 1) for x in a if re.match(r"^(state|context|description)=", x))
                self.statuses.append(campos)
                return "{}"
            caminho = next(x for x in a[1:] if x.startswith("repos/"))
            if "--jq" in a and ".commit.tree.sha" in a:
                return self.arvore
            if caminho.endswith("/statuses?per_page=100") and "--slurp" in a:  # paginado: os status numa página
                return json.dumps([list(reversed(self.statuses))])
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
def cena(tmp_path: Path, monkeypatch, na_copia_guardada):
    falso = tmp_path / "bin"
    falso.mkdir()
    (falso / "gh").write_text("#!/bin/sh\necho 'gh real chamado no teste' >&2\nexit 97\n")
    (falso / "gh").chmod(0o755)
    monkeypatch.setenv("PATH", f"{falso}:{os.environ['PATH']}")
    monkeypatch.setattr(revisor, "SAIDA", tmp_path / "saida")
    monkeypatch.setattr(revisor, "avisar_dono", lambda *a: None)  # o aviso ao dono tem teste próprio (DEV-2026-168)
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


# ── #4208: a cena monta a cópia do HEAD uma vez por módulo; a medição de verdade pede cópia nova ──


def test_a_cena_monta_a_copia_do_head_uma_vez_por_modulo(cena):
    montar, spec, _ = cena
    montar()
    assert rodar(spec) == 0
    assert rodar(spec) == 0
    assert revisor.na_copia.montagens.count(cabeca()) == 1


def test_a_medicao_de_verdade_pede_copia_nova():
    assert SANDBOX_REAL.args == ("sandbox_real", "copia_nova")


# ── Resposta do modelo: `classe` e `teste` obrigatórios; `medido` é da máquina ──


def test_o_schema_do_modelo_exige_classe_e_teste_e_nao_tem_medido():
    item = json.loads(revisor.SCHEMA.read_text(encoding="utf-8"))["properties"]["achados"]["items"]
    assert {"classe", "teste"} <= set(item["required"])
    assert sorted(item["properties"]["classe"]["enum"]) == ["defeito", "lacuna"]
    assert item["properties"]["teste"]["type"] == "string"
    assert "medido" not in item["properties"] and "rebaixado" not in item["properties"]


@pytest.mark.parametrize("invalido", [
    {k: v for k, v in achado("defeito", "").items() if k not in ("classe", "teste")},  # sem as duas chaves
    {k: v for k, v in achado("defeito", "").items() if k != "teste"},  # uma sem a outra
    achado("bug", ""), achado("defeito", None),  # tipo ou valor fora do enum
], ids=["sem_as_duas", "sem_teste", "classe_fora", "teste_nulo"])
def test_resposta_com_classe_e_teste_vale_e_sem_eles_e_recusada(cena, invalido):
    montar, spec, _ = cena
    montar([achado("defeito", "", gravidade="menor")])
    assert rodar(spec) == 0
    montar([invalido])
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
@pytest.mark.parametrize("teste,medido,rebaixado,codigo", [
    (FALHA, "reproduz", None, 1), (PASSA, "nao_reproduz", None, 0), (PYTEST_FALHA, "reproduz", None, 1),
    (PYTEST_PASSA, "nao_reproduz", None, 0),  # pelo pytest passa; pelo `bash -c` seria `reproduz`
    (PYTEST_COLETA, "nao_medido", "coleta", 0),  # erro de coleta: o defeito é do teste, não reprova
    ("echo sem-caminho; exit 1", "nao_medido", True, 0),  # não cita caminho nem módulo do repositório
    (PYTEST_SEM_CAMINHO, "nao_medido", True, 0),  # o mesmo, pelo pytest
    (PYTEST_SO_MODULO, "reproduz", None, 1),  # cita só o módulo, sem caminho
    ("   ", "nao_medido", None, 0),  # só espaço é vazio: não se mede, não reprova
], ids=["bash_falha", "bash_passa", "pytest_falha", "pytest_passa", "pytest_coleta", "sem_caminho", "pytest_sem_caminho",
        "pytest_so_modulo", "so_espaco"])
def test_a_maquina_roda_o_teste_no_sandbox_e_so_o_defeito_visto_reprova(cena, teste, medido, rebaixado, codigo):
    montar, spec, tmp = cena
    montar([achado("defeito", teste)])
    assert rodar(spec) == codigo
    visto = registro(tmp)["achados"][0]
    assert visto.get("medido") == medido
    assert rebaixado is None or (bool(visto.get("rebaixado")) if rebaixado is True else visto.get("rebaixado") == rebaixado)


@SANDBOX_REAL
def test_erro_de_coleta_nao_segura_a_publicacao(cena):
    montar, spec, _ = cena
    mundo, _ = montar([achado("defeito", PYTEST_COLETA)])
    assert rodar(spec, publicar=True) == 1  # sem medida não reprova e não aprova: pendente
    assert len(mundo.comentarios) == 1 and mundo.estados() == ["pending"]
    assert mundo.statuses[-1]["description"].endswith(f" · árvore {mundo.arvore} · PR #{PR} · código")  # o revisor vem da ordem


@pytest.mark.parametrize("motivo", ["saida_0", "outra"], ids=["passa_antes", "pendente_ausente"])
def test_achado_da_medicao_do_pendente_e_defeito_medido_pela_maquina(cena, monkeypatch, motivo):
    montar, spec, tmp = cena
    montar()
    monkeypatch.setattr(revisor, "medir_pr", lambda *a, **k: ([], "pendentes: ok", {}))
    assert rodar(spec) == 0
    monkeypatch.setattr(revisor, "medir_pr", lambda *a, **k: ([revisor.achado_medido(PEND, motivo)], "x", {PEND: ""}))
    assert rodar(spec) == 1
    medido = next(a for a in registro(tmp)["achados"] if a["arquivo"] == PEND)
    assert medido.get("classe") == "defeito" and medido.get("medido") == "maquina"


@SANDBOX_REAL
@pytest.mark.parametrize("outros,codigo,estado", [([], 1, "pending"), ([achado("defeito", FALHA)], 1, "failure")],
                         ids=["so_ele", "com_um_que_reproduz"])  # #5262: o estouro vai publicado sem medida, e o outro reprova igual
def test_medicao_que_estoura_publica_o_achado_nao_medido(cena, outros, codigo, estado):
    montar, spec, _ = cena
    mundo, _ = montar([achado("defeito", f"{PASSA} {MARCA_ESTOURO}"), *outros])
    mundo.estourar = True
    assert rodar(spec, publicar=True) == codigo
    assert mundo.tetos == [300] and len(mundo.comentarios) == 1 and mundo.estados() == [estado]
    estourado = mundo.publicado()["achados"][0]
    assert (estourado["medido"], estourado["rebaixado"]) == ("nao_medido", "estouro")


@SANDBOX_REAL
@pytest.mark.parametrize("fora,teste", [("sandbox", FALHA), ("interprete", PYTEST_FALHA)], ids=["sandbox", "interprete"])
def test_ambiente_indisponivel_nao_publica_veredito_diz_por_que_e_depois_publica(cena, monkeypatch, fora, teste):
    montar, spec, tmp = cena
    mundo, _ = montar([achado("defeito", teste)])
    sandbox, checkouts = revisor.SANDBOX, revisor.checkouts
    if fora == "sandbox":
        monkeypatch.setattr(revisor, "SANDBOX", str(tmp / "sem-sandbox-exec"))
    else:  # a raiz sem `.venv`: o Python do pytest não existe
        monkeypatch.setattr(revisor, "checkouts", lambda *a, **k: [tmp / "raiz-sem-venv"])
    assert rodar(spec, publicar=True) == 2  # #5262: sem veredito, o erro vai ao status, nunca um APROVA sem medida
    assert mundo.comentarios == [] and mundo.estados() == ["failure"] and mundo.arvore not in mundo.statuses[-1]["description"]
    monkeypatch.setattr(revisor, "SANDBOX", sandbox)
    monkeypatch.setattr(revisor, "checkouts", checkouts)
    assert rodar(spec, publicar=True) == 1
    assert len(mundo.comentarios) == 1 and mundo.estados() == ["failure", "failure"] and mundo.arvore in mundo.statuses[-1]["description"]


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
    assert rodar(spec) == 0  # --sem-publicar roda na árvore já publicada e não publica nada
    assert rodar(spec, publicar=True) == 3
    assert principal("veredito", "--pr", str(PR), "--arquivo", str(_veredito_em_arquivo(tmp, mundo, []))) == 3
    assert mundo.comentarios == [] and len(mundo.statuses) == 1


@pytest.mark.parametrize("contexto,estado", [("ci", "success"), (revisor.CONTEXTO, "pending")], ids=["outro", "pending"])
def test_status_de_outro_contexto_nao_impede_publicar(cena, contexto, estado):
    montar, spec, tmp = cena
    mundo, _ = montar(statuses=({"context": contexto, "state": estado, "description": "x"},))
    assert rodar(spec, publicar=True) == 0
    assert len(mundo.comentarios) == 1 and mundo.estados()[-1] == "success"


@SANDBOX_REAL
@pytest.mark.parametrize("teste,falso,visto,estado", [(PASSA, "reproduz", "nao_reproduz", "success"),
                                                      (FALHA, "nao_reproduz", "reproduz", "failure")], ids=["diz_reproduz", "diz_nao_reproduz"])
def test_veredito_do_arquivo_descarta_o_medido_do_modelo_e_refaz_a_medicao(cena, teste, falso, visto, estado):
    montar, _, tmp = cena
    mundo, _ = montar()
    arquivo = _veredito_em_arquivo(tmp, mundo, [achado("defeito", teste, medido=falso)])  # o `medido` do modelo mente
    principal("veredito", "--pr", str(PR), "--arquivo", str(arquivo))
    assert mundo.estados() == [estado] and mundo.publicado()["achados"][0].get("medido") == visto


def test_veredito_do_arquivo_com_registro_invalido_nao_publica(cena):
    montar, _, tmp = cena
    mundo, _ = montar()
    sem_classe = {k: v for k, v in achado("defeito", PASSA, "menor").items() if k != "classe"}  # tem `teste`, sem `classe`
    assert principal("veredito", "--pr", str(PR), "--arquivo", str(_veredito_em_arquivo(tmp, mundo, [sem_classe]))) != 0
    assert mundo.comentarios == [] and mundo.estados() == []
    valido = _veredito_em_arquivo(tmp, mundo, [achado("defeito", "", gravidade="menor")])  # o mesmo arquivo, válido
    assert principal("veredito", "--pr", str(PR), "--arquivo", str(valido)) == 0 and mundo.estados() == ["success"]


def test_veredito_do_arquivo_sem_achado_do_modelo_mede_o_pendente(cena, monkeypatch):
    montar, _, tmp = cena
    mundo, _ = montar()
    monkeypatch.setattr(revisor, "medir_pr", lambda *a, **k: ([revisor.achado_medido(PEND, "outra")], "x", {PEND: ""}))
    principal("veredito", "--pr", str(PR), "--arquivo", str(_veredito_em_arquivo(tmp, mundo, [])))  # aceite ausente
    assert mundo.estados() == ["failure"] and mundo.comentarios
    medido = [a for a in mundo.publicado()["achados"] if a["arquivo"] == PEND]
    assert medido and medido[0].get("classe") == "defeito" and medido[0].get("medido") == "maquina"


# ── Modo auditoria: a ficha mudada é o produto revisado ──


def test_o_auditor_e_codex_depois_deepseek_nunca_claude():
    assert json.loads(revisor.CONFIG.read_text(encoding="utf-8")).get("auditor") == ["codex", "deepseek"]


def pr_da_ficha(tmp: Path, antes: str | None, depois: str, caminho: str = FICHA) -> dict:
    base = commit_sobre(cabeca(), {caminho: antes}, tmp) if antes is not None else cabeca()
    return {"base": base, "head": commit_sobre(base, {caminho: depois}, tmp)}


@SANDBOX_REAL
@pytest.mark.parametrize("gravidade,codigo", [("importante", 1), ("menor", 0)])
def test_auditoria_com_provas_verdes_e_lacuna_importante_reprova(cena, gravidade, codigo):
    montar, spec, tmp = cena
    lacuna = {**achado("lacuna", "", gravidade), "arquivo": FICHA, "cenario": "a entrada vazia não tem resultado no contrato"}
    _, modelo = montar([lacuna], **pr_da_ficha(tmp, None, ficha("PRONTA", [VERDE])))
    assert rodar(spec) == codigo
    assert modelo.chamados[0] == "codex" and "opus" not in modelo.chamados


def _status(arvore: str, estado: str = "failure", contexto: str | None = None, marca: str | None = f"PR #{PR} · auditoria") -> dict:
    """`marca` None: o status publicado antes da DEV-2026-246, só com o revisor e a árvore."""
    return {"state": estado, "context": contexto or revisor.CONTEXTO,
            "description": f"codex · árvore {arvore * 40}" + (f" · {marca}" if marca else "")}


def test_rodadas_publicadas_conta_arvores_distintas_com_status_do_revisor():
    def com(por_commit: dict, comentarios: list[str] = (), no_pr: tuple = None, paginas: tuple = ((),), historico: dict | None = None):
        """`no_pr`: os commits que o PR tem hoje; `paginas`: o `beforeCommit` de cada force-push, página a página do
        GraphQL (`--paginate --slurp` devolve a lista das páginas); `historico`: o compare da base até cada um."""
        def fake(*a):
            if a[:2] == ("pr", "view"):
                return json.dumps({"commits": [{"oid": o} for o in (por_commit if no_pr is None else no_pr)], "baseRefOid": "base",
                                   "comments": [{"body": c} for c in comentarios]})
            if a[:2] == ("api", "graphql"):
                assert "--paginate" in a and "--slurp" in a
                return json.dumps([{"data": {"repository": {"pullRequest": {"timelineItems": {
                    "nodes": [{"beforeCommit": {"oid": o} if o else None} for o in pagina]}}}}} for pagina in paginas])
            caminho = next(x for x in a if x.startswith("repos/"))
            if "/compare/" in caminho:  # paginado: a lista das páginas, uma por item de `historico[head]`
                assert "--paginate" in a and "--slurp" in a and caminho.endswith("?per_page=100")
                head = caminho.split("/compare/base...")[1].removesuffix("?per_page=100")
                return json.dumps([{"commits": [{"sha": s} for s in parte]} for parte in historico[head]])
            assert "--paginate" in a and "--slurp" in a and caminho.endswith("/statuses?per_page=100")
            status = por_commit[caminho.split("/")[-2]]  # lista: uma página; tupla: as páginas
            return json.dumps(list(status) if isinstance(status, tuple) else [status])
        return fake

    assert revisor.rodadas_publicadas(PR, gh=com({"c1": []})) == 0
    gh_ = com({"c1": [_status("a"), _status("a", "success"), _status("c", "success", "ci/x"), _status("1", marca=None)],
               "c2": [_status("b"), _status("e", "pending"), _status("f", marca=f"PR #{PR} · código"),
                      _status("2", marca=f"PR #{PR + 1} · auditoria")]},  # 1: anterior à marca, conta como hoje
              ["Revisor humano: **APROVA** para a árvore " + "d" * 40])
    assert revisor.rodadas_publicadas(PR, gh=gh_) == 3
    tirados = {"c1": [_status("a")], "c2": [_status("b")], "c3": []}  # um squash deixou só o c3 no PR
    paginas = ((None,), ("c2",))  # o head tirado vem na segunda página do GraphQL; o compare dele, em duas páginas
    assert revisor.rodadas_publicadas(PR, gh=com(tirados, no_pr=("c3",), paginas=paginas, historico={"c2": [["c1"], ["c2"]]})) == 2
    dois = com(tirados, no_pr=("c3",), paginas=(("c1", None), ("c2",)), historico={"c1": [["c1"]], "c2": [["c2"]]})
    assert revisor.rodadas_publicadas(PR, gh=dois) == 2  # dois force-push, um head auditado em cada página
    vazio = com(tirados, no_pr=("c3",), paginas=(("c2",),), historico={"c2": [[]]})  # a base já contém o head tirado
    assert revisor.rodadas_publicadas(PR, gh=vazio) == 1
    outro_pr = {"c1": ([_status("9", marca=f"PR #{PR + 1} · auditoria")], [_status("a"), _status("b", "success")])}
    assert revisor.rodadas_publicadas(PR, gh=com(outro_pr)) == 2  # o status mais novo de outro PR não esconde a rodada (#4356)

    def cai(*a):
        raise subprocess.CalledProcessError(1, a)

    with pytest.raises(subprocess.CalledProcessError):
        revisor.rodadas_publicadas(PR, gh=cai)


def test_status_sem_marca_conta_como_hoje():
    """#4371 lacuna 1: o status publicado antes da DEV-2026-246, sem marca, conta como hoje.

    A decisão está em `docs/frentes/DEV-2026-246.md` (`## Decisão a confirmar`) e a ficha fechada não é reescrita
    (#4991); este caso é a trava viva: nenhum PR em curso recomeça a conta do teto.
    """
    def gh(*a):
        if a[:2] == ("pr", "view"):
            return json.dumps({"commits": [{"oid": "c1"}], "baseRefOid": "base"})
        if a[:2] == ("api", "graphql"):
            return json.dumps([{"data": {"repository": {"pullRequest": {"timelineItems": {"nodes": []}}}}}])
        return json.dumps([[_status("a", marca=None)]])

    assert revisor.rodadas_publicadas(PR, gh=gh) == 1


@pytest.mark.parametrize("ponto", ["force-push", "compare", "statuses"])
def test_rodadas_publicadas_sobe_o_erro_de_cada_leitura_depois_do_pr(ponto):
    """#4371 lacuna 2: falha do GraphQL, do compare ou dos `/statuses` sobe, mesmo depois de uma leitura que deu certo.

    Engolir a falha perderia a rodada tirada por force-push e zeraria o teto (K2). O caso mede cada ponto separado,
    para uma implementação que só repasse o erro do `pr view` não passar.
    """
    chamadas: list[tuple] = []

    def gh(*a):
        chamadas.append(a)
        if a[:2] == ("pr", "view"):
            return json.dumps({"commits": [{"oid": "c1"}, {"oid": "c2"}], "baseRefOid": "base"})
        if a[:2] == ("api", "graphql"):
            if ponto == "force-push":
                raise subprocess.CalledProcessError(1, a)
            return json.dumps([{"data": {"repository": {"pullRequest": {"timelineItems": {
                "nodes": [{"beforeCommit": {"oid": "c0"}}]}}}}}])
        caminho = next(x for x in a if x.startswith("repos/"))
        if "/compare/" in caminho:
            if ponto == "compare":
                raise subprocess.CalledProcessError(1, a)
            return json.dumps([{"commits": [{"sha": "c0"}]}])
        assert caminho.endswith("/statuses?per_page=100")
        if ponto == "statuses" and caminho.split("/")[-2] == "c2":
            raise subprocess.CalledProcessError(1, a)
        return json.dumps([[]])

    with pytest.raises(subprocess.CalledProcessError):
        revisor.rodadas_publicadas(PR, gh=gh)
    lidos = [x for a in chamadas for x in a if isinstance(x, str)]
    assert any(a[:2] == ("pr", "view") for a in chamadas), "a falha tem de vir depois da leitura inicial do PR"
    if ponto == "compare":
        assert any(a[:2] == ("api", "graphql") for a in chamadas), "o compare falhou antes do GraphQL dos force-push"
    if ponto == "statuses":
        assert any("commits/c1/statuses" in x for x in lidos), "o status falhou antes de uma leitura que deu certo"


@SANDBOX_REAL
@pytest.mark.parametrize("entrada", ["rodar", "veredito"])
@pytest.mark.parametrize("anteriores,veredito,codigo,issues", [(1, "REPROVA", 1, 0), (2, "APROVA", 0, 1)])
def test_auditoria_so_reprova_a_lacuna_importante_nas_duas_primeiras_rodadas(cena, entrada, anteriores, veredito, codigo, issues):
    montar, spec, tmp = cena
    lacuna = {**achado("lacuna", ""), "arquivo": FICHA, "cenario": "a entrada vazia não tem resultado no contrato"}
    mundo, _ = montar([lacuna], statuses=[_status("a"), _status("b", "success")][:anteriores], **pr_da_ficha(tmp, None, ficha("PRONTA", [VERDE])))
    if entrada == "rodar":
        assert rodar(spec, publicar=True) == codigo
    else:
        arquivo = _veredito_em_arquivo(tmp, mundo, [lacuna])
        arquivo.write_text(json.dumps({**json.loads(arquivo.read_text()), "revisor": "codex"}), encoding="utf-8")
        principal("veredito", "--pr", str(PR), "--arquivo", str(arquivo))
    assert mundo.publicado()["veredito"] == veredito and len(mundo.issues) == issues
    assert ("issues/9" in mundo.comentarios[-1]) == bool(issues)
    assert mundo.comentarios[-1].startswith("Revisor ")


def _no_teto(cena, entrada: str, n: int = 1, prova: dict = VERDE):
    """Duas rodadas já publicadas e `n` lacunas importantes do modelo, pela entrada `rodar` ou `veredito`."""
    montar, spec, tmp = cena
    lacunas = [{**achado("lacuna", ""), "arquivo": FICHA, "cenario": f"lacuna {i}: a entrada vazia não tem resultado"} for i in range(n)]
    mundo, _ = montar(lacunas, statuses=[_status("a"), _status("b")], **pr_da_ficha(tmp, None, ficha("PRONTA", [prova])))
    if entrada == "rodar":
        return mundo, lambda: rodar(spec, publicar=True)
    arquivo = _veredito_em_arquivo(tmp, mundo, lacunas)
    arquivo.write_text(json.dumps({**json.loads(arquivo.read_text()), "revisor": "codex"}), encoding="utf-8")
    return mundo, lambda: principal("veredito", "--pr", str(PR), "--arquivo", str(arquivo))


@SANDBOX_REAL
@pytest.mark.parametrize("entrada", ["rodar", "veredito"])
def test_auditoria_no_teto_com_a_issue_falhando_nao_publica_e_sai_3(cena, entrada):
    mundo, executa = _no_teto(cena, entrada)
    mundo.issue_falha = True
    assert executa() == 3 and not mundo.comentarios and mundo.estados() == ["failure", "failure", "failure"]
    assert mundo.statuses[-1]["description"].startswith("sem veredito") and mundo.arvore not in mundo.statuses[-1]["description"]  # #5262


@SANDBOX_REAL
def test_auditoria_no_teto_reusa_a_issue_aberta_de_mesmo_titulo(cena):
    mundo, executa = _no_teto(cena, "rodar")
    titulo = f"Lacunas da auditoria do PR #{PR}, árvore {mundo.arvore[:12]}"
    mundo.abertas = [{"number": 3, "title": titulo.replace(f"PR #{PR}", f"PR #{PR}0"), "url": "u/outra"}, {"number": 4, "title": titulo, "url": "u/4"}]
    assert executa() == 0 and not mundo.issues and "u/4" in mundo.comentarios[-1]


def _lacunas(n: int) -> list[dict]:
    return [{**achado("lacuna", ""), "arquivo": FICHA, "cenario": f"lacuna {i}: a entrada vazia não tem resultado"} for i in range(n)]


def _aberta(numero: int, titulo: str, lacunas: list[dict]) -> dict:
    return {"number": numero, "title": titulo, "url": f"u/{numero}", "body": json.dumps(lacunas), "comments": []}


TITULO_DO_PR = f"Lacunas da auditoria do PR #{PR}"  # uma issue por PR: a árvore muda a cada commit


@SANDBOX_REAL
def test_lacuna_de_rodada_nova_acrescenta_na_issue_do_pr_de_outra_arvore(cena):
    mundo, executa = _no_teto(cena, "rodar", n=2)
    mundo.abertas = [_aberta(4, f"{TITULO_DO_PR}, árvore outraarvore0", _lacunas(1)[:1])]
    assert executa() == 0 and not mundo.issues and "u/4" in mundo.comentarios[-1]
    assert [json.loads(c[c.index("--body") + 1]) for c in mundo.comentarios_issue] == [_lacunas(2)[1:]]


@SANDBOX_REAL
def test_primeira_lacuna_do_pr_abre_a_issue_sem_arvore_no_titulo(cena):
    mundo, executa = _no_teto(cena, "rodar")
    assert executa() == 0 and len(mundo.issues) == 1
    assert mundo.issues[0][mundo.issues[0].index("--title") + 1] == TITULO_DO_PR


@SANDBOX_REAL
def test_issue_de_outro_pr_com_numero_parecido_nao_e_reusada(cena):
    mundo, executa = _no_teto(cena, "rodar")
    mundo.abertas = [_aberta(3, f"{TITULO_DO_PR}0", _lacunas(1)), _aberta(5, f"{TITULO_DO_PR}0, árvore outraarvore0", _lacunas(1))]
    assert executa() == 0 and len(mundo.issues) == 1 and not mundo.comentarios_issue


@SANDBOX_REAL
def test_a_busca_das_lacunas_pede_o_maximo_de_resultados(cena):
    mundo, executa = _no_teto(cena, "rodar")
    assert executa() == 0
    busca = mundo.listas[-1]
    assert busca[busca.index("--limit") + 1] == "1000"


@SANDBOX_REAL
def test_varias_abertas_do_mesmo_pr_reusam_a_de_menor_numero(cena):
    mundo, executa = _no_teto(cena, "rodar", n=2)
    mundo.abertas = [_aberta(8, TITULO_DO_PR, _lacunas(1)), _aberta(4, f"{TITULO_DO_PR}, árvore outraarvore0", _lacunas(1))]
    assert executa() == 0 and not mundo.issues and "u/4" in mundo.comentarios[-1]
    assert all(c[2] == "4" for c in mundo.comentarios_issue) and mundo.comentarios_issue


@SANDBOX_REAL
def test_rodadas_de_codigo_nao_contam_no_teto_da_auditoria(cena):
    montar, spec, tmp = cena
    lacuna = {**achado("lacuna", ""), "arquivo": FICHA, "cenario": "a entrada vazia não tem resultado no contrato"}
    codigo = [_status("a", marca=f"PR #{PR} · código"), _status("b", "success", marca=f"PR #{PR} · código")]  # antes da ficha
    mundo, _ = montar([lacuna], statuses=codigo, **pr_da_ficha(tmp, None, ficha("PRONTA", [VERDE])))
    assert rodar(spec, publicar=True) == 1 and not mundo.issues
    assert mundo.statuses[-1]["description"] == f"codex · árvore {mundo.arvore} · PR #{PR} · auditoria"


@SANDBOX_REAL
@pytest.mark.parametrize("ja_comentada,falha", [(False, False), (True, False), (False, True)], ids=["falta_uma", "todas_ja_la", "comentario_falha"])
def test_issue_reusada_ganha_por_comentario_so_a_lacuna_que_falta(cena, ja_comentada, falha):
    mundo, executa = _no_teto(cena, "rodar", n=2)
    titulo = f"Lacunas da auditoria do PR #{PR}, árvore {mundo.arvore[:12]}"
    lacunas = [{**achado("lacuna", ""), "arquivo": FICHA, "cenario": f"lacuna {i}: a entrada vazia não tem resultado"} for i in range(2)]
    comentarios = [{"body": "texto livre não conta"}, {"body": "[{quebrado"}, {"body": json.dumps(lacunas[1])}]  # objeto, não lista
    comentarios += [{"body": json.dumps([lacunas[1]])}] if ja_comentada else []
    mundo.abertas = [{"number": 4, "title": titulo, "url": "u/4", "body": json.dumps([lacunas[0]]), "comments": comentarios}]
    mundo.issue_falha = falha
    if falha:
        assert executa() == 3 and not mundo.comentarios
        return
    assert executa() == 0 and not mundo.issues and "u/4" in mundo.comentarios[-1]
    assert [json.loads(c[c.index("--body") + 1]) for c in mundo.comentarios_issue] == ([] if ja_comentada else [[lacunas[1]]])
    assert all(c[2] == "4" for c in mundo.comentarios_issue)


@SANDBOX_REAL
@pytest.mark.parametrize("entrada", ["rodar", "veredito"])
def test_issue_guarda_todas_as_lacunas_mesmo_com_a_medicao_ocupando_o_teto(cena, entrada):
    mundo, executa = _no_teto(cena, entrada, n=15, prova=VERMELHA)
    executa()
    assert len(json.loads(next(a[a.index("--body") + 1] for a in mundo.issues))) == 15 and len(mundo.publicado()["achados"]) == 15


@SANDBOX_REAL
def test_auditoria_no_teto_com_prova_vermelha_da_ficha_ainda_reprova(cena):
    mundo, executa = _no_teto(cena, "rodar", prova=VERMELHA)
    assert executa() == 1 and mundo.publicado()["veredito"] == "REPROVA"


@SANDBOX_REAL
def test_auditoria_roda_as_provas_de_cada_ficha_mudada(cena, tmp_path):
    montar, spec, _ = cena
    duas = {FICHA: ficha("PRONTA", [VERDE]), FICHA_2: ficha("PRONTA", [VERDE, VERMELHA], ident="DEV-2099-002")}
    montar([], base=cabeca(), head=commit_sobre(cabeca(), duas, tmp_path))  # a vermelha está na segunda
    assert rodar(spec) == 1


@SANDBOX_REAL
def test_auditoria_com_codex_fora_usa_o_deepseek(cena):
    montar, spec, tmp = cena
    _, modelo = montar([], fora=("codex",), **pr_da_ficha(tmp, ficha("PRONTA", [VERDE]),
                                                          ficha("PRONTA", [VERDE], "Entrada: vazio recusa.")))
    assert rodar(spec) == 0
    assert modelo.chamados == ["codex", "deepseek"]


@SANDBOX_REAL
@pytest.mark.parametrize("antes,depois", [
    (ficha("PRONTA", [VERDE]), ficha("PRONTA", [VERDE, FALSO_1], "Entrada: vazio recusa.")),  # conteúdo
    (ficha("ABERTA", [VERDE]), ficha("ABERTA", [VERDE], "Entrada: vazio recusa.")),  # conteúdo de ficha ABERTA
    (ficha("RASCUNHO", [VERDE]), ficha("PRONTA", [VERDE, FALSO_1])),  # leva a PRONTA, só pelo estado
    (ficha("PRONTA", [VERDE]), ficha("ABERTA", [VERDE], "Entrada: vazio recusa.")),  # conteúdo e estado adiante
], ids=["conteudo_pronta", "conteudo_aberta", "leva_a_pronta", "conteudo_e_estado"])
def test_auditoria_com_provas_verdes_e_sem_achado_aprova_pelo_auditor(cena, antes, depois):
    montar, spec, tmp = cena
    _, modelo = montar([], **pr_da_ficha(tmp, antes, depois))
    assert rodar(spec) == 0
    assert modelo.chamados == ["codex"]


@SANDBOX_REAL
@pytest.mark.parametrize("ruim", [VERMELHA, TROCADA], ids=["sai_1_declarada_0", "sai_0_declarada_1"])
def test_auditoria_prova_com_saida_diferente_da_declarada_e_defeito_da_maquina(cena, ruim):
    montar, spec, tmp = cena
    montar([], **pr_da_ficha(tmp, ficha("PRONTA", [VERDE]), ficha("PRONTA", [VERDE, FALSO_1, ruim])))
    assert rodar(spec) == 1
    medido = [a for a in registro(tmp)["achados"] if a.get("medido") == "maquina"]
    assert medido and all(a.get("classe") == "defeito" and a["gravidade"] == "importante" for a in medido)


def test_auditoria_com_codex_e_deepseek_fora_nao_publica_e_nao_cai_para_claude(cena):
    montar, spec, tmp = cena
    mundo, modelo = montar([], fora=("codex", "deepseek"), **pr_da_ficha(tmp, ficha("PRONTA", [VERDE]),
                                                                       ficha("PRONTA", [VERDE], "Entrada: vazio recusa.")))
    assert rodar(spec, publicar=True) == 3
    assert "opus" not in modelo.chamados and mundo.comentarios == [] and mundo.estados() == ["failure"]
    assert mundo.statuses[-1]["description"].startswith("sem veredito") and mundo.arvore not in mundo.statuses[-1]["description"]  # #5262


def test_so_o_estado_de_pronta_a_aberta_nao_e_auditoria(cena):
    montar, spec, tmp = cena
    _, modelo = montar([], **pr_da_ficha(tmp, ficha("PRONTA", [VERDE]), ficha("ABERTA", [VERDE])))
    assert rodar(spec) == 0
    assert modelo.chamados[0] == "deepseek"  # a `ordem` de sempre


# ── T4: o PR só de docs que muda ficha deixa de ser isento ──


@pytest.mark.parametrize("antes,depois,isento", [
    (ficha("PRONTA", [VERDE]), ficha("PRONTA", [VERDE], "Entrada: vazio recusa."), False),  # conteúdo
    (ficha("ABERTA", [VERDE]), ficha("ABERTA", [VERDE], "Entrada: vazio recusa."), False),  # conteúdo, ABERTA
    (None, ficha("PRONTA", [VERDE]), False),  # ficha nova já PRONTA
    (ficha("RASCUNHO", [VERDE]), ficha("PRONTA", [VERDE]), False),  # leva a PRONTA
    (ficha("RASCUNHO", [VERDE]), ficha("RASCUNHO", [VERDE], "Entrada: vazio recusa."), False),  # conteúdo, RASCUNHO
    (None, ficha("RASCUNHO", [VERDE]), False),  # ficha nova: base contra head muda o conteúdo
    (ficha("PRONTA", [VERDE]), ficha("ABERTA", [VERDE], "Entrada: vazio recusa."), False),  # conteúdo e estado juntos
    (ficha("ABERTA", [VERDE]), ficha("PRONTA", [VERDE]), False),  # só o estado, mas leva a PRONTA
    (ficha("PRONTA", [VERDE]), ficha("ABERTA", [VERDE]), True),  # só o estado, adiante
    (ficha("ABERTA", [VERDE]), ficha("NO_AR", [VERDE]), True),
    ("x\n", "y\n", True),  # docs/frentes/ fora de DEV-*.md
], ids=["conteudo", "conteudo_aberta", "nova_ja_pronta", "leva_a_pronta", "conteudo_rascunho", "nova_rascunho",
        "conteudo_e_estado", "volta_a_pronta", "pronta_a_aberta", "aberta_a_no_ar", "fora_de_dev"])
def test_t4_sem_veredito_recusa_a_ficha_auditada_e_isenta_so_o_estado_adiante(tmp_path, antes, depois, isento):
    caminho = FICHA if depois.startswith("---") else "docs/frentes/README.md"
    mundo = Mundo(**pr_da_ficha(tmp_path, antes, depois, caminho))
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
    """Prosa: só os nomes de campo citados contam, nunca a redação (a substância é do revisor do PR da tarefa 4)."""
    ordem = revisor.ordem_do_revisor()
    assert all(f"`{campo}`" in ordem for campo in ("classe", "teste", "defeito", "lacuna", "provas", "pode_tocar"))
    executor = (revisor.ROOT / ".claude/agents/executor.md").read_text(encoding="utf-8").rstrip().rsplit("\n\n", 1)[-1]
    assert "--sem-publicar" in executor and "`teste`" in executor


# ── Brief: os registros derivados do `pode_tocar` (função da T3), depois do `pode_tocar` ──

ORQUESTRADOR = ("docs/architecture/orchestrator-units.json", "docs/architecture/orchestrator-inventory.json",
                "docs/architecture/orchestrator-unit.schema.json", "docs/architecture/orchestrator-instance-debt.json")


def _brief(tmp: Path, capsys, pode: list[str]) -> str:
    """O brief da tarefa 2 de uma ficha ABERTA publicada num `origin/main` de teste."""
    def git(cwd: Path, *args: str) -> None:
        RUN_ORIGINAL(["git", *args], cwd=cwd, check=True, capture_output=True)

    origem, root = tmp / "origem.git", tmp / "root"
    git(tmp, "init", "-q", "--bare", "-b", "main", str(origem))
    git(tmp, "init", "-q", "-b", "main", str(root))
    for args in (("config", "user.email", "t@t"), ("config", "user.name", "t"), ("remote", "add", "origin", str(origem))):
        git(root, *args)
    for doc in ("docs/constitution.md", "docs/reference/principios-omotenashi-kaizen.md"):
        (root / doc).parent.mkdir(parents=True, exist_ok=True)
        (root / doc).write_text((revisor.ROOT / doc).read_text(encoding="utf-8"), encoding="utf-8")
    dado = {"id": FICHA_ID, "tipo": "frente", "estado": "ABERTA", "constituicao": {"nenhuma": "fixture do aceite"},
            "tarefas": [{"n": 1, "papel": "aceite", "modelo": "opus", "pode_tocar": ["t/pendente_test_a.py"]},
                        {"n": 2, "papel": "execucao", "modelo": "sonnet", "pode_tocar": pode}]}
    (root / FICHA).parent.mkdir(parents=True)
    (root / FICHA).write_text(f"---\n{json.dumps(dado)}\n---\n## Jornada\nx\n\n## Pronto é\ny\n\n## Contrato\nz\n",
                              encoding="utf-8")
    for args in (("add", "-A"), ("commit", "-qm", "ficha"), ("push", "-q", "origin", "main")):
        git(root, *args)
    assert brief.main(["--frente", FICHA_ID, "--tarefa", "2", "--root", str(root)]) == 0
    return capsys.readouterr().out


def test_brief_lista_os_registros_derivados_logo_depois_do_pode_tocar(tmp_path, capsys):
    pode = ["shopman/shop/services/*.py", "shopman/backstage/tests/test_*.py", "scripts/x.py"]
    out = _brief(tmp_path, capsys, pode)
    secoes = re.findall(r"^## (.+)$", out, re.MULTILINE)
    assert "Registros derivados" in secoes
    assert secoes[secoes.index("Registros derivados") - 1].startswith("Pode tocar")
    corpo = out.split("## Registros derivados\n", 1)[1].split("\n## ", 1)[0]
    esperado = {f"- {r} (portão orchestrator-governance, fonte shopman/shop/services/*.py)" for r in ORQUESTRADOR} | {
        f"- {r} (portão test-cost, fonte shopman/backstage/tests/test_*.py)"
        for r in ("scripts/test-shard-weights.json", "scripts/test-cost-baseline.json")}
    linhas = {linha for linha in corpo.splitlines() if linha.strip()}
    assert esperado <= linhas and not any(linha.endswith("fonte scripts/x.py)") for linha in linhas)
    # Item de teste que o manifesto cita (renomear puxaria o orquestrador): o contrato não decide; nada além disso.
    assert linhas - esperado <= {f"- {r} (portão orchestrator-governance, fonte shopman/backstage/tests/test_*.py)"
                                 for r in ORQUESTRADOR}


def test_brief_sem_registro_derivado_nao_tem_a_secao(tmp_path, capsys):
    assert "## Registros derivados" not in _brief(tmp_path, capsys, ["scripts/x.py", "docs/y.md"])
