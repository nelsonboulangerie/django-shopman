import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { effectScope, nextTick, ref } from "vue";

import { AUTO_FIRE_IDLE_MS, useAutoFireClock } from "~/composables/useAutoFireClock";

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { vi.useRealTimers(); });

it("parada, a comanda vai sozinha; com o Pagamento aberto espera, e recomeça na volta", async () => {
  const [lines, paying, inSale, send] = [ref("a"), ref(false), ref(true), vi.fn()];
  const scope = effectScope();
  scope.run(() => useAutoFireClock({ lines: () => lines.value, waits: () => paying.value, inSale: () => inSale.value, send }));
  const idle = async (ms = AUTO_FIRE_IDLE_MS) => { await nextTick(); vi.advanceTimersByTime(ms); return send.mock.calls.length; };
  lines.value = "b";
  expect(await idle(AUTO_FIRE_IDLE_MS - 1)).toBe(0);
  paying.value = true; // abriu o Pagamento um instante antes de vencer
  expect(await idle(AUTO_FIRE_IDLE_MS * 3), "o envio saiu no meio da cobrança").toBe(0);
  paying.value = false;
  expect(await idle()).toBe(1);
  inSale.value = false; // deixou a comanda para trás
  expect(await idle(0)).toBe(2);
  lines.value = "c";
  scope.stop();
  expect(await idle()).toBe(2);
});
