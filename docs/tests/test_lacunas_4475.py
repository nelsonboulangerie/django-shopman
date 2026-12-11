"""Aceite do reparo da lacuna da auditoria #4475 na ficha fechada DEV-2026-264.

A auditoria do PR #4467 abriu a #4475 com uma lacuna: o corpo da ficha fechada DEV-2026-264 cita as
provas 10 a 16, mas o cabeçalho carrega nove provas. As provas 10 a 14 continuam executáveis no
`main`; as provas 15 e 16 mediam o `main` antes da tarefa 2 e viraram retrato histórico na versão
`9d54f51a3`, que o próprio corpo da ficha nomeia. A ficha fechada não é reescrita (#4991): a decisão
mora na ficha do reparo e neste aceite, que reexecuta os fatos e trava a cobertura.

Este arquivo falha por `AssertionError` no `main` de antes (a ficha do reparo não existe) e passa no
PR. Ele lê `docs/` e `shopman/`; não toca rede, banco, browser nem o histórico do git.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1090.md"
FICHA_AUDITADA = RAIZ / "docs/frentes/DEV-2026-264.md"
LEDGER = RAIZ / "docs/coordination/commitments/DEV-2026-1090.json"
ACEITE = "docs/tests/test_lacunas_4475.py"
NORMA = RAIZ / "docs/reference/normas"
VERSAO_HISTORICA = "9d54f51a3"

FRASES_DA_DECISAO = (
    "provas 10 a 14",
    "provas 15 e 16",
    "retrato histórico",
    VERSAO_HISTORICA,
    "a ficha fechada não muda",
    "#4991",
    "oito leituras gravadas hoje",
    ACEITE,
)

PROVA_15_HISTORICA = r"""grep -qF 'se aplica de forma voluntária aos alimentos listados no Anexo I da Instrução Normativa - IN nº 75, de 2020' docs/reference/normas/rdc-429-2020.md && grep -qF 'III - alimentos embalados que sejam preparados ou fracionados e comercializados no próprio estabelecimento.' docs/reference/normas/rdc-429-2020.md && grep -qF 'NÃO se leu na fonte oficial' docs/reference/normas/rdc-429-2020.md && grep -qF 'rotulagem frontal opcional somente' shopman/shop/legal_parameters.py"""

PROVA_16_HISTORICA = r'''python3 -B -c "import sys, re, pathlib; sys.path.insert(0, '.'); from datetime import date; from shopman.shop.legal_parameters import PARAMETROS; fs=[f for f in pathlib.Path('docs/reference/normas').glob('*.md') if f.name != 'README.md']; url=re.compile(r'^- URL: https://(anvisalegis\.datalegis\.net|anmlegis\.datalegis\.net|www\.planalto\.gov\.br)/\S+$', re.M); ok=len(fs) == 7 and all(url.search(f.read_text()) and re.search(r'^- Lido em: 2026-12-08 ', f.read_text(), re.M) and re.search(r'^- Situação: \S', f.read_text(), re.M) for f in fs); sys.exit(0 if ok and not any(p.conferido_em == date(2026, 12, 8) for p in PARAMETROS) else 1)"'''


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _rodar(comando: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", comando], cwd=RAIZ, capture_output=True, text=True, timeout=180)


def _prova(numero: int) -> dict:
    provas = _cabecalho(_texto(FICHA)).get("provas") or []
    assert len(provas) >= numero, f"a ficha do reparo tem {len(provas)} prova(s), falta a {numero}"
    return provas[numero - 1]


def test_a_ficha_do_reparo_registra_a_decisao():
    texto = " ".join(_texto(FICHA).split())
    for frase in FRASES_DA_DECISAO:
        assert frase in texto, f"a ficha do reparo não registra a decisão: {frase!r}"


def test_as_cinco_provas_citadas_10_a_14_continuam_executaveis():
    prova = _prova(2)
    assert "10 a 14" in prova["afirma"], prova["afirma"]
    proc = _rodar(prova["comando"])
    assert proc.returncode == 0, (proc.stdout[-2000:], proc.stderr[-2000:])


def test_as_oito_leituras_gravadas_tem_url_data_e_selo():
    arquivos = sorted(f for f in NORMA.glob("*.md") if f.name != "README.md")
    assert len(arquivos) == 8, [f.name for f in arquivos]
    nomes = {f.name for f in arquivos}
    assert "in-75-2020.md" in nomes, "a leitura da IN 75/2020 da tarefa 2 está no repositório"
    url = re.compile(
        r"^- URL: https://(anvisalegis\.datalegis\.net|anmlegis\.datalegis\.net|www\.planalto\.gov\.br)/\S+$",
        re.M,
    )
    for arquivo in arquivos:
        texto = _texto(arquivo)
        assert url.search(texto), arquivo.name
        assert re.search(r"^- Lido em: 2026-12-08 ", texto, re.M), arquivo.name
        assert re.search(r"^- Situação: \S", texto, re.M), arquivo.name
    proc = _rodar(_prova(3)["comando"])
    assert proc.returncode == 0, (proc.stdout[-2000:], proc.stderr[-2000:])


def test_as_provas_15_e_16_sao_retrato_historico():
    """As duas provas que mediam o antes da tarefa 2 saem 1 hoje, porque a tarefa 2 as corrigiu."""
    rdc_429 = _texto(NORMA / "rdc-429-2020.md")
    legal = _texto(RAIZ / "shopman/shop/legal_parameters.py")
    # prova 15: os dois trechos que sustentam o valor seguem gravados; o que caiu é a frase de que a IN 75 não se leu
    assert "se aplica de forma voluntária aos alimentos listados no Anexo I da Instrução Normativa - IN nº 75, de 2020" in rdc_429
    assert "III - alimentos embalados que sejam preparados ou fracionados e comercializados no próprio estabelecimento." in rdc_429
    assert "rotulagem frontal opcional somente" in legal
    assert "NÃO se leu na fonte oficial" not in rdc_429
    # prova 16: hoje são oito leituras (a prova exigia sete) e a rotulagem já está conferida em 08/12
    arquivos = sorted(f for f in NORMA.glob("*.md") if f.name != "README.md")
    assert len(arquivos) == 8, [f.name for f in arquivos]
    proc = subprocess.run(
        [sys.executable, "-B", "-c", (
            "import sys; sys.path.insert(0, '.'); from datetime import date; "
            "from shopman.shop.legal_parameters import PARAMETROS, vencidos; "
            "p = [x for x in PARAMETROS if x.chave == 'rotulagem_nutricional_proprio_estabelecimento'][0]; "
            "sys.exit(0 if p.conferido_em == date(2026, 12, 8) and vencidos(date(2026, 12, 10)) == [] else 1)"
        )],
        cwd=RAIZ, capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, (proc.stdout[-2000:], proc.stderr[-2000:])
    for numero, comando in ((15, PROVA_15_HISTORICA), (16, PROVA_16_HISTORICA)):
        proc = _rodar(comando)
        assert proc.returncode == 1, (numero, proc.stdout[-1500:], proc.stderr[-1500:])
        assert proc.stderr.strip() == "", (numero, "a prova histórica falhou por exceção", proc.stderr[-1500:])
    prova = _prova(4)
    assert "15 e 16" in prova["afirma"], prova["afirma"]
    proc = _rodar(prova["comando"])
    assert proc.returncode == 0, (proc.stdout[-2000:], proc.stderr[-2000:])


def test_a_ficha_fechada_nao_e_reescrita():
    texto = _texto(FICHA_AUDITADA)
    cabecalho = _cabecalho(texto)
    assert cabecalho["estado"] == "FECHADA"
    assert len(cabecalho["provas"]) == 9, "a ficha fechada mantém as nove provas do cabeçalho"
    corpo = " ".join(texto.split("---", 2)[2].split())
    assert "estão na versão desta ficha em" in corpo
    assert VERSAO_HISTORICA in corpo


def test_as_provas_citadas_alem_do_cabecalho_tem_fonte_nomeada():
    """O teste da issue cobra o cabeçalho; a ficha fechada nomeia a versão que tem as 16 provas."""
    texto = _texto(FICHA_AUDITADA)
    corpo = texto.split("---", 2)[2]
    citadas = {int(n) for n in re.findall(r"provas?\s+(\d+)", corpo, re.I)}
    assert citadas == set(range(1, 17)), sorted(citadas)
    assert len(_cabecalho(texto)["provas"]) == 9, "a citação além do cabeçalho é o que a issue mediu"
    assert "As provas 1 a 16 citadas" in " ".join(corpo.split())
    assert VERSAO_HISTORICA in corpo
    afirmas = " ".join(p["afirma"] for p in _cabecalho(_texto(FICHA))["provas"])
    assert "10 a 14" in afirmas, "as cinco provas ainda válidas têm prova nesta ficha"
    assert "15 e 16" in afirmas, "as duas provas históricas têm prova nesta ficha"


def test_a_ficha_do_reparo_entra_fechada_e_o_compromisso_feito():
    ficha = _cabecalho(_texto(FICHA))
    assert ficha["id"] == "DEV-2026-1090"
    assert ficha["tipo"] == "reparo"
    assert ficha["estado"] == "FECHADA"
    assert ficha["trilho"] == "rapido"
    assert ficha["aceite"] == [ACEITE]
    tarefa = ficha["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    assert {
        ACEITE,
        FICHA.relative_to(RAIZ).as_posix(),
        LEDGER.relative_to(RAIZ).as_posix(),
    } <= set(tarefa["pode_tocar"])

    ledger = json.loads(_texto(LEDGER))
    assert ledger["id"] == "DEV-2026-1090"
    assert ledger["estado"] == "FEITO"
    assert ledger["prova"].startswith("PR #"), "o compromisso FEITO cita o PR da prova"
