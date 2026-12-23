"""Aplica o que o dono decidiu sobre o catálogo: quem sai e quem se despublica.

Usage::

    python manage.py apply_catalog_decisions            # ensaio: executa e desfaz
    python manage.py apply_catalog_decisions --apply    # grava

A coluna `Situação` da planilha de curadoria é a decisão, e ele a revisou duas
vezes; o que ele decide depois entra nas mesmas listas, com a data. Este comando
a executa — não a discute.

**Excluir apaga o produto.** Ocultar tira de TODOS os canais, PDV incluído, e
deixa o cadastro. **Só no balcão** publica o produto, mantém a célula do PDV
vendendo e pausa os canais remotos (loja online, iFood, WhatsApp), pelo mesmo
gesto do Catálogo do Gestor: ``update_product_detail`` e ``set_cell``. Desde
05/11/2026 (GES-10) é assim que se tira um item só da loja: o "despublicar" de
setembro queria dizer "sai da loja" e, depois do GES-10, passou a tirar também
do balcão. A tabela ``COUNTER_ONLY`` é essa correção, item a item, com a data.
O seed aplica as mesmas tabelas (``apply_shelf``), e o banco vivo as recebeu
pela migração ``backstage.0110``.

**O que o apagar precisa desatar antes**, e por quê:

- ``backstage.ProductAlias.product`` é ``PROTECT``, de propósito: apagar um
  produto com de-para confirmado apagaria a tradução de anos de histórico em
  silêncio. A regra do próprio model é a saída — *"produto extinto fica com FK
  vazia; o alias segue existindo, e a leitura usa o nome da origem"*. O comando
  esvazia a FK e **mantém** o alias.
- ``shop.CatalogBinding.product`` também é ``PROTECT`` (o vínculo com o
  cardápio de um canal externo). Some junto com o produto: sem produto não há o
  que vincular.
- ``ProductComponent.component`` é ``PROTECT``: um bundle aponta para as peças.
  Se o produto que sai é peça de um bundle vivo, o comando **recusa** — apagar
  ali deixaria o bundle sem conteúdo, e isso é decisão de catálogo.
- Coleção e listagem são ``CASCADE``: o vínculo some com o produto, como deve.

O que **não** se desata, porque é história: `OrderItem.sku` e
`HistoricalSaleItem.sku` guardam o código como texto. O pedido antigo continua
dizendo o que vendeu.

"""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

#: Sai do catálogo. Coluna `Situação = excluir` da planilha de curadoria (2ª
#: revisão do dono em 22–23/09/2026), e o que ele decidiu depois, com a data.
DELETE: tuple[tuple[str, str], ...] = (
    ("COAD", "era ideia, não virou produto"),
    ("CE", "era ideia, não virou produto"),
    ("PU", "era ideia, não virou produto"),
    ("TJ", "era ideia, não virou produto"),
    ("PG", "era ideia, não virou produto"),
    ("TABUA", "era ideia, não virou produto"),
    ("COMBO-PETIT-DEJ", "era ideia, não virou produto"),
    ("GL", "placeholder de sabor indefinido; no lugar nascem os dois minis reais"),
    # Placeholders da despensa do Cardápio 2027 (decisão do dono, 24/09/2026).
    # O que os substitui nasce pelo `apply_grocery_catalog`.
    ("MT", "placeholder; no lugar entra o trio Maille (Dijon, com Mel e, com GTIN, à l'Ancienne)"),
    ("QP", "placeholder; no lugar entram os cremes Pomerode e o Queijo Vale do Testo"),
    ("CX", "placeholder; a casa não vende cornichons"),
    ("BK", "placeholder; o frio real da mercearia é o Presunto Cru"),
    ("GR", "placeholder; a casa não revende café"),
    ("LN", "placeholder; no lugar entram as quatro caixas presente"),
    ("THL", "placeholder; os chás Kãnfa em lata e pouch são o chá para levar"),
    ("CV", "Cream Soda do dia: era só uma ideia (dono, 24/09/2026)"),
)

#: Oculto: sai de todos os canais, PDV incluído; o cadastro fica. Coluna
#: `Situação = despublicar`, e o que o dono decidiu depois, com a data.
UNPUBLISH: tuple[tuple[str, str], ...] = (
    ("MIB", "fica para a encomenda do restaurante; o lugar dela no cardápio é a baguetinha de ciabatta"),
    ("PORQ", "sai da loja, o produto fica cadastrado"),
    ("MELICE", "sai da loja, o produto fica cadastrado"),
    ("QUEIJO-BRIE-ILEDEFRANCE-25", "saiu de linha (dono, 23/12/2026)"),
)

#: Só no balcão: vende no PDV, e a loja online, o iFood e o WhatsApp ficam
#: pausados até a gerente ligar no Catálogo. Decisão do dono, 23/12/2026: os
#: itens que o Yooga vendeu em 2026 e que o GES-10 tirou do balcão sem querer
#: ("só no PDV por enquanto; nos demais canais poderá ser configurado
#: posteriormente").
COUNTER_ONLY: tuple[tuple[str, str], ...] = (
    ("MA", "fora da loja desde 22/09; segue no balcão (dono, 23/12/2026)"),
    # 24/09: vendeu 34 em 12 meses, contra 1.367 da de bacon. Saiu da loja; no
    # balcão desde a rodada de 21/12, e a mini acompanha a irmã.
    ("FOC", "Focaccia Cebola Roxa quase não sai: fora da loja, no balcão"),
    ("FOCP", "a mini da Cebola Roxa acompanha a irmã (dono, 23/12/2026)"),
    ("BRBBP", "a casa faz; vende pouco, no balcão (dono, 23/12/2026)"),
    ("BGGP", "a de caixa presente; vende no balcão (dono, 23/12/2026)"),
    ("CHA-NAMASTE-KANFA-L70", "a lata vende no balcão; as irmãs já estavam lá (dono, 23/12/2026)"),
    ("CHA-INTIMIDADE-KANFA-L50", "a lata vende no balcão; as irmãs já estavam lá (dono, 23/12/2026)"),
    ("GELEIA-LIMAO-STDALFOUR-284", "as cinco irmãs 284g já vendiam no balcão (dono, 23/12/2026)"),
    ("AZEITE-DEFUMADO-PICANTE-MIRANTE-250", "mercearia do balcão (dono, 23/12/2026)"),
    ("CHURRASQUINHO-PIMENTA-MIRANTE-120", "mercearia do balcão (dono, 23/12/2026)"),
    ("CREME-PARMESAO-POMERODE-90", "mercearia do balcão (dono, 23/12/2026)"),
)


def apply_shelf(*, actor: str = "apply_catalog_decisions") -> dict[str, list]:
    """Onde cada produto decidido vende: oculto (``UNPUBLISH``) ou só no balcão (``COUNTER_ONLY``).

    O seed chama esta função depois da mercearia, e o comando a chama dentro da
    transação dele (o ensaio desfaz). Idempotente: o que já está como o dono
    decidiu não é tocado. Devolve ``{"unpublished", "counter_only", "missing"}``.
    """
    from shopman.offerman.models import ListingItem, Product

    from shopman.backstage.services import catalog as catalog_service
    from shopman.backstage.services.exceptions import CatalogError
    from shopman.shop.services import listing_mirror
    from shopman.shop.services.sku_records import POS_LISTING, remote_listing_refs

    report: dict[str, list] = {"unpublished": [], "counter_only": [], "missing": []}
    products = {p.sku: p for p in Product.objects.filter(
        sku__in=[s for s, _r in UNPUBLISH] + [s for s, _r in COUNTER_ONLY]
    )}

    for sku, _reason in UNPUBLISH:
        product = products.get(sku)
        if product is None:
            report["missing"].append(sku)
            continue
        if product.is_published:
            product.is_published = False
            product.save(update_fields=["is_published"])
            report["unpublished"].append((sku, product.name))

    # A vitrine espelhada (WhatsApp segue a loja online) acompanha a fonte.
    remote = [ref for ref in remote_listing_refs() if not listing_mirror.source_ref(ref)]
    for sku, _reason in COUNTER_ONLY:
        product = products.get(sku)
        if product is None:
            report["missing"].append(sku)
            continue
        changed: list[str] = []
        try:
            cells = ListingItem.objects.filter(product=product, listing__ref__in=[POS_LISTING, *remote])
            for ref, published, sellable in cells.values_list("listing__ref", "is_published", "is_sellable"):
                live = ref == POS_LISTING
                if (published, sellable) != (live, live):
                    catalog_service.set_cell(sku, ref, is_published=live, is_sellable=live, actor=actor)
                    changed.append(f"{ref} {'vendendo' if live else 'pausado'}")
            if not (product.is_published and product.is_sellable):
                catalog_service.update_product_detail(sku, {"is_published": True, "is_sellable": True}, actor=actor)
                changed.append("publicado")
        except CatalogError as exc:
            raise CommandError(f"{sku}: {exc}") from exc
        if changed:
            report["counter_only"].append((sku, product.name, ", ".join(changed)))
    return report


class Command(BaseCommand):
    help = "Aplica as decisões do dono sobre o catálogo: exclui, oculta e deixa só no balcão."

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply", action="store_true",
            help="Grava. Sem isto o comando executa e desfaz, e só mostra o relatório.",
        )

    def handle(self, *args, **options):
        from shopman.offerman.models import Product, ProductComponent

        from shopman.backstage.models import ProductAlias

        apply = options["apply"]
        out = self.stdout

        targets = {p.sku: p for p in Product.objects.filter(sku__in=[s for s, _r in DELETE])}

        # Peça de bundle vivo não se apaga por comando: o bundle ficaria oco.
        locked = {
            c.component.sku: c.parent.sku
            for c in ProductComponent.objects.filter(
                component__sku__in=[s for s, _r in DELETE]
            ).select_related("component", "parent")
        }
        if locked:
            for component, bundle in sorted(locked.items()):
                self.stderr.write(self.style.ERROR(
                    f"⛔ {component} é peça do bundle {bundle}. Apagá-lo deixaria o bundle sem "
                    "conteúdo — decida o bundle primeiro."
                ))
            raise CommandError("Nada foi gravado.")

        deleted: list[tuple[str, str, int, int]] = []

        with transaction.atomic():
            shelf = apply_shelf()
            unpublished, counter_only, missing = shelf["unpublished"], shelf["counter_only"], shelf["missing"]

            for sku, _reason in DELETE:
                product = targets.get(sku)
                if product is None:
                    missing.append(sku)
                    continue
                # O de-para sobrevive ao produto, com a FK vazia: é assim que o
                # B.I. continua lendo a venda antiga pelo nome da origem.
                detached_aliases = ProductAlias.objects.filter(product=product).update(product=None)
                removed_bindings = self._remove_bindings(product)
                name = product.name
                product.delete()
                deleted.append((sku, name, detached_aliases, removed_bindings))

            if not apply:
                transaction.set_rollback(True)

        verb = "Feito" if apply else "Faria"
        if deleted:
            out.write(self.style.SUCCESS(f"\n{verb}: {len(deleted)} produto(s) apagado(s)."))
            for sku, name, detached_aliases, removed_bindings in deleted:
                extra = []
                if detached_aliases:
                    extra.append(f"{detached_aliases} de-para(s) ficaram sem produto (a série segue pelo nome)")
                if removed_bindings:
                    extra.append(f"{removed_bindings} vínculo(s) de canal desfeito(s)")
                out.write(f"  {sku:18s} {name[:34]:34s} {'· ' + ', '.join(extra) if extra else ''}")
        if unpublished:
            out.write(self.style.SUCCESS(f"\n{verb}: {len(unpublished)} oculto(s) em todos os canais."))
            for sku, name in unpublished:
                out.write(f"  {sku:18s} {name[:34]}")
        if counter_only:
            out.write(self.style.SUCCESS(f"\n{verb}: {len(counter_only)} só no balcão (PDV vende, remotos pausados)."))
            for sku, name, changed in counter_only:
                out.write(f"  {sku:18s} {name[:34]:34s} · {changed}")
        if not deleted and not unpublished and not counter_only:
            out.write(self.style.SUCCESS("\nNada a fazer: as decisões já estão aplicadas."))

        if missing:
            out.write(f"\n{len(missing)} já não estão no catálogo: {', '.join(sorted(set(missing)))}")

        out.write(self.style.WARNING(
            "\n⚠️  Produto apagado não tem destino de redirect: a URL dele é 410, não 301, "
            "e a lápide com as coleções de origem foi gravada junto do delete."
        ))
        if not apply:
            out.write(self.style.WARNING("\n(ensaio: executado e desfeito, nada gravado. Para gravar: --apply)"))

    def _remove_bindings(self, product) -> int:
        """O vínculo com cardápio de canal externo some com o produto."""
        from shopman.shop.models import CatalogBinding

        removed, _ = CatalogBinding.objects.filter(product=product).delete()
        return removed
