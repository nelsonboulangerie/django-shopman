import { afterEach, describe, expect, it } from "vitest";
import { mountSuspended } from "@nuxt/test-utils/runtime";
import PosOrderEntry from "~/components/PosOrderEntry.vue";

// Aceite (DEV-2026-1446): as etapas da encomenda são o stepper do kit, o mesmo do
// Fim do dia; nada de trilha desenhada à mão. Voltar ao Cliente não apaga o "pronta"
// das etapas já respondidas adiante, e a etapa fechada não abre.

const props = {
  issue: "fulfillment" as const,
  scheduleLabel: "Sábado, 10h às 10h30",
  scheduleWindow: "10h às 10h30",
  loading: false,
  fulfillmentOptions: [
    { ref: "pickup" as const, label: "Retirada", description: "No balcão da loja", requires_address: false },
    { ref: "delivery" as const, label: "Entrega", description: "No endereço do cliente", requires_address: true },
  ],
  chosenFulfillment: "" as const,
};

let mounted: Awaited<ReturnType<typeof mountSuspended>> | null = null;
afterEach(() => {
  mounted?.unmount();
  mounted = null;
});

describe("encomenda: as etapas no stepper do kit", () => {
  it("é o stepper do kit, com a pronta marcada mesmo depois da etapa da vez", async () => {
    mounted = await mountSuspended(PosOrderEntry, { props });
    const w = mounted;
    expect(w.find("[data-slot='stepper-shell'][data-order-steps]").exists(), "a trilha é o UiStepper do kit").toBe(true);
    const items = () => w.findAll("[data-order-steps] [data-slot='item']");
    const titles = () => items().map((item) => item.find("[data-slot='title']").text());
    expect(titles()).toEqual(["1. Cliente, pronta", "2. Data e horário, pronta", "3. Recebimento"]);
    expect(items()[2]!.attributes("aria-current")).toBe("true");

    // Volta ao Cliente pelo toque na etapa: a Data, já respondida, segue pronta adiante.
    await items()[0]!.find("[data-slot='trigger']").trigger("mousedown", { button: 0 });
    expect(w.find("[data-order-step='customer']").isVisible()).toBe(true);
    expect(items()[0]!.attributes("aria-current")).toBe("true");
    expect(items()[1]!.find("[data-slot='icon']").exists(), "a Data segue com o check").toBe(true);
    expect(items()[1]!.find("[data-slot='trigger']").classes()).toContain("bg-success");
  });
});
