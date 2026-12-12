import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";

// A varredura do item de menu assíncrono (DEV-2026-303, #3629).
//
// O `NuxtDropdownMenu` é dado: o `onSelect` não passa pelo botão, então o item que
// espera a rede fecha o menu e fica mudo. A trava exige `loading` e `disabled` ligados
// ao pendente e `event.preventDefault()` no handler.
//
// A varredura nasceu dentro do teste. A auditoria #4799 mostrou que ela só enxergava
// `async function` declarada no mesmo arquivo e deixava passar o caso que motivou a
// frente: `history.vue` tira o `refresh` de `useCampaignHistory()`. Por isso a função
// mora aqui, com um resolvedor de composables e imports locais, e o teste da layer
// apenas a chama. Limite declarado: uma função async de pacote externo, passada por
// referência (`onSelect: goToReview`) ou devolvida por composable que não resolve fica
// fora do alcance; a revisão humana fecha isso. Também fica fora a função que devolve Promise
// sem `async`/`await` (por exemplo `refresh: () => $fetch(...)`).

export interface MenuPendingContext {
  /** Nomes locais que vêm de composable ou import local e são assíncronos. */
  asyncNames?: Iterable<string>;
  /** Objetos locais (ex.: `const seating = usePosSeating()`) e seus métodos async. */
  asyncObjects?: Record<string, Iterable<string>>;
}

interface ComposableModule {
  file: string;
  source: string;
  localAsync: Set<string>;
  dependencies: Map<string, { module: string; key: string }>;
  returned: Map<string, string>;
}

interface ComposableIndex {
  byName: Map<string, ComposableModule>;
}

function scriptsOf(source: string): string {
  const lower = source.toLowerCase();
  const scripts: string[] = [];
  let at = 0;
  while (true) {
    const open = lower.indexOf("<script", at);
    if (open === -1) break;
    const bodyStart = lower.indexOf(">", open) + 1;
    const close = lower.indexOf("</script", bodyStart);
    if (bodyStart === 0 || close === -1) break;
    scripts.push(source.slice(bodyStart, close));
    const end = lower.indexOf(">", close);
    at = end === -1 ? source.length : end + 1;
  }
  return scripts.length ? scripts.join("\n") : source;
}

/** Do `{` em `start` até o `}` que o fecha (fonte nossa, por contagem de chaves). */
function blockFrom(source: string, start: number): string {
  let depth = 0;
  for (let i = start; i < source.length; i++) {
    if (source[i] === "{") depth += 1;
    else if (source[i] === "}" && --depth === 0) return source.slice(start + 1, i);
  }
  return "";
}

/** O objeto literal que contém o índice, do `{` de abertura até ele. */
function objectBefore(source: string, index: number): string {
  let depth = 0;
  for (let i = index - 1; i >= 0; i--) {
    const char = source[i];
    if (char === "}") depth += 1;
    else if (char === "{") {
      if (depth === 0) return source.slice(i, index);
      depth -= 1;
    }
  }
  return "";
}

function functionBody(source: string, name: string): string {
  const start = source.search(new RegExp(`(?:async\\s+)?function\\s+${name}\\b`));
  if (start === -1) return "";
  const paramsEnd = source.indexOf(")", start);
  const open = source.indexOf("{", paramsEnd);
  return paramsEnd === -1 || open === -1 ? "" : blockFrom(source, open);
}

/** Funções async do arquivo; a que só espera a pergunta da casa (`useConfirm`) sai. */
function asyncNamesOf(source: string): Set<string> {
  const declared = new Set([
    ...[...source.matchAll(/async\s+function\s+(\w+)/g)].map((m) => m[1]!),
    ...[...source.matchAll(/(?:const|let)\s+(\w+)\s*=\s*async\b/g)].map((m) => m[1]!),
  ]);
  const askers = new Set([...source.matchAll(/(?:const|let)\s+(\w+)\s*=\s*useConfirm\(\)/g)].map((m) => m[1]!));
  if (!askers.size) return declared;
  const confirmOnly = new Set<string>();
  let grew = true;
  while (grew) {
    grew = false;
    for (const name of declared) {
      if (confirmOnly.has(name)) continue;
      const awaited = [...functionBody(source, name).matchAll(/\bawait\b\s*\(?\s*([\w$.]*)/g)].map((m) => m[1]!);
      if (awaited.length && awaited.every((callee) => askers.has(callee) || confirmOnly.has(callee))) {
        confirmOnly.add(name);
        grew = true;
      }
    }
  }
  for (const name of confirmOnly) declared.delete(name);
  return declared;
}

/** Partes de um objeto ou desestruturação no nível de fora, sem quebrar em vírgula interna. */
function topLevelParts(body: string): string[] {
  const parts: string[] = [];
  let depth = 0;
  let current = "";
  for (const char of body) {
    if (char === "{" || char === "(" || char === "[") depth += 1;
    else if (char === "}" || char === ")" || char === "]") depth -= 1;
    if (char === "," && depth === 0) {
      parts.push(current);
      current = "";
    } else {
      current += char;
    }
  }
  if (current.trim()) parts.push(current);
  return parts;
}

/** `refresh` ou `refresh: refreshFirstPage` de uma desestruturação. */
function destructuredPart(part: string): { key: string; local: string } | null {
  const match = part.trim().match(/^(\w+)(?:\s*:\s*(\w+))?$/);
  return match ? { key: match[1]!, local: match[2] ?? match[1]! } : null;
}

/** As chaves de um objeto `return { ... }` e o valor de cada uma (vazio no atalho). */
function returnedPairs(source: string): Map<string, string> {
  const returned = new Map<string, string>();
  for (const match of source.matchAll(/\breturn\s*\{/g)) {
    const body = blockFrom(source, match.index! + match[0].length - 1);
    for (const part of topLevelParts(body)) {
      const pair = part.trim().match(/^(\w+)\s*(?::\s*([\s\S]*))?$/);
      if (!pair || pair[1]!.startsWith("...")) continue;
      returned.set(pair[1]!, (pair[2] ?? "").trim());
    }
  }
  return returned;
}

function resolveLocalModule(specifier: string, fromFile: string, surfaceDir: string): string | null {
  const base = specifier.startsWith("~/")
    ? join(surfaceDir, "app", specifier.slice(2))
    : specifier.startsWith(".")
      ? resolve(dirname(fromFile), specifier)
      : null;
  if (!base) return null;
  for (const suffix of ["", ".ts", ".vue", "/index.ts"]) {
    const path = `${base}${suffix}`;
    if (existsSync(path) && !path.endsWith("/")) return path;
  }
  return null;
}

function importedAsyncNames(source: string, file: string, surfaceDir: string): Set<string> {
  const names = new Set<string>();
  for (const match of source.matchAll(/import\s*\{([^}]*)\}\s*from\s*["']([^"']+)["']/g)) {
    const target = resolveLocalModule(match[2]!, file, surfaceDir);
    if (!target) continue;
    const targetSource = readFileSync(target, "utf8");
    for (const part of topLevelParts(match[1]!)) {
      const pair = part.trim().match(/^(\w+)(?:\s+as\s+(\w+))?$/);
      if (!pair) continue;
      const exported = pair[1]!;
      const local = pair[2] ?? exported;
      // O módulo local pode declarar `export async function X`, `export const X = async`,
      // `export let X = async` ou `export var X = async`; as quatro formas entram.
      const bindingAsync =
        new RegExp(`export\\s+const\\s+${exported}\\s*=\\s*async\\b`).test(targetSource)
        || [...targetSource.matchAll(/export\s+let\s+(\w+)\s*=\s*async\b/g)].some((m) => m[1] === exported)
        || [...targetSource.matchAll(/export\s+var\s+(\w+)\s*=\s*async\b/g)].some((m) => m[1] === exported);
      if (
        new RegExp(`export\\s+async\\s+function\\s+${exported}\\b`).test(targetSource)
        || bindingAsync
      ) {
        names.add(local);
      }
    }
  }
  return names;
}

function tsFiles(dir: string): string[] {
  if (!existsSync(dir)) return [];
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) return tsFiles(path);
    return entry.isFile() && entry.name.endsWith(".ts") && !entry.name.endsWith(".d.ts") ? [path] : [];
  });
}

function composableIndex(surfaceDir: string): ComposableIndex {
  const byName = new Map<string, ComposableModule>();
  const files = [...tsFiles(join(surfaceDir, "app", "composables")), ...tsFiles(join(surfaceDir, "app", "utils"))];
  for (const file of files) {
    const stem = file.slice(file.lastIndexOf("/") + 1).replace(/\.ts$/, "");
    const source = readFileSync(file, "utf8");
    byName.set(stem, {
      file,
      source,
      localAsync: asyncNamesOf(source),
      dependencies: new Map(),
      returned: returnedPairs(source),
    });
  }
  for (const module of byName.values()) {
    for (const match of module.source.matchAll(/const\s*\{([^}]*)\}\s*=\s*(\w+)(?:\s*<[^()]*>)?\s*\(/g)) {
      const name = match[2]!;
      if (name === "useFetch" || name === "useAsyncData") {
        for (const part of topLevelParts(match[1]!)) {
          const pair = destructuredPart(part);
          if (pair?.key === "refresh") module.localAsync.add(pair.local);
        }
        continue;
      }
      if (!byName.has(name)) continue;
      for (const part of topLevelParts(match[1]!)) {
        const pair = destructuredPart(part);
        if (pair) module.dependencies.set(pair.local, { module: name, key: pair.key });
      }
    }
    for (const local of importedAsyncNames(module.source, module.file, surfaceDir)) module.localAsync.add(local);
  }
  // Um composable pode chamar outro: resolve as dependências até estabilizar.
  for (let round = 0; round < 20; round++) {
    let grew = false;
    for (const module of byName.values()) {
      for (const [local, dependency] of module.dependencies) {
        if (module.localAsync.has(local)) continue;
        const target = byName.get(dependency.module);
        if (target && returnedAsync(target).has(dependency.key)) {
          module.localAsync.add(local);
          grew = true;
        }
      }
    }
    if (!grew) break;
  }
  return { byName };
}

function returnedAsync(module: ComposableModule): Set<string> {
  const async = new Set<string>();
  for (const [key, value] of module.returned) {
    if (!value) {
      if (module.localAsync.has(key)) async.add(key);
    } else if (/^async\b/.test(value) || (value.includes("=>") && /\bawait\b/.test(value))) {
      async.add(key);
    } else if (/^\w+$/.test(value) && module.localAsync.has(value)) {
      async.add(key);
    }
  }
  return async;
}

/** O que o consumidor tira de composables e imports locais: os nomes e objetos async. */
export function contextFor(
  source: string,
  file: string,
  surfaceDir: string,
  index: ComposableIndex = composableIndex(surfaceDir),
): MenuPendingContext {
  const asyncNames = new Set<string>();
  const asyncObjects: Record<string, string[]> = {};
  for (const match of source.matchAll(/const\s*\{([^}]*)\}\s*=\s*(\w+)(?:\s*<[^()]*>)?\s*\(/g)) {
    const name = match[2]!;
    if (name === "useFetch" || name === "useAsyncData") {
      for (const part of topLevelParts(match[1]!)) {
        const pair = destructuredPart(part);
        if (pair?.key === "refresh") asyncNames.add(pair.local);
      }
      continue;
    }
    const module = index.byName.get(name);
    if (!module) continue;
    const returned = returnedAsync(module);
    for (const part of topLevelParts(match[1]!)) {
      const pair = destructuredPart(part);
      if (pair && returned.has(pair.key)) asyncNames.add(pair.local);
    }
  }
  for (const match of source.matchAll(/const\s+(\w+)\s*=\s*(\w+)(?:\s*<[^()]*>)?\s*\(/g)) {
    const module = index.byName.get(match[2]!);
    if (module) asyncObjects[match[1]!] = [...returnedAsync(module)];
  }
  for (const local of importedAsyncNames(source, file, surfaceDir)) asyncNames.add(local);
  return { asyncNames, asyncObjects };
}

/** `loading: false`, `undefined`, `null`, `0` ou string vazia não é sinal. */
function boundToState(value: string): boolean {
  return !/^(?:false|undefined|null|0|""|'')\s*$/.test(value.trim());
}

/** Handlers de `onSelect` async sem os três sinais. Rótulo: a função do arquivo ou `inline`. */
export function menuSelectsWithoutPending(source: string, context: MenuPendingContext = {}): string[] {
  const asyncNames = asyncNamesOf(scriptsOf(source));
  for (const name of context.asyncNames ?? []) asyncNames.add(name);
  const asyncObjects = Object.entries(context.asyncObjects ?? {}).map(([name, methods]) => [name, new Set(methods)] as const);
  const found = new Set<string>();
  for (const match of source.matchAll(/(?:async\s+)?onSelect\s*(?::\s*|\()/g)) {
    const method = source[match.index! + match[0].length - 1] === "(";
    const object = objectBefore(source, match.index!);
    const rest = source.slice(match.index! + match[0].length);
    let handler: string;
    if (method) {
      handler = blockFrom(source, source.indexOf("{", match.index! + match[0].length));
    } else {
      const trimmed = rest.trimStart();
      const offset = rest.length - trimmed.length;
      const blockArrow = trimmed.match(/^(?:\(\s*[^)]*\)|\w+)\s*=>\s*\{/);
      handler = blockArrow
        ? blockFrom(source, source.indexOf("{", match.index! + match[0].length + offset + blockArrow[0].length - 1))
        : rest.slice(0, rest.indexOf("\n") === -1 ? 240 : Math.min(240, rest.indexOf("\n")));
    }
    const loading = object.match(/\bloading\s*:\s*([^,}\n]+)/);
    const disabled = object.match(/\bdisabled\s*:\s*([^,}\n]+)/);
    const named = [...asyncNames].find((name) =>
      new RegExp(`\\b${name}\\s*\\(`).test(handler) || handler.trim() === name,
    ) ?? null;
    const methodNamed = asyncObjects
      .flatMap(([objectName, methods]) => [...methods].map((method) => ({ objectName, method })))
      .find(({ objectName, method }) => new RegExp(`\\b${objectName}\\s*\\.\\s*${method}\\s*\\(`).test(handler));
    const isAsync = /^async\b/.test(source.slice(match.index!, match.index! + 8))
      || /\bawait\b/.test(handler)
      || Boolean(named)
      || Boolean(methodNamed);
    if (!isAsync) continue;
    const prevents = handler.includes("preventDefault")
      || (named !== null && functionBody(scriptsOf(source), named).includes("preventDefault"));
    if (loading && boundToState(loading[1]!) && disabled && boundToState(disabled[1]!) && prevents) continue;
    found.add(method ? "inline" : named ?? methodNamed?.method ?? "inline");
  }
  return [...found].sort();
}

/**
 * O que o mapa atual tem fora do piso congelado: dívida nova no lugar de uma antiga.
 * O piso é o mapa medido em 11/12/2026 (36 arquivos, 51 handlers); daqui só encolhe.
 */
export function baselineOutsideFloor(
  current: Record<string, readonly string[]>,
  floor: Record<string, readonly string[]>,
): string[] {
  const fora: string[] = [];
  for (const [file, handlers] of Object.entries(current)) {
    const permitidos = new Set(floor[file] ?? []);
    for (const handler of handlers) {
      if (!permitidos.has(handler)) fora.push(`${file}:${handler}`);
    }
  }
  return fora.sort();
}

/** A varredura da árvore: arquivo -> handlers sem os três sinais. */
export function scanRepo(surfacesDir: string, dirs: readonly string[]): Record<string, string[]> {
  const found: Record<string, string[]> = {};
  for (const dir of dirs) {
    const surfaceDir = join(surfacesDir, dir);
    const appDir = join(surfaceDir, "app");
    if (!existsSync(appDir)) continue;
    const index = composableIndex(surfaceDir);
    for (const file of vueFiles(appDir)) {
      const source = readFileSync(file, "utf8");
      const inert = menuSelectsWithoutPending(source, contextFor(source, file, surfaceDir, index));
      if (inert.length) found[relative(surfacesDir, file)] = inert;
    }
  }
  return found;
}

export function vueFiles(dir: string): string[] {
  if (!existsSync(dir)) return [];
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) return entry.name === "node_modules" ? [] : vueFiles(path);
    return /\.(vue|ts)$/.test(entry.name) && !entry.name.endsWith(".d.ts") ? [path] : [];
  });
}
