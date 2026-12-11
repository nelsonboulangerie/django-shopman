import { describe, expect, it } from "vitest";

import { menuSelectsWithoutPending } from "./guardrails.pendingAction.menuSelect.test";

// O caso que motivou a #4799: a varredura só reconhecia `async function` do mesmo
// arquivo. A fixture traz o `refresh` de um composable, que não tem a palavra `async`
// no arquivo da tela; no main de antes a varredura devolve [] e a asserção falha.

describe("a varredura do menu enxerga o async de composable", () => {
  const item = (value: string) =>
    `<script setup>const { refresh } = useCampaignHistory(); const items = [{ label: 'x', ${value} }]</script>`;

  it("marca o refresh do composable sem os três sinais", () => {
    expect(menuSelectsWithoutPending(item("onSelect: () => void refresh()"), { asyncNames: ["refresh"] })).toEqual(["refresh"]);
  });

  it("passa com loading, disabled e preventDefault", () => {
    expect(menuSelectsWithoutPending(
      item("loading: saving, disabled: saving, onSelect: (event) => { event.preventDefault(); void refresh() }"),
      { asyncNames: ["refresh"] },
    )).toEqual([]);
  });

  it("marca o refresh do useAsyncData", () => {
    const source = "<script setup>const { refresh } = useAsyncData('x', () => $fetch('/x')); const items = [{ label: 'x', onSelect: () => void refresh() }]</script>";
    expect(menuSelectsWithoutPending(source, { asyncNames: ["refresh"] })).toEqual(["refresh"]);
  });

  it("marca o método de objeto vindo de composable", () => {
    const source = "<script setup>const seating = usePosSeating(); const items = [{ label: 'x', onSelect: () => void seating.save() }]</script>";
    expect(menuSelectsWithoutPending(source, { asyncObjects: { seating: ["save"] } })).toEqual(["save"]);
  });
});
