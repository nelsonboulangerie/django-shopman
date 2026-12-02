import type {
  OperatorPwaIcon,
  OperatorPwaShortcut,
  ResolvedOperatorPwa,
} from "../../pwa.config";
import { operatorAppName, type OperatorAppName } from "../../app/presentation/windowTitle";

/** A instalação única da suíte (ADR-052): "<casa> · Shopman", o ✦ creme sobre grafite. */
export const OPERATOR_SUITE_LABEL = "Shopman";
export const OPERATOR_SUITE_COLOR = "#34373B";
export const OPERATOR_SUITE_ICON_VERSION = "1";

/**
 * O manifesto de **Nelson · Shopman**. Todo app montado num caminho da suíte serve o
 * MESMO manifesto, com o mesmo `id` (`/`), `scope` (`/`) e `start_url` (`/`): instalar
 * a partir do PDV ou da tela inicial dá o mesmo app instalado, que abre na raiz (o hub).
 * Só a tela inicial leva atalhos: é o manifesto dela que o navegador relê.
 * Os ícones são relativos ao manifesto: cada app serve a cópia da layer sob o próprio
 * caminho (`/pdv/suite/...`), sem depender de outro app estar de pé.
 */
export function buildOperatorSuiteManifest(
  houseName: string,
  backgroundColor: string,
  shortcuts: OperatorPwaShortcut[] = [],
) {
  const v = `?v=${OPERATOR_SUITE_ICON_VERSION}`;
  const name = operatorAppName(houseName, OPERATOR_SUITE_LABEL);
  return {
    id: "/",
    name: name.name,
    // O nome inteiro também no curto: é ele que o telefone propõe ao instalar (o dono,
    // no ar, viu só "Shopman" e teve de editar, 01/12/2026). O motivo do rótulo curto nos
    // apps (a casa repetida em todo ícone) não vale aqui: a suíte é um ícone só.
    short_name: name.name,
    // A mesma frase da identidade do hub em `app-identity.json`: a tela inicial é a suíte.
    description: "Os aplicativos da operação, num lugar só.",
    lang: "pt-BR",
    dir: "ltr",
    start_url: "/?source=pwa",
    scope: "/",
    display: "standalone",
    display_override: ["standalone"],
    orientation: "any",
    theme_color: OPERATOR_SUITE_COLOR,
    background_color: backgroundColor,
    launch_handler: { client_mode: "focus-existing" },
    icons: [
      { src: `suite/pwa-192x192.png${v}`, sizes: "192x192", type: "image/png", purpose: "any" },
      { src: `suite/pwa-512x512.png${v}`, sizes: "512x512", type: "image/png", purpose: "any" },
      { src: `suite/maskable-512x512.png${v}`, sizes: "512x512", type: "image/png", purpose: "maskable" },
    ],
    shortcuts: operatorPwaShortcuts(shortcuts),
  };
}

export function operatorPwaIcons(icons: OperatorPwaIcon[]) {
  return icons.map((icon) => ({
    src: icon.src,
    sizes: icon.sizes,
    type: icon.type || "image/png",
    purpose: icon.purpose || "any",
  }));
}

export function operatorPwaShortcuts(shortcuts: OperatorPwaShortcut[] = []) {
  return shortcuts.map((shortcut) => ({
    name: shortcut.name,
    short_name: shortcut.shortName || shortcut.name,
    url: shortcut.url,
    ...(shortcut.icon
      ? { icons: [{ src: shortcut.icon, sizes: "192x192", type: "image/png" }] }
      : {}),
  }));
}

/**
 * Manifesto do app de operador. `name` é `"<casa> · <App>"` — exatamente o começo do
 * título da janela (`windowTitle`), senão o Chrome prefixa `"<name> - "` na barra.
 * `short_name` é só o rótulo ("PDV"): aparece onde falta espaço (ícone no launcher
 * Android), e lá a casa se repetiria igual em todos os apps e cortaria o que distingue
 * um do outro ("Nelson · Pro…"). Desktop (macOS/Windows/ChromeOS) mostra o `name`.
 */
export function buildOperatorManifest(
  options: ResolvedOperatorPwa,
  appName: OperatorAppName = operatorAppName("", options.manifest.label),
) {
  return {
    id: "/",
    name: appName.name,
    short_name: appName.label,
    description: options.manifest.description,
    lang: "pt-BR",
    dir: "ltr",
    start_url: "/?source=pwa",
    scope: "/",
    display: options.display,
    display_override: [options.display],
    orientation: options.manifest.orientation || "any",
    theme_color: options.manifest.themeColor,
    background_color: options.manifest.backgroundColor,
    // Chegar neste app vindo de outro NÃO pode levar embora a tela em uso: com a
    // janela já aberta, o Chrome a traz para a frente e o URL de destino é
    // descartado (é o que `focus-existing` faz sem um consumidor de `launchQueue`).
    // `navigate-existing` recarregaria o PDV com venda na mão só porque alguém tocou
    // no atalho da Central — a mesma regra do `useOperatorReloadHold`.
    launch_handler: { client_mode: "focus-existing" },
    icons: operatorPwaIcons(options.manifest.icons),
    shortcuts: operatorPwaShortcuts(options.manifest.shortcuts),
  };
}
