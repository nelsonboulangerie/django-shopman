import assert from "node:assert/strict";
import { request } from "node:http";
import { connect } from "node:net";
import { after, before, describe, test } from "node:test";
import { loadRuntimeConfig } from "../src/config.mjs";
import { createRouter, stripHopByHop } from "../src/router.mjs";
import { Supervisor } from "../src/supervisor.mjs";
import { fakeGroup, freePort, freePortBase, http, sleep, waitFor } from "./helpers.mjs";

const quiet = () => {};

test("stripHopByHop remove só o que é da conexão", () => {
  const out = stripHopByHop([
    "Connection", "keep-alive, X-Private-Hop",
    "Keep-Alive", "timeout=5",
    "Transfer-Encoding", "chunked",
    "X-Private-Hop", "1",
    "Content-Security-Policy", "script-src 'nonce-a'",
    "Set-Cookie", "a=1",
    "Set-Cookie", "b=2",
    "X-Forwarded-For", "1.2.3.4, 5.6.7.8",
  ]);
  assert.deepEqual(out, [
    "Content-Security-Policy", "script-src 'nonce-a'",
    "Set-Cookie", "a=1",
    "Set-Cookie", "b=2",
    "X-Forwarded-For", "1.2.3.4, 5.6.7.8",
  ]);
});

describe("roteador com dois Nitro de verdade (processos filhos)", () => {
  let config;
  let supervisor;
  let router;
  let port;

  before(async () => {
    const base = await freePortBase(2);
    const { env } = fakeGroup({
      apps: [
        { id: "alpha", surface: "alpha-nuxt", host: "alpha.test" },
        { id: "beta", surface: "beta-nuxt", host: "beta.test", readyPath: "/health/ready" },
      ],
      extraEnv: {
        OPERATOR_CHILD_PORT_BASE: String(base),
        FAKE_ECHO_ENV: "SHARED_THING,ONLY_ALPHA,ONLY_BETA",
        SHARED_THING: "grupo",
        ALPHA__ONLY_ALPHA: "a",
        BETA__ONLY_BETA: "b",
      },
    });
    config = loadRuntimeConfig(env);
    supervisor = new Supervisor({ apps: config.apps, restartBaseMs: 100, restartMaxMs: 400, logger: quiet });
    router = createRouter({ group: config.group, apps: config.apps, byHost: config.byHost, supervisor, healthCacheMs: 0, logger: quiet });
    port = await freePort();
    supervisor.start();
    await new Promise((r) => router.server.listen(port, "127.0.0.1", r));
    await waitFor(() => supervisor.state("alpha") === "up" && supervisor.state("beta") === "up");
  });

  after(async () => {
    router.server.closeAllConnections();
    router.server.close();
    await supervisor.stopAll({ killAfterMs: 1000 });
  });

  test("Host decide o app; porta no Host não atrapalha; env de um não chega ao outro", async () => {
    const a = JSON.parse((await http({ port, host: "alpha.test", path: "/echo" })).body);
    const b = JSON.parse((await http({ port, host: "BETA.test:443", path: "/echo" })).body);
    assert.equal(a.app, "alpha");
    assert.equal(b.app, "beta");
    assert.deepEqual(a.env, { SHARED_THING: "grupo", ONLY_ALPHA: "a", ONLY_BETA: null });
    assert.deepEqual(b.env, { SHARED_THING: "grupo", ONLY_ALPHA: null, ONLY_BETA: "b" });
    assert.notEqual(a.port, b.port);
    assert.equal(b.host, "BETA.test:443", "Host chega ao Nitro como veio");
  });

  test("cabeçalhos passam intactos: CSP do app, set-cookie duplicado, XFF sem salto a mais", async () => {
    const res = await http({ port, host: "alpha.test", path: "/echo", headers: { "x-forwarded-for": "200.1.1.1, 10.0.0.1" } });
    assert.equal(res.headers["content-security-policy"], "script-src 'nonce-alpha'");
    assert.deepEqual(res.headers["set-cookie"], ["a=1; Path=/", "b=2; Path=/"]);
    assert.equal(JSON.parse(res.body).xff, "200.1.1.1, 10.0.0.1");
    const noXff = JSON.parse((await http({ port, host: "alpha.test", path: "/echo" })).body);
    assert.equal(noXff.xff, null, "o roteador não inventa X-Forwarded-For");
  });

  test("sw.js e manifest saem POR HOST, com o cache-control que o app mandou", async () => {
    // Objetivo do teste: o roteador não pode ser o ponto onde a atualização congela.
    // O `sw.js` é a porta pela qual toda versão nova entra — servido de cache, a
    // sonda periódica (`registration.update()`) perguntaria ao disco do navegador e
    // responderia "nada novo" para sempre, que é exatamente o sintoma medido no PDV
    // instalado em 17/09.
    for (const [host, app] of [["alpha.test", "alpha"], ["beta.test", "beta"]]) {
      const sw = await http({ port, host, path: "/sw.js" });
      assert.equal(sw.status, 200);
      assert.equal(sw.headers["cache-control"], "no-cache, no-store, must-revalidate");
      assert.match(sw.body, new RegExp(`SHOPMAN_APP = "${app}"`), "o worker é o do host, não o do vizinho");

      const manifest = await http({ port, host, path: "/manifest.webmanifest" });
      assert.equal(manifest.status, 200);
      assert.equal(manifest.headers["content-type"], "application/manifest+json; charset=utf-8");
      // O manifesto pode ser cacheado — ele não decide versão de código.
      assert.equal(manifest.headers["cache-control"], "public, max-age=3600");
      assert.equal(JSON.parse(manifest.body).name, app);
    }
  });

  test("corpo de POST atravessa", async () => {
    const res = await http({ port, host: "beta.test", path: "/post", method: "POST", body: "venda=42", headers: { "content-type": "text/plain", "content-length": "8" } });
    assert.equal(res.status, 201);
    assert.equal(res.body, "beta:venda=42");
  });

  test("host desconhecido: 404, exceto as sondas de saúde do grupo", async () => {
    assert.equal((await http({ port, host: "gamma.test", path: "/" })).status, 404);
    const live = await http({ port, host: "10.0.0.7:3000", path: "/health/live" });
    assert.equal(live.status, 200);
    const body = JSON.parse(live.body);
    assert.equal(body.status, "ok");
    assert.deepEqual(Object.keys(body.apps), ["alpha", "beta"]);
    // No host de um app, /health/live é do APP, não do grupo.
    assert.equal(JSON.parse((await http({ port, host: "alpha.test", path: "/health/live" })).body).app, "alpha");
  });

  test("SSE sai sem buffer: cada evento chega no ritmo em que o Nitro escreve", async () => {
    const arrivals = await new Promise((resolvePromise, reject) => {
      const seen = [];
      const started = Date.now();
      const req = request({ host: "127.0.0.1", port, path: "/sse?every=150", headers: { host: "alpha.test", accept: "text/event-stream" }, agent: false }, (res) => {
        assert.equal(res.headers["content-type"], "text/event-stream");
        assert.equal(res.headers["x-accel-buffering"], "no");
        res.setEncoding("utf8");
        res.on("data", (chunk) => {
          for (const m of chunk.matchAll(/data: (\{.*\})/g)) {
            seen.push({ ...JSON.parse(m[1]), at: Date.now() - started, delay: Date.now() - JSON.parse(m[1]).sentAt });
          }
          if (seen.length >= 4) {
            req.destroy();
            resolvePromise(seen);
          }
        });
      });
      req.on("error", (e) => (e.code === "ECONNRESET" ? null : reject(e)));
      req.end();
    });
    // Buffer apareceria como eventos chegando juntos no fim. Aqui cada um chega
    // em < 100 ms depois de escrito, e espaçados pelo ritmo do emissor.
    for (const event of arrivals) assert.ok(event.delay < 100, `evento ${event.n} atrasou ${event.delay} ms`);
    for (let i = 1; i < arrivals.length; i += 1) {
      assert.ok(arrivals[i].at - arrivals[i - 1].at >= 80, `eventos ${i} e ${i + 1} chegaram colados`);
    }
  });

  test("cliente que fecha o SSE fecha a conexão no Nitro também", async () => {
    const req = request({ host: "127.0.0.1", port, path: "/sse?every=50", headers: { host: "beta.test" }, agent: false });
    req.on("error", () => {});
    await new Promise((r) => {
      req.on("response", (res) => res.once("data", r));
      req.end();
    });
    await waitFor(async () => JSON.parse((await http({ port, host: "beta.test", path: "/stats" })).body).openSse === 1);
    req.destroy();
    await waitFor(async () => JSON.parse((await http({ port, host: "beta.test", path: "/stats" })).body).openSse === 0);
  });

  test("upgrade (WebSocket) atravessa nos dois sentidos", async () => {
    const socket = connect({ port, host: "127.0.0.1" });
    let received = "";
    socket.setEncoding("utf8");
    socket.on("data", (d) => { received += d; });
    socket.write("GET /ws HTTP/1.1\r\nHost: alpha.test\r\nConnection: Upgrade\r\nUpgrade: echo\r\n\r\n");
    await waitFor(() => received.includes("hello-from-alpha"));
    socket.write("ping\n");
    await waitFor(() => received.includes("ping"));
    assert.match(received, /^HTTP\/1\.1 101/);
    socket.destroy();
  });

  test("app morto: 503 só no host dele, o outro segue; supervisor reinicia; grupo volta a saudável", async () => {
    const pidBefore = JSON.parse((await http({ port, host: "beta.test", path: "/stats" })).body).pid;
    await http({ port, host: "beta.test", path: "/crash" });
    await waitFor(() => supervisor.state("beta") !== "up");

    const dead = await http({ port, host: "beta.test", path: "/echo" });
    assert.equal(dead.status, 503);
    assert.equal(dead.headers["retry-after"], "5");
    assert.equal((await http({ port, host: "alpha.test", path: "/echo" })).status, 200, "alpha não cai junto");

    const live = await http({ port, host: "probe", path: "/health/live" });
    assert.equal(live.status, 503);
    assert.equal(JSON.parse(live.body).apps.beta.check, "fail");
    assert.equal(JSON.parse(live.body).apps.alpha.check, "ok");

    await waitFor(() => supervisor.state("beta") === "up");
    const pidAfter = JSON.parse((await http({ port, host: "beta.test", path: "/stats" })).body).pid;
    assert.notEqual(pidAfter, pidBefore, "é um processo novo");
    assert.equal(supervisor.snapshot().beta.restarts, 1);
    assert.equal((await http({ port, host: "probe", path: "/health/live" })).status, 200);
  });

  test("readiness usa o readyPath do app (o do Marketing inclui o Django)", async () => {
    const ready = JSON.parse((await http({ port, host: "probe", path: "/health/ready" })).body);
    assert.equal(ready.status, "ok");
    assert.equal(ready.apps.beta.status, 200);
  });
});

test("saúde agregada não aceita 200 em HTML (app com catch-all renderizando a página)", async () => {
  const base = await freePortBase(2);
  const { env } = fakeGroup({
    apps: [
      { id: "json", surface: "json-nuxt", host: "json.test" },
      { id: "page", surface: "page-nuxt", host: "page.test" },
    ],
    extraEnv: { OPERATOR_CHILD_PORT_BASE: String(base), PAGE__FAKE_HTML_HEALTH: "1" },
  });
  const config = loadRuntimeConfig(env);
  const supervisor = new Supervisor({ apps: config.apps, logger: quiet });
  const router = createRouter({ group: config.group, apps: config.apps, byHost: config.byHost, supervisor, healthCacheMs: 0, logger: quiet });
  const port = await freePort();
  supervisor.start();
  await new Promise((r) => router.server.listen(port, "127.0.0.1", r));
  try {
    await waitFor(() => supervisor.state("json") === "up" && supervisor.state("page") === "up");
    const res = await http({ port, host: "probe", path: "/health/live" });
    const body = JSON.parse(res.body);
    assert.equal(res.status, 503);
    assert.deepEqual(body.apps.page, { state: "up", check: "fail", status: 200, json: false });
    assert.equal(body.apps.json.check, "ok");
  } finally {
    router.server.closeAllConnections();
    router.server.close();
    await supervisor.stopAll({ killAfterMs: 1000 });
  }
});

describe("supervisor", () => {
  test("filho que não sobe fica em backoff crescente e nunca vira up", async () => {
    const base = await freePortBase(1);
    const { env } = fakeGroup({
      apps: [{ id: "broken", surface: "broken-nuxt", host: "broken.test" }],
      extraEnv: { OPERATOR_CHILD_PORT_BASE: String(base), BROKEN__FAKE_BOOT_FAIL: "1" },
    });
    const config = loadRuntimeConfig(env);
    const events = [];
    const supervisor = new Supervisor({
      apps: config.apps,
      restartBaseMs: 50,
      restartMaxMs: 200,
      logger: (event, fields) => events.push({ event, ...fields }),
    });
    supervisor.start();
    await waitFor(() => events.filter((e) => e.event === "child_exit").length >= 4, { timeoutMs: 10000 });
    await supervisor.stopAll({ killAfterMs: 500 });
    const delays = events.filter((e) => e.event === "child_exit").map((e) => e.restart_in_ms);
    assert.deepEqual(delays.slice(0, 4), [50, 100, 200, 200]);
    assert.equal(events.find((e) => e.event === "child_exit").code, 3);
    assert.ok(!events.some((e) => e.event === "child_up"));
    await sleep(300);
    assert.equal(events.filter((e) => e.event === "child_spawned").length, delays.length, "parado não reinicia");
  });
});

describe("modo por caminho (ADR-052): a suíte num hostname só", () => {
  let config;
  let supervisor;
  let router;
  let port;

  before(async () => {
    const base = await freePortBase(3);
    const { env } = fakeGroup({
      apps: [
        { id: "hub", surface: "hub-nuxt", host: "central.test" },
        { id: "pos", surface: "pos-nuxt", host: "pdv.test" },
        { id: "kds", surface: "kds-nuxt", host: "kds.test" },
      ],
      extraEnv: {
        OPERATOR_CHILD_PORT_BASE: String(base),
        OPERATOR_PATHS: "hub=/central,pos=/pdv",
        OPERATOR_SUITE_HOSTS: "sistema.test",
        OPERATOR_SUITE_ENTRY: "hub",
      },
    });
    config = loadRuntimeConfig(env);
    supervisor = new Supervisor({ apps: config.apps, restartBaseMs: 100, restartMaxMs: 400, logger: quiet });
    router = createRouter({
      group: config.group, apps: config.apps, byHost: config.byHost,
      suiteHosts: config.suiteHosts, entryId: config.entryId,
      supervisor, healthCacheMs: 0, logger: quiet,
    });
    port = await freePort();
    supervisor.start();
    await new Promise((r) => router.server.listen(port, "127.0.0.1", r));
    await waitFor(() => ["hub", "pos", "kds"].every((id) => supervisor.state(id) === "up"));
  });

  after(async () => {
    await new Promise((r) => router.server.close(r));
    await supervisor.stopAll({ killAfterMs: 1000 });
  });

  test("o prefixo decide o app, e o app recebe o caminho inteiro (base /pdv/)", async () => {
    const pos = JSON.parse((await http({ port, host: "sistema.test", path: "/pdv/where?x=1" })).body);
    assert.deepEqual([pos.app, pos.base, pos.url], ["pos", "/pdv/", "/pdv/where?x=1"]);
    const hub = JSON.parse((await http({ port, host: "sistema.test", path: "/central/where" })).body);
    assert.deepEqual([hub.app, hub.base], ["hub", "/central/"]);
  });

  test("a raiz vai para a Central e o caminho sem barra ganha a barra, com a query", async () => {
    const root = await http({ port, host: "sistema.test", path: "/?source=pwa" });
    assert.equal(root.status, 302);
    assert.equal(root.headers.location, "/central/?source=pwa");
    const bare = await http({ port, host: "sistema.test", path: "/pdv?venda=1" });
    assert.equal(bare.status, 308);
    assert.equal(bare.headers.location, "/pdv/?venda=1");
  });

  test("caminho de app de outro grupo ou desconhecido: 404, sem cair na Central", async () => {
    const res = await http({ port, host: "sistema.test", path: "/mkt/" });
    assert.equal(res.status, 404);
    assert.equal(res.body, "caminho desconhecido");
    assert.equal((await http({ port, host: "sistema.test", path: "/pdvx/" })).status, 404);
  });

  test("o subdomínio antigo segue atendendo o mesmo processo, com o prefixo posto pelo roteador", async () => {
    const legacy = JSON.parse((await http({ port, host: "pdv.test", path: "/where" })).body);
    assert.deepEqual([legacy.app, legacy.url, legacy.host], ["pos", "/pdv/where", "pdv.test"]);
    const already = JSON.parse((await http({ port, host: "pdv.test", path: "/pdv/where" })).body);
    assert.equal(already.url, "/pdv/where");
  });

  test("app sem caminho segue só por Host, como sempre", async () => {
    const kds = JSON.parse((await http({ port, host: "kds.test", path: "/where" })).body);
    assert.deepEqual([kds.app, kds.base, kds.url], ["kds", null, "/where"]);
    assert.equal((await http({ port, host: "sistema.test", path: "/kds/where" })).status, 404);
  });

  test("as sondas do grupo sondam cada app sob o próprio caminho", async () => {
    const live = await http({ port, host: "10.0.0.7:3000", path: "/health/live" });
    assert.equal(live.status, 200);
    const body = JSON.parse(live.body);
    assert.deepEqual(Object.values(body.apps).map((a) => a.check), ["ok", "ok", "ok"]);
  });
});

describe("gêmeo da suíte (ADR-052, custo zero): o subdomínio de hoje não muda de processo", () => {
  let config;
  let supervisor;
  let router;
  let port;

  before(async () => {
    const base = await freePortBase(4);
    const { env } = fakeGroup({
      apps: [
        { id: "hub", surface: "hub-nuxt", host: "central.test" },
        { id: "pos", surface: "pos-nuxt", host: "pdv.test" },
      ],
      extraEnv: {
        OPERATOR_CHILD_PORT_BASE: String(base),
        OPERATOR_PATHS: "hub=/central,pos=/pdv",
        OPERATOR_SUITE_HOSTS: "sistema.test",
        OPERATOR_SUITE_ENTRY: "hub",
        OPERATOR_SUITE_OUTPUT: ".output-suite",
      },
    });
    config = loadRuntimeConfig(env);
    supervisor = new Supervisor({ apps: config.apps, restartBaseMs: 100, restartMaxMs: 400, logger: quiet });
    router = createRouter({
      group: config.group, apps: config.apps, byHost: config.byHost,
      suiteHosts: config.suiteHosts, entryId: config.entryId,
      supervisor, healthCacheMs: 0, logger: quiet,
    });
    port = await freePort();
    supervisor.start();
    await new Promise((r) => router.server.listen(port, "127.0.0.1", r));
    await waitFor(() => config.apps.every((app) => supervisor.state(app.id) === "up"));
  });

  after(async () => {
    await new Promise((r) => router.server.close(r));
    await supervisor.stopAll({ killAfterMs: 1000 });
  });

  test("quatro processos: os dois de hoje na raiz e os dois gêmeos sob o caminho", () => {
    assert.deepEqual(config.apps.map((a) => [a.id, a.path, a.env.NUXT_APP_BASE_URL ?? null]), [
      ["hub", null, null],
      ["pos", null, null],
      ["hub-suite", "/central", "/central/"],
      ["pos-suite", "/pdv", "/pdv/"],
    ]);
    assert.match(config.apps[3].entry, /pos-nuxt\/\.output-suite\/server\/index\.mjs$/);
    assert.equal(config.entryId, "hub-suite");
  });

  test("só os gêmeos recebem o mapa host → caminho, com os subdomínios de todo app montado", () => {
    const links = config.apps.map((a) => [a.id, a.env.NUXT_PUBLIC_OPERATOR_SUITE_LINKS ?? null]);
    const expected = JSON.stringify({ "central.test": "/central/", "pdv.test": "/pdv/" });
    assert.deepEqual(links, [["hub", null], ["pos", null], ["hub-suite", expected], ["pos-suite", expected]]);
  });

  test("o subdomínio antigo fala com o processo de hoje, na raiz, sem prefixo", async () => {
    const legacy = JSON.parse((await http({ port, host: "pdv.test", path: "/where" })).body);
    assert.deepEqual([legacy.base, legacy.url], [null, "/where"]);
  });

  test("o hostname da suíte fala com o gêmeo, sob o caminho", async () => {
    const suite = JSON.parse((await http({ port, host: "sistema.test", path: "/pdv/where" })).body);
    assert.deepEqual([suite.base, suite.url], ["/pdv/", "/pdv/where"]);
    const root = await http({ port, host: "sistema.test", path: "/" });
    assert.equal(root.headers.location, "/central/");
  });

  test("as sondas do grupo cobrem os quatro", async () => {
    const live = JSON.parse((await http({ port, host: "10.0.0.7:3000", path: "/health/live" })).body);
    assert.deepEqual(Object.keys(live.apps).sort(), ["hub", "hub-suite", "pos", "pos-suite"]);
    assert.ok(Object.values(live.apps).every((a) => a.check === "ok"));
  });
});
