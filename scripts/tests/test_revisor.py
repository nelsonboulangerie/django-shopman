"""Revisor por máquina (DEV-2026-165, passo I4): formato da §3.5, troca de modelo, cópia
descartável e a T4. Sem Django: roda com ``-p no:django``."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import revisor  # noqa: E402
from check_frentes import cabecalho  # noqa: E402

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-210).
EXERCISES = (
    ".claude/agents/executor.md",
    ".claude/agents/revisor.md",
    ".github/required-status-checks.json",
    ".github/workflows/queue-guard.yml",
    "Makefile",
    "docs/coordination/placar/executores-2026-12.json",
    "docs/coordination/placar/revisores-2026-12.json",
    "docs/frentes/DEV-2026-172.md",
    "docs/plans/ESQUEMA-CHEFE-REVISOR-EXECUTOR.md",
    "scripts/revisor.json",
    "scripts/revisor.schema.json",
)
HEAVY = "cada rodar do revisor copia a árvore inteira pelo git archive, e este teste chama o rodar muitas vezes (DEV-2026-210)"

ARVORE = "a" * 40
EXEMPLO = {  # o exemplo da §3.5
    "pr": 3990, "arvore": ARVORE, "revisor": "opus-5.5",
    "veredito": "REPROVA",
    "aceite_rodado": {"comando": "...", "resultado": "passou"},
    "achados": [
        {"arquivo": "shopman/shop/services/coupons.py", "linha": 88, "gravidade": "importante",
         "certeza": "CONFIRMADO",
         "cenario": "cupom vencido ontem às 23h59 em pedido criado 00h01 ainda aplica", "classe": "defeito", "teste": ""}
    ],
}


def test_aceita_o_exemplo_da_spec():
    assert revisor.validar(EXEMPLO, pr=3990, arvore=ARVORE) == []


def test_reprova_se_e_so_se_ha_defeito_importante_visto_pela_maquina():  # o veredito é da máquina, não do modelo
    achado = {**EXEMPLO["achados"][0], "medido": "reproduz"}
    assert revisor.com_medicao({**EXEMPLO, "veredito": "APROVA", "achados": [achado]}, None)["veredito"] == "REPROVA"
    for visto in ({"medido": "nao_reproduz"}, {"medido": "nao_medido"}, {"classe": "lacuna"}, {"gravidade": "menor"}):
        assert revisor.com_medicao({**EXEMPLO, "achados": [{**achado, **visto}]}, None)["veredito"] == "APROVA", visto
    for classe, medido, veredito in (("defeito", "nao_reproduz", "APROVA"), ("lacuna", "nao_medido", "REPROVA")):  # rodada 7: na auditoria o defeito se mede igual
        assert revisor.com_medicao({**EXEMPLO, "achados": [{**achado, "classe": classe, "medido": medido}]}, None, True)["veredito"] == veredito
    assert revisor.validar({**EXEMPLO, "veredito": "APROVA"}) == []  # a regra antiga do `validar` não vale mais


def test_aceita_quinze_achados_recusa_dezesseis_e_campo_fora_do_formato():
    assert revisor.validar({**EXEMPLO, "achados": EXEMPLO["achados"] * 15}) == []
    erros = revisor.validar({**EXEMPLO, "achados": EXEMPLO["achados"] * 16})
    assert any("máximo é 15" in e for e in erros)
    assert revisor.validar({**EXEMPLO, "veredito": "TALVEZ"})
    assert revisor.validar({**EXEMPLO, "extra": 1})
    assert revisor.validar({k: v for k, v in EXEMPLO.items() if k != "aceite_rodado"})


def test_recusa_arvore_ou_pr_diferente():
    assert any("arvore" in e for e in revisor.validar(EXEMPLO, arvore="b" * 40))
    assert any("pr" in e for e in revisor.validar(EXEMPLO, pr=1))


def test_extrai_o_json_da_resposta_com_texto_em_volta():
    texto = "Pronto.\n```json\n" + json.dumps(EXEMPLO) + "\n```\nfim"
    assert revisor.extrair_json(texto) == EXEMPLO
    with pytest.raises(ValueError):
        revisor.extrair_json("sem json")


def test_quem_executou_nao_revisa_e_o_explicito_vai_na_frente_da_ordem():
    ordem = ["deepseek", "codex", "opus"]
    assert revisor.cadeia(ordem, None, "sonnet") == (ordem, None)
    nomes, aviso = revisor.cadeia(ordem, None, "deepseek")
    assert nomes == ["codex", "opus"] and "deepseek" in aviso
    assert revisor.cadeia(ordem, "codex", "codex")[0] == ["deepseek", "opus"]
    assert revisor.cadeia(ordem, "opus", None)[0] == ["opus", "deepseek", "codex"]


def test_spec_da_implantacao_e_o_passo_da_secao_10():
    texto = (revisor.ROOT / revisor.SPEC).read_text(encoding="utf-8")
    trecho = revisor.spec_implantacao(texto, "I4")
    assert "| I4 |" in trecho and "| T4 |" in trecho and "| T9 |" in trecho and "| I5 |" not in trecho


def test_ordem_do_revisor_e_o_agente_sem_frontmatter():
    ordem = revisor.ordem_do_revisor()
    assert not ordem.startswith("---") and "disallowedTools" not in ordem and '"veredito"' in ordem


def sem_git() -> None:
    if not (revisor.ROOT / ".git").exists():  # a cópia do revisor é um `git archive`, de propósito
        pytest.skip("sem .git (a cópia do revisor): o teste precisa do repositório")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


def test_a_ordem_diz_como_se_julga_o_pr_de_aceite():  # DEV-2026-187, refeito no DEV-2026-188
    assert "**PR de aceite**" in revisor.ordem_do_revisor()  # a marca literal, sem normalizar
    ordem = " ".join(revisor.ordem_do_revisor().split()).lower()
    for trecho in (
        "só reprova por defeito do próprio aceite que a máquina pode ver",
        "passa contra o código atual",  # caso que não falha pelo motivo do contrato
        "falha que não é `assertionerror`",
        "coleta que quebra",
        "redação livre",
        "falta de classe, de par ou de borda",  # cobertura da tabela: menor, não reprova
        "`menor`",
        "não reprova",
        "entrega ao executor da tarefa",  # o Chefe entrega a lacuna a quem escreve o caso
        "entrega a outra tarefa",  # borda que a ficha já entrega a outra tarefa: não é achado
        "não é achado",
    ):
        assert trecho in ordem, trecho
    for velho in ("linha sem caso, é `importante`", "classe do contrato sem linha na tabela, ou linha sem caso"):
        assert velho not in ordem, velho  # o 187 dava `importante` à falta de cobertura: não converge


def test_a_copia_some_mesmo_quando_o_revisor_falha(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "a.txt").write_text("a\n")  # o `git archive` de uma árvore vazia não é um tar
    _git(repo, "add", "a.txt")
    _git(repo, "-c", "user.email=t@e", "-c", "user.name=t", "commit", "-q", "-m", "base")
    vista: list[Path] = []

    def revisor_falso(copia: Path):
        vista.append(copia)
        assert (copia / ".revisor").is_dir()
        raise revisor.Indisponivel("fora do ar")

    with pytest.raises(revisor.Indisponivel):
        revisor.na_copia(repo, _git(repo, "rev-parse", "HEAD"), revisor_falso)
    assert vista and not vista[0].exists() and not vista[0].parent.exists()
    assert str(vista[0]) not in _git(repo, "worktree", "list")


def gh_falso(*, files=("shopman/x.py",), author="pablo", statuses=(), criado="2026-12-04T09:00:00Z"):
    def gh(*args):
        if args[:2] == ("pr", "view"):
            return json.dumps({"files": [{"path": f} for f in files], "author": {"login": author},
                               "createdAt": criado, "headRefOid": "h" * 40})
        if args[-2:] == ("--jq", ".commit.tree.sha"):
            return ARVORE
        if args[0] == "api" and args[1].endswith("/status"):
            return json.dumps({"statuses": list(statuses)})
        raise AssertionError(args)
    return gh


def test_t4_recusa_sem_status_e_com_arvore_velha():
    assert "sem veredito APROVA" in revisor.t4(7, gh_falso())
    velho = {"context": "revisor", "state": "success", "description": "codex · árvore " + "b" * 40}
    assert revisor.t4(7, gh_falso(statuses=[velho])) is not None
    reprova = {"context": "revisor", "state": "failure", "description": "codex · árvore " + ARVORE}
    assert revisor.t4(7, gh_falso(statuses=[reprova])) is not None


def test_t4_aceita_aprova_da_arvore_do_head_e_isenta_docs_e_dependabot():
    aprova = {"context": "revisor", "state": "success", "description": "codex · árvore " + ARVORE}
    assert revisor.t4(7, gh_falso(statuses=[aprova])) is None
    assert revisor.t4(7, gh_falso(files=("docs/x.md",))) is None
    assert revisor.t4(7, gh_falso(author="app/dependabot")) is None


def test_t4_tem_a_carencia_da_t2_e_agente_do_claude_conta_como_codigo():
    assert revisor.t4(7, gh_falso(criado="2026-12-03T23:59:00Z")) is None  # em voo: regra antiga
    assert revisor.t4(7, gh_falso(criado="2026-12-04T00:01:00Z")) is not None
    for caminho in (".claude/agents/revisor.md", ".claude/skills/chefe/SKILL.md", ".claude/settings.json"):
        assert revisor.t4(7, gh_falso(files=(caminho,))) is not None
    assert revisor.t4(7, gh_falso(files=(".claude/notas.md",))) is None


def test_veredito_recusa_publicar_arvore_que_nao_e_a_do_head(tmp_path):
    arquivo = tmp_path / "v.json"
    arquivo.write_text(json.dumps({**EXEMPLO, "pr": 7, "arvore": "c" * 40}))
    chamadas = []
    gh = gh_falso()

    def gh_registra(*args):
        chamadas.append(args)
        return gh(*args)

    args = type("A", (), {"pr": 7, "arquivo": arquivo})
    assert revisor.cmd_veredito(args, gh=gh_registra) == 1
    assert not any(c[:2] == ("pr", "comment") for c in chamadas)


# ── Chave do DeepSeek: do ambiente ou de ~/.dsh/.credentials.yaml, só ao `dsh` ──

CHAVE_ARQ, CHAVE_ENV = "sk-arquivo-" + "1" * 20, "sk-ambiente-" + "2" * 20


@pytest.fixture
def cenario(tmp_path, monkeypatch):
    """HOME falso com credencial e CLIs falsos que gravam o próprio ambiente fora da cópia."""
    home = tmp_path / "home"
    (home / ".dsh").mkdir(parents=True)
    (home / ".dsh" / ".credentials.yaml").write_text(
        f"other:\n  X: nope\nrefs:\n  DEEPSEEK_API_KEY: '{CHAVE_ARQ}'\n", encoding="utf-8")
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for nome in ("dsh", "codex", "claude"):
        f = bin_ / nome
        f.write_text(f"#!/bin/sh\nprintf '%s' \"$DEEPSEEK_API_KEY\" > '{tmp_path}/{nome}.chave'\necho '{{}}'\n")
        f.chmod(0o755)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", f"{bin_}:" + os.environ["PATH"])
    monkeypatch.setenv("CLAUDE_CODE_EXECPATH", str(bin_ / "claude"))  # a sessão real tem o seu: o teste nunca o chama
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setattr(revisor, "DSH", str(bin_ / "dsh"))
    monkeypatch.setattr(revisor, "CODEX", str(bin_ / "codex"))
    sandbox = bin_ / "sandbox-exec"  # passa adiante e guarda os argumentos; o real tem teste próprio
    sandbox.write_text(f"#!/bin/sh\necho \"$@\" > '{tmp_path}/sandbox.args'\nshift 2\nexec \"$@\"\n")
    sandbox.chmod(0o755)
    monkeypatch.setattr(revisor, "SANDBOX", str(sandbox))
    copia = tmp_path / "copia"
    (copia / ".revisor").mkdir(parents=True)
    return tmp_path, copia


def chave_vista(base: Path, nome: str) -> str:
    return (base / f"{nome}.chave").read_text()


def test_a_chave_do_arquivo_chega_so_ao_dsh(cenario, capsys):
    base, copia = cenario
    for nome in ("deepseek", "codex", "opus"):
        try:
            revisor.chamar_revisor(nome, copia, "pedido")
        except revisor.Indisponivel:
            pass
    assert chave_vista(base, "dsh") == CHAVE_ARQ
    assert chave_vista(base, "codex") == "" and chave_vista(base, "claude") == ""
    saida = capsys.readouterr()
    assert CHAVE_ARQ not in saida.out + saida.err
    assert not any(CHAVE_ARQ in f.read_text(errors="ignore") for f in copia.rglob("*") if f.is_file())


def test_a_chave_do_ambiente_vence_a_do_arquivo(cenario, monkeypatch):
    base, copia = cenario
    monkeypatch.setenv("DEEPSEEK_API_KEY", CHAVE_ENV)
    revisor.chamar_revisor("deepseek", copia, "pedido")
    assert chave_vista(base, "dsh") == CHAVE_ENV


def test_aspas_duplas_sao_removidas(cenario):
    (Path.home() / ".dsh" / ".credentials.yaml").write_text(f'refs:\n  DEEPSEEK_API_KEY: "{CHAVE_ARQ}"\n')
    assert revisor.chave_deepseek() == CHAVE_ARQ


def test_sem_chave_diz_onde_procurou_sem_valor(cenario):
    base, copia = cenario
    (Path.home() / ".dsh" / ".credentials.yaml").unlink()
    with pytest.raises(revisor.Indisponivel) as exc:
        revisor.chamar_revisor("deepseek", copia, "pedido")
    assert "DEEPSEEK_API_KEY" in str(exc.value) and ".credentials.yaml" in str(exc.value)
    assert not (base / "dsh.chave").exists()


@pytest.mark.usefixtures("na_copia_guardada")
def test_sem_chave_o_rodar_cai_para_a_reserva_e_diz(cenario, monkeypatch, capsys):
    base, _ = cenario
    sem_git()
    (Path.home() / ".dsh" / ".credentials.yaml").unlink()
    head = _git(revisor.ROOT, "rev-parse", "HEAD")
    arvore = _git(revisor.ROOT, "rev-parse", "HEAD^{tree}")
    info = json.dumps({"headRefOid": head, "baseRefOid": head, "title": "t", "body": ""})
    monkeypatch.setattr(revisor, "gh", lambda *a: info)
    monkeypatch.setattr(revisor, "SAIDA", base / "saida")
    spec = base / "spec.md"
    spec.write_text("spec")
    chamados = []
    original = revisor.chamar_revisor

    def chamar(nome, copia, texto, medidas=None):
        chamados.append(nome)
        if nome == "deepseek":
            return original(nome, copia, texto, medidas)  # sem chave: levanta antes de chamar o dsh
        return json.dumps({**EXEMPLO, "pr": 7, "arvore": arvore, "revisor": nome, "veredito": "APROVA", "achados": []})

    monkeypatch.setattr(revisor, "chamar_revisor", chamar)
    args = type("A", (), {"pr": 7, "revisor": "deepseek", "spec": spec, "sem_publicar": True})
    assert revisor.cmd_rodar(args) == 0
    assert chamados == ["deepseek", "codex"] and not (base / "dsh.chave").exists()
    assert "⚠️ deepseek fora: deepseek: sem DEEPSEEK_API_KEY" in capsys.readouterr().err


def test_a_chave_que_o_dsh_ecoar_na_resposta_e_apagada(cenario):
    base, copia = cenario
    Path(revisor.DSH).write_text('#!/bin/sh\necho "{\\"eco\\": \\"$DEEPSEEK_API_KEY\\"}"\n')
    resposta = revisor.chamar_revisor("deepseek", copia, "pedido")
    assert CHAVE_ARQ not in resposta and "***" in resposta


def test_a_chave_no_fim_de_um_stderr_longo_nao_vaza_nem_o_prefixo(cenario):
    base, copia = cenario
    cheio = 400 - len(CHAVE_ARQ) // 2  # o corte de 400 cai no meio da chave
    Path(revisor.DSH).write_text(f'#!/bin/sh\nprintf "%0{cheio}d%s" 0 "$DEEPSEEK_API_KEY" >&2\nexit 1\n')
    with pytest.raises(revisor.Indisponivel) as exc:
        revisor.chamar_revisor("deepseek", copia, "pedido")
    assert CHAVE_ARQ[:8] not in str(exc.value)


def test_o_motivo_no_fim_de_um_stderr_longo_aparece(cenario):  # DEV-2026-168
    base, copia = cenario
    Path(revisor.DSH).write_text('#!/bin/sh\nfor i in $(seq 60); do echo "aviso $i" >&2; done\necho "MOTIVO: sem saldo" >&2\nexit 1\n')
    with pytest.raises(revisor.Indisponivel, match="MOTIVO: sem saldo"):
        revisor.chamar_revisor("deepseek", copia, "pedido")


def test_comentario_e_aspas_na_linha_da_chave_nao_entram_no_valor(cenario):
    arq = Path.home() / ".dsh" / ".credentials.yaml"
    for linha in (f"{CHAVE_ARQ}  # chave", f"'{CHAVE_ARQ}'  # chave", f'"{CHAVE_ARQ}"#x'):
        arq.write_text(f"refs:\n  DEEPSEEK_API_KEY: {linha}\n")
        assert revisor.chave_deepseek() == CHAVE_ARQ


# ── Modo às cegas (§8): árvore sem .git, nunca publica, saída própria ──


@pytest.fixture
def rodada(tmp_path, monkeypatch, na_copia_guardada):
    sem_git()
    head = _git(revisor.ROOT, "rev-parse", "HEAD")
    arvore = _git(revisor.ROOT, "rev-parse", "HEAD^{tree}")
    info = json.dumps({"headRefOid": head, "baseRefOid": head, "title": "t", "body": ""})
    monkeypatch.setattr(revisor, "gh", lambda *a: info)
    monkeypatch.setattr(revisor, "SAIDA", tmp_path / "padrao")
    spec = tmp_path / "spec.md"
    spec.write_text("spec")
    vistas = []

    def falso(nome, copia, texto, medidas=None):
        log = subprocess.run(["git", "log", "-1"], cwd=copia, capture_output=True, text=True)
        vistas.append({"copia": copia, "tem_git": (copia / ".git").exists(), "log_falhou": log.returncode != 0,
                       "diff": (copia / ".revisor" / "diff.patch").exists(), "spec": (copia / ".revisor" / "spec.md").exists()})
        return json.dumps({**EXEMPLO, "pr": 7, "arvore": arvore, "revisor": nome, "veredito": "APROVA", "achados": []})

    monkeypatch.setattr(revisor, "chamar_revisor", falso)
    return tmp_path, spec, vistas, arvore


def _args(spec, **extra):
    return type("A", (), {"pr": 7, "revisor": "opus", "spec": spec, "sem_publicar": False, **extra})


@pytest.mark.usefixtures("copia_nova")
def test_cego_a_copia_nao_tem_git_nem_historico_e_a_saida_vai_para_o_dir(rodada):
    base, spec, vistas, arvore = rodada
    assert revisor.cmd_rodar(_args(spec, cego=True, saida=base / "s")) == 0
    assert vistas[0]["tem_git"] is False and vistas[0]["log_falhou"] and vistas[0]["diff"] and vistas[0]["spec"]
    assert not vistas[0]["copia"].exists() and not (base / "padrao").exists()
    arquivo = base / "s" / f"7-{arvore[:12]}-opus.json"
    meta = json.loads(arquivo.with_suffix(".meta.json").read_text())
    assert arquivo.exists() and {"pr", "revisor", "segundos", "custo"} <= set(meta)
    assert meta["pr"] == 7 and meta["revisor"] == "opus" and meta["custo"] is None
    assert json.loads(arquivo.read_text())["revisor"] == "opus" + revisor.MARCA_CEGO


def test_cego_sem_saida_e_recusado_e_sem_cego_a_copia_tambem_nao_tem_git(rodada):
    base, spec, vistas, arvore = rodada
    assert revisor.cmd_rodar(_args(spec, cego=True)) == 2 and not vistas
    assert revisor.cmd_rodar(_args(spec, sem_publicar=True)) == 0
    assert not vistas[0]["tem_git"] and vistas[0]["log_falhou"]
    assert (base / "padrao" / f"7-{arvore[:12]}-opus.json").exists()
    assert json.loads((base / "padrao" / f"7-{arvore[:12]}-opus.meta.json").read_text())["caidos"] == []


def test_veredito_recusa_o_json_feito_as_cegas(rodada):
    base, spec, _, arvore = rodada
    assert revisor.cmd_rodar(_args(spec, cego=True, saida=base / "s")) == 0
    chamadas = []
    copiado = base / "so_o_json.json"  # sem o .meta.json ao lado: a marca está no próprio JSON
    copiado.write_text((base / "s" / f"7-{arvore[:12]}-opus.json").read_text())
    args = type("A", (), {"pr": 7, "arquivo": copiado})
    assert revisor.cmd_veredito(args, gh=lambda *a: chamadas.append(a)) == 1 and not chamadas


def test_opus_leva_o_custo_do_proprio_cli(cenario):
    base, copia = cenario
    (base / "bin" / "claude").write_text("#!/bin/sh\necho '{\"result\":\"{}\",\"total_cost_usd\":0.42}'\n")
    medidas: dict = {}
    revisor.chamar_revisor("opus", copia, "pedido", medidas)
    assert medidas["custo"] == 0.42


@pytest.mark.usefixtures("copia_nova")
def test_cego_com_tmpdir_dentro_de_um_checkout_a_copia_nasce_fora_dele(rodada, monkeypatch):
    base, spec, vistas, _ = rodada
    dentro = base / "checkout" / ".revisor" / "tmp"
    dentro.mkdir(parents=True)
    _git(base / "checkout", "init", "-q")
    monkeypatch.setenv("TMPDIR", str(dentro))
    monkeypatch.setattr("tempfile.tempdir", None)
    assert revisor.cmd_rodar(_args(spec, cego=True, saida=base / "s")) == 0
    copia = vistas[0]["copia"]
    assert not str(copia).startswith(str(dentro)) and vistas[0]["log_falhou"]


# ── #4208: a cópia do HEAD se monta uma vez por módulo; quem observa a cópia pede a de verdade ──


def test_o_rodar_monta_a_copia_do_head_uma_vez_por_modulo(rodada):
    _, spec, _, _ = rodada
    assert revisor.cmd_rodar(_args(spec, sem_publicar=True)) == 0
    assert revisor.cmd_rodar(_args(spec, sem_publicar=True)) == 0
    assert revisor.na_copia.montagens.count(_git(revisor.ROOT, "rev-parse", "HEAD")) == 1


@pytest.mark.usefixtures("copia_nova")
def test_com_copia_nova_o_rodar_monta_e_apaga_a_propria(rodada):
    _, spec, vistas, _ = rodada
    assert not hasattr(revisor.na_copia, "montagens")
    assert revisor.cmd_rodar(_args(spec, sem_publicar=True)) == 0
    assert not vistas[0]["copia"].exists()


def test_as_marcas_da_copia_estao_nos_testes_certos():
    def pedidas(teste) -> set[str]:
        return {a for m in getattr(teste, "pytestmark", []) if m.name == "usefixtures" for a in m.args}

    for teste in (test_cego_a_copia_nao_tem_git_nem_historico_e_a_saida_vai_para_o_dir,
                  test_cego_com_tmpdir_dentro_de_um_checkout_a_copia_nasce_fora_dele):
        assert "copia_nova" in pedidas(teste), teste.__name__
    for teste in (test_sem_chave_o_rodar_cai_para_a_reserva_e_diz, test_publicacao_unica_olha_so_a_arvore_exata_do_head,
                  test_achado_da_maquina_publica_REPROVA_inteiro_pelo_rodar):
        assert "na_copia_guardada" in pedidas(teste), teste.__name__


def test_cego_indisponivel_nao_cai_para_a_reserva_e_so_grava_o_meta(rodada, monkeypatch):
    base, spec, vistas, arvore = rodada
    chamados = []

    def fora(nome, copia, texto, medidas=None):
        chamados.append(nome)
        raise revisor.Indisponivel("deepseek: sem chave")

    monkeypatch.setattr(revisor, "chamar_revisor", fora)
    assert revisor.cmd_rodar(_args(spec, revisor="deepseek", cego=True, saida=base / "s")) == 2
    assert chamados == ["deepseek"]
    assert [f.name for f in (base / "s").iterdir()] == [f"7-{arvore[:12]}-deepseek.meta.json"]
    meta = json.loads((base / "s" / f"7-{arvore[:12]}-deepseek.meta.json").read_text())
    assert meta["indisponivel"] == "deepseek: sem chave" and meta["revisor"] == "deepseek"
    chamados.clear()
    assert revisor.cmd_rodar(_args(spec, revisor="deepseek", sem_publicar=True)) == 3
    assert chamados == ["deepseek", "codex", "opus"]  # sem --cego a cadeia segue valendo


def test_codex_sempre_leva_skip_git_repo_check(cenario):
    base, copia = cenario  # a cópia nunca tem `.git`: sem isso o codex recusa rodar
    Path(revisor.CODEX).write_text(f"#!/bin/sh\necho \"$@\" > '{base}/codex.args'\necho '{{}}'\n")
    revisor.chamar_revisor("codex", copia, "pedido")
    assert "--skip-git-repo-check" in (base / "codex.args").read_text()
    assert f"--output-schema {copia}/" in (base / "codex.args").read_text()  # o checkout é ilegível no sandbox


# ── Revisor seguro (§8): ambiente mínimo, cópia sem `.git` e leitura restrita ──


def test_o_ambiente_dos_revisores_e_so_o_minimo(cenario, monkeypatch):
    base, copia = cenario
    monkeypatch.setenv("SEGREDO_DE_TESTE", "nao-pode-sair")
    vistos, original = {}, revisor.run

    def registra(cmd, **kw):
        nome = next((n for n, b in (("deepseek", revisor.DSH), ("codex", revisor.CODEX), ("opus", str(base / "bin" / "claude"))) if b in cmd), None)
        vistos.update({nome: kw["env"]} if nome else {})  # o git e o getconf do perfil também passam aqui
        return original(cmd, **kw)

    monkeypatch.setattr(revisor, "run", registra)
    for nome in ("deepseek", "codex", "opus"):
        revisor.chamar_revisor(nome, copia, "pedido")
    minimo = {"PATH", "HOME", "LANG", "TMPDIR", *revisor.npm_da_copia(copia)}  # o npm grava na cópia, sem baixar (#4532)
    assert set(vistos["deepseek"]) == minimo | {"DEEPSEEK_API_KEY"} and set(vistos["codex"]) == minimo
    assert set(vistos["opus"]) == minimo | {"USER"}
    assert all(env["TMPDIR"] == str(copia / ".revisor" / "tmp") for env in vistos.values())
    assert all(Path(env["npm_config_cache"]).is_relative_to(copia) for env in vistos.values())


def test_o_opus_recebe_o_user_mesmo_sem_ele_no_ambiente(cenario, monkeypatch):
    import getpass
    base, copia = cenario
    for var in ("USER", "LOGNAME"):
        monkeypatch.delenv(var, raising=False)
    vistos, original = [], revisor.run
    monkeypatch.setattr(revisor, "run", lambda cmd, **kw: (vistos.append(kw["env"]), original(cmd, **kw))[1])
    revisor.chamar_revisor("opus", copia, "pedido")
    assert [env["USER"] for env in vistos if "USER" in env] == [getpass.getuser()]


def test_o_cli_do_opus_e_o_da_sessao_se_executavel_senao_o_claude_do_path(cenario, monkeypatch):
    base, copia = cenario
    comandos, original = [], revisor.run
    monkeypatch.setattr(revisor, "run", lambda cmd, **kw: (comandos.append(cmd), original(cmd, **kw))[1])
    revisor.chamar_revisor("opus", copia, "pedido")
    assert comandos[-1][0] == str(base / "bin" / "claude")
    sem_permissao = base / "sem-permissao"
    sem_permissao.write_text("#!/bin/sh\n")
    sem_permissao.chmod(0o644)
    for execpath in (None, str(base / "nao-existe"), str(sem_permissao), str(base)):
        monkeypatch.delenv("CLAUDE_CODE_EXECPATH") if execpath is None else monkeypatch.setenv("CLAUDE_CODE_EXECPATH", execpath)
        revisor.chamar_revisor("opus", copia, "pedido")
        assert comandos[-1][0] == "claude", execpath


def test_o_cli_da_sessao_relativo_vira_absoluto_porque_o_opus_roda_na_copia(cenario, monkeypatch):
    base, copia = cenario
    monkeypatch.chdir(base)
    monkeypatch.setenv("CLAUDE_CODE_EXECPATH", "bin/claude")
    assert revisor.cli_do_claude() == str(base / "bin" / "claude")
    revisor.chamar_revisor("opus", copia, "pedido")  # cwd=copia: o relativo não existiria lá


def _claude_que_cai(base: Path, stdout: str, stderr: str) -> None:
    (base / "saida.txt").write_text(stdout)
    (base / "erro.txt").write_text(stderr)
    f = base / "bin" / "claude"
    f.write_text(f"#!/bin/sh\ncat '{base}/erro.txt' >&2\ncat '{base}/saida.txt'\nexit 1\n")


def test_o_motivo_do_opus_e_o_result_do_envelope_e_sem_segredo(cenario, monkeypatch):
    base, copia = cenario
    segredo = "sk-ant-oat01-" + "a1B2c3" * 5
    envelope = {"is_error": True, "result": f"API Error: 400 Claude Code 2.1.207 does not support this model; version 2.1.280 or newer is required. {segredo}"}
    _claude_que_cai(base, json.dumps(envelope), "Warning: folder not trusted\n")
    with pytest.raises(revisor.Indisponivel) as exc:
        revisor.chamar_revisor("opus", copia, "pedido")
    motivo = str(exc.value)
    assert "or newer is required" in motivo and "not trusted" not in motivo and revisor.causa_do_motivo(motivo) == "ausente"
    chamadas = []
    monkeypatch.setattr(revisor, "gh", lambda *a: chamadas.append(a) or "[]")
    revisor.avisar_dono("opus", motivo, 7, "a" * 40)
    corpo = _valor(_da_issue(chamadas, "create")[0], "--body")
    assert segredo not in corpo and "or newer is required" in corpo and f"Ação: {revisor.ACOES[('opus', 'ausente')]}" in corpo


def test_sem_result_no_stdout_o_motivo_segue_o_stderr(cenario):
    base, copia = cenario
    for stdout in ("", "não é JSON", "{}", '{"result": null}', '{"result": ""}', "[1]", '"x"'):
        _claude_que_cai(base, stdout, "Warning: folder not trusted\nnot logged in\n")
        with pytest.raises(revisor.Indisponivel) as exc:
            revisor.chamar_revisor("opus", copia, "pedido")
        assert "not logged in" in str(exc.value), stdout


def test_os_externos_rodam_sob_o_sandbox_e_sem_ele_nao_rodam(cenario, monkeypatch):
    base, copia = cenario
    sandbox = revisor.SANDBOX
    for nome, cli in (("deepseek", "dsh"), ("codex", "codex")):
        revisor.chamar_revisor(nome, copia, "pedido")
        assert (base / "sandbox.args").read_text().startswith(f"-f {copia / '.revisor' / 'perfil.sb'} ")
        (base / "sandbox.args").unlink()
        (base / f"{cli}.chave").unlink()
        monkeypatch.setattr(revisor, "SANDBOX", str(base / "nao-existe"))
        with pytest.raises(revisor.Indisponivel, match="leitura restrita"):
            revisor.chamar_revisor(nome, copia, "pedido")
        assert not (base / f"{cli}.chave").exists()  # nem chegou a rodar
        monkeypatch.setattr(revisor, "SANDBOX", sandbox)


def test_a_copia_nao_tem_git_e_nada_nela_volta_ao_checkout():
    sem_git()

    def olha(copia: Path, principal: Path = revisor.checkouts()[0]) -> bool:
        assert not list(copia.rglob(".git")) and (copia / "scripts" / "revisor.py").exists()
        limpo = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        assert subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=copia, capture_output=True, env=limpo).returncode
        return all(not f.resolve().is_relative_to(principal) for f in copia.rglob("*"))

    assert revisor.na_copia(revisor.ROOT, _git(revisor.ROOT, "rev-parse", "HEAD"), olha) is True


@pytest.mark.skipif(not Path(revisor.SANDBOX).exists(), reason=f"sem {revisor.SANDBOX}: o sandbox real é o do macOS")
def test_sob_o_sandbox_le_a_copia_e_nao_le_env_de_fora_nem_o_checkout(tmp_path, monkeypatch):
    (tmp_path / "real.sb").write_text(revisor.perfil_sandbox(tmp_path / "copia", ".dsh"))
    monkeypatch.setenv("HOME", str(tmp_path / "casa"))
    _git(tmp_path, "init", "-q", "principal")
    for arq in ("principal/CLAUDE.md", "principal/.venv/pacote.py", "principal/.venv/.env", ".env", ".env.d/token",
                "copia/arquivo.txt", "copia/.env", "casa/.ssh/id", "casa/.codex/auth.json", "casa/.dsh/storages/s.json",
                "casa/.dsh/sessions/s.jsonl", "casa/.dsh/.credentials.yaml", "casa/.dsh/profiles/headless/cordis.patch.yml"):
        (tmp_path / arq).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / arq).write_text("x\n")
    (tmp_path / "falso.sb").write_text(revisor.perfil_sandbox(tmp_path / "copia", ".dsh", root=tmp_path / "principal"))

    def sob(comando: str, perfil: str = "falso") -> int:
        return subprocess.run([revisor.SANDBOX, "-f", str(tmp_path / f"{perfil}.sb"), "/bin/sh", "-c", comando],
                              cwd=tmp_path, capture_output=True).returncode

    for lido in ("copia/arquivo.txt", "copia/.env", "principal/.venv/pacote.py", "casa/.dsh/storages/s.json"):
        assert sob(f"cat {tmp_path}/{lido}") == 0, lido
    for negado in ("principal/CLAUDE.md", "principal/.venv/.env", ".env", ".env.d/token", "casa/.ssh/id",
                   "casa/.codex/auth.json", "casa/.dsh/sessions/s.jsonl", "casa/.dsh/.credentials.yaml"):
        assert sob(f"cat {tmp_path}/{negado}") != 0, negado
    for gravado in ("copia/novo.txt", "casa/.dsh/storages/s.json", f"casa/.dsh/sessions/-{str(tmp_path.resolve()).replace('/', '-')}-copia--/s"):
        assert sob(f"mkdir -p $(dirname {tmp_path}/{gravado}) && echo x >> {tmp_path}/{gravado}") == 0, gravado
    for negado in ("fora.txt", "casa/.dsh/profiles/headless/cordis.patch.yml"):  # config roda fora do sandbox depois
        assert sob(f"echo x >> {tmp_path}/{negado}") != 0, negado
    assert sob(f"stat {tmp_path}/principal") == 0 and sob(f"ls {tmp_path}/principal") != 0
    assert sob(f"cat {revisor.ROOT}/CLAUDE.md", perfil="real") != 0


# ── I5b: o aceite pendente medido pelo script, antes do modelo e isolado ──

PEND = "t/pendente_test_x.py"


def test_pendentes_saem_da_regra_unica_e_so_da_tarefa_de_aceite_citada(tmp_path):
    for ident, aceite, *tarefas in (("DEV-2026-170", ["t/test_x.py"], ("execucao", ["t/**"])), (
            "DEV-2026-171", ["t/test_a.py", "t/test_b.py"], ("aceite", ["t/pendente_test_a.py"]),
            ("aceite", ["t/pendente_test_b.py"]), ("execucao", ["t/**"]))):
        dado = {"id": ident, "tipo": "frente", "estado": "ABERTA", "aceite": aceite,
                "tarefas": [{"n": n, "papel": p, "modelo": "s", "pode_tocar": t} for n, (p, t) in enumerate(tarefas, 1)]}
        for arq, texto in ((f"docs/frentes/{ident}.md", f"---\n{json.dumps(dado)}\n---\n"),
                           (f"docs/coordination/commitments/{ident}.json", "{}")):
            (tmp_path / arq).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / arq).write_text(texto, encoding="utf-8")
    assert revisor.pendentes_do_pr(tmp_path, "Compromisso: DEV-2026-171\nTarefa: 2\n") == ["t/pendente_test_b.py"]
    assert revisor.pendentes_do_pr(tmp_path, "Compromisso: DEV-2026-170, DEV-2026-171\nTarefa: 1\n") is None  # 1ª: execução
    assert revisor.pendentes_do_pr(tmp_path, "Compromisso: DEV-2026-171\nTarefa: 3\n") is None  # PR de execução não mede
    assert revisor.pendentes_do_pr(tmp_path, "Compromisso: DEV-2026-165\n") is None  # sem frente nem tarefa
    for corpo in ("Compromisso: DEV-2026-171\nTarefa: 9\n", "Compromisso: DEV-2026-171\n", "Tarefa: 1\n"):
        with pytest.raises(revisor.Indisponivel, match="não se determinam"):
            revisor.pendentes_do_pr(tmp_path, corpo)


@pytest.fixture
def pytest_falso(tmp_path, monkeypatch):  # a cópia tem uma `.venv` que não pode ser usada
    raiz, copia = tmp_path / "raiz", tmp_path / "pasta" / "copia"
    for arq in (raiz / ".venv/bin/python", copia / ".venv/bin/python", copia / PEND, tmp_path / "sandbox-exec"):
        arq.parent.mkdir(parents=True, exist_ok=True)
        arq.write_text("")
    monkeypatch.setattr(revisor, "checkouts", lambda root=None: [raiz])
    monkeypatch.setattr(revisor, "SANDBOX", str(tmp_path / "sandbox-exec"))
    monkeypatch.setattr(revisor, "irmao_no_main", lambda pendente, base: "t/test_irmao.py")
    monkeypatch.setattr(revisor, "pythonpath_da_copia", lambda c, perfil, env: f"{c}:{c}/packages/doorman")
    monkeypatch.setattr(revisor, "perfil_sandbox", lambda c, estado: f"perfil {estado}")
    chamadas, saidas = [], {"t/test_irmao.py": (0, "")}

    def rodar(cmd, **kw):
        chamadas.append((cmd, kw))
        codigo, saida = saidas[cmd[-1]]
        if codigo == "timeout":
            raise subprocess.TimeoutExpired(cmd, kw["timeout"])
        return subprocess.CompletedProcess(cmd, codigo, saida, "")

    return copia, chamadas, saidas, rodar


def coleta(pendente: str, frame: str = "", proprio: bool = True) -> str:  # cabeçalho e frames: rootdir; resumo: cwd
    relativo = pendente.split("packages/doorman/")[-1]
    return (f"___ ERROR collecting {relativo} ___\n{frame}" + (f"{relativo}:1: in <module>\n" if proprio else "")
            + "    import nao_existe\nE   ModuleNotFoundError\n"
            f"=== short test summary info ===\nERROR {pendente}\n1 error in 0.1s\n")


def test_so_falha_do_proprio_pendente_prova_e_o_resto_e_achado_medido(pytest_falso):
    copia, _, saidas, rodar = pytest_falso
    amostras = [  # (código, saída, prova?)
        (1, f"=== short test summary info ===\nFAILED {PEND}::test_x - assert False\n1 failed in 0.1s", True), (2, coleta(PEND), True),
        (1, f"FAILED {PEND}::test_x\n=== short test summary info ===\nERROR {PEND}::test_x - RuntimeError\n1 error", False),
        (1, f"=== short test summary info ===\nERROR {PEND}::test_x - RuntimeError\n1 error\nFAILED {PEND}::test_x", False),
        (2, coleta(PEND, "t/conftest.py:3: in <module>\n"), False), (0, "1 passed", False), (5, "no tests ran", False),
        (2, coleta(PEND, "/v/site-packages/pytest_django/plugin.py:9: in x\n"), False), (1, "ImproperlyConfigured", False),
        (2, coleta(PEND, "/py/lib/python3.12/importlib/__init__.py:90: in import_module\n"), True),
        (2, coleta(PEND, "t/meu_plugin.py:7: in pytest_collect_file\n"), False), (2, coleta(PEND, proprio=False), False),
        (1, "FAILED t/outro.py::test_y - assert False", False), (2, "ERROR t/outro.py", False), (2, "ERROR collecting " + PEND, False),
    ]
    for codigo, saida, prova in amostras:
        saidas[PEND] = (codigo, saida)
        achados, resultado, _ = revisor.medir_pendentes(copia, [PEND], "base", rodar)
        assert (achados == []) is prova, (codigo, saida)
        assert prova or achados[0]["gravidade"] == "importante" and achados[0]["certeza"] == "CONFIRMADO"
        assert resultado.startswith(f"{PEND}: prova {'sim' if prova else 'não'}, motivo ")
        assert resultado.split("motivo ")[1].split(",")[0] in revisor.MOTIVOS


def test_ao_veredito_vai_so_prova_motivo_e_classe_e_a_saida_crua_fica_no_meta(pytest_falso, tmp_path):
    copia, _, saidas, rodar = pytest_falso
    publicados = set()
    for passaram in (0, 2, 7):  # contagens diferentes, o mesmo JSON publicado
        saidas[PEND] = (1, f"___ test_x ___\nE   AssertionError: MARCA-42\n{PEND}:4: AssertionError\n___ test_MARCA_42 ___\n"
                           f"{PEND}:9: MARCA42Error\n=== short test summary info ===\nFAILED {PEND}::test_x - MARCA-42\n2 failed, {passaram} passed")
        medicao = revisor.medir_pendentes(copia, [PEND], "base", rodar)
        publicados.add(json.dumps(revisor.com_medicao({**EXEMPLO, "achados": []}, medicao)))
    assert len(publicados) == 1 and medicao[1] == f"{PEND}: prova sim, motivo failed, falha outra"
    saidas[PEND] = (0, "MARCA-42 1 passed")  # o achado medido também não leva a saída
    nao_prova = revisor.medir_pendentes(copia, [PEND], "base", rodar)
    dado = revisor.com_medicao({**EXEMPLO, "achados": []}, nao_prova)
    assert "MARCA-42" not in json.dumps(revisor.com_medicao(dado, medicao)) and nao_prova[0]
    revisor.guardar_crua(tmp_path / "v.json", medicao)
    assert "MARCA-42" in json.loads((tmp_path / "v.meta.json").read_text())["saida_dos_pendentes"][PEND]


def test_o_controle_sobe_ao_ancestral_mais_proximo_e_sem_nenhum_e_revisor_fora(tmp_path):
    for arq in ("a/test_z.py", "a/b/test_y.py", "a/b/c/d/nada.py"):
        (tmp_path / arq).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / arq).write_text("")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "-c", "user.email=t@e", "-c", "user.name=t", "commit", "-qm", "base")
    assert revisor.irmao_no_main("a/b/c/d/pendente_test_x.py", "HEAD", tmp_path) == "a/b/test_y.py"
    assert revisor.irmao_no_main("a/pendente_test_x.py", "HEAD", tmp_path) == "a/test_z.py"
    with pytest.raises(revisor.Indisponivel, match="até a raiz"):
        revisor.irmao_no_main("x/pendente_test_x.py", "HEAD", tmp_path)


def test_a_medicao_roda_numa_copia_propria_do_head(tmp_path, monkeypatch):
    vistas = []
    monkeypatch.setattr(revisor, "pendentes_do_pr", lambda copia, corpo, rapidas=frozenset(): [PEND])
    monkeypatch.setattr(revisor, "na_copia", lambda root, head, f: vistas.append((root, head)) or f(tmp_path / "nova"))
    monkeypatch.setattr(revisor, "medir_pendentes", lambda copia, pendentes, base: (vistas.append(copia), [], "", {})[1:])
    assert revisor.medir_pr(tmp_path / "do_modelo", "Tarefa: 1", "h" * 40, "b") == ([], "", {})
    assert vistas == [(revisor.ROOT, "h" * 40), tmp_path / "nova"]  # nunca a cópia que o modelo revisa


def test_timeout_de_um_nao_impede_os_outros_e_o_de_pacote_casa_pelo_resumo(pytest_falso):
    copia, _, saidas, rodar = pytest_falso
    pacote = "packages/doorman/shopman/doorman/tests/pendente_test_d.py"
    (copia / pacote).parent.mkdir(parents=True)
    (copia / pacote).write_text("")
    saidas.update({PEND: ("timeout", ""), pacote: (2, coleta(pacote))})
    achados, resultado, _ = revisor.medir_pendentes(copia, [PEND, pacote, "t/pendente_test_sumiu.py"], "base", rodar)
    assert [a["arquivo"] for a in achados] == [PEND, "t/pendente_test_sumiu.py"]
    assert "timeout" in achados[0]["cenario"] and f"{pacote}: prova sim, motivo error_de_coleta" in resultado


def test_o_pytest_do_pendente_roda_isolado_com_o_python_da_raiz(pytest_falso, monkeypatch):
    copia, chamadas, saidas, rodar = pytest_falso
    for nome in ("GH_TOKEN", "GITHUB_TOKEN", "DATABASE_URL", "REDIS_URL", "DEEPSEEK_API_KEY", "PYTHONPATH"):
        monkeypatch.setenv(nome, "segredo")
    saidas[PEND] = (1, f"FAILED {PEND}::test_x")
    revisor.medir_pendentes(copia, [PEND], "base", rodar)
    (controle, kw_c), (cmd, kw), (_, kw_ci) = chamadas  # a segunda rodada do pendente é sob o ambiente da CI
    assert set(kw_ci["env"]) - set(kw["env"]) == set(revisor.CI)
    assert controle[-3:] == ["--collect-only", "-q", "t/test_irmao.py"] and kw_c["env"] == kw["env"]
    assert cmd[:3] == [revisor.SANDBOX, "-f", str(copia.parent / "pendente.sb")] and kw["cwd"] == copia
    assert cmd[3:] == [str(revisor.checkouts()[0] / ".venv/bin/python"), "-m", "pytest", "-p", "no:cacheprovider", "-rfE", "-q", PEND]
    assert set(kw["env"]) == {"PATH", "HOME", "LANG", "TMPDIR", "PYTHONPATH"} and "segredo" not in kw["env"].values()
    assert kw["env"]["HOME"].startswith(str(copia)) and kw["env"]["PYTHONPATH"] == f"{copia}:{copia}/packages/doorman"
    assert (copia.parent / "pendente.sb").read_text() == "perfil None"  # fora da cópia: o PR não o reescreve


def test_controle_que_falha_e_venv_ausente_sao_revisor_fora(pytest_falso, tmp_path):
    copia, chamadas, saidas, rodar = pytest_falso
    saidas["t/test_irmao.py"] = (4, "ImportError while loading conftest")
    with pytest.raises(revisor.Indisponivel, match="rodada de controle"):
        revisor.medir_pendentes(copia, [PEND], "base", rodar)
    assert len(chamadas) == 1  # o pendente nem rodou
    (tmp_path / "raiz/.venv/bin/python").unlink()
    with pytest.raises(revisor.Indisponivel, match="não se mede"):
        revisor.medir_pendentes(copia, [PEND], "base", rodar)


@pytest.mark.skipif(not Path(revisor.SANDBOX).exists(), reason=f"sem {revisor.SANDBOX}: o sandbox real é o do macOS")
def test_sob_o_perfil_do_pendente_nao_ha_rede_nem_casa_e_o_pythonpath_vem_do_makefile_do_head(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "casa"))
    for arq in ("casa/qualquer", "copia/a.txt", "fora.txt"):
        (tmp_path / arq).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / arq).write_text("x\n")
    (tmp_path / "p.sb").write_text(perfil := revisor.perfil_sandbox(tmp_path / "copia", None))
    assert '(subpath "/opt/homebrew")' not in perfil and '(subpath "/private/var/db")' not in perfil

    def sob(comando: str) -> int:
        return subprocess.run([revisor.SANDBOX, "-f", str(tmp_path / "p.sb"), "/bin/sh", "-c", comando], cwd=tmp_path / "copia", capture_output=True).returncode

    assert sob(f"cat {tmp_path}/copia/a.txt") == 0 and sob(f"cat {tmp_path}/casa/qualquer") != 0
    assert sob(f"cat {tmp_path}/fora.txt") != 0 and sob(f"{revisor.checkouts()[0]}/.venv/bin/python -c 'import sqlite3, ssl, decimal, lzma, hashlib'") == 0
    assert sob("ls /opt/homebrew/etc /opt/homebrew/var") != 0
    lib = next(x.split('"')[1] for x in revisor.leitura_do_python(revisor.checkouts()[0] / ".venv/bin/python") if x.startswith("(literal"))
    assert sob(f"cat {lib} > /dev/null") == 0 and sob(f"ls {Path(lib).parent}") != 0  # da biblioteca, só o arquivo
    assert sob("/usr/bin/curl -s --max-time 3 http://1.1.1.1") != 0
    assert sob("cat /etc/hosts") != 0 and sob('touch "$(/usr/bin/getconf DARWIN_USER_CACHE_DIR)pendente"') != 0
    texto = (revisor.ROOT / "Makefile").read_text(encoding="utf-8")
    linha = next(x for x in texto.splitlines() if x.startswith("SHOPMAN_PYTHONPATH :="))
    (tmp_path / "copia/Makefile").write_text(texto.replace(linha, linha + ":$(CURDIR)/novo"))  # o head muda a lista
    esperado = (linha.split(":=", 1)[1].strip() + ":$(CURDIR)/novo").replace("$(CURDIR)", str((tmp_path / "copia").resolve()))
    assert revisor.pythonpath_da_copia(tmp_path / "copia", tmp_path / "p.sb", revisor.ambiente_minimo(tmp_path)) == esperado


def test_a_medicao_vem_antes_do_modelo_e_as_cegas_so_vai_ao_meta(rodada, monkeypatch):
    base, spec, vistas, arvore = rodada
    ordem = []
    medido = ([revisor.achado_medido(PEND, "saida_0")], f"{PEND}: saída 0", {PEND: "cru"})
    monkeypatch.setattr(revisor, "medir_pr", lambda copia, corpo, head, base_, fichas=None, rapidas=frozenset(): ordem.append("medir") or medido)
    chamar = revisor.chamar_revisor
    monkeypatch.setattr(revisor, "chamar_revisor", lambda *a, **k: ordem.append("modelo") or chamar(*a, **k))
    assert revisor.cmd_rodar(_args(spec, sem_publicar=True)) == 1 and ordem == ["medir", "modelo"]
    dado = json.loads((base / "padrao" / f"7-{arvore[:12]}-opus.json").read_text())
    assert dado["achados"][0]["arquivo"] == PEND and f"{PEND}: saída 0" in dado["aceite_rodado"]["resultado"]
    assert revisor.cmd_rodar(_args(spec, cego=True, saida=base / "s")) == 0
    arquivo = base / "s" / f"7-{arvore[:12]}-opus.json"
    assert json.loads(arquivo.read_text())["achados"] == []
    assert json.loads(arquivo.with_suffix(".meta.json").read_text())["medicao"]["resultado"] == medido[1]
    monkeypatch.setattr(revisor, "medir_pr", lambda *a: (_ for _ in ()).throw(revisor.Indisponivel("indeterminável")))
    assert revisor.cmd_rodar(_args(spec, sem_publicar=True)) == 2
    assert revisor.cmd_rodar(_args(None, sem_publicar=True)) == 2  # sem --spec e sem frente no corpo: revisor fora
    medidos = [{**EXEMPLO["achados"][0], "arquivo": PEND}] * 3  # o teto vale com os medidos na frente
    dado = revisor.com_medicao({**EXEMPLO, "achados": EXEMPLO["achados"] * 15}, (medidos, "x", {}))
    assert len(dado["achados"]) == 15 and dado["achados"][:3] == medidos and revisor.validar(dado) == []


def test_veredito_a_mao_em_pr_de_aceite_mede_e_soma_antes_de_publicar(tmp_path, monkeypatch):
    arquivo = tmp_path / "v.json"
    arquivo.write_text(json.dumps({**EXEMPLO, "pr": 7, "veredito": "APROVA", "achados": []}))
    publicado = []

    def gh(*args):
        if args[:2] == ("pr", "view"):
            return json.dumps({"headRefOid": "h" * 40, "baseRefOid": "b" * 40, "body": "Compromisso: DEV-2026-171\n"})
        if args[-2:] == ("--jq", ".commit.tree.sha"):
            return ARVORE
        if args[0] == "api" and "-X" not in args:
            return "{}"  # os statuses: nenhum
        publicado.append(args)
        return ""

    monkeypatch.setattr(revisor, "no_repositorio", lambda *a: None)
    monkeypatch.setattr(revisor, "fichas_mudadas", lambda *a: {})
    monkeypatch.setattr(revisor, "na_copia", lambda root, head, f: ([revisor.achado_medido(PEND, "saida_0")], "medido", {}))
    assert revisor.cmd_veredito(type("A", (), {"pr": 7, "arquivo": arquivo}), gh=gh) == 0
    assert PEND in publicado[0][-1] and "state=failure" in publicado[1]
    monkeypatch.setattr(revisor, "na_copia", lambda *a: (_ for _ in ()).throw(revisor.Indisponivel("controle")))
    assert revisor.cmd_veredito(type("A", (), {"pr": 7, "arquivo": arquivo}), gh=gh) == 2 and len(publicado) == 3
    assert "state=failure" in publicado[2] and any("sem veredito" in p and "controle" in p for p in publicado[2])  # #5262: o erro, sem comentário


# ── Cadeia de reserva (DEV-2026-182): quem cai passa ao próximo da `ordem`; todos fora, revisão interina ──


def _caem(monkeypatch, fora: set[str]) -> list[str]:
    """Dublê de `revisar`: levanta `Indisponivel` para quem está em `fora` e aprova pelos outros."""
    chamados, original = [], revisor.revisar

    def revisar(nome, copia, ordem, pr, arvore, medidas=None):
        chamados.append(nome)
        if nome in fora:
            raise revisor.Indisponivel(f"{nome} saiu com 1: sem saldo")
        return original(nome, copia, ordem, pr, arvore, medidas)

    monkeypatch.setattr(revisor, "revisar", revisar)
    return chamados


def test_o_primeiro_cai_e_o_segundo_revisa(rodada, monkeypatch, capsys):
    base, spec, _, arvore = rodada
    chamados = _caem(monkeypatch, {"deepseek"})
    assert revisor.cmd_rodar(_args(spec, revisor=None, sem_publicar=True)) == 0
    assert chamados == ["deepseek", "codex"]
    assert "⚠️ deepseek fora: deepseek saiu com 1: sem saldo" in capsys.readouterr().err
    arquivo = base / "padrao" / f"7-{arvore[:12]}-codex.json"
    assert json.loads(arquivo.read_text())["revisor"] == "codex (caídos: deepseek)"
    meta = json.loads(arquivo.with_suffix(".meta.json").read_text())
    assert meta["revisor"] == "codex" and meta["caidos"] == ["deepseek"]


def test_os_dois_primeiros_caem_e_o_terceiro_revisa(rodada, monkeypatch):
    base, spec, _, arvore = rodada
    chamados = _caem(monkeypatch, {"deepseek", "codex"})
    assert revisor.cmd_rodar(_args(spec, revisor=None, sem_publicar=True)) == 0
    assert chamados == ["deepseek", "codex", "opus"]
    meta = json.loads((base / "padrao" / f"7-{arvore[:12]}-opus.meta.json").read_text())
    assert meta["caidos"] == ["deepseek", "codex"]


def test_todos_caem_sai_3_e_grava_o_pedido_interino(rodada, monkeypatch, capsys):
    base, spec, _, arvore = rodada
    chamados = _caem(monkeypatch, set(revisor.REVISORES))
    assert revisor.cmd_rodar(_args(spec, revisor=None, sem_publicar=True)) == 3
    assert chamados == ["deepseek", "codex", "opus"]
    pedido = json.loads((base / "padrao" / f"7-{arvore[:12]}-interino.json").read_text())
    assert pedido["pr"] == 7 and pedido["arvore"] == arvore and pedido["caidos"] == ["deepseek", "codex", "opus"]
    assert Path(pedido["spec_path"]).read_text() == "spec" and Path(pedido["diff_path"]).exists()
    err = capsys.readouterr().err
    assert "✗ todos os revisores fora (deepseek, codex, opus): revisão interina pelo Chefe" in err
    assert ".claude/agents/revisor.md" in err and "python3 scripts/revisor.py veredito --pr 7 --arquivo " in err
    assert not list((base / "padrao").glob(f"7-{arvore[:12]}-*.meta.json"))  # nenhum veredito de máquina


def test_o_veredito_interino_escrito_a_mao_se_publica_com_a_mesma_validacao(tmp_path):
    arquivo = tmp_path / "interino.json"
    interino = {**EXEMPLO, "pr": 7, "revisor": "interino-claude", "veredito": "APROVA", "achados": []}
    arquivo.write_text(json.dumps(interino))
    publicado = []

    def gh(*args):
        if args[:2] == ("pr", "view"):
            return json.dumps({"headRefOid": "h" * 40, "baseRefOid": "b" * 40, "body": ""})
        if args[-2:] == ("--jq", ".commit.tree.sha"):
            return ARVORE
        if args[0] == "api" and "-X" not in args:
            return "{}"  # os statuses: nenhum
        publicado.append(args)
        return ""

    args = type("A", (), {"pr": 7, "arquivo": arquivo})
    assert revisor.cmd_veredito(args, gh=gh, medir=False) == 0 and "interino-claude" in publicado[1][-1]
    arquivo.write_text(json.dumps({**interino, "veredito": "TALVEZ"}))  # fora do enum: recusado
    assert revisor.cmd_veredito(args, gh=gh, medir=False) == 1 and len(publicado) == 2


def test_cego_nao_cai_para_o_proximo_da_ordem(rodada, monkeypatch):
    base, spec, _, _ = rodada
    chamados = _caem(monkeypatch, {"deepseek"})
    assert revisor.cmd_rodar(_args(spec, revisor=None, cego=True, saida=base / "s")) == 2
    assert chamados == ["deepseek"] and not list((base / "s").glob("*interino*"))


def test_o_executor_nunca_revisa_o_proprio_pr_nem_como_reserva(rodada, monkeypatch):
    base, spec, _, arvore = rodada
    monkeypatch.setattr(revisor, "spec_do_pr", lambda copia, titulo, corpo, rapidas=frozenset(): ("spec", "codex"))
    chamados = _caem(monkeypatch, {"deepseek"})
    assert revisor.cmd_rodar(_args(None, revisor="codex", sem_publicar=True)) == 0
    assert chamados == ["deepseek", "opus"]
    chamados.clear()
    _caem(monkeypatch, set(revisor.REVISORES))
    assert revisor.cmd_rodar(_args(None, revisor=None, sem_publicar=True)) == 3
    assert json.loads((base / "padrao" / f"7-{arvore[:12]}-interino.json").read_text())["caidos"] == ["deepseek", "opus"]


def test_o_modelo_fixado_chega_ao_comando_de_cada_cli(cenario, monkeypatch):
    base, copia = cenario
    config = base / "revisor.json"
    config.write_text(json.dumps({"ordem": ["deepseek", "codex", "opus"],
                                  "modelos": {"deepseek": "ds-x", "codex": "cx-y", "opus": "op-z"}}))
    monkeypatch.setattr(revisor, "CONFIG", config)
    for nome, binario in (("dsh", revisor.DSH), ("codex", revisor.CODEX), ("claude", base / "bin" / "claude")):
        Path(binario).write_text(f"#!/bin/sh\necho \"$@\" > '{base}/{nome}.args'\necho '{{}}'\n")
    for nome in ("deepseek", "codex", "opus"):
        revisor.chamar_revisor(nome, copia, "pedido")
    dsh = (base / "dsh.args").read_text().split()
    patch = Path(dsh[dsh.index("--patch") + 1])
    assert dsh[:dsh.index("--patch")] == ["--profile", "headless"] and not patch.is_relative_to(copia)
    assert patch.read_text() == ("- id: agent-default-model\n  config:\n    provider: deepseek-official\n"
                                 '    model: "ds-x"\n')
    assert "exec -m cx-y " in (base / "codex.args").read_text()
    assert "-p --model op-z " in (base / "claude.args").read_text()


def test_a_configuracao_e_a_ordem_com_os_modelos_medidos():
    config = revisor.configuracao()
    assert set(config) == {"ordem", "auditor", "modelos"} and config["ordem"] == ["deepseek", "codex", "opus"]
    assert set(config["modelos"]) == set(revisor.REVISORES)


def test_ficha_so_na_copia_do_pr_nao_deixa_a_ordem_sem_a_constituicao(tmp_path, monkeypatch):
    """Achado do revisor (#4084): sem a lei em ROOT, a ordem não pode seguir sem a seção Constituição; o revisor
    fica indisponível (saída 2). A ficha que falta em ROOT já não pesa: o campo vem da fonte (#4265)."""
    copia, vazio = tmp_path / "copia", tmp_path / "main"
    (copia / "docs/frentes").mkdir(parents=True)
    vazio.mkdir()
    shutil.copytree(revisor.ROOT / "docs/coordination", copia / "docs/coordination")  # o ledger que a ficha exige
    ficha = (revisor.ROOT / "docs/frentes/DEV-2026-172.md").read_text(encoding="utf-8")  # fechada: a cópia reabre
    corpo = ficha.split("\n---\n", 1)[1]
    (copia / "docs/frentes/DEV-2026-172.md").write_text(
        f"---\n{json.dumps({**cabecalho(ficha), 'estado': 'ABERTA'}, ensure_ascii=False, indent=2)}\n---\n{corpo}",
        encoding="utf-8")
    monkeypatch.setattr(revisor, "ROOT", vazio)
    with pytest.raises(revisor.Indisponivel, match="^Constituição da ficha: "):
        revisor.lei_da_spec(None, "Compromisso: DEV-2026-172\nTarefa: 3\n", copia)


def test_o_revisor_sobe_no_checkout_parcial_da_guarda_da_fila(tmp_path):
    """O `checar` roda na CI só com os arquivos do `sparse-checkout` de queue-guard.yml: o `revisor.py` tem de
    importar nesse recorte (sem `scripts/brief.py`, por exemplo)."""
    workflow = (revisor.ROOT / ".github/workflows/queue-guard.yml").read_text(encoding="utf-8")
    bloco = workflow.split("sparse-checkout: |\n", 1)[1]
    caminhos = []
    for linha in bloco.splitlines():
        if not linha.startswith(" " * 12):
            break
        caminhos.append(linha.strip())
    assert "scripts/revisor.py" in caminhos
    for caminho in caminhos:
        origem = revisor.ROOT / caminho
        if origem.is_dir():
            shutil.copytree(origem, tmp_path / caminho)
        elif origem.exists():
            (tmp_path / caminho).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(origem, tmp_path / caminho)
    proc = subprocess.run([sys.executable, "scripts/revisor.py", "--help"], cwd=tmp_path, capture_output=True, text=True)
    assert proc.returncode == 0 and "ModuleNotFoundError" not in proc.stderr, proc.stderr


CHAMAR_REVISOR = revisor.chamar_revisor  # o de verdade: o fixture `rodada` o troca por um falso


def test_o_modelo_gravado_e_o_que_o_dsh_recebeu_mesmo_que_a_configuracao_mude(rodada, monkeypatch):
    """Achado da rodada do #4084: uma fonte só para o fato. A configuração devolve outro modelo a cada leitura;
    o veredito grava o que foi ao `--patch` do `dsh`, não o de uma leitura anterior."""
    base, spec, _, arvore = rodada
    monkeypatch.setattr(revisor, "chamar_revisor", CHAMAR_REVISOR)
    leituras = iter(f"modelo-{i}" for i in range(50))
    monkeypatch.setattr(revisor, "configuracao", lambda: {
        "ordem": ["deepseek", "codex", "opus"],
        "modelos": {"deepseek": next(leituras), "codex": "c", "opus": "o"}})
    verdict = json.dumps({**EXEMPLO, "pr": 7, "arvore": arvore, "revisor": "deepseek", "veredito": "APROVA", "achados": []})
    dsh = base / "dsh"
    dsh.write_text(f"#!/bin/sh\nfor a in \"$@\"; do [ \"$p\" = --patch ] && cp \"$a\" '{base}/patch'; p=\"$a\"; done\n"
                   f"cat > /dev/null\necho '{verdict}'\n")
    dsh.chmod(0o755)
    sandbox = base / "sandbox-exec"  # passa adiante, como o do `cenario`
    sandbox.write_text("#!/bin/sh\nshift 2\nexec \"$@\"\n")
    sandbox.chmod(0o755)
    monkeypatch.setattr(revisor, "DSH", str(dsh))
    monkeypatch.setattr(revisor, "SANDBOX", str(sandbox))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-teste-" + "4" * 20)
    assert revisor.cmd_rodar(_args(spec, revisor=None, sem_publicar=True)) == 0
    enviado = re.search(r'model: "(.*)"', (base / "patch").read_text(encoding="utf-8")).group(1)
    (arquivo,) = [a for a in (base / "padrao").glob("7-*.json") if not a.name.endswith(".meta.json")]
    assert json.loads(arquivo.read_text(encoding="utf-8")).get("modelo") == enviado


# ── DEV-2026-185 t4: bordas que a ficha entrega à tarefa (o resto está no aceite) ──

FICHA_T4 = "docs/frentes/DEV-2099-001.md"


def _commit_sobre(pai: str, arquivos: dict, tmp: Path) -> str:  # commit solto (sem ref); texto None apaga o arquivo
    env = {**os.environ, "GIT_INDEX_FILE": str(tmp / f"i{len(list(tmp.iterdir()))}"), "GIT_AUTHOR_NAME": "t",
           "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}

    def g(*a, entrada=None):
        return subprocess.run(["git", *a], cwd=revisor.ROOT, check=True, capture_output=True, text=True, env=env,
                              input=entrada).stdout.strip()

    g("read-tree", pai)
    for caminho, texto in arquivos.items():
        if texto is None:
            g("update-index", "--force-remove", caminho)
        else:
            g("update-index", "--add", "--cacheinfo", f"100644,{g('hash-object', '-w', '--stdin', entrada=texto)},{caminho}")
    return g("commit-tree", g("write-tree"), "-p", pai, "-m", "fixture t4")


def _gh_do_pr(head: str, base: str, files: list[str], statuses: list, posts: list | None = None):
    def gh(*a):
        a = [str(x) for x in a]
        if a[:2] == ["pr", "view"]:
            return json.dumps({"headRefOid": head, "baseRefOid": base, "title": "t", "body": "", "author": {"login": "pablo"},
                               "createdAt": "2026-12-05T09:00:00Z", "files": [{"path": f} for f in files]})
        if "--jq" in a:
            return _git(revisor.ROOT, "rev-parse", f"{head}^{{tree}}")
        if a[:2] == ["api", "graphql"]:  # nenhum force-push no PR: uma página sem evento (DEV-2026-246)
            return json.dumps([{"data": {"repository": {"pullRequest": {"timelineItems": {"nodes": []}}}}}])
        if "--slurp" in a:  # a lista inteira dos status do commit, paginada: uma página
            return json.dumps([statuses])
        if a[0] == "api" and "-X" not in a:
            return json.dumps({"statuses": statuses})
        if posts is not None:
            posts.append(a)
        return ""
    return gh


def _modelo_falso(monkeypatch, arvore: str, nomes: list, achados=()):
    def falso(nome, copia, texto, medidas=None):
        nomes.append(nome)
        return json.dumps({**EXEMPLO, "pr": 7, "arvore": arvore, "revisor": nome, "veredito": "APROVA", "achados": list(achados)})
    monkeypatch.setattr(revisor, "chamar_revisor", falso)


def _spec(tmp: Path) -> Path:
    (spec := tmp / "spec.md").write_text("spec")
    return spec


def test_ficha_apagada_entra_em_auditoria_so_pelo_modelo_e_a_t4_a_recusa(tmp_path, monkeypatch):
    sem_git()
    base = _commit_sobre(_git(revisor.ROOT, "rev-parse", "HEAD"), {FICHA_T4: "---\n{}\n---\n"}, tmp_path)
    head = _commit_sobre(base, {FICHA_T4: None}, tmp_path)
    gh, nomes = _gh_do_pr(head, base, [FICHA_T4], []), []
    monkeypatch.setattr(revisor, "gh", gh)
    monkeypatch.setattr(revisor, "SAIDA", tmp_path / "saida")
    _modelo_falso(monkeypatch, _git(revisor.ROOT, "rev-parse", f"{head}^{{tree}}"), nomes)
    assert revisor.cmd_rodar(_args(_spec(tmp_path), sem_publicar=True)) == 0
    assert nomes[0] == "codex"  # o auditor, não a `ordem` de sempre; sem provas a rodar
    assert revisor.t4(7, gh) is not None  # PR só de docs, mas ficha apagada: não é isento


def test_resposta_com_teste_e_sem_classe_e_recusada_e_com_o_par_vale(rodada, monkeypatch):
    _, spec, _, arvore = rodada
    achado = {**EXEMPLO["achados"][0], "gravidade": "menor", "classe": "defeito", "teste": ""}
    sem_classe = {k: v for k, v in achado.items() if k != "classe"} | {"teste": "echo x"}
    for dado, codigo in ((achado, 0), (sem_classe, 3)):
        monkeypatch.setattr(revisor, "chamar_revisor", lambda nome, c, t, m=None, d=dado: json.dumps(
            {**EXEMPLO, "pr": 7, "arvore": arvore, "revisor": nome, "veredito": "APROVA", "achados": [d]}))
        assert revisor.cmd_rodar(_args(spec, sem_publicar=True)) == codigo


@pytest.mark.usefixtures("na_copia_guardada")
def test_publicacao_unica_olha_so_a_arvore_exata_do_head(tmp_path, monkeypatch):
    sem_git()
    head, arvore = _git(revisor.ROOT, "rev-parse", "HEAD"), _git(revisor.ROOT, "rev-parse", "HEAD^{tree}")
    anterior = {"context": "revisor", "state": "success", "description": "codex · árvore " + "b" * 40}  # outra árvore
    posts: list = []
    monkeypatch.setattr(revisor, "gh", _gh_do_pr(head, head, ["scripts/revisor.py"], [anterior], posts))
    monkeypatch.setattr(revisor, "SAIDA", tmp_path / "saida")
    _modelo_falso(monkeypatch, arvore, [])
    assert revisor.cmd_rodar(_args(_spec(tmp_path))) == 0
    assert any("state=success" in p for post in posts for p in post)  # publicou
    exata = {**anterior, "description": "codex · árvore " + arvore}
    monkeypatch.setattr(revisor, "gh", _gh_do_pr(head, head, ["scripts/revisor.py"], [exata], posts))
    assert revisor.cmd_rodar(_args(_spec(tmp_path))) == 3  # a árvore exata já tem veredito


def test_pendente_promovido_nao_se_mede_nem_vira_achado_e_o_ausente_sem_final_vira(pytest_falso):
    copia, chamadas, _, rodar = pytest_falso
    (copia / PEND).unlink()
    (copia / "t/test_x.py").write_text("")  # a tarefa anterior já entregou o final
    assert revisor.medir_pendentes(copia, [PEND], "base", rodar)[0] == []
    assert not any(PEND in c[0] for c in chamadas)
    (copia / "t/test_x.py").unlink()
    assert revisor.medir_pendentes(copia, [PEND], "base", rodar)[0][0]["arquivo"] == PEND


def test_o_pendente_que_muda_de_resultado_sob_o_ambiente_da_ci_e_achado_importante(pytest_falso):
    copia, _, _, _ = pytest_falso
    falha = f"=== short test summary info ===\nFAILED {PEND}::test_x - assert False\n1 failed in 0.1s"

    def rodar(cmd, **kw):  # como o aceite da t3 no #4100: só quebra com as variáveis da CI
        ci = {"GITHUB_REF", "PR_BASE_SHA", "PR_BODY", "PR_TITLE", "PR_NUMBER"} <= set(kw["env"])
        quebra = cmd[-1] == PEND
        return subprocess.CompletedProcess(cmd, 1 if quebra and not ci else 0, falha if quebra and not ci else "", "")

    achados, _, _ = revisor.medir_pendentes(copia, [PEND], "base", rodar)
    assert achados and achados[0]["gravidade"] == "importante" and "CI" in achados[0]["cenario"]


@pytest.mark.usefixtures("na_copia_guardada")
def test_achado_da_maquina_publica_REPROVA_inteiro_pelo_rodar(tmp_path, monkeypatch):  # achado do revisor 4107: sem `teste`
    sem_git()
    head, arvore, posts = _git(revisor.ROOT, "rev-parse", "HEAD"), _git(revisor.ROOT, "rev-parse", "HEAD^{tree}"), []
    monkeypatch.setattr(revisor, "gh", _gh_do_pr(head, head, ["scripts/revisor.py"], [], posts))
    monkeypatch.setattr(revisor, "SAIDA", tmp_path / "saida")
    monkeypatch.setattr(revisor, "medir_pr", lambda *a, **k: ([revisor.achado_medido(PEND, "saida_0")], "x", {}))
    _modelo_falso(monkeypatch, arvore, [])
    assert revisor.cmd_rodar(_args(_spec(tmp_path))) == 1  # REPROVA publicado, não recusado pela validação
    assert any("state=failure" in p for post in posts for p in post)
    assert revisor.validar(json.loads(next((tmp_path / "saida").glob("*-opus.json")).read_text())) == []


def test_em_bash_o_caminho_no_comentario_nao_cita_o_repositorio():  # achado do revisor 4107 (codex), rodada 2
    raiz = revisor.ROOT
    assert not revisor.cita_o_repositorio("false # scripts/revisor.py", raiz, [raiz])  # só comentário: nao_medido
    assert not revisor.cita_o_repositorio("false\n# scripts/revisor.py\n", raiz, [raiz])
    assert revisor.cita_o_repositorio("grep -q x scripts/revisor.py # nota", raiz, [raiz])  # argumento real conta
    assert revisor.cita_o_repositorio("bash -c 'cat scripts/revisor.py'", raiz, [raiz])  # dentro de aspas também


def test_t4_acha_o_aprova_da_mesma_arvore_em_commit_anterior_do_pr():  # rodada 3, achado 1: commit vazio depois do APROVA
    a, b, arvore = "a" * 40, "b" * 40, "t" * 40
    aprova = {"context": "revisor", "state": "success", "description": "codex · árvore " + arvore}

    def gh(*args):
        if args[:2] == ("pr", "view"):
            return json.dumps({"files": [{"path": "shopman/x.py"}], "author": {"login": "pablo"}, "createdAt": "2026-12-05T09:00:00Z",
                               "headRefOid": b, "baseRefOid": a, "commits": [{"oid": a}, {"oid": b}]})
        if args[-2:] == ("--jq", ".commit.tree.sha"):
            return arvore
        return json.dumps({"statuses": [aprova] if f"/{a}/" in args[1] else []})

    assert revisor.t4(7, gh) is None
    assert "já tem veredito" in revisor.publicado(b, arvore, gh, 7)  # a publicação única olha a mesma árvore em outro SHA
    reprova = {**aprova, "state": "failure"}
    aprova.update(reprova)  # só o failure da árvore: a T4 continua recusando
    assert revisor.t4(7, gh) is not None


@pytest.mark.parametrize("codigo", [2, 71, 126, 127, -9])
def test_em_shell_so_a_saida_1_reproduz_e_qualquer_outra_nao_zero_e_ambiente(monkeypatch, tmp_path, codigo):  # rodada 5
    monkeypatch.setattr(revisor, "ambiente_da_medicao", lambda copia: (Path("python"), tmp_path / "p.sb", {"PYTHONPATH": ""}))
    achado = {**EXEMPLO["achados"][0], "teste": "grep -q x scripts/revisor.py"}
    for saida, medido in ((1, "reproduz"), (0, "nao_reproduz")):
        monkeypatch.setattr(revisor, "run", lambda *a, c=saida, **k: subprocess.CompletedProcess(a, c, "", ""))
        assert revisor.medir_testes(revisor.ROOT, [achado])[0]["medido"] == medido
    monkeypatch.setattr(revisor, "run", lambda *a, **k: subprocess.CompletedProcess(a, codigo, "", ""))
    visto = revisor.medir_testes(revisor.ROOT, [achado])[0]
    assert visto["medido"] == "nao_medido" and visto["rebaixado"] == "ambiente"
    publicado = revisor.com_medicao({**EXEMPLO, "achados": [visto]}, None)  # #5262: publica o achado, sem reprovar (§3.7)
    assert (publicado["veredito"], publicado["achados"]) == ("APROVA", [visto])


def test_veredito_a_mao_na_auditoria_recusa_revisor_fora_da_cadeia_auditor(tmp_path):  # rodada 5
    sem_git()
    ficha = '---\n{"provas": []}\n---\n'
    base = _commit_sobre(_git(revisor.ROOT, "rev-parse", "HEAD"), {FICHA_T4: ficha + "a"}, tmp_path)
    head = _commit_sobre(base, {FICHA_T4: ficha + "b"}, tmp_path)
    posts: list = []
    gh = _gh_do_pr(head, base, [FICHA_T4], [], posts)
    arvore = _git(revisor.ROOT, "rev-parse", f"{head}^{{tree}}")
    arquivo = tmp_path / "v.json"
    for quem, codigo in (("interino-claude", 3), ("codex", 0)):
        arquivo.write_text(json.dumps({**EXEMPLO, "pr": 7, "arvore": arvore, "revisor": quem, "veredito": "APROVA", "achados": []}))
        assert revisor.cmd_veredito(type("A", (), {"pr": 7, "arquivo": arquivo}), gh=gh) == codigo
        assert bool(posts) is (codigo == 0)  # o recusado não publica nada


def test_citacao_dentro_de_bash_c_tambem_ignora_o_comentario_do_shell_interno():  # rodada 3, achado 3
    raiz = revisor.ROOT
    cita = lambda t: revisor.cita_o_repositorio(t, raiz, [raiz])  # noqa: E731
    assert not cita("bash -c 'false # scripts/revisor.py'")
    assert not cita("sh -c \"bash -c 'false # scripts/revisor.py'\"")
    assert cita("bash -c 'grep -q x scripts/revisor.py # nota'")


def test_auditoria_com_os_dois_auditores_fora_sai_3_sem_medir_mesmo_sem_sandbox(tmp_path, monkeypatch):  # preflight Linux, run 47537968096
    sem_git()
    ficha = lambda t: '---\n{"provas": [{"afirma": "x", "comando": "true", "saida": 0}]}\n---\n' + t  # noqa: E731
    base = _commit_sobre(_git(revisor.ROOT, "rev-parse", "HEAD"), {FICHA_T4: ficha("a")}, tmp_path)
    head = _commit_sobre(base, {FICHA_T4: ficha("b")}, tmp_path)
    monkeypatch.setattr(revisor, "gh", _gh_do_pr(head, base, [FICHA_T4], []))
    monkeypatch.setattr(revisor, "SAIDA", tmp_path / "saida")
    monkeypatch.setattr(revisor, "SANDBOX", str(tmp_path / "sem-sandbox-exec"))  # como no ubuntu-latest

    def fora(nome, *a, **k):
        raise revisor.Indisponivel(f"{nome} fora do ar")

    monkeypatch.setattr(revisor, "chamar_revisor", fora)
    assert revisor.cmd_rodar(_args(_spec(tmp_path), sem_publicar=True)) == 3  # sem auditor não se mede nada


def test_provar_leva_o_arquivo_novo_nao_rastreado_e_nao_toca_o_indice_real(tmp_path, monkeypatch):  # rodada 8, #4113
    (tmp_path / "docs/frentes").mkdir(parents=True)
    (tmp_path / "docs/frentes/DEV-2099-002.md").write_text('---\n{"provas": []}\n---\n'), (tmp_path / ".gitignore").write_text("ignorado.txt\n")
    for cmd in (("init", "-q"), ("add", "-A"), ("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x")):
        _git(tmp_path, *cmd)
    (tmp_path / "novo.txt").write_text("só no checkout"), (tmp_path / "ignorado.txt").write_text("não vai")
    vista = {}
    monkeypatch.setattr(revisor, "ROOT", tmp_path)
    monkeypatch.setattr(revisor, "confere_provas", lambda copia, *a: vista.update(novo=(copia / "novo.txt").exists(), ignorado=(copia / "ignorado.txt").exists()) or [])
    assert revisor.cmd_provar(_args(None, frente="DEV-2099-002")) == 0
    assert vista == {"novo": True, "ignorado": False} and "?? novo.txt" in _git(tmp_path, "status", "--porcelain")


# ── Aviso ao dono quando um revisor da cadeia cai (DEV-2026-168, #4042) ──

LOGIN, QUOTA, TITULO = "dono-de-teste", "deepseek saiu com 1: QUOTA: Insufficient Balance", "Revisor parado: deepseek"

def _aviso(monkeypatch, motivos: dict[str, str], abertas: list[dict] = (), *, dono: str = LOGIN, falha: set[str] = frozenset()) -> list:
    """Dublês do `gh` (grava; levanta o que está em `falha`) e do `revisar` (quem está em `motivos` cai com aquele motivo)."""
    head, chamadas, original = _git(revisor.ROOT, "rev-parse", "HEAD"), [], revisor.revisar
    def gh(*args):
        chamadas.append(args)
        tipo = " ".join(args[:2])
        if {tipo, " ".join(args[:3])} & falha or (tipo == "issue create" and "--assignee" in args and "assignee" in falha):
            raise {"variable get": KeyError("dono"), "issue list": TypeError("lista")}.get(tipo, subprocess.CalledProcessError(1, ["gh", *args]))
        return {"pr view": json.dumps({"headRefOid": head, "baseRefOid": head, "title": "t", "body": ""}), "variable get": dono,
                "issue list": json.dumps([*abertas, {"number": 1, "title": TITULO + " (outro)", "body": ""}])}.get(tipo, "")
    monkeypatch.setattr(revisor, "gh", gh)
    monkeypatch.setattr(revisor, "revisar", lambda nome, *a, **k: original(nome, *a, **k) if nome not in motivos
                        else (_ for _ in ()).throw(revisor.Indisponivel(motivos[nome])))
    return chamadas

def _valor(args: tuple[str, ...], opcao: str) -> str:
    return args[args.index(opcao) + 1]

def _da_issue(chamadas, *tipos: str) -> list[tuple[str, ...]]:
    return [c for c in chamadas if c[:2] in {("issue", t) for t in tipos}]

def test_a_causa_sai_do_motivo_que_o_revisor_ja_escreve(cenario, monkeypatch):
    base, copia = cenario
    original = revisor.run  # só o CLI estoura o tempo; o git do perfil roda de verdade
    monkeypatch.setattr(revisor, "run", lambda cmd, **kw: original(cmd, **kw) if cmd[0] != revisor.SANDBOX
                        else (_ for _ in ()).throw(subprocess.TimeoutExpired(cmd, revisor.LIMITE_SEGUNDOS)))
    vistos = []
    for nome, preparar in (("deepseek", lambda: None), ("deepseek", (Path.home() / ".dsh" / ".credentials.yaml").unlink),
                           ("codex", lambda: monkeypatch.setattr(revisor, "SANDBOX", str(base / "nao-existe")))):
        preparar()
        with pytest.raises(revisor.Indisponivel) as exc:
            revisor.chamar_revisor(nome, copia, "pedido")
        vistos.append(str(exc.value))
    casos = {QUOTA: "saldo", "codex saiu com 1: ERROR: You've hit your usage limit.": "saldo", vistos[1]: "chave",  # sem chave
             "codex saiu com 1: 401 Unauthorized": "chave", "opus: Invalid API key · Please run /login": "chave", vistos[0]: "fora",
             "opus: Not logged in · Please run /login": "chave", "opus: API Error: 400 version 2.1.280 or newer is required.": "ausente",
             "codex: [Errno 2] No such file or directory: '/x/dsh'": "ausente", vistos[2]: "ausente", "deepseek saiu com 1: 503 Service Unavailable": "fora"}
    assert {m: revisor.causa_do_motivo(m) for m in casos} == casos

def test_revisor_que_cai_abre_a_issue_do_dono_uma_vez_e_fecha_quando_volta(rodada, monkeypatch):
    base, spec, _, arvore = rodada
    abertas, motivos, falha = [], {"deepseek": QUOTA}, set()
    chamadas = _aviso(monkeypatch, motivos, abertas, falha=falha)
    def rodar():
        chamadas.clear()
        assert revisor.cmd_rodar(_args(spec, revisor=None, sem_publicar=True)) == 0
        return _da_issue(chamadas, "create", "edit", "comment", "close")
    criadas = rodar()  # o codex respondeu sem issue aberta: nada a fechar
    assert [c[:2] for c in criadas] == [("issue", "create")] and _valor(criadas[0], "--title") == TITULO
    linhas = _valor(criadas[0], "--body").splitlines()
    assert _valor(criadas[0], "--assignee") == LOGIN and "Causa: saldo" in linhas and QUOTA in linhas
    assert {f"Ação: {revisor.ACOES[('deepseek', 'saldo')]}", "PR: #7", f"Árvore: {arvore[:12]}"} <= set(linhas)
    abertas.append({"number": 50, "title": TITULO, "body": _valor(criadas[0], "--body")})
    assert rodar() == []  # mesma causa com a issue aberta: nada
    motivos["deepseek"] = "deepseek saiu com 1: 401 Unauthorized"  # o saldo voltou e a chave venceu
    falha.add("issue comment 50")  # o GitHub recusa só o comentário: a edição sai, marcada pendente, e a próxima comenta
    mudou = rodar()
    assert [c[:3] for c in mudou] == [("issue", "edit", "50"), ("issue", "comment", "50")]
    abertas[0]["body"] = _valor(mudou[0], "--body")
    assert "Causa: chave" in abertas[0]["body"] and revisor.PENDENTE in abertas[0]["body"]
    falha.clear()
    mudou = rodar()
    assert [c[:3] for c in mudou] == [("issue", "edit", "50"), ("issue", "comment", "50"), ("issue", "edit", "50")]
    assert {"Causa: chave", f"Ação: {revisor.ACOES[('deepseek', 'chave')]}"} <= set(linhas := _valor(mudou[2], "--body").splitlines()) and revisor.PENDENTE not in linhas
    motivos.clear()
    falha.add("issue comment 50")  # o comentário da volta falha e o fechamento sai assim mesmo
    voltou = rodar()
    assert [c[:3] for c in voltou] == [("issue", "comment", "50"), ("issue", "close", "50")]
    assert "voltou a responder" in _valor(voltou[0], "--body")

def test_duas_issues_abertas_do_mesmo_revisor_fecham_as_duas(rodada, monkeypatch, capsys):  # e a 50 que falha não cala a 51
    chamadas = _aviso(monkeypatch, {}, [{"number": n, "title": TITULO, "body": "Causa: saldo"} for n in (50, 51)],
                      falha=frozenset({"issue close 50"}))
    assert revisor.cmd_rodar(_args(rodada[1], revisor=None, sem_publicar=True)) == 0
    assert [c[:3] for c in _da_issue(chamadas, "create", "edit", "comment", "close")] == [
        ("issue", "comment", "50"), ("issue", "close", "50"), ("issue", "comment", "51"), ("issue", "close", "51")]
    assert "⚠️ aviso ao dono não saiu (deepseek): " in capsys.readouterr().err

def test_a_tabela_de_acoes_e_a_da_ficha():
    assert revisor.ACOES == {**{(r, c): t for r in ("deepseek", "codex", "opus") for c, t in (
        ("ausente", "reinstalar ou atualizar o app do revisor (o caminho está no motivo)"),
        ("modelo", "nenhum gesto seu: o fornecedor não aceita mais o modelo; o Chefe mede outro (§8 do esquema) e troca em scripts/revisor.json"),
        ("fora", "nenhum gesto seu: o fornecedor caiu ou demorou mais que o limite; a issue fecha sozinha quando o revisor voltar a responder"))},
        ("deepseek", "saldo"): "recarregar o saldo do DeepSeek em https://platform.deepseek.com/top_up",
        ("deepseek", "chave"): "gerar uma chave em https://platform.deepseek.com/api_keys e gravá-la em refs.DEEPSEEK_API_KEY de ~/.dsh/.credentials.yaml",
        ("codex", "saldo"): "nenhum gesto resolve antes de o limite de uso do Codex na conta do ChatGPT renovar; até lá a revisão segue pela reserva",
        ("codex", "chave"): "entrar de novo no Codex: codex login (o CLI do app ChatGPT)",
        ("opus", "saldo"): "nenhum gesto resolve antes de o limite de uso do Claude renovar; até lá a revisão segue pela reserva",
        ("opus", "chave"): "entrar de novo no Claude Code: claude, depois /login",
        ("opus", "ausente"): "atualizar o Claude Code: claude update, ou o app do Claude (o caminho está no motivo)"}

def test_o_motivo_vai_a_issue_sem_segredo(rodada, monkeypatch):
    segredos = ("sk-ant-oat01-" + "a1B2c3" * 5, "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJh", "Bearer abc.def", "Q9w8E7r6T5y4U3i2O1p0" * 2)
    chamadas = _aviso(monkeypatch, {"deepseek": QUOTA + "\n" + " ".join(segredos)})
    assert revisor.cmd_rodar(_args(rodada[1], revisor=None, sem_publicar=True)) == 0
    corpo = _valor(_da_issue(chamadas, "create")[0], "--body")
    assert not [s for s in segredos if s in corpo] and "***" in corpo and "QUOTA: Insufficient Balance" in corpo

def test_sem_dono_ou_com_dono_recusado_a_issue_abre_sem_atribuir(rodada, monkeypatch):
    for dono, falha in (("", frozenset()), (LOGIN, frozenset({"variable get"})), (LOGIN, frozenset({"assignee"}))):
        chamadas = _aviso(monkeypatch, {"deepseek": QUOTA}, dono=dono, falha=falha)
        assert revisor.cmd_rodar(_args(rodada[1], revisor=None, sem_publicar=True)) == 0
        assert "--assignee" not in _da_issue(chamadas, "create")[-1] and _valor(_da_issue(chamadas, "create")[-1], "--title") == TITULO, (dono, falha)

def test_o_aviso_que_falha_nao_muda_o_rodar(rodada, monkeypatch, capsys):
    base, spec, _, arvore = rodada
    _aviso(monkeypatch, {"deepseek": QUOTA}, falha=frozenset({"issue list"}))
    assert revisor.cmd_rodar(_args(spec, revisor=None, sem_publicar=True)) == 0
    assert json.loads((base / "padrao" / f"7-{arvore[:12]}-codex.json").read_text())["revisor"] == "codex (caídos: deepseek)"
    assert any(linha.startswith("⚠️ aviso ao dono não saiu (deepseek): ") for linha in capsys.readouterr().err.splitlines())
    monkeypatch.setattr(revisor, "gh", lambda *a: "não é JSON")  # a saída que não é JSON também só se diz no stderr
    revisor.avisar_dono("deepseek", QUOTA, 7, arvore)
    assert capsys.readouterr().err.startswith("⚠️ aviso ao dono não saiu (deepseek): ")

def test_as_cegas_o_revisor_que_cai_tambem_avisa(rodada, monkeypatch):
    base, spec, _, arvore = rodada
    chamadas = _aviso(monkeypatch, {"deepseek": QUOTA})
    assert revisor.cmd_rodar(_args(spec, revisor="deepseek", cego=True, saida=base / "s")) == 2
    assert [f.name for f in (base / "s").iterdir()] == [f"7-{arvore[:12]}-deepseek.meta.json"]
    assert [_valor(c, "--title") for c in _da_issue(chamadas, "create")] == [TITULO]

def test_todo_revisor_da_cadeia_que_cai_avisa_com_a_propria_acao(rodada, monkeypatch):  # lacuna da auditoria, rodada 3
    chamadas = _aviso(monkeypatch, {"deepseek": QUOTA, "codex": "codex saiu com 1: 401 Unauthorized", "opus": "opus: Invalid API key · Please run /login"})
    assert revisor.cmd_rodar(_args(rodada[1], revisor=None, sem_publicar=True)) == 3  # todos fora: revisão interina
    criadas = {_valor(c, "--title"): _valor(c, "--body").splitlines() for c in _da_issue(chamadas, "create")}
    assert list(criadas) == [f"Revisor parado: {n}" for n in ("deepseek", "codex", "opus")]
    for nome, causa in (("deepseek", "saldo"), ("codex", "chave"), ("opus", "chave")):
        assert f"Ação: {revisor.ACOES[(nome, causa)]}" in criadas[f"Revisor parado: {nome}"], nome


# ── DEV-2026-212 (#4016): a frente, a tarefa e a spec vêm do origin/main, não da cópia do head ──

FRENTE_MAIN = "DEV-2099-001"
PEND_MAIN = "t/pendente_test_x.py"


def _ficha_main(teto: int = 100, motivo: str = "motivo novo", papel: str = "execucao") -> str:
    dado = {"id": FRENTE_MAIN, "tipo": "reparo", "estado": "ABERTA", "aceite": ["t/test_x.py"],
            "constituicao": {"nenhuma": motivo},
            "tarefas": [{"n": 1, "papel": papel, "modelo": "sonnet", "teto_linhas": teto, "pode_tocar": ["t/**"]}]}
    return f"---\n{json.dumps(dado)}\n---\n## Jornada (aprovada pelo dono)\nteto {teto}\n"


@pytest.fixture
def no_main(tmp_path, monkeypatch):
    """Repositório temporário: um commit é o head do PR; o seguinte, o `main` do remoto `origin` (um repositório
    vazio ao lado) e `refs/remotes/origin/main`, é o checkout de ROOT. `montar(ficha_no_head, ficha_no_main)` grava
    os dois (None: sem a ficha) e devolve o head. A busca do main dá certo: sem ela o revisor fica fora (#4265)."""
    raiz, remoto = tmp_path / "repo", tmp_path / "remoto.git"
    _git(tmp_path, "init", "-q", "--bare", str(remoto))
    for lei in ("docs/constitution.md", "docs/reference/principios-omotenashi-kaizen.md"):  # a lei vem de ROOT
        (raiz / lei).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(revisor.ROOT / lei, raiz / lei)
    (raiz / "docs/frentes").mkdir(parents=True)
    (raiz / "docs/coordination/commitments").mkdir(parents=True)
    (raiz / "docs/coordination/commitments" / f"{FRENTE_MAIN}.json").write_text("{}", encoding="utf-8")
    (raiz / "t").mkdir()
    (raiz / PEND_MAIN).write_text("def test_x():\n    assert False\n", encoding="utf-8")
    for args in (("init", "-q", "-b", "main"), ("config", "user.email", "t@t"), ("config", "user.name", "t"),
                 ("remote", "add", "origin", str(remoto))):
        _git(raiz, *args)
    monkeypatch.setattr(revisor, "ROOT", raiz)
    monkeypatch.setattr(revisor, "SAIDA", tmp_path / "saida")
    monkeypatch.setattr(revisor, "fichas_mudadas", lambda base, head, root=None: {})
    vistos: dict[str, list] = {"spec": [], "ordem": [], "pendentes": []}
    estado: dict[str, str] = {}

    def falso(nome, copia, texto, medidas=None):
        vistos["spec"].append((copia / ".revisor" / "spec.md").read_text(encoding="utf-8"))
        vistos["ordem"].append((copia / ".revisor" / "ordem.md").read_text(encoding="utf-8"))
        return json.dumps({**EXEMPLO, "pr": 7, "arvore": estado["arvore"], "revisor": nome, "veredito": "APROVA",
                           "achados": []})

    monkeypatch.setattr(revisor, "chamar_revisor", falso)
    monkeypatch.setattr(revisor, "medir_pendentes",
                        lambda copia, pendentes, base, rodar=None: (vistos["pendentes"].append(pendentes), ([], "medido", {}))[1])

    def commit(ficha: str | None, mensagem: str) -> str:
        alvo = raiz / "docs/frentes" / f"{FRENTE_MAIN}.md"
        if ficha is None:
            alvo.unlink(missing_ok=True)
        else:
            alvo.write_text(ficha, encoding="utf-8")
        _git(raiz, "add", "-A")
        _git(raiz, "commit", "-q", "--allow-empty", "-m", mensagem)
        return _git(raiz, "rev-parse", "HEAD")

    def montar(no_head: str | None, no_main_: str | None) -> str:
        head = commit(no_head, "head do PR")
        _git(raiz, "push", "-q", "origin", f"{commit(no_main_, 'o main andou')}:refs/heads/main")
        _git(raiz, "fetch", "-q", "origin", "main")
        estado["arvore"] = _git(raiz, "rev-parse", f"{head}^{{tree}}")
        info = {"headRefOid": head, "baseRefOid": head, "title": "t", "body": f"Compromisso: {FRENTE_MAIN}\nTarefa: 1\n"}
        monkeypatch.setattr(revisor, "gh", lambda *a: estado["arvore"] if "--jq" in a else "{}" if a[0] == "api"
                            else json.dumps({**info, "commits": [{"oid": head}]}))
        return head

    return montar, vistos, commit, raiz


def _rodar_no_main() -> int:
    return revisor.cmd_rodar(type("A", (), {"pr": 7, "revisor": "opus", "spec": None, "sem_publicar": True}))


def test_frente_so_no_origin_main_chega_ao_revisor_sem_merge_no_branch(no_main):
    montar, vistos, _, _ = no_main
    montar(None, _ficha_main())
    assert _rodar_no_main() == 0
    assert len(vistos["spec"]) == 1 and f"# Tarefa 1 da frente {FRENTE_MAIN}" in vistos["spec"][0]


def test_frente_mudada_no_origin_main_depois_do_push_vale_o_teto_do_main(no_main):
    montar, vistos, _, _ = no_main
    montar(_ficha_main(teto=50), _ficha_main(teto=100))
    assert _rodar_no_main() == 0
    assert '"teto_linhas": 100' in vistos["spec"][0] and '"teto_linhas": 50' not in vistos["spec"][0]


def test_a_lei_vem_da_mesma_ficha_do_origin_main(no_main):
    montar, vistos, _, _ = no_main
    montar(_ficha_main(motivo="motivo velho"), _ficha_main(motivo="motivo novo"))
    assert _rodar_no_main() == 0
    assert "motivo novo" in vistos["ordem"][0] and "motivo velho" not in vistos["ordem"][0]


@pytest.mark.parametrize("no_head", [_ficha_main(), None], ids=["so_no_head", "em_nenhum"])
def test_frente_fora_do_origin_main_deixa_o_revisor_fora_sem_cair_para_o_head(no_main, no_head):
    montar, vistos, _, _ = no_main
    montar(no_head, None)
    assert _rodar_no_main() == 2 and not vistos["spec"]


def test_checkout_de_root_atras_do_origin_main_leva_a_lei_da_ficha_do_main(no_main):
    montar, vistos, commit, raiz = no_main
    montar(None, _ficha_main(motivo="motivo do checkout"))
    _git(raiz, "push", "-q", "origin", f"{commit(_ficha_main(motivo='motivo do main'), 'o main andou de novo')}:refs/heads/main")
    _git(raiz, "reset", "-q", "--hard", "HEAD~1")  # o checkout de ROOT fica um commit atrás
    assert _rodar_no_main() == 0
    assert "motivo do main" in vistos["ordem"][0] and "motivo do checkout" not in vistos["ordem"][0]


def test_sem_a_busca_do_main_o_revisor_fica_fora_mesmo_com_a_ref_legivel(no_main, tmp_path, monkeypatch, capsys):
    montar, vistos, _, raiz = no_main
    montar(None, _ficha_main())
    temporarios = tmp_path / "temporarios"
    temporarios.mkdir()
    monkeypatch.setattr(revisor, "_fora_de_checkout", lambda: str(temporarios))
    _git(raiz, "remote", "set-url", "origin", str(tmp_path / "segredo-do-remoto" / "sumiu.git"))  # a busca falha
    assert _git(raiz, "cat-file", "-e", f"refs/remotes/origin/main:docs/frentes/{FRENTE_MAIN}.md") == ""  # legível
    assert _rodar_no_main() == 2 and not vistos["spec"]
    err = capsys.readouterr().err
    assert revisor.BUSCA_FALHOU in err and "segredo-do-remoto" not in err and "fatal:" not in err  # nada do git
    arquivo = tmp_path / "v.json"
    arvore = _git(raiz, "rev-parse", "HEAD~1^{tree}")  # a do head do PR
    arquivo.write_text(json.dumps({**EXEMPLO, "pr": 7, "arvore": arvore, "veredito": "APROVA", "achados": []}))
    assert revisor.cmd_veredito(type("A", (), {"pr": 7, "arquivo": arquivo}), gh=revisor.gh) == 2
    err = capsys.readouterr().err
    assert revisor.BUSCA_FALHOU in err and "segredo-do-remoto" not in err and "fatal:" not in err
    assert not vistos["pendentes"]
    assert not any(temporarios.iterdir())


def test_a_busca_traz_a_ficha_nova_do_remoto_para_a_ref_velha(no_main):
    montar, vistos, _, raiz = no_main
    montar(None, _ficha_main())  # o remoto tem a ficha
    _git(raiz, "update-ref", "refs/remotes/origin/main", "HEAD~1")  # a ref local ficou para trás, sem ela
    assert _rodar_no_main() == 0 and f"# Tarefa 1 da frente {FRENTE_MAIN}" in vistos["spec"][0]
    assert _git(raiz, "rev-parse", "refs/remotes/origin/main") == _git(raiz, "rev-parse", "HEAD")


def test_a_pasta_do_origin_main_traz_so_as_frentes_e_o_ledger(no_main):
    montar, _, _, raiz = no_main
    montar(None, _ficha_main())
    with revisor.frentes_do_main() as pasta:
        assert sorted(str(p.relative_to(pasta)) for p in pasta.rglob("*") if p.is_file()) == [
            f"docs/coordination/commitments/{FRENTE_MAIN}.json", f"docs/frentes/{FRENTE_MAIN}.md"]
    assert (raiz / PEND_MAIN).exists() and (raiz / "docs/constitution.md").exists()


def test_o_aceite_pendente_se_mede_pela_frente_do_origin_main(no_main, tmp_path):
    montar, vistos, _, _ = no_main
    montar(None, _ficha_main(papel="aceite").replace('"pode_tocar": ["t/**"]', f'"pode_tocar": ["{PEND_MAIN}"]'))
    assert _rodar_no_main() == 0 and vistos["pendentes"] == [[PEND_MAIN]]
    arquivo = tmp_path / "v.json"
    arvore = _git(revisor.ROOT, "rev-parse", "HEAD~1^{tree}")  # a do head do PR
    arquivo.write_text(json.dumps({**EXEMPLO, "pr": 7, "arvore": arvore, "veredito": "APROVA", "achados": []}))
    assert revisor.cmd_veredito(type("A", (), {"pr": 7, "arquivo": arquivo}), gh=revisor.gh) == 0
    assert vistos["pendentes"] == [[PEND_MAIN], [PEND_MAIN]]


def test_a_pasta_do_origin_main_some_ao_sair_ate_em_erro(no_main):
    montar, _, _, _ = no_main
    montar(None, _ficha_main())
    pastas: list[Path] = []
    with revisor.frentes_do_main() as pasta:
        pastas.append(pasta)
        assert (pasta / "docs/frentes" / f"{FRENTE_MAIN}.md").is_file()
    with pytest.raises(RuntimeError), revisor.frentes_do_main() as pasta:
        pastas.append(pasta)
        raise RuntimeError("no meio")
    assert len(pastas) == 2 and not any(p.exists() for p in pastas)


# ── DEV-2026-244 (#4265): a ficha em vigor, com a busca do main e com o checkout de ROOT sem a ficha ──


def test_checkout_de_root_sem_a_ficha_leva_a_lei_da_ficha_do_main(no_main):
    montar, vistos, _, raiz = no_main
    montar(None, _ficha_main(motivo="motivo do main"))
    _git(raiz, "reset", "-q", "--hard", "HEAD~1")  # o checkout de ROOT fica no head do PR, sem a ficha
    assert not (raiz / "docs/frentes" / f"{FRENTE_MAIN}.md").exists()
    assert _rodar_no_main() == 0
    assert f"# Tarefa 1 da frente {FRENTE_MAIN}" in vistos["spec"][0] and "motivo do main" in vistos["ordem"][0]


# ── DEV-2026-257 (tarefa 2): a definição do executor segue o placar medido no I7; o revisor é o primeiro da ordem ──


def test_a_definicao_dos_agentes_segue_o_placar_do_i7():
    cabecalho = (revisor.ROOT / ".claude/agents/executor.md").read_text(encoding="utf-8").split("---")[1]
    modelo = next(linha.split(":", 1)[1].strip() for linha in cabecalho.splitlines() if linha.startswith("model:"))
    placar_executor = json.loads((revisor.ROOT / "docs/coordination/placar/executores-2026-12.json").read_text(encoding="utf-8"))
    assert modelo == placar_executor["decisao"]["executor"]
    placar_revisor = json.loads((revisor.ROOT / "docs/coordination/placar/revisores-2026-12.json").read_text(encoding="utf-8"))
    ordem = json.loads((revisor.ROOT / "scripts/revisor.json").read_text(encoding="utf-8"))["ordem"]
    assert placar_revisor["decisao"]["revisor"] == ordem[0]
