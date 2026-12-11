"""Aceite só de docs das 23 lacunas da auditoria #4858 na ficha DEV-2026-311.

A auditoria do PR #4850 publicou cinco lacunas no corpo da #4858 e dezoito nos três comentários. O
revisor do PR #4986 mediu mais seis. As lacunas 1 a 8, 10 a 14 e 17 a 21 já tinham decisão no texto ou
no código e viram trava; as lacunas 9, 15, 16, 22 e 23 e os seis achados ganham o contrato que faltava.
O teste lê a ficha e os arquivos reais, sem executar Vitest, Django, banco ou rede.

No `main` de antes (bd50d1803) este arquivo falha por `AssertionError` porque a seção de decisões e o
texto do `:calm`, do `@retry`, do `disabled`, do typecheck e do `e.message` ainda não existem. Com a
ficha corrigida, passa.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
FICHA = Path(os.environ.get("LACUNAS_4858_FICHA") or RAIZ / "docs/frentes/DEV-2026-311.md")
FICHA_DO_REPARO = RAIZ / "docs/frentes/DEV-2026-1067.md"
COMPROMISSO = RAIZ / "docs/coordination/commitments/DEV-2026-1067.json"
HTTP_ERROR = RAIZ / "surfaces/operator-kit/app/utils/httpError.ts"
SCREEN_STATE = RAIZ / "surfaces/operator-kit/app/presentation/screenState.ts"
HEADER = RAIZ / "surfaces/operator-kit/app/components/OperatorPageHeader.vue"
TESTE_SAIDA = RAIZ / "surfaces/operator-kit/tests/components/OperatorScreenState.saida.test.ts"
TESTE_O2 = RAIZ / "surfaces/operator-kit/tests/o2_saidas.test.ts"
GUARDA_CRU = RAIZ / "surfaces/operator-kit/tests/guardrails.rawErrorMessage.test.ts"
GUARDA_ESTADO = RAIZ / "surfaces/operator-kit/tests/guardrails.screenStateExit.test.ts"
PACOTE = RAIZ / "surfaces/operator-kit/package.json"

# (número, origem na issue, fragmentos que a decisão precisa ter)
LACUNAS = (
    (1, "corpo, linha 356", ("da casa", "trim", "lista fechada", "Falha ao salvar o pedido")),
    (2, "corpo, linha 317", ("DOMException", "Network request failed", "inglês técnico")),
    (3, "corpo, linha 320", ("secondaryAction", "screenExitUsable", 'to: ""')),
    (4, "corpo, linha 323", ("descrição", "causa nova", "título")),
    (5, "corpo, linha 328", ("forbidden", "exit", "calm")),
    (6, "comentário, linha 420", (":color", "warning", "success", "O2")),
    (7, "comentário, linha 411", ("String(error)", "(error as Error).message", "error?.message")),
    (8, "comentário, linha 345", ("rótulo", "branco", "screenExitUsable")),
    (9, "comentário, linha 368", (":calm", "vazia", "texto")),
    (10, "comentário, linha 357", ("to", "espaços", "screenExitUsable")),
    (11, "comentário, linha 354", ("screenNoAction", "trim", '" "')),
    (12, "comentário, linha 358", ("JSON", "[id, título, descrição]", "colidem")),
    (13, "comentário, linha 371", ("ECONNRESET", "sem diferenciar maiúsculas")),
    (14, "comentário, linha 346", ("conta sem app", "responsável", "próximo passo")),
    (15, "comentário, linha 424", ("@retry", "() => {}", "não é vazia")),
    (16, "comentário, linha 423", ("disabled", "#actions", "acionável")),
    (17, "comentário, linha 334", ("socket hang up", "Network request failed")),
    (18, "comentário, linha 341", ("mesma id", "descrição nova")),
    (19, "comentário, linha 340", ("A e B", "poda", "por chave")),
    (20, "comentário, linha 345", ("onSelect", "sem `to`", "clique")),
    (21, "comentário, linha 344", ("forbidden", "exit", "calm")),
    (22, "comentário, linha 331", ("npm run typecheck", "vue-tsc", "união")),
    (23, "comentário, linha 427", ("e.message", "e?.message", "err")),
)

# (número, origem no revisor, fragmentos que a decisão precisa ter)
ACHADOS = (
    (1, "linha 530", ("runtime", "lança", "calm")),
    (2, "linha 543", ("@retry", "() => null", "function () {}", "async () => {}")),
    (3, "linha 545", (":disabled", "literal `false`", "acionável")),
    (4, "linha 559", ("catch", "failure", "não há lista fixa")),
    (5, "linha 557", ("typecheck", "aceite", "vue-tsc")),
    (6, "linha 429", (":exit", "runtime", "screenExitUsable", "lança")),
)


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _trecho(texto: str, inicio: str, fim: str) -> str:
    """O trecho entre dois marcadores, com espaços normalizados: o ponto exato do contrato."""
    assert inicio in texto, f"a ficha não tem {inicio!r}"
    depois = texto.split(inicio, 1)[1]
    assert fim in depois, f"a ficha não tem {fim!r} depois de {inicio!r}"
    return " ".join(depois.split(fim, 1)[0].split())


def _decisao(texto: str, numero: int) -> str:
    marcador = f"- Lacuna {numero} ("
    inicio = texto.find(marcador)
    assert inicio >= 0, f"a ficha não separa a lacuna {numero}"
    fim = texto.find("\n- Lacuna ", inicio + 1)
    return " ".join(texto[inicio:fim if fim >= 0 else len(texto)].split())


def _achado(texto: str, numero: int) -> str:
    marcador = f"- Achado {numero} ("
    inicio = texto.find(marcador)
    assert inicio >= 0, f"a ficha não separa o achado {numero}"
    fim = texto.find("\n- Achado ", inicio + 1)
    return " ".join(texto[inicio:fim if fim >= 0 else len(texto)].split())


@pytest.mark.parametrize(("numero", "origem", "fragmentos"), LACUNAS)
def test_lacuna_decidida(numero: int, origem: str, fragmentos: tuple[str, ...]) -> None:
    texto = _texto(FICHA)
    assert "## Decisões da auditoria #4858" in texto, "a ficha não registra a decisão da auditoria"
    trecho = _decisao(texto, numero)
    assert f"Lacuna {numero} ({origem})" in trecho, f"a ficha não separa a lacuna {numero}"
    for fragmento in fragmentos:
        assert fragmento in trecho, f"a lacuna {numero} não decide {fragmento!r}"


@pytest.mark.parametrize(("numero", "origem", "fragmentos"), ACHADOS)
def test_achado_decidido(numero: int, origem: str, fragmentos: tuple[str, ...]) -> None:
    texto = _texto(FICHA)
    assert "### Achados do revisor da #4858" in texto, "a ficha não registra os achados do revisor"
    trecho = _achado(texto, numero)
    assert f"Achado {numero} ({origem})" in trecho, f"a ficha não separa o achado {numero}"
    for fragmento in fragmentos:
        assert fragmento in trecho, f"o achado {numero} não decide {fragmento!r}"


def test_o_calm_dinamico_e_o_retry_vazio_estao_no_contrato():
    contrato = _trecho(_texto(FICHA), "### Tarefa 4", "## Constituição")
    for marca in ("`:calm` com expressão vazia", "`:calm` com texto passa", '@retry="() => {}"', "`disabled`"):
        assert marca in contrato, f"o contrato da tarefa 4 não diz {marca!r}"


def test_o_typecheck_entra_na_prova_da_uniao():
    notas = _trecho(_texto(FICHA), "### Tarefa 2\nBranch", "### Tarefa 3")
    assert "npm run typecheck" in notas
    assert "vue-tsc" in notas
    aceite = _cabecalho(_texto(FICHA))["aceite"]
    assert any("typecheck" in item for item in aceite), "o aceite da ficha não roda o typecheck"
    pacote = _texto(PACOTE)
    assert '"typecheck"' in pacote and "vue-tsc" in pacote, "o operator-kit não tem o typecheck da união"


def test_o_typecheck_roda_quando_a_superficie_esta_instalada():
    """A prova executável: com a superfície instalada, o vue-tsc roda; sem ela, o CI tem o passo."""
    import subprocess

    raiz = RAIZ / "surfaces/operator-kit"
    if not (raiz / "node_modules").is_dir():
        assert "typecheck" in _texto(RAIZ / ".github/workflows/surfaces-gate.yml"), (
            "a CI não tem o passo de typecheck da superfície"
        )
        return
    proc = subprocess.run(
        ["npm", "run", "typecheck"], cwd=raiz, capture_output=True, text=True, timeout=900
    )
    assert proc.returncode == 0, (proc.stdout + proc.stderr)[-1500:]


def test_o_erro_cru_do_e_entra_no_guardrail():
    contrato = _trecho(_texto(FICHA), "### Tarefa 4", "## Constituição")
    for marca in ("e.message", "e?.message", "`err`"):
        assert marca in contrato, f"o contrato do rawErrorMessage não cobre {marca!r}"


def test_o_helper_ja_filtra_a_lista_fechada():
    codigo = _texto(HTTP_ERROR)
    for marca in ("ECONNRESET", "socket hang up", 'error.name !== "Error"', ".trim()"):
        assert marca in codigo, f"o ownErrorMessage não trata {marca!r}"


def test_a_chave_ja_e_json_e_a_saida_ja_recusa_espacos():
    codigo = _texto(SCREEN_STATE)
    assert "JSON.stringify([alert.id" in codigo, "a chave não é o JSON de id, título e descrição"
    assert "exit.label.trim()" in codigo, "o rótulo em branco não é recusado"
    assert "exit.to.trim()" in codigo, "o to só com espaços não é recusado"


def test_o_cabecalho_ja_poda_por_chave():
    codigo = _texto(HEADER)
    assert "watch(screenAlerts" in codigo, "a dispensa não é podada quando a fonte muda"
    assert "const alive = new Set(alerts.map((alert) => screenAlertKey(alert)))" in codigo, (
        "a poda não é por chave"
    )


def test_o_aceite_de_componente_ja_cobre_forbidden():
    teste = _texto(TESTE_SAIDA)
    assert 'state: "empty"' in teste and 'state: "forbidden"' in teste, (
        "o aceite de componente não exercita os dois ramos"
    )
    contrato = _trecho(_texto(FICHA), "### Tarefa 1", "### Tarefa 2")
    assert "onSelect" in contrato, "o contrato de componente não cobre a saída por callback"


def test_o_aceite_de_o2_ja_cobre_o_ruido_da_lista():
    teste = _texto(TESTE_O2)
    for marca in ('new Error("Network request failed")', 'new Error("ECONNRESET")', 'new Error("Failed to fetch")'):
        assert marca in teste, f"o aceite do ownErrorMessage não cobre {marca!r}"


def test_o_guardrail_cru_ja_cobre_as_formas():
    teste = _texto(GUARDA_CRU)
    for marca in ("String(error)", "(error as Error).message", "error?.message"):
        assert marca in teste, f"o guardrail cru não reprova {marca!r}"


def test_o_guardrail_de_estado_ja_recusa_calm_vazio():
    teste = _texto(GUARDA_ESTADO)
    for marca in ('calm=""', 'calm="   "', ':calm=" "'):
        assert marca in teste, f"o guardrail de estado não recusa {marca!r}"


def test_o_aceite_da_ficha_311_lista_as_travas_novas():
    cabecalho = _cabecalho(_texto(FICHA))
    for marca in (
        "surfaces/operator-kit/tests/o2_saidas.test.ts",
        "surfaces/operator-kit/tests/components/OperatorPageHeader.avisoVolta.test.ts",
        "surfaces/operator-kit/tests/components/OperatorScreenState.saida.test.ts",
        "docs/tests/test_lacunas_4858_typecheck_ficha.py",
    ):
        assert marca in cabecalho["aceite"], f"o aceite da ficha 311 não lista {marca!r}"
    assert "tests/o2.saidas.test.ts" not in _texto(FICHA), "a ficha 311 aponta o nome antigo do teste"


def test_a_ficha_do_reparo_e_o_compromisso_estao_fechados():
    cabecalho = _cabecalho(_texto(FICHA_DO_REPARO))
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["aceite"] == ["docs/tests/test_lacunas_4858_typecheck_ficha.py"]
    compromisso = json.loads(_texto(COMPROMISSO))
    assert compromisso["estado"] == "FEITO"
    assert "#4858" in compromisso["prova"]
