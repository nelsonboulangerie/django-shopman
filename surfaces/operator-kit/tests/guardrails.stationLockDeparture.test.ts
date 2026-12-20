import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

import { OPERATOR_KIT_SURFACES } from "./support/surfaceRegistry";

// #5552: o plugin da layer anota a geração do desbloqueio nas opções de todo pedido
// (`utils/requestDeparture.ts`), e a bandeira do cadeado a lê do próprio erro. Um caminho só
// perde a geração montando a recusa à mão: literal com o corpo (onde mora `station_locked`)
// e sem as opções do pedido. A trava o reprova em toda porta que ergue o cadeado; o certo é
// entregar o erro como veio, ou `refusalOf(ctx)`. Lê os ARQUIVOS, não a branch.

const kitDir = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const surfacesDir = resolve(kitDir, "..");

const GATES = [
  "flagIfStationLocked",
  "flagOperatorSessionRefusal",
  "flagMarketingSessionError",
  "operatorSessionOnError",
  "marketingSessionOnError",
];
const CALL = new RegExp(`\\b(?:${GATES.join("|")})\\(\\s*\\{`, "g");

function sourceFiles(dir: string): string[] {
  if (!existsSync(dir)) return [];
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) {
      return entry.name === "node_modules" || entry.name.startsWith(".") ? [] : sourceFiles(path);
    }
    return /\.(ts|vue)$/.test(entry.name) ? [path] : [];
  });
}

/** O literal que abre em `start` (um `{`), até a chave que o fecha. */
function literalAt(code: string, start: number): string {
  let depth = 0;
  for (let i = start; i < code.length; i++) {
    if (code[i] === "{") depth++;
    else if (code[i] === "}" && --depth === 0) return code.slice(start, i + 1);
  }
  return code.slice(start);
}

/** As linhas onde uma porta do cadeado recebe recusa montada à mão sem o pedido. */
export function departureLossProblems(source: string): number[] {
  const problems: number[] = [];
  for (const match of source.matchAll(CALL)) {
    const literal = literalAt(source, match.index + match[0].length - 1);
    if (/\b_?data\b/.test(literal) && !/\boptions\b/.test(literal)) {
      problems.push(source.slice(0, match.index).split("\n").length);
    }
  }
  return problems;
}

describe("toda porta que ergue o cadeado recebe a geração da saída do pedido (#5552)", () => {
  it("a trava reconhece o certo e o errado", () => {
    expect(departureLossProblems(`flagIfStationLocked({ status: 403, data: body });`)).toEqual([1]);
    expect(departureLossProblems(`flagOperatorSessionRefusal({ status, data: ctx.response._data });`)).toEqual([1]);
    expect(departureLossProblems(`operatorSessionOnError({ response: { status, _data } });`)).toEqual([1]);
    expect(departureLossProblems(`flagIfStationLocked(error); flagMarketingSessionError(refusalOf(ctx));`)).toEqual([]);
    expect(departureLossProblems(`flagIfStationLocked({ status, data, options: ctx.options });`)).toEqual([]);
    // Sem o corpo não há código `station_locked`: essa recusa nunca ergue o cadeado.
    expect(departureLossProblems(`operatorSessionOnError({ response: { status } });`)).toEqual([]);
  });

  it("o kit e os apps de operador entregam o erro como veio, ou `refusalOf(ctx)`", () => {
    const found: Record<string, number[]> = {};
    for (const dir of ["operator-kit", ...OPERATOR_KIT_SURFACES]) {
      for (const path of sourceFiles(join(surfacesDir, dir, "app"))) {
        const problems = departureLossProblems(readFileSync(path, "utf8"));
        if (problems.length) found[relative(surfacesDir, path)] = problems;
      }
    }
    expect(found).toEqual({});
  });
});
