"""Aceite da DEV-2026-172, tarefa 3: o revisor leva o modelo da configuração e a Constituição.

Escrito antes do código (§3.4 da spec do esquema): sem marca, falha hoje, e a suíte normal não o
coleta. A execução o entrega com `git mv` para `test_constituicao_no_revisor.py`, sem mudar um byte.
Sem Django: `python -m pytest -p no:django <este arquivo>`.

Como o modelo chega ao `dsh`: o perfil `headless` não tem opção de modelo (`dsh --profile headless
--model x` sai com "error: unknown option '--model'"). O modelo mora na configuração do plugin
`agent-default-model` (`provider` e `model`, os dois obrigatórios), e a única troca por chamada é a
camada `--patch <arquivo>` do lançador, antes das opções do app (depois delas: "unknown option
'--patch'"). Conferido com o `dsh` instalado em 04/12: `--patch` com `[{"id": "agent-default-model",
"config": {"provider": "deepseek-official", "model": "deepseek-flash"}}]` sobe; só com `model`, o
plugin não ativa ("1 required plugin did not activate").

Os três revisores são falsos: o `dsh` e o `codex` por caminho (`revisor.DSH`, `revisor.CODEX`), o
`claude` pelo `PATH`. Cada um grava o que recebeu (argumentos, pedido, ordem, `--patch`, esquema) na
hora da chamada e responde APROVA para a árvore do head, que o teste lhes entrega (a cópia não tem `.git`).
O `sandbox-exec` é falso como no `cenario` de `test_revisor.py`. Configuração no formato do #4068 (decisão
do Chefe em 04/12): `{"ordem": [...], "modelos": {...}}`; do `--patch` vale o conteúdo, não o lugar.
"""
from __future__ import annotations

import contextlib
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

import brief  # noqa: E402
import revisor  # noqa: E402
from check_frentes import cabecalho  # noqa: E402

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-225).
EXERCISES = (
    ".claude/agents/revisor.md",
    "docs/constitution.md",
    "docs/frentes/DEV-2026-172.md",
    "docs/reference/principios-omotenashi-kaizen.md",
    "scripts/revisor.json",
    "scripts/revisor.schema.json",
)
HEAVY = "cada head que o teste revisa monta uma cópia da árvore inteira pelo git archive, e o teste revisa vários (DEV-2026-225)"

REGRA = "Violar invariante citada é achado importante."
FICHA = "docs/frentes/DEV-2026-172.md"
CONSTITUICAO = "docs/constitution.md"
PRINCIPIOS = "docs/reference/principios-omotenashi-kaizen.md"
LEI_DO_PR = "Lei-mudada-pelo-PR."
CONFIG_DO_REPOSITORIO = revisor.CONFIG
# opções do app `headless`: o que vem antes da primeira delas é do lançador (`--profile`, `--patch`)
OPCOES_DO_APP = {"--json", "--session-id", "--permission-mode", "--approval-policy", "--add-dir", "-"}

SECAO = (
    "1. Primeira-pergunta-da-lei?\n"
    "2. Segunda-pergunta-da-lei?\n\n"
    "### O1. Trecho-citado-da-lei\n\n"
    "Corpo-do-O1, que vem inteiro.\n\n"
    "### K1. Segundo-trecho-da-lei\n\n"
    "Corpo-do-K1, a última linha da seção."
)
ANTES = "# Spec\n\n## Jornada\nTexto-da-jornada.\n\n## Constituição\n"
# (nome, spec, o que vem depois da seção e não pode entrar na ordem)
SPECS = [
    ("seguida_de_secao", f"{ANTES}{SECAO}\n\n## Outra\nfim-da-spec\n", ["fim-da-spec"]),
    # a seção vai até o próximo `## `, mesmo que ele pareça um cabeçalho da lei (ficha, tarefa 3.2)
    ("seguida_de_cabecalho_da_lei", f"{ANTES}{SECAO}\n\n## 0. Cabeçalho-depois-da-secao\nTexto-depois-do-cabecalho.\n\n"
     "## Outra\nfim-da-spec\n", ["Cabeçalho-depois-da-secao", "Texto-depois-do-cabecalho", "fim-da-spec"]),
    ("no_fim_do_arquivo", f"{ANTES}{SECAO}\n", []),
]


def _git(*args: str, **kw) -> str:
    return subprocess.run(["git", *args], cwd=revisor.ROOT, check=True, capture_output=True, text=True,
                          **kw).stdout.strip()


def _resposta(t: Path, nome: str, extra: str = "") -> str:
    """Linha de shell que imprime um veredito APROVA de `nome` para a árvore do head (gravada por `_pr`)."""
    return (f"arvore=$(cat '{t}/arvore.txt')\n"
            "printf '{\"pr\": 7, \"arvore\": \"%s\", \"revisor\": \"" + nome + "\", \"veredito\": \"APROVA\", "
            "\"aceite_rodado\": {\"comando\": \"-\", \"resultado\": \"passou\"}, \"achados\": []" + extra + "}' \"$arvore\"")


def _script(caminho: Path, corpo: str) -> str:
    caminho.write_text("#!/bin/sh\n" + corpo + "\n", encoding="utf-8")
    caminho.chmod(0o755)
    return str(caminho)


def _dsh(t: Path, *, codigo: int = 0, extra: str = "") -> str:
    """`dsh` falso. `extra` entra no JSON da resposta (ex.: um `modelo` que o próprio modelo escreveu)."""
    return _script(t / "dsh", (
        f"printf '%s\\n' \"$@\" > '{t}/dsh_args.txt'\n"
        f"cat > '{t}/dsh_stdin.txt'\n"
        f"cp .revisor/ordem.md '{t}/ordem.md'\n"
        "n=0; anterior=''\n"
        "for a in \"$@\"; do\n"
        f"  if [ \"$anterior\" = '--patch' ]; then n=$((n+1)); cp \"$a\" '{t}/patch'$n; fi\n"
        "  anterior=\"$a\"\n"
        "done\n"
        + (f"echo 'deepseek fora do ar' >&2; exit {codigo}\n" if codigo else _resposta(t, "deepseek", extra))))


# o que o próprio modelo escreve no veredito: o `revisor.py` o tira (Codex, Opus) ou o sobrescreve (DeepSeek)
MODELO_ESCRITO = ', "modelo": "escrito-pelo-proprio-modelo"'


def _codex(t: Path) -> str:
    return _script(t / "codex", (
        f"printf '%s\\n' \"$@\" > '{t}/codex_args.txt'\n"
        f"cat > '{t}/codex_stdin.txt'\n"
        f"cp .revisor/ordem.md '{t}/ordem.md'\n"
        "anterior=''; saida=''\n"
        "for a in \"$@\"; do\n"
        f"  if [ \"$anterior\" = '--output-schema' ]; then cp \"$a\" '{t}/codex_schema.json'; "
        f"printf '%s' \"$a\" > '{t}/codex_schema_path.txt'; fi\n"
        "  if [ \"$anterior\" = '-o' ]; then saida=\"$a\"; fi\n"
        "  anterior=\"$a\"\n"
        "done\n"
        + _resposta(t, "codex", MODELO_ESCRITO) + " > \"$saida\""))


def _claude(t: Path) -> str:
    (t / "bin").mkdir(exist_ok=True)
    return _script(t / "bin" / "claude", (
        f"cat > '{t}/claude_stdin.txt'\n"
        f"cp .revisor/ordem.md '{t}/ordem.md'\n"
        "printf '{\"is_error\": false, \"total_cost_usd\": 0, \"structured_output\": '\n"
        + _resposta(t, "opus", MODELO_ESCRITO) + "\nprintf '}'"))


@pytest.fixture
def rodada(tmp_path, monkeypatch, copia_guardada):
    """`cmd_rodar` com os três revisores falsos, a saída no tmp e o PR #7 no HEAD do repositório."""
    monkeypatch.setattr(revisor, "na_copia", copia_guardada)  # a cópia do head, uma vez por módulo (#4190)
    head = _git("rev-parse", "HEAD")
    _pr(monkeypatch, tmp_path, head, head, "")
    monkeypatch.setattr(revisor, "SAIDA", tmp_path / "saida")
    sandbox = tmp_path / "sandbox-exec"  # passa adiante, como o do `cenario` de test_revisor.py
    sandbox.write_text("#!/bin/sh\nshift 2\nexec \"$@\"\n", encoding="utf-8")
    sandbox.chmod(0o755)
    monkeypatch.setattr(revisor, "SANDBOX", str(sandbox))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-teste-" + "3" * 20)
    monkeypatch.setattr(revisor, "DSH", _dsh(tmp_path))
    monkeypatch.setattr(revisor, "CODEX", _codex(tmp_path))
    _claude(tmp_path)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ.get('PATH', '')}")
    _configurar(monkeypatch, tmp_path, {})
    return tmp_path


def _pr(monkeypatch, t: Path, head: str, base: str, corpo: str) -> None:
    """O PR #7 com esse head; a árvore dele vai a `arvore.txt`, que os falsos respondem."""
    (t / "arvore.txt").write_text(_git("rev-parse", f"{head}^{{tree}}"), encoding="utf-8")
    monkeypatch.setattr(revisor, "gh", lambda *a: json.dumps(
        {"headRefOid": head, "baseRefOid": base, "title": "t", "body": corpo}))


def _configurar(monkeypatch, tmp_path: Path, config: dict) -> None:
    arquivo = tmp_path / "revisor.json"
    modelos = {"deepseek": "deepseek-flash", "codex": "codex-de-teste", "opus": "opus-de-teste", **config}
    arquivo.write_text(json.dumps({"ordem": ["deepseek", "codex", "opus"], "auditor": ["codex", "deepseek"],
                                    "modelos": modelos}), encoding="utf-8")
    monkeypatch.setattr(revisor, "CONFIG", arquivo)


def _rodar(tmp_path: Path, spec_texto: str | None, quem: str | None = None) -> int:
    spec = None
    if spec_texto is not None:
        spec = tmp_path / "spec.md"
        spec.write_text(spec_texto, encoding="utf-8")
    args = type("A", (), {"pr": 7, "revisor": quem, "spec": spec, "sem_publicar": True, "cego": False})
    return revisor.cmd_rodar(args)


def _gravados(rodada: Path) -> list[Path]:
    """Os vereditos gravados (o `.meta.json` ao lado não é veredito)."""
    return [a for a in (rodada / "saida").glob("7-*.json") if not a.name.endswith(".meta.json")]


def _veredito_gravado(rodada: Path) -> dict:
    (arquivo,) = _gravados(rodada)
    return json.loads(arquivo.read_text(encoding="utf-8"))


def _veredito(**extra) -> dict:
    return {"pr": 7, "arvore": "a" * 40, "revisor": "deepseek", "veredito": "APROVA",
            "aceite_rodado": {"comando": "-", "resultado": "passou"}, "achados": [], **extra}


def _modelo_passado_ao_dsh(rodada: Path) -> str | None:
    """O modelo que o `dsh` recebeu de verdade: um `--patch` só, na parte do lançador (o arquivo mora onde o
    `revisor.py` quiser), e o conteúdo é exatamente o overlay da ficha, com uma entrada só (JSON ou YAML):
    `[{id: agent-default-model, config: {provider: deepseek-official, model: <modelo>}}]`. Nenhuma
    entrada a mais (outro plugin trocado ou desligado) e nenhuma chave a mais."""
    argv = (rodada / "dsh_args.txt").read_text(encoding="utf-8").splitlines()
    lancador = argv[:next((i for i, a in enumerate(argv) if a in OPCOES_DO_APP), len(argv))]
    assert argv.count("--patch") == 1 and lancador.count("--patch") == 1, argv
    texto = (rodada / "patch1").read_text(encoding="utf-8")
    try:
        camada = json.loads(texto)
    except ValueError:
        import yaml  # YAML só quando não é JSON

        camada = yaml.safe_load(texto)
    assert isinstance(camada, list) and len(camada) == 1, camada
    (entrada,) = camada
    modelo = entrada.get("config", {}).get("model") if isinstance(entrada, dict) else None
    assert entrada == {"id": "agent-default-model",
                       "config": {"provider": "deepseek-official", "model": modelo}}, entrada
    return modelo


def _paragrafo_da_regra(texto: str) -> bool:
    """Um parágrafo (bloco entre linhas em branco) é exatamente a frase da regra, e nada mais: nem item,
    nem texto que a anule ou a rebaixe no mesmo parágrafo. A ficha (tarefa 3.2) pede "um parágrafo
    próprio com a frase" entre crases, letra fixa; a abrangência (C1 a C11, O1 a O6, K1 a K6) pode ir no
    texto em volta, em outro parágrafo."""
    return any(p.strip() == REGRA for p in re.split(r"\n[ \t]*\n", texto))


# ── Modelo (tarefa 3.1) ──


def test_o_dsh_recebe_o_modelo_da_configuracao_e_o_veredito_grava_o_da_configuracao(rodada, monkeypatch):
    """O modelo da configuração vai no `--patch` e é o que se grava, mesmo que o modelo escreva outro."""
    _configurar(monkeypatch, rodada, {"deepseek": "deepseek-modelo-de-teste"})
    monkeypatch.setattr(revisor, "DSH", _dsh(rodada, extra=MODELO_ESCRITO))
    assert _rodar(rodada, "spec") == 0
    assert _modelo_passado_ao_dsh(rodada) == "deepseek-modelo-de-teste"
    dado = _veredito_gravado(rodada)
    assert dado["revisor"] == "deepseek" and dado.get("modelo") == "deepseek-modelo-de-teste"
    # o que o `veredito` publicaria: valida pelo mesmo caminho e esquema, contra a árvore do HEAD
    assert revisor.validar(dado, pr=7, arvore=_git("rev-parse", "HEAD^{tree}")) == []


def test_com_a_configuracao_do_repositorio_o_dsh_recebe_o_flash(rodada, monkeypatch):
    monkeypatch.setattr(revisor, "CONFIG", CONFIG_DO_REPOSITORIO)
    assert _rodar(rodada, "spec") == 0
    assert _modelo_passado_ao_dsh(rodada) == "deepseek-flash"
    assert _veredito_gravado(rodada).get("modelo") == "deepseek-flash"


def test_o_revisor_json_do_repositorio_declara_o_flash():
    config = json.loads(CONFIG_DO_REPOSITORIO.read_text(encoding="utf-8"))
    assert config.get("modelos", {}).get("deepseek") == "deepseek-flash" and "modelo_deepseek" not in config


@pytest.mark.parametrize("quem", ["codex", "opus"])
def test_codex_e_opus_nao_gravam_modelo(rodada, monkeypatch, quem):
    """Para Codex e Opus o campo fica de fora, mesmo que o modelo o escreva (os falsos o escrevem)."""
    _configurar(monkeypatch, rodada, {"deepseek": "deepseek-modelo-de-teste"})
    assert _rodar(rodada, "spec", quem) == 0
    dado = _veredito_gravado(rodada)
    assert dado["revisor"] == quem and "modelo" not in dado
    assert not (rodada / "dsh_args.txt").exists()  # o dsh nem foi chamado


def test_deepseek_fora_a_reserva_codex_responde_e_nao_grava_modelo(rodada, monkeypatch):
    monkeypatch.setattr(revisor, "DSH", _dsh(rodada, codigo=1))
    assert _rodar(rodada, "spec") == 0
    assert (rodada / "dsh_args.txt").exists()  # o deepseek foi tentado
    dado = _veredito_gravado(rodada)
    # quem respondeu foi o codex (o #4068 anota os caídos: `codex (caídos: deepseek)`)
    assert re.match(r"codex\b", dado["revisor"]) and "modelo" not in dado


def test_modelo_e_opcional_no_esquema_do_veredito():
    """Com `modelo` o veredito vale; sem ele também (os vereditos antigos seguem publicáveis)."""
    assert revisor.validar(_veredito(modelo="deepseek-flash")) == []
    assert revisor.validar(_veredito()) == []
    assert revisor.validar(_veredito(modelo=123))  # o nome de um modelo é string


def test_o_modelo_se_grava_depois_da_validacao(rodada, monkeypatch):
    """A resposta do DeepSeek se valida como veio: `modelo` inválido nela é resposta inválida (duas vezes:
    saída 3, nada gravado), e não some debaixo do modelo da configuração antes da validação."""
    monkeypatch.setattr(revisor, "DSH", _dsh(rodada, extra=', "modelo": 123'))
    assert _rodar(rodada, "spec") == 3
    assert not _gravados(rodada)
    # controle: a mesma resposta com `modelo` string vale, e o gravado é o da configuração
    monkeypatch.setattr(revisor, "DSH", _dsh(rodada, extra=MODELO_ESCRITO))
    assert _rodar(rodada, "spec") == 0
    assert _veredito_gravado(rodada).get("modelo") == "deepseek-flash"


def test_o_esquema_dado_ao_codex_e_o_do_repositorio_sem_modelo(rodada):
    """O modo estrito do codex exige toda propriedade em `required`: ele recebe uma cópia, em `.revisor/`,
    do esquema do repositório sem `modelo`, e nada mais muda."""
    repositorio = json.loads(revisor.SCHEMA.read_text(encoding="utf-8"))
    assert "modelo" in repositorio["properties"] and "modelo" not in repositorio["required"]
    assert _rodar(rodada, "spec", "codex") == 0
    dado = json.loads((rodada / "codex_schema.json").read_text(encoding="utf-8"))
    sem = {k: v for k, v in repositorio["properties"].items() if k != "modelo"}
    assert dado == {**repositorio, "properties": sem}
    assert set(dado["required"]) == set(dado["properties"])
    assert Path((rodada / "codex_schema_path.txt").read_text(encoding="utf-8")).parent.name == ".revisor"


# ── Constituição na ordem (tarefa 3.2) ──


def test_a_ordem_do_agente_tem_a_regra_num_paragrafo_proprio():
    assert _paragrafo_da_regra((revisor.ROOT / revisor.ORDEM).read_text(encoding="utf-8"))
    assert _paragrafo_da_regra(revisor.ordem_do_revisor())


@pytest.mark.parametrize(("spec", "depois"), [s[1:] for s in SPECS], ids=[s[0] for s in SPECS])
def test_spec_por_arquivo_leva_a_secao_constituicao_ate_o_proximo_cabecalho(rodada, spec, depois):
    assert _rodar(rodada, spec) == 0
    ordem = (rodada / "ordem.md").read_text(encoding="utf-8")
    pedido = (rodada / "dsh_stdin.txt").read_text(encoding="utf-8")
    for texto in (ordem, pedido):  # o arquivo da ordem e o pedido que o revisor lê trazem o mesmo texto
        assert SECAO in texto  # a seção inteira, letra por letra
        for fora in ["Texto-da-jornada", *depois]:  # só a seção, nada antes nem depois dela
            assert fora not in texto
    assert _paragrafo_da_regra(ordem)


def test_spec_sem_a_secao_nao_leva_texto_de_lei_mas_a_regra_continua(rodada):
    assert _rodar(rodada, "# Spec\n\n## Jornada\nTexto-que-nao-entra-na-ordem.\n") == 0
    ordem = (rodada / "ordem.md").read_text(encoding="utf-8")
    assert "Texto-que-nao-entra-na-ordem" not in ordem
    assert _paragrafo_da_regra(ordem)


def _commit_com(tmp_path: Path, arquivos: dict[str, str]) -> str:
    """Um commit solto, filho do HEAD, com cada caminho trocado pelo texto dado (o head de um PR falso)."""
    env = {**os.environ, "GIT_INDEX_FILE": str(tmp_path / "index"), "GIT_AUTHOR_NAME": "aceite",
           "GIT_AUTHOR_EMAIL": "aceite@example.invalid", "GIT_COMMITTER_NAME": "aceite",
           "GIT_COMMITTER_EMAIL": "aceite@example.invalid"}
    _git("read-tree", "HEAD", env=env)
    for caminho, texto in arquivos.items():
        blob = _git("hash-object", "-w", "--stdin", input=texto, env=env)
        _git("update-index", "--cacheinfo", f"100644,{blob},{caminho}", env=env)
    arvore = _git("write-tree", env=env)
    return _git("commit-tree", arvore, "-p", "HEAD", "-m", "PR falso do aceite da DEV-2026-172", env=env)


def _aberta(texto: str) -> str:
    """A ficha com `estado` ABERTA, como o PR de uma tarefa a vê (a 172 já fechou no `main`). Mudar só o valor de
    `estado` não faz do PR uma auditoria (`revisor.fichas_mudadas`, §3.7)."""
    return re.sub(r'("estado"\s*:\s*)"[^"]*"', r'\1"ABERTA"', texto, count=1)


@pytest.mark.parametrize("muda_o_campo", [False, True], ids=["muda_a_lei", "muda_a_lei_e_o_campo"])
def test_spec_de_ficha_leva_a_constituicao_do_campo_da_ficha_no_main(rodada, monkeypatch, muda_o_campo):
    """A ordem traz `brief.constituicao(campo, revisor.ROOT)`: o campo da ficha no `main` (o checkout que roda
    o revisor e a base do PR) e a lei do `main`, nunca as da cópia do PR. O PR que muda a Constituição ou os
    princípios não muda o que o julga; o que muda também o campo da própria ficha vira auditoria da ficha
    (DEV-2026-185, §3.7): quem responde é o auditor, e a ordem não leva lei nenhuma, nem a do PR."""
    texto_main = (revisor.ROOT / FICHA).read_text(encoding="utf-8")
    campo_main = cabecalho(texto_main)["constituicao"]
    esperado = brief.constituicao(campo_main, revisor.ROOT)
    # o PR troca o campo por uma citação cujo cabeçalho a do main não traz
    trocas = {"principios-omotenashi-kaizen.md#k6-o-ciclo-fecha": "### K6.", "constitution.md#7-emendas": "## 7. "}
    campo_pr, cabecalho_pr = next((c, h) for c, h in trocas.items() if h not in esperado)
    texto_pr = _aberta(texto_main).replace(
        f'"constituicao": {json.dumps(campo_main, ensure_ascii=False)}', f'"constituicao": ["{campo_pr}"]', 1)
    assert cabecalho(texto_pr)["constituicao"] == [campo_pr]
    # o PR também muda a lei: as perguntas da §0 (que todo brief traz) e os cabeçalhos dos princípios
    constituicao_main = (revisor.ROOT / CONSTITUICAO).read_text(encoding="utf-8")
    principios_main = (revisor.ROOT / PRINCIPIOS).read_text(encoding="utf-8")
    assert constituicao_main.count("\n1. A pessoa") == 1 and "\n### " in principios_main
    head = _commit_com(rodada, {
        FICHA: texto_pr if muda_o_campo else _aberta(texto_main),
        CONSTITUICAO: constituicao_main.replace("\n1. A pessoa", f"\n1. {LEI_DO_PR} A pessoa"),
        PRINCIPIOS: principios_main.replace("\n### ", f"\n### {LEI_DO_PR} "),
    })
    # a 172 está FECHADA no origin/main: as frentes do PR vêm do main (#4016), então o main dela é a reaberta
    main = rodada / "main"
    shutil.copytree(revisor.ROOT / "docs/coordination", main / "docs/coordination")
    (main / FICHA).parent.mkdir(parents=True)
    (main / FICHA).write_text(texto_pr if muda_o_campo else _aberta(texto_main), encoding="utf-8")
    monkeypatch.setattr(revisor, "frentes_do_main", lambda root=None: contextlib.nullcontext(main))
    _pr(monkeypatch, rodada, head, _git("rev-parse", "HEAD"), "Compromisso: DEV-2026-172\nTarefa: 3\n")
    assert _rodar(rodada, None) == 0
    ordem = (rodada / "ordem.md").read_text(encoding="utf-8")
    # na auditoria responde o primeiro auditor (o codex falso); fora dela, o primeiro da ordem (o dsh falso)
    pedido = (rodada / ("codex_stdin.txt" if muda_o_campo else "dsh_stdin.txt")).read_text(encoding="utf-8")
    assert _veredito_gravado(rodada)["revisor"] == ("codex" if muda_o_campo else "deepseek")
    for texto in (ordem, pedido):
        assert (esperado in texto) is not muda_o_campo
        assert LEI_DO_PR not in texto
        assert not re.search(rf"^{re.escape(cabecalho_pr)}", texto, re.MULTILINE)
    assert _paragrafo_da_regra(ordem)


# ── Custo guardado (DEV-2026-209, #4190): a cópia do head se monta uma vez por módulo ──


def test_a_copia_do_head_se_monta_uma_vez_por_modulo(rodada):
    assert _rodar(rodada, "spec") == 0
    assert _rodar(rodada, "spec") == 0
    assert revisor.na_copia.montagens.count(_git("rev-parse", "HEAD")) == 1


def test_a_chamada_aninhada_no_mesmo_head_tem_copia_propria(rodada):
    """A medição da auditoria roda dentro da revisão, no mesmo head: no produto ela tem cópia própria, e aqui também."""
    head, vistas = _git("rev-parse", "HEAD"), []

    def dentro(copia: Path) -> None:
        vistas.append(copia)
        assert copia.is_dir()

    def fora(copia: Path) -> None:
        vistas.append(copia)
        revisor.na_copia(revisor.ROOT, head, dentro)

    revisor.na_copia(revisor.ROOT, head, fora)
    de_fora, de_dentro = vistas
    assert de_fora != de_dentro
    assert de_fora.is_dir()  # a guardada
    assert not de_dentro.exists()  # a própria, apagada ao fim


def test_a_copia_guardada_e_so_do_repositorio_e_solta_o_head_que_falhou(rodada, tmp_path):
    head = _git("rev-parse", "HEAD")

    def falha(copia: Path) -> None:
        raise RuntimeError("o chamar falhou")

    with pytest.raises(RuntimeError):
        revisor.na_copia(revisor.ROOT, head, falha)
    copia = revisor.na_copia(revisor.ROOT, head, lambda c: c)
    assert copia.is_dir() and revisor.na_copia.montagens.count(head) == 1
    # outro repositório: a função real, cópia própria que some ao fim
    repo = tmp_path / "outro"
    repo.mkdir()
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    git = ["git", "-c", "user.name=aceite", "-c", "user.email=aceite@example.invalid", "-C", str(repo)]
    for args in (["init", "-q"], ["add", "a.txt"], ["commit", "-q", "-m", "um"]):
        subprocess.run([*git, *args], check=True, capture_output=True)
    sha = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    outra = revisor.na_copia(repo, sha, lambda c: c)
    assert not outra.exists() and sha not in revisor.na_copia.montagens


def test_o_check_fast_nomeia_este_teste_quando_o_que_ele_le_muda():
    """DEV-2026-225 (#4215): o check-fast escolhe este teste pelo que ele lê do checkout e o nomeia pesado."""
    import local_ci

    este = "scripts/tests/test_constituicao_no_revisor.py"
    caminhos = (".claude/agents/revisor.md", "docs/constitution.md", "docs/frentes/DEV-2026-172.md",
                "docs/reference/principios-omotenashi-kaizen.md", "scripts/revisor.json", "scripts/revisor.schema.json")
    for caminho in caminhos:
        assert este in local_ci.focused_tests(revisor.ROOT, [caminho]).get(".", []), caminho
    # a declaração exata, não só a pertença: `EXERCISES = ("**",)` ou outro `HEAVY` reprovam (DEV-2026-231)
    exercicio = local_ci.scripts_tests_exercising(revisor.ROOT)[este]
    assert exercicio.patterns == caminhos
    assert exercicio.heavy == ("cada head que o teste revisa monta uma cópia da árvore inteira pelo git archive, e o teste "
                               "revisa vários (DEV-2026-225)")
