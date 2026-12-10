import { mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { nextTick } from "vue";
import OperatorPageHeader from "../../app/components/OperatorPageHeader.vue";
import { screenNoAction } from "../../app/presentation/screenState";
const JANELA_MS = 15 * 60_000;
let mounted: Awaited<ReturnType<typeof mountSuspended>> | null = null;
beforeEach(() => {
  vi.useFakeTimers({ toFake: ["setInterval", "clearInterval", "Date"] });
  vi.setSystemTime(new Date("2026-12-10T09:00:00Z"));
});
afterEach(() => {
  mounted?.unmount();
  mounted = null;
  document.body.innerHTML = "";
  vi.useRealTimers();
});
const alerta = {
  id: "late",
  color: "warning" as const,
  title: "2 pedidos passaram do horário",
  noAction: screenNoAction("o prazo muda sozinho"),
};
describe("OperatorPageHeader: o aviso fechado volta quando a janela passa", () => {
  it("a causa sai e volta dentro da janela, o aviso aparece na hora", async () => {
    mounted = await mountSuspended(OperatorPageHeader, {
      attachTo: document.body,
      props: { title: "Pedidos", search: false, inbox: false, alerts: [alerta] },
    });
    const close = document.querySelector<HTMLButtonElement>('[data-slot="close"]')!;
    close.click();
    await nextTick();
    expect(document.querySelector("[data-page-header-alert]")).toBeNull();
    await mounted.setProps({ alerts: [] });
    await nextTick();
    await mounted.setProps({ alerts: [alerta] });
    await nextTick();
    expect(document.querySelector("[data-page-header-alert]")?.textContent).toContain(
      "2 pedidos passaram do horário",
    );
  });
  it("a mesma id com outra causa é aviso novo", async () => {
    mounted = await mountSuspended(OperatorPageHeader, {
      attachTo: document.body,
      props: { title: "Pedidos", search: false, inbox: false, alerts: [alerta] },
    });
    const close = document.querySelector<HTMLButtonElement>('[data-slot="close"]')!;
    close.click();
    await nextTick();
    expect(document.querySelector("[data-page-header-alert]")).toBeNull();
    await mounted.setProps({ alerts: [{ ...alerta, title: "Outra causa no mesmo id" }] });
    await nextTick();
    expect(document.querySelector("[data-page-header-alert]")?.textContent).toContain(
      "Outra causa no mesmo id",
    );
  });
  it("fechado de manhã, o aviso volta enquanto a causa continuar", async () => {
    mounted = await mountSuspended(OperatorPageHeader, {
      attachTo: document.body,
      props: { title: "Pedidos", search: false, inbox: false, alerts: [alerta] },
    });
    const close = document.querySelector<HTMLButtonElement>('[data-slot="close"]')!;
    expect(close).not.toBeNull();
    close.click();
    await nextTick();
    expect(document.querySelector("[data-page-header-alert]")).toBeNull();
    await vi.advanceTimersByTimeAsync(JANELA_MS + 15_000);
    await nextTick();
    expect(document.querySelector("[data-page-header-alert]")?.textContent).toContain(
      "2 pedidos passaram do horário",
    );
  });
});
