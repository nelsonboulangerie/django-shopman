import { nextTick, ref } from "vue";
import { beforeEach, describe, expect, it } from "vitest";
import { installNuxtGlobals } from "../../../operator-kit/tests/support/composableEnv";
import { allocateColdWeighingProjection, useWeighing } from "~/composables/useWeighing";

const env = installNuxtGlobals();

describe("useWeighing", () => {
  beforeEach(() => env.reset());

  it("derives tickets + date display", () => {
    env.fetchData.value = {
      weighing: { selected_date: "2026-07-06", selected_date_display: "domingo", tickets: [{ code: "D06" }, { code: "D07" }] },
    };
    const { tickets, dateDisplay } = useWeighing(ref("2026-07-06"));
    expect(tickets.value).toHaveLength(2);
    expect(dateDisplay.value).toBe("domingo");
  });

  it("degrades to empty when the payload is null", () => {
    env.fetchData.value = null;
    const { tickets, dateDisplay } = useWeighing(ref("2026-07-06"));
    expect(tickets.value).toEqual([]);
    expect(dateDisplay.value).toBe("");
  });

  it("as linhas da balança são a ficha que o servidor mandou, sem variante da tela", () => {
    const ticket = {
      ticket_ref: "prep-a",
      recipe_ref: "massa",
      output_sku: "MASSA",
      ingredients: [
        { sku: "FARINHA", name: "Farinha", target_display: "1000 g", quantity_display: "1 kg", annotation: "" },
      ],
    };
    env.fetchData.value = { weighing: { selected_date_display: "segunda", tickets: [ticket] } };
    const weighing = useWeighing(ref("2026-07-06"));

    expect(weighing.rowsFor(ticket as never).map((row) => [row.target, row.quantity])).toEqual([
      ["1000\u00a0g", "1 kg"],
    ]);
    expect(weighing).not.toHaveProperty("setOldDough");
  });

  it("allocates a cold revision once through its projected POST action", async () => {
    const cold = {
      selected_date: "2026-07-06",
      selected_date_display: "segunda",
      selected_position_ref: "",
      selected_base_recipe: "",
      codes_ready: false,
      tickets: [{ recipe_ref: "massa", blind_code: "" }],
      generated_at: "2026-07-06T09:00:00Z",
      source_revision: "sha256:cold:weighing:2026-07-06:user:1",
      fresh_until: "2026-07-06T09:01:30Z",
      contract_version: 1,
      actions: [
        {
          ref: "allocate_blind_codes:2026-07-06::",
          kind: "allocate_blind_codes",
          enabled: true,
          href: "/api/v1/backstage/production/weighing/blind-codes/",
          proof: "signed-proof",
        },
      ],
    };
    env.fetchMock.mockResolvedValue({
      weighing: { ...cold, codes_ready: true },
    });

    const attempts = new Set<string>();
    const ready = await allocateColdWeighingProjection(cold, attempts);
    await allocateColdWeighingProjection(cold, attempts);

    expect(ready?.weighing.codes_ready).toBe(true);
    expect(env.fetchMock).toHaveBeenCalledWith(
      "/api/v1/backstage/production/weighing/blind-codes/",
      expect.objectContaining({ method: "POST" }),
    );
    expect(env.fetchMock).toHaveBeenCalledTimes(1);
  });
});

// #3671 (resto do WP-F15): com o Django parado a releitura falha e o `useFetch` zera o dado;
// a pesagem guarda a última leitura boa do dia que mostra, como o quadro.
describe("useWeighing: dado velho visível (#3671)", () => {
  beforeEach(() => env.reset());

  const payload = (date: string) => ({
    weighing: { selected_date: date, selected_date_display: `dia ${date}`, tickets: [{ code: "D06" }] },
  });
  const fetched = () => env.useFetchMock.mock.results[0]!.value.data as { value: unknown };

  it("a releitura que falha deixa a última leitura boa, com a data da etiqueta", async () => {
    env.fetchData.value = payload("2026-07-06");
    const { tickets, dateDisplay, projection } = useWeighing(ref("2026-07-06"));
    fetched().value = null;
    await nextTick();
    expect(tickets.value).toHaveLength(1);
    expect(dateDisplay.value).toBe("dia 2026-07-06");
    expect(projection.value?.selected_date).toBe("2026-07-06");
  });

  it("trocar de dia descarta a guarda, e a leitura de outro dia não é a exibida", async () => {
    env.fetchData.value = payload("2026-07-06");
    const date = ref("2026-07-06");
    const { tickets } = useWeighing(date);
    date.value = "2026-07-07";
    await nextTick();
    // O `useFetch` ainda traz a leitura de 06/07 enquanto a de 07/07 não chega.
    expect(tickets.value).toEqual([]);
    fetched().value = null;
    await nextTick();
    expect(tickets.value).toEqual([]);
  });

  it("sem leitura nenhuma, a projeção segue nula", () => {
    env.fetchData.value = null;
    const { projection, tickets } = useWeighing(ref("2026-07-06"));
    expect(projection.value).toBeNull();
    expect(tickets.value).toEqual([]);
  });
});
