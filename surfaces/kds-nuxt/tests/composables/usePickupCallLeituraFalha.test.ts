import { beforeEach, describe, expect, it, vi } from "vitest";
import { nextTick, ref } from "vue";
import { installNuxtGlobals } from "../../../operator-kit/tests/support/composableEnv";
import { usePickupCall } from "~/composables/usePickupCall";

// A leitura que falhou não é "nada pronto" (DEV-2026-1557). No 502 de todo deploy o
// painel lia `[]`, e a leitura boa seguinte chamava de novo, com som, todo número que
// já estava pronto na TV.

const env = installNuxtGlobals();

describe("usePickupCall: depois de uma leitura que falhou", () => {
  const beep = vi.fn(() => true);

  beforeEach(() => {
    env.reset();
    beep.mockClear();
    vi.stubGlobal("useAlertSound", () => ({ soundOn: ref(true), soundBlocked: ref(false), activateSound: vi.fn(), beep }));
  });

  it("quem já estava pronto não é chamado de novo; o recém-pronto é", async () => {
    const ready = ref<string[] | null>(["WEB-0006"]);
    const { isCalling } = usePickupCall(ready);
    ready.value = null; // a leitura que falhou
    await nextTick();
    ready.value = ["WEB-0006"];
    await nextTick();
    expect(beep).not.toHaveBeenCalled();
    expect(isCalling("WEB-0006")).toBe(false);

    ready.value = ["WEB-0007", "WEB-0006"];
    await nextTick();
    expect(beep).toHaveBeenCalledTimes(1);
    expect(isCalling("WEB-0007")).toBe(true);
  });
});
