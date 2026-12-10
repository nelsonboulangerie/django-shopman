import { mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, describe, expect, it, vi } from "vitest";
import { nextTick } from "vue";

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

  it("reage quando o pai muda o retryable depois da montagem", async () => {
    const onRetry = vi.fn();
    await mountTable({ onRetry });
    expect(retry()).toBeUndefined();
    await mounted!.setProps({ retryable: true });
    await nextTick();
    expect(retry()).toBeDefined();
    await mounted!.setProps({ retryable: false });
    await nextTick();
    expect(retry()).toBeUndefined();
  });
});
