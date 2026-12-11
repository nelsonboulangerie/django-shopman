"""Aceite do reparo das duas lacunas da auditoria #4371 na ficha fechada DEV-2026-246.

A auditoria do PR #4370, na árvore f09786d7a2bd, mediu duas lacunas na ficha que descreveu o teto de rodadas da
auditoria:

1. um status `revisor` sem marca, publicado antes da DEV-2026-246, contaria ou não: o `## Pronto é` manda não
   contar, o `## Contrato` manda contar como hoje e a `## Decisão a confirmar` fecha a escolha em contar;
2. o aceite só provava um `gh` que falha antes de ler o PR, então uma implementação que engolisse a falha do
   GraphQL dos force-push, do compare ou dos `/statuses` paginados passaria e zeraria o teto, perdendo K2.

O comportamento do `main` já está correto nas duas: `rodadas_publicadas` conta o status sem marca e as três
leituras deixam o erro subir. A ficha fechada não é reescrita (#4991): a decisão mora na ficha do reparo e neste
aceite, que roda os testes vivos e confere as linhas que produzem o comportamento.

Este arquivo falha por `AssertionError` no `main` de antes (a ficha do reparo e o teste novo não existem) e passa
neste PR. Lê `docs/` e `scripts/`; não toca rede, banco nem browser.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1103.md"
FICHA_AUDITADA = RAIZ / "docs/frentes/DEV-2026-246.md"
LEDGER = RAIZ / "docs/coordination/commitments/DEV-2026-1103.json"
REVISOR = RAIZ / "scripts/revisor.py"
TESTE = RAIZ / "scripts/tests/test_revisor_validar_cedo.py"
ACEITE = "docs/tests/test_lacunas_4371.py"

# O retrato histórico da ficha fechada: o `## Pronto é` continua exigindo a marca e o `## Contrato` continua
# mandando contar o status sem marca. A decisão da `## Decisão a confirmar` é a que vale, e a ficha fechada não é
# reescrita (#4991). Os comandos rodam a ficha auditada como ela está no `main`.
RETRATO_DA_ISSUE = (
    "sed -n '47p' docs/frentes/DEV-2026-246.md | grep -qF 'de auditoria deste PR'",
    "sed -n '81,83p' docs/frentes/DEV-2026-246.md | grep -qF 'conta como hoje'",
    "sed -n '118,123p' docs/frentes/DEV-2026-246.md | grep -qF 'O status sem marca'",
)


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _plano(texto: str) -> str:
    return " ".join(texto.split())


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _funcao(texto: str, nome: str) -> str:
    """O corpo da função `nome` até a próxima `def` de coluna zero."""
    inicio = texto.index(f"def {nome}(")
    fim = texto.find("\ndef ", inicio)
    return texto[inicio:fim if fim >= 0 else len(texto)]


def _decisao(numero: int) -> str:
    texto = _texto(FICHA)
    inicio = texto.find("## Lacunas da auditoria #4371")
    assert inicio >= 0, "a ficha do reparo não registra as lacunas da #4371"
    secao = texto[inicio:]
    marcador = f"- Lacuna {numero} ("
    inicio = secao.find(marcador)
    assert inicio >= 0, f"a ficha do reparo não separa a lacuna {numero}"
    fim = secao.find("\n- Lacuna ", inicio + 1)
    return _plano(secao[inicio:fim if fim >= 0 else len(secao)])


def _rodar(comando: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", comando], cwd=RAIZ, capture_output=True, text=True, timeout=60)


def _prova_viva(*ids: str) -> None:
    """Roda os testes de `scripts/tests/test_revisor_validar_cedo.py` que travam as duas decisões.

    A prova é a saída do próprio pytest: `failed`, `error`, `skipped`, `xfailed`, `xpassed` ou `deselected`
    reprovam, e tem de haver ao menos um `passed`. Nada de ler a suíte para adivinhar um marcador.
    """
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-p", "no:django", "-p", "no:cacheprovider", "-q",
             *(f"scripts/tests/test_revisor_validar_cedo.py::{i}" for i in ids)],
            cwd=RAIZ, capture_output=True, text=True, timeout=180,
        )
    except subprocess.TimeoutExpired as exc:
        raise AssertionError(f"a prova viva {ids} passou de 180s") from exc
    assert proc.returncode == 0, (ids, proc.stdout[-1500:], proc.stderr[-1500:])
    saida = proc.stdout + proc.stderr
    assert not re.search(r"\b\d+ (failed|error|errors|skipped|xfailed|xpassed|deselected)\b", saida), (
        f"a prova viva {ids} não rodou tudo verde: {saida[-800:]}"
    )
    assert re.search(r"\b\d+ passed\b", saida), f"a prova viva {ids} não rodou teste nenhum"


def test_lacuna_1_o_status_sem_marca_conta_como_hoje():
    decisao = _decisao(1)
    assert "conta como hoje" in decisao
    assert "#4991" in decisao

    revisor_txt = _texto(REVISOR)
    trecho = _funcao(revisor_txt, "rodadas_publicadas")
    assert 'm[2] is None or (int(m[2]) == pr and m[3] == "auditoria")' in trecho, (
        "o status sem marca deixou de contar no teto"
    )
    assert "Status sem marca é anterior à DEV-2026-246 e conta como antes." in _plano(revisor_txt), (
        "a docstring de rodadas_publicadas perdeu a decisão do status sem marca"
    )

    teste = _texto(TESTE)
    assert "def test_status_sem_marca_conta_como_hoje():" in teste, "o teste-trava do status sem marca não existe"
    assert '_status("1", marca=None)' in teste, "o caso do status sem marca saiu do teste misto de rodadas_publicadas"

    _prova_viva("test_status_sem_marca_conta_como_hoje", "test_rodadas_publicadas_conta_arvores_distintas_com_status_do_revisor")


def test_lacuna_2_cada_leitura_depois_do_pr_sobe_o_erro():
    decisao = _decisao(2)
    assert "GraphQL" in decisao and "compare" in decisao and "/statuses" in decisao
    assert "#4991" in decisao

    revisor_txt = _texto(REVISOR)
    commits = _funcao(revisor_txt, "commits_que_o_pr_teve")
    rodadas = _funcao(revisor_txt, "rodadas_publicadas")
    for trecho in (commits, rodadas):
        assert "except" not in trecho, "uma leitura passou a engolir a falha do gh"
    assert 'paginas = json.loads(gh("api", "graphql", "--paginate", "--slurp", "-f", f"query={FORCE_PUSHES}"' in commits, (
        "o GraphQL dos force-push deixou de subir direto"
    )
    assert 'historico = json.loads(gh("api", "--paginate", "--slurp", f"repos/{REPO_SLUG}/compare/' in commits, (
        "o compare deixou de subir direto"
    )
    assert ('paginas = json.loads(gh("api", "--paginate", "--slurp", '
            'f"repos/{REPO_SLUG}/commits/{oid}/statuses?per_page=100"))') in rodadas, (
        "os /statuses paginados deixaram de subir direto"
    )

    teste = _texto(TESTE)
    assert '@pytest.mark.parametrize("ponto", ["force-push", "compare", "statuses"])' in teste, (
        "o teste novo não distingue os três pontos de falha"
    )
    assert "def test_rodadas_publicadas_sobe_o_erro_de_cada_leitura_depois_do_pr(ponto):" in teste, (
        "o teste novo da propagação não existe"
    )

    _prova_viva("test_rodadas_publicadas_sobe_o_erro_de_cada_leitura_depois_do_pr")


def test_o_retrato_historico_da_ficha_fechada():
    """Os comandos da issue continuam medindo a ficha fechada como ela está; o reparo não a reescreve (#4991)."""
    for comando in RETRATO_DA_ISSUE:
        proc = _rodar(comando)
        assert proc.returncode == 0, (comando, "a ficha fechada perdeu a frase histórica", proc.stdout[-800:])
        assert proc.stderr.strip() == "", (comando, "o comando falhou por exceção", proc.stderr[-800:])


def test_a_ficha_fechada_nao_e_reescrita():
    bruto = _texto(FICHA_AUDITADA)
    ficha = _cabecalho(bruto)
    assert ficha["estado"] == "FECHADA"
    assert len(ficha["provas"]) == 12, "a ficha fechada perdeu ou ganhou provas no reparo"
    texto = _plano(bruto)
    assert "de auditoria deste PR" in texto, "o Pronto é histórico da ficha fechada foi reescrito"
    assert "conta como hoje" in texto, "o Contrato histórico da ficha fechada foi reescrito"
    assert "O status sem marca (publicado antes desta frente) conta como hoje" in texto, (
        "a Decisão a confirmar da ficha fechada foi reescrita"
    )


def test_a_ficha_do_reparo_entra_fechada_e_o_compromisso_feito():
    ficha = _cabecalho(_texto(FICHA))
    assert ficha["id"] == "DEV-2026-1103"
    assert ficha["tipo"] == "reparo"
    assert ficha["estado"] == "FECHADA"
    assert ficha["trilho"] == "rapido"
    assert ficha["aceite"] == [ACEITE]
    assert len(ficha["tarefas"]) == 1
    tarefa = ficha["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    assert ACEITE in tarefa["pode_tocar"]
    assert "scripts/tests/test_revisor_validar_cedo.py" in tarefa["pode_tocar"]

    ledger = json.loads(_texto(LEDGER))
    assert ledger["id"] == "DEV-2026-1103"
    assert ledger["estado"] == "FEITO"
    assert ledger["prova"].startswith("PR #"), "o compromisso FEITO cita o PR da prova"
