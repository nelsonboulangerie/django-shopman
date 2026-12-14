import { describe, expect, it, vi } from "vitest";
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { mount } from "@vue/test-utils";

import KdsTicketCard from "../../app/components/KdsTicketCard.vue";
import { useLongPress } from "../../app/composables/useLongPress";
import type { KDSDensity } from "../../app/presentation/board";
import type { KDSTicketProjection } from "../../app/types/kds";
import { nuxtUiStubs } from "../support/nuxtUi";

// "Entrega", "Retirada" e "Pix não confirmado." no card da Cozinha (#2608, item 5; #5069):
// medidos em 13 px na prévia de 17/11, fora da escala do card. O `op-label` fixo ficava
// menor que as notas no card padrão e não crescia na densidade Ampla. Os dois textos
// seguem a escala do card (`note`: 12, 14 e 16 px em Compacta, Padrão e Ampla), a mesma
// das notas do pedido e da caixa do que mudou.

vi.stubGlobal("computed", computed);
vi.stubGlobal("ref", ref);
vi.stubGlobal("watch", watch);
vi.stubGlobal("nextTick", nextTick);
vi.stubGlobal("onBeforeUnmount", onBeforeUnmount);
vi.stubGlobal("useLongPress", useLongPress);

function ticket(over: Partial<KDSTicketProjection> = {}): KDSTicketProjection {
  return {
    pk: 1,
    order_ref: "WEB-20260625-0007",
    channel_icon: "language",
    customer_name: "Ana",
    fulfillment_icon: "local_shipping",
    created_at_display: "08:00",
    elapsed_seconds: 90,
    target_seconds: 600,
    timer_class: "timer-ok",
    items: [{ sku: "A", name: "Pão na Chapa", qty: 2, notes: "", stock_warning: "" }],
    status: "in_progress",
    previous_tab_ref: "",
    status_label: "",
    is_cancelled: false,
    cancelled_at_display: "",
    completed_at_display: "",
    kitchen_note: "",
    customer_note: "",
    test_order_label: "",
    finish_block_label: "Pix não confirmado",
    finish_block_reason: "Pode adiantar; o botão Pronto libera quando o pagamento entrar.",
    volumes: 0,
    volumes_order_ref: "",
    volumes_revision: "",
    started_by: "",
    started_at_display: "",
    is_preorder: false,
    due_time_display: "",
    due_clock_display: "",
    due_in_seconds: null,
    seen: false,
    changes: [],
    change_ticket_pks: [],
    ...over,
  };
}

const stubs = { Icon: true, OperatorTimedButton: true, ...nuxtUiStubs };

function card(density: KDSDensity) {
  return mount(KdsTicketCard, { props: { ticket: ticket(), density }, global: { stubs } });
}

/** A classe de tamanho de texto que vale para o elemento, subindo até o card. */
function textSize(element: Element | null): string {
  for (let node = element; node; node = node.parentElement) {
    const classes = [...node.classList];
    if (classes.includes("op-label")) return "op-label";
    const size = classes.find((name) => /^text-(xs|sm|base|lg|xl)$/.test(name));
    if (size) return size;
    if (node.tagName === "ARTICLE") break;
  }
  return "";
}

const NOTE: Record<KDSDensity, string> = { compact: "text-xs", cozy: "text-sm", roomy: "text-base" };

describe("KdsTicketCard: Entrega, Retirada e o motivo do bloqueio seguem a escala do card", () => {
  for (const density of ["compact", "cozy", "roomy"] as const) {
    it(`densidade ${density}: a linha de baixo do código usa ${NOTE[density]}`, () => {
      const w = card(density);
      const overline = w.get("[data-kds-overline]");
      expect(overline.text()).toBe("Entrega");
      expect(textSize(overline.element)).toBe(NOTE[density]);
    });

    it(`densidade ${density}: "Pix não confirmado." usa ${NOTE[density]}`, () => {
      const w = card(density);
      const block = w.get("[data-kds-finish-block]");
      const label = block.findAll("b").find((b) => b.text() === "Pix não confirmado.");
      expect(label, "o rótulo do bloqueio sumiu do card").toBeTruthy();
      expect(textSize(label!.element)).toBe(NOTE[density]);
    });
  }

  it("a escala cresce com a densidade: Ampla lê maior que Padrão, que lê maior que Compacta", () => {
    const sizes = (["compact", "cozy", "roomy"] as const).map((density) =>
      textSize(card(density).get("[data-kds-overline]").element),
    );
    expect(sizes).toEqual(["text-xs", "text-sm", "text-base"]);
  });
});
