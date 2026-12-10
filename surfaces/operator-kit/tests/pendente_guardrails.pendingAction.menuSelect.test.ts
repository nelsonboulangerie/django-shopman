import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

import { OPERATOR_KIT_SURFACES } from "./support/surfaceRegistry";

// Clique nunca inerte: a trava do MENU (DEV-2026-303, issue #3629).
//
// O botão da suíte gira sozinho quando o handler devolve a promessa (DEV-2026-094),
// mas o item do `NuxtDropdownMenu` é dado: `onSelect` não passa pelo botão, o menu
// fecha no toque e uma ação que espera a rede fica muda. O contrato do item, na
// seção "Clique nunca inerte" do README do kit:
//   - `loading` ligado ao pendente (o Nuxt UI desenha o giro no lugar do ícone);
//   - `disabled` ligado ao pendente (o segundo toque não dispara de novo);
//   - `event.preventDefault()` no `onSelect` (o menu fica aberto e o giro é visto).
//
// `tests/support/menuPendingBaseline.json` é a dívida medida em 09/12/2026: os itens
// que já existiam sem os três. Só encolhe. Item novo reprova com o arquivo e o
// handler.
//
// ⚠️ Lê os ARQUIVOS, não a branch: num worktree, verde só vale para o que está ali.

const kitDir = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const surfacesDir = resolve(kitDir, "..");
const BASELINE = join(kitDir, "tests/support/menuPendingBaseline.json");

function vueFiles(dir: string): string[] {
  if (!existsSync(dir)) return [];
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory())
      return entry.name === "node_modules" ? [] : vueFiles(path);
    return /\.(vue|ts)$/.test(entry.name) && !entry.name.endsWith(".d.ts") ? [path] : [];
  });
}

/** Separa os blocos `<script>` do resto do SFC por índice, sem regex de tag. */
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

/** O objeto literal que contém o índice: do `{` de abertura até o ponto pedido. */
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

/** Do `{` em `start` até o `}` que o fecha, por contagem de chaves (fonte nossa). */
function blockFrom(source: string, start: number): string {
  let depth = 0;
  for (let i = start; i < source.length; i++) {
    if (source[i] === "{") depth += 1;
    else if (source[i] === "}" && --depth === 0) return source.slice(start + 1, i);
  }
  return "";
}

/** O corpo de `async function <nome>(…) {…}`, por contagem de chaves (fonte nossa). */
function asyncBody(source: string, name: string): string {
  const start = source.search(new RegExp(`async\\s+function\\s+${name}\\b`));
  if (start === -1) return "";
  const paramsEnd = source.indexOf(")", start);
  const open = source.indexOf("{", paramsEnd);
  if (paramsEnd === -1 || open === -1) return "";
  return blockFrom(source, open);
}

/** Funções async do arquivo; a que só espera a pergunta da casa (`useConfirm`) sai. */
function asyncNamesOf(source: string): Set<string> {
  const declared = new Set([
    ...[...source.matchAll(/async\s+function\s+(\w+)/g)].map((m) => m[1]!),
    ...[...source.matchAll(/(?:const|let)\s+(\w+)\s*=\s*async\b/g)].map((m) => m[1]!),
  ]);
  const askers = new Set(
    [...source.matchAll(/(?:const|let)\s+(\w+)\s*=\s*useConfirm\(\)/g)].map((m) => m[1]!),
  );
  if (!askers.size) return declared;
  const confirmOnly = new Set<string>();
  let grew = true;
  while (grew) {
    grew = false;
    for (const name of declared) {
      if (confirmOnly.has(name)) continue;
      const awaited = [
        ...asyncBody(source, name).matchAll(/\bawait\b\s*\(?\s*([\w$.]*)/g),
      ].map((m) => m[1]!);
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

/**
 * Os handlers de `onSelect` que rodam async sem os três sinais no item.
 *
 * Rótulo: o nome da função do arquivo, ou `inline` para `async`/`await` no próprio
 * item (inclusive o método `async onSelect() {…}`). Devolve ordenado e sem repetição.
 */
export function menuSelectsWithoutPending(source: string): string[] {
  const asyncNames = asyncNamesOf(scriptsOf(source));
  const found = new Set<string>();
  // `onSelect: …` (item declarado) e `async onSelect(…) {…}` (método do objeto).
  for (const match of source.matchAll(/(?:async\s+)?onSelect\s*(?::\s*|\()/g)) {
    const method = source[match.index! + match[0].length - 1] === "(";
    const object = objectBefore(source, match.index!);
    const rest = source.slice(match.index! + match[0].length);
    // O corpo do método vai do `{` depois dos parâmetros até fechar; o da
    // propriedade é a expressão até o fim da linha (o suficiente para o gesto).
    let handler: string;
    if (method) {
      handler = blockFrom(source, source.indexOf("{", match.index! + match[0].length));
    } else {
      // O handler pode ser uma expressão (`() => void save()`) ou um bloco
      // (`() => { void save() }`); o bloco vai até fechar, não até o fim da linha.
      const trimmed = rest.trimStart();
      const offset = rest.length - trimmed.length;
      const blockArrow = trimmed.match(/^(?:\(\s*[^)]*\)|\w+)\s*=>\s*\{/);
      handler = blockArrow
        ? blockFrom(source, source.indexOf("{", match.index! + match[0].length + offset + blockArrow[0].length - 1))
        : rest.slice(0, rest.indexOf("\n") === -1 ? 240 : Math.min(240, rest.indexOf("\n")));
    }
    const loading = object.match(/\bloading\s*:\s*([^,}\n]+)/);
    const disabled = object.match(/\bdisabled\s*:\s*([^,}\n]+)/);
    // A função async do arquivo chamada em qualquer lugar do handler (o caminho
    // comum é `() => { void save() }`, que a regex de chamada colada não via).
    const named = [...asyncNames].find((name) =>
      new RegExp(`\\b${name}\\s*\\(`).test(handler) || handler.trim() === name,
    ) ?? null;
    const isAsync =
      /^async\b/.test(source.slice(match.index!, match.index! + 8)) ||
      /\bawait\b/.test(handler) ||
      Boolean(named);
    if (!isAsync) continue;
    const prevents =
      handler.includes("preventDefault") ||
      (named !== null && asyncBody(scriptsOf(source), named).includes("preventDefault"));
    if (
      loading && boundToState(loading[1]!) &&
      disabled && boundToState(disabled[1]!) &&
      prevents
    ) continue;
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

describe("clique nunca inerte no item de menu (kit + apps de operador)", () => {
  it("item com ação async declara loading, disabled e preventDefault; a lista só encolhe", () => {
    expect(scanRepo()).toEqual(JSON.parse(readFileSync(BASELINE, "utf8")));
  });

  it("a varredura reconhece o item mudo, o incompleto e o que gira", () => {
    const script = "<script setup>async function refresh() {}</script>";
    const mute = `${script}<template><NuxtDropdownMenu :items="[{ label: 'Atualizar', onSelect: () => void refresh() }]" /></template>`;
    const onlyLoading =
      `${script}<template><NuxtDropdownMenu :items="[{ label: 'Atualizar', loading: saving, onSelect: () => void refresh() }]" /></template>`;
    const full =
      `${script}<template><NuxtDropdownMenu :items="[{ label: 'Atualizar', loading: saving, disabled: saving, onSelect: (event) => { event.preventDefault(); void refresh() } }]" /></template>`;
    const block =
      `${script}<template><NuxtDropdownMenu :items="[{ label: 'Atualizar', loading: saving, disabled: saving, onSelect: () => { void refresh() } }]" /></template>`;
    const blockFull =
      `${script}<template><NuxtDropdownMenu :items="[{ label: 'Atualizar', loading: saving, disabled: saving, onSelect: (event) => { event.preventDefault(); void refresh() } }]" /></template>`;
    const inline =
      "<script setup>const items = [{ label: 'x', onSelect: async () => { await $fetch('/x') } }]</script>";
    const loadingOff =
      "<script setup>const items = [{ label: 'x', loading: false, disabled: saving, onSelect: async (event) => { event.preventDefault(); await $fetch('/x') } }]</script>";
    const method =
      "<script setup>const items = [{ label: 'x', async onSelect(event) { event.preventDefault(); await save() } }]</script>";
    const sync =
      "<script setup>const items = [{ label: 'x', onSelect: () => emit('x') }]</script>";
    const asksOnly =
      "<script setup>const confirmDiscard = useConfirm(); async function close() { if (!(await confirmDiscard({ title: 'x', description: 'y' }))) return; open.value = false }</script><template><NuxtDropdownMenu :items=\"[{ label: 'Fechar', onSelect: () => void close() }]\" /></template>";

    expect(menuSelectsWithoutPending(mute)).toEqual(["refresh"]);
    expect(menuSelectsWithoutPending(onlyLoading)).toEqual(["refresh"]);
    expect(menuSelectsWithoutPending(full)).toEqual([]);
    expect(menuSelectsWithoutPending(block)).toEqual(["refresh"]);
    expect(menuSelectsWithoutPending(blockFull)).toEqual([]);
    expect(menuSelectsWithoutPending(inline)).toEqual(["inline"]);
    expect(menuSelectsWithoutPending(loadingOff)).toEqual(["inline"]);
    expect(menuSelectsWithoutPending(method)).toEqual(["inline"]);
    expect(menuSelectsWithoutPending(sync)).toEqual([]);
    expect(menuSelectsWithoutPending(asksOnly)).toEqual([]);
  });
});
