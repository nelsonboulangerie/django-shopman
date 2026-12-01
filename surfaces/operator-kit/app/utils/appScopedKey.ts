// Chave de armazenamento do navegador presa ao app (ADR-052 §3).
//
// Num subdomínio por app, o navegador separava sozinho o `localStorage` de cada um.
// Na suíte (`sistema.…/pdv/`, `/cozinha/`…) a origem é uma só, e uma chave do kit sem
// dono passa a valer para todos os apps. O caminho do app (`app.baseURL`) é o dono:
// na raiz (`/`, o subdomínio de hoje) a chave fica como sempre foi, sem migração; sob
// um caminho, ganha o caminho.
//
// Só para o que é do APP. O que é do dispositivo ou da sessão (vincular este
// dispositivo, "alguém entrou nesta aba") continua uma chave só, de propósito.
export function appScopedKey(key: string, baseURL?: string | null): string {
  const base = String(baseURL || "/");
  return base === "/" ? key : `${key}@${base}`;
}
