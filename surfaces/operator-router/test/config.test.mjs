import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, test } from "node:test";
import {
  ConfigError,
  DEFAULT_GROUPS_FILE,
  buildChildEnv,
  loadGroups,
  loadRuntimeConfig,
  resolveGroup,
} from "../src/config.mjs";
import { backoffDelay } from "../src/supervisor.mjs";
import { fakeGroup } from "./helpers.mjs";

const groups = loadGroups(DEFAULT_GROUPS_FILE);
const floor = resolveGroup(groups, "operator-floor");
const office = resolveGroup(groups, "operator-office");
const app = (group, id) => group.apps.find((a) => a.id === id);

// Quem mora em cada grupo é o registro único das superfícies que diz.
const registry = JSON.parse(readFileSync(new URL("../../registry.json", import.meta.url), "utf8"));
const registered = (group) =>
  Object.values(registry.surfaces).filter((s) => s.service === group).map((s) => s.dir).sort();

test("os dois grupos da decisão de 17/09, sem app repetido nem de fora", () => {
  assert.deepEqual(floor.apps.map((a) => a.surface).sort(), registered("operator-floor"));
  assert.deepEqual(office.apps.map((a) => a.surface).sort(), registered("operator-office"));
  assert.equal(app(office, "marketing").readyPath, "/health/ready");
  assert.ok(!JSON.stringify(groups).includes("storefront"), "storefront não entra em grupo");
});

test("grupo ausente ou desconhecido é erro de boot", () => {
  assert.throws(() => resolveGroup(groups, ""), ConfigError);
  assert.throws(() => resolveGroup(groups, "operator-everything"), ConfigError);
});

test("cada app tem o seu caminho de um nível, e a tela inicial do sistema mora na raiz do chão", () => {
  assert.deepEqual(
    Object.fromEntries([...floor.apps, ...office.apps].map((a) => [a.id, a.path])),
    { pos: "/pdv", kds: "/cozinha", orders: "/gestor", production: "/prod", hub: "/", marketing: "/mkt", bi: "/bi", purchase: "/compras" },
  );
});

test("env do filho: prefixo é privado do app, sem prefixo é do grupo, prefixo vence", () => {
  const env = {
    PATH: "/bin",
    SHOPMAN_ENVIRONMENT: "staging",
    NUXT_DJANGO_BASE_URL: "https://api.x",
    NUXT_PUBLIC_OPERATOR_HUB_URL: "https://central.x",
    POS__NUXT_PUBLIC_ORDERS_URL: "https://gestor.x/",
    POS__NUXT_PUBLIC_OPERATOR_HUB_URL: "https://central-pos.x",
    HUB__NUXT_PUBLIC_POS_URL: "https://pdv.x/",
    OPERATOR_GROUP: "operator-floor",
    PORT: "3000",
    HOST: "0.0.0.0",
  };
  const pos = buildChildEnv({ app: app(floor, "pos"), group: floor, groups, env, port: 3101 });
  const kds = buildChildEnv({ app: app(floor, "kds"), group: floor, groups, env, port: 3102 });
  const hub = buildChildEnv({ app: app(floor, "hub"), group: floor, groups, env, port: 3105 });

  assert.equal(pos.NUXT_PUBLIC_ORDERS_URL, "https://gestor.x/");
  assert.equal(pos.NUXT_PUBLIC_OPERATOR_HUB_URL, "https://central-pos.x", "prefixo vence o grupo");
  assert.equal(pos.NUXT_PUBLIC_POS_URL, undefined, "env do hub não vaza para o PDV");
  assert.equal(kds.NUXT_PUBLIC_ORDERS_URL, undefined, "env do PDV não vaza para o KDS");
  assert.equal(kds.NUXT_PUBLIC_OPERATOR_HUB_URL, "https://central.x");
  assert.equal(hub.NUXT_PUBLIC_POS_URL, "https://pdv.x/");

  for (const child of [pos, kds, hub]) {
    assert.equal(child.NUXT_DJANGO_BASE_URL, "https://api.x");
    assert.equal(child.SHOPMAN_ENVIRONMENT, "staging");
    assert.equal(child.HOST, "127.0.0.1");
    assert.equal(child.NITRO_HOST, "127.0.0.1");
    assert.equal(child.PORT, child.NITRO_PORT);
    assert.ok(!Object.keys(child).some((k) => k.includes("__")), "nenhuma chave prefixada chega crua");
    assert.ok(!Object.keys(child).some((k) => k.startsWith("OPERATOR_")), "config do roteador não chega ao app");
  }
  assert.equal(pos.PORT, "3101");
  assert.equal(kds.PORT, "3102");
});

test("tamanho do contêiner (medidor de capacidade) chega igual a TODOS os filhos do grupo", () => {
  const env = { SHOPMAN_CONTAINER_MEMORY_LIMIT_BYTES: "1073741824", SHOPMAN_CONTAINER_CPU_CORES: "1" };
  for (const group of [floor, office]) {
    group.apps.forEach((child, index) => {
      const built = buildChildEnv({ app: child, group, groups, env, port: 3101 + index });
      assert.equal(built.SHOPMAN_CONTAINER_MEMORY_LIMIT_BYTES, "1073741824", `${child.id} sem limite de memória`);
      assert.equal(built.SHOPMAN_CONTAINER_CPU_CORES, "1", `${child.id} sem núcleos`);
    });
  }
});

test("env do filho: erros que não podem passar calados", () => {
  const build = (env) => buildChildEnv({ app: app(floor, "pos"), group: floor, groups, env, port: 3101 });
  assert.throws(() => build({ PDV__NUXT_PUBLIC_ORDERS_URL: "x" }), /PDV__ não é app/);
  assert.throws(() => build({ MARKETING__NUXT_PUBLIC_X: "x" }), /marketing não pertence ao grupo operator-floor/);
  assert.throws(() => build({ POS__PORT: "9999" }), /definida pelo launcher/);
  // Chave com `__` que não é de runtime de app e não nomeia app: é do grupo.
  assert.equal(build({ FOO__BAR: "1" }).FOO__BAR, "1");
});

test("backoff dobra até o teto", () => {
  assert.deepEqual([0, 1, 2, 3, 10].map((n) => backoffDelay(n, 500, 30000)), [500, 1000, 2000, 4000, 30000]);
});

describe("caminho por app (ADR-052)", () => {
  const apps = [
    { id: "hub", surface: "hub-nuxt", path: "/" },
    { id: "pos", surface: "pos-nuxt", path: "/pdv" },
  ];

  test("o filho recebe a base do caminho e as sondas ficam sob ela", () => {
    const config = loadRuntimeConfig(fakeGroup({ apps }).env);
    const pos = config.apps.find((a) => a.id === "pos");
    assert.equal(pos.path, "/pdv");
    assert.equal(pos.env.NUXT_APP_BASE_URL, "/pdv/");
    assert.equal(pos.livePath, "/pdv/health/live");
    const hub = config.apps.find((a) => a.id === "hub");
    assert.equal(hub.env.NUXT_APP_BASE_URL, "/");
    assert.equal(hub.livePath, "/health/live");
  });

  test("o NUXT_APP_BASE_URL do grupo não derruba o boot: o caminho de cada app vence", () => {
    const config = loadRuntimeConfig(fakeGroup({ apps, extraEnv: { NUXT_APP_BASE_URL: "/" } }).env);
    assert.equal(config.apps.find((a) => a.id === "pos").env.NUXT_APP_BASE_URL, "/pdv/");
    assert.equal(config.apps.find((a) => a.id === "hub").env.NUXT_APP_BASE_URL, "/");
  });

  for (const [label, options, pattern] of [
    ["caminho de dois níveis", { apps: [{ id: "pos", surface: "pos-nuxt", path: "/a/b" }] }, /um nível/],
    ["caminho repetido", { apps: [{ id: "pos", surface: "pos-nuxt", path: "/x" }, { id: "hub", surface: "hub-nuxt", path: "/x" }] }, /para pos e hub/],
    ["caminho das sondas", { apps: [{ id: "pos", surface: "pos-nuxt", path: "/health" }] }, /sondas/],
    ["duas raízes", { apps: [{ id: "hub", surface: "hub-nuxt", path: "/" }, { id: "pos", surface: "pos-nuxt", path: "/" }] }, /para hub e pos/],
    ["entry (saiu: a raiz é o app de caminho /)", { apps, entry: "hub" }, /entry` saiu/],
    ["base contraditória", { apps, extraEnv: { POS__NUXT_APP_BASE_URL: "/" } }, /contradiz/],
  ]) {
    test(`erro de boot: ${label}`, () => {
      assert.throws(() => loadRuntimeConfig(fakeGroup(options).env), pattern);
    });
  }

  for (const key of ["OPERATOR_HOSTS", "OPERATOR_PATHS", "OPERATOR_SUITE_HOSTS", "OPERATOR_SUITE_ENTRY", "OPERATOR_SUITE_OUTPUT"]) {
    test(`spec de antes da virada reprova o boot: ${key}`, () => {
      assert.throws(() => loadRuntimeConfig(fakeGroup({ apps, extraEnv: { [key]: "x" } }).env), /saíram na virada/);
    });
  }
});
