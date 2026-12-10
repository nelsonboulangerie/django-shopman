import { mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, describe, expect, it, vi } from "vitest";
import { nextTick } from "vue";
import OperatorScreenState from "../../app/components/OperatorScreenState.vue";
let mounted: Awaited<ReturnType<typeof mountSuspended>> | null = null;
afterEach(() => {
  mounted?.unmount();
  mounted = null;
  document.body.innerHTML = "";
});
const raiz = () => document.querySelector<HTMLElement>("[data-operator-screen-state]")!;
const retry = (element: HTMLElement) =>
  [...element.querySelectorAll("button")].find((button) =>
    button.textContent?.includes("Tentar de novo"),
  );
describe("OperatorScreenState: a saída é obrigatória e funciona", () => {
  it("erro sem @retry não desenha um Tentar de novo inerte", async () => {
    mounted = await mountSuspended(OperatorScreenState, {
      attachTo: document.body,
      props: { state: "error", what: "as entregas" },
    });
    expect(raiz().getAttribute("data-operator-screen-state")).toBe("error");
    expect(retry(raiz())).toBeUndefined();
  });
  it("erro com @retry desenha o botão e emite", async () => {
    const onRetry = vi.fn();
    mounted = await mountSuspended(OperatorScreenState, {
      attachTo: document.body,
      props: { state: "error", what: "as entregas" },
      attrs: { onRetry },
    });
    const botao = retry(raiz())!;
    expect(botao).toBeDefined();
    botao.click();
    await nextTick();
    expect(onRetry).toHaveBeenCalledTimes(1);
  });
  it("vazio com exit desenha a saída", async () => {
    mounted = await mountSuspended(OperatorScreenState, {
      attachTo: document.body,
      props: {
        state: "empty",
        title: "Nenhuma estação cadastrada",
        exit: { label: "Abrir o Admin", to: "/admin/" },
      },
    });
    expect(raiz().textContent).toContain("Nenhuma estação cadastrada");
    const link = raiz().querySelector<HTMLAnchorElement>('a[href="/admin/"]');
    expect(link?.textContent).toContain("Abrir o Admin");
  });
  it("sem permissão com exit desenha a saída", async () => {
    mounted = await mountSuspended(OperatorScreenState, {
      attachTo: document.body,
      props: {
        state: "forbidden",
        what: "o Catálogo",
        exit: { label: "Voltar aos pedidos", to: "/" },
      },
    });
    expect(raiz().textContent).toContain("Sua conta não abre o Catálogo");
    const link = raiz().querySelector<HTMLAnchorElement>('a[href="/"]');
    expect(link?.textContent).toContain("Voltar aos pedidos");
  });
  it("vazio com calm declara que não há gesto e diz por quê", async () => {
    mounted = await mountSuspended(OperatorScreenState, {
      attachTo: document.body,
      props: {
        state: "empty",
        title: "Nenhum movimento no salão",
        calm: "O histórico aparece quando o salão tem movimento.",
      },
    });
    expect(raiz().hasAttribute("data-screen-state-calm")).toBe(true);
    expect(raiz().textContent).toContain("O histórico aparece quando o salão tem movimento.");
    expect(retry(raiz())).toBeUndefined();
  });
});
