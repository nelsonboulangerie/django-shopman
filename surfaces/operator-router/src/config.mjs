// Configuração do grupo: quais apps, em que Host, com que variáveis.
//
// Tudo aqui é função pura sobre (groups.json, env). Erro de configuração é
// ERRO DE BOOT: o processo sai com código ≠ 0 e o deploy da DigitalOcean
// reprova, com o motivo no log. Um grupo que sobe "meio configurado" é o modo
// de falhar que se descobre no balcão.

import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
export const DEFAULT_GROUPS_FILE = join(HERE, "..", "groups.json");
export const DEFAULT_APPS_DIR = join(HERE, "..", "..", "apps");

export const LIVE_PATH = "/health/live";
export const READY_PATH = "/health/ready";

// Chaves que o launcher DEFINE para cada filho. Herdar do container faria dois
// Nitro disputarem a mesma porta; aceitar por prefixo (`POS__PORT`) seria abrir
// a mesma porta por outro caminho.
const RESERVED_CHILD_KEYS = new Set(["PORT", "HOST", "NITRO_PORT", "NITRO_HOST"]);

// Configuração do próprio roteador. Não é da conta de app nenhum.
const ROUTER_KEY = /^OPERATOR_(GROUP|GROUPS_FILE|HOSTS|APPS_DIR|CHILD_PORT_BASE|HEALTH_|SHUTDOWN_|RESTART_|PATHS|SUITE_)/;

// `<APP>__<CHAVE>`: o prefixo é o id do app em maiúsculas.
const PREFIXED = /^([A-Z][A-Z0-9]*)__(.+)$/;
// Chave que parece destinada a um app (runtime do Nuxt/Nitro/Node). Com prefixo
// desconhecido, é quase sempre erro de digitação (`PDV__` no lugar de `POS__`)
// e, se passasse calada, o app subiria sem a URL que o operador precisa.
const APP_LOOKING = /^(NUXT_|NITRO_|NODE_)/;

export class ConfigError extends Error {
  constructor(message) {
    super(message);
    this.name = "ConfigError";
  }
}

export function loadGroups(file = DEFAULT_GROUPS_FILE) {
  return JSON.parse(readFileSync(file, "utf8"));
}

export function envPrefix(appId) {
  return `${appId.toUpperCase()}__`;
}

/** Todos os ids de app de todos os grupos — para reconhecer prefixo de OUTRO grupo. */
export function allAppIds(groups) {
  return Object.values(groups).flatMap((group) => group.apps.map((app) => app.id));
}

export function resolveGroup(groups, name) {
  if (!name) throw new ConfigError("OPERATOR_GROUP ausente: o container não sabe que grupo é.");
  const group = groups[name];
  if (!group) {
    throw new ConfigError(
      `OPERATOR_GROUP=${name} desconhecido; grupos: ${Object.keys(groups).join(", ")}.`,
    );
  }
  const ids = new Set();
  for (const app of group.apps) {
    if (!/^[a-z][a-z0-9]*$/.test(app.id)) throw new ConfigError(`id de app inválido: ${app.id}`);
    if (ids.has(app.id)) throw new ConfigError(`app repetido no grupo ${name}: ${app.id}`);
    ids.add(app.id);
  }
  return { name, apps: group.apps };
}

/** Host sem porta, minúsculo. `[::1]:3000` → `[::1]`. */
export function normalizeHost(raw) {
  if (!raw) return "";
  const value = String(raw).trim().toLowerCase();
  if (value.startsWith("[")) {
    const end = value.indexOf("]");
    return end === -1 ? value : value.slice(0, end + 1);
  }
  const colon = value.indexOf(":");
  return colon === -1 ? value : value.slice(0, colon);
}

/**
 * `OPERATOR_HOSTS="pos=pdv.boulangerie.com.br,kds=kds.boulangerie.com.br"`.
 * Um app pode ter mais de um host (`pos=pdv.x,pos=pdv.localhost`). Todo app do
 * grupo precisa de pelo menos um; host de app fora do grupo é erro.
 */
export function parseHosts(raw, group) {
  const ids = new Set(group.apps.map((app) => app.id));
  const byHost = new Map();
  const hostsByApp = new Map(group.apps.map((app) => [app.id, []]));
  for (const pair of String(raw || "").split(",").map((p) => p.trim()).filter(Boolean)) {
    const eq = pair.indexOf("=");
    if (eq <= 0) throw new ConfigError(`OPERATOR_HOSTS: par sem "app=host": ${pair}`);
    const id = pair.slice(0, eq).trim();
    const host = normalizeHost(pair.slice(eq + 1));
    if (!ids.has(id)) throw new ConfigError(`OPERATOR_HOSTS: app ${id} não pertence ao grupo ${group.name}.`);
    if (!host) throw new ConfigError(`OPERATOR_HOSTS: host vazio para ${id}.`);
    if (byHost.has(host) && byHost.get(host) !== id) {
      throw new ConfigError(`OPERATOR_HOSTS: ${host} aponta para ${byHost.get(host)} e ${id}.`);
    }
    byHost.set(host, id);
    hostsByApp.get(id).push(host);
  }
  const orphans = [...hostsByApp].filter(([, hosts]) => hosts.length === 0).map(([id]) => id);
  if (orphans.length) {
    throw new ConfigError(`OPERATOR_HOSTS sem host para: ${orphans.join(", ")} (grupo ${group.name}).`);
  }
  return { byHost, hostsByApp };
}

/**
 * Modo por caminho (ADR-052): a suíte num hostname só, um caminho por app.
 *
 * `OPERATOR_PATHS="hub=/central,pos=/pdv"` monta cada app no seu caminho; o app recebe
 * `NUXT_APP_BASE_URL=/<caminho>/` (e tem de ter sido construído com o mesmo valor).
 * `OPERATOR_SUITE_HOSTS="sistema.boulangerie.com.br"` são os hostnames em que o caminho
 * decide o app. `OPERATOR_SUITE_ENTRY=hub` é quem recebe a raiz `/`.
 *
 * Sem `OPERATOR_PATHS`, nada disto existe: o roteador é o de sempre, por Host. É assim
 * que o protótipo vai ao `main` sem mudar o que está no ar.
 */
export function parsePaths(env, group) {
  const raw = String(env.OPERATOR_PATHS || "").trim();
  const suiteHosts = String(env.OPERATOR_SUITE_HOSTS || "")
    .split(",")
    .map((host) => normalizeHost(host))
    .filter(Boolean);
  const entryId = String(env.OPERATOR_SUITE_ENTRY || "").trim();
  if (!raw) {
    if (suiteHosts.length || entryId) {
      throw new ConfigError("OPERATOR_SUITE_HOSTS/OPERATOR_SUITE_ENTRY sem OPERATOR_PATHS: o hostname da suíte não teria app nenhum.");
    }
    return { pathByApp: new Map(), suiteHosts: [], entryId: null };
  }
  const ids = new Set(group.apps.map((app) => app.id));
  const pathByApp = new Map();
  const appByPath = new Map();
  for (const pair of raw.split(",").map((p) => p.trim()).filter(Boolean)) {
    const eq = pair.indexOf("=");
    if (eq <= 0) throw new ConfigError(`OPERATOR_PATHS: par sem "app=/caminho": ${pair}`);
    const id = pair.slice(0, eq).trim();
    const path = pair.slice(eq + 1).trim();
    if (!ids.has(id)) throw new ConfigError(`OPERATOR_PATHS: app ${id} não pertence ao grupo ${group.name}.`);
    if (!/^\/[a-z][a-z0-9-]*$/.test(path)) {
      throw new ConfigError(`OPERATOR_PATHS: ${id}=${path} não é um caminho de um nível (ex.: /pdv).`);
    }
    if (path === "/health") throw new ConfigError("OPERATOR_PATHS: /health é das sondas do grupo.");
    if (pathByApp.has(id)) throw new ConfigError(`OPERATOR_PATHS: ${id} com dois caminhos.`);
    if (appByPath.has(path)) throw new ConfigError(`OPERATOR_PATHS: ${path} para ${appByPath.get(path)} e ${id}.`);
    pathByApp.set(id, path);
    appByPath.set(path, id);
  }
  if (!suiteHosts.length) throw new ConfigError("OPERATOR_PATHS sem OPERATOR_SUITE_HOSTS: em que hostname o caminho decide?");
  if (entryId && !pathByApp.has(entryId)) {
    throw new ConfigError(`OPERATOR_SUITE_ENTRY=${entryId} não tem caminho em OPERATOR_PATHS.`);
  }
  return { pathByApp, suiteHosts, entryId: entryId || null };
}

/**
 * O ambiente de UM filho. Regra (documentada na ADR-030 e no README):
 *
 * 1. `<APP>__<CHAVE>` chega a ESTE app como `<CHAVE>`, e a nenhum outro.
 * 2. Chave sem prefixo de app é do GRUPO: chega a todos os filhos. É onde
 *    moram as envs do nível do app na DO e as que os apps do grupo têm com o
 *    mesmo valor (`NUXT_DJANGO_BASE_URL`, `NUXT_DJANGO_PROXY_SECRET`...).
 * 3. O prefixo vence a chave do grupo.
 * 4. `PORT`/`HOST`/`NITRO_PORT`/`NITRO_HOST` são do launcher; `OPERATOR_*` é
 *    do roteador. Nenhum dos dois chega ao app.
 *
 * Falha alto (ConfigError) para: prefixo de app de OUTRO grupo (spec copiado
 * errado), prefixo desconhecido em chave de runtime (`PDV__NUXT_...`) e
 * tentativa de fixar chave reservada por prefixo.
 */
export function buildChildEnv({ app, group, groups, env, port }) {
  const everyId = new Set(allAppIds(groups));
  const groupIds = new Set(group.apps.map((a) => a.id));
  const shared = {};
  const own = {};
  for (const [key, value] of Object.entries(env)) {
    if (value === undefined) continue;
    if (ROUTER_KEY.test(key)) continue;
    const match = PREFIXED.exec(key);
    if (match) {
      const id = match[1].toLowerCase();
      const inner = match[2];
      if (groupIds.has(id)) {
        if (RESERVED_CHILD_KEYS.has(inner)) {
          throw new ConfigError(`${key}: ${inner} é definida pelo launcher, não por app.`);
        }
        if (id === app.id) own[inner] = value;
        continue;
      }
      if (everyId.has(id)) {
        throw new ConfigError(`${key}: ${id} não pertence ao grupo ${group.name}.`);
      }
      if (APP_LOOKING.test(inner)) {
        throw new ConfigError(`${key}: prefixo ${match[1]}__ não é app de grupo nenhum.`);
      }
    }
    if (RESERVED_CHILD_KEYS.has(key)) continue;
    shared[key] = value;
  }
  return {
    ...shared,
    ...own,
    HOST: "127.0.0.1",
    PORT: String(port),
    NITRO_HOST: "127.0.0.1",
    NITRO_PORT: String(port),
  };
}

function intFrom(env, key, fallback) {
  const raw = env[key];
  if (raw === undefined || raw === "") return fallback;
  const value = Number.parseInt(raw, 10);
  if (!Number.isFinite(value) || value < 0) throw new ConfigError(`${key}=${raw} não é inteiro ≥ 0.`);
  return value;
}

/** Tudo o que o main precisa, validado. Lança ConfigError. */
export function loadRuntimeConfig(env = process.env) {
  const groups = loadGroups(env.OPERATOR_GROUPS_FILE || DEFAULT_GROUPS_FILE);
  const group = resolveGroup(groups, env.OPERATOR_GROUP);
  const hosts = parseHosts(env.OPERATOR_HOSTS, group);
  const paths = parsePaths(env, group);
  for (const host of paths.suiteHosts) {
    if (hosts.byHost.has(host)) {
      throw new ConfigError(`OPERATOR_SUITE_HOSTS: ${host} já é host do app ${hosts.byHost.get(host)}.`);
    }
  }
  const appsDir = resolve(env.OPERATOR_APPS_DIR || DEFAULT_APPS_DIR);
  const portBase = intFrom(env, "OPERATOR_CHILD_PORT_BASE", 3100);
  // Gêmeo (ADR-052, custo zero): com `OPERATOR_SUITE_OUTPUT=.output-suite`, o app montado
  // num caminho NÃO troca o processo de hoje. O filho de sempre segue na raiz, atendendo o
  // subdomínio como antes, e um SEGUNDO filho, do build com a base do caminho
  // (`<surface>/.output-suite`), atende só o hostname da suíte. Sem a env, o app montado é
  // um processo só, e o subdomínio antigo ganha o prefixo (o modo do protótipo).
  const suiteOutput = String(env.OPERATOR_SUITE_OUTPUT || "").trim();
  if (suiteOutput && !/^\.[a-z0-9][a-z0-9.-]*$/.test(suiteOutput)) {
    throw new ConfigError(`OPERATOR_SUITE_OUTPUT=${suiteOutput} não é um diretório de build (ex.: .output-suite).`);
  }
  if (suiteOutput && !paths.pathByApp.size) {
    throw new ConfigError("OPERATOR_SUITE_OUTPUT sem OPERATOR_PATHS: não há app para ter gêmeo.");
  }
  // Os links entre apps, vistos de dentro da suíte: o Django e o spec dizem o subdomínio
  // (`https://pdv.boulangerie.com.br`), e segui-lo é SAIR da instalação única (o dono, no
  // ar, voltou à Central pelo PDV e o telefone propôs instalar "Nelson · Central",
  // 01/12/2026). O gêmeo recebe `host → caminho` de cada app montado; o kit troca o
  // endereço (`suiteHref`, `operator-kit/app/presentation/appLaunch.ts`).
  const suiteLinks = {};
  for (const [id, path] of paths.pathByApp) {
    for (const host of hosts.hostsByApp.get(id) || []) suiteLinks[host] = `${path}/`;
  }
  const mountedApp = ({ app, port, path, output, id, hostsOfChild, suite = false }) => {
    const childEnv = buildChildEnv({ app, group, groups, env, port });
    if (suite) childEnv.NUXT_PUBLIC_OPERATOR_SUITE_LINKS = JSON.stringify(suiteLinks);
    if (path) {
      // O caminho do app é UM: o roteador o impõe ao filho, e um `<APP>__NUXT_APP_BASE_URL`
      // diferente seria o app gerando links para um lugar onde o roteador não o procura.
      // Só o valor PRÓPRIO do app conta: o do grupo (o spec vivo tem `NUXT_APP_BASE_URL=/`
      // para todos) é o default que o caminho substitui, e recusá-lo derrubaria o boot.
      const base = `${path}/`;
      const own = env[`${envPrefix(app.id)}NUXT_APP_BASE_URL`];
      if (own && own !== base) {
        throw new ConfigError(`${app.id}: ${envPrefix(app.id)}NUXT_APP_BASE_URL=${own} contradiz OPERATOR_PATHS (${base}).`);
      }
      childEnv.NUXT_APP_BASE_URL = base;
    }
    return {
      id,
      surface: app.surface,
      port,
      path,
      entry: join(appsDir, app.surface, output, "server", "index.mjs"),
      // Montado num caminho, o Nitro serve até as sondas sob o prefixo.
      livePath: `${path || ""}${app.livePath || LIVE_PATH}`,
      readyPath: `${path || ""}${app.readyPath || app.livePath || LIVE_PATH}`,
      hosts: hostsOfChild,
      env: childEnv,
    };
  };
  const apps = group.apps.map((app, index) => mountedApp({
    app,
    id: app.id,
    port: portBase + 1 + index,
    path: suiteOutput ? null : paths.pathByApp.get(app.id) || null,
    output: ".output",
    hostsOfChild: hosts.hostsByApp.get(app.id),
  }));
  if (suiteOutput) {
    group.apps.filter((app) => paths.pathByApp.has(app.id)).forEach((app, index) => {
      apps.push(mountedApp({
        app,
        id: `${app.id}-suite`,
        port: portBase + 1 + group.apps.length + index,
        path: paths.pathByApp.get(app.id),
        output: suiteOutput,
        hostsOfChild: paths.suiteHosts,
        suite: true,
      }));
    });
  }
  const entryId = paths.entryId && suiteOutput ? `${paths.entryId}-suite` : paths.entryId;
  return {
    group: group.name,
    apps,
    byHost: hosts.byHost,
    suiteHosts: paths.suiteHosts,
    entryId,
    listenPort: intFrom(env, "PORT", 3000),
    listenHost: env.HOST || "0.0.0.0",
    healthCacheMs: intFrom(env, "OPERATOR_HEALTH_CACHE_MS", 2000),
    healthTimeoutMs: intFrom(env, "OPERATOR_HEALTH_TIMEOUT_MS", 2000),
    drainDelayMs: intFrom(env, "OPERATOR_SHUTDOWN_DRAIN_DELAY_MS", 3000),
    shutdownGraceMs: intFrom(env, "OPERATOR_SHUTDOWN_GRACE_MS", 15000),
    childKillAfterMs: intFrom(env, "OPERATOR_SHUTDOWN_CHILD_KILL_MS", 5000),
    restartBaseMs: intFrom(env, "OPERATOR_RESTART_BASE_MS", 500),
    restartMaxMs: intFrom(env, "OPERATOR_RESTART_MAX_MS", 30000),
    restartStableMs: intFrom(env, "OPERATOR_RESTART_STABLE_MS", 60000),
  };
}
