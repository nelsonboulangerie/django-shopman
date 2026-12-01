// Protótipo da instalação única (ADR-052, DEV-2026-110): Central em /central/ e PDV em
// /pdv/ sob UM hostname, atrás do operator-router no modo por caminho, contra os mocks
// de e2e da Central e do PDV. Não é deploy nem ambiente: é a bancada que o Playwright
// usa (`pos-nuxt/playwright.suite.config.ts`) para provar manifesto, escopo, navegação
// e venda sem conexão antes do ensaio em dispositivo físico.
//
// O modo é o do ar depois da virada: um build por app, com a base do caminho dele, e o
// roteador só por caminho (o caminho de cada app mora no groups.json). Pré-requisito:
//   (cd hub-nuxt && NUXT_APP_BASE_URL=/central/ npx nuxt build)
//   (cd pos-nuxt && NUXT_APP_BASE_URL=/pdv/ npx nuxt build)
//
// Hostname: `sistema.localhost`. O Chromium resolve `*.localhost` para o loopback sozinho.
import { spawn } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, symlinkSync, writeFileSync } from "node:fs";
import { createServer, request } from "node:http";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const SURFACES = resolve(HERE, "..", "..");
const PORT = Number(process.env.SUITE_PORT || 3310);
const MOCK_PORT = Number(process.env.SUITE_MOCK_PORT || 8810);
const POS_MOCK_PORT = MOCK_PORT + 1; // o mock do PDV usa a seguinte para o cenário da venda
const SUITE_HOST = "sistema.localhost";

const outputs = [];
for (const surface of ["hub-nuxt", "pos-nuxt"]) {
  const dir = join(SURFACES, surface, ".output");
  if (!existsSync(join(dir, "server", "index.mjs"))) {
    throw new Error(`${surface} sem build em ${dir}; ver o cabeçalho deste arquivo.`);
  }
  outputs.push([surface, dir]);
}

// O roteador acha cada app em <appsDir>/<surface>/<output>.
const root = mkdtempSync(join(tmpdir(), "suite-prototype-"));
const appsDir = join(root, "apps");
for (const [surface, dir] of outputs) {
  mkdirSync(join(appsDir, surface), { recursive: true });
  symlinkSync(dir, join(appsDir, surface, ".output"));
}
const groupsFile = join(root, "groups.json");
writeFileSync(groupsFile, JSON.stringify({
  "suite-prototype": {
    entry: "hub",
    apps: [{ id: "hub", surface: "hub-nuxt", path: "/central" }, { id: "pos", surface: "pos-nuxt", path: "/pdv" }],
  },
}));

// A Central do mock como a do ar: o tile do PDV é o caminho dele no hostname da suíte
// (é o que o Django diz, `SHOPMAN_POS_BASE_URL` no spec).
const HUB = {
  hub: {
    operator_name: "Ana",
    tiles: [
      { ref: "pos", label: "PDV", description: "Vender no balcão", icon: "shopping-basket", url: `http://${SUITE_HOST}:${PORT}/pdv/`, kind: "launch", status_attention: "", attention_count: 0, status_summary: "" },
    ],
    queue: { total_count: 0, server_now: new Date().toISOString() },
  },
};

const posMock = spawn(process.execPath, [join(SURFACES, "pos-nuxt", "tests", "e2e", "mockBackend.mjs")], {
  env: { ...process.env, MOCK_PORT: String(POS_MOCK_PORT) },
  stdio: "inherit",
});

const mock = createServer((req, res) => {
  if (req.url && /\/backstage\/hub\/?(\?|$)/.test(req.url) && !/pos_e2e=/.test(req.headers.cookie || "")) {
    res.writeHead(200, { "content-type": "application/json", "set-cookie": "csrftoken=e2e-mock; Path=/" });
    res.end(JSON.stringify(HUB));
    return;
  }
  // O resto (inclusive o `Shop.short_name`, que o mock não tem: o nome sai "Shopman")
  // vai ao mock de e2e do PDV, com o cenário da venda pelo cookie `pos_e2e`.
  const upstream = request(
    { host: "127.0.0.1", port: POS_MOCK_PORT, method: req.method, path: req.url, headers: req.headers },
    (answer) => {
      res.writeHead(answer.statusCode || 502, answer.headers);
      answer.pipe(res);
    },
  );
  upstream.on("error", () => {
    res.statusCode = 502;
    res.end("{}");
  });
  req.pipe(upstream);
});
mock.listen(MOCK_PORT, "127.0.0.1");

const router = spawn(process.execPath, [join(SURFACES, "operator-router", "src", "main.mjs")], {
  env: {
    ...process.env,
    PORT: String(PORT),
    HOST: "127.0.0.1",
    OPERATOR_GROUP: "suite-prototype",
    OPERATOR_GROUPS_FILE: groupsFile,
    OPERATOR_APPS_DIR: appsDir,
    OPERATOR_CHILD_PORT_BASE: String(PORT + 10),
    NUXT_DJANGO_BASE_URL: `http://127.0.0.1:${MOCK_PORT}`,
    // Como no ar: o endereço da Central é o caminho dela no hostname da suíte.
    NUXT_PUBLIC_OPERATOR_HUB_URL: `http://${SUITE_HOST}:${PORT}/central/`,
  },
  stdio: "inherit",
});

const stop = () => {
  router.kill("SIGTERM");
  posMock.kill("SIGTERM");
  mock.close();
};
process.on("SIGTERM", () => { stop(); process.exit(0); });
process.on("SIGINT", () => { stop(); process.exit(0); });
process.on("exit", stop);
router.on("exit", (code) => {
  posMock.kill("SIGTERM");
  process.exit(code ?? 1);
});
