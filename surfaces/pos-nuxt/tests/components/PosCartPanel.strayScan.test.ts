import { readFileSync } from "node:fs";
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { beforeEach, expect, it, vi } from "vitest";
import { defineComponent, h, reactive } from "vue";
import PosCartPanel from "~/components/PosCartPanel.vue";
const { log, say } = vi.hoisted(() => { const log: unknown[] = []; return { log, say: (message: string) => { log.push(message); } }; });
vi.mock("vue-sonner", async (importOriginal) => ({ ...(await importOriginal<object>()), toast: Object.assign(say, { info: say }) }));
const [filter] = Object.values(import.meta.glob<{ usePosStrayScan: (options: { enabled: () => boolean; screen: () => unknown }) => void }>("../../app/composables/usePosStrayScan.ts", { eager: true })); // no `main` não existe, e a prova falha na comanda
const PHRASE = "Isso não é quantidade. Para ler um código, toque na busca e passe de novo.";
const arrived = (event: KeyboardEvent) => { log.push(event.key); };
beforeEach(() => { vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date", "performance"] }); window.addEventListener("keydown", arrived); return () => { window.removeEventListener("keydown", arrived); vi.useRealTimers(); }; });
type Step = string | number | ((sale: { firing: boolean; items: object[] }) => void);
const row = (id: string, line = {}) => ({ line_id: id, sku: id, name: id, price_q: 300, qty: 2, notes: "", ...line });
async function play(steps: Step[], line: object, filtered = true) { // o que a venda recebeu, em ordem; número é pausa em ms
  log.length = 0;
  const state = reactive({ firing: false, items: [row("Pão"), row("L", line)] });
  const heard = Object.fromEntries(["setQty", "addLike", "cancelInKitchen", "remove", "increment", "decrement"].map((name) => [`on${name[0]!.toUpperCase()}${name.slice(1)}`, (...args: unknown[]) => { log.push([name, ...args.filter((arg) => typeof arg !== "function")]); }]));
  const wrapper = await mountSuspended(defineComponent({ setup() {
    if (filtered) filter?.usePosStrayScan({ enabled: () => true, screen: () => [state.firing, state.items] });
    useKitchenTicketScanner({ enabled: () => true });
    const action = { ref: "fire_tab", present: true, label: "Enviar", priority: "primary", enabled: true, reason: "", href: "/x" };
    return () => h(PosCartPanel, { total: { status: "confirmed", display: "" }, requiresTab: false, hasOpenTab: true, loading: false, saving: false, fireAction: action, unfireAction: action, ...state, ...heard } as never);
  } }), { attachTo: document.body });
  for (const step of [...steps, 1500]) {
    if (typeof step === "number") vi.advanceTimersByTime(step);
    else if (typeof step === "function") { step(state); await wrapper.vm.$nextTick(); }
    else document.body.dispatchEvent(new KeyboardEvent("keydown", { key: step, bubbles: true, cancelable: true }));
  }
  wrapper.unmount(); return [...log];
}
const burst = (keys: string[], gap: number): Step[] => keys.flatMap((key) => [key, gap]);
const sent = { fired: true, kitchen_status: "pending", qty: 3 };
const busy = (firing: boolean): Step => (sale) => { sale.firing = firing; };
const at = (selector: string, ...events: string[]): Step => () => events.forEach((name) => document.querySelector(selector)!.dispatchEvent(new Event(name, { bubbles: name !== "focus" })));
const orders = (length: number): string[][] => (length ? orders(length - 1).flatMap((rest) => ["7", "k", "+", "-", "Enter", "CapsLock"].map((key) => [key, ...rest])) : [[]]);
const TYPED = orders(5).flatMap((keys, index) => burst(keys, index % 2 ? 100 : 130));
it.each([["por enviar", {}], ["na cozinha", sent]])("gente: toda ordem de cinco teclas faz o mesmo que sem o filtro, com a linha %s", async (_, line) => {
  expect(await play(TYPED, line)).toEqual(await play(TYPED, line, false));
}, 60_000);
it.each<[string, Step]>([
  ["toca na marca de outra linha", at("[data-pos-line-mark=Pão]", "click")],
  ["toca em outra linha", at("[data-item-select=Pão]", "pointerdown", "focus", "click")],
  ["leva o foco a outra linha", at("[data-item-select=Pão]", "focus")],
  ["recebe uma linha nova", (sale) => { sale.items = [...sale.items, row("Nova")]; }],
  ["vê a cozinha ficar ocupada", busy(true)],
])("gente digita 1 e %s 20, 40 ou 100 ms depois: igual a sem o filtro", async (_, gesture) => {
  for (const gap of [20, 40, 100]) {
    expect([gap, ...(await play(["1", gap, gesture, 200, "5"], sent))]).toEqual([gap, ...(await play(["1", gap, gesture, 200, "5"], sent, false))]);
  }
});
const marked = (marks: string, code: string) => [...marks].flatMap((mark) => [...code, ""].map((_, index) => code.slice(0, index) + mark + code.slice(index)));
const CODES = ["7891234567895", "2001230003124", ...marked("AK.-", "7891234567895"), ...marked("AK.,;:/*+-=_?#$% ", "12")];
it.each([5, 20, 50].flatMap((gap) => [{ gap, line: {}, end: [] }, { gap, line: sent, end: ["Enter"] }]))("leitor a $gap ms por tecla, com $end no fim: a comanda não muda e a tela diz a saída", async ({ gap, line, end }) => { // o que vem antes do primeiro dígito segue, como hoje
  expect(await play(CODES.flatMap((code) => [...burst([...code, ...end], gap), 200]), line)).toEqual(CODES.flatMap((code) => [...(code.match(/^[^\dK+-]/) ?? []), PHRASE]));
});
it.each<[string, Step[], object, unknown[] | null]>([
  ["789A123456 com 2 cafés já enviados", burst([..."789A123456"], 10), { ...sent, qty: 2 }, [PHRASE]],
  ["-12 e Enter com 3 cafés enviados", burst([..."-12", "Enter"], 10), sent, [PHRASE]],
  [".123 e Enter", burst([...".123", "Enter"], 10), {}, [".", PHRASE]],
  ["7891 e Enter, e gente digita 5 em seguida", [...burst([..."7891", "Enter"], 10), 100, "5"], {}, [PHRASE, "5", ["setQty", "L", 5]]],
  ["1 com a cozinha ocupada", [busy(true), "1", 1200, busy(false)], sent, null],
  ["1 e Enter com a cozinha ocupada, e depois 2 e Enter", [busy(true), ...burst(["1", "Enter"], 100), 1200, busy(false), ...burst(["2", "Enter"], 100)], sent, null],
  ["7, 120 ms, CapsLock e a", ["7", 120, "CapsLock", 10, "a"], {}, ["7", ["setQty", "L", 7], "CapsLock", "a"]],
  ["a Via Cozinha é do leitor dela", burst([..."KT-1234-ABCDEFGHIJ"], 10), {}, null],
])("achado do revisor: %s", async (_, steps, line, expected) => { expect(await play(steps, line)).toEqual(expected ?? (await play(steps, line, false))); });
it("a tela da venda liga o filtro à comanda", () => { expect(readFileSync("app/pages/index.vue", "utf8")).toMatch(/usePosStrayScan\(\{ enabled: \(\) => saleOpen\.value, screen: .*busy.*saving.*firing.*tabSessionKey.*line_id/); });
