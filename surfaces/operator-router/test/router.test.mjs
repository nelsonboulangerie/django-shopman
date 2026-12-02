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
        { id: "alpha", surface: "alpha-nuxt" },
        { id: "beta", surface: "beta-nuxt", readyPath: "/health/ready" },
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
    router = createRouter({ group: config.group, apps: config.apps, supervisor, healthCacheMs: 0, logger: quiet });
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

  test("o caminho decide o app, qualquer que seja o Host; env de um não chega ao outro", async () => {
    const a = JSON.parse((await http({ port, path: "/alpha/echo" })).body);
    const b = JSON.parse((await http({ port, host: "BETA.test:443", path: "/beta/echo" })).body);
    assert.equal(a.app, "alpha");
    assert.equal(b.app, "beta");
    assert.deepEqual(a.env, { SHARED_THING: "grupo", ONLY_ALPHA: "a", ONLY_BETA: null });
    assert.deepEqual(b.env, { SHARED_THING: "grupo", ONLY_ALPHA: null, ONLY_BETA: "b" });
    assert.notEqual(a.port, b.port);
    assert.equal(b.host, "BETA.test:443", "Host chega ao Nitro como veio");
  });

  test("cabeçalhos passam intactos: CSP do app, set-cookie duplicado, XFF sem salto a mais", async () => {
    const res = await http({ port, path: "/alpha/echo", headers: { "x-forwarded-for": "200.1.1.1, 10.0.0.1" } });
    assert.equal(res.headers["content-security-policy"], "script-src 'nonce-alpha'");
    assert.deepEqual(res.headers["set-cookie"], ["a=1; Path=/", "b=2; Path=/"]);
    assert.equal(JSON.parse(res.body).xff, "200.1.1.1, 10.0.0.1");
    const noXff = JSON.parse((await http({ port, path: "/alpha/echo" })).body);
    assert.equal(noXff.xff, null, "o roteador não inventa X-Forwarded-For");
  });

  test("sw.js e manifest saem POR CAMINHO, com o cache-control que o app mandou", async () => {
    // Objetivo do teste: o roteador não pode ser o ponto onde a atualização congela.
    // O `sw.js` é a porta pela qual toda versão nova entra — servido de cache, a
    // sonda periódica (`registration.update()`) perguntaria ao disco do navegador e
    // responderia "nada novo" para sempre, que é exatamente o sintoma medido no PDV
    // instalado em 17/09.
    for (const app of ["alpha", "beta"]) {
      const sw = await http({ port, path: `/${app}/sw.js` });
      assert.equal(sw.status, 200);
      assert.equal(sw.headers["cache-control"], "no-cache, no-store, must-revalidate");
      assert.match(sw.body, new RegExp(`SHOPMAN_APP = "${app}"`), "o worker é o do caminho, não o do vizinho");

      const manifest = await http({ port, path: `/${app}/manifest.webmanifest` });
      assert.equal(manifest.status, 200);
      assert.equal(manifest.headers["content-type"], "application/manifest+json; charset=utf-8");
      // O manifesto pode ser cacheado — ele não decide versão de código.
      assert.equal(manifest.headers["cache-control"], "public, max-age=3600");
      assert.equal(JSON.parse(manifest.body).name, app);
    }
  });

  test("corpo de POST atravessa", async () => {
    const res = await http({ port, path: "/beta/post", method: "POST", body: "venda=42", headers: { "content-type": "text/plain", "content-length": "8" } });
    assert.equal(res.status, 201);
    assert.equal(res.body, "beta:venda=42");
  });

  test("caminho desconhecido e raiz sem entrada: 404, exceto as sondas de saúde do grupo", async () => {
    assert.equal((await http({ port, path: "/" })).status, 404);
    const unknown = await http({ port, path: "/gamma/" });
    assert.equal(unknown.status, 404);
    assert.equal(unknown.body, "caminho desconhecido");
    assert.equal((await http({ port, path: "/alphax/" })).status, 404);
    const live = await http({ port, host: "10.0.0.7:3000", path: "/health/live" });
    assert.equal(live.status, 200);
    const body = JSON.parse(live.body);
    assert.equal(body.status, "ok");
    assert.deepEqual(Object.keys(body.apps), ["alpha", "beta"]);
    // Sob o caminho de um app, /health/live é do APP, não do grupo.
    assert.equal(JSON.parse((await http({ port, path: "/alpha/health/live" })).body).app, "alpha");
  });

  test("caminho sem barra ganha a barra, com a query", async () => {
    const bare = await http({ port, path: "/beta?venda=1" });
    assert.equal(bare.status, 308);
    assert.equal(bare.headers.location, "/beta/?venda=1");
  });

  test("o app recebe o caminho inteiro e a base dele", async () => {
    const where = JSON.parse((await http({ port, path: "/alpha/where?x=1" })).body);
    assert.deepEqual([where.app, where.base, where.url], ["alpha", "/alpha/", "/alpha/where?x=1"]);
  });

  test("SSE sai sem buffer: cada evento chega no ritmo em que o Nitro escreve", async () => {
    const arrivals = await new Promise((resolvePromise, reject) => {
      const seen = [];
      const started = Date.now();
      const req = request({ host: "127.0.0.1", port, path: "/alpha/sse?every=150", headers: { host: "sistema.test", accept: "text/event-stream" }, agent: false }, (res) => {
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
    const req = request({ host: "127.0.0.1", port, path: "/beta/sse?every=50", headers: { host: "sistema.test" }, agent: false });
    req.on("error", () => {});
    await new Promise((r) => {
      req.on("response", (res) => res.once("data", r));
      req.end();
    });
    await waitFor(async () => JSON.parse((await http({ port, path: "/beta/stats" })).body).openSse === 1);
    req.destroy();
    await waitFor(async () => JSON.parse((await http({ port, path: "/beta/stats" })).body).openSse === 0);
  });

  test("upgrade (WebSocket) atravessa nos dois sentidos", async () => {
    const socket = connect({ port, host: "127.0.0.1" });
    let received = "";
    socket.setEncoding("utf8");
    socket.on("data", (d) => { received += d; });
    socket.write("GET /alpha/ws HTTP/1.1\r\nHost: sistema.test\r\nConnection: Upgrade\r\nUpgrade: echo\r\n\r\n");
    await waitFor(() => received.includes("hello-from-alpha"));
    socket.write("ping\n");
    await waitFor(() => received.includes("ping"));
    assert.match(received, /^HTTP\/1\.1 101/);
    socket.destroy();
  });

  test("app morto: 503 só no caminho dele, o outro segue; supervisor reinicia; grupo volta a saudável", async () => {
    const pidBefore = JSON.parse((await http({ port, path: "/beta/stats" })).body).pid;
    await http({ port, path: "/beta/crash" });
    await waitFor(() => supervisor.state("beta") !== "up");

    const dead = await http({ port, path: "/beta/echo" });
    assert.equal(dead.status, 503);
    assert.equal(dead.headers["retry-after"], "5");
    assert.equal((await http({ port, path: "/alpha/echo" })).status, 200, "alpha não cai junto");

    const live = await http({ port, host: "probe", path: "/health/live" });
    assert.equal(live.status, 503);
    assert.equal(JSON.parse(live.body).apps.beta.check, "fail");
    assert.equal(JSON.parse(live.body).apps.alpha.check, "ok");

    await waitFor(() => supervisor.state("beta") === "up");
    const pidAfter = JSON.parse((await http({ port, path: "/beta/stats" })).body).pid;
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
      { id: "json", surface: "json-nuxt" },
      { id: "page", surface: "page-nuxt" },
    ],
    extraEnv: { OPERATOR_CHILD_PORT_BASE: String(base), PAGE__FAKE_HTML_HEALTH: "1" },
  });
  const config = loadRuntimeConfig(env);
  const supervisor = new Supervisor({ apps: config.apps, logger: quiet });
  const router = createRouter({ group: config.group, apps: config.apps, supervisor, healthCacheMs: 0, logger: quiet });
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
      apps: [{ id: "broken", surface: "broken-nuxt" }],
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

describe("a tela inicial do sistema mora na raiz do chão", () => {
  let config;
  let supervisor;
  let router;
  let port;

  before(async () => {
    const base = await freePortBase(2);
    const { env } = fakeGroup({
      apps: [
        { id: "hub", surface: "hub-nuxt", path: "/" },
        { id: "pos", surface: "pos-nuxt", path: "/pdv" },
      ],
      extraEnv: { OPERATOR_CHILD_PORT_BASE: String(base) },
    });
    config = loadRuntimeConfig(env);
    supervisor = new Supervisor({ apps: config.apps, restartBaseMs: 100, restartMaxMs: 400, logger: quiet });
    router = createRouter({ group: config.group, apps: config.apps, supervisor, healthCacheMs: 0, logger: quiet });
    port = await freePort();
    supervisor.start();
    await new Promise((r) => router.server.listen(port, "127.0.0.1", r));
    await waitFor(() => ["hub", "pos"].every((id) => supervisor.state(id) === "up"));
  });

  after(async () => {
    await new Promise((r) => router.server.close(r));
    await supervisor.stopAll({ killAfterMs: 1000 });
  });

  test("a raiz é a tela inicial do sistema, sem redirecionamento, com a query", async () => {
    assert.equal((await http({ port, path: "/?source=pwa" })).body, "hub:404", "a raiz vai ao hub, sem 302");
    const hub = JSON.parse((await http({ port, path: "/where?source=pwa" })).body);
    assert.deepEqual([hub.app, hub.base, hub.url], ["hub", "/", "/where?source=pwa"]);
  });

  test("o que nenhum caminho pega é do app de raiz (que dá o próprio 404)", async () => {
    for (const path of ["/config", "/central/", "/_nuxt/x.js", "/pdvx"]) {
      assert.equal((await http({ port, path })).body, "hub:404", path);
    }
  });

  test("o caminho de outro app vence a raiz", async () => {
    assert.equal(JSON.parse((await http({ port, path: "/pdv/where" })).body).app, "pos");
    assert.equal((await http({ port, path: "/pdv" })).status, 308);
  });

  test("as sondas do grupo sondam cada app sob o próprio caminho", async () => {
    const live = await http({ port, host: "10.0.0.7:3000", path: "/health/live" });
    assert.equal(live.status, 200);
    assert.deepEqual(Object.values(JSON.parse(live.body).apps).map((a) => a.check), ["ok", "ok"]);
  });
});
