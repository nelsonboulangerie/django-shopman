"""Revisor por máquina (DEV-2026-165, passo I4): formato da §3.5, troca de modelo, cópia
descartável e a T4. Sem Django: roda com ``-p no:django``."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import revisor  # noqa: E402

ARVORE = "a" * 40
EXEMPLO = {  # o exemplo da §3.5
    "pr": 3990, "arvore": ARVORE, "revisor": "opus-5.5",
    "veredito": "REPROVA",
    "aceite_rodado": {"comando": "...", "resultado": "passou"},
    "achados": [
        {"arquivo": "shopman/shop/services/coupons.py", "linha": 88, "gravidade": "importante",
         "certeza": "CONFIRMADO",
         "cenario": "cupom vencido ontem às 23h59 em pedido criado 00h01 ainda aplica"}
    ],
}


def test_aceita_o_exemplo_da_spec():
    assert revisor.validar(EXEMPLO, pr=3990, arvore=ARVORE) == []


def test_reprova_se_e_so_se_ha_achado_importante_confirmado():
    erros = revisor.validar({**EXEMPLO, "veredito": "APROVA"})
    assert any("REPROVA" in e for e in erros)
    suspeita = {**EXEMPLO["achados"][0], "certeza": "SUSPEITA"}
    assert revisor.validar({**EXEMPLO, "veredito": "APROVA", "achados": [suspeita]}) == []
    assert revisor.validar({**EXEMPLO, "achados": [suspeita]})  # REPROVA sem achado grave
    assert revisor.validar({**EXEMPLO, "achados": []})


def test_recusa_seis_achados_e_campo_fora_do_formato():
    erros = revisor.validar({**EXEMPLO, "achados": EXEMPLO["achados"] * 6})
    assert any("máximo é 5" in e for e in erros)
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


def test_quem_executou_nao_revisa():
    assert revisor.escolher("deepseek", "sonnet") == ("deepseek", None)
    revisor_, aviso = revisor.escolher("deepseek", "deepseek")
    assert revisor_ == "codex" and "deepseek" in aviso
    assert revisor.escolher("codex", "codex")[0] == "opus"
    assert revisor.escolher("opus", "opus")[0] == "codex"


def test_spec_da_implantacao_e_o_passo_da_secao_10():
    texto = (revisor.ROOT / revisor.SPEC).read_text(encoding="utf-8")
    trecho = revisor.spec_implantacao(texto, "I4")
    assert "| I4 |" in trecho and "| T4 |" in trecho and "| T9 |" in trecho and "| I5 |" not in trecho


def test_ordem_do_revisor_e_o_agente_sem_frontmatter():
    ordem = revisor.ordem_do_revisor()
    assert not ordem.startswith("---") and "disallowedTools" not in ordem and '"veredito"' in ordem


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


def test_a_copia_some_mesmo_quando_o_revisor_falha(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "-c", "user.email=t@e", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "base")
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
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setattr(revisor, "DSH", str(bin_ / "dsh"))
    monkeypatch.setattr(revisor, "CODEX", str(bin_ / "codex"))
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


def test_sem_chave_o_rodar_cai_para_a_reserva_e_diz(cenario, monkeypatch, capsys):
    base, _ = cenario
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

    def chamar(nome, copia, texto, medidas=None, cego=False):
        chamados.append(nome)
        if nome == "deepseek":
            return original(nome, copia, texto, medidas, cego)  # sem chave: levanta antes de chamar o dsh
        return json.dumps({**EXEMPLO, "pr": 7, "arvore": arvore, "revisor": nome, "veredito": "APROVA", "achados": []})

    monkeypatch.setattr(revisor, "chamar_revisor", chamar)
    args = type("A", (), {"pr": 7, "revisor": "deepseek", "spec": spec, "sem_publicar": True})
    assert revisor.cmd_rodar(args) == 0
    assert chamados == ["deepseek", "codex"] and not (base / "dsh.chave").exists()
    assert "caio para a reserva, codex" in capsys.readouterr().err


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


def test_comentario_e_aspas_na_linha_da_chave_nao_entram_no_valor(cenario):
    arq = Path.home() / ".dsh" / ".credentials.yaml"
    for linha in (f"{CHAVE_ARQ}  # chave", f"'{CHAVE_ARQ}'  # chave", f'"{CHAVE_ARQ}"#x'):
        arq.write_text(f"refs:\n  DEEPSEEK_API_KEY: {linha}\n")
        assert revisor.chave_deepseek() == CHAVE_ARQ


# ── Modo às cegas (§8): árvore sem .git, nunca publica, saída própria ──


@pytest.fixture
def rodada(tmp_path, monkeypatch):
    head = _git(revisor.ROOT, "rev-parse", "HEAD")
    arvore = _git(revisor.ROOT, "rev-parse", "HEAD^{tree}")
    info = json.dumps({"headRefOid": head, "baseRefOid": head, "title": "t", "body": ""})
    monkeypatch.setattr(revisor, "gh", lambda *a: info)
    monkeypatch.setattr(revisor, "SAIDA", tmp_path / "padrao")
    spec = tmp_path / "spec.md"
    spec.write_text("spec")
    vistas = []

    def falso(nome, copia, texto, medidas=None, cego=False):
        teto = {**os.environ, "GIT_CEILING_DIRECTORIES": str(copia.parent)}  # o que chamar_revisor faz
        log = subprocess.run(["git", "log", "-1"], cwd=copia, capture_output=True, text=True, env=teto)
        vistas.append({"copia": copia, "tem_git": (copia / ".git").exists(), "log_falhou": log.returncode != 0,
                       "diff": (copia / ".revisor" / "diff.patch").exists(), "spec": (copia / ".revisor" / "spec.md").exists()})
        return json.dumps({**EXEMPLO, "pr": 7, "arvore": arvore, "revisor": nome, "veredito": "APROVA", "achados": []})

    monkeypatch.setattr(revisor, "chamar_revisor", falso)
    return tmp_path, spec, vistas, arvore


def _args(spec, **extra):
    return type("A", (), {"pr": 7, "revisor": "opus", "spec": spec, "sem_publicar": False, **extra})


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


def test_cego_sem_saida_e_recusado_e_sem_cego_nada_muda(rodada):
    base, spec, vistas, arvore = rodada
    assert revisor.cmd_rodar(_args(spec, cego=True)) == 2 and not vistas
    assert revisor.cmd_rodar(_args(spec, sem_publicar=True)) == 0
    assert vistas[0]["tem_git"] and not vistas[0]["log_falhou"]
    assert (base / "padrao" / f"7-{arvore[:12]}.json").exists() and not list((base / "padrao").glob("*.meta.json"))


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


def test_o_revisor_nao_sobe_da_copia_ate_um_git_de_fora(cenario):
    base, copia = cenario  # a cópia mora dentro de um repositório, como um TMPDIR dentro de um checkout
    _git(base, "init", "-q", "-b", "main")
    _git(base, "-c", "user.email=t@e", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "c")
    Path(revisor.DSH).write_text(f"#!/bin/sh\ngit log -1 >/dev/null 2>&1; echo $? > '{base}/log.codigo'\necho '{{}}'\n")
    revisor.chamar_revisor("deepseek", copia / ".." / "copia", "pedido")
    assert (base / "log.codigo").read_text().strip() != "0"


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


def test_cego_indisponivel_nao_cai_para_a_reserva_e_so_grava_o_meta(rodada, monkeypatch):
    base, spec, vistas, arvore = rodada
    chamados = []

    def fora(nome, copia, texto, medidas=None, cego=False):
        chamados.append(nome)
        raise revisor.Indisponivel("deepseek: sem chave")

    monkeypatch.setattr(revisor, "chamar_revisor", fora)
    assert revisor.cmd_rodar(_args(spec, revisor="deepseek", cego=True, saida=base / "s")) == 2
    assert chamados == ["deepseek"]
    assert [f.name for f in (base / "s").iterdir()] == [f"7-{arvore[:12]}-deepseek.meta.json"]
    meta = json.loads((base / "s" / f"7-{arvore[:12]}-deepseek.meta.json").read_text())
    assert meta["indisponivel"] == "deepseek: sem chave" and meta["revisor"] == "deepseek"
    chamados.clear()
    assert revisor.cmd_rodar(_args(spec, revisor="deepseek", sem_publicar=True)) == 2
    assert chamados == ["deepseek", "codex"]  # sem --cego a reserva segue valendo


def test_codex_as_cegas_leva_skip_git_repo_check_e_fora_do_cego_nao(cenario):
    base, copia = cenario
    Path(revisor.CODEX).write_text(f"#!/bin/sh\necho \"$@\" > '{base}/codex.args'\necho '{{}}'\n")
    revisor.chamar_revisor("codex", copia, "pedido", cego=True)
    assert "--skip-git-repo-check" in (base / "codex.args").read_text()
    revisor.chamar_revisor("codex", copia, "pedido")
    assert "--skip-git-repo-check" not in (base / "codex.args").read_text()


# ── I5: o aceite pendente tem de falhar antes (saída 1 ou 2), medido pelo script ──

CORPO_ACEITE = "Compromisso: DEV-2026-170\nTarefa: 1\n"


def _copia_com_frente(tmp_path: Path, papel: str = "aceite") -> Path:
    (tmp_path / "docs/frentes").mkdir(parents=True)
    ficha = {"id": "DEV-2026-170", "tipo": "frente", "estado": "ABERTA", "aceite": ["./t/test_x.py"],
             "tarefas": [{"n": 1, "papel": papel, "modelo": "sonnet", "pode_tocar": ["t/**"]}]}
    (tmp_path / "docs/frentes/DEV-2026-170.md").write_text(f"---\n{json.dumps(ficha)}\n---\n", encoding="utf-8")
    return tmp_path


def test_so_a_tarefa_de_aceite_tem_pendentes_e_o_caminho_vem_normalizado(tmp_path: Path):
    assert revisor.pendentes_do_pr(_copia_com_frente(tmp_path), CORPO_ACEITE) == ["t/pendente_test_x.py"]
    assert revisor.pendentes_do_pr(tmp_path, "Compromisso: DEV-2026-170\nTarefa: 2\n") == []
    assert revisor.pendentes_do_pr(tmp_path, "Compromisso: DEV-2026-170\n") == []
    assert revisor.pendentes_do_pr(_copia_com_frente(tmp_path / "e", "execucao"), CORPO_ACEITE) == []


@pytest.mark.parametrize(("teste", "saida"), [("assert False", 1), ("assert True", 0)])
def test_o_script_roda_o_pendente_pelo_caminho_explicito(tmp_path: Path, teste: str, saida: int):
    (tmp_path / "t").mkdir()
    (tmp_path / "t/pendente_test_x.py").write_text(f"def test_x():\n    {teste}\n")
    achados, resultado = revisor.achados_do_pendente(tmp_path, ["t/pendente_test_x.py"])
    assert resultado == f"t/pendente_test_x.py: saída {saida}"
    assert [a["gravidade"] for a in achados] == ([] if saida == 1 else ["importante"])
    assert saida == 1 or ("1 passed" in achados[0]["cenario"] and "saída 0" in achados[0]["cenario"])


def test_nada_coletado_saida_5_ou_arquivo_ausente_e_achado(tmp_path: Path):
    (tmp_path / "pendente_test_y.py").write_text("x = 1\n")  # sem teste: saída 5
    for caminho in ("pendente_test_y.py", "nao_existe.py"):
        achados, _ = revisor.achados_do_pendente(tmp_path, [caminho])
        assert len(achados) == 1 and achados[0]["certeza"] == "CONFIRMADO" and achados[0]["arquivo"] == caminho


def test_achado_do_pendente_entra_primeiro_e_reprova_o_veredito(tmp_path: Path):
    aprova = {**EXEMPLO, "veredito": "APROVA", "achados": []}
    (tmp_path / "pendente_test_z.py").write_text("def test_z():\n    assert True\n")
    dado = revisor.com_pendente(aprova, tmp_path, ["pendente_test_z.py"])
    assert dado["veredito"] == "REPROVA" and dado["achados"][0]["arquivo"] == "pendente_test_z.py"
    assert "pendente_test_z.py: saída 0" in dado["aceite_rodado"]["resultado"]
    assert revisor.validar(dado, pr=3990, arvore=ARVORE) == []
    assert revisor.com_pendente(aprova, tmp_path, []) == aprova  # PR que não é de aceite: nada muda


def test_so_falha_do_proprio_pendente_prova_que_o_aceite_falha_antes(tmp_path: Path):
    def falso(codigo, saida):
        return lambda cmd, **kw: subprocess.CompletedProcess(cmd, codigo, saida, "")

    amostras = [  # (código, saída, esperado: acha defeito?)
        (1, "FAILED t/pendente_test_x.py::test_x - assert False", False),
        (2, "ERROR collecting t/pendente_test_x.py", False),
        (1, "django.core.exceptions.ImproperlyConfigured: settings", True),  # setup morreu e saiu 1
        (1, "FAILED t/outro.py::test_y - assert False", True),  # falhou outro arquivo
        (2, "ERROR collecting t/outro.py", True),
        (0, "1 passed", True), (5, "no tests ran", True), (4, "ImportError while loading conftest", True),
    ]
    for codigo, saida, defeito in amostras:
        achados, _ = revisor.achados_do_pendente(tmp_path, ["t/pendente_test_x.py"], falso(codigo, saida))
        assert bool(achados) is defeito, (codigo, saida)
        assert not defeito or "não deu para provar que o aceite falha antes" in achados[0]["cenario"]


def test_pendente_que_nao_importa_conta_como_falha_e_conftest_quebrado_nao(tmp_path: Path):
    (tmp_path / "pendente_test_i.py").write_text("import modulo_que_ainda_nao_existe_xyz\n")
    assert revisor.achados_do_pendente(tmp_path, ["pendente_test_i.py"])[0] == []  # ERROR collecting dele
    (tmp_path / "conftest.py").write_text("raise RuntimeError('setup')\n")
    assert len(revisor.achados_do_pendente(tmp_path, ["pendente_test_i.py"])[0]) == 1  # o ambiente quebrou


def test_com_spec_a_frente_ainda_sai_do_corpo_e_os_pendentes_rodam(rodada, monkeypatch):
    base, spec, vistas, arvore = rodada
    monkeypatch.setattr(revisor, "pendentes_do_pr", lambda copia, corpo: ["t/pendente_test_x.py"])
    monkeypatch.setattr(revisor, "achados_do_pendente", lambda copia, pendentes, rodar=None: (
        [{"arquivo": pendentes[0], "linha": 1, "gravidade": "importante", "certeza": "CONFIRMADO",
          "cenario": "passa sem implementação"}], "t/pendente_test_x.py: saída 0"))
    assert revisor.cmd_rodar(_args(spec, sem_publicar=True)) == 1  # REPROVA mesmo com --spec
    achados = json.loads(next((base / "padrao").glob("*.json")).read_text())["achados"]
    assert achados[0]["arquivo"] == "t/pendente_test_x.py"
