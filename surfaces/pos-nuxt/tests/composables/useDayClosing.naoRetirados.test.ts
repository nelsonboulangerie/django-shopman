import { beforeEach, describe, expect, it, vi } from "vitest";
import { mockNuxtImport, registerEndpoint } from "@nuxt/test-utils/runtime";
import { getQuery } from "h3";
import { toast } from "vue-sonner";

// A tela de ontem aberta até hoje encerra os não retirados do dia DELA, e não do de agora.
vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), warning: vi.fn() } }));

const reload = vi.hoisted(() => vi.fn());
mockNuxtImport("reloadNuxtApp", () => reload);

let clockDay = "2026-12-27";
const PHRASE = "Atualize a tela antes de encerrar os pedidos não retirados.";
const RELEASE = { orders: [{ ref: "P-1", revision: "r1" }], manager_approval: { username: "ana", pin: "0000" } };
registerEndpoint("/api/v1/backstage/closing/", (event) => ({
  closing: { today: String(getQuery(event).closing_date || clockDay), items: [], already_closed: false },
}));

describe("encerrar os não retirados depois da meia-noite", () => {
  beforeEach(() => {
    clockDay = "2026-12-27";
    clearNuxtData("day-closing");
    vi.mocked(toast.error).mockClear();
    vi.mocked(toast.warning).mockClear();
  });

  it("o gesto leva o dia que a tela mostrou", async () => {
    const call = vi.fn().mockResolvedValue({ orders: ["P-1"] });
    const day = await useDayClosing({ action: { call } });
    clockDay = "2026-12-28";

    expect(await day.resolveNotPickedUp(RELEASE)).toBe(true);
    expect(call.mock.calls[0]![1].body).toEqual({ ...RELEASE, closing_date: "2026-12-27" });
  });

  it("o dia que não vale mais fica na tela, com o botão que atualiza", async () => {
    const refusal = Object.assign(new Error(PHRASE), {
      statusCode: 409,
      data: { detail: PHRASE, error: { code: "closing_day_refused", message: PHRASE } },
    });
    const day = await useDayClosing({ action: { call: vi.fn().mockRejectedValue(refusal) } });

    expect(await day.resolveNotPickedUp(RELEASE)).toBe(false);
    const [message, options] = vi.mocked(toast.error).mock.calls[0]!;
    expect(message).toBe(PHRASE);
    const action = options!.action as unknown as { label: string; onClick: () => void };
    expect(action.label).toBe("Atualizar a tela");
    action.onClick();
    expect(reload).toHaveBeenCalledOnce();
    expect(toast.warning).not.toHaveBeenCalled();
  });
});
