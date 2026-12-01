import { describe, expect, it } from "vitest";

import { appScopedKey } from "../app/utils/appScopedKey";

describe("chave presa ao app (ADR-052 §3)", () => {
  it("na raiz (o subdomínio de hoje) a chave fica como sempre foi", () => {
    expect(appScopedKey("k")).toBe("k");
    expect(appScopedKey("k", "/")).toBe("k");
    expect(appScopedKey("k", "")).toBe("k");
  });

  it("sob um caminho da suíte, cada app tem a sua", () => {
    expect(appScopedKey("k", "/pdv/")).toBe("k@/pdv/");
    expect(appScopedKey("k", "/central/")).not.toBe(appScopedKey("k", "/pdv/"));
  });

});
