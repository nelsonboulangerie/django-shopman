import { beforeEach, describe, expect, it, vi } from "vitest";
import { mockNuxtImport, registerEndpoint } from "@nuxt/test-utils/runtime";
import { getQuery } from "h3";
import { toast } from "vue-sonner";

// A tela aberta às 23h58 segue no dia dela depois da meia-noite: relê e fecha o dia que
// mostrou. O servidor de mentira responde como o de verdade: sem o dia, o do relógio.
vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), warning: vi.fn() } }));

const reload = vi.hoisted(() => vi.fn());
mockNuxtImport("reloadNuxtApp", () => reload);

let clockDay = "2026-12-27";
const closedDays = new Set<string>();
const reads: string[] = [];
registerEndpoint("/api/v1/backstage/closing/", (event) => {
  const day = String(getQuery(event).closing_date || clockDay);
  reads.push(day);
  return { closing: { today: day, items: [], already_closed: closedDays.has(day) } };
});

function refusal(code: string, detail: string) {
  return Object.assign(new Error(detail), { statusCode: 409, data: { detail, error: { code, message: detail } } });
}

describe("o fechamento que atravessa a meia-noite", () => {
  beforeEach(() => {
    clockDay = "2026-12-27";
    closedDays.clear();
    reads.length = 0;
    clearNuxtData("day-closing");
    vi.mocked(toast.error).mockClear();
    vi.mocked(toast.success).mockClear();
  });

  it("a produção aberta recusa, a tela relê, e a segunda tentativa ainda é do dia contado", async () => {
    const call = vi.fn()
      .mockRejectedValueOnce(refusal("pending_production", "Há produção aberta."))
      .mockImplementationOnce(async () => { closedDays.add("2026-12-27"); return { ok: true }; });
    const day = await useDayClosing({ action: { call } });
    clockDay = "2026-12-28";

    expect(await day.submit({ PAO: "2" })).toBe(false);
    expect(day.closing.value?.today).toBe("2026-12-27");
    expect(await day.submit({ PAO: "2" }, { reason: "fica para amanhã", manager_approval: {} })).toBe(true);

    expect(call.mock.calls.map(([, opts]) => opts.body.closing_date)).toEqual(["2026-12-27", "2026-12-27"]);
    expect(day.closing.value).toMatchObject({ today: "2026-12-27", already_closed: true });
    expect(reads).toEqual(["2026-12-27", "2026-12-27", "2026-12-27"]);
  });

  it("o dia que não fecha mais fica na tela, com a frase do servidor e o botão que atualiza", async () => {
    const phrase = "O dia 27/12 não pode ser fechado agora. O dia aberto é 29/12: atualize a tela e conte de novo.";
    const day = await useDayClosing({ action: { call: vi.fn().mockRejectedValue(refusal("closing_day_refused", phrase)) } });

    expect(await day.submit({ PAO: "2" })).toBe(false);
    const [message, options] = vi.mocked(toast.error).mock.calls[0]!;
    expect(message).toBe(phrase);
    expect(options).toMatchObject({ duration: Infinity });
    const action = options!.action as unknown as { label: string; onClick: () => void };
    expect(action.label).toBe("Atualizar a tela");
    action.onClick();
    expect(reload).toHaveBeenCalledOnce();
    expect(toast.success).not.toHaveBeenCalled();
    expect(reads).toEqual(["2026-12-27"]);
  });
});
