// DEV-2026-1494: o aviso sem gesto mostrava a declaração da revisão na tela de quem opera
// ("... sem gesto: fechar o caixa é da gerência"). O cabeçalho desenha título e descrição;
// o `noAction` fica no código.
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, describe, expect, it } from "vitest";
import OperatorPageHeader from "../../app/components/OperatorPageHeader.vue";
import { screenNoAction, type OperatorScreenAlert } from "../../app/presentation/screenState";

let mounted: Awaited<ReturnType<typeof mountSuspended>> | null = null;
afterEach(() => {
  mounted?.unmount();
  mounted = null;
  document.body.innerHTML = "";
});

async function shownText(alert: OperatorScreenAlert): Promise<string> {
  mounted = await mountSuspended(OperatorPageHeader, {
    attachTo: document.body,
    props: { title: "Caixa", search: false, inbox: false, alerts: [alert] },
  });
  const band = document.querySelector("[data-page-header-alert]");
  expect(band).not.toBeNull();
  return (band?.textContent ?? "").replace(/\s+/g, " ").trim();
}

describe("OperatorPageHeader: o aviso sem gesto fala a língua de quem opera", () => {
  it("a descrição chega inteira, sem a declaração da revisão", async () => {
    const description =
      "As vendas de hoje estão entrando no caixa de ontem. Dá para seguir vendendo; chame a gerência para contar a gaveta e fechar esse caixa.";
    const text = await shownText({
      id: "stale",
      color: "warning",
      title: "O caixa de ontem ainda está aberto.",
      description,
      noAction: screenNoAction("fechar o caixa é da gerência"),
    });
    expect(text).toContain(description);
    expect(text).not.toMatch(/sem gesto/i);
    expect(text).not.toContain("fechar o caixa é da gerência");
  });

  it("sem descrição, o aviso mostra só o título", async () => {
    const text = await shownText({
      id: "shared",
      color: "warning",
      title: "Há 2 dispositivos neste balcão, na mesma gaveta.",
      noAction: screenNoAction("a informação é do balcão"),
    });
    expect(text).toContain("Há 2 dispositivos neste balcão, na mesma gaveta.");
    expect(text).not.toMatch(/sem gesto/i);
    expect(text).not.toContain("a informação é do balcão");
  });
});
