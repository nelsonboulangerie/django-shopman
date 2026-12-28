// Voltar ao app (destravar o celular, trocar de aba) relê quem opera. A releitura não pode
// desmontar a tela: o que se digitava sumia a cada volta e, com a rede fora, iam junto a fila
// e o som dos pedidos. Runtime Nuxt real, porque o defeito morava no `status` do `useFetch`.
import { mountSuspended, registerEndpoint } from "@nuxt/test-utils/runtime";
import { flushPromises } from "@vue/test-utils";
import { setResponseStatus } from "h3";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h, onMounted } from "vue";

import { useOperatorLock } from "../../app/composables/useOperatorLock";
import type { OperatorSession } from "../../app/types/operator";
import { operatorSurfaceGate } from "../../app/utils/operatorSurfaceGate";

const session = (over: Partial<OperatorSession> = {}): OperatorSession => ({
  station: "balcao",
  operator: { id: 7, username: "bia", name: "Bia" },
  locked: false,
  pin_must_change: false,
  authorized: true,
  ...over,
});

let status = 200;
let body: unknown = session();
let hold = Promise.resolve();
let asked = 0;
registerEndpoint("/api/v1/backstage/operator/session/", async (event) => {
  asked += 1;
  const reply = { status, body };
  await hold;
  setResponseStatus(event, reply.status);
  return reply.body;
});

const pageMounted = vi.fn();
const Page = defineComponent({
  setup() {
    onMounted(pageMounted);
    return () => h("input", { "data-page": "" });
  },
});
/** A casca de um app de operador, no que decide montar a página. */
const Shell = defineComponent({
  async setup() {
    const lock = useOperatorLock("shop.manage_orders");
    await lock.refresh();
    return () => {
      const gate = operatorSurfaceGate({
        sessionState: lock.sessionState.value,
        canIdentify: lock.canIdentify.value,
        sessionUnavailable: lock.sessionUnavailable.value,
        locked: lock.locked.value,
        mustChange: lock.mustChange.value,
        harness: false,
      });
      return h("div", [
        gate.showPage ? h(Page) : null,
        gate.showLock ? h("p", { "data-lock": "" }) : null,
        gate.showLogin ? h("p", { "data-login": "" }) : null,
        gate.showUnavailable ? h("p", { "data-unavailable": "" }) : null,
      ]);
    };
  },
});

let shell: Awaited<ReturnType<typeof mountSuspended>>;
const has = (name: string) => shell.find(`[data-${name}]`).exists();

/** Volta ao app e espera a pergunta chegar ao servidor. */
async function comeBack(event = "focus") {
  const before = asked;
  window.dispatchEvent(new Event(event));
  await vi.waitFor(() => expect(asked).toBe(before + 1));
}
async function settle() {
  await new Promise((done) => setTimeout(done, 20));
  await flushPromises();
}

describe("voltar ao app com alguém operando", () => {
  beforeEach(async () => {
    status = 200;
    body = session();
    hold = Promise.resolve();
    shell?.unmount();
    shell = await mountSuspended(Shell);
    await settle();
    pageMounted.mockClear();
    await shell.get("[data-page]").setValue("rascunho");
  });

  const draft = () => (shell.get("[data-page]").element as HTMLInputElement).value;

  it("a página fica de pé, com o que se digitava, enquanto a sessão é relida", async () => {
    let release!: () => void;
    hold = new Promise<void>((done) => { release = done; });
    await comeBack();
    expect(has("page"), "a página saiu da tela durante a releitura").toBe(true);
    release();
    await settle();
    expect(draft()).toBe("rascunho");
    expect(pageMounted).not.toHaveBeenCalled();
  });

  it("sem resposta do servidor, a página fica: 503 não é sessão morta", async () => {
    status = 503;
    body = {};
    await comeBack();
    await settle();
    expect(has("page")).toBe(true);
    expect(has("unavailable")).toBe(false);
    expect(draft()).toBe("rascunho");
  });

  it("a estação travada em outro lugar trava aqui na volta", async () => {
    body = session({ locked: true, operator: null });
    await comeBack();
    await settle();
    expect(has("page")).toBe(false);
    expect(has("lock")).toBe(true);
  });

  it("quem perdeu o acesso perde a página", async () => {
    body = session({ authorized: false });
    await comeBack();
    await settle();
    expect(has("page")).toBe(false);
  });

  it.each([401, 403])("a sessão recusada (%d) sai da tela e pede para entrar", async (refusal) => {
    status = refusal;
    body = { detail: "Entre de novo." };
    await comeBack();
    await settle();
    expect(has("page")).toBe(false);
    expect(has("login")).toBe(true);
  });

  it("a resposta que saiu antes de travar não reabre a tela", async () => {
    let release!: () => void;
    hold = new Promise<void>((done) => { release = done; });
    await comeBack();
    useNuxtData<OperatorSession>("operator-session").data.value = session({ locked: true, operator: null });
    release();
    await settle();
    expect(has("page")).toBe(false);
    expect(has("lock")).toBe(true);
  });
});

describe("a sessão que não pôde ser lida", () => {
  it("volta sozinha quando a rede volta, sem ninguém tocar", async () => {
    shell?.unmount();
    clearNuxtData("operator-session");
    status = 503;
    body = {};
    hold = Promise.resolve();
    shell = await mountSuspended(Shell);
    await settle();
    expect(has("unavailable")).toBe(true);

    status = 200;
    body = session();
    await comeBack("online");
    await settle();
    expect(has("page")).toBe(true);
    expect(has("unavailable")).toBe(false);
  });
});
