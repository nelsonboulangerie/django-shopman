// Cliente no write-side: o lookup agora é chaveado pelo REF (cliente sem
// telefone existe) e o resolve marca "criado agora" para a confirmação visual.
import { mockNuxtImport } from "@nuxt/test-utils/runtime";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { nextTick } from "vue";
import { toast } from "vue-sonner";
import { injectableMethods } from "~/presentation/payment";
import { receiptSaveOffers } from "~/presentation/receiptContact";

import { makeSale, makeTabPayload } from "./_posSaleHarness";

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }));

// `$fetch` é auto-import do Nuxt (ofetch): stub de global não o alcança — o
// mock entra pelo registro de auto-imports, como o `useFetch` nos outros testes.
const { dollarFetch } = vi.hoisted(() => ({ dollarFetch: vi.fn() }));
mockNuxtImport("$fetch", () => dollarFetch);

function lookupProjection(overrides: Record<string, unknown> = {}) {
  return {
    ref: "CUST-9",
    name: "Noa Sem Telefone",
    phone: "",
    email: "",
    tax_id: "52998224725",
    fiscal_prefs: {},
    notes: "",
    dietary_restrictions: "",
    birthday_display: "",
    is_birthday_today: false,
    is_birthday_month: false,
    birthday_promo_label: "",
    price_tier: "",
    is_staff: false,
    default_address: null,
    saved_addresses: [],
    memory: { total_orders: 0, average_order_display: "", favorite_product: "", favorite_item: {}, last_order_items: [] },
    ...overrides,
  };
}

describe("usePosSale — cliente por ref e o flag de cadastro novo", () => {
  let disposers: Array<() => void>;

  beforeEach(() => {
    dollarFetch.mockReset().mockResolvedValue({ customer: lookupProjection() });
    disposers = [];
  });

  afterEach(() => {
    disposers.forEach((dispose) => dispose());
  });

  it("selecionar um resultado SEM telefone ainda carrega a memória (lookup por ref)", async () => {
    const { sale, handles } = makeSale();
    disposers.push(handles.dispose);

    await sale.selectCustomerResult({ ref: "CUST-9", name: "Noa Sem Telefone", phone: "", document: "52998224725", email: "" });

    expect(dollarFetch).toHaveBeenCalledTimes(1);
    const url = String(dollarFetch.mock.calls[0]?.[0]);
    expect(url).toContain("/pos/customer/lookup/");
    // PDV2-07: nada de dado do cliente na URL; vai no corpo do POST.
    expect(url).not.toContain("?");
    expect(dollarFetch.mock.calls[0]?.[1]).toMatchObject({ method: "POST", body: { ref: "CUST-9" } });
    expect(sale.customerLookup.value?.ref).toBe("CUST-9");
    expect(sale.customerResolvedNew.value).toBe(false);
  });

  it("o resolve marca 'criado agora' quando o servidor diz created=true", async () => {
    const actionCall = vi.fn().mockResolvedValue({ customer: lookupProjection(), created: true });
    const { sale, handles } = makeSale({ actionCall });
    disposers.push(handles.dispose);

    sale.cart.customerTaxId = "52998224725";
    expect(await sale.resolveCustomer()).toBe(true);

    expect(sale.customerResolvedNew.value).toBe(true);
    expect(sale.cart.customerRef).toBe("CUST-9");
    expect(actionCall.mock.calls[0]?.[1]?.body).not.toHaveProperty("customer_name_correction");

    // O mesmo CPF de novo: o servidor ACHOU (created=false) → o flag cai.
    actionCall.mockResolvedValue({ customer: lookupProjection(), created: false });
    expect(await sale.resolveCustomer()).toBe(true);
    expect(actionCall.mock.calls[1]?.[1]?.body).toMatchObject({
      customer_ref: "CUST-9",
      customer_name_correction: true,
    });
    expect(sale.customerResolvedNew.value).toBe(false);
  });

  it("remover o cliente zera também o flag de cadastro novo", async () => {
    const actionCall = vi.fn().mockResolvedValue({ customer: lookupProjection(), created: true });
    const { sale, handles } = makeSale({ actionCall });
    disposers.push(handles.dispose);

    sale.cart.customerTaxId = "52998224725";
    await sale.resolveCustomer();
    expect(sale.customerResolvedNew.value).toBe(true);

    sale.clearCustomer();
    expect(sale.customerResolvedNew.value).toBe(false);
    expect(sale.cart.customerRef).toBe("");
    expect(sale.customerLookup.value).toBeNull();
  });
});

// UNIFICAR TEM VOLTA, E A VOLTA TEM PRAZO. O servidor devolve `undo_deadline`
// desde sempre; o PDV descartava. Quem unifica no balcão é o Caixa, que não
// tem `shop.manage_customers` — se o toast não contar, ninguém conta, e a
// janela de 24h fecha sozinha.
describe("usePosSale — o toast da unificação carrega o prazo do desfazer", () => {
  const disposers: Array<() => void> = [];

  beforeEach(() => {
    vi.mocked(toast.success).mockClear();
    dollarFetch.mockReset().mockResolvedValue({ customer: lookupProjection() });
  });

  afterEach(() => {
    disposers.forEach((dispose) => dispose());
    disposers.length = 0;
  });

  function armDecision(sale: ReturnType<typeof makeSale>["sale"]) {
    sale.customerDecision.value = {
      kind: "contact_conflict",
      field: "phone",
      typed: "(43) 99999-0011",
      current: { ref: "CUST-A", name: "Ana Prado", value: "" },
      other: { ref: "CUST-B", name: "Ana P.", value: "+5543999990011" },
    };
  }

  it("diz até quando dá para desfazer e a quem pedir", async () => {
    const deadline = new Date(Date.now() + 24 * 60 * 60 * 1000);
    const actionCall = vi.fn().mockResolvedValue({
      ok: true,
      customer: lookupProjection({ name: "Ana Prado" }),
      merge: {
        source_ref: "CUST-B",
        target_ref: "CUST-A",
        audit_id: "AUD-1",
        undo_deadline: deadline.toISOString(),
        migrated: { contact_points: 2, identifiers: 0, addresses: 0, orders: 3, loyalty: false },
      },
    });
    const { sale, handles } = makeSale({ actionCall });
    disposers.push(handles.dispose);

    armDecision(sale);
    await sale.mergeConflictCustomers();

    const [title, options] = vi.mocked(toast.success).mock.calls.at(-1) as [string, { description?: string }];
    expect(title).toBe("Cadastros unificados em Ana Prado.");
    expect(options.description).toContain("2 contatos e 3 pedidos passaram para este cadastro.");
    expect(options.description).toContain("Dá para desfazer até");
    expect(options.description).toContain("com o gerente, em Clientes → Unificações de cadastro");
  });

  it("sem prazo do servidor, o toast não promete um desfazer que não sabe datar", async () => {
    const actionCall = vi.fn().mockResolvedValue({
      ok: true,
      customer: lookupProjection({ name: "Ana Prado" }),
      merge: {
        source_ref: "CUST-B",
        target_ref: "CUST-A",
        audit_id: "AUD-2",
        undo_deadline: "",
        migrated: { contact_points: 1, identifiers: 0, addresses: 0, orders: 0, loyalty: false },
      },
    });
    const { sale, handles } = makeSale({ actionCall });
    disposers.push(handles.dispose);

    armDecision(sale);
    await sale.mergeConflictCustomers();

    const [, options] = vi.mocked(toast.success).mock.calls.at(-1) as [string, { description?: string }];
    expect(options.description).toBe("1 contato e 0 pedidos passaram para este cadastro.");
    expect(options.description).not.toContain("desfazer");
  });
});


describe("usePosSale — cadastro de comanda reaberta", () => {
  const disposers: Array<() => void> = [];
  afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); });
  beforeEach(() => { dollarFetch.mockReset(); vi.mocked(toast.info).mockClear(); });

  it.each([["", "save"], ["52998224725", "none"], ["11144477735", "update"]])("restaura cadastro com CPF %s e oferta %s, sem reaplicar preferências", async (taxId, kind) => {
    const customer = lookupProjection({ tax_id: taxId, fiscal_prefs: { cpf_na_nota: true, email_receipt: true }, is_birthday_today: true, house_account: { enabled: true }, saved_addresses: [{ ref: "A1" }], memory: { favorite_item: { sku: "PAO" } } });
    dollarFetch.mockResolvedValue({ customer });
    const actionCall = vi.fn().mockResolvedValue(makeTabPayload({ customer_ref: customer.ref, customer_name: customer.name, fiscal_tax_id: "", fulfillment_type: "delivery", delivery_address: "Endereço desta venda" }));
    const { sale, handles } = makeSale({ actionCall }); disposers.push(handles.dispose);
    await sale.openTab("M1", { drawerChecked: true });
    expect(sale.customerLookup.value).toEqual(customer);
    expect(injectableMethods([], { houseAccount: Boolean(sale.customerLookup.value?.house_account) })).toHaveLength(1);
    expect(sale.cart.wantsCpfOnInvoice).toBe(false);
    expect(sale.cart.invoiceTaxId).toBe("");
    expect(sale.cart.receiptChannels).toEqual([]);
    expect(sale.cart.deliveryAddress).toBe("Endereço desta venda");
    expect(toast.info).not.toHaveBeenCalled();
    const offers = receiptSaveOffers({ customerRef: sale.cart.customerRef, customer: sale.customerLookup.value, receiptEmail: "", customerEmail: "", invoiceTaxId: "52998224725", wantsCpfOnInvoice: true, customerTaxId: "" });
    expect(offers.taxId.kind).toBe(kind);
    await sale.openTab("M1", { drawerChecked: true });
    expect(dollarFetch).toHaveBeenCalledTimes(1);
  });

  it("o CPF da nota acompanha cada comanda, sem vazar para a próxima", async () => {
    dollarFetch.mockResolvedValue({ customer: lookupProjection({ fiscal_prefs: { cpf_na_nota: false } }) });
    const actionCall = vi.fn().mockResolvedValueOnce(makeTabPayload({ customer_ref: "CUST-9", fiscal_tax_id: "52998224725" })).mockResolvedValueOnce(makeTabPayload({ tab_ref: "M2", tab_session_key: "sess-2", customer_ref: "CUST-9", fiscal_tax_id: "" }));
    const { sale, handles } = makeSale({ actionCall }); disposers.push(handles.dispose);
    await sale.openTab("M1", { drawerChecked: true });
    expect(sale.cart.wantsCpfOnInvoice).toBe(true);
    expect(sale.cart.invoiceTaxId).toBe("52998224725");
    await sale.openTab("M2", { drawerChecked: true });
    expect(sale.cart.wantsCpfOnInvoice).toBe(false);
    expect(sale.cart.invoiceTaxId).toBe("");
  });

  it("resposta atrasada não recoloca um cliente removido", async () => {
    let resolveLookup!: (value: unknown) => void;
    dollarFetch.mockImplementation(() => new Promise(resolve => { resolveLookup = resolve; }));
    const { sale, handles } = makeSale(); disposers.push(handles.dispose);
    sale.cart.customerRef = "CUST-9";
    const pending = sale.lookupCustomer();
    sale.clearCustomer();
    resolveLookup({ customer: lookupProjection() });
    await pending;
    expect(sale.customerLookup.value).toBeNull();
    expect(sale.cart.customerRef).toBe("");
    expect(sale.cart.invoiceTaxId).toBe("");
  });

  it("falha de rede mantém a comanda e não oferece criar outro cliente", async () => {
    dollarFetch.mockRejectedValue(new Error("offline"));
    const { sale, handles } = makeSale({ actionCall: vi.fn().mockResolvedValue(makeTabPayload({ customer_ref: "CUST-9", customer_name: "Noa" })) }); disposers.push(handles.dispose);
    await sale.openTab("M1", { drawerChecked: true });
    expect(sale.cart.tabRef).toBe("M1");
    expect(sale.cart.customerRef).toBe("CUST-9");
    expect(sale.customerLookup.value).toBeNull();
    const offers = receiptSaveOffers({ customerRef: sale.cart.customerRef, customer: null, receiptEmail: "", customerEmail: "", invoiceTaxId: "52998224725", wantsCpfOnInvoice: true, customerTaxId: "" });
    expect(offers.taxId.kind).toBe("none");
  });
});

describe("usePosSale — a busca de cliente só aceita a resposta do termo atual", () => {
  it("resposta atrasada de um termo velho não pinta a lista", async () => {
    // Beta test de 05/11/2026: "maria" mostrou "Café Parisiense" (do termo
    // anterior) com o Enter pronto.
    const { sale, handles } = makeSale();
    let slow: (value: unknown) => void = () => {};
    dollarFetch
      .mockReset()
      .mockImplementationOnce(() => new Promise((resolve) => { slow = resolve; }))
      .mockResolvedValueOnce({ results: [{ ref: "CUST-M", name: "Maria Santos", phone: "", document: "", email: "" }] });
    const old = sale.searchCustomers("99444");
    await sale.searchCustomers("maria");
    slow({ results: [{ ref: "CUST-C", name: "Café Parisiense", phone: "", document: "", email: "" }] });
    await old;
    expect(sale.customerSearchResults.value.map((r) => r.ref)).toEqual(["CUST-M"]);
    expect(sale.customerSearchBusy.value).toBe(false);
    handles.dispose();
  });
});

describe("usePosSale — a busca vai no corpo e falha dizendo que falhou", () => {
  it("POST com o termo no corpo, nunca na URL (#2335)", async () => {
    const { sale, handles } = makeSale();
    dollarFetch.mockReset().mockResolvedValue({ results: [] });
    await sale.searchCustomers("Maria 43999");
    const [url, options] = dollarFetch.mock.calls[0]!;
    expect(String(url)).not.toContain("Maria");
    expect(String(url)).not.toContain("?");
    expect(options).toMatchObject({ method: "POST", body: { q: "Maria 43999" } });
    expect(sale.customerSearchError.value).toBe("");
    handles.dispose();
  });

  it("erro não vira lista vazia calada: diz 'não consegui buscar' e o limite diz quando tentar", async () => {
    // P1-8: a lista vazia de antes era um falso "não existe".
    const { sale, handles } = makeSale();
    dollarFetch.mockReset().mockRejectedValueOnce(new Error("offline"));
    await sale.searchCustomers("Maria");
    expect(sale.customerSearchResults.value).toEqual([]);
    expect(sale.customerSearchError.value).toBe("Não consegui buscar agora. Tente de novo.");

    dollarFetch.mockRejectedValueOnce(Object.assign(new Error("429"), { status: 429 }));
    await sale.searchCustomers("Marta");
    expect(sale.customerSearchError.value).toMatch(/^Não consegui buscar: foram muitas buscas seguidas/);

    dollarFetch.mockResolvedValueOnce({ results: [] });
    await sale.searchCustomers("Marta");
    expect(sale.customerSearchError.value).toBe("");
    handles.dispose();
  });
});

/**
 * Beta 07/11: a lista de clientes expunha telefone, CPF e e-mail inteiros a partir
 * de 2 dígitos. Agora o servidor manda os contatos mascarados e a busca por número
 * pede 4 dígitos; a tela não pode gravar a máscara na venda, nem herdar o CPF do
 * cliente anterior.
 */
describe("usePosSale — a lista de clientes é para reconhecer, não para ler", () => {
  it("número com menos de 4 dígitos nem vai ao servidor; nome curto vai", async () => {
    const { sale, handles } = makeSale();
    dollarFetch.mockReset().mockResolvedValue({ results: [] });
    await sale.searchCustomers("11");
    await sale.searchCustomers("(43)");
    expect(dollarFetch).not.toHaveBeenCalled();
    await sale.searchCustomers("1111");
    await sale.searchCustomers("Ma");
    expect(dollarFetch).toHaveBeenCalledTimes(2);
    handles.dispose();
  });

  it("escolher da lista não grava os contatos mascarados; o lookup traz os completos", async () => {
    const { sale, handles } = makeSale();
    dollarFetch.mockReset().mockResolvedValue({
      customer: lookupProjection({ ref: "CUST-M", name: "Maria Santos", phone: "+5543991111111", tax_id: "" }),
    });
    sale.cart.customerTaxId = "52998224725"; // do cliente anterior
    await sale.selectCustomerResult({
      ref: "CUST-M", name: "Maria Santos", phone: "(43) •••••-1111", document: "•••.•••.•••-44", email: "m•••@example.com",
    });
    expect(sale.cart.customerPhone).toBe("+5543991111111");
    expect(sale.cart.customerTaxId).toBe("");
    expect(sale.cart.customerEmail).toBe("");
    expect(JSON.stringify(sale.cart)).not.toContain("•");
    handles.dispose();
  });
});

// Painel fechado com o cadastro a caminho: a resposta colava o cliente (e o CPF dele) na comanda da tela.
describe("usePosSale: a resposta do cadastro é da comanda e do cliente que a pediram", () => {
  const BIA = lookupProjection({ ref: "CUST-B", name: "Bia", phone: "+5543999990002" });
  const CARLA = { ref: "CUST-C", name: "Carla", phone: "", document: "", email: "" };
  const CONFLICT = Object.assign(new Error("conflito"), { status: 409, data: {
    detail: "Este telefone já é de Ana.",
    error: { code: "customer_conflict", message: "Este telefone já é de Ana.", field: "customer_phone",
      candidates: [{ ref: "CUST-A", name: "Ana", phone: "43999990002", email: "", tax_id: "", matched_by: ["phone"], is_current: false }] },
  } });
  const disposers: Array<() => void> = [];
  afterEach(() => disposers.splice(0).forEach((dispose) => dispose()));
  /** A comanda M1 com a Bia digitada e o cadastro dela pedido, sem resposta ainda. */
  async function saving(reply?: (path: string) => unknown) {
    dollarFetch.mockReset().mockResolvedValue({ customer: lookupProjection({ ref: "CUST-C", name: "Carla", tax_id: "" }) });
    let [answer, refuse]: Array<(value: unknown) => void> = [];
    const actionCall = vi.fn((path: string) => {
      const own = reply?.(path);
      if (own) return own;
      if (path.includes("/customer/resolve/")) return new Promise((yes, no) => { answer = yes; refuse = no; });
      const ref = /tabs\/([^/]+)\/open/.exec(path)?.[1] || "M1";
      return Promise.resolve(makeTabPayload({ session_key: `sess-${ref}`, tab_session_key: `sess-${ref}`, tab_ref: ref, tab_display: ref }));
    });
    const { sale, handles } = makeSale({ actionCall: actionCall as never });
    disposers.push(handles.dispose);
    await sale.openTab("M1", { drawerChecked: true });
    Object.assign(sale.cart, { customerName: "Bia", customerPhone: "43999990002" });
    const pending = sale.resolveCustomer();
    vi.clearAllMocks();
    return { sale, pending, answer: (value: unknown) => answer!(value), refuse: (error: unknown) => refuse!(error) };
  }
  /** Com o cadastro por salvar, o primeiro toque avisa e o segundo abre a outra. */
  async function openOther(sale: Awaited<ReturnType<typeof saving>>["sale"]) {
    for (let tap = 0; tap < 2 && sale.cart.tabRef !== "M2"; tap += 1) await sale.openTab("M2", { drawerChecked: true });
    expect(sale.cart.tabRef).toBe("M2");
  }

  it("abriu outra comanda: ela segue sem cliente, e a tela diz de qual comanda era", async () => {
    const { sale, pending, answer } = await saving();
    await openOther(sale);
    answer({ customer: BIA, created: true });
    expect(await pending).toBe(false);
    expect(sale.cart).toMatchObject({ customerRef: "", customerName: "", customerPhone: "", customerTaxId: "", invoiceTaxId: "" });
    expect([sale.customerLookup.value, sale.customerResolvedNew.value]).toEqual([null, false]);
    const [title, options] = vi.mocked(toast.info).mock.calls.at(-1)! as [string, { description: string; action: { label: string } }];
    expect([title, options.description, options.action.label].join(" | ")).toMatch(/Bia.* \| .*M1.* \| .*M1/);
  });

  it("abriu outra comanda e o cadastro foi recusado: nenhuma pergunta nem erro cai nela", async () => {
    const { sale, pending, refuse } = await saving();
    await openOther(sale);
    refuse(CONFLICT);
    expect(await pending).toBe(false);
    expect(sale.customerDecision.value).toBeNull();
    expect(sale.serverError.value).toBe("");
    const [title, options] = vi.mocked(toast.warning).mock.calls.at(-1)! as [string, { description: string }];
    expect(title).toContain("não salvo");
    expect(options.description).toMatch(/Este telefone já é de Ana\..*M1|M1.*Este telefone já é de Ana\./);
  });

  it("sair da comanda encerra a pergunta dela, com a liberação no meio, e solta a venda que esperava", async () => {
    let release!: (value: unknown) => void;
    const { sale } = await saving((path) => (path.includes("/contact/release/") ? new Promise((yes) => { release = yes; }) : undefined));
    const owner = { ref: "CUST-X", name: "Antigo", value: "43999990002" };
    sale.customerDecision.value = { kind: "inactive_owner", field: "phone", typed: owner.value, current: null, other: owner };
    const releasing = sale.releaseConflictContact();
    await openOther(sale);
    expect(sale.customerDecision.value).toBeNull();
    release({ ok: true });
    await releasing;
    expect(sale.customerDecision.value).toBeNull();
    expect(sale.cart).toMatchObject({ tabRef: "M2", customerRef: "", customerName: "" });
    expect(vi.mocked(toast.info).mock.calls.at(-1)![1]!.description).toContain("M1");
    sale.customerDecision.value = { kind: "inactive_owner", field: "phone", typed: owner.value, current: null, other: owner };
    sale.goToTabs();
    await nextTick();
    expect(sale.customerDecision.value).toBeNull();
  });

  it("trocou o telefone com a busca no ar: a falha da busca antiga não aparece na venda", async () => {
    const { sale } = await saving();
    dollarFetch.mockRejectedValueOnce(new Error("offline"));
    const looking = sale.lookupCustomer();
    sale.cart.customerPhone = "43999990003";
    await looking.then(() => nextTick());
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("voltar ao quadro com o cadastro a caminho: a pergunta não nasce, e a tela diz de qual comanda era", async () => {
    const { sale, pending, refuse } = await saving();
    sale.goToTabs();
    await nextTick();
    refuse(CONFLICT);
    expect(await pending).toBe(false);
    expect(sale.customerDecision.value).toBeNull();
    expect(vi.mocked(toast.warning).mock.calls.at(-1)![1]!.description).toContain("Confira o cliente da comanda M1");
  });

  it.each(["CUST-B", ""])("qualquer dado de quem compra, sozinho, sai com ele (cadastro: %j)", async (ref) => {
    // Lido da venda nova, e não de uma lista: campo novo nasce coberto.
    const { sale } = await saving();
    const buyer = () => Object.fromEntries(Object.entries(sale.cart).filter(([key]) => /^(customer(?!Ref)|invoice|wantsCpf|receipt|saveReceipt|confirmReceipt)/.test(key)).map(([key, value]) => [key, Array.isArray(value) ? [...value] : value]));
    sale.clearCustomer();
    const initial = buyer();
    for (const [key, value] of Object.entries(initial)) {
      // Sem cadastro, é o nome digitado que diz que há alguém na venda.
      Object.assign(sale.cart, initial, { customerRef: ref, customerName: ref ? "" : "Bia" }, { [key]: Array.isArray(value) ? ["email"] : typeof value === "string" ? "bia@x.com" : true });
      dollarFetch.mockRejectedValueOnce(new Error("offline"));
      await sale.selectCustomerResult(CARLA);
      expect(buyer(), key).toEqual({ ...initial, customerName: "Carla" });
    }
  });
});
