import { mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h, nextTick, ref } from "vue";

import OperatorTable from "../../app/components/OperatorTable.vue";

// O3 (Constituição §0, ADR-053): o erro da tabela só oferece o "Tentar de novo" que existe.
// A tabela repassava um `@retry` sempre, então o estado de erro dentro dela desenhava um
// botão que não fazia nada quando a tela não escutava o evento. O teste monta a tabela sem
// listener (o botão não pode aparecer) e com listener (o botão aparece e emite).

interface Order {
  ref: string;
}

const orders: Order[] = [{ ref: "H58" }];
const columns = [{ accessorKey: "ref", header: "Pedido" }];

let mounted: Awaited<ReturnType<typeof mountSuspended>> | null = null;

afterEach(() => {
  mounted?.unmount();
  mounted = null;
  document.body.innerHTML = "";
});

const retry = () =>
  [...document.querySelectorAll("button")].find((button) =>
    button.textContent?.includes("Tentar de novo"),
  );

async function mountTable(attrs: Record<string, unknown> = {}, retryable = false) {
  mounted = await mountSuspended(OperatorTable as never, {
    attachTo: document.body,
    props: {
      data: orders,
      columns,
      rowKey: (row: Order) => row.ref,
      caption: "Pedidos",
      error: true,
      what: "os pedidos",
      retryable,
    },
    attrs,
  });
  await nextTick();
}

describe("OperatorTable: o erro só oferece o retry que existe", () => {
  it("sem listener do pai, o erro não desenha botão inerte", async () => {
    await mountTable();
    expect(retry()).toBeUndefined();
  });

  it("com listener do pai, desenha e emite", async () => {
    const onRetry = vi.fn();
    await mountTable({ onRetry }, true);
    const button = retry()!;
    expect(button).toBeDefined();
    button.click();
    await nextTick();
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("retirar só o listener tira o botão sem remontar", async () => {
    const enabled = ref(true);
    const onRetry = vi.fn();
    const Host = defineComponent({
      setup() {
        return () =>
          h(OperatorTable as never, {
            data: orders,
            columns,
            rowKey: (row: Order) => row.ref,
            caption: "Pedidos",
            error: true,
            what: "os pedidos",
            retryable: true,
            onRetry: enabled.value ? onRetry : undefined,
          });
      },
    });
    mounted = await mountSuspended(Host, { attachTo: document.body });
    await nextTick();
    expect(retry()).toBeDefined();
    enabled.value = false;
    await nextTick();
    await nextTick();
    expect(retry()).toBeUndefined();
    enabled.value = true;
    await nextTick();
    await nextTick();
    expect(retry()).toBeDefined();
  });
});
