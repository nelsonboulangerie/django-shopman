import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

import { OPERATOR_KIT_SURFACES } from "./support/surfaceRegistry";

// Clique nunca inerte no item de menu (DEV-2026-303, #3629): o `NuxtDropdownMenu` é
// dado, o `onSelect` não passa pelo pendente do botão. O item precisa de `loading` e
// `disabled` ligados ao pendente e de `event.preventDefault()` no handler; a dívida
// medida em `tests/support/menuPendingBaseline.json` só encolhe.

const kitDir = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const surfacesDir = resolve(kitDir, "..");
const BASELINE = join(kitDir, "tests/support/menuPendingBaseline.json");

function vueFiles(dir: string): string[] {
  if (!existsSync(dir)) return [];
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) return entry.name === "node_modules" ? [] : vueFiles(path);
    return /\.(vue|ts)$/.test(entry.name) && !entry.name.endsWith(".d.ts") ? [path] : [];
  });
}

/** Os blocos `<script>` do SFC, sem regex de tag. */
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

/** Do `{` em `start` até o `}` que o fecha (fonte nossa, por contagem de chaves). */
function blockFrom(source: string, start: number): string {
  let depth = 0;
  for (let i = start; i < source.length; i++) {
    if (source[i] === "{") depth += 1;
    else if (source[i] === "}" && --depth === 0) return source.slice(start + 1, i);
  }
  return "";
}

function asyncBody(source: string, name: string): string {
  const start = source.search(new RegExp(`async\\s+function\\s+${name}\\b`));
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
      const awaited = [...asyncBody(source, name).matchAll(/\bawait\b\s*\(?\s*([\w$.]*)/g)].map((m) => m[1]!);
      if (awaited.length && awaited.every((callee) => askers.has(callee) || confirmOnly.has(callee))) {
        confirmOnly.add(name);
        grew = true;
      }
    }
  }
  for (const name of confirmOnly) declared.delete(name);
  return declared;
}

/** `loading: false`, `undefined`, `null`, `0` ou string vazia não é sinal. */
function boundToState(value: string): boolean {
  return !/^(?:false|undefined|null|0|""|'')\s*$/.test(value.trim());
}

/** Handlers de `onSelect` async sem os três sinais. Rótulo: a função do arquivo ou `inline`. */
export function menuSelectsWithoutPending(source: string): string[] {
  const asyncNames = asyncNamesOf(scriptsOf(source));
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
    const isAsync = /^async\b/.test(source.slice(match.index!, match.index! + 8)) || /\bawait\b/.test(handler) || Boolean(named);
    if (!isAsync) continue;
    const prevents = handler.includes("preventDefault")
      || (named !== null && asyncBody(scriptsOf(source), named).includes("preventDefault"));
    if (loading && boundToState(loading[1]!) && disabled && boundToState(disabled[1]!) && prevents) continue;
    found.add(method ? "inline" : named ?? "inline");
  }
  return [...found].sort();
}

function scanRepo(): Record<string, string[]> {
  const found: Record<string, string[]> = {};
  for (const dir of ["operator-kit", ...OPERATOR_KIT_SURFACES]) {
    for (const file of vueFiles(join(surfacesDir, dir, "app"))) {
      const inert = menuSelectsWithoutPending(readFileSync(file, "utf8"));
      if (inert.length) found[relative(surfacesDir, file)] = inert;
    }
  }
  return found;
}

describe("clique nunca inerte no item de menu", () => {
  it("item async declara loading, disabled e preventDefault; a lista só encolhe", () => {
    expect(scanRepo()).toEqual(JSON.parse(readFileSync(BASELINE, "utf8")));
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
});
