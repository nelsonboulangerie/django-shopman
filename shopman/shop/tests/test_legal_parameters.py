"""Parâmetro que veio da LEI envelhece, e o repositório cobra.

A legislação brasileira de alimentos muda com frequência. Parâmetro copiado da
norma e nunca revisitado faz o sistema **ensinar o gestor a errar**: ele confia
na tela, a tela repete norma revogada, e a responsabilidade de não ter cumprido a
lei acaba recaindo sobre quem operou de boa-fé.

Não é hipótese. Até 08/09/2026 o código citava a **RDC 26/2015** como vigente —
revogada e consolidada na **RDC 727/2022**. O número errado estava em comentário,
docstring e mensagem de erro, todos escritos com confiança.

⚠️ Este teste falha pelo RELÓGIO, não por mudança de código. É de propósito: é a
única forma de a revisão acontecer sem depender de alguém lembrar. Quando ele
ficar vermelho, o conserto **não é mexer na data** — é ler a norma, confirmar (ou
corrigir) o valor, e então registrar a conferência.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path

from shopman.shop.legal_parameters import (
    JANELA_DE_REVISAO_DIAS,
    PARAMETROS,
    ParametroLegal,
    vencidos,
)


def test_nenhum_parametro_legal_esta_vencido():
    """O CI lembra no lugar de alguém."""
    velhos = vencidos()
    assert not velhos, (
        "Parâmetro(s) de lei sem conferência há mais de "
        f"{JANELA_DE_REVISAO_DIAS} dias:\n"
        + "\n".join(f"  · {p.chave} ({p.norma}) — visto em {p.conferido_em}" for p in velhos)
        + "\n\nLeia a norma, confirme o valor e ATUALIZE `conferido_em`. "
        "Mexer só na data sem ler é o defeito que este teste existe para impedir."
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


#: Desde quando a conferência grava a leitura em `docs/reference/normas/`.
#: Conferência anterior não tinha onde gravar; a seguinte não tem desculpa.
LEITURA_GRAVADA_DESDE = date(2026, 12, 8)
RAIZ = Path(__file__).resolve().parents[3]

#: A leitura que sustenta cada parâmetro. Citar a leitura de outra norma
#: (a da RDC 216 no parâmetro do glúten) não conta como conferência.
LEITURA_DE = {
    "alergenos_declaracao_obrigatoria": "rdc-727-2022.md",
    "limiar_sem_lactose": "rdc-715-2022.md",
    "declaracao_gluten": "lei-10674-2003.md",
    "pode_conter_contaminacao_cruzada": "rdc-727-2022.md",
    "etiqueta_interna_preparo_armazenado": "rdc-216-2004.md",
    "rotulo_embalado_para_venda": "rdc-727-2022.md",
    "rotulagem_nutricional_proprio_estabelecimento": "rdc-429-2020.md",
    "conteudo_liquido_produto_pre_medido": "portaria-inmetro-249-2021.md",
}


def test_toda_conferencia_tem_a_leitura_gravada():
    """A leitura que sustenta a data fica no repositório, com a mesma data.

    Sem rede, ninguém confere a página da norma; confere o arquivo que guarda
    a URL oficial, o selo e o trecho literal. Mover `conferido_em` sem gravar
    (ou sem regravar) a leitura deixa este teste vermelho.
    """
    faltas = []
    for p in PARAMETROS:
        if p.conferido_em < LEITURA_GRAVADA_DESDE:
            continue
        citados = re.findall(r"docs/reference/normas/[\w.-]+\.md", p.nota)
        esperado = f"docs/reference/normas/{LEITURA_DE.get(p.chave, '?')}"
        if esperado not in citados:
            faltas.append(f"{p.chave}: a nota não cita a leitura que o sustenta ({esperado})")
            continue
        for rel in citados:
            arquivo = RAIZ / rel
            if not arquivo.is_file():
                faltas.append(f"{p.chave}: {rel} não existe")
                continue
            texto = arquivo.read_text()
            leitor = re.search(r"^- Leitor: (\S+)", texto, re.M)
            if not leitor or p.conferido_por.split()[0] != leitor.group(1):
                faltas.append(f"{p.chave}: conferido_por não é quem {rel} diz que leu")
            lido = re.search(r"^- Lido em: (\d{4}-\d{2}-\d{2}) ", texto, re.M)
            if not lido or lido.group(1) != p.conferido_em.isoformat():
                faltas.append(
                    f"{p.chave}: {rel} diz lido em {lido.group(1) if lido else '?'}, "
                    f"e o conferido_em é {p.conferido_em.isoformat()}"
                )
    assert not faltas, "Conferência sem a leitura gravada:\n  " + "\n  ".join(faltas)
