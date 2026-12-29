// A rajada de avisos não vira rajada de leituras (#4554). Um lote de avisos chega ao sino
// como um evento por aviso; cada evento refazia o fetch de `/alerts/`, e o servidor
// atendia todas as leituras. Agora a rajada é a leitura em curso e, no máximo, mais uma.
import { afterEach, describe, expect, it, vi } from "vitest";

import { installNuxtGlobals } from "../../../operator-kit/tests/support/composableEnv";
import { FakeEventSource } from "../../../operator-kit/tests/support/fakeEventSource";
import { ssePath } from "../../../operator-kit/app/utils/ssePath";
import { useAlerts } from "../../app/composables/useAlerts";

const env = installNuxtGlobals();
vi.stubGlobal("useNuxtData", () => ({ data: { value: { operator: { id: 1 } } } }));

function mountAlerts() {
  FakeEventSource.instances = [];
  let mounted!: () => void;
  let unmount!: () => void;
  vi.stubGlobal("EventSource", FakeEventSource);
  vi.stubGlobal("ssePath", ssePath);
  vi.stubGlobal("onMounted", (fn: () => void) => { mounted = fn; });
  vi.stubGlobal("onBeforeUnmount", (fn: () => void) => { unmount = fn; });
  const listeners = { addEventListener: vi.fn(), removeEventListener: vi.fn() };
  vi.stubGlobal("document", { ...listeners, visibilityState: "visible" });
  vi.stubGlobal("window", listeners);
  useAlerts();
  mounted();
  const stream = FakeEventSource.instances[0]!;
  stream.open();
  /** A tela acorda: o navegador avisa quem escuta `visibilitychange`. */
  const wake = () => {
    for (const [name, handler] of listeners.addEventListener.mock.calls)
      if (name === "visibilitychange") (handler as () => void)();
  };
  return { stream, wake, unmount: () => unmount() };
}

describe("useAlerts: a rajada do push", () => {
  afterEach(() => {
    vi.stubGlobal("onMounted", () => {});
    vi.stubGlobal("onBeforeUnmount", () => {});
  });

  it("64 avisos de uma vez fazem a leitura em curso e mais uma, não 64", async () => {
    env.reset();
    const reads: Array<() => void> = [];
    env.refresh.mockImplementation(() => new Promise<void>((resolve) => reads.push(resolve)));
    const { stream, unmount } = mountAlerts();

    for (let n = 0; n < 64; n++) stream.emit("backstage-alerts-update");
    expect(env.refresh).toHaveBeenCalledTimes(1);

    reads[0]!();
    await vi.waitFor(() => expect(env.refresh).toHaveBeenCalledTimes(2));
    reads[1]!();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(env.refresh).toHaveBeenCalledTimes(2);
    unmount();
  });

  it("aviso que chega depois da leitura terminar ainda lê de novo", async () => {
    env.reset();
    env.refresh.mockImplementation(() => Promise.resolve());
    const { stream, unmount } = mountAlerts();

    stream.emit("backstage-alerts-update");
    await new Promise((resolve) => setTimeout(resolve, 0));
    stream.emit("backstage-alerts-update");
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(env.refresh).toHaveBeenCalledTimes(2);
    unmount();
  });

  it("a tela que acorda relê os avisos na hora, com o stream ainda aberto", async () => {
    env.reset();
    env.refresh.mockImplementation(() => Promise.resolve());
    const { wake, unmount } = mountAlerts();
    env.refresh.mockClear();

    wake();
    expect(env.refresh).toHaveBeenCalledTimes(1);
    unmount();
  });
});
