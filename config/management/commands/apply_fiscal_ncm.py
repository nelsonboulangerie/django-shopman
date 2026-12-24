"""Aplica o NCM revisado das bebidas preparadas (WP-CATALOGO-PUBLICAVEL).

Usage::

    python manage.py apply_fiscal_ncm            # só mostra o que mudaria
    python manage.py apply_fiscal_ncm --apply    # grava

**Por que existe.** O catálogo do alpha declarava, na NFC-e, códigos que
descrevem outra coisa — e cinco bebidas caíam no *default* do seed, que é
``19059090``: **produto de padaria**. Um Caffè Latte declarado como pão não é
um detalhe de cadastro; é o que sai impresso na nota.

**O raciocínio, em uma linha.** O capítulo 22 da NCM é o das **bebidas prontas
para consumo**; o 21.01 e o 21.06 são das **preparações que servem para fazer
bebida** (pó solúvel, extrato, concentrado). O que a casa entrega no balcão é a
bebida pronta — então o endereço é o 22, e dentro dele o ``2202.99.00``
("outras bebidas não alcoólicas"), que a posição 2202 define como tudo que não
é água aromatizada/adoçada nem suco da posição 20.09.

**O que este comando NÃO decide**, e está escrito produto a produto:

- **O CEST fica vazio.** Os CEST que existem para o ``2202.99.00``
  (``17.113.00`` bebidas prontas à base de chá, ``17.114.00`` à base de café,
  ``17.115.00`` à base de leite ou cacau) descrevem o **industrializado pronto
  para beber** que circula com substituição tributária. O que a casa prepara no
  balcão não é esse produto, e preencher um CEST ali declararia uma ST que não
  existe. Quem confirma é o contador.
- **A soda da casa é ``2202.10.00``** (24/12/2026): água com gás e xarope é "águas
  gaseificadas, adicionadas de açúcar ou aromatizadas". É o código alcançado pelo
  Imposto Seletivo a partir de 2027, mas só em embalagem primária: servida no
  copo, não tem. Fica sem CEST, como as outras bebidas do balcão.

Revisão feita em 23/09/2026 a pedido do dono ("revise você; o contador só
revisa depois"). Fontes no relatório
``docs/reference/ncm-bebidas-preparadas.md``.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand
from django.db import transaction
from shopman.fiscalman.cest_table import cest_ncm_warnings

#: (sku, NCM revisado, o que o código de hoje realmente descreve).
#: Só bebida PREPARADA na casa. Revenda de industrializado não entra aqui: o
#: NCM dela vem da NF-e do fornecedor.
NCM_REVISADO: tuple[tuple[str, str, str], ...] = (
    # ── Café: o que se entrega é a bebida, não o pó ──────────────────────────
    ("SP", "22029900", "21011110 é café SOLÚVEL — pó, não a xícara"),
    ("COAD", "22029900", "21011110 é café SOLÚVEL — pó, não a xícara"),
    ("CAP", "22029900", "21011200 é preparação à base de extrato de café"),
    ("CAPMO", "22029900", "21011200 é preparação à base de extrato de café"),
    ("FRAP", "22029900", "21011200 é preparação à base de extrato de café"),
    ("VIEN", "22029900", "21011200 é preparação à base de extrato de café"),
    ("SPMC", "22029900", "19059090 é PRODUTO DE PADARIA (caía no default)"),
    ("CAFL", "22029900", "19059090 é PRODUTO DE PADARIA (caía no default)"),
    ("MOCHA", "22029900", "19059090 é PRODUTO DE PADARIA (caía no default)"),
    # Sai do catálogo por decisão dele; enquanto existe, é bebida como as outras.
    ("CE", "22029900", "21011200 é preparação à base de extrato de café"),
    ("COLA", "22029900", "21011200 é preparação à base de extrato de café"),
    # ── Leite e cacau ────────────────────────────────────────────────────────
    ("CHOQ", "22029900", "19059090 é PRODUTO DE PADARIA (caía no default)"),
    # ── Chá: o que se entrega é a infusão, não a folha ───────────────────────
    ("CHBLU", "22029900", "09024000 é folha de chá preto a granel, acima de 3 kg"),
    ("CHCAM", "22029900", "09024000 é folha de chá preto a granel, acima de 3 kg"),
    ("CHROU", "22029900", "09024000 é folha de chá preto a granel, acima de 3 kg"),
    ("CHSOP", "22029900", "09024000 é folha de chá preto a granel, acima de 3 kg"),
    ("SFTCH", "22029900", "09024000 é folha de chá preto a granel, acima de 3 kg"),
    ("CHHIB", "22029900", "19059090 é PRODUTO DE PADARIA (caía no default)"),
    ("CTFV", "22029900", "19059090 é PRODUTO DE PADARIA (caía no default)"),
    # ── A soda da casa ───────────────────────────────────────────────────────
    # Água com gás e xarope: o texto do 2202.10.00 a descreve, e o do 2202.99.00
    # é o resto (24/12/2026, no lugar da decisão de 23/09). O Imposto Seletivo
    # sobre bebida açucarada só alcança EMBALAGEM PRIMÁRIA (LC 214/2025, art.
    # 409, §1º, V); soda da torneira, servida no copo, não tem.
    ("SDLA", "22021000", "22029900 é o resto da posição; água com gás e xarope tem código próprio"),
)

#: CEST de quem a casa faz, pelo NCM (Anexo XVII do Conv. ICMS 142/2018; a
#: lei manda informá-lo mesmo sem ST, e o CEST não muda a tributação). É a
#: prática da casa — a planilha de produtos do Yooga já saía com 17.062.00 nos
#: pães de 1905.90.90 —, conferida contra o Anexo em 24/09/2026:
#:
#: - 1905.90.90 → 17.062.00 "Outros pães, exceto o classificado no CEST
#:   17.062.03" (pães, pães doces e recheados, caixas presente); o que não é pão
#:   está em :data:`BAKERY_NOT_BREAD`;
#: - 1905.90.10 → 17.060.00 "Outros pães de forma" — só o pão de forma de
#:   verdade (o Shokupan, ``FORMA``); ver :data:`BREAD_NCM`;
#: - 2005.99.00 → 17.092.00 (Ratatouille, Tapenade: hortícolas preparados).
#:
#: O 1601.00.00 (hot dog) não está aqui: o 17.076.00 exclui a salsicha e o
#: 17.077.00 é a salsicha pura. Nenhum texto descreve o cachorro-quente.
#:
#: As bebidas preparadas (2202.99.00) ficam SEM CEST de propósito — ver AVISOS.
#: Só preenche CEST vazio: CEST já escrito é curadoria de alguém.
HOUSE_CEST_BY_NCM: dict[str, str] = {
    "19059090": "1706200",
    "19059010": "1706000",
    "20059900": "1709200",
    "20057000": "1709200",
    # Sanduíche de presunto cozido (auditoria de 24/09).
    "16024100": "1707904",
}

#: O que sai no 1905.90.90 e não é pão (24/12/2026): CEST 17.062.01, "Outros bolos
#: industrializados e produtos de panificação não especificados anteriormente,
#: incluindo as pizzas". É lista por produto porque o NCM é o mesmo do pão.
BAKERY_NOT_BREAD: frozenset[str] = frozenset({
    # Folhados e madeleine.
    "CRO", "CRP", "PCHOC", "CRPQ", "BICH", "CN", "MA", "FFGO", "FFGOP", "MDLN",
    # Sanduíches e sobremesas montadas.
    "CQMO", "CQMA", "CQCOM", "QJQT", "MELSA", "PERDU",
})


#: Pão que NÃO é de forma sai do 1905.90.10 (dono, 24/09/2026). A TIPI e o
#: Anexo XVII do Conv. ICMS 142/2018 chamam o 1905.90.10 de "pão de forma"
#: (CEST 17.060.00, "outros pães de forma"); baguete, ciabatta, campagne,
#: focaccia, brioche e pão de hambúrguer/hot dog são "outros pães", 1905.90.90
#: (CEST 17.062.00) — e é como a casa sempre faturou (planilha de produtos do
#: Yooga). Fica no 1905.90.10 só o Shokupan (``FORMA``), que é pão de forma.
#:
#: O 1905.90.20 (planilha antiga: Pain au Chocolat, Croissant Presunto e
#: Queijo, Forma Artesanal, com CEST 17.053.00) NÃO serve a nenhum: no Anexo o
#: 1905.90.20 é "biscoitos e bolachas ... cream cracker e água e sal" (17.056.00)
#: e o 17.053.00 é biscoito de 1905.31.00. Viennoiserie é 1905.90.90; o pão de
#: forma, 1905.90.10.
#: NCM corrigido de produto de revenda e da despensa (auditoria do alpha,
#: 24/09/2026). O CEST continua o mesmo em todos.
NCM_CORRECTIONS: tuple[tuple[str, str, str], ...] = (
    ("QUEIJO-CAMEMBERT-ILEDEFRANCE-125", "04069030",
     "Camembert é queijo de massa mole, como o Mini Brie (0406.90.30), não 0406.90.20"),
    ("GELEIA-DAMASCO-STDALFOUR-28", "20079910",
     "a mini de damasco é a mesma geleia da de 284 g, no mesmo NCM"),
    ("TPND", "20057000", "tapenade é azeitona preparada (2005.70.00); o CEST 17.092.00 continua"),
    # Sanduíches: com mais de 20% de carne/embutido em peso, a Nota 2 do Cap. 16
    # manda o produto para o Cap. 16 (e a Nota 1 a) do Cap. 19 o tira do 19.05).
    # Precedente: Solução de Consulta Cosit 98.067/2024 (embutido predominante).
    ("HOD", "16010000", "hot dog: a salsicha passa de 20% do peso — Cap. 16, 1601.00.00 (Cosit 98.067/2024)"),
    ("HODP", "16010000", "mini hot dog: mesma composição do hot dog — 1601.00.00"),
    ("JB", "16024100", "jambon-beurre: o presunto cozido passa de 20% do peso — 1602.41.00 (pernil suíno)"),
)

#: Limite fiscal da ficha do croque (Nota 2 do Cap. 16 da NCM): vai para
#: ``Recipe.meta["fiscal_note"]`` das fichas ``croque-*``.
CROQUE_FISCAL_NOTE = (
    "NCM 1905.90.90 enquanto o presunto for no máximo 20% do peso do sanduíche; "
    "acima disso o croque vai para o Cap. 16 (1602). Ao mudar a ficha, confira."
)


def fill_recipe_fiscal_notes() -> list[str]:
    """Anota o limite fiscal nas fichas de croque onde ele não está."""
    from shopman.craftsman.models import Recipe

    noted: list[str] = []
    for recipe in Recipe.objects.filter(ref__startswith="croque-"):
        meta = dict(recipe.meta or {})
        if meta.get("fiscal_note") == CROQUE_FISCAL_NOTE:
            continue
        meta["fiscal_note"] = CROQUE_FISCAL_NOTE
        recipe.meta = meta
        recipe.save(update_fields=["meta"])
        noted.append(recipe.ref)
    return noted


#: Insumo comprado: o NCM é o que a NF do fornecedor declara. A salsicha vem da
#: Defumados Strass como 1602.41.00, CSOSN sem ST retida, CFOP 5101 (dono,
#: 24/09) — incomum para salsicha Viena, mas é o que a nota diz; o recebimento
#: confere a próxima nota. Não muda o NCM do NOSSO hot dog (1601.00.00).
MATERIAL_NCM: tuple[tuple[str, str, str], ...] = (
    ("SALSICHA-VIENNA", "16024100", "NF de compra da Defumados Strass (Salsicha Viena Fina)"),
)


BREAD_NCM: tuple[tuple[str, str, str], ...] = tuple(
    (sku, "19059090", "1905.90.10 é pão de forma; este é outro pão (1905.90.90)")
    for sku in (
        "TRADI", "BGG", "MIB", "FENDU", "TABAT", "CPG", "CPX", "CI", "KUP", "TRABB", "BRBB", "BRBB2", "HOL", "HOL4", "FOA", "FOB", "FOC", "FOAP", "FOBP", "FOCP",
    )
)


#: O que o comando repete toda vez, para não virar silêncio. Não é pergunta
#: pendente: é o contorno da decisão, que muda se a casa mudar de prática.
AVISOS: tuple[str, ...] = (
    "CEST vazio (decisão dele, 23/09): os CEST do 2202.99.00 — 17.113.00 chá, "
    "17.114.00 café, 17.115.00 leite/cacau — descrevem o INDUSTRIALIZADO pronto "
    "para beber, que circula com substituição tributária. O que a casa prepara "
    "no balcão não é esse produto, e o perfil do catálogo é o sem ST.",
    "⚠️ O dia em que a casa ENGARRAFAR a soda para vender, a conta muda: aí há "
    "embalagem primária destinada ao consumidor final, e a casa vira FABRICANTE de bebida açucarada — contribuinte do "
    "Imposto Seletivo na primeira operação, sem crédito a aproveitar. Servida no "
    "copo, nada disso acontece.",
)


def fill_material_ncm() -> list[tuple[str, str]]:
    """NCM da nota no cadastro de compra, onde ele está vazio."""
    from shopman.buyman.models import Material

    filled: list[tuple[str, str]] = []
    for sku, ncm, _source in MATERIAL_NCM:
        material = Material.objects.filter(sku=sku).first()
        if material is None or (material.metadata or {}).get("ncm"):
            continue
        material.metadata = {**(material.metadata or {}), "ncm": ncm}
        material.save(update_fields=["metadata"])
        filled.append((sku, ncm))
    return filled


def house_cest_for(ncm: str, sku: str = "") -> str:
    if ncm == "19059090" and sku in BAKERY_NOT_BREAD:
        return "1706201"
    return HOUSE_CEST_BY_NCM.get(ncm, "")


def fill_house_cest() -> list[tuple[str, str, str]]:
    """Grava o CEST pelo NCM onde ele está vazio. Devolve ``(sku, ncm, cest)``."""
    from shopman.offerman.models import Product

    filled: list[tuple[str, str, str]] = []
    for product in Product.objects.filter(metadata__fiscal__ncm__in=list(HOUSE_CEST_BY_NCM)).order_by("sku"):
        metadata = dict(product.metadata or {})
        fiscal = dict(metadata.get("fiscal") or {})
        if fiscal.get("cest"):
            continue
        cest = house_cest_for(fiscal.get("ncm") or "", product.sku)
        fiscal["cest"] = cest
        metadata["fiscal"] = fiscal
        product.metadata = metadata
        product.save(update_fields=["metadata"])
        filled.append((product.sku, fiscal["ncm"], cest))
    return filled


class Command(BaseCommand):
    help = "Aplica o NCM revisado das bebidas preparadas (aguarda revisão do contador)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply", action="store_true",
            help="Grava. Sem isto o comando só mostra o que mudaria.",
        )

    def handle(self, *args, **options):
        from shopman.offerman.models import Product

        apply = options["apply"]
        out = self.stdout

        produtos = {
            p.sku: p
            for p in Product.objects.filter(sku__in=[s for s, _n, _p in (*NCM_REVISADO, *BREAD_NCM, *NCM_CORRECTIONS)])
        }

        trocas: list[tuple[str, str, str, str, str]] = []
        ausentes: list[str] = []
        caidos: list[tuple[str, str, str, str]] = []
        cests: list[tuple[str, str, str]] = []
        materiais: list[tuple[str, str]] = []
        fichas: list[str] = []
        with transaction.atomic():
            for sku, ncm, porque in (*NCM_REVISADO, *BREAD_NCM, *NCM_CORRECTIONS):
                produto = produtos.get(sku)
                if produto is None:
                    ausentes.append(sku)
                    continue
                metadata = produto.metadata if isinstance(produto.metadata, dict) else {}
                fiscal = metadata.get("fiscal") if isinstance(metadata.get("fiscal"), dict) else {}
                atual = (fiscal.get("ncm") or "").strip()
                if atual == ncm:
                    continue
                novo = {**fiscal, "ncm": ncm}
                # O CEST que só existia por causa do NCM antigo acompanha a troca, e o que
                # a tabela oficial não liga ao NCM novo cai. O escrito à mão que vale fica.
                cest = fiscal.get("cest") or ""
                if cest == house_cest_for(atual, sku) or cest_ncm_warnings(ncm, cest):
                    novo.pop("cest", None)
                    if house_cest_for(ncm, sku):
                        novo["cest"] = house_cest_for(ncm, sku)
                metadata = {**metadata, "fiscal": novo}
                produto.metadata = metadata
                produto.save(update_fields=["metadata"])
                trocas.append((sku, produto.name, atual or "(vazio)", ncm, porque))
                if cest and cest != novo.get("cest"):
                    caidos.append((sku, produto.name, cest, novo.get("cest", "")))
            cests = fill_house_cest()
            materiais = fill_material_ncm()
            fichas = fill_recipe_fiscal_notes()
            if not apply:
                transaction.set_rollback(True)

        verbo = "Feito" if apply else "Faria"
        if trocas:
            out.write(self.style.SUCCESS(f"\n{verbo}: {len(trocas)} NCM revisado(s)."))
            for sku, nome, atual, ncm, porque in trocas:
                out.write(f"  {sku:8s} {nome[:32]:32s} {atual} → {ncm}")
                out.write(f"           {porque}")
        else:
            out.write(self.style.SUCCESS("\nNada a revisar: todos já estão no NCM revisado."))

        if caidos:
            out.write(self.style.WARNING(f"\n{verbo}: {len(caidos)} CEST retirado(s) com o NCM antigo."))
            for sku, nome, cest, entrou in caidos:
                out.write(f"  {sku:8s} {nome[:32]:32s} CEST {cest} saiu com o NCM antigo" + (f", entrou {entrou}" if entrou else ""))

        if fichas:
            out.write(self.style.SUCCESS(f"\n{verbo}: limite de 20% de presunto anotado em {', '.join(fichas)}."))

        if materiais:
            out.write(self.style.SUCCESS(f"\n{verbo}: NCM em {len(materiais)} insumo(s)."))
            for sku, ncm in materiais:
                out.write(f"  {sku} → NCM {ncm}")

        if cests:
            out.write(self.style.SUCCESS(f"\n{verbo}: CEST em {len(cests)} produto(s) da casa."))
            for sku, ncm, cest in cests:
                out.write(f"  {sku:8s} NCM {ncm} → CEST {cest}")

        if ausentes:
            out.write(f"\n{len(ausentes)} fora do catálogo deste banco: {', '.join(sorted(ausentes))}")

        for aviso in AVISOS:
            out.write(self.style.WARNING(f"\n{aviso}"))

        if not apply:
            out.write(self.style.WARNING("\n(ensaio: nada gravado. Para gravar: --apply)"))
