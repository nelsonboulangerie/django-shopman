import { mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, describe, expect, it } from "vitest";
import { defineComponent, h, nextTick, ref, type ComponentPublicInstance } from "vue";
import { NuxtCheckbox } from "#components";

import OperatorTable from "../../app/components/OperatorTable.vue";

// #5179 (DEV-2026-1201): no Catálogo do Gestor a 375 px, "Selecionar todas" levava 122 a
// 144 ms até o sinal (sonda de clique, runs 49418893144, 49419346786 e 49419761268). As
// células da matriz já não redesenhavam (#5182); o que sobrava era a caixa de cada linha.
// Com o `NuxtCheckbox`, marcar uma caixa redesenha e monta oito componentes (a caixa, a
// raiz do reka-ui, o indicador, o `Presence` duas vezes, o ícone): 131 linhas viravam mais
// de mil desenhos. Conta-se cada componente desenhado (montado ou redesenhado) dentro das
// caixas das linhas: a caixa de uma linha é um desenho, e marcar todas não monta nada.

interface Item {
  ref: string;
  name: string;
}

const items: Item[] = Array.from({ length: 12 }, (_, index) => ({ ref: `R${index}`, name: `Item ${index}` }));
const columns = [
  { accessorKey: "ref", header: "Ref" },
  { accessorKey: "name", header: "Nome" },
];

let mounted: Awaited<ReturnType<typeof mountSuspended>> | null = null;

afterEach(() => {
  mounted?.unmount();
  mounted = null;
  document.body.innerHTML = "";
});

/** A caixa da linha onde o componente desenhou, ou `null` fora dela (cabeçalho, tabela). */
function rowBox(instance: ComponentPublicInstance): Element | null {
  const node = instance.$el as Node | null;
  const element = node?.nodeType === 1 ? (node as Element) : (node?.parentElement ?? null);
  const cell = element?.closest("tbody td");
  return cell?.querySelector("[data-operator-table-select]") ? cell : null;
}

async function selectionTable() {
  const drawn = { mounted: 0, updated: 0, perRow: new Map<Element, number>() };
  let counting = false;
  const count = (kind: "mounted" | "updated") =>
    function (this: ComponentPublicInstance) {
      if (!counting) return;
      const cell = rowBox(this);
      if (!cell) return;
      drawn[kind] += 1;
      drawn.perRow.set(cell, (drawn.perRow.get(cell) ?? 0) + 1);
    };
  const selection = ref<Record<string, boolean>>({});
  const Host = defineComponent({
    setup: () => () =>
      h(OperatorTable as never, {
        data: items,
        columns,
        rowKey: (row: Item) => row.ref,
        rowLabel: (row: Item) => `o item ${row.ref}`,
        caption: "Itens",
        selectable: true,
        rowSelection: selection.value,
        "onUpdate:rowSelection": (next: Record<string, boolean>) => (selection.value = next),
      }),
  });
  mounted = await mountSuspended(Host, {
    attachTo: document.body,
    global: { mixins: [{ mounted: count("mounted"), updated: count("updated") }] },
  });
  const settle = async () => {
    for (let tick = 0; tick < 4; tick += 1) await nextTick();
  };
  return {
    drawn,
    selection,
    async tap(selector: string) {
      drawn.mounted = 0;
      drawn.updated = 0;
      drawn.perRow.clear();
      counting = true;
      document.querySelector<HTMLElement>(selector)!.click();
      await settle();
      counting = false;
    },
  };
}

describe("a caixa de cada linha do OperatorTable", () => {
  it("marcar todas desenha uma vez a caixa de cada linha e não monta nada", async () => {
    const { drawn, selection, tap } = await selectionTable();
    await tap("[data-operator-table-select-all]");
    expect(Object.keys(selection.value)).toHaveLength(items.length);
    expect(document.querySelectorAll("tbody [data-operator-table-select][aria-checked='true']")).toHaveLength(
      items.length,
    );
    expect(drawn.mounted).toBe(0);
    expect(drawn.updated).toBe(items.length);
    expect([...drawn.perRow.values()]).toEqual(items.map(() => 1));
  });

  it("marcar uma linha desenha só a caixa dela", async () => {
    const { drawn, selection, tap } = await selectionTable();
    await tap("[data-operator-table-select][aria-label='Selecionar o item R3']");
    expect(selection.value).toEqual({ R3: true });
    expect(drawn).toMatchObject({ mounted: 0, updated: 1 });
  });

  it("tem o mesmo HTML do NuxtCheckbox, marcada e desmarcada (a aparência não muda)", async () => {
    // O que o NuxtCheckbox não desenha desmarcado (o indicador), a caixa da linha guarda
    // montado e escondido: fora isso, os mesmos elementos, classes, atributos e texto. A
    // forma sai da árvore do DOM (elemento, atributos em ordem, filhos e texto), sem o `id`
    // gerado e sem a marca da tabela.
    const shape = (node: Node): string => {
      if (node.nodeType === Node.TEXT_NODE) return (node.textContent ?? "").trim();
      if (node.nodeType !== Node.ELEMENT_NODE) return "";
      const element = node as HTMLElement;
      if (element.style.display === "none") return "";
      const attributes = [...element.attributes]
        .filter((attribute) => attribute.name !== "id" && attribute.name !== "data-operator-table-select")
        .map((attribute) => `${attribute.name}=${JSON.stringify(attribute.value)}`)
        .sort()
        .join(" ");
      const children = [...element.childNodes].map(shape).join("");
      return `<${element.tagName.toLowerCase()} ${attributes}>${children}</${element.tagName.toLowerCase()}>`;
    };
    const { selection } = await selectionTable();
    selection.value = { R1: true };
    await nextTick();
    const box = (ref: string) =>
      document.querySelector(`tbody [data-operator-table-select][aria-label='Selecionar o item ${ref}']`)!
        .closest("[data-slot=root]")!;
    for (const [ref, checked] of [["R0", false], ["R1", true]] as const) {
      const nuxt = await mountSuspended(NuxtCheckbox as never, {
        props: { modelValue: checked, "aria-label": `Selecionar o item ${ref}` },
      });
      expect(shape(box(ref))).toBe(shape(nuxt.element as Element));
      nuxt.unmount();
    }
  });
});
