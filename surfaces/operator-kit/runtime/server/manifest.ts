import { setResponseHeaders } from "h3";
import { buildOperatorManifest, buildOperatorSuiteManifest } from "../../server/utils/pwa";
import { resolveOperatorAppName } from "../../server/utils/operatorAppName";
import type { ResolvedOperatorPwa } from "../../pwa.config";

export default defineEventHandler(async (event) => {
  const config = useRuntimeConfig(event);
  const options = config.public.operatorPwa as ResolvedOperatorPwa;
  const appName = await resolveOperatorAppName(event);
  setResponseHeaders(event, {
    // Curto o bastante para a troca do `Shop.short_name` no Admin chegar ao app
    // instalado sem esperar uma hora; o cache do prefixo no BFF já poupa o Django.
    "cache-control": "public, max-age=3600",
    "content-type": "application/manifest+json; charset=utf-8",
  });
  // No sistema (ADR-052) nenhum app se oferece sozinho: todos servem a instalação única,
  // Nelson · Shopman. A tela inicial (o hub, na raiz) é ela mesma, e é o manifesto dela que
  // o navegador relê (o `start_url`); os atalhos são os dela. O manifesto por app fica para
  // o app servido sozinho na raiz (o `make run`, uma porta por app).
  const baseURL = config.app?.baseURL || "/";
  if (options.app === "hub") {
    return buildOperatorSuiteManifest(appName.prefix, options.manifest.backgroundColor, options.manifest.shortcuts);
  }
  if (baseURL !== "/") return buildOperatorSuiteManifest(appName.prefix, options.manifest.backgroundColor);
  return buildOperatorManifest(options, appName);
});
