import { beforeEach, describe, expect, it, vi } from "vitest";

// Aceite do #5555: a F2 perdia o toque em "Usar este endereço". O passo do endereço da loja
// é modelado aqui com os três fatos da tela e da emulação (o trace e a medida estão no PR):
//  1. o CEP de 8 dígitos dispara a consulta ao ViaCEP; enquanto ela não volta, a linha
//     "Buscando o endereço deste CEP…" (`#address-cep-status`) fica na tela;
//  2. a resposta preenche o que está vazio (rua, bairro, cidade, UF) e põe o foco no número;
//  3. na emulação de celular, o clique com um campo de texto em foco se perde: o mousedown
//     tira o foco, a barra de baixo volta por cima do botão e o mouseup cai nela.
// O ViaCEP de verdade responde entre dois gestos quaisquer da jornada (a latência é da rede),
// falha, ou não responde; a rota que a jornada instala no navegador responde sempre, e com
// o que ela devolver. O aceite tenta cada caso.

const shot = vi.hoisted(() => ({ model: null as AddressStep | null }));

vi.mock("./stack", () => ({
  capture: async () => undefined,
  loginCodeMark: () => 0,
  readLoginCode: async () => "123456",
  settled: async () => undefined,
}));

vi.mock("@playwright/test", async () => {
  const { expect: check } = await import("vitest");
  return {
    expect: (target: { selector?: string }, message?: string) => {
      const selector = target?.selector ?? "";
      const field = selector.split(" >> ").pop() ?? "";
      const model = shot.model!;
      return {
        toBeHidden: async () => {
          if (field === "#address-cep-status") check(model.waitsForLookup(), message).toBe(true);
        },
        toBeVisible: async () => {
          if (selector.includes("[data-checkout-delivery-windows]")) {
            check(model.step, "o endereço foi aceito: o passo agora é o Quando").toBe("when");
          }
        },
        toHaveAttribute: async (name: string, value: string) => {
          if (selector === "[data-checkout-step='when']" && name === "data-checkout-section-state") {
            check(model.step === "when" ? "current" : "later", "o endereço foi aceito: o passo agora é o Quando").toBe(value);
          }
        },
        toHaveValue: async (value: string) => {
          if (field in model.values) check(model.values[field], field).toBe(value);
        },
        toContainText: async (value: string) => {
          if (field === "#address-state") check(model.values[field], field).toContain(value);
        },
        toHaveURL: async () => undefined,
        toHaveCount: async () => undefined,
        toBeChecked: async () => undefined,
      };
    },
  };
});

const { customerOrdersDeliveryToday } = await import("./customer");

const VIACEP = { logradouro: "Rua Jorge Velho", bairro: "Bela Suíça", localidade: "Londrina", uf: "PR" };
const TEXT_FIELDS = new Set(["#address-cep", "#address-route", "#address-number", "#address-neighborhood", "#address-city"]);

/** O que o ViaCEP de verdade faz: responde, falha ou não responde. */
type Lookup = "answers" | "fails" | "hangs";
type ViaCepJson = Record<string, string>;
type RouteHandler = (route: { fulfill: (response: { json?: ViaCepJson }) => Promise<void> }) => unknown;

/** O passo do endereço da loja, com o relógio da consulta contado em gestos da jornada. */
class AddressStep {
  values: Record<string, string> = {
    "#address-cep": "", "#address-route": "", "#address-number": "", "#address-neighborhood": "",
    "#address-city": "", "#address-state": "",
  };
  focus: string | null = null;
  step: "address" | "when" = "address";
  viaCepRoute: RouteHandler | null = null;
  private pending = false;
  private gesturesSinceCep = 0;

  constructor(private answersAfter: number, private lookup: Lookup) {}

  /** Cada gesto da jornada: antes dele, a resposta do ViaCEP pode ter chegado. */
  gesture(): void {
    if (!this.pending) return;
    if (this.viaCepRoute || (this.lookup !== "hangs" && this.gesturesSinceCep >= this.answersAfter)) this.answer();
    this.gesturesSinceCep += 1;
  }

  /** A jornada espera a linha "Buscando…" sair: o tempo passa até a consulta voltar, se volta. */
  waitsForLookup(): boolean {
    if (this.pending && (this.viaCepRoute || this.lookup !== "hangs")) this.answer();
    return !this.pending;
  }

  private answer(): void {
    this.pending = false;
    let json: ViaCepJson | undefined = this.lookup === "fails" ? undefined : VIACEP;
    if (this.viaCepRoute) {
      json = undefined;
      void this.viaCepRoute({ fulfill: async (response) => { json = response.json; } });
    }
    if (!json) return;
    const fill: Record<string, string | undefined> = {
      "#address-route": json.logradouro, "#address-neighborhood": json.bairro,
      "#address-city": json.localidade, "#address-state": json.uf,
    };
    for (const [field, value] of Object.entries(fill)) if (value && !this.values[field]) this.values[field] = value;
    this.focus = this.values["#address-route"] ? "#address-number" : "#address-route";
  }

  fill(field: string, value: string): void {
    this.focus = field;
    this.values[field] = value;
    if (field === "#address-cep") {
      this.pending = true;
      this.gesturesSinceCep = 0;
    }
  }

  confirm(): void {
    if (this.focus && TEXT_FIELDS.has(this.focus)) return; // o mouseup caiu na barra de baixo
    if (Object.values(this.values).every(value => value.trim())) this.step = "when";
  }
}

function field(selector: string): string {
  return selector.split(" >> ").pop() ?? selector;
}

class FakeLocator {
  constructor(readonly selector: string, private model: AddressStep) {}
  locator(selector: string) { return new FakeLocator(`${this.selector} >> ${selector}`, this.model); }
  getByRole(role: string, options?: { name?: unknown }) { return new FakeLocator(`${this.selector} >> role=${role}[${String(options?.name)}]`, this.model); }
  first() { return this; }
  last() { return this; }
  async isVisible() { this.model.gesture(); return false; }
  async getAttribute() { return ""; }
  async pressSequentially() { this.model.gesture(); }
  async inputValue() { this.model.gesture(); return this.model.values[field(this.selector)] ?? ""; }
  async innerText() { this.model.gesture(); return this.model.values[field(this.selector)] ?? ""; }
  async blur() { this.model.gesture(); this.model.focus = null; }
  async fill(value: string) { this.model.gesture(); this.model.fill(field(this.selector), value); }
  async click() {
    this.model.gesture();
    const target = field(this.selector);
    if (target === "[data-address-confirm]") this.model.confirm();
    else if (target === "#address-state") this.model.focus = "#address-state";
    else if (target.startsWith("role=option")) {
      this.model.values["#address-state"] = "PR";
      this.model.focus = "#address-state"; // a lista fecha e o foco volta ao seletor da UF
    }
    else if (!TEXT_FIELDS.has(target)) this.model.focus = null;
  }
}

function fakePage(model: AddressStep) {
  const page = {
    goto: async () => undefined,
    url: () => "http://loja/pedido/ABC123",
    keyboard: { type: async () => undefined },
    context: () => ({
      route: async (url: RegExp, handler: RouteHandler) => {
        if (url.test("https://viacep.com.br/ws/86050480/json/")) model.viaCepRoute = handler;
      },
    }),
    locator: (selector: string) => new FakeLocator(selector, model),
    getByRole: (role: string, options?: { name?: unknown }) => new FakeLocator(`role=${role}[${String(options?.name)}]`, model),
    getByText: (text: unknown) => new FakeLocator(`text=${String(text)}`, model),
    evaluate: async (fn: () => unknown) => {
      model.gesture();
      const previous = (globalThis as { document?: unknown }).document;
      (globalThis as { document?: unknown }).document = { activeElement: { blur: () => { model.focus = null; } } };
      try { return fn(); } finally { (globalThis as { document?: unknown }).document = previous; }
    },
  };
  return page as never;
}

const ORDER = {
  product: "Croissant",
  quantity: 1,
  phone: "43937536838",
  name: "Marta",
  address: { route: "Rua Jorge Velho", number: "140", neighborhood: "Bela Suíça", cep: "86050-480", city: "Londrina", state: "PR" },
};

describe("F2: a cliente confirma o endereço da entrega, faça o ViaCEP o que fizer", () => {
  beforeEach(() => { shot.model = null; });

  const cases: [number, Lookup][] = [
    ...[0, 1, 2, 3, 4, 5, 6].map(after => [after, "answers"] as [number, Lookup]),
    [0, "fails"],
    [0, "hangs"],
  ];
  it.each(cases)("o ViaCEP de verdade, depois de %i gestos, %s: o passo segue para o Quando", async (after, lookup) => {
    const model = new AddressStep(after, lookup);
    shot.model = model;
    const ref = await customerOrdersDeliveryToday(fakePage(model), {} as never, ORDER);
    expect(ref).toBe("ABC123");
    expect(model.values["#address-number"]).toBe("140");
    expect(model.values["#address-state"]).toBe("PR");
  });
});
