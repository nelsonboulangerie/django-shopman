import { readFileSync } from "node:fs";

// A tela da Central mora em dois arquivos: a casca (`app.vue`: portões de sessão, barra
// lateral, cabeçalho e painéis) e a página `/` (`pages/index.vue`: os apps, "Hoje" e o
// rodapé). As travas que leem o código da tela leem os dois.
const FILES = ["../app/app.vue", "../app/pages/index.vue"];
const sources = FILES.map((file) => readFileSync(new URL(file, import.meta.url), "utf8"));

/** O código inteiro da tela (script e template dos dois arquivos). */
export const screenSource = sources.join("\n");
/** Só os templates da tela. */
export const screenTemplate = sources.map((source) => source.slice(source.indexOf("<template>"))).join("\n");
