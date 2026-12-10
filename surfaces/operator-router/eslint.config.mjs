// Flat config do operator-router: Node puro, sem Nuxt nem Vue.
//
// Mesma disciplina das outras superfícies: `@eslint/js` recomendado, globais de
// Node declarados e Prettier por último. O ESLint é devDependency: em runtime o
// roteador segue com a biblioteca padrão do Node (ADR-030), sem `npm ci` no job
// de testes do grupo.
import js from "@eslint/js";
import prettier from "eslint-config-prettier";
import globals from "globals";

export default [
  {
    ignores: ["**/node_modules/**", "**/.output/**"],
  },
  js.configs.recommended,
  {
    // `.mjs` é ESM puro: `process`, `Buffer` e os demais globais de Node vêm daqui.
    languageOptions: {
      ecmaVersion: "latest",
      sourceType: "module",
      globals: { ...globals.node },
    },
  },
  prettier,
];
