"""Parâmetro que veio da LEI envelhece, e o repositório cobra.

A legislação brasileira de alimentos muda com frequência. Parâmetro copiado da
norma e nunca revisitado faz o sistema **ensinar o gestor a errar**: ele confia
na tela, a tela repete norma revogada, e a responsabilidade de não ter cumprido a
lei acaba recaindo sobre quem operou de boa-fé.

Não é hipótese. Até 08/09/2026 o código citava a **RDC 26/2015** como vigente —
revogada e consolidada na **RDC 727/2022**. O número errado estava em comentário,
docstring e mensagem de erro, todos escritos com confiança.

O prazo de cada parâmetro é cobrado pela operação, não pela fila de merge: o
`maintenance_worker` roda `conferir_parametros_legais --alertar`, o aviso crítico nasce
14 dias antes do vencimento (DEV-2026-1141), sai no e-mail e no sino, e a ponte de
incidentes abre a issue da Engenharia, que lê a norma e renova o `conferido_em`. Até
22/12/2026 um teste daqui lia a data de hoje e reprovava na fila PRs de outros assuntos
(#5663). Os testes abaixo valem em qualquer data; renovar continua sendo ler a norma,
nunca mexer só na data.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from shopman.shop.legal_parameters import (
    PARAMETROS,
    ParametroLegal,
)


def test_todo_parametro_diz_de_onde_veio_e_quem_conferiu():
    """Sem norma e sem autor, o parâmetro é palpite com cara de lei."""
    for p in PARAMETROS:
        assert p.norma.strip(), f"{p.chave} não diz de qual norma veio"
        assert p.valor.strip(), f"{p.chave} não diz o que a norma define"
        assert p.conferido_por.strip(), f"{p.chave} não diz quem conferiu"


def test_a_janela_pega_o_vencido():
    """A catraca precisa medir o que promete — senão é decoração."""
    antigo = ParametroLegal(
        chave="x", norma="n", valor="v",
        conferido_em=date(2020, 1, 1), conferido_por="alguém",
    )
    assert antigo.vencido_em(date(2026, 1, 1))

    ontem = date.today() - timedelta(days=1)
    novo = ParametroLegal(
        chave="y", norma="n", valor="v",
        conferido_em=ontem, conferido_por="alguém",
    )
    assert not novo.vencido_em(date.today())


def test_a_lista_da_casa_cobre_o_que_o_sistema_usa():
    """Todo parâmetro legal que o código aplica precisa estar declarado aqui.

    Se um número da lei mora só no meio do código, ele não é revisado — e é
    exatamente esse o buraco que este módulo fecha.
    """
    chaves = {p.chave for p in PARAMETROS}
    esperadas = {
        "alergenos_declaracao_obrigatoria",
        "limiar_sem_lactose",
        "declaracao_gluten",
        "pode_conter_contaminacao_cruzada",
        "etiqueta_interna_preparo_armazenado",
        "rotulo_embalado_para_venda",
        "rotulagem_nutricional_proprio_estabelecimento",
        "conteudo_liquido_produto_pre_medido",
        "tabela_cest",
        "tabela_ncm",
    }
    faltando = esperadas - chaves
    assert not faltando, f"parâmetro legal aplicado no código e não declarado: {faltando}"


def test_toda_conferencia_diz_o_que_leu():
    """A data de conferência vem com o que se leu, escrito na nota.

    Mexer só em `conferido_em` faz a catraca calar sem ninguém ter lido a norma.
    Exigir `Conferido em <data>` na nota não prova a leitura, mas obriga quem
    move a data a escrever o que viu, e o gestor lê isso no
    `conferir_parametros_legais`.
    """
    sem_registro = [
        p.chave for p in PARAMETROS
        if f"Conferido em {p.conferido_em:%d/%m/%Y}" not in p.nota
    ]
    assert not sem_registro, (
        "Parâmetro(s) sem o registro da conferência na nota: "
        f"{sem_registro}. Escreva 'Conferido em dd/mm/aaaa' com o que foi lido "
        "(página, artigo ou item, e se bateu)."
    )


RAIZ = Path(__file__).resolve().parents[3]

#: As leituras que sustentam cada parâmetro; a nota cita todas. Citar a
#: leitura de outra norma (a da RDC 216 no parâmetro do glúten) não conta
#: como conferência.
LEITURA_DE = {
    "alergenos_declaracao_obrigatoria": ("rdc-727-2022.md",),
    "limiar_sem_lactose": ("rdc-715-2022.md", "rdc-727-2022.md"),
    "declaracao_gluten": ("lei-10674-2003.md",),
    "pode_conter_contaminacao_cruzada": ("rdc-727-2022.md",),
    "etiqueta_interna_preparo_armazenado": ("rdc-216-2004.md",),
    "rotulo_embalado_para_venda": ("rdc-727-2022.md",),
    "rotulagem_nutricional_proprio_estabelecimento": ("rdc-429-2020.md", "in-75-2020.md"),
    "conteudo_liquido_produto_pre_medido": ("portaria-inmetro-249-2021.md",),
    "tabela_cest": ("convenio-icms-142-2018.md",),
    "tabela_ncm": ("ncm-resolucao-gecex-272-2021.md",),
}


def test_toda_conferencia_tem_a_leitura_gravada():
    """A leitura que sustenta a data fica no repositório, com a mesma data.

    Sem rede, ninguém confere a página da norma; confere o arquivo que guarda
    a URL oficial, o selo e o trecho literal. Mover `conferido_em` sem gravar
    (ou sem regravar) a leitura deixa este teste vermelho.
    """
    faltas = []
    for p in PARAMETROS:
        citados = re.findall(r"docs/reference/normas/[\w.-]+\.md", p.nota)
        esperados = [f"docs/reference/normas/{nome}" for nome in LEITURA_DE.get(p.chave, ("?",))]
        if faltam := [e for e in esperados if e not in citados]:
            faltas.append(f"{p.chave}: a nota não cita a leitura que o sustenta ({', '.join(faltam)})")
            continue
        for rel in citados:
            arquivo = RAIZ / rel
            if not arquivo.is_file():
                faltas.append(f"{p.chave}: {rel} não existe")
                continue
            texto = arquivo.read_text()
            leitor = re.search(r"^- Leitor: (.+)$", texto, re.M)
            if not leitor or p.conferido_por.split(" (")[0] != leitor.group(1).split(" (")[0]:
                faltas.append(f"{p.chave}: conferido_por não é quem {rel} diz que leu")
            lido = re.search(r"^- Lido em: (\d{4}-\d{2}-\d{2}) ", texto, re.M)
            if not lido or lido.group(1) != p.conferido_em.isoformat():
                faltas.append(
                    f"{p.chave}: {rel} diz lido em {lido.group(1) if lido else '?'}, "
                    f"e o conferido_em é {p.conferido_em.isoformat()}"
                )
    assert not faltas, "Conferência sem a leitura gravada:\n  " + "\n  ".join(faltas)


def test_as_correcoes_centrais_da_conferencia_ficam_travadas():
    """Mexer só em `conferido_em`, `conferido_por` e `nota` não passa mais.

    A auditoria da ficha DEV-2026-264 (#4462) mediu que os testes acima
    deixariam passar uma conferência que só move a data: a lactose podia
    continuar citando a RDC 135/2017 revogada na norma, na fonte e na URN, e os
    alérgenos podiam continuar contando 19 em vez dos 17 alimentos/grupos do
    Anexo III. Este teste trava o que a conferência de 08/12/2026 corrigiu.
    """
    por_chave = {p.chave: p for p in PARAMETROS}

    lactose = por_chave["limiar_sem_lactose"]
    assert lactose.norma.startswith("RDC 715/2022"), lactose.norma
    assert "RDC 727/2022" in lactose.norma
    assert "numeroAto=00000715" in lactose.fonte
    assert lactose.urn.endswith(";715")
    assert "numeroAto=00000135" not in lactose.fonte
    assert not lactose.urn.endswith(";135")

    alergenos = por_chave["alergenos_declaracao_obrigatoria"]
    assert "17 alimentos/grupos" in alergenos.valor
    assert "18 itens" in alergenos.valor
    assert "19 alimentos/grupos" not in alergenos.valor
    assert "numeroAto=00000727" in alergenos.fonte
    assert alergenos.urn.endswith(";727")

    pendente = por_chave["pode_conter_contaminacao_cruzada"]
    assert "PENDENTE" in pendente.nota
    assert "#4443" in pendente.nota

    # K5: o número de lei tem fonte oficial em todo parâmetro. Não basta o
    # esquema https: o host tem de ser um dos domínios oficiais que a
    # conferência leu. A URN só entra onde a norma tem identificador LexML; a
    # Portaria do Inmetro não tem, e o CEST e o NCM apontam para a tabela viva.
    hosts_oficiais = {
        "anvisalegis.datalegis.net",
        "www.planalto.gov.br",
        "bvsms.saude.gov.br",
        "anmlegis.datalegis.net",
        "www.confaz.fazenda.gov.br",
        "portalunico.siscomex.gov.br",
    }
    for p in PARAMETROS:
        host = urlsplit(p.fonte).hostname
        assert host in hosts_oficiais, f"{p.chave} sem fonte oficial: {host}"
    sem_urn = {"conteudo_liquido_produto_pre_medido", "tabela_cest", "tabela_ncm"}
    assert all(p.urn for p in PARAMETROS if p.chave not in sem_urn)
