import { readdirSync, readFileSync } from "node:fs";

import { describe, expect, it } from "vitest";

import {
  availableAnywhere,
  bulkPriceError,
  cellPrice,
  cellValidity,
  rowValidities,
  cellState,
  cellSyncView,
  cellView,
  filterRows,
  importTotalLabels,
  parseBulkPrice,
  pimSummary,
  rowStatus,
  surfaceIcon,
  syncBadge,
  syncErrorCount,
} from "../app/presentation/catalog";
import type {
  CatalogRowProjection,
  ProductSocial,
  SurfaceCellProjection,
  SurfaceProjection,
} from "../app/types/catalog";

const surface = (over: Partial<SurfaceProjection> = {}): SurfaceProjection => ({
  ref: "ifood",
  name: "iFood",
  short_name: "iFood",
  is_projection_target: true,
  sync_status: "ok",
  kind: "channel",
  transactional: true,
  icon: "",
  output_path: "",
  ...over,
});

const cell = (
  over: Partial<SurfaceCellProjection> = {},
): SurfaceCellProjection => ({
  surface_ref: "web",
  in_listing: true,
  is_published: true,
  is_sellable: true,
  available: true,
  price_q: 600,
  price_display: "R$ 6,00",
  sync_status: "",
  sync_error: "",
  synced_at: "",
  ...over,
});

const social = (over: Partial<ProductSocial> = {}): ProductSocial => ({
  brand: "",
  gtin: "",
  mpn: "",
  condition: "new",
  google_product_category: "",
  tiktok_category_id: "",
  hashtags: [],
  social_caption: "",
  has_data: false,
  ...over,
});

const row = (
  over: Partial<CatalogRowProjection> = {},
): CatalogRowProjection => ({
  sku: "PAO",
  name: "Pão",
  image_url: "",
  primary_collection: "",
  primary_collection_name: "",
  is_active: true,
  is_published: true,
  is_sellable: true,
  base_price_q: 500,
  base_price_display: "R$ 5,00",
  edit_url: "",
  stock_tracked: true,
  stock_qty: 10,
  sold_out: false,
  low_stock: false,
  replenish_qty: 0,
  keywords: ["padaria"],
  cells: [],
  social: social(),
  pim_complete: false,
  hidden_by_inactive_collection: false,
  ...over,
});

describe("cellState", () => {
  it("available when product + listing both published/sellable", () => {
    expect(cellState(row(), cell())).toBe("available");
  });

  it("absent when not in the listing", () => {
    expect(cellState(row(), cell({ in_listing: false }))).toBe("absent");
  });

  it("paused when listing not sellable", () => {
    expect(cellState(row(), cell({ is_sellable: false }))).toBe("paused");
  });

  it("paused when the PRODUCT is not sellable (gates every surface)", () => {
    expect(cellState(row({ is_sellable: false }), cell())).toBe("paused");
  });

  it("unpublished when listing not published", () => {
    expect(cellState(row(), cell({ is_published: false }))).toBe("unpublished");
  });

  it("product unpublish gates every cell", () => {
    expect(cellState(row({ is_published: false }), cell())).toBe("unpublished");
  });

  it("archived product gates every listed cell", () => {
    expect(cellState(row({ is_active: false }), cell())).toBe("archived");
  });
});

describe("cellView", () => {
  it("maps state to label + tone", () => {
    const v = cellView(row(), cell());
    expect(v.state).toBe("available");
    expect(v.label).toBe("Disponível");
    expect(v.toneClass).toContain("success");
  });
});

describe("rowStatus", () => {
  it("identifica o produto arquivado antes dos estados efêmeros", () => {
    expect(
      rowStatus(
        row({ is_active: false, is_published: true, is_sellable: true }),
      ),
    ).toEqual({ off: true, label: "Arquivado", tone: "muted", hint: "" });
  });
});

describe("filterRows", () => {
  const rows = [
    row({ sku: "PAO", name: "Pão", keywords: ["padaria"] }),
    row({ sku: "BOLO", name: "Bolo de Cenoura", keywords: ["doce"] }),
  ];
  it("returns all when query empty", () => {
    expect(filterRows(rows, "  ").length).toBe(2);
  });
  it("matches name", () => {
    expect(filterRows(rows, "cenoura").map((r) => r.sku)).toEqual(["BOLO"]);
  });
  it("matches sku case-insensitively", () => {
    expect(filterRows(rows, "pao").map((r) => r.sku)).toEqual(["PAO"]);
  });
  it("matches keyword", () => {
    expect(filterRows(rows, "doce").map((r) => r.sku)).toEqual(["BOLO"]);
  });
});

describe("surface metadata", () => {
  it("no sync badge for non-projection surfaces", () => {
    expect(syncBadge("na")).toBeNull();
    // rótulo curto (cabe na coluna estreita); a frase inteira vai no title.
    expect(syncBadge("ok")?.label).toBe("Em dia");
    expect(syncBadge("ok")?.title).toBe("Sincronizado");
  });
});

describe("cellPrice (preço só no delta)", () => {
  it("same when cell price equals the product base", () => {
    const view = cellPrice(row({ base_price_q: 500 }), cell({ price_q: 500 }));
    expect(view.delta).toBe("same");
    expect(view.differs).toBe(false);
  });
  it("up when the channel price is above base", () => {
    const view = cellPrice(row({ base_price_q: 500 }), cell({ price_q: 600 }));
    expect(view.delta).toBe("up");
    expect(view.differs).toBe(true);
  });
  it("down when the channel price is below base", () => {
    const view = cellPrice(row({ base_price_q: 500 }), cell({ price_q: 450 }));
    expect(view.delta).toBe("down");
    expect(view.differs).toBe(true);
  });
  it("falls back to base when the cell has no price (no false delta)", () => {
    const view = cellPrice(row({ base_price_q: 500 }), cell({ price_q: null }));
    expect(view.delta).toBe("same");
    expect(view.differs).toBe(false);
  });
});

describe("rowStatus (esmaecer quando 'fora')", () => {
  const cells = (over: Partial<SurfaceCellProjection>[] = []) =>
    over.map((o) => cell(o));

  it("ativo quando disponível em ao menos um canal", () => {
    const r = row({
      cells: cells([{ available: true }, { available: false }]),
    });
    expect(availableAnywhere(r)).toBe(true);
    expect(rowStatus(r).off).toBe(false);
    expect(rowStatus(r).label).toBe("");
  });

  it("Oculto quando o produto está oculto no catálogo (nível-produto)", () => {
    const r = row({
      is_published: false,
      cells: cells([{ available: false }]),
    });
    expect(rowStatus(r)).toEqual({
      off: true,
      label: "Oculto",
      tone: "muted",
      hint: "",
    });
  });

  it("Pausado quando o produto está pausado (globalzinho)", () => {
    const r = row({ is_sellable: false, cells: cells([{ available: false }]) });
    expect(rowStatus(r)).toEqual({
      off: true,
      label: "Pausado",
      tone: "amber",
      hint: "",
    });
  });

  it("Indisponível quando cada canal foi pausado individualmente (sem pausa global)", () => {
    const r = row({
      is_published: true,
      is_sellable: true,
      cells: cells([
        { in_listing: true, available: false },
        { in_listing: true, available: false },
      ]),
    });
    expect(availableAnywhere(r)).toBe(false);
    expect(rowStatus(r)).toEqual({
      off: true,
      label: "Indisponível",
      tone: "amber",
      hint: "",
    });
  });

  it("não marca 'Indisponível' um produto sem nenhuma listing", () => {
    const r = row({ cells: cells([{ in_listing: false, available: false }]) });
    expect(rowStatus(r).off).toBe(false);
  });

  it("Esgotado (estoque) — ortogonal à pausa, tom danger p/ diferenciar", () => {
    const r = row({
      is_published: true,
      is_sellable: true,
      sold_out: true,
      cells: cells([{ in_listing: true, available: true }]), // switch ligado, mas sem estoque
    });
    expect(rowStatus(r)).toEqual({
      off: true,
      label: "Esgotado",
      tone: "danger",
      hint: "",
    });
  });

  it("Pausado tem precedência sobre Esgotado", () => {
    const r = row({
      is_sellable: false,
      sold_out: true,
      cells: cells([{ available: false }]),
    });
    expect(rowStatus(r).label).toBe("Pausado");
  });

  it("'Fora do cardápio' quando a categoria do produto está desativada", () => {
    // Tudo ligado — publicado, vendável, com estoque, disponível no canal — e ainda
    // assim invisível na loja. Sem este selo a linha parecia perfeitamente ativa.
    const r = row({
      hidden_by_inactive_collection: true,
      cells: cells([{ in_listing: true, available: true }]),
    });
    const status = rowStatus(r);
    expect(status.off).toBe(true);
    expect(status.label).toBe("Fora do cardápio");
    expect(status.hint).toContain("categoria");
    // "Oculto" já quer dizer "não publicado" — o efeito colateral não pode roubar o rótulo.
    expect(status.label).not.toBe("Oculto");
  });

  it("'Fora do cardápio' vem antes de Esgotado (o lote repõe; a categoria não)", () => {
    const r = row({
      hidden_by_inactive_collection: true,
      sold_out: true,
      cells: cells([{ in_listing: true, available: true }]),
    });
    expect(rowStatus(r).label).toBe("Fora do cardápio");
  });

  it("produto de categoria ATIVA não ganha o selo", () => {
    const r = row({ cells: cells([{ in_listing: true, available: true }]) });
    expect(rowStatus(r).label).toBe("");
  });
});

describe("surfaceIcon", () => {
  it("maps known channels to distinct icons", () => {
    expect(surfaceIcon("pdv")).toContain("store");
    expect(surfaceIcon("ifood")).toContain("bike");
    expect(surfaceIcon("web")).toContain("globe");
  });
  it("falls back for unknown refs", () => {
    expect(surfaceIcon("tiktok")).toBe("lucide:radio-tower");
  });
});

// ── Arc H: sync por célula + filtro por estado + PIM ───────────────────────────

describe("cellSyncView (selo de sync por célula)", () => {
  const ifood = surface({ ref: "ifood", is_projection_target: true });
  const web = surface({ ref: "web", is_projection_target: false });

  it("esconde o selo em superfície que não projeta", () => {
    const v = cellSyncView(web, cell({ surface_ref: "web", sync_status: "" }));
    expect(v.show).toBe(false);
    expect(v.actionable).toBe(false);
  });

  it("synced = verde, não acionável", () => {
    const v = cellSyncView(
      ifood,
      cell({ surface_ref: "ifood", sync_status: "synced" }),
    );
    expect(v.show).toBe(true);
    expect(v.actionable).toBe(false);
    expect(v.color).toBe("success");
    expect(v.icon).toContain("circle-check");
  });

  it("error e pending são acionáveis (oferecem reenvio)", () => {
    expect(cellSyncView(ifood, cell({ sync_status: "error" })).actionable).toBe(
      true,
    );
    expect(
      cellSyncView(ifood, cell({ sync_status: "pending" })).actionable,
    ).toBe(true);
  });

  it("alvo de projeção sem registro = 'nunca', acionável quando na listing", () => {
    const inList = cellSyncView(
      ifood,
      cell({ sync_status: "", in_listing: true }),
    );
    expect(inList.show).toBe(true);
    expect(inList.actionable).toBe(true);
    expect(inList.label).toBe("Nunca sincronizado");
    // fora da listing → nada a reenviar
    expect(
      cellSyncView(ifood, cell({ sync_status: "", in_listing: false }))
        .actionable,
    ).toBe(false);
  });

  it("superfície ausente (undefined) = sem selo", () => {
    expect(cellSyncView(undefined, cell()).show).toBe(false);
  });
});

describe("syncErrorCount", () => {
  const surfaces = [
    surface({ ref: "ifood", is_projection_target: true }),
    surface({ ref: "meta", is_projection_target: true }),
    surface({ ref: "web", is_projection_target: false }),
  ];
  it("conta só erros em superfície-alvo", () => {
    const r = row({
      cells: [
        cell({ surface_ref: "ifood", sync_status: "error" }),
        cell({ surface_ref: "meta", sync_status: "error" }),
        cell({ surface_ref: "web", sync_status: "error" }), // não projeta → não conta
      ],
    });
    expect(syncErrorCount(r, surfaces)).toBe(2);
  });
  it("zero quando não há erro", () => {
    expect(
      syncErrorCount(
        row({ cells: [cell({ sync_status: "synced" })] }),
        surfaces,
      ),
    ).toBe(0);
  });
});

describe("pimSummary", () => {
  it("completo quando tem marca e categoria", () => {
    const r = row({
      pim_complete: true,
      social: social({
        brand: "Nelson",
        google_product_category: "Food",
        gtin: "7891000100103",
      }),
    });
    const s = pimSummary(r);
    expect(s.complete).toBe(true);
    expect(s.missing).toEqual([]);
    expect(s.filled).toBe(3);
  });
  it("lista o que falta p/ feed", () => {
    const s = pimSummary(
      row({ pim_complete: false, social: social({ brand: "Nelson" }) }),
    );
    expect(s.complete).toBe(false);
    expect(s.missing).toEqual(["categoria"]);
    expect(s.filled).toBe(1);
  });
  it("sem PIM → falta marca e categoria", () => {
    expect(pimSummary(row()).missing).toEqual(["marca", "categoria"]);
  });
});

describe("vigência por canal", () => {
  it("omite o selo sem limites e diz as duas datas por extenso numérico", () => {
    expect(cellValidity(cell())).toBe("");
    expect(
      cellValidity(
        cell({ valid_from: "2026-10-20", valid_until: "2026-11-02" }),
      ),
    ).toBe("Vale de 20/10/2026 até 02/11/2026");
  });
  it("aceita qualquer uma das pontas aberta", () => {
    expect(cellValidity(cell({ valid_from: "2026-10-20" }))).toBe(
      "Vale a partir de 20/10/2026",
    );
    expect(cellValidity(cell({ valid_until: "2026-10-20" }))).toBe(
      "Vale até 20/10/2026",
    );
  });
});


it("agrupa uma mesma vigência e conserva o canal das janelas diferentes", () => {
  const validity = { valid_from: "2026-10-20", valid_until: "2026-10-22" };
  const product = row({ cells: [
    cell({ surface_ref: "web", ...validity }),
    cell({ surface_ref: "ifood", ...validity }),
    cell({ surface_ref: "pdv", valid_until: "2026-10-25" }),
  ] });
  expect(rowValidities(product, [
    surface({ ref: "web", short_name: "Site" }),
    surface({ ref: "ifood", short_name: "iFood" }),
    surface({ ref: "pdv", short_name: "PDV" }),
  ])).toEqual([
    { channels: "Site, iFood", label: "Vale de 20/10/2026 até 22/10/2026" },
    { channels: "PDV", label: "Vale até 25/10/2026" },
  ]);
});

describe("importTotalLabels", () => {
  it("uma unidade fica no singular", () => {
    expect(importTotalLabels({ new: 1, update: 1, skip: 3 })).toEqual({
      new: "novo",
      update: "atualizado",
      skip: "sem mudança",
    });
  });

  it("mais de uma fica no plural", () => {
    const labels = importTotalLabels({ new: 2, update: 3 });
    expect([labels.new, labels.update]).toEqual(["novos", "atualizados"]);
  });

  it("zero fica no plural", () => {
    const labels = importTotalLabels({ new: 0, update: 0 });
    expect([labels.new, labels.update]).toEqual(["novos", "atualizados"]);
  });

  it("sem prévia fica no plural", () => {
    const labels = importTotalLabels(undefined);
    expect([labels.new, labels.update]).toEqual(["novos", "atualizados"]);
  });

  it("a importação do Catálogo usa os rótulos pela contagem", () => {
    const page = readFileSync(new URL("../app/pages/catalog.vue", import.meta.url), "utf8");
    expect(page).toContain(':total-labels="importTotalLabels(importPreview?.totals)"');
    const imports = page.match(/import \{([^}]*)\} from "~\/presentation\/catalog";/);
    expect(imports?.[1]).toMatch(/\bimportTotalLabels\b/);
    expect(page).not.toContain("novo(s)");
    expect(page).not.toContain("atualizado(s)");
  });
});

describe("a célula de canal sem o produto não usa travessão", () => {
  it("a célula vazia diz o rótulo do app", () => {
    const page = readFileSync(
      new URL("../app/pages/catalog.vue", import.meta.url),
      "utf8",
    );
    const start = page.indexOf('class="grid h-10 place-items-center');
    const empty = page.slice(start, page.indexOf("</div>", start));
    expect(empty).not.toContain("—");
    expect(empty).toContain("cellView(row, cell).label");
  });
});

describe("preço em lote", () => {
  it("ponto e vírgula valem o mesmo; somar aceita reduzir, definir não", () => {
    expect(parseBulkPrice("set", "15.00")).toBe(1500);
    expect(parseBulkPrice("set", "-1,00")).toBeNull();
    expect(parseBulkPrice("delta", "-0.50")).toBe(-50);
    expect(parseBulkPrice("delta", "+1,00")).toBe(100);
  });

  it("a porcentagem é inteira: 7.5 não vira 75 nem 8, e o campo diz o que cabe", () => {
    expect(parseBulkPrice("pct", "+10%")).toBe(10);
    expect(parseBulkPrice("pct", "-20,0")).toBe(-20);
    expect(parseBulkPrice("pct", "7.5")).toBeNull();
    expect(parseBulkPrice("pct", "7,5")).toBeNull();
    expect(bulkPriceError("pct", "7.5")).toBe(
      "Informe a porcentagem sem casas decimais, como 10 ou -20.",
    );
    expect(bulkPriceError("delta", "1.250")).toBe("Informe o valor em reais, como 12,50.");
    expect(bulkPriceError("pct", "")).toBe("");
    expect(bulkPriceError("pct", "10")).toBe("");
  });

  it("um jeito só de ler dinheiro: nenhuma tela apaga o ponto por conta própria", () => {
    const root = new URL("../app/", import.meta.url);
    const copies = readdirSync(root, { recursive: true })
      .map(String)
      .filter((file) => /\.(vue|ts)$/.test(file))
      .filter((file) => readFileSync(new URL(file, root), "utf8").includes('.replace(/\\./g, "")'));
    expect(copies).toEqual(["presentation/channelAddons.ts"]);
  });
});
