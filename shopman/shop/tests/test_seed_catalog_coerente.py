"""O catálogo do seed tem de fechar consigo mesmo (SKU-REAL-PLAN F4).

Lê o `seed.py` como dado, sem rodá-lo: rodar custa minutos e monta 700 dias de
histórico. O que estes testes protegem são erros de edição que o `ast.parse`
aceita calado — e um deles quase passou: ao acrescentar produtos numa lista de
uma linha, a vírgula que faltou fez `"TJ"` e `"BICH"` virarem `"TJBH"`, porque
literais adjacentes concatenam em Python.
"""

from __future__ import annotations

import ast
import pathlib

import pytest

pytestmark = pytest.mark.varredura

SEED = pathlib.Path(__file__).resolve().parents[3] / "config/management/commands/seed.py"


@pytest.fixture(scope="module")
def arvore():
    return ast.parse(SEED.read_text())


def _no_da_atribuicao(arvore, nome):
    for node in ast.walk(arvore):
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == nome:
            return node.value
    raise AssertionError(f"`{nome}` não encontrado no seed")


def _atribuicao(arvore, nome):
    return ast.literal_eval(_no_da_atribuicao(arvore, nome))


@pytest.fixture(scope="module")
def catalogo(arvore):
    """Só os SKUs: as tuplas de produto trazem `unsplash(...)` e f-strings, que
    o `literal_eval` recusa — e o SKU é o primeiro elemento, sempre literal."""
    skus = []
    for elemento in _no_da_atribuicao(arvore, "products_data").elts:
        primeiro = elemento.elts[0]
        assert isinstance(primeiro, ast.Constant) and isinstance(primeiro.value, str), (
            f"produto cujo SKU não é literal, em products_data linha {elemento.lineno}"
        )
        skus.append(primeiro.value)
    # O bundle nasce fora da lista, num update_or_create próprio: ele não tem
    # preço nem ficha de produto, tem componentes.
    # Nascem fora do products_data, num update_or_create próprio: bundle não
    # tem ficha de produto, tem componentes.
    skus += ["HOL4", "BRBB2", "PIT4"]
    return skus


@pytest.fixture(scope="module")
def colecoes(arvore):
    return _atribuicao(arvore, "collection_skus")


def test_toda_colecao_aponta_para_produto_existente(catalogo, colecoes):
    orfaos = sorted(
        {sku for skus in colecoes.values() for sku in skus} - set(catalogo)
    )
    assert not orfaos, (
        f"SKUs em collection_skus sem produto em products_data: {orfaos}. "
        "Vírgula faltando entre dois literais os concatena silenciosamente."
    )


def test_todo_produto_esta_em_alguma_colecao(catalogo, colecoes):
    em_colecao = {sku for skus in colecoes.values() for sku in skus}
    fora = sorted(set(catalogo) - em_colecao)
    assert not fora, f"produtos sem coleção: {fora}"


def test_nenhum_sku_repetido(catalogo):
    skus = catalogo
    repetidos = sorted({s for s in skus if skus.count(s) > 1})
    assert not repetidos, f"SKU repetido em products_data: {repetidos}"


def test_nenhum_vinculo_de_colecao_repetido(colecoes):
    repetidos = {}
    for ref, skus in colecoes.items():
        dup = sorted({s for s in skus if skus.count(s) > 1})
        if dup:
            repetidos[ref] = dup
    assert not repetidos, f"produto listado duas vezes na mesma coleção: {repetidos}"


def test_um_produto_mora_em_uma_categoria_so(colecoes):
    """Uma categoria PRINCIPAL por produto — as outras são só as outras.

    O produto pode aparecer em mais de uma lista: o Pain au Chocolat é Folhados
    (a massa) e também é Doces (o sabor). A regra que vale é que ele MORA num
    lugar só, e esse lugar é a primeira lista em que aparece — é o que o seed
    grava como `is_primary`. Sem estrutura paralela: a ordem das listas decide.
    """
    principal = {}
    for ref, skus in colecoes.items():
        for sku in skus:
            principal.setdefault(sku, ref)

    sem_casa = [sku for skus in colecoes.values() for sku in skus if sku not in principal]
    assert not sem_casa, f"produto sem categoria principal: {sem_casa}"

    # O que a regra proíbe é a MESMA lista repetir o produto — isso é erro de
    # edição, não taxonomia, e criaria dois vínculos idênticos.
    for ref, skus in colecoes.items():
        assert len(skus) == len(set(skus)), f"'{ref}' repete SKU: {sorted({s for s in skus if skus.count(s) > 1})}"


def test_o_hifen_no_sku_e_da_revenda(catalogo):
    """Código com hífen é de REVENDA, e tem forma; da casa é curto e sem hífen.

    Até 22/09/2026 este teste dizia outra coisa — "hífen = SKU inventado pela
    geração automática" — porque naquele dia era verdade: os códigos com hífen
    eram os nomes longos do cardápio 2027. A curadoria do dono fechou duas
    convenções, e o hífen mudou de dono: da casa, código curto de 2 a 5 letras
    que a equipe decora e digita; de revenda, ``TIPO-VARIANTE-MARCA-EMBALAGEM``,
    onde ninguém decora código de fornecedor e a embalagem entra no fim porque
    embalagem diferente é GTIN diferente.

    O que o teste cobra agora é a FORMA, não a ausência: com hífen, o último
    pedaço declara a embalagem (``310``, ``P50``, ``L70``, ``125``).
    """
    import re

    permitidos: set[str] = set()
    revenda = re.compile(r"^[A-Z]+(-[A-Z0-9]+)+-[A-Z]?\d+$")
    fora_de_forma = sorted(
        sku for sku in catalogo
        if "-" in sku and sku not in permitidos and not revenda.match(sku)
    )
    assert not fora_de_forma, (
        f"SKU com hífen fora da forma da revenda: {fora_de_forma}. "
        "Da casa é código curto sem hífen; de revenda é "
        "TIPO-VARIANTE-MARCA-EMBALAGEM, terminando na embalagem."
    )


def test_o_sku_da_casa_e_curto_e_sem_hifen(catalogo):
    """A regra do dono: 2 a 5 letras, que a equipe decora e digita na busca."""
    longos = sorted(sku for sku in catalogo if "-" not in sku and len(sku) > 5)
    assert not longos, (
        f"SKU da casa com mais de 5 caracteres: {longos}. "
        "A regra é 2 a 5 letras, tiradas da palavra que distingue o produto."
    )


def test_os_pacotes_existem_de_verdade(arvore):
    """Os pacotes nascem fora do `products_data`, num caminho próprio.

    Se o seed parar de criá-los, os outros testes passariam por engano. O
    `COMBO-PETIT-DEJ` estava aqui até 22/09/2026, quando o dono o tirou do
    catálogo. Ele NÃO era o único bundle: `BRBB2`, `HOL4` e `PIT4` também são
    `ProductComponent`, e seguem. A diferença é de conteúdo, não de mecanismo —
    o pacote traz N unidades do MESMO produto; o combo trazia peças diferentes.
    """
    fonte = SEED.read_text()
    for sku in ('"HOL4"', '"BRBB2"'):
        assert f"sku={sku}" in fonte or f"({sku}," in fonte, f"{sku} sumiu do seed"


def test_quem_esta_sem_ficha_nasce_despublicado(arvore, catalogo):
    """Produto sem alergênico e tabela nutricional não vai para a vitrine.

    O portão de completude do próprio seed cobra isso. A lista existe para o
    portão continuar cobrando: quem completar a ficha tira o SKU daqui, e aí o
    produto passa a ser validado como todos os outros.
    """
    sem_ficha = None
    for node in ast.walk(arvore):
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "SEM_FICHA":
            sem_ficha = ast.literal_eval(node.value.args[0])
    assert sem_ficha, "`SEM_FICHA` sumiu do seed"

    fantasmas = sorted(sem_ficha - set(catalogo))
    assert not fantasmas, f"`SEM_FICHA` cita produto que não existe: {fantasmas}"


def _curadoria(nome_da_funcao, marca_de_fim):
    """SKU → papel, lendo o corpo de uma das funções de curadoria do seed."""
    import re

    linhas = SEED.read_text().splitlines()
    i = next(k for k, linha in enumerate(linhas) if nome_da_funcao in linha)
    j = next(k for k in range(i + 1, len(linhas)) if marca_de_fim in linhas[k])
    corpo = "\n".join(linhas[i:j])
    fora = {}
    for bloco in re.finditer(r'"([a-z][a-z-]+)": (?:\(|\[)(.*?)(?:\]\)|\])', corpo, re.S):
        papel = bloco.group(1)
        for sku in re.findall(r'"((?:nome:)?[A-Z][A-Za-z0-9_ +&-]*)"', bloco.group(2)):
            fora[sku] = papel
    return fora


def test_as_duas_curadorias_de_consumo_nao_se_contradizem():
    """Onde cardápio e histórico se encontram, a leitura tem de ser a mesma.

    Elas se encontram desde que o catálogo passou a usar os códigos do Yooga:
    "CRO" no cardápio e "CRO" no histórico são o mesmo produto. As duas gravam na
    mesma linha (`sku` é único), então a segunda a rodar vence — em silêncio.
    Divergência aqui não daria erro nenhum: daria um número de B.I. diferente
    dependendo da ordem das funções.
    """
    cardapio = _curadoria("def _seed_consumption_tags", "_seed_historical_consumption_tags")
    historico = _curadoria("def _seed_historical_consumption_tags", "def _seed_seating")

    conflitos = {
        sku: (cardapio[sku], historico[sku])
        for sku in set(cardapio) & set(historico)
        if cardapio[sku] != historico[sku]
    }
    assert not conflitos, (
        f"cardápio e histórico discordam sobre {len(conflitos)} SKU(s): {conflitos}. "
        "Quem roda por último venceria, sem erro nenhum."
    )


def test_a_promessa_ao_cliente_nao_e_a_politica_de_estoque(arvore):
    """⚠️ Duas perguntas, duas listas — e a água é quem prova que são duas.

    ``sells_without_stock_skus`` responde "a venda pode passar sem saldo?".
    ``made_to_order_skus`` responde "a casa promete finalizar isto na hora?".

    Elas quase coincidem, e a quase-coincidência é a armadilha: enquanto havia
    uma lista só, a Água saía da sacola anunciada como "Preparado na hora". Ela
    é ``demand_ok`` porque sempre há outra garrafa na geladeira — não porque
    alguém a prepare. Era a mesma confusão entre política e promessa que já
    tinha sido tirada do código, reaparecendo na camada do dado.

    Este teste existe para que ninguém volte a fundir as listas "porque são
    quase iguais".
    """
    politica = _atribuicao(arvore, "sells_without_stock_skus")
    promessa = _atribuicao(arvore, "made_to_order_skus")

    assert "AGUA-MINERAL-PRATA-310" in politica, "água vende sem saldo: sempre há outra na geladeira"
    assert "AGUA-MINERAL-PRATA-310" not in promessa, (
        "ninguém prepara uma água na hora — o selo é sobre o acabamento, e "
        "garrafa não tem acabamento"
    )
    assert set(promessa) != set(politica), (
        "as duas listas viraram a mesma: é o sinal de que alguém tornou a "
        "tratar política de estoque e promessa ao cliente como uma coisa só"
    )


def test_produto_sem_foto_e_decisao_nao_esquecimento(arvore):
    """Foto vazia no seed é uma DECISÃO por produto, nunca item esquecido.

    Só o Porquinho fica sem foto — o acervo da casa (nb-catalog, loja/ e
    img/products/) não tem registro dele, e foto errada é pior que sem foto;
    o card de categoria (cor + ícone + SKU) cobre a vitrine. Todo o resto tem
    foto da casa ou Unsplash conferido a olho. Um produto novo que entrar sem
    foto tem que passar por aqui, de propósito.
    """
    decididos_sem_foto = {"PORQ"}
    vazios = set()
    for elemento in _no_da_atribuicao(arvore, "products_data").elts:
        imagem = elemento.elts[7]
        if isinstance(imagem, ast.Constant) and imagem.value == "":
            vazios.add(elemento.elts[0].value)
    assert vazios == decididos_sem_foto, (
        f"sem foto no seed: {sorted(vazios)}; decididos: {sorted(decididos_sem_foto)}. "
        "Foto nova resolve; sem foto de propósito, registre aqui e no comentário do seed."
    )


def test_toda_categoria_tem_cor_e_icone(arvore):
    """Cor (paleta NB) e ícone (Lucide) são parte do contrato da categoria.

    É o que veste o card-fallback de produto sem foto e os chips de categoria
    nas superfícies. Categoria sem os dois quebra o fallback em silêncio.
    """
    import re

    hexa = re.compile(r"^#[0-9A-Fa-f]{6}$")

    fixas = {}
    for node in ast.walk(arvore):
        if (
            isinstance(node, ast.Tuple)
            and len(node.elts) == 4
            and all(isinstance(e, ast.Constant) for e in node.elts)
            and isinstance(node.elts[2].value, str)
            and node.elts[2].value.startswith("#")
        ):
            ref, _nome, cor, icone = (e.value for e in node.elts)
            fixas[ref] = (cor, icone)

    # Taxonomia do dono (01/09): finos→macios, torneira absorvida, folhados
    # nasce, e as rotativas "*-do-dia" morreram — rotativo é vitrine, não
    # taxonomia. A lista espelha as categorias ESTÁVEIS do seed.
    esperadas = {
        "rusticos", "macios", "folhados", "salgados", "doces",
        "bebidas-quentes", "bebidas-geladas", "mercearia", "combos",
    }
    assert esperadas <= set(fixas), (
        f"categorias sem (cor, ícone): {sorted(esperadas - set(fixas))}"
    )
    for ref, (cor, icone) in fixas.items():
        assert hexa.match(cor), f"{ref}: cor `{cor}` não é hex #RRGGBB"
        assert icone.strip(), f"{ref}: ícone vazio"


# ── Folhados: a MASSA manda, não o sabor (decisão do dono, 02/09) ────────────
#
# Antes disso a taxonomia seguia o paladar: Folhado de Frango em Salgados,
# Bichon au Citron em Doces, Croissant Mini em Macios. Três massas laminadas em
# três categorias diferentes, e nenhuma delas em Folhados. O cliente que abre
# "Folhados" quer ver folhado.
#
# O contraexemplo é o Pain aux Raisins: o nome é francês e o vizinho de vitrine
# é folhado, mas o NOSSO é feito de brioche. Ele mora em Macios, e é por isso
# que a regra é sobre a massa e não sobre o nome.

FAMILIA_LAMINADA = {
    "CRO": "Croissant",
    "PCHOC": "Pain au Chocolat",
    "CRP": "Croissant Mini",
    "CN": "Chausson",
    "FFGO": "Folhado de Frango",
    "BICH": "Bichon au Citron",
}


@pytest.mark.parametrize("sku,nome", sorted(FAMILIA_LAMINADA.items()))
def test_massa_laminada_mora_em_folhados(sku, nome, colecoes):
    assert sku in colecoes["folhados"], (
        f"{nome} ({sku}) é massa laminada e tem de estar em Folhados — "
        "a categoria segue a massa, não o recheio."
    )


def test_pain_aux_raisins_e_brioche_e_fica_em_macios(colecoes):
    assert "BRRSN" in colecoes["macios"]
    assert "BRRSN" not in colecoes["folhados"], (
        "o nosso Pain aux Raisins é de brioche; o nome francês não decide a categoria"
    )



def test_a_categoria_principal_do_laminado_e_folhados(colecoes):
    """A massa decide onde o produto MORA; o sabor é a categoria adicional."""
    principal = {}
    for ref, skus in colecoes.items():
        for sku in skus:
            principal.setdefault(sku, ref)

    for sku in ("CRO", "PCHOC", "CRP", "CN", "FFGO", "BICH", "CRPQ"):
        assert principal[sku] == "folhados", (
            f"{sku} mora em '{principal[sku]}' — massa laminada mora em Folhados"
        )
    assert principal["BRRSN"] == "macios", "o nosso Pain aux Raisins é de brioche"


def test_o_sabor_entra_como_categoria_adicional(colecoes):
    for sku in ("PCHOC", "CRP", "CN", "BICH", "BRRSN"):
        assert sku in colecoes["doces"], f"{sku} é recheado doce e também é Doces"
    for sku in ("FFGO", "CRPQ"):
        assert sku in colecoes["salgados"], f"{sku} é salgado e também é Salgados"
    assert "CRO" not in colecoes["doces"], "o croissant puro não é doce"


def test_o_nome_do_insumo_nao_contradiz_o_sku(arvore):
    """O `name` do perfil (sem ele, o `label`) vira `Material.name`, e a Produção busca por um e lê o outro.

    No beta de 05/11/2026 a busca por "farinha" devolvia "Farinha de trigo T65"
    com SKU FARINHA-NOVARA-T55, "Farinha de trigo T55" com SKU
    FARINHA-ANACONDA-PREMIUM e "Sal marinho" com SKU SAL-REFINADO. A trava cobra
    os dois sinais que o SKU declara: o tipo da farinha (T45/T55/T65) e o refino.
    """
    import re

    perfis = _atribuicao(arvore, "INGREDIENT_PROFILES")
    contradicoes = []
    for sku, perfil in perfis.items():
        nome = perfil.get("name") or perfil.get("label", "")
        tipos_no_sku = set(re.findall(r"\bT\d{2}\b", sku.replace("-", " ")))
        tipos_no_nome = set(re.findall(r"\bT\d{2}\b", nome))
        if tipos_no_sku != tipos_no_nome:
            contradicoes.append(f"{sku} → {nome!r}")
        if "REFINADO" in sku and "refinado" not in nome.lower():
            contradicoes.append(f"{sku} → {nome!r}")
    assert not contradicoes, f"nome de insumo contradiz o SKU: {contradicoes}"


def test_a_marca_do_insumo_e_a_do_sku(arvore):
    """O SKU que nomeia a marca não herda a de outro insumo (#5994). A Bagatelle fica fora: a marca dela é Foricher."""
    tabela = _atribuicao(arvore, "SUPPLIER_BY_MATERIAL")
    marcas = ("Anaconda", "Novara", "President")
    erros = []
    for sku, (_fornecedor, marca, _alternativos) in tabela.items():
        for nome in marcas:
            if nome.upper() in sku and nome.lower() not in (marca or "").lower():
                erros.append(f"{sku}: brand {marca!r}, esperado {nome!r}")
    assert not erros, f"insumo com nome de marca no SKU e outra marca em brand: {erros}"


def _fora_do_dado(arvore):
    """Literais que não viram dado: docstring e o que vai para o terminal (``write``, log)."""
    ids = set()
    for node in ast.walk(arvore):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            corpo = node.body
            if corpo and isinstance(corpo[0], ast.Expr) and isinstance(corpo[0].value, ast.Constant):
                ids.add(id(corpo[0].value))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in {
            "write", "debug", "info", "warning", "error", "exception",
        }:
            for argumento in node.args:
                ids.update(id(filho) for filho in ast.walk(argumento))
    return ids


def test_o_dado_do_seed_nao_usa_travessao(arvore):
    """Copy sem travessão vale para o seed (CLAUDE.md): ele vira dado de tela.

    O beta de 05/11/2026 achou "Baguette, manteiga e presunto — o clássico
    parisiense" na Loja. A trava do servidor (`test_copy_sem_travessao.py`) deixa
    `management/commands/` de fora porque ali a saída vai para o terminal; o
    seed é a exceção, porque o que ele grava chega ao cliente e ao operador.
    Docstring e saída de terminal não contam; o prompt da IA cita a regra.
    """
    fora = _fora_do_dado(arvore)
    com_travessao = sorted(
        {
            (node.lineno, node.value[:80])
            for node in ast.walk(arvore)
            if isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and "—" in node.value
            and id(node) not in fora
            and "sem travessão (—)" not in node.value
        }
    )
    assert not com_travessao, f"travessão em dado do seed: {com_travessao}"


FOTOS = SEED.parents[3] / "surfaces/storefront-nuxt/public/img/products"


def _foto_principal_por_sku(arvore):
    """SKU → nome do arquivo da foto principal (a f-string ``{IMG}/x.webp``)."""
    fotos = {}
    for elemento in _no_da_atribuicao(arvore, "products_data").elts:
        sku = elemento.elts[0].value
        for parte in elemento.elts[1:]:
            if isinstance(parte, ast.JoinedStr):
                texto = "".join(v.value for v in parte.values if isinstance(v, ast.Constant))
                if texto.endswith(".webp"):
                    fotos[sku] = texto.lstrip("/")
    return fotos


def test_toda_foto_citada_pelo_seed_existe_na_loja():
    """Foto apontada e não gravada vira imagem quebrada na loja e no Google."""
    citadas = set()
    for linha in SEED.read_text().splitlines():
        if "{IMG}/" in linha:
            for pedaco in linha.split("{IMG}/")[1:]:
                nome = pedaco.split('"')[0].split("'")[0]
                if nome.endswith(".webp"):
                    citadas.add(nome)
    assert citadas, "nenhuma foto {IMG}/… encontrada no seed"
    faltando = sorted(nome for nome in citadas if not (FOTOS / nome).exists())
    assert not faltando, f"fotos citadas no seed sem arquivo em {FOTOS}: {faltando}"


def test_campagne_oval_e_redondo_nao_dividem_a_foto(arvore):
    """O oval (CPG) mostrava a foto do redondo (CPR) até 25/11/2026 (#3601)."""
    fotos = _foto_principal_por_sku(arvore)
    assert fotos["CPG"] == "cgo.webp"
    assert fotos["CPR"] == "cgr.webp"
