import { mockNuxtImport, mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, describe, expect, it, vi } from "vitest";
import { computed } from "vue";
import { Toaster } from "vue-sonner";

import type { Action, POSProjection } from "~/types/pos";
import { usePosCashSession } from "~/composables/usePosCashSession";
import { usePosOrderTickets } from "~/composables/usePosOrderTickets";

import { makeProjection } from "./_posSaleHarness";

// DEV-2026-1507: o aviso trocado no lugar herda o prazo do anterior (o vue-sonner o lê só ao montar):
// o verde depois da falha ficava para sempre. Aqui com o Toaster de verdade, na tela.

const { fetchMock } = vi.hoisted(() => ({ fetchMock: vi.fn() }));
mockNuxtImport("$fetch", () => fetchMock);
mockNuxtImport("useRuntimeConfig", () => () => ({ app: { baseURL: "/" }, public: { djangoBaseUrl: "" } }));

const AGENT = { can_print: true, agent_url: "http://127.0.0.1:47811", token: "t" };
const POS = makeProjection({ device_agent: AGENT } as Partial<POSProjection>);
const PRAZO_MS = 300;

function agent(paper: "confirmed" | "unconfirmed" | "down") {
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => (paper === "down" && (String(url).endsWith("/print") || init?.mode === "no-cors")
    ? Promise.reject(new TypeError("Failed to fetch"))
    : Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ ok: true, paper }) }))));
}

const onScreen = () => Array.from(document.querySelectorAll("[data-sonner-toast]"))
  .filter((el) => el.getAttribute("data-removed") !== "true").map((el) => el.textContent ?? "");

async function screen() {
  fetchMock.mockResolvedValue({ payload_b64: "QQ==", title: "via" });
  return mountSuspended(Toaster, { props: { duration: PRAZO_MS }, attachTo: document.body });
}
afterEach(() => vi.unstubAllGlobals());

describe("o aviso novo da via nunca herda o prazo do anterior", () => {
  it("a falha (sem prazo) e depois o papel confirmado: a falha sai e o verde sai no prazo", async () => {
    const w = await screen();
    const print = () => usePosOrderTickets(computed(() => POS)).printOne("E-9");
    agent("down");
    await print();
    await vi.waitFor(() => expect(onScreen().join()).toContain("não saiu"));
    agent("confirmed");
    await print();
    await vi.waitFor(() => expect(onScreen().join()).toContain("Via Pedido de E-9 impressa."));
    await vi.waitFor(() => expect(onScreen()).toEqual([]), { timeout: 3000 });
    w.unmount();
  });

  it("a atenção (com prazo) e depois a falha: a falha fica até alguém agir (guarda)", async () => {
    const w = await screen();
    const print = () => usePosOrderTickets(computed(() => POS)).printOne("E-8");
    agent("unconfirmed");
    await print();
    agent("down");
    await print();
    await vi.waitFor(() => expect(onScreen()).toEqual([expect.stringContaining("A Via Pedido de E-8 não saiu")]));
    await new Promise((resolve) => setTimeout(resolve, PRAZO_MS * 4));
    expect(onScreen()).toEqual([expect.stringContaining("A Via Pedido de E-8 não saiu")]);
    w.unmount();
  });

  it("comprovante que falhou e depois ficou sem impressora: um aviso só", async () => {
    const w = await screen();
    const call = vi.fn((path: string) => Promise.resolve(path.includes("/receipt/") ? { payload_b64: "QQ==", title: "c" } : { ok: true }));
    const cash = (pos: POSProjection) => usePosCashSession({ pos: computed(() => pos), actions: computed(() => [] as Action[]), refresh: vi.fn(), action: { call } });
    agent("down");
    await cash(POS).reprintMovementReceipt(78);
    await cash(makeProjection({ device_agent: { ...AGENT, can_print: false, reason: "Sem impressora." } } as Partial<POSProjection>)).reprintMovementReceipt(78);
    await vi.waitFor(() => expect(onScreen()).toEqual([expect.stringContaining("O comprovante não saiu: Sem impressora.")]));
    w.unmount();
  });
});
