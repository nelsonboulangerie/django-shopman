// Configuração do grupo: quais apps, em que caminho, com que variáveis.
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
const ROUTER_KEY = /^OPERATOR_(GROUP|GROUPS_FILE|APPS_DIR|CHILD_PORT_BASE|HEALTH_|SHUTDOWN_|RESTART_)/;

// O roteamento por Host e o gêmeo da suíte saíram na virada (ADR-052, sem legado,
// 01/12/2026): o caminho de cada app mora no groups.json. Spec que ainda traz estas
// chaves é de antes da virada, e subir com ele seria servir o endereço que já não existe;
// o boot reprova e a plataforma mantém o deploy anterior no ar.
const RETIRED_KEYS = ["OPERATOR_HOSTS", "OPERATOR_PATHS", "OPERATOR_SUITE_HOSTS", "OPERATOR_SUITE_ENTRY", "OPERATOR_SUITE_OUTPUT"];
// Um nível (`/pdv`), ou a raiz (`/`): o app de raiz atende o que nenhum outro caminho
// pega (a tela inicial do sistema, ADR-052).
const PATH = /^\/(?:[a-z][a-z0-9-]*)?$/;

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
  const paths = new Map();
  for (const app of group.apps) {
    if (!/^[a-z][a-z0-9]*$/.test(app.id)) throw new ConfigError(`id de app inválido: ${app.id}`);
    if (ids.has(app.id)) throw new ConfigError(`app repetido no grupo ${name}: ${app.id}`);
    ids.add(app.id);
    if (!PATH.test(String(app.path || ""))) {
      throw new ConfigError(`${app.id}: caminho ${app.path ?? "(nenhum)"} não é de um nível (ex.: /pdv) nem a raiz (/).`);
    }
    if (app.path === "/health") throw new ConfigError("/health é das sondas do grupo.");
    if (paths.has(app.path)) throw new ConfigError(`caminho ${app.path} para ${paths.get(app.path)} e ${app.id}.`);
    paths.set(app.path, app.id);
  }
  if ("entry" in group) {
    throw new ConfigError(`grupo ${name}: \`entry\` saiu; a tela inicial é o app de caminho /.`);
  }
  return { name, apps: group.apps };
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
  const retired = RETIRED_KEYS.filter((key) => env[key] !== undefined);
  if (retired.length) {
    throw new ConfigError(`${retired.join(", ")}: saíram na virada (o caminho de cada app está no groups.json); tire-as do spec.`);
  }
  const groups = loadGroups(env.OPERATOR_GROUPS_FILE || DEFAULT_GROUPS_FILE);
  const group = resolveGroup(groups, env.OPERATOR_GROUP);
  const appsDir = resolve(env.OPERATOR_APPS_DIR || DEFAULT_APPS_DIR);
  const portBase = intFrom(env, "OPERATOR_CHILD_PORT_BASE", 3100);
  const apps = group.apps.map((app, index) => {
    const port = portBase + 1 + index;
    const childEnv = buildChildEnv({ app, group, groups, env, port });
    // O caminho do app é UM, e o build já o traz (Dockerfile.operator-group). O roteador o
    // impõe ao filho; um `<APP>__NUXT_APP_BASE_URL` diferente seria o app gerando links
    // para um lugar onde o roteador não o procura.
    const prefix = app.path === "/" ? "" : app.path;
    const base = `${prefix}/`;
    const own = env[`${envPrefix(app.id)}NUXT_APP_BASE_URL`];
    if (own && own !== base) {
      throw new ConfigError(`${app.id}: ${envPrefix(app.id)}NUXT_APP_BASE_URL=${own} contradiz o caminho ${base}.`);
    }
    childEnv.NUXT_APP_BASE_URL = base;
    return {
      id: app.id,
      surface: app.surface,
      port,
      path: app.path,
      entry: join(appsDir, app.surface, ".output", "server", "index.mjs"),
      // Montado num caminho, o Nitro serve até as sondas sob o prefixo.
      livePath: `${prefix}${app.livePath || LIVE_PATH}`,
      readyPath: `${prefix}${app.readyPath || app.livePath || LIVE_PATH}`,
      env: childEnv,
    };
  });
  return {
    group: group.name,
    apps,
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
