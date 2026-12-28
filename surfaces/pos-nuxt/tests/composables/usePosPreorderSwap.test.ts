import { mockNuxtImport, registerEndpoint } from "@nuxt/test-utils/runtime";
import { beforeEach, expect, it, vi } from "vitest";
import { ref } from "vue";
import { toast } from "vue-sonner";

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }));
const { call } = vi.hoisted(() => ({ call: vi.fn() }));
mockNuxtImport("usePosAction", () => () => ({ call }));

// A rede cai depois do "Trocar por Fendu": a troca pode ter entrado na encomenda. A
// tela só afirma que nada mudou quando o servidor recusou.

registerEndpoint("/api/v1/backstage/pos/preorders/A17/swap/", () => ({
  order_ref: "A17", base_revision: "rev-1", expected_actor_id: 7, refusal_code: "", refusal: "", items: [],
}));

beforeEach(() => vi.clearAllMocks());

it.each([
  ["a rede caiu", new TypeError("Failed to fetch"), true],
  ["o sistema não respondeu a tempo", { status: 504, data: { detail: "x", code: "upstream_timeout" } }, true],
  ["o servidor recusou sem dizer por quê", { status: 500, data: null }, false],
])("trocar o item quando %s: só diz que nada mudou quando sabe", async (_when, failure, maybe) => {
  const swap = usePosPreorderSwap({ ref: ref("A17"), skus: ref(["BAGUETE"]), refresh: vi.fn() });
  await vi.waitFor(() => expect(swap.swap.value).not.toBeNull());
  call.mockRejectedValueOnce(failure);

  expect(await swap.confirm({ sku: "BAGUETE" } as never, { sku: "FENDU" } as never)).toBe(false);

  const said = String(vi.mocked(toast.error).mock.calls.at(-1)?.[0]);
  expect(said.includes("Nada mudou")).toBe(!maybe);
  expect(said.includes("pode já ter sido trocado")).toBe(maybe);
});
