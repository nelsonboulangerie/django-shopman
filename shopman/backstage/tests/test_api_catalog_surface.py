"""Headless catalog matrix API contract (api/v1/backstage/catalog/*).

The catalog hub surface the Gestor consumes: read the produto × superfície matrix
and mutate cells (pause/publish/price) + bulk scoped to surface/collection/skus.
Gate: ``shop.manage_catalog`` (staff operator). Staff without it — and non-staff —
are blocked.
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import Permission, User
from django.contrib.contenttypes.models import ContentType
from shopman.offerman.models import (
    Collection,
    CollectionItem,
    Listing,
    ListingItem,
    Product,
)

from shopman.shop.models import Channel, Shop
from shopman.shop.services import attributes
from shopman.shop.tests._display import display_channel


def _manage_catalog_perm() -> Permission:
    return Permission.objects.get(
        content_type=ContentType.objects.get(app_label="shop", model="shop"),
        codename="manage_catalog",
    )


@pytest.fixture
def shop(db):
    return Shop.objects.create(name="Loja")


@pytest.fixture
def operator(db, shop):
    user = User.objects.create_user("catalog-api", password="pw", is_staff=True)
    user.user_permissions.add(_manage_catalog_perm())
    return user


@pytest.fixture
def plain_staff(db, shop):
    return User.objects.create_user("plain-staff", password="pw", is_staff=True)


@pytest.fixture
def catalog(db):
    """Duas superfícies (web, ifood), dois produtos, células e uma coleção."""
    Channel.objects.create(ref="web", name="Loja online", is_active=True, display_order=1)
    Channel.objects.create(ref="ifood", name="iFood", is_active=True, display_order=2)
    web = Listing.objects.create(ref="web", name="Web", is_active=True)
    ifood = Listing.objects.create(ref="ifood", name="iFood", is_active=True)

    pao = Product.objects.create(
        sku="PAO", name="Pão", unit="un", base_price_q=500, is_published=True, is_sellable=True
    )
    pao.keywords.add("padaria")
    bolo = Product.objects.create(
        sku="BOLO", name="Bolo", unit="un", base_price_q=4500, is_published=True, is_sellable=True
    )

    coll = Collection.objects.create(ref="doces", name="Doces", is_active=True)
    CollectionItem.objects.create(collection=coll, product=bolo, is_primary=True)

    ListingItem.objects.create(listing=web, product=pao, price_q=600)
    ListingItem.objects.create(listing=web, product=bolo, price_q=4800)
    ListingItem.objects.create(listing=ifood, product=pao, price_q=650)
    return {"pao": pao, "bolo": bolo, "coll": coll}


MATRIX_URL = "/api/v1/backstage/catalog/"
CELL_URL = "/api/v1/backstage/catalog/cell/"
PRODUCT_URL = "/api/v1/backstage/catalog/product/"
BULK_URL = "/api/v1/backstage/catalog/bulk/"
BULK_PRICE_URL = "/api/v1/backstage/catalog/bulk-price/"
REORDER_COLLECTIONS_URL = "/api/v1/backstage/catalog/reorder-collections/"
REORDER_ITEMS_URL = "/api/v1/backstage/catalog/reorder-items/"


# ── gate ────────────────────────────────────────────────────────────────────


def test_matrix_requires_manage_catalog(client, plain_staff, catalog):
    client.force_login(plain_staff)
    assert client.get(MATRIX_URL).status_code == 403


def test_matrix_blocks_anonymous(client, catalog):
    assert client.get(MATRIX_URL).status_code in (401, 403)


# ── read ────────────────────────────────────────────────────────────────────


def test_matrix_shape(client, operator, catalog):
    client.force_login(operator)
    resp = client.get(MATRIX_URL)
    assert resp.status_code == 200
    matrix = resp.json()["matrix"]

    refs = [s["ref"] for s in matrix["surfaces"]]
    assert refs == ["web", "ifood"]  # por display_order

    rows = {r["sku"]: r for r in matrix["rows"]}
    assert set(rows) == {"PAO", "BOLO"}

    # PAO está nas duas superfícies; BOLO só na web.
    pao_cells = {c["surface_ref"]: c for c in rows["PAO"]["cells"]}
    assert pao_cells["web"]["in_listing"] is True
    assert pao_cells["web"]["price_q"] == 600
    assert pao_cells["ifood"]["in_listing"] is True
    bolo_cells = {c["surface_ref"]: c for c in rows["BOLO"]["cells"]}
    assert bolo_cells["web"]["in_listing"] is True
    assert bolo_cells["ifood"]["in_listing"] is False

    colls = {c["ref"]: c for c in matrix["collections"]}
    assert colls["doces"]["product_count"] == 1


def test_matrix_hides_archived_by_default_and_exposes_explicit_filter(client, operator, catalog):
    catalog["bolo"].is_active = False
    catalog["bolo"].save(update_fields=["is_active"])
    client.force_login(operator)

    default_rows = client.get(MATRIX_URL).json()["matrix"]["rows"]
    assert [row["sku"] for row in default_rows] == ["PAO"]

    archived_rows = client.get(MATRIX_URL, {"archived": "true"}).json()["matrix"]["rows"]
    assert [row["sku"] for row in archived_rows] == ["BOLO"]
    assert archived_rows[0]["is_active"] is False
    assert archived_rows[0]["is_published"] is True
    assert archived_rows[0]["is_sellable"] is True
    assert not any(cell["available"] for cell in archived_rows[0]["cells"])

    collection_rows = client.get(
        MATRIX_URL, {"archived": "true", "collection": "doces"}
    ).json()["matrix"]
    assert [row["sku"] for row in collection_rows["rows"]] == ["BOLO"]
    assert collection_rows["collections"][0]["product_count"] == 1


def test_matrix_filtered_by_collection(client, operator, catalog):
    client.force_login(operator)
    resp = client.get(MATRIX_URL, {"collection": "doces"})
    assert resp.status_code == 200
    rows = resp.json()["matrix"]["rows"]
    assert [r["sku"] for r in rows] == ["BOLO"]  # só o membro de Doces
    # coleções (chips) permanecem completas, não filtradas
    assert {c["ref"] for c in resp.json()["matrix"]["collections"]} == {"doces"}


def test_matrix_filtered_by_smart_collection(client, operator, catalog):
    Collection.objects.create(
        ref="caros",
        name="Caros",
        is_active=True,
        rule={"match": "all", "conditions": [{"field": "base_price_q", "op": "gte", "value": 1000}]},
    )
    client.force_login(operator)
    resp = client.get(MATRIX_URL, {"collection": "caros"})
    assert resp.status_code == 200
    assert [r["sku"] for r in resp.json()["matrix"]["rows"]] == ["BOLO"]


# ── write: célula ─────────────────────────────────────────────────────────────


def test_cell_pause(client, operator, catalog):
    client.force_login(operator)
    resp = _post_cell(client, operator, {"sku": "PAO", "surface_ref": "web", "is_sellable": False})
    assert resp.status_code == 200
    assert resp.json()["is_sellable"] is False
    item = ListingItem.objects.get(listing__ref="web", product__sku="PAO")
    assert item.is_sellable is False


def test_cell_price(client, operator, catalog):
    client.force_login(operator)
    resp = _post_cell(client, operator, {"sku": "PAO", "surface_ref": "web", "price_q": 720})
    assert resp.status_code == 200
    assert ListingItem.objects.get(listing__ref="web", product__sku="PAO").price_q == 720


def test_cell_missing_without_membership_revision_conflicts(client, operator, catalog):
    client.force_login(operator)
    resp = _post_cell(client, operator, {"sku": "BOLO", "surface_ref": "ifood", "is_sellable": False})
    assert resp.status_code == 409  # A intenção da matriz não autoriza criar um vínculo ausente.
    assert not ListingItem.objects.filter(product__sku="BOLO", listing__ref="ifood").exists()


def test_cell_negative_price_rejected(client, operator, catalog):
    client.force_login(operator)
    resp = _post_cell(client, operator, {"sku": "PAO", "surface_ref": "web", "price_q": -1})
    assert resp.status_code == 400


def test_preco_ilegivel_e_400_e_nao_um_sucesso_que_nao_mudou_nada(client, operator, catalog):
    """O `_as_int` antigo devolvia None para lixo, e None significa "não mexe no preço".

    O efeito era o pior possível em dinheiro: a tela recebia 200, o operador via
    "salvo", e o preço continuava o antigo. Falhar aberto e CALADO — exatamente o que
    a régua da casa proíbe onde há dinheiro.
    """
    antes = ListingItem.objects.get(listing__ref="web", product__sku="PAO").price_q

    resp = _post_cell(client, operator, {"sku": "PAO", "surface_ref": "web", "price_q": "abc"})

    assert resp.status_code == 400
    assert resp.json()["field"] == "price_q"
    assert ListingItem.objects.get(listing__ref="web", product__sku="PAO").price_q == antes


def test_preco_ausente_continua_significando_nao_mexa(client, operator, catalog):
    """Assert-negativo: a chave ausente NÃO virou erro. Só o lixo virou."""
    antes = ListingItem.objects.get(listing__ref="web", product__sku="PAO").price_q

    resp = _post_cell(client, operator, {"sku": "PAO", "surface_ref": "web", "is_sellable": False})

    assert resp.status_code == 200
    assert ListingItem.objects.get(listing__ref="web", product__sku="PAO").price_q == antes


def _post_cell(client, operator, payload):
    from uuid import uuid4

    client.force_login(operator)
    matrix = client.get(MATRIX_URL).json()["matrix"]
    cell = next((cell for row in matrix["rows"] if row["sku"] == payload["sku"] for cell in row["cells"] if cell["surface_ref"] == payload["surface_ref"]), {})
    action = cell.get("action") or {"payload_schema": {"base_revision": "unavailable", "base_revisions": {}, "expected_actor_id": operator.pk}}
    return client.post(CELL_URL, data={**action["payload_schema"], **payload}, content_type="application/json", HTTP_IDEMPOTENCY_KEY=str(uuid4()))


# ── write: produto ("globalzinho") ─────────────────────────────────────────────


def test_product_pause_gates_every_surface(client, operator, catalog):
    """Pausar no nível produto derruba a disponibilidade em TODOS os canais."""
    client.force_login(operator)
    resp = _post_product(client, operator, {"sku": "PAO", "is_sellable": False})
    assert resp.status_code == 200
    assert resp.json()["product"]["is_sellable"] is False

    pao = Product.objects.get(sku="PAO")
    assert pao.is_sellable is False
    # As células (listing-level) ficam intactas; o gate é produto-level.
    for item in ListingItem.objects.filter(product__sku="PAO"):
        assert item.is_sellable is True
    # E a matriz reflete indisponível em toda superfície do produto.
    matrix = client.get(MATRIX_URL).json()["matrix"]
    pao_row = next(r for r in matrix["rows"] if r["sku"] == "PAO")
    assert pao_row["is_sellable"] is False
    assert all(not c["available"] for c in pao_row["cells"] if c["in_listing"])


def test_product_reactivate(client, operator, catalog):
    Product.objects.filter(sku="PAO").update(is_sellable=False)
    client.force_login(operator)
    resp = _post_product(client, operator, {"sku": "PAO", "is_sellable": True})
    assert resp.status_code == 200
    assert Product.objects.get(sku="PAO").is_sellable is True


def test_product_requires_field(client, operator, catalog):
    client.force_login(operator)
    resp = _post_product(client, operator, {"sku": "PAO"})
    assert resp.status_code == 400


def test_product_unknown_returns_404(client, operator, catalog):
    client.force_login(operator)
    resp = _post_product(client, operator, {"sku": "NOPE", "is_sellable": False})
    assert resp.status_code == 404


def test_product_requires_manage_catalog(client, plain_staff, catalog):
    client.force_login(plain_staff)
    resp = client.post(
        PRODUCT_URL,
        data={"sku": "PAO", "is_sellable": False},
        content_type="application/json",
    )
    assert resp.status_code == 403


# ── write: bulk ───────────────────────────────────────────────────────────────


def test_bulk_by_skus(client, operator, catalog):
    client.force_login(operator)
    resp = _post_price_intention(client,
        BULK_URL,
        data={"surface_ref": "web", "skus": ["PAO", "BOLO"], "is_sellable": False},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["count"] == 2
    assert not ListingItem.objects.filter(listing__ref="web", is_sellable=True).exists()


def test_bulk_by_collection(client, operator, catalog):
    client.force_login(operator)
    resp = _post_price_intention(client,
        BULK_URL,
        data={"surface_ref": "web", "collection_ref": "doces", "is_published": False},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["count"] == 1  # só BOLO está em Doces
    assert ListingItem.objects.get(listing__ref="web", product__sku="BOLO").is_published is False
    # PAO (fora da coleção) intacto
    assert ListingItem.objects.get(listing__ref="web", product__sku="PAO").is_published is True


def test_bulk_by_smart_collection(client, operator, catalog):
    """Bulk scoped a uma coleção SMART resolve por regra."""
    Collection.objects.create(
        ref="caros",
        name="Caros",
        is_active=True,
        rule={"match": "all", "conditions": [{"field": "base_price_q", "op": "gte", "value": 1000}]},
    )
    client.force_login(operator)
    resp = _post_price_intention(client,
        BULK_URL,
        data={"surface_ref": "web", "collection_ref": "caros", "is_sellable": False},
        content_type="application/json",
    )
    assert resp.status_code == 200
    # só BOLO (4500) >= 1000; PAO (500) não
    assert resp.json()["count"] == 1
    assert ListingItem.objects.get(listing__ref="web", product__sku="BOLO").is_sellable is False


def test_bulk_requires_field(client, operator, catalog):
    client.force_login(operator)
    resp = _post_price_intention(client,
        BULK_URL,
        data={"surface_ref": "web", "skus": ["PAO"]},
        content_type="application/json",
    )
    assert resp.status_code == 400  # nem is_published nem is_sellable


# ── write: preço em lote ───────────────────────────────────────────────────────


def _post_price_intention(client, url, *, data, **kwargs):
    from uuid import uuid4

    response = client.post(url, {**data, "preview": True}, content_type="application/json")
    if response.status_code != 200:
        return response
    preview = response.json()["preview"]
    return client.post(url, {**data, "base_revision": preview["base_revision"],
                            "expected_actor_id": preview["expected_actor_id"]},
                       HTTP_IDEMPOTENCY_KEY=str(uuid4()), **kwargs)


def test_bulk_price_set(client, operator, catalog):
    client.force_login(operator)
    resp = _post_price_intention(client,
        BULK_PRICE_URL,
        data={"surface_ref": "web", "skus": ["PAO", "BOLO"], "op": "set", "value": 999},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["count"] == 2
    assert ListingItem.objects.get(listing__ref="web", product__sku="PAO").price_q == 999
    assert ListingItem.objects.get(listing__ref="web", product__sku="BOLO").price_q == 999


def test_bulk_price_pct_rounds(client, operator, catalog):
    client.force_login(operator)
    # PAO web = 600 → +10% = 660
    resp = _post_price_intention(client,
        BULK_PRICE_URL,
        data={"surface_ref": "web", "skus": ["PAO"], "op": "pct", "value": 10},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert ListingItem.objects.get(listing__ref="web", product__sku="PAO").price_q == 660


def test_bulk_price_delta_that_reaches_zero_is_refused(client, operator, catalog):
    client.force_login(operator)
    # PAO web = 600; delta -1000 levaria a zero. Preço zero no canal ligado
    # vira "Sem preço" no PDV (beta 05/11, GES-05): recusa no dialeto da casa.
    resp = _post_price_intention(client,
        BULK_PRICE_URL,
        data={"surface_ref": "web", "skus": ["PAO"], "op": "delta", "value": -1000},
        content_type="application/json",
    )
    assert resp.status_code == 400
    body = resp.json()
    assert body["detail"] and body["field"] in body["errors"]
    assert ListingItem.objects.get(listing__ref="web", product__sku="PAO").price_q == 600


def test_bulk_price_by_collection(client, operator, catalog):
    client.force_login(operator)
    # BOLO web = 4800; coleção Doces só tem BOLO; +50% = 7200
    resp = _post_price_intention(client,
        BULK_PRICE_URL,
        data={"surface_ref": "web", "collection_ref": "doces", "op": "pct", "value": 50},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["count"] == 1
    assert ListingItem.objects.get(listing__ref="web", product__sku="BOLO").price_q == 7200
    # PAO (fora da coleção) intacto
    assert ListingItem.objects.get(listing__ref="web", product__sku="PAO").price_q == 600


def test_bulk_price_invalid_op(client, operator, catalog):
    client.force_login(operator)
    resp = _post_price_intention(client,
        BULK_PRICE_URL,
        data={"surface_ref": "web", "skus": ["PAO"], "op": "multiply", "value": 2},
        content_type="application/json",
    )
    assert resp.status_code == 400


def test_bulk_price_set_negative_rejected(client, operator, catalog):
    client.force_login(operator)
    resp = _post_price_intention(client,
        BULK_PRICE_URL,
        data={"surface_ref": "web", "skus": ["PAO"], "op": "set", "value": -1},
        content_type="application/json",
    )
    assert resp.status_code == 400


def test_bulk_all_channels_pause(client, operator, catalog):
    """surface_ref='*' aplica em todos os canais ativos."""
    client.force_login(operator)
    resp = _post_price_intention(client,
        BULK_URL,
        data={"surface_ref": "*", "skus": ["PAO"], "is_sellable": False},
        content_type="application/json",
    )
    assert resp.status_code == 200
    # PAO está em web + ifood → ambos pausados
    assert not ListingItem.objects.filter(product__sku="PAO", is_sellable=True).exists()


def test_bulk_price_all_channels(client, operator, catalog):
    client.force_login(operator)
    resp = _post_price_intention(client,
        BULK_PRICE_URL,
        data={"surface_ref": "*", "skus": ["PAO"], "op": "set", "value": 1234},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert ListingItem.objects.get(listing__ref="web", product__sku="PAO").price_q == 1234
    assert ListingItem.objects.get(listing__ref="ifood", product__sku="PAO").price_q == 1234


def test_bulk_price_requires_manage_catalog(client, plain_staff, catalog):
    client.force_login(plain_staff)
    resp = _post_price_intention(client,
        BULK_PRICE_URL,
        data={"surface_ref": "web", "skus": ["PAO"], "op": "set", "value": 100},
        content_type="application/json",
    )
    assert resp.status_code == 403


# ── reordenação ────────────────────────────────────────────────────────────────


def test_reorder_collections(client, operator, catalog):
    Collection.objects.create(ref="paes", name="Pães", is_active=True, sort_order=0)
    Collection.objects.filter(ref="doces").update(sort_order=9)
    client.force_login(operator)
    resp = _reorder(client, REORDER_COLLECTIONS_URL, {"ordered_refs": ["doces", "paes"]})
    assert resp.status_code == 200
    assert Collection.objects.get(ref="doces").sort_order == 0
    assert Collection.objects.get(ref="paes").sort_order == 1


def test_reorder_items_manual(client, operator, catalog):
    coll = Collection.objects.get(ref="doces")
    CollectionItem.objects.create(
        collection=coll, product=Product.objects.get(sku="PAO"), sort_order=0
    )
    CollectionItem.objects.filter(collection=coll, product__sku="BOLO").update(sort_order=9)
    client.force_login(operator)
    resp = _reorder(client, REORDER_ITEMS_URL, {"ref": "doces", "ordered_skus": ["BOLO", "PAO"]})
    assert resp.status_code == 200
    assert CollectionItem.objects.get(collection=coll, product__sku="BOLO").sort_order == 0
    assert CollectionItem.objects.get(collection=coll, product__sku="PAO").sort_order == 1


# ── feeds como colunas (superfície menuboard/plataforma, não-transacional) ─



def _paused_skus(ref: str) -> set[str]:
    """A pausa local do canal de exibição — antes vivia em ``Feed.options``."""
    channel = Channel.objects.get(ref=ref)
    return {str(x) for x in ((channel.config or {}).get("display") or {}).get("paused_skus") or []}


@pytest.fixture
def catalog_with_display(catalog):
    """Um canal de exibição (quadro) mostrando a coleção Doces (só BOLO é membro)."""
    display_channel("tv-salao", "TV do Salão", collections=["doces"], prices_from="pdv")
    return catalog


def test_matrix_includes_feed_column(client, operator, catalog_with_display):
    """O feed entra como coluna à direita dos canais, marcada não-transacional."""
    client.force_login(operator)
    matrix = client.get(MATRIX_URL).json()["matrix"]
    surfaces = {s["ref"]: s for s in matrix["surfaces"]}
    assert [s["ref"] for s in matrix["surfaces"]] == ["web", "ifood", "tv-salao"]
    tv = surfaces["tv-salao"]
    assert tv["kind"] == "display"
    assert tv["transactional"] is False
    assert tv["output_path"] == "/menuboard/tv-salao/"


def test_switched_off_channel_and_feed_leave_the_columns(client, operator, catalog_with_display):
    """Desligado no toggle da aba Canais = fora das colunas — venda ou exibição.

    Antes, o feed desligado continuava coluna ("Pausado", esmaecido) e o canal de
    venda desligado só saía pelo carimbo. Agora a janela do toggle vale pelo
    relógio: desligar por 1 hora já tira a coluna, sem esperar o worker.
    """
    from shopman.shop.services import channel_switch

    client.force_login(operator)
    channel_switch.request_switch("tv-salao", False, period="1h", reason="Falta de produto", actor=operator)
    channel_switch.request_switch("ifood", False, period="open", reason="Loja cheia", actor=operator)
    matrix = client.get(MATRIX_URL).json()["matrix"]
    assert [s["ref"] for s in matrix["surfaces"]] == ["web"]


def test_surface_short_name_falls_back_to_name(client, operator, catalog_with_display):
    """Sem rótulo curto configurado, `short_name` repete o `name` (nunca vem vazio)."""
    client.force_login(operator)
    surfaces = {s["ref"]: s for s in client.get(MATRIX_URL).json()["matrix"]["surfaces"]}
    assert surfaces["tv-salao"]["short_name"] == "TV do Salão"
    assert surfaces["web"]["short_name"] == surfaces["web"]["name"]


def test_surface_short_name_comes_from_one_place(client, operator, catalog_with_display):
    """O rótulo curto vem de `config.short_name` — transacional E exibição.

    Antes o canal lia de `ChannelConfig` e o feed de `Feed.options`: mesma
    pergunta, dois lugares. Absorvido o Feed, sobra um.
    """
    for ref, short in (("web", "Site"), ("tv-salao", "TV1")):
        channel = Channel.objects.get(ref=ref)
        channel.config = {**(channel.config or {}), "short_name": short}
        channel.save(update_fields=["config"])

    client.force_login(operator)
    surfaces = {s["ref"]: s for s in client.get(MATRIX_URL).json()["matrix"]["surfaces"]}
    assert surfaces["web"]["short_name"] == "Site"
    assert surfaces["web"]["name"] != "Site"  # o nome completo segue intacto
    assert surfaces["tv-salao"]["short_name"] == "TV1"
    assert surfaces["tv-salao"]["name"] == "TV do Salão"


def test_inactive_channel_leaves_the_matrix(client, operator, catalog_with_display):
    """Canal inativo (ex.: WhatsApp, sem implementação) some das colunas."""
    Channel.objects.filter(ref="web").update(is_active=False)
    client.force_login(operator)
    matrix = client.get(MATRIX_URL).json()["matrix"]
    assert "web" not in [s["ref"] for s in matrix["surfaces"]]
    assert all(c["surface_ref"] != "web" for r in matrix["rows"] for c in r["cells"])


def test_feed_cell_membership_and_no_price(client, operator, catalog_with_display):
    """Célula de feed: membro (via coleção) disponível, sem preço; não-membro N/A."""
    client.force_login(operator)
    matrix = client.get(MATRIX_URL).json()["matrix"]
    rows = {r["sku"]: r for r in matrix["rows"]}

    bolo_tv = next(c for c in rows["BOLO"]["cells"] if c["surface_ref"] == "tv-salao")
    assert bolo_tv["in_listing"] is True  # BOLO está em Doces → no feed
    assert bolo_tv["available"] is True
    assert bolo_tv["price_q"] is None  # feed não transaciona

    pao_tv = next(c for c in rows["PAO"]["cells"] if c["surface_ref"] == "tv-salao")
    assert pao_tv["in_listing"] is False  # PAO não está em Doces → fora deste feed


def test_feed_cell_pause_routes_to_feed(client, operator, catalog_with_display):
    """Pausar a célula grava em config.display.paused_skus (sem tocar listings)."""
    client.force_login(operator)
    resp = _post_cell(client, operator, {"sku": "BOLO", "surface_ref": "tv-salao", "is_sellable": False})
    assert resp.status_code == 200
    assert resp.json()["is_sellable"] is False
    assert _paused_skus("tv-salao") == {"BOLO"}

    # e a matriz reflete indisponível só nesta coluna
    matrix = client.get(MATRIX_URL).json()["matrix"]
    bolo_tv = next(
        c for r in matrix["rows"] if r["sku"] == "BOLO" for c in r["cells"] if c["surface_ref"] == "tv-salao"
    )
    assert bolo_tv["available"] is False

    # ativar remove da lista
    resp = _post_cell(client, operator, {"sku": "BOLO", "surface_ref": "tv-salao", "is_sellable": True})
    assert resp.status_code == 200
    assert _paused_skus("tv-salao") == set()


def _hidden_skus(ref: str) -> set[str]:
    channel = Channel.objects.get(ref=ref)
    return {str(x) for x in ((channel.config or {}).get("display") or {}).get("hidden_skus") or []}


def test_feed_cell_hide_routes_to_feed(client, operator, catalog_with_display):
    """Ocultar a célula grava em config.display.hidden_skus, separado da pausa."""
    client.force_login(operator)
    resp = _post_cell(client, operator, {"sku": "BOLO", "surface_ref": "tv-salao", "is_published": False})
    assert resp.status_code == 200
    assert resp.json()["is_published"] is False
    assert resp.json()["is_sellable"] is True
    assert _hidden_skus("tv-salao") == {"BOLO"}
    assert _paused_skus("tv-salao") == set()

    matrix = client.get(MATRIX_URL).json()["matrix"]
    bolo_tv = next(
        c for r in matrix["rows"] if r["sku"] == "BOLO" for c in r["cells"] if c["surface_ref"] == "tv-salao"
    )
    assert bolo_tv["is_published"] is False
    assert bolo_tv["is_sellable"] is True
    assert bolo_tv["available"] is False

    resp = _post_cell(client, operator, {"sku": "BOLO", "surface_ref": "tv-salao", "is_published": True})
    assert resp.status_code == 200
    assert _hidden_skus("tv-salao") == set()


def test_feed_bulk_hide(client, operator, catalog_with_display):
    client.force_login(operator)
    resp = _post_price_intention(client,
        BULK_URL,
        data={"surface_ref": "tv-salao", "skus": ["BOLO"], "is_published": False},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["count"] == 1
    assert _hidden_skus("tv-salao") == {"BOLO"}
    assert _paused_skus("tv-salao") == set()


def test_feed_cell_price_rejected(client, operator, catalog_with_display):
    """Feed não aceita preço — só pausar/ativar e ocultar/exibir."""
    client.force_login(operator)
    resp = _post_cell(client, operator, {"sku": "BOLO", "surface_ref": "tv-salao", "price_q": 100})
    assert resp.status_code == 400


def test_global_pause_gates_feed_column(client, operator, catalog_with_display):
    """A pausa global do produto atinge o feed (cada um é um)."""
    client.force_login(operator)
    _post_product(client, operator, {"sku": "BOLO", "is_sellable": False})
    matrix = client.get(MATRIX_URL).json()["matrix"]
    bolo_tv = next(
        c for r in matrix["rows"] if r["sku"] == "BOLO" for c in r["cells"] if c["surface_ref"] == "tv-salao"
    )
    assert bolo_tv["available"] is False  # global gateia o feed mesmo sem pausa local


def test_feed_bulk_pause(client, operator, catalog_with_display):
    """Bulk numa coluna de feed pausa os itens (options[paused_skus])."""
    client.force_login(operator)
    resp = _post_price_intention(client,
        BULK_URL,
        data={"surface_ref": "tv-salao", "skus": ["BOLO"], "is_sellable": False},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["count"] == 1
    assert _paused_skus("tv-salao") == {"BOLO"}


def test_reorder_items_smart_rejected(client, operator, catalog):
    Collection.objects.create(
        ref="caros",
        name="Caros",
        is_active=True,
        rule={"match": "all", "conditions": [{"field": "base_price_q", "op": "gte", "value": 1000}]},
    )
    client.force_login(operator)
    resp = client.post(
        REORDER_ITEMS_URL,
        data={"collection_ref": "caros", "ordered_skus": ["BOLO"]},
        content_type="application/json",
    )
    assert resp.status_code == 400  # coleção por regra não tem ordem manual


# ── Arc C: sync-status + resync ───────────────────────────────────────────────

SYNC_STATUS_URL = "/api/v1/backstage/catalog/sync-status/"
RESYNC_URL = "/api/v1/backstage/catalog/resync/"


def test_sync_status_requires_manage_catalog(client, plain_staff, catalog):
    client.force_login(plain_staff)
    assert client.get(SYNC_STATUS_URL).status_code == 403


def test_sync_status_returns_recorded_states(client, operator, catalog):
    from shopman.shop.services import catalog_sync

    catalog_sync.record_sync("PAO", "meta", status="synced", external_id="PAO")
    catalog_sync.record_sync("PAO", "google", status="error", error="boom")

    client.force_login(operator)
    resp = client.get(SYNC_STATUS_URL)
    assert resp.status_code == 200
    data = resp.json()["sync_status"]
    assert data["PAO"]["meta"]["status"] == "synced"
    assert data["PAO"]["meta"]["last_synced_at"]
    assert data["PAO"]["google"]["status"] == "error"
    assert data["PAO"]["google"]["error"] == "boom"


def test_sync_status_filtered_by_channel(client, operator, catalog):
    from shopman.shop.services import catalog_sync

    catalog_sync.record_sync("PAO", "meta", status="synced")
    catalog_sync.record_sync("PAO", "google", status="synced")

    client.force_login(operator)
    data = client.get(SYNC_STATUS_URL, {"channel_ref": "meta"}).json()["sync_status"]
    assert set(data["PAO"]) == {"meta"}


def test_resync_requires_sku(client, operator, catalog):
    client.force_login(operator)
    resp = client.post(RESYNC_URL, data={}, content_type="application/json")
    assert resp.status_code == 400


def test_resync_enqueues_directive(client, operator, catalog, monkeypatch):
    from uuid import uuid4

    from shopman.offerman import conf
    from shopman.orderman.models import Directive

    from shopman.shop.directives import CATALOG_PROJECT_SKU

    monkeypatch.setattr(conf, "get_projection_backend_channels", lambda: ["ifood"])
    client.force_login(operator)
    action = client.get(RESYNC_URL, {"sku": "PAO"}).json()["action"]
    resp = client.post(
        RESYNC_URL,
        data={**action["payload_schema"], "sku": "PAO", "channel_ref": "ifood"},
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["channels"] == ["ifood"]
    assert Directive.objects.filter(topic=CATALOG_PROJECT_SKU, payload__sku="PAO").exists()


# ── Arc H: sync por célula + PIM na linha + escrita PIM ───────────────────────

SOCIAL_URL = "/api/v1/backstage/catalog/social/"


def test_matrix_cell_carries_sync_status(client, operator, catalog):
    """O estado de sync por (produto × plataforma) entra na célula da matriz."""
    from shopman.shop.services import catalog_sync

    catalog_sync.record_sync("PAO", "ifood", status="synced", external_id="EXT-1")
    client.force_login(operator)
    matrix = client.get(MATRIX_URL).json()["matrix"]
    rows = {r["sku"]: r for r in matrix["rows"]}
    cells = {c["surface_ref"]: c for c in rows["PAO"]["cells"]}
    assert cells["ifood"]["sync_status"] == "synced"
    assert cells["ifood"]["synced_at"]  # ISO carimbado
    # sem registro → vazio (nunca sincronizado / superfície que não projeta)
    assert cells["web"]["sync_status"] == ""


def test_matrix_row_carries_social_pim(client, operator, catalog):
    """Atributos PIM sociais (brand/categoria) chegam na linha + flag de prontidão."""
    from shopman.offerman.contrib.social.schema import (
        ProductSocialAttributes,
        set_social_attributes,
    )

    pao = catalog["pao"]
    pao.metadata = set_social_attributes(
        pao.metadata,
        ProductSocialAttributes(brand="Nelson", google_product_category="Food"),
    )
    pao.save(update_fields=["metadata"])

    client.force_login(operator)
    matrix = client.get(MATRIX_URL).json()["matrix"]
    rows = {r["sku"]: r for r in matrix["rows"]}
    assert rows["PAO"]["social"]["brand"] == "Nelson"
    assert rows["PAO"]["pim_complete"] is True
    # BOLO sem PIM → incompleto
    assert rows["BOLO"]["pim_complete"] is False


def test_social_write_requires_manage_catalog(client, plain_staff, catalog):
    client.force_login(plain_staff)
    resp = client.post(SOCIAL_URL, data={"sku": "PAO"}, content_type="application/json")
    assert resp.status_code == 403


def _post_social_intention(client, url, *, data, **kwargs):
    from uuid import uuid4

    observed = client.get(url, {"sku": data["sku"]})
    if observed.status_code != 200:
        return observed
    patch = {key: value for key, value in data.items() if key != "sku"}
    return client.post(url, {**observed.json()["action"]["payload_schema"], "sku": data["sku"], "patch": {"social": patch}},
        HTTP_IDEMPOTENCY_KEY=str(uuid4()), **kwargs)


def test_social_write_persists_and_validates(client, operator, catalog):
    client.force_login(operator)
    # grava marca + categoria
    resp = _post_social_intention(client,
        SOCIAL_URL,
        data={"sku": "PAO", "brand": "Nelson", "google_product_category": "Food"},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["social"]["brand"] == "Nelson"

    catalog["pao"].refresh_from_db()
    assert catalog["pao"].metadata["social"]["brand"] == "Nelson"

    # merge parcial: enviar só hashtags mantém a marca
    resp = _post_social_intention(client,
        SOCIAL_URL,
        data={"sku": "PAO", "hashtags": ["pão", "artesanal"]},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["social"]["brand"] == "Nelson"
    assert resp.json()["social"]["hashtags"] == ["pão", "artesanal"]

    # GTIN inválido → 400 com mensagem
    resp = _post_social_intention(client,
        SOCIAL_URL,
        data={"sku": "PAO", "gtin": "123"},
        content_type="application/json",
    )
    assert resp.status_code == 400
    assert "GTIN" in resp.json()["detail"]


def test_social_read_roundtrips(client, operator, catalog):
    client.force_login(operator)
    _post_social_intention(client,
        SOCIAL_URL,
        data={"sku": "BOLO", "brand": "Nelson", "condition": "new"},
        content_type="application/json",
    )
    resp = client.get(SOCIAL_URL, {"sku": "BOLO"})
    assert resp.status_code == 200
    assert resp.json()["social"]["brand"] == "Nelson"


def test_matrix_contract_keys_are_pinned(client, operator, catalog):
    """Contrato de superfície: as chaves da matriz batem com o mirror TS (types/catalog.ts).

    Guardrail — adicionar/remover um campo da projection é mudança consciente: quebra
    aqui e força atualizar o tipo TS em lockstep. (Arc H acrescentou sync por célula +
    PIM na linha.)
    """
    client.force_login(operator)
    matrix = client.get(MATRIX_URL).json()["matrix"]

    assert set(matrix) == {
        "surfaces", "rows", "collections", "vocation_pending",
        # Paginação/filtro/ordenação no servidor (onda 1, fatia B).
        "total", "page", "page_size", "has_next", "order", "query", "date_from", "date_to",
        # Contagens por opção das facetas de multi-escolha (onda 1, fatia B).
        "facets",
        # "Todas" conta o catálogo inteiro, não a página (beta 05/11, GES-08).
        "all_product_count",
    }

    # Contrato das contagens: chaves dos valores de cada faceta de lista.
    assert set(matrix["facets"]) == {"stock", "sync_status"}
    assert set(matrix["facets"]["stock"]) == {"ok", "low", "out"}
    assert set(matrix["facets"]["sync_status"]) == {"synced", "pending", "error", "never"}

    surface = matrix["surfaces"][0]
    assert set(surface) == {
        "ref", "name", "short_name", "is_projection_target", "sync_status", "kind",
        "transactional", "icon", "output_path", "sync_key",
    }

    row = matrix["rows"][0]
    assert set(row) == {
        "sku", "name", "image_url", "primary_collection", "primary_collection_name",
        "is_active", "is_published", "is_sellable", "base_price_q", "base_price_display", "edit_url",
        "stock_tracked", "stock_qty", "sold_out", "low_stock", "replenish_qty",
        "keywords", "cells", "social", "pim_complete",
        "hidden_by_inactive_collection", "has_vocation", "product_action", "resync_action",
    }

    cell = row["cells"][0]
    assert set(cell) == {
        "surface_ref", "in_listing", "is_published", "is_sellable", "available",
        "price_q", "price_display", "sync_status", "sync_error", "synced_at", "action", "pause_audit",
        "valid_from", "valid_until",
    }

    assert set(row["social"]) == {
        "brand", "gtin", "mpn", "condition", "google_product_category",
        "tiktok_category_id", "hashtags", "social_caption", "has_data",
    }


def test_linha_marca_produto_fora_do_cardapio_por_colecao_desativada(client, operator, catalog):
    """O bolo tem UMA coleção; desativá-la o tira do cardápio sem tirar do ar.

    O pão fica de controle duplo: sem coleção nenhuma, ele é o "sem categoria"
    legítimo — o cardápio já o mostra no balde final, e ele não pode ser marcado.
    """
    client.force_login(operator)

    rows = {r["sku"]: r for r in client.get(MATRIX_URL).json()["matrix"]["rows"]}
    assert rows["BOLO"]["hidden_by_inactive_collection"] is False

    catalog["coll"].is_active = False
    catalog["coll"].save(update_fields=["is_active"])

    rows = {r["sku"]: r for r in client.get(MATRIX_URL).json()["matrix"]["rows"]}
    assert rows["BOLO"]["hidden_by_inactive_collection"] is True
    assert rows["PAO"]["hidden_by_inactive_collection"] is False


# ── detalhe do produto (painel de edição do Gestor) ──────────────────────────

DETAIL_URL = "/api/v1/backstage/catalog/product/{sku}/"


def test_product_detail_requires_manage_catalog(client, plain_staff, catalog):
    client.force_login(plain_staff)
    assert client.get(DETAIL_URL.format(sku="PAO")).status_code == 403


def test_product_detail_get_shape(client, operator, catalog):
    client.force_login(operator)
    resp = client.get(DETAIL_URL.format(sku="BOLO"))
    assert resp.status_code == 200
    product = resp.json()["product"]
    assert set(product) == {
        "sku", "name", "short_description", "long_description", "keywords",
        "base_price_q", "unit", "unit_weight_g", "availability_policy",
        "shelf_life_days", "storage_tip", "production_cycle_hours",
        "is_active", "is_published", "is_sellable", "ingredients_text",
        "image_url", "primary_collection", "primary_collection_name",
        "collections", "collection_choices", "listing_links", "components",
        # rotulagem de compra remota + blocos de JSONField com dono de schema
        "allergens", "dietary_info", "serves", "approx_dimensions",
        "allows_next_day_sale", "made_to_order", "ready_from",
        # preparo da encomenda na Cozinha (#2304): o do SKU e o padrão da loja
        "preorder_prep_minutes", "preorder_prep_default_minutes",
        # quando o item está acabando (DEV-2026-077): a % do SKU e o padrão da loja
        "running_low_percent", "running_low_default_percent",
        "nutrition_facts", "social", "fiscal",
        # somente-leitura, menos `confirmed`: o GTIN que a SEFAZ recusou (None sem recusa)
        "gtin_rejected",
        # somente-leitura: sentinels de derivação + escolhas de perfil fiscal
        "dietary_from_recipe", "nutrition_auto_filled", "fiscal_profiles", "fiscal_origins", "fiscal_warnings", "field_sources",
        # somente-leitura: selos do SKU (Comprável · Vendável · Produzido · Usado em receita)
        "roles",
        # vocação do SKU (ProductConsumptionTag, só para o B.I.) + escolhas ativas
        "vocation", "vocation_choices",
        # somente-leitura: onde dá para comprar agora (V4-G4, registro de faltas)
        "channel_availability",
        "back_at",
        "back_reason",
        "admin_history_path",
        # somente-leitura: o modo de produção da ficha vigente (ADR-040), None sem ficha
        "production",
    }
    assert product["production"] is None
    assert product["sku"] == "BOLO"
    assert product["base_price_q"] == 4500
    assert product["primary_collection"] == "doces"
    assert set(product["fiscal"]) == {"profile", "ncm", "cest", "unit", "origin"}
    assert {o["key"] for o in product["fiscal_origins"]} == {str(n) for n in range(9)}
    assert {p["key"] for p in product["fiscal_profiles"]} == {"standard", "tax_substitution"}


def test_product_detail_get_unknown_sku(client, operator, catalog):
    client.force_login(operator)
    assert client.get(DETAIL_URL.format(sku="NADA")).status_code == 404


def test_product_detail_patch_updates_fields(client, operator, catalog):
    client.force_login(operator)
    resp = _patch(client, 'PAO', {
            "name": "Pão francês",
            "short_description": "Crocante por fora",
            "base_price_q": 700,
            "unit_weight_g": 150,
            "shelf_life_days": 1,
            "ingredients_text": "Farinha de trigo, água, sal.",
            "keywords": ["padaria", "pão"],
        })
    assert resp.status_code == 200
    product = resp.json()["product"]
    assert product["name"] == "Pão francês"
    assert product["base_price_q"] == 700
    assert product["unit_weight_g"] == 150
    assert sorted(product["keywords"]) == ["padaria", "pão"]

    catalog["pao"].refresh_from_db()
    assert catalog["pao"].name == "Pão francês"
    assert catalog["pao"].ingredients_text == "Farinha de trigo, água, sal."


def test_product_detail_patch_is_partial(client, operator, catalog):
    """Enviar só `name` não zera os demais campos (merge parcial)."""
    pao = catalog["pao"]
    pao.short_description = "Descrição atual"
    pao.storage_tip = "Guarde em saco de pano"
    pao.save()

    client.force_login(operator)
    resp = _patch(client, 'PAO', {"name": "Só o nome"})
    assert resp.status_code == 200
    product = resp.json()["product"]
    assert product["name"] == "Só o nome"
    assert product["short_description"] == "Descrição atual"
    assert product["storage_tip"] == "Guarde em saco de pano"
    assert product["base_price_q"] == 500
    assert product["keywords"] == ["padaria"]  # taggit intocado


def test_product_detail_patch_rejects_negative_price(client, operator, catalog):
    client.force_login(operator)
    resp = _patch(client, 'PAO', {"base_price_q": -1})
    assert resp.status_code == 400
    catalog["pao"].refresh_from_db()
    assert catalog["pao"].base_price_q == 500


def test_product_detail_patch_rejects_invalid_policy(client, operator, catalog):
    client.force_login(operator)
    resp = _patch(client, 'PAO', {"availability_policy": "inventada"})
    assert resp.status_code == 400


def test_product_detail_patch_toggles_publication(client, operator, catalog):
    client.force_login(operator)
    resp = _patch(client, 'PAO', {"is_published": False, "is_sellable": False})
    assert resp.status_code == 200
    catalog["pao"].refresh_from_db()
    assert catalog["pao"].is_published is False
    assert catalog["pao"].is_sellable is False


# ── rotulagem, nutricional, social e fiscal pelo mesmo PATCH ─────────────────
# São quatro blocos que moram em JSONField com dono de schema próprio. O painel de
# produto os edita nas abas; aqui garantimos que o merge é parcial de verdade e que
# a validação de cada dono continua valendo por este caminho.


def _patch(client, sku, payload):
    from uuid import uuid4

    url = DETAIL_URL.format(sku=sku)
    action = client.get(url).json()["action"]
    return client.patch(url, {**action["payload_schema"], "patch": payload},
        content_type="application/json", HTTP_IDEMPOTENCY_KEY=str(uuid4()))


def test_product_detail_patches_the_made_to_order_promise(client, operator, catalog):
    """"Preparado na hora" é promessa DECLARADA, e o Gestor precisa poder declará-la.

    Ela vive em ``Product.metadata`` (Core é sagrado: sem campo novo no
    Offerman) e é o ÚNICO sinal que acende o selo na sacola — antes ele era
    deduzido de ``availability_policy``, que é conferência de estoque. Sem esta
    porta, a promessa só existiria via Admin/seed.
    """
    client.force_login(operator)

    resp = _patch(client, "PAO", {"made_to_order": True})

    assert resp.status_code == 200
    assert resp.json()["product"]["made_to_order"] is True
    catalog["pao"].refresh_from_db()
    assert catalog["pao"].metadata["made_to_order"] is True

    # E a política de estoque não é tocada de raspão: os eixos são independentes.
    assert resp.json()["product"]["availability_policy"] == catalog["pao"].availability_policy


def test_product_detail_patch_labelling(client, operator, catalog):
    client.force_login(operator)
    resp = _patch(client, "PAO", {
        "allergens": ["glúten", "  "],
        "dietary_info": ["100% vegetal"],
        "serves": "2 a 4 pessoas",
        "approx_dimensions": "aprox. 24 x 12 cm",
        "allows_next_day_sale": True,
    })
    assert resp.status_code == 200
    product = resp.json()["product"]
    assert product["allergens"] == ["glúten"]  # entrada vazia descartada
    assert product["dietary_info"] == ["100% vegetal"]
    assert product["serves"] == "2 a 4 pessoas"
    assert product["allows_next_day_sale"] is True

    catalog["pao"].refresh_from_db()
    assert attributes.get(catalog["pao"], "alergenos") == ["glúten"]


def test_product_detail_patch_labelling_freezes_recipe_derivation(client, operator, catalog):
    """Editar a rotulagem à mão desliga a derivação a partir da receita.

    Sem isso o próximo save da Recipe sobrescreveria em silêncio o que o operador
    acabou de digitar (ver ``dietary_from_recipe``).
    """
    client.force_login(operator)
    assert _patch(client, "PAO", {"allergens": ["leite"]}).status_code == 200

    catalog["pao"].refresh_from_db()
    assert attributes.source(catalog["pao"], "alergenos") == "manual"


def test_product_detail_patch_nutrition(client, operator, catalog):
    client.force_login(operator)
    resp = _patch(client, "PAO", {
        "nutrition_facts": {
            "serving_size_g": 50, "energy_kcal": 130, "carbohydrates_g": 26,
            "total_fat_g": 1, "trans_fat_g": 0,
        },
    })
    assert resp.status_code == 200
    facts = resp.json()["product"]["nutrition_facts"]
    assert facts["serving_size_g"] == 50
    assert facts["energy_kcal"] == 130

    catalog["pao"].refresh_from_db()
    # sentinel: passou a ser manual, então a receita não recalcula por cima
    assert catalog["pao"].nutrition_facts["auto_filled"] is False


def test_product_detail_patch_nutrition_enforces_anvisa(client, operator, catalog):
    """Gordura trans acima da total é barrada pelo ``Product.clean()``."""
    client.force_login(operator)
    resp = _patch(client, "PAO", {
        "nutrition_facts": {"serving_size_g": 50, "total_fat_g": 1, "trans_fat_g": 5},
    })
    assert resp.status_code == 400


def test_product_detail_patch_social_is_partial(client, operator, catalog):
    """Mandar só a legenda não apaga a marca gravada antes."""
    client.force_login(operator)
    assert _patch(client, "PAO", {"social": {"brand": "Nelson"}}).status_code == 200
    resp = _patch(client, "PAO", {"social": {"social_caption": "Fresquinho todo dia"}})
    assert resp.status_code == 200
    social = resp.json()["product"]["social"]
    assert social["brand"] == "Nelson"
    assert social["social_caption"] == "Fresquinho todo dia"


def test_product_detail_patch_social_rejects_bad_gtin(client, operator, catalog):
    client.force_login(operator)
    resp = _patch(client, "PAO", {"social": {"gtin": "123"}})
    assert resp.status_code == 400


def test_product_detail_patch_fiscal(client, operator, catalog):
    client.force_login(operator)
    resp = _patch(client, "PAO", {"fiscal": {"profile": "standard", "ncm": "19059090"}})
    assert resp.status_code == 200
    assert resp.json()["product"]["fiscal"]["ncm"] == "19059090"

    catalog["pao"].refresh_from_db()
    assert catalog["pao"].metadata["fiscal"]["ncm"] == "19059090"


def test_product_detail_patch_fiscal_rejects_short_ncm(client, operator, catalog):
    client.force_login(operator)
    assert _patch(client, "PAO", {"fiscal": {"ncm": "123"}}).status_code == 400


def test_product_detail_patch_fiscal_rejects_malformed_cest(client, operator, catalog):
    client.force_login(operator)
    resp = _patch(client, "PAO", {
        "fiscal": {"profile": "standard", "ncm": "19059090", "cest": "17.062"},
    })
    assert resp.status_code == 400


def test_product_detail_patch_fiscal_requires_cest_with_tax_substitution(client, operator, catalog):
    client.force_login(operator)
    resp = _patch(client, "PAO", {"fiscal": {"profile": "tax_substitution", "ncm": "19059090"}})
    assert resp.status_code == 400


def test_product_detail_patch_fiscal_keeps_the_cest_without_st(client, operator, catalog):
    """O CEST é atributo do produto: sem ST ele também vai (Conv. ICMS 142/2018)."""
    client.force_login(operator)
    resp = _patch(client, "PAO", {
        "fiscal": {"profile": "standard", "ncm": "04069020", "cest": "1702400"},
    })
    assert resp.status_code == 200
    catalog["pao"].refresh_from_db()
    assert catalog["pao"].metadata["fiscal"]["cest"] == "1702400"
    # Queijo (0406) com CEST de queijo: nenhum aviso.
    assert resp.json()["product"]["fiscal_warnings"] == []


def test_product_detail_patch_fiscal_origin(client, operator, catalog):
    """A origem é do produto: importado comprado no Brasil sai com 2."""
    client.force_login(operator)
    resp = _patch(client, "PAO", {"fiscal": {"profile": "standard", "ncm": "04051000", "origin": "2"}})
    assert resp.status_code == 200
    assert resp.json()["product"]["fiscal"]["origin"] == "2"
    catalog["pao"].refresh_from_db()
    assert catalog["pao"].metadata["fiscal"]["origin"] == "2"
    assert _patch(client, "PAO", {"fiscal": {"origin": "9"}}).status_code == 400


def test_product_detail_warns_when_cest_does_not_match_the_ncm(client, operator, catalog):
    """CEST incompatível com o NCM é aviso, não bloqueio: salva e avisa."""
    client.force_login(operator)
    resp = _patch(client, "PAO", {
        "fiscal": {"profile": "standard", "ncm": "21039099", "cest": "1709200"},
    })
    assert resp.status_code == 200
    assert any("2005" in w for w in resp.json()["product"]["fiscal_warnings"])


def test_product_detail_patches_the_declared_ready_time(client, operator, catalog):
    """A hora em que o produto fica pronto é declaração da CASA, e o Gestor declara.

    Antes desta chave a hora saía só da mediana das WorkOrders, e produto sem
    fornada recente não restringia horário nenhum: o dado que faltava LIBERAVA a
    promessa. Sem esta porta, corrigir isso exigiria Admin ou reseed.
    """
    client.force_login(operator)

    resp = _patch(client, "PAO", {"ready_from": "12:00"})

    assert resp.status_code == 200
    assert resp.json()["product"]["ready_from"] == "12:00"
    catalog["pao"].refresh_from_db()
    assert catalog["pao"].metadata["ready_from"] == "12:00"


def test_product_detail_normalizes_the_declared_ready_time(client, operator, catalog):
    """"9:5" é a mesma hora que "09:05" — quem guarda normaliza."""
    client.force_login(operator)

    resp = _patch(client, "PAO", {"ready_from": "9:5"})

    assert resp.status_code == 200
    assert resp.json()["product"]["ready_from"] == "09:05"


def test_product_detail_refuses_an_unreadable_ready_time(client, operator, catalog):
    """Hora ilegível é recusada na porta, nunca guardada.

    Guardá-la seria pior que recusá-la: o cadastro diria que a casa respondeu, e
    o sistema agiria como se ninguém tivesse respondido — que é exatamente o
    estado sem declaração, o que libera qualquer horário.
    """
    client.force_login(operator)

    resp = _patch(client, "PAO", {"ready_from": "meio-dia"})

    assert resp.status_code == 400
    catalog["pao"].refresh_from_db()
    assert "ready_from" not in (catalog["pao"].metadata or {})


def test_product_detail_clears_the_declared_ready_time(client, operator, catalog):
    """Vazio APAGA a declaração — a casa pode voltar a deixar o histórico mandar."""
    catalog["pao"].metadata = {**(catalog["pao"].metadata or {}), "ready_from": "12:00"}
    catalog["pao"].save(update_fields=["metadata"])
    client.force_login(operator)

    resp = _patch(client, "PAO", {"ready_from": ""})

    assert resp.status_code == 200
    assert resp.json()["product"]["ready_from"] == ""
    catalog["pao"].refresh_from_db()
    assert "ready_from" not in (catalog["pao"].metadata or {})


@pytest.mark.parametrize("invalid", ["not-a-list", [123], None])
def test_invalid_last_keywords_field_never_saves_product(client, operator, catalog, invalid):
    client.force_login(operator)
    product = Product.objects.get(sku="PAO")
    before = (product.name, product.metadata, list(product.keywords.names()))
    response = _patch(client, 'PAO', {"name": "Changed", "keywords": invalid})
    assert response.status_code == 400
    product.refresh_from_db()
    assert (product.name, product.metadata, list(product.keywords.names())) == before


def test_manual_matrix_reads_saved_order_not_alphabetic(client, operator, catalog):
    from shopman.backstage.projections.catalog import build_catalog_matrix
    from shopman.backstage.services.catalog import reorder_collection_items
    coll = Collection.objects.get(ref="doces")
    CollectionItem.objects.create(collection=coll, product=Product.objects.get(sku="PAO"))
    reorder_collection_items("doces", ["PAO", "BOLO"])
    assert [row.sku for row in build_catalog_matrix("doces").rows] == ["PAO", "BOLO"]


def test_bulk_fiscal_refusal_matches_cell_and_leaves_all_items_unchanged(client, operator, catalog, settings):
    settings.SHOPMAN_FISCAL_REQUIRE_CLASSIFICATION_ON_PUBLISH = True
    ListingItem.objects.filter(listing__ref="web").update(is_published=False)
    client.force_login(operator)
    for path, body in [
        (CELL_URL, {"sku": "PAO", "surface_ref": "web", "is_published": True}),
        (BULK_URL, {"skus": ["PAO", "BOLO"], "surface_ref": "web", "is_published": True}),
    ]:
        response = _post_cell(client, operator, body) if path == CELL_URL else _post_price_intention(client, path, data=body, content_type="application/json")
        assert response.status_code == 400
        assert "fiscal" in response.json()["detail"].lower()
        assert not ListingItem.objects.filter(listing__ref="web", is_published=True).exists()


@pytest.mark.parametrize("path,body", [
    (CELL_URL, {"sku": "PAO", "surface_ref": "web"}),
    (BULK_URL, {"skus": ["PAO"], "surface_ref": "web"}),
])
def test_invalid_boolean_does_not_toggle_catalog(client, operator, catalog, path, body):
    client.force_login(operator)
    response = _post_cell(client, operator, {**body, "is_sellable": "not-a-boolean"}) if path == CELL_URL else _post_price_intention(client, path, data={**body, "is_sellable": "not-a-boolean"}, content_type="application/json")
    assert response.status_code == 400
    assert ListingItem.objects.get(listing__ref="web", product__sku="PAO").is_sellable


def test_all_channel_publication_rolls_back_when_later_channel_refuses(catalog, monkeypatch):
    from django.core.exceptions import ValidationError

    from shopman.backstage.services import catalog as service
    from shopman.shop.services import fiscal_catalog

    ListingItem.objects.update(is_published=False)
    original = fiscal_catalog.validate_listing_item_publication

    def reject_second(item):
        if item.listing.ref == "ifood":
            raise ValidationError("Classificação fiscal incompleta no segundo destino")
        return original(item)

    monkeypatch.setattr(fiscal_catalog, "validate_listing_item_publication", reject_second)
    from shopman.backstage.services.exceptions import CatalogError

    with pytest.raises(CatalogError, match="segundo destino"):
        service.bulk_set(["PAO"], "*", is_published=True, actor="lab")
    assert not ListingItem.objects.filter(is_published=True).exists()


def test_publication_enqueue_failure_rolls_back_every_channel(catalog, monkeypatch):
    from shopman.backstage.services import catalog as service

    ListingItem.objects.update(is_published=False)
    monkeypatch.setattr("shopman.offerman.conf.get_projection_backend", lambda _ref: object())
    calls = []

    def enqueue(sku, ref, **kwargs):
        calls.append((sku, ref))
        if len(calls) == 2:
            raise RuntimeError("second enqueue failed")

    monkeypatch.setattr("shopman.shop.handlers.catalog_projection.enqueue_project", enqueue)
    with pytest.raises(RuntimeError, match="second enqueue"):
        service.bulk_set(["PAO"], "*", is_published=True, actor="lab")
    assert not ListingItem.objects.filter(is_published=True).exists()


def test_publication_queues_sync_without_calling_provider_under_lock(catalog, monkeypatch):
    from shopman.backstage.services import catalog as service

    ListingItem.objects.update(is_published=False)
    monkeypatch.setattr("shopman.offerman.conf.get_projection_backend", lambda _ref: object())
    calls = []
    monkeypatch.setattr("shopman.shop.handlers.catalog_projection.enqueue_project", lambda sku, ref, **kw: calls.append((sku, ref)))
    monkeypatch.setattr(service, "_reconcile_if_projected", lambda *_: pytest.fail("provider I/O in local write"))
    assert service.bulk_set(["PAO"], "*", is_published=True, actor="lab") == 2
    assert sorted(calls) == [("PAO", "ifood"), ("PAO", "web")]


def test_product_intention_preserves_independent_fields_and_refuses_same_field(client, operator, catalog):
    from uuid import uuid4

    client.force_login(operator)
    url = DETAIL_URL.format(sku="PAO")
    observed = client.get(url).json()["action"]["payload_schema"]
    assert _patch(client, "PAO", {"name": "Nome de outra pessoa"}).status_code == 200
    independent = client.patch(url, {**observed, "patch": {"storage_tip": "Local fresco"}},
        content_type="application/json", HTTP_IDEMPOTENCY_KEY=str(uuid4()))
    assert independent.status_code == 200
    assert independent.json()["product"]["name"] == "Nome de outra pessoa"
    key = str(uuid4())
    conflict = client.patch(url, {**observed, "patch": {"name": "Meu rascunho"}},
        content_type="application/json", HTTP_IDEMPOTENCY_KEY=key)
    assert conflict.status_code == 409
    assert conflict.json()["conflicting_fields"] == ["name"]
    assert conflict.json()["product"]["name"] == "Nome de outra pessoa"
    assert client.get(url, {"idempotency_key": key}).json()["outcome"] == "not_applied"
    reviewed = conflict.json()["action"]["payload_schema"]
    saved = client.patch(url, {**reviewed, "patch": {"name": "Meu rascunho"}},
        content_type="application/json", HTTP_IDEMPOTENCY_KEY=str(uuid4()))
    assert saved.status_code == 200
    assert saved.json()["product"]["storage_tip"] == "Local fresco"


def test_product_intention_replay_does_not_overwrite_later_edit(client, operator, catalog):
    from uuid import uuid4

    client.force_login(operator)
    url = DETAIL_URL.format(sku="PAO")
    body = {**client.get(url).json()["action"]["payload_schema"], "patch": {"name": "Primeira edição"}}
    key = str(uuid4())
    first = client.patch(url, body, content_type="application/json", HTTP_IDEMPOTENCY_KEY=key)
    assert first.status_code == 200
    assert _patch(client, "PAO", {"name": "Segunda edição"}).status_code == 200
    receipt = client.get(url, {"idempotency_key": key})
    assert receipt.json()["outcome"] == "applied"
    replay = client.patch(url, body, content_type="application/json", HTTP_IDEMPOTENCY_KEY=key)
    assert replay.status_code == 200
    assert replay.json()["replayed"] is True
    assert replay.json()["product"]["name"] == "Segunda edição"
    different = client.patch(url, {**body, "patch": {"name": "Outra intenção"}},
        content_type="application/json", HTTP_IDEMPOTENCY_KEY=key)
    assert different.status_code == 409
    assert different.json()["code"] == "intention_conflict"


def test_product_intention_requires_current_actor_and_revision(client, operator, catalog):
    from uuid import uuid4

    client.force_login(operator)
    url = DETAIL_URL.format(sku="PAO")
    assert client.patch(url, {"name": "Cliente antigo"}, content_type="application/json").status_code == 400
    body = {**client.get(url).json()["action"]["payload_schema"], "patch": {"name": "Pessoa errada"}, "expected_actor_id": -1}
    assert client.patch(url, body, content_type="application/json", HTTP_IDEMPOTENCY_KEY=str(uuid4())).status_code == 409
    catalog["pao"].refresh_from_db()
    assert catalog["pao"].name == "Pão"


def _reorder(client, url, payload):
    from uuid import uuid4

    operation = "reorder-items" if payload.get("ref") else "reorder-collections"
    actions = client.get(MATRIX_URL, {"collection": payload.get("ref", "")}).json()["actions"]
    action = next(action for action in actions if action["ref"] == operation)
    return client.post(url, {**action["payload_schema"], **payload},
        content_type="application/json", HTTP_IDEMPOTENCY_KEY=str(uuid4()))


def test_cell_action_cannot_pause_a_product_outside_display_membership(client, operator, catalog_with_display):
    client.force_login(operator)
    response = _post_cell(client, operator, {"sku": "PAO", "surface_ref": "tv-salao", "is_sellable": False})
    assert response.status_code == 409
    assert "PAO" not in _paused_skus("tv-salao")


def _post_product(client, operator, payload):
    from uuid import uuid4

    client.force_login(operator)
    matrix = client.get(MATRIX_URL).json()["matrix"]
    row = next((row for row in matrix["rows"] if row["sku"] == payload["sku"]), {})
    action = row.get("product_action") or {"payload_schema": {"base_revision": "unavailable", "base_revisions": {}, "expected_actor_id": operator.pk}}
    patch = {key: value for key, value in payload.items() if key != "sku"}
    return client.post(PRODUCT_URL, {**action["payload_schema"], "sku": payload["sku"], "patch": patch},
        content_type="application/json", HTTP_IDEMPOTENCY_KEY=str(uuid4()))


def test_global_product_receipt_shares_detail_writer_without_losing_other_fields(client, operator, catalog):
    from uuid import uuid4

    client.force_login(operator)
    matrix = client.get(MATRIX_URL).json()["matrix"]
    row = next(row for row in matrix["rows"] if row["sku"] == "PAO")
    observed = row["product_action"]["payload_schema"]
    assert _patch(client, "PAO", {"storage_tip": "Conservar em local fresco"}).status_code == 200
    key = str(uuid4())
    body = {**observed, "sku": "PAO", "patch": {"is_sellable": False}}
    saved = client.post(PRODUCT_URL, body, content_type="application/json", HTTP_IDEMPOTENCY_KEY=key)
    assert saved.status_code == 200
    assert saved.json()["product"]["storage_tip"] == "Conservar em local fresco"
    assert client.get(PRODUCT_URL, {"ref": "PAO", "idempotency_key": key}).json()["outcome"] == "applied"
    assert _patch(client, "PAO", {"is_sellable": True}).status_code == 200
    replay = client.post(PRODUCT_URL, body, content_type="application/json", HTTP_IDEMPOTENCY_KEY=key)
    assert replay.status_code == 200
    assert replay.json()["replayed"] is True
    assert replay.json()["product"]["is_sellable"] is True
    # Identical key is the identical product intention even through the detail URL.
    detail_replay = client.patch(DETAIL_URL.format(sku="PAO"), body, content_type="application/json", HTTP_IDEMPOTENCY_KEY=key)
    assert detail_replay.status_code == 200
    assert detail_replay.json()["replayed"] is True
    catalog["pao"].refresh_from_db()
    assert catalog["pao"].is_sellable is True
    assert catalog["pao"].storage_tip == "Conservar em local fresco"


def test_global_product_route_refuses_unapproved_fields_and_legacy_payload(client, operator, catalog):
    from uuid import uuid4

    client.force_login(operator)
    row = next(row for row in client.get(MATRIX_URL).json()["matrix"]["rows"] if row["sku"] == "PAO")
    body = {**row["product_action"]["payload_schema"], "sku": "PAO", "patch": {"name": "Wrong scope"}}
    assert client.post(PRODUCT_URL, body, content_type="application/json", HTTP_IDEMPOTENCY_KEY=str(uuid4())).status_code == 400
    assert client.post(PRODUCT_URL, {"sku": "PAO", "is_sellable": False}, content_type="application/json").status_code == 400
    catalog["pao"].refresh_from_db()
    assert catalog["pao"].name == "Pão"
    assert catalog["pao"].is_sellable


def test_global_pause_does_not_require_repairing_untouched_legacy_nutrition(client, operator, catalog):
    # The previous global switch used save's canonical gates, not a new label review.
    Product.objects.filter(sku="PAO").update(nutrition_facts={"serving_size_g": 0, "proteins_g": 4})
    response = _post_product(client, operator, {"sku": "PAO", "is_sellable": False})
    assert response.status_code == 200
    catalog["pao"].refresh_from_db()
    assert catalog["pao"].nutrition_facts == {"serving_size_g": 0, "proteins_g": 4}
    assert not catalog["pao"].is_sellable


def test_global_publication_preserves_canonical_fiscal_gate(client, operator, catalog, settings):
    Product.objects.filter(sku="PAO").update(is_published=False)
    settings.SHOPMAN_FISCAL_REQUIRE_CLASSIFICATION_ON_PUBLISH = True
    response = _post_product(client, operator, {"sku": "PAO", "is_published": True})
    assert response.status_code == 400
    assert "fiscal" in response.json()["detail"].lower()
    catalog["pao"].refresh_from_db()
    assert not catalog["pao"].is_published
