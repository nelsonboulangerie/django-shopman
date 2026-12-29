// O leitor passado fora da busca não muda a comanda, e gente digita como antes do filtro.
import { readFileSync } from "node:fs";
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { defineComponent, h, reactive } from "vue";
import PosCartPanel from "~/components/PosCartPanel.vue";
const log = vi.hoisted(() => [] as unknown[]);
const say = vi.hoisted(() => (message: string) => { log.push(message); });
vi.mock("vue-sonner", async (importOriginal) => ({ ...(await importOriginal<object>()), toast: Object.assign(say, { info: say }) }));
// Sem o arquivo (o `main`), as provas do leitor falham na comanda, e não no import.
const [filter] = Object.values(import.meta.glob<{ usePosStrayScan: (options: { enabled: () => boolean }) => void }>("../../app/composables/usePosStrayScan.ts", { eager: true }));
const PHRASE = "Isso não é quantidade. Para ler um código, toque na busca e passe de novo.";
const arrived = (event: KeyboardEvent) => { log.push(event.key); };
beforeEach(() => { vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date", "performance"] }); window.addEventListener("keydown", arrived); });
afterEach(() => { window.removeEventListener("keydown", arrived); vi.useRealTimers(); });
type Step = string | number | { firing: boolean };
/** O que a venda recebeu, em ordem: teclas, mudanças na comanda e avisos. Número é pausa em ms. */
async function play(steps: Step[], line: object, filtered = true) {
  log.length = 0;
  const state = reactive({ firing: false });
  const heard = Object.fromEntries(["setQty", "addLike", "cancelInKitchen", "remove", "increment", "decrement"].map((name) => [`on${name[0]!.toUpperCase()}${name.slice(1)}`, (...args: unknown[]) => { log.push([name, ...args.filter((arg) => typeof arg !== "function")]); }]));
  const wrapper = await mountSuspended(defineComponent({ setup() {
    if (filtered) filter?.usePosStrayScan({ enabled: () => true });
    const action = { ref: "fire_tab", present: true, label: "Enviar", priority: "primary", enabled: true, reason: "", href: "/x" };
    return () => h(PosCartPanel, { items: [{ line_id: "L", sku: "CAFE", name: "Café", price_q: 300, qty: 2, notes: "", ...line }], total: { status: "confirmed", display: "" }, requiresTab: false, hasOpenTab: true, loading: false, saving: false, fireAction: action, unfireAction: action, ...state, ...heard } as never);
  } }));
  for (const step of [...steps, 1500]) {
    if (typeof step === "number") vi.advanceTimersByTime(step);
    else if (typeof step === "object") { Object.assign(state, step); await wrapper.vm.$nextTick(); }
    else document.body.dispatchEvent(new KeyboardEvent("keydown", { key: step, bubbles: true, cancelable: true }));
  }
  wrapper.unmount();
  return [...log];
}
const burst = (keys: string[], gap: number): Step[] => keys.flatMap((key) => [key, gap]);
const sent = { fired: true, kitchen_status: "pending", qty: 3 };
const orders = (length: number): string[][] => (length ? orders(length - 1).flatMap((rest) => ["7", "a", "+", "-", "Enter", "CapsLock"].map((key) => [key, ...rest])) : [[]]);
it.each([["por enviar", {}], ["na cozinha", sent]])("gente: toda ordem de cinco teclas faz o mesmo que sem o filtro, com a linha %s", async (_, line) => {
  const typed = orders(5).flatMap((keys, index) => burst(keys, index % 2 ? 100 : 130));
  expect(await play(typed, line)).toEqual(await play(typed, line, false));
}, 60_000);
const EAN = "7891234567895";
const lettered = ["A", "K"].flatMap((letter) => [...EAN, ""].map((_, at) => EAN.slice(0, at) + letter + EAN.slice(at)));
it.each([5, 20, 50])("leitor a %d ms por tecla: a comanda não muda e a tela diz a saída", async (gap) => {
  for (const code of [EAN, "2001230003124", `-${EAN}`, "78-9", ...lettered]) {
    // Letra na frente abre a busca, como hoje; o resto da rajada não chega à comanda.
    const expected = [...(code.match(/^[A-Z]/) ?? []), PHRASE];
    expect(await play(burst([...code], gap), {}), code).toEqual(expected);
    expect(await play(burst([...code, "Enter"], gap), sent), code).toEqual(expected);
  }
}, 60_000);
it.each<[string, Step[], object, unknown[] | null]>([
  ["789A123456 com 2 cafés já enviados", burst([..."789A123456"], 10), { ...sent, qty: 2 }, [PHRASE]],
  ["-12 e Enter com 3 cafés enviados", burst([..."-12", "Enter"], 10), sent, [PHRASE]],
  ["7891 e Enter, e gente digita 5 em seguida", [...burst([..."7891", "Enter"], 10), 100, "5"], {}, [PHRASE, "5", ["setQty", "L", 5]]],
  ["1 com a cozinha ocupada", [{ firing: true }, "1", 1200, { firing: false }], sent, null],
  ["1 e Enter com a cozinha ocupada, e depois 2 e Enter", [{ firing: true }, ...burst(["1", "Enter"], 100), 1200, { firing: false }, ...burst(["2", "Enter"], 100)], sent, null],
  ["7, 120 ms, CapsLock e a", ["7", 120, "CapsLock", 10, "a"], {}, ["7", ["setQty", "L", 7], "CapsLock", "a"]],
  ["a Via Cozinha é do leitor dela", burst([..."KT-1234-ABCDEFGHIJ", "Enter"], 10), {}, null],
])("achado do revisor: %s", async (_, steps, line, expected) => {
  expect(await play(steps, line)).toEqual(expected ?? (await play(steps, line, false)));
});
it("a tela da venda liga o filtro, só com a comanda à vista", () => {
  expect(readFileSync("app/pages/index.vue", "utf8")).toContain("usePosStrayScan({ enabled: () => saleOpen.value });");
});
