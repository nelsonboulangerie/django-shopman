import { createHash } from "node:crypto";
import { mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

import { baselineOutsideFloor, contextFor, menuSelectsWithoutPending, scanRepo } from "./support/menuPending";

export { menuSelectsWithoutPending };
import { OPERATOR_KIT_SURFACES } from "./support/surfaceRegistry";

// Clique nunca inerte no item de menu (DEV-2026-303, #3629): o `NuxtDropdownMenu` é
// dado, o `onSelect` não passa pelo pendente do botão. O item precisa de `loading` e
// `disabled` ligados ao pendente e de `event.preventDefault()` no handler; a dívida
// medida em `tests/support/menuPendingBaseline.json` só encolhe. A varredura resolve
// composables e imports locais desde a correção da auditoria #4799 (DEV-2026-1052).

const kitDir = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const surfacesDir = resolve(kitDir, "..");
const BASELINE = join(kitDir, "tests/support/menuPendingBaseline.json");
const FLOOR = join(kitDir, "tests/support/menuPendingBaselineFloor.json");
const FLOOR_SHA256 = "df700313c0ea57f0914cba0d026a82e01fdc3ae9e4d1150b8b87b553cc0e1b25";

describe("clique nunca inerte no item de menu", () => {
  it("item async declara loading, disabled e preventDefault; a lista só encolhe", () => {
    expect(scanRepo(surfacesDir, ["operator-kit", ...OPERATOR_KIT_SURFACES])).toEqual(
      JSON.parse(readFileSync(BASELINE, "utf8")),
    );
  });

  it("o mapa não cresce sobre a base anterior: nenhuma dívida nova entra", () => {
    // O piso é o mapa medido em 11/12/2026 (36 arquivos, 51 handlers); a partir dele só encolhe.
    const baseline = JSON.parse(readFileSync(BASELINE, "utf8")) as Record<string, string[]>;
    const floor = JSON.parse(readFileSync(FLOOR, "utf8")) as Record<string, string[]>;
    expect(Object.keys(floor)).toHaveLength(36);
    expect(Object.values(floor).flat()).toHaveLength(51);
    expect(createHash("sha256").update(JSON.stringify(floor)).digest("hex")).toBe(FLOOR_SHA256);
    expect(baselineOutsideFloor(baseline, floor)).toEqual([]);
  });

  it("recusa trocar dívida antiga por dívida nova", () => {
    const floor = { "a.vue": ["refresh"], "b.vue": ["save"] };
    expect(baselineOutsideFloor({ "a.vue": [], "c.vue": ["refresh"] }, floor)).toEqual(["c.vue:refresh"]);
    expect(baselineOutsideFloor({ "a.vue": [], "b.vue": [] }, floor)).toEqual([]);
  });

  it("reconhece o item mudo, o incompleto e o que gira", () => {
    const script = "<script setup>async function refresh() {}</script>";
    const item = (value: string) => `${script}<template><NuxtDropdownMenu :items="[{ label: 'Atualizar', ${value} }]" /></template>`;
    const inline = "<script setup>const items = [{ label: 'x', onSelect: async () => { await $fetch('/x') } }]</script>";
    const method = "<script setup>const items = [{ label: 'x', async onSelect(event) { event.preventDefault(); await save() } }]</script>";
    const sync = "<script setup>const items = [{ label: 'x', onSelect: () => emit('x') }]</script>";
    const asksOnly = "<script setup>const confirmDiscard = useConfirm(); async function close() { if (!(await confirmDiscard({ title: 'x', description: 'y' }))) return; open.value = false }</script><template><NuxtDropdownMenu :items=\"[{ label: 'Fechar', onSelect: () => void close() }]\" /></template>";

    expect(menuSelectsWithoutPending(item("onSelect: () => void refresh()"))).toEqual(["refresh"]);
    expect(menuSelectsWithoutPending(item("loading: saving, onSelect: () => void refresh()"))).toEqual(["refresh"]);
    expect(menuSelectsWithoutPending(item("loading: false, disabled: saving, onSelect: async (event) => { event.preventDefault(); await $fetch('/x') }"))).toEqual(["inline"]);
    expect(menuSelectsWithoutPending(item("loading: saving, disabled: saving, onSelect: () => { void refresh() }"))).toEqual(["refresh"]);
    expect(menuSelectsWithoutPending(item("loading: saving, disabled: saving, onSelect: (event) => { event.preventDefault(); void refresh() }"))).toEqual([]);
    expect(menuSelectsWithoutPending(inline)).toEqual(["inline"]);
    expect(menuSelectsWithoutPending(method)).toEqual(["inline"]);
    expect(menuSelectsWithoutPending(sync)).toEqual([]);
    expect(menuSelectsWithoutPending(asksOnly)).toEqual([]);
  });

  it("enxerga o async que vem de composable e de import local", () => {
    const composable = "<script setup>const { refresh } = useCampaignHistory(); const items = [{ label: 'x', onSelect: () => void refresh() }]</script>";
    expect(menuSelectsWithoutPending(composable, { asyncNames: ["refresh"] })).toEqual(["refresh"]);

    const object = "<script setup>const seating = usePosSeating(); const items = [{ label: 'x', onSelect: () => void seating.save() }]</script>";
    expect(menuSelectsWithoutPending(object, { asyncObjects: { seating: ["save"] } })).toEqual(["save"]);

    const imported = "<script setup>import { refresh } from '~/utils/refresh'; const items = [{ label: 'x', onSelect: () => void refresh() }]</script>";
    expect(menuSelectsWithoutPending(imported, { asyncNames: ["refresh"] })).toEqual(["refresh"]);

    const withSignals = "<script setup>const { refresh } = useCampaignHistory(); const items = [{ label: 'x', loading: saving, disabled: saving, onSelect: (event) => { event.preventDefault(); void refresh() } }]</script>";
    expect(menuSelectsWithoutPending(withSignals, { asyncNames: ["refresh"] })).toEqual([]);
  });

  it("resolve o import local pelo contextFor, sem injetar o nome pronta", () => {
    const raiz = mkdtempSync(join(tmpdir(), "menu-pendente-"));
    try {
      mkdirSync(join(raiz, "app", "pages"), { recursive: true });
      mkdirSync(join(raiz, "app", "utils"), { recursive: true });
      writeFileSync(join(raiz, "app", "utils", "refresh.ts"), "export async function refresh() { await $fetch('/x'); }\n");
      const arquivo = join(raiz, "app", "pages", "index.vue");
      const imported = "<script setup>import { refresh } from '~/utils/refresh'; const items = [{ label: 'x', onSelect: () => void refresh() }]</script>";
      writeFileSync(arquivo, imported);
      const contexto = contextFor(imported, arquivo, raiz);
      expect([...(contexto.asyncNames ?? [])]).toContain("refresh");
      expect(menuSelectsWithoutPending(imported, contexto)).toEqual(["refresh"]);
    } finally {
      rmSync(raiz, { recursive: true, force: true });
    }
  });

  it("resolve o caso que motivou a frente em history.vue, no KDS e em seating.vue", () => {
    const historyFile = join(surfacesDir, "marketing-nuxt", "app/pages/history.vue");
    const history = readFileSync(historyFile, "utf8");
    expect(history).not.toContain("async");
    const historyContext = contextFor(history, historyFile, join(surfacesDir, "marketing-nuxt"));
    expect([...(historyContext.asyncNames ?? [])]).toContain("refresh");
    expect(menuSelectsWithoutPending(history, historyContext)).toContain("refresh");

    const kdsFile = join(surfacesDir, "kds-nuxt", "app/pages/[ref].vue");
    const kds = readFileSync(kdsFile, "utf8");
    const kdsContext = contextFor(kds, kdsFile, join(surfacesDir, "kds-nuxt"));
    expect([...(kdsContext.asyncNames ?? [])]).toContain("refresh");
    expect(menuSelectsWithoutPending(kds, kdsContext)).toContain("refresh");

    const seatingFile = join(surfacesDir, "pos-nuxt", "app/pages/settings/seating.vue");
    const seating = readFileSync(seatingFile, "utf8");
    const seatingContext = contextFor(seating, seatingFile, join(surfacesDir, "pos-nuxt"));
    expect(seatingContext.asyncObjects?.seating ?? []).toContain("save");
    expect(menuSelectsWithoutPending(seating, seatingContext)).toContain("save");
  });
});
