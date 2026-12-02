// "Puxe para atualizar" e a rolagem da lista (dono, 02/12/2026: "Ainda trava"). O gesto
// só guarda estado enquanto dura: toque cancelado ou começado fora do topo não pode deixar
// o "puxe" aberto no alto da lista, e nenhum ouvinte toma a rolagem do navegador.
import { describe, expect, it, vi } from "vitest";

import { installNuxtGlobals } from "../../../operator-kit/tests/support/composableEnv";
import { usePullToRefresh } from "../../app/composables/usePullToRefresh";

installNuxtGlobals();

type Listener = (event: unknown) => void;
function fakeList(scrollTop = 0) {
  const listeners = new Map<string, { fn: Listener; options: unknown }>();
  const node = {
    scrollTop,
    addEventListener: (type: string, fn: Listener, options?: unknown) => listeners.set(type, { fn, options }),
    removeEventListener: (type: string) => void listeners.delete(type),
  };
  const touch = (type: string, y?: number) => {
    const event = { touches: y === undefined ? [] : [{ clientY: y }], preventDefault: vi.fn() };
    listeners.get(type)?.fn(event);
    return event;
  };
  return { node, listeners, touch };
}

function setup(scrollTop = 0) {
  const list = fakeList(scrollTop);
  const onRefresh = vi.fn();
  const gesture = usePullToRefresh(ref(list.node as unknown as HTMLElement), onRefresh, ref(true));
  return { ...list, ...gesture, onRefresh };
}

describe("usePullToRefresh", () => {
  it("os ouvintes de toque são passivos e nenhum chama preventDefault", () => {
    const { listeners, touch } = setup();
    expect((listeners.get("touchstart")!.options as { passive: boolean }).passive).toBe(true);
    expect((listeners.get("touchmove")!.options as { passive: boolean }).passive).toBe(true);
    const events = [touch("touchstart", 100), touch("touchmove", 160), touch("touchcancel"), touch("touchend")];
    for (const event of events) expect(event.preventDefault).not.toHaveBeenCalled();
  });

  it("puxar no topo e soltar antes do ponto não atualiza e zera", () => {
    const { touch, pull, onRefresh } = setup();
    touch("touchstart", 100);
    touch("touchmove", 140);
    expect(pull.value).toBeGreaterThan(0);
    touch("touchend");
    expect(pull.value).toBe(0);
    expect(onRefresh).not.toHaveBeenCalled();
  });

  it("toque → cancelado → toque a rolar: o puxe não fica aberto", () => {
    const { touch, pull, node, onRefresh } = setup();
    touch("touchstart", 100);
    touch("touchmove", 150);
    expect(pull.value).toBeGreaterThan(0);
    touch("touchcancel");
    expect(pull.value).toBe(0);
    // A lista rola para baixo; um novo toque começa fora do topo e desce o dedo (rola para cima).
    node.scrollTop = 400;
    touch("touchstart", 300);
    touch("touchmove", 420);
    expect(pull.value).toBe(0);
    touch("touchend");
    expect(onRefresh).not.toHaveBeenCalled();
  });

  it("sem touchend (cancelado), o toque seguinte fora do topo não herda o estado do anterior", () => {
    const { touch, pull, node } = setup();
    touch("touchstart", 100); // começou no topo e o fim nunca chegou
    node.scrollTop = 250;
    touch("touchstart", 500); // o seguinte: lista já rolada
    touch("touchmove", 700);
    expect(pull.value).toBe(0);
  });
});
