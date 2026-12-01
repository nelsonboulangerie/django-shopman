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
  // Montado num caminho da suíte (ADR-052), o app não se oferece sozinho: serve a
  // instalação única. Na raiz do próprio subdomínio, o manifesto de sempre.
  const baseURL = config.app?.baseURL || "/";
  if (baseURL !== "/") return buildOperatorSuiteManifest(appName.prefix, options.manifest.backgroundColor);
  return buildOperatorManifest(options, appName);
});
