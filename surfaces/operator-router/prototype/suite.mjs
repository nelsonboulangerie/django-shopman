// Protótipo da instalação única (ADR-052, DEV-2026-110): Central em /central/ e PDV em
// /pdv/ sob UM hostname, atrás do operator-router no modo por caminho, contra os mocks
// de e2e da Central e do PDV. Não é deploy nem ambiente: é a bancada que o Playwright
// usa (`pos-nuxt/playwright.suite.config.ts`) para provar manifesto, escopo, navegação
// e venda sem conexão antes do ensaio em dispositivo físico.
//
// O modo é o do ar (`OPERATOR_SUITE_OUTPUT`, o gêmeo): o processo de hoje na raiz atende
// o subdomínio, e o gêmeo, construído com a base do caminho, atende só a suíte. Pré-
// requisito: os dois builds de cada app:
//   (cd hub-nuxt && npx nuxt build)
//   (cd hub-nuxt && NUXT_APP_BASE_URL=/central/ NITRO_OUTPUT_DIR=.output-suite NUXT_BUILD_DIR=.nuxt-suite npx nuxt build)
//   (cd pos-nuxt && npx nuxt build)
//   (cd pos-nuxt && NUXT_APP_BASE_URL=/pdv/ NITRO_OUTPUT_DIR=.output-suite NUXT_BUILD_DIR=.nuxt-suite npx nuxt build)
//
// Hostnames: `sistema.localhost` (a suíte), `central.localhost` e `pdv.localhost` (os
// subdomínios antigos). O Chromium resolve `*.localhost` para o loopback sozinho.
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
  for (const output of [".output", ".output-suite"]) {
    const dir = join(SURFACES, surface, output);
    if (!existsSync(join(dir, "server", "index.mjs"))) {
      throw new Error(`${surface} sem build em ${dir}; ver o cabeçalho deste arquivo.`);
    }
    outputs.push([surface, output, dir]);
  }
}

// O roteador acha cada app em <appsDir>/<surface>/<output>.
const root = mkdtempSync(join(tmpdir(), "suite-prototype-"));
const appsDir = join(root, "apps");
for (const [surface, output, dir] of outputs) {
  mkdirSync(join(appsDir, surface), { recursive: true });
  symlinkSync(dir, join(appsDir, surface, output));
}
const groupsFile = join(root, "groups.json");
writeFileSync(groupsFile, JSON.stringify({
  "suite-prototype": { apps: [{ id: "hub", surface: "hub-nuxt" }, { id: "pos", surface: "pos-nuxt" }] },
}));

// A Central do mock como a do ar: o tile do PDV aponta para o SUBDOMÍNIO (é o que o
// Django diz, `SHOPMAN_SURFACE_URLS`); quem o leva ao caminho da suíte é o kit.
const HUB = {
  hub: {
    operator_name: "Ana",
    tiles: [
      { ref: "pos", label: "PDV", description: "Vender no balcão", icon: "shopping-basket", url: `http://pdv.localhost:${PORT}/`, kind: "launch", status_attention: "", attention_count: 0, status_summary: "" },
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
    OPERATOR_HOSTS: "hub=central.localhost,pos=pdv.localhost",
    OPERATOR_PATHS: "hub=/central,pos=/pdv",
    OPERATOR_SUITE_HOSTS: SUITE_HOST,
    OPERATOR_SUITE_ENTRY: "hub",
    OPERATOR_SUITE_OUTPUT: ".output-suite",
    NUXT_DJANGO_BASE_URL: `http://127.0.0.1:${MOCK_PORT}`,
    // Como no ar: o endereço da Central é o subdomínio dela.
    NUXT_PUBLIC_OPERATOR_HUB_URL: `http://central.localhost:${PORT}/`,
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
