"""Aceite da DEV-2026-172, tarefa 3: o revisor leva o modelo da configuração e a Constituição.

Escrito antes do código (§3.4 da spec do esquema): falha hoje e o arquivo se chama `pendente_test_*`,
fora do `make test`. A execução o renomeia para `test_*` quando o código passa.
Sem Django: roda com ``-p no:django``.

Como o modelo chega ao `dsh`: o perfil `headless` não tem opção de modelo (`dsh --profile headless
--model x` sai com "error: unknown option '--model'"). O modelo mora na configuração do plugin
`agent-default-model` (`provider` e `model`, os dois obrigatórios), e a única troca por chamada é a
camada `--patch <arquivo>` do lançador, antes das opções do app (depois delas: "unknown option
'--patch'"). Conferido com o `dsh` instalado em 04/12: `--patch` com `[{"id": "agent-default-model",
"config": {"provider": "deepseek-official", "model": "deepseek-flash"}}]` sobe; só com `model`, o
plugin não ativa ("1 required plugin did not activate").
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import revisor  # noqa: E402

SECAO = (
    "1. Primeira-pergunta-da-lei?\n"
    "2. Segunda-pergunta-da-lei?\n\n"
    "### O1. Trecho-citado-da-lei\n\n"
    "Corpo-do-O1, que vem inteiro.\n\n"
    "### K1. Segundo-trecho-da-lei\n\n"
    "Corpo-do-K1, a última linha da seção."
)
SPEC_COM = f"# Spec\n\n## Jornada\nTexto-da-jornada.\n\n## Constituição\n{SECAO}\n\n## Outra\nfim-da-spec\n"


def _secao_zero() -> str:
    """O bloco `## 0. Princípios do produto` da Constituição real, até o `## 1.`."""
    doc = (revisor.ROOT / "docs/constitution.md").read_text(encoding="utf-8")
    return re.search(r"^## 0\. .*?(?=^## )", doc, re.MULTILINE | re.DOTALL).group(0).rstrip()


# Como o brief entrega uma ficha que cita a §0 (a própria DEV-2026-172): o bloco copiado traz o
# cabeçalho `## 0.` do documento, e a seção do brief só acaba no próximo cabeçalho do brief.
SECAO_COM_A_0 = f"1. Primeira-pergunta-da-lei?\n2. Segunda-pergunta-da-lei?\n\n{_secao_zero()}"
SPEC_COM_A_0 = (f"# Brief\n\n## Jornada\nTexto-da-jornada.\n\n## Constituição\n{SECAO_COM_A_0}\n\n"
                "## Teto de linhas adicionadas\nfim-da-spec\n")
# opções do app `headless`: o que vem antes da primeira delas é do lançador (`--profile`, `--patch`)
OPCOES_DO_APP = {"--json", "--session-id", "--permission-mode", "--approval-policy", "--add-dir", "-"}


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=revisor.ROOT, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def rodada(tmp_path, monkeypatch):
    """`cmd_rodar` com um `dsh` falso que grava os argumentos, o pedido (stdin), a ordem e o conteúdo
    de cada `--patch`, na hora da chamada."""
    head, arvore = _git("rev-parse", "HEAD"), _git("rev-parse", "HEAD^{tree}")
    monkeypatch.setattr(revisor, "gh", lambda *a: json.dumps(
        {"headRefOid": head, "baseRefOid": head, "title": "t", "body": ""}))
    monkeypatch.setattr(revisor, "SAIDA", tmp_path / "saida")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-teste-" + "3" * 20)
    resposta = json.dumps({"pr": 7, "arvore": arvore, "revisor": "deepseek", "veredito": "APROVA",
                           "aceite_rodado": {"comando": "-", "resultado": "passou"}, "achados": []})
    dsh = tmp_path / "dsh"
    dsh.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$@\" > '{tmp_path}/args.txt'\n"
        f"cat > '{tmp_path}/stdin.txt'\n"
        f"cp .revisor/ordem.md '{tmp_path}/ordem.md'\n"
        "n=0; anterior=''\n"
        "for a in \"$@\"; do\n"
        f"  if [ \"$anterior\" = '--patch' ]; then n=$((n+1)); cp \"$a\" '{tmp_path}/patch'$n; fi\n"
        "  anterior=\"$a\"\n"
        "done\n"
        f"cat <<'FIM'\n{resposta}\nFIM\n")
    dsh.chmod(0o755)
    monkeypatch.setattr(revisor, "DSH", str(dsh))
    return tmp_path


def _modelo_passado_ao_dsh(rodada: Path) -> str | None:
    """O modelo que o `dsh` recebeu de verdade: a camada `--patch`, na parte do lançador, que dá ao
    `agent-default-model` um `provider` e o `model` (JSON ou YAML, como o `dsh` aceita)."""
    argv = (rodada / "args.txt").read_text(encoding="utf-8").splitlines()
    lancador = argv[:next((i for i, a in enumerate(argv) if a in OPCOES_DO_APP), len(argv))]
    modelo = None
    for n in range(1, lancador.count("--patch") + 1):
        texto = (rodada / f"patch{n}").read_text(encoding="utf-8")
        try:
            camada = json.loads(texto)
        except ValueError:
            import yaml  # YAML só quando não é JSON

            camada = yaml.safe_load(texto)
        for entrada in camada if isinstance(camada, list) else []:
            if not isinstance(entrada, dict) or entrada.get("id") != "agent-default-model":
                continue
            config = entrada.get("config")
            if isinstance(config, dict):
                assert isinstance(config.get("provider"), str) and config["provider"], "o plugin exige provider"
                modelo = config.get("model")
    return modelo


def _configurar(monkeypatch, tmp_path: Path, config: dict) -> None:
    arquivo = tmp_path / "revisor.json"
    arquivo.write_text(json.dumps({"revisor": "deepseek", "reserva": "codex", **config}), encoding="utf-8")
    monkeypatch.setattr(revisor, "CONFIG", arquivo)


def _rodar(tmp_path: Path, spec_texto: str) -> int:
    spec = tmp_path / "spec.md"
    spec.write_text(spec_texto, encoding="utf-8")
    args = type("A", (), {"pr": 7, "revisor": "deepseek", "spec": spec, "sem_publicar": True, "cego": False})
    return revisor.cmd_rodar(args)


def _veredito_gravado(rodada: Path) -> dict:
    return json.loads(next((rodada / "saida").glob("7-*.json")).read_text(encoding="utf-8"))


def _veredito(achados: list[dict]) -> dict:
    return {"pr": 7, "arvore": "a" * 40, "revisor": "deepseek", "veredito": "APROVA",
            "aceite_rodado": {"comando": "-", "resultado": "passou"}, "achados": achados}


# ── Modelo (tarefa 3.1) ──


def test_o_dsh_recebe_o_modelo_da_configuracao_e_o_veredito_o_grava(rodada, monkeypatch):
    _configurar(monkeypatch, rodada, {"modelo_deepseek": "deepseek-modelo-de-teste"})
    assert _rodar(rodada, "spec") == 0
    assert _modelo_passado_ao_dsh(rodada) == "deepseek-modelo-de-teste"
    dado = _veredito_gravado(rodada)
    assert dado.get("modelo") == "deepseek-modelo-de-teste"
    # o que o `veredito` publicaria: valida pelo mesmo caminho e esquema, contra a árvore do HEAD
    assert revisor.validar(dado, pr=7, arvore=_git("rev-parse", "HEAD^{tree}")) == []


def test_sem_modelo_na_configuracao_o_padrao_e_o_flash(rodada, monkeypatch):
    _configurar(monkeypatch, rodada, {})
    assert _rodar(rodada, "spec") == 0
    assert _modelo_passado_ao_dsh(rodada) == "deepseek-flash"
    assert _veredito_gravado(rodada).get("modelo") == "deepseek-flash"


def test_o_revisor_json_do_repositorio_declara_o_flash():
    config = json.loads(revisor.CONFIG.read_text(encoding="utf-8"))
    assert config.get("modelo_deepseek") == "deepseek-flash"


def test_modelo_e_opcional_no_esquema_do_veredito():
    """Com `modelo` o veredito vale; sem ele também (os vereditos antigos seguem publicáveis)."""
    assert revisor.validar({**_veredito([]), "modelo": "deepseek-flash"}) == []
    assert revisor.validar(_veredito([])) == []


# ── Constituição na ordem (tarefa 3.2) ──


def _frases(texto: str) -> list[str]:
    return [f for f in re.split(r"(?<=[.!?])\s+|\n\s*\n", texto) if f.strip()]


def _regra_da_gravidade(ordem: str) -> bool:
    """Uma frase liga a violação de invariante citada a `importante` (não soltas no arquivo)."""
    return any(re.search(r"invariantes? citadas?", f, re.IGNORECASE) and "importante" in f.lower()
               for f in _frases(ordem))


@pytest.mark.parametrize(("spec", "secao"), [(SPEC_COM, SECAO), (SPEC_COM_A_0, SECAO_COM_A_0)],
                         ids=["blocos_de_codigo", "bloco_da_secao_0"])
def test_a_ordem_traz_a_secao_constituicao_inteira_da_spec_e_a_regra_da_gravidade(rodada, monkeypatch, spec, secao):
    _configurar(monkeypatch, rodada, {})
    assert _rodar(rodada, spec) == 0
    ordem = (rodada / "ordem.md").read_text(encoding="utf-8")
    pedido = (rodada / "stdin.txt").read_text(encoding="utf-8")
    for texto in (ordem, pedido):  # o arquivo da ordem e o pedido que o revisor lê trazem o mesmo texto
        assert secao in texto  # a seção inteira, com os cabeçalhos dela, letra por letra
        assert "fim-da-spec" not in texto and "Texto-da-jornada" not in texto  # só a seção, não a spec
    assert _regra_da_gravidade(ordem)


def test_spec_sem_a_secao_nao_leva_texto_de_lei_mas_a_regra_continua(rodada, monkeypatch):
    _configurar(monkeypatch, rodada, {})
    assert _rodar(rodada, "# Spec\n\n## Jornada\nTexto-que-nao-entra-na-ordem.\n") == 0
    ordem = (rodada / "ordem.md").read_text(encoding="utf-8")
    assert "Texto-que-nao-entra-na-ordem" not in ordem
    assert _regra_da_gravidade(ordem)


# ── Teto de achados (tarefa 3.3) ──


def test_o_veredito_aceita_quinze_achados_e_recusa_dezesseis_e_a_ordem_nao_corta_em_cinco():
    achado = {"arquivo": "a.py", "linha": 1, "gravidade": "menor", "certeza": "SUSPEITA", "cenario": "x"}
    assert revisor.validar(_veredito([achado] * 15)) == []
    assert revisor.validar(_veredito([achado] * 16))
    ordem = revisor.ordem_do_revisor()
    assert not re.search(r"at[ée]\s+(cinco|5)\b|\b(cinco|5)\s+achados", ordem, re.IGNORECASE)
