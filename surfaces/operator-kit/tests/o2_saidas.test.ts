// O2 (Omotenashi-first, Constituição §0, ADR-053): o aviso de warning/error diz o que
// resolve, vive enquanto a causa viver, e o texto do erro de rede não chega ao operador.
// Aceite pendente (esquema §3.4): contra o `main`, o helper, a janela, a chave e o tipo
// não existem ou aceitam o aviso sem saída.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const fonteDoTipo = fileURLToPath(new URL("../app/presentation/screenState.ts", import.meta.url));

describe("O2: o erro nosso fala, o ruído técnico não", () => {
  it("ownErrorMessage só devolve a frase da casa", async () => {
    const modulo = (await import("../app/utils/httpError")) as {
      ownErrorMessage?: (error: unknown) => string;
    };
    expect(typeof modulo.ownErrorMessage).toBe("function");
    const own = new Error("A gravação anterior não terminou.");
    expect(modulo.ownErrorMessage!(own)).toBe("A gravação anterior não terminou.");
    expect(modulo.ownErrorMessage!(new TypeError("Failed to fetch"))).toBe("");
    expect(modulo.ownErrorMessage!(new DOMException("Timeout", "TimeoutError"))).toBe("");
    expect(modulo.ownErrorMessage!(new Error("Network request failed"))).toBe("");
    expect(modulo.ownErrorMessage!(new Error("ECONNRESET"))).toBe("");
    expect(modulo.ownErrorMessage!(new Error("Failed to fetch"))).toBe("");
    expect(modulo.ownErrorMessage!(new Error("Não deu para salvar."))).toBe("Não deu para salvar.");
    expect(modulo.ownErrorMessage!("texto solto")).toBe("");
    expect(modulo.ownErrorMessage!(null)).toBe("");
  });
});

describe("O2: a dispensa do aviso é temporária", () => {
  it("o aviso volta enquanto a causa durar, sem sair da fonte", async () => {
    const modulo = (await import("../app/presentation/screenState")) as {
      SCREEN_ALERT_DISMISS_MS?: number;
      screenAlertDismissed?: (dismissedAt: number | undefined, now: number) => boolean;
    };
    expect(typeof modulo.screenAlertDismissed).toBe("function");
    const janela = modulo.SCREEN_ALERT_DISMISS_MS!;
    expect(janela).toBeGreaterThan(0);
    const fechadoEm = 1_000_000;
    expect(modulo.screenAlertDismissed!(fechadoEm, fechadoEm + 1)).toBe(true);
    expect(modulo.screenAlertDismissed!(fechadoEm, fechadoEm + janela - 1)).toBe(true);
    expect(modulo.screenAlertDismissed!(fechadoEm, fechadoEm + janela)).toBe(false);
    expect(modulo.screenAlertDismissed!(undefined, fechadoEm)).toBe(false);
  });
});

describe("O2: a chave do aviso e a saída não são vazias", () => {
  it("a chave muda com a causa e a saída sem rótulo ou destino é inerte", async () => {
    const modulo = (await import("../app/presentation/screenState")) as {
      screenAlertKey?: (alert: { id?: string; title: string; description?: string }) => string;
      screenExitUsable?: (exit: { label: string; to?: string; onSelect?: (event: Event) => void }) => boolean;
    };
    expect(typeof modulo.screenAlertKey).toBe("function");
    expect(typeof modulo.screenExitUsable).toBe("function");
    const a = { id: "save", title: "Não deu para salvar", description: "" };
    const b = { id: "save", title: "A conexão caiu", description: "" };
    expect(modulo.screenAlertKey!(a)).not.toBe(modulo.screenAlertKey!(b));
    expect(modulo.screenExitUsable!({ label: "", to: "/x" })).toBe(false);
    expect(modulo.screenExitUsable!({ label: " ", to: "/orders" })).toBe(false);
    expect(modulo.screenExitUsable!({ label: "Abrir", to: "   " })).toBe(false);
    expect(modulo.screenExitUsable!({ label: "Detalhes", to: "" })).toBe(false);
    expect(modulo.screenExitUsable!({ label: "Abrir", to: "/x" })).toBe(true);
    expect(modulo.screenExitUsable!({ label: "Abrir", onSelect: () => {} })).toBe(true);
  });
});

describe("O2: o aviso sem gesto tem um motivo", () => {
  it("screenNoAction recusa a frase vazia e devolve o prefixo", async () => {
    const modulo = (await import("../app/presentation/screenState")) as {
      screenNoAction?: (reason: string) => string;
    };
    expect(typeof modulo.screenNoAction).toBe("function");
    expect(() => modulo.screenNoAction!("")).toThrow();
    expect(() => modulo.screenNoAction!("   ")).toThrow();
    expect(modulo.screenNoAction!("o prazo muda sozinho")).toBe("sem gesto: o prazo muda sozinho");
  });
});

describe("O2: o tipo do aviso exige a saída", () => {
  it("warning/error têm action ou noAction, e os dois não convivem", () => {
    const fonte = readFileSync(fonteDoTipo, "utf8");
    expect(fonte).toContain("action: OperatorScreenExit;");
    expect(fonte).toContain("noAction?: never;");
    expect(fonte).toContain("secondaryAction?: never;");
    expect(fonte).toContain("noAction: OperatorScreenNoAction;");
    expect(fonte).toContain("to: string;");
    expect(fonte).toContain("onSelect: (event: Event) => void;");
    expect(fonte).toContain("type OperatorScreenNoAction =");
  });
});
