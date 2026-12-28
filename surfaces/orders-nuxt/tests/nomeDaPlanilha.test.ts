// A planilha exportada à noite saía com a data de amanhã: o nome vinha de `toISOString`, que é
// UTC, e Londrina está três horas atrás. O nome leva o dia e a hora da casa.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const names = Object.values(
  import.meta.glob<{ exportFileName: (base: string, now: Date, options?: { time?: boolean }) => string }>(
    "../app/presentation/exportName.ts",
    { eager: true },
  ),
)[0];

describe("nome da planilha exportada", () => {
  const night = new Date("2026-12-29T01:15:00Z"); // 28/12, 22h15 em Londrina

  it("leva o dia e a hora da casa, mesmo depois das 21h", () => {
    expect(names, "o nome da planilha sai de `toISOString`").toBeDefined();
    expect(names!.exportFileName("clientes", night)).toBe("clientes-2026-12-28.csv");
    expect(names!.exportFileName("pedidos", night, { time: true })).toBe("pedidos-2026-12-28-22h15.csv");
    expect(names!.exportFileName("pedidos", new Date("2026-12-28T03:05:00Z"), { time: true })).toBe(
      "pedidos-2026-12-28-00h05.csv",
    );
  });

  it.each(["pages/index.vue", "pages/catalog.vue", "pages/customers/index.vue"])(
    "%s usa a mesma conta",
    (file) => {
      const page = readFileSync(new URL(`../app/${file}`, import.meta.url), "utf8");
      expect(page).toContain("exportFileName(");
      expect(page).not.toContain("toISOString()");
    },
  );
});
