// Proxy BFF canônico das superfícies de operador: repassa a chamada same-origin
// do Nitro para o Django (api.<zona>), cuidando de cookie de sessão, CSRF
// (bootstrap via /admin/login/ quando o token ainda não existe), redirects e
// sanidade de contrato (X-API-Version). Vive na layer operator-kit e chega aos
// apps hospedeiros por auto-import do Nitro (mesmo padrão do eventStream.ts e
// do apiVersion.ts ao lado).
import {
  appendResponseHeader,
  createError,
  getQuery,
  getRequestHeader,
  getRequestURL,
  readRawBody,
  setResponseHeader,
  setResponseStatus,
  splitCookiesString,
  type H3Event,
} from "h3";
import { withQuery } from "ufo";
import { resolveDjangoBaseUrl } from "./djangoBaseUrl";
import {
  isSafeDjangoSetCookieHeader,
  operatorCookieHeaderForDjango,
  forwardsSessionCookie,
  operatorSetCookieHeaderForBrowser,
} from "./operatorCookies";
import { applyOperatorSecurityHeaders } from "./securityHeaders";
import { applyPrivateNoStore } from "./operatorSecurity";

const UNSAFE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

export const DJANGO_CONDITIONAL_REQUEST_HEADERS = [
  "if-none-match",
  "x-request-id",
] as const;
export const DJANGO_OPERATIONAL_RESPONSE_HEADERS = [
  "content-disposition",
  "retry-after",
  "idempotency-key",
  "x-correlation-id",
  "etag",
  "x-request-id",
  "x-api-version",
  "x-contract-version",
  "x-resource-version",
  "ratelimit-limit",
  "ratelimit-remaining",
  "ratelimit-reset",
  "x-ratelimit-limit",
  "x-ratelimit-remaining",
  "x-ratelimit-reset",
  // Tempo do servidor por estágio (SQL, abrir conexão, cache, GC), no formato do
  // cardápio. Só números, sem dado de ninguém: é o que deixa medir no navegador,
  // em produção, onde vai o tempo das idas do PDV (salvar, revisar, fechar).
  "server-timing",
] as const;

/**
 * Quanto o BFF espera o Django. O cliente do PDV (`usePosAction`) espera um pouco
 * mais, para que o "não respondeu" chegue com o código do BFF, e não como silêncio.
 */
export const DJANGO_UPSTREAM_TIMEOUT_MS = 25_000;

export type UpstreamFailureCode =
  | "upstream_unreachable"
  | "upstream_timeout"
  | "upstream_unavailable";

const UPSTREAM_FAILURE: Record<UpstreamFailureCode, { status: number; detail: string }> = {
  // Não houve conexão: o pedido não chegou ao Django.
  upstream_unreachable: { status: 502, detail: "Sem conexão agora. Confira a internet da loja e tente de novo." },
  // A conexão abriu e a resposta não veio a tempo: o pedido pode ter chegado.
  upstream_timeout: { status: 504, detail: "A resposta demorou demais. Confira se a operação aconteceu antes de repetir." },
  // A borda da plataforma respondeu no lugar do Django (deploy ou reinício).
  upstream_unavailable: { status: 503, detail: "Atualização em andamento. Tente de novo em instantes." },
};

export function isTimeoutError(error: unknown): boolean {
  const record = error && typeof error === "object" ? (error as Record<string, unknown>) : null;
  const names = [record?.name, (record?.cause as Record<string, unknown> | undefined)?.name];
  return names.some((name) => name === "TimeoutError" || name === "AbortError");
}

/**
 * 502/503/504 que NÃO veio do Django: sem `X-API-Version` (que o Django carimba em
 * toda resposta de `/api/v1/`) e sem JSON. O 503 do próprio Django (manutenção,
 * por exemplo) passa como veio.
 */
export function isEdgeGatewayFailure(status: number, headers: Headers): boolean {
  if (status !== 502 && status !== 503 && status !== 504) return false;
  if (headers.get("x-api-version")) return false;
  return !(headers.get("content-type") || "").includes("application/json");
}

/** A resposta do BFF quando o Django não respondeu: dialeto do PDV, código próprio. */
export function respondUpstreamFailure(event: H3Event, code: UpstreamFailureCode) {
  const { status, detail } = UPSTREAM_FAILURE[code];
  setResponseStatus(event, status);
  setResponseHeader(event, "content-type", "application/json");
  applyPrivateNoStore(event);
  return { detail, field: null, errors: {}, error: { code, message: detail } };
}

export function isSafeDjangoLocation(location: string): boolean {
  return (
    location.startsWith("/") &&
    !location.startsWith("//") &&
    !location.includes("\\") &&
    // Casar caractere de controle É o ponto: CR/LF/NUL num Location refletido pelo
    // Django viram response splitting. A regra supõe que control char em regex é engano
    // de digitação; aqui é a defesa, não o descuido.
    // eslint-disable-next-line no-control-regex
    !/[\x00-\x1F\x7F]/.test(location)
  );
}

export function mutationHeaders(
  read: (name: string) => string | undefined,
): Record<string, string> {
  const headers: Record<string, string> = {};
  // `x-shopman-operator` é EXPECTATIVA, não identidade: o Django só compara com
  // a sessão e recusa a gravação que diverge (`ExpectedOperatorMiddleware`, 409
  // `operator_changed`). Não concede nada; quem é a pessoa continua sendo a sessão.
  for (const name of ["idempotency-key", "if-match", "x-correlation-id", "x-shopman-operator"]) {
    const value = read(name);
    if (value) headers[name] = value;
  }
  return headers;
}

export function csrfTokenFromCookieHeader(cookie: string | undefined): string {
  return (
    cookie
      ?.split(";")
      .map((part) => part.trim())
      .find((part) => part.startsWith("csrftoken="))
      ?.slice("csrftoken=".length) || ""
  );
}

export function mergeSetCookieIntoCookieHeader(
  cookie: string | undefined,
  setCookie: string,
): string {
  if (!isSafeDjangoSetCookieHeader(setCookie)) return cookie || "";
  const [pair = ""] = setCookie.split(";");
  const [name, ...valueParts] = pair.split("=");
  const value = valueParts.join("=");
  if (!name || value == null) return cookie || "";

  const next = new Map<string, string>();
  for (const part of (cookie || "").split(";")) {
    const [cookieName, ...cookieValue] = part.trim().split("=");
    if (cookieName) next.set(cookieName, cookieValue.join("="));
  }
  next.set(name, value);
  return Array.from(next.entries())
    .map(([cookieName, cookieValue]) => `${cookieName}=${cookieValue}`)
    .join("; ");
}

async function ensureDjangoCsrfCookie(
  event: H3Event,
  djangoBaseUrl: string,
  cookie: string | undefined,
): Promise<{ cookie: string | undefined; token: string }> {
  let token = csrfTokenFromCookieHeader(cookie);
  if (token) return { cookie, token: decodeURIComponent(token) };

  const response = await $fetch.raw(`${djangoBaseUrl}/admin/login/`, {
    method: "GET",
    headers: {
      accept: "text/html",
      ...(cookie ? { cookie } : {}),
    },
    ignoreResponseError: true,
    signal: AbortSignal.timeout(DJANGO_UPSTREAM_TIMEOUT_MS),
  });

  let mergedCookie = cookie;
  const setCookie = response.headers.get("set-cookie");
  if (setCookie) {
    for (const cookieHeader of splitCookiesString(setCookie)) {
      // O GET do CSRF nunca é logout: a apagada da sessão vencida não vai ao
      // navegador (F-17, #3170).
      if (!forwardsSessionCookie(cookieHeader, "/admin/login/")) continue;
      const requestUrl = getRequestURL(event);
      const browserCookieHeader = operatorSetCookieHeaderForBrowser(
        cookieHeader,
        {
          hostname: requestUrl.hostname,
          protocol: requestUrl.protocol,
        },
      );
      if (!browserCookieHeader) continue;
      appendResponseHeader(event, "set-cookie", browserCookieHeader);
      mergedCookie = mergeSetCookieIntoCookieHeader(mergedCookie, cookieHeader);
    }
  }

  token = csrfTokenFromCookieHeader(mergedCookie);
  return {
    cookie: mergedCookie,
    token: token ? decodeURIComponent(token) : "",
  };
}

/**
 * O caminho tenta ESCAPAR do prefixo em que foi admitido?
 *
 * O catch-all do Nitro entrega `event.context.params.path` CRU e sem
 * normalizar, e o parser de URL do `$fetch` colapsa `..` ao montar o alvo. Sem
 * esta trava, `GET /api/v1/cart/../backstage/pos/cash/movement/` passava pela
 * allowlist (começa com `cart/`) e chegava no backstage — e é o PRÓPRIO BFF que
 * fornece o `X-CSRFToken` e forja `Origin`/`Referer`. Como o cookie de operador
 * é de domínio-pai, um foothold same-site na loja deixava de "incomodar o
 * cliente" e passava a MOVER DINHEIRO no caixa.
 *
 * Decodifica até estabilizar (no máximo 3 voltas) porque `%2e%2e` e
 * `%252e%252e` são o mesmo pedido escrito de outro jeito. Percent-encoding
 * malformado é recusa, não tentativa de adivinhação.
 */
export function hasPathTraversal(path: string): boolean {
  let current = path;
  for (let i = 0; i < 3; i++) {
    if (current.includes("\\")) return true;
    if (current.split("/").some((seg) => seg === "." || seg === ".."))
      return true;
    let next: string;
    try {
      next = decodeURIComponent(current);
    } catch {
      return true; // silêncio-deliberado: encoding malformado é recusa, não adivinhação
    }
    if (next === current) return false;
    current = next;
  }
  return true; // não estabilizou em 3 voltas: recusa
}

/**
 * A mutação veio de uma página DESTE app?
 *
 * Logo abaixo o BFF forja `Origin`/`Referer` para o Django e monta o
 * `X-CSRFToken` a partir do próprio cookie — então o CSRF do Django sempre
 * passa, e a conferência de origem tem de acontecer AQUI, antes disso. O cookie
 * de operador é `SameSite=Lax` de domínio-pai, e Lax não separa subdomínios:
 * sem esta trava, um XSS ou subdomínio tomado em qualquer `*.<zona>` fazia um
 * form POST para `pdv.…/api/v1/backstage/...` com a sessão do operador.
 *
 * Mesma regra do BFF da loja: `Origin` presente e diferente da origem deste
 * app, ou `Sec-Fetch-Site` `cross-site`/`same-site`, é recusa. Pedido sem
 * nenhum dos dois (curl, chamada servidor-a-servidor) segue, como lá — quem
 * não é navegador não carrega o cookie do operador por acidente.
 */
export function isForeignMutationOrigin(event: H3Event): boolean {
  const origin = getRequestHeader(event, "origin");
  const site = getRequestHeader(event, "sec-fetch-site");
  if (site === "cross-site" || site === "same-site") return true;
  return Boolean(origin && origin !== getRequestURL(event).origin);
}

export async function proxyDjangoApi(event: H3Event, path: string) {
  return proxyDjangoPath(event, `/api/v1/${path}`);
}

export async function proxyDjangoPath(event: H3Event, fullPath: string) {
  applyOperatorSecurityHeaders(event);
  if (hasPathTraversal(fullPath)) {
    throw createError({ statusCode: 400, statusMessage: "Bad Request" });
  }
  const config = useRuntimeConfig(event);
  const djangoBaseUrl = resolveDjangoBaseUrl(config.djangoBaseUrl);
  const method = event.method || "GET";
  const isUnsafeMethod = UNSAFE_METHODS.has(method.toUpperCase());
  const normalizedPath = fullPath.endsWith("/") ? fullPath : `${fullPath}/`;
  const target = withQuery(
    `${djangoBaseUrl}${normalizedPath}`,
    getQuery(event),
  );
  const djangoOrigin = new URL(djangoBaseUrl).origin;

  const headers: Record<string, string> = {
    accept: getRequestHeader(event, "accept") || "application/json",
    ...mutationHeaders((name) => getRequestHeader(event, name)),
  };

  let cookie =
    operatorCookieHeaderForDjango(getRequestHeader(event, "cookie")) ||
    undefined;
  if (cookie) headers.cookie = cookie;

  const contentType = getRequestHeader(event, "content-type");
  if (contentType) headers["content-type"] = contentType;

  for (const name of DJANGO_CONDITIONAL_REQUEST_HEADERS) {
    const value = getRequestHeader(event, name);
    if (value) headers[name] = value;
  }

  // Comandos mutantes dependem da mesma key no browser, BFF e Django. Não
  // repassar transformaria um retry de rede em um segundo efeito externo.
  const idempotencyKey = getRequestHeader(event, "idempotency-key");
  if (idempotencyKey) headers["idempotency-key"] = idempotencyKey;

  // O IP do cliente tem de atravessar o BFF, senão TODO visitante anônimo vira
  // um balde de rate limit só. O navegador fala com o Nitro same-origin, e o
  // Nitro abre conexão NOVA para o Django: sem repassar o XFF, o único IP que o
  // Django vê é o de saída deste processo — idêntico para todo mundo. Efeito
  // medido: ~20 chamadas em /auth/request-code/ e ninguém mais entra na loja
  // por uma hora; checkout anônimo em 3/min para a loja INTEIRA.
  //
  // Repassar o valor CRU é seguro porque quem lê conta da DIREITA
  // (`doorman.get_client_ip(trusted_proxy_depth)` e o `NUM_PROXIES` do DRF): o
  // edge da plataforma acrescenta o IP real à direita, então um XFF forjado
  // pelo cliente entra à esquerda e não desloca a contagem.
  const forwardedFor = getRequestHeader(event, "x-forwarded-for");
  if (forwardedFor) headers["x-forwarded-for"] = forwardedFor;

  // Só repassar não basta: este BFF chama o `api.` pela rede pública, e a borda
  // de lá acrescenta o IP de SAÍDA deste processo à direita. Contando da
  // direita, o Django gravava esse IP (igual para todo operador) na trilha de
  // acesso e no aviso "Sua conta foi usada". O segredo autoriza o Django a ler
  // um salto a mais — e só a quem o tem, senão qualquer cliente direto escolheria
  // o IP que fica gravado. Vem da config do servidor (NUXT_DJANGO_PROXY_SECRET),
  // nunca de cabeçalho do navegador; vazio = desligado, e o app que não recebe a
  // env continua exatamente como antes.
  const proxySecret = String(config.djangoProxySecret || "");
  if (proxySecret) headers["x-shopman-proxy-secret"] = proxySecret;

  if (isUnsafeMethod) {
    if (isForeignMutationOrigin(event)) {
      throw createError({
        statusCode: 403,
        statusMessage: "Origem não autorizada.",
      });
    }
    headers.origin = djangoOrigin;
    headers.referer = `${djangoOrigin}/`;
  }

  const clientCsrfHeader =
    getRequestHeader(event, "x-csrftoken") ||
    getRequestHeader(event, "x-csrf-token");
  const csrfCookie = csrfTokenFromCookieHeader(cookie);
  if (csrfCookie) headers["x-csrftoken"] = decodeURIComponent(csrfCookie);
  else if (clientCsrfHeader) headers["x-csrftoken"] = clientCsrfHeader;

  if (isUnsafeMethod && !headers["x-csrftoken"]) {
    const csrfOutcome = await ensureDjangoCsrfCookie(event, djangoBaseUrl, cookie).then(
      (csrf) => ({ csrf, failure: null as unknown }),
      (failure: unknown) => ({ csrf: null, failure }),
    );
    if (!csrfOutcome.csrf) {
      return respondUpstreamFailure(event, isTimeoutError(csrfOutcome.failure) ? "upstream_timeout" : "upstream_unreachable");
    }
    const csrf = csrfOutcome.csrf;
    cookie = csrf.cookie;
    if (cookie) headers.cookie = cookie;
    if (csrf.token) headers["x-csrftoken"] = csrf.token;
  }

  const body = ["GET", "HEAD"].includes(method)
    ? undefined
    : await readRawBody(event, false);

  const outcome = await $fetch
    .raw(target, {
      method,
      headers,
      body,
      ignoreResponseError: true,
      redirect: "manual",
      // Sem prazo, um Django que não responde pendurava o operador até o TCP
      // desistir (minutos). O cliente do PDV espera um pouco mais que isto, para
      // a resposta que chega ser a do BFF, com o código que diz o que houve.
      signal: AbortSignal.timeout(DJANGO_UPSTREAM_TIMEOUT_MS),
    })
    .then(
      (answer) => ({ answer, failure: null as unknown }),
      (failure: unknown) => ({ answer: null, failure }),
    );
  if (!outcome.answer) {
    return respondUpstreamFailure(event, isTimeoutError(outcome.failure) ? "upstream_timeout" : "upstream_unreachable");
  }
  const response = outcome.answer;

  // 502/503/504 em HTML da borda da plataforma quando o contêiner do Django está
  // fora (deploy, reinício): não é resposta do Django. O navegador precisa saber
  // que é o caminho, não um erro da operação.
  if (isEdgeGatewayFailure(response.status, response.headers)) {
    return respondUpstreamFailure(event, "upstream_unavailable");
  }

  // Sanidade de contrato: o Django carimba /api/v1/ com X-API-Version; major
  // divergente vira warning estruturado no Nitro (apiVersion.ts ao lado,
  // auto-importado) — nunca bloqueia a resposta.
  warnOnApiVersionMismatch(response.headers.get("x-api-version"), {
    path: normalizedPath,
  });

  const setCookie = response.headers.get("set-cookie");
  if (setCookie) {
    for (const cookieHeader of splitCookiesString(setCookie)) {
      // Só o "Sair" apaga a sessão no navegador: a resposta atrasada de uma
      // requisição com o cookie velho não derruba quem acabou de entrar (#3170).
      if (!forwardsSessionCookie(cookieHeader, normalizedPath)) continue;
      const requestUrl = getRequestURL(event);
      const browserCookieHeader = operatorSetCookieHeaderForBrowser(
        cookieHeader,
        {
          hostname: requestUrl.hostname,
          protocol: requestUrl.protocol,
        },
      );
      if (!browserCookieHeader) continue;
      appendResponseHeader(event, "set-cookie", browserCookieHeader);
    }
  }

  const location = response.headers.get("location");
  if (location && isSafeDjangoLocation(location))
    setResponseHeader(event, "location", location);

  const responseContentType = response.headers.get("content-type");
  if (responseContentType)
    setResponseHeader(event, "content-type", responseContentType);

  // Allowlist operacional: o browser precisa saber quando repetir e qual
  // receipt/request citar, sem espelhar headers arbitrários do upstream.
  for (const name of DJANGO_OPERATIONAL_RESPONSE_HEADERS) {
    const value = response.headers.get(name);
    if (value) setResponseHeader(event, name, value);
  }

  // O upstream pode variar também por idioma/encoding; preservamos essa informação,
  // mas nunca aceitamos que uma resposta de operador se torne pública/cacheável.
  applyPrivateNoStore(event, response.headers.get("vary"));

  setResponseStatus(event, response.status);
  return response._data;
}
