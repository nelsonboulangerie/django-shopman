import { spawnSync } from "node:child_process";
import { chmodSync, existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, describe, expect, it } from "vitest";

// Aceite da DEV-2026-1181 (#4806 item 1). A sonda de clique pedia os apps no ar e só
// rodava à mão, na máquina de quem lembrava. Aqui: um script sobe o Gestor e a Produção
// contra o backend hermético de cada um, e um workflow roda a sonda toda madrugada, a
// pedido e no push de `click-probe/<nome>`. A reprovação da sonda reprova a rodada.
//
// O script roda de verdade, com `node`, `curl` e `lsof` trocados por dublês no PATH: o
// teste lê o que ele subiu, em que pasta e com que ambiente, sem navegador nem build.

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..", "..");
const scriptPath = resolve(root, "scripts/run_click_probe.sh");
const workflowPath = resolve(root, ".github/workflows/click-probe.yml");

const NODE_STUB = `#!/usr/bin/env bash
echo "$(basename "$PWD")|$*|mock=\${MOCK_PORT:-}|port=\${PORT:-}|upstream=\${NUXT_DJANGO_BASE_URL:-}|out=\${OUT:-}|\${ORDERS_VISUAL_CLIENT_ONLY:+client-only}\${SHOPMAN_ALLOW_INSECURE_TEST_UPSTREAM:+test-upstream}" >> "$STUB_LOG"
if [[ "$1" == "scripts/click-probe.mjs" && " $STUB_FAIL " == *" $2 "* ]]; then exit 1; fi
exit 0
`;

// O `curl` do script pergunta se o servidor já responde: o dublê responde quando o
// servidor daquela porta já deixou a linha dele no registro, como um servidor de pé.
const CURL_STUB = `#!/usr/bin/env bash
port="\${@: -1}"; port="\${port##*:}"; port="\${port%%/*}"
for _ in $(seq 1 100); do
  grep -qE "\\|(mock|port)=\${port}\\|" "$STUB_LOG" && exit 0
  sleep 0.05
done
exit 1
`;

const dirs: string[] = [];
afterEach(() => {
  for (const dir of dirs.splice(0)) rmSync(dir, { recursive: true, force: true });
});

/** Roda o script com os dublês; `failing` são os apps em que a sonda reprova. */
function run(failing = "", apps?: string, build = false) {
  expect(existsSync(scriptPath), "scripts/run_click_probe.sh existe").toBe(true);
  const dir = mkdtempSync(join(tmpdir(), "click-probe-"));
  dirs.push(dir);
  for (const [name, body] of [["node", NODE_STUB], ["npx", NODE_STUB], ["curl", CURL_STUB], ["lsof", "#!/usr/bin/env bash\nexit 1\n"]] as const) {
    writeFileSync(join(dir, name), body);
    chmodSync(join(dir, name), 0o755);
  }
  const log = join(dir, "calls.log");
  writeFileSync(log, "");
  const result = spawnSync("bash", [scriptPath], {
    encoding: "utf8",
    timeout: 60_000,
    env: {
      PATH: `${dir}:/usr/bin:/bin`,
      STUB_LOG: log,
      STUB_FAIL: failing,
      CLICK_PROBE_OUT: join(dir, "out"),
      CLICK_PROBE_SKIP_BUILD: build ? "0" : "1",
      ...(apps ? { CLICK_PROBE_APPS: apps } : {}),
    },
  });
  return { status: result.status, calls: readFileSync(log, "utf8").trim().split("\n").filter(Boolean), out: join(dir, "out") };
}

describe("sonda de clique na CI", () => {
  it("o script sobe o backend hermético e o app de cada superfície e roda a sonda neles", () => {
    const { status, calls, out } = run();
    expect(status).toBe(0);
    // Gestor: o backend da matriz visual, o app client-only apontado para ele, e a sonda no app.
    expect(calls).toContain("orders-nuxt|tests/visual/mockBackend.mjs|mock=28794|port=|upstream=|out=|");
    expect(calls).toContain("orders-nuxt|.output/server/index.mjs|mock=|port=3294|upstream=http://127.0.0.1:28794|out=|client-only");
    expect(calls).toContain(`operator-kit|scripts/click-probe.mjs orders http://127.0.0.1:3294|mock=|port=|upstream=|out=${out}|`);
    // Produção: o backend do e2e, o app com a exceção de upstream local, e a sonda no app.
    expect(calls).toContain("production-nuxt|tests/e2e/mockBackend.mjs|mock=28795|port=|upstream=|out=|");
    expect(calls).toContain("production-nuxt|.output/server/index.mjs|mock=|port=3295|upstream=http://127.0.0.1:28795|out=|test-upstream");
    expect(calls).toContain(`operator-kit|scripts/click-probe.mjs production http://127.0.0.1:3295|mock=|port=|upstream=|out=${out}|`);
    expect(calls).toHaveLength(6);
  });

  it("sem o atalho, o script compila cada app apontado para o backend dele antes de subir", () => {
    const { status, calls } = run("", undefined, true);
    expect(status).toBe(0);
    const orders = calls.indexOf("orders-nuxt|nuxt build|mock=|port=|upstream=http://127.0.0.1:28794|out=|client-only");
    const production = calls.indexOf("production-nuxt|nuxt build|mock=|port=|upstream=http://127.0.0.1:28795|out=|test-upstream");
    expect(orders).toBe(0);
    expect(production).toBeGreaterThan(orders);
    expect(calls.indexOf("production-nuxt|.output/server/index.mjs|mock=|port=3295|upstream=http://127.0.0.1:28795|out=|test-upstream")).toBeGreaterThan(production);
    expect(calls).toHaveLength(8);
  });

  it("a reprovação da sonda num app reprova a rodada sem esconder o outro", () => {
    const { status, calls } = run("orders");
    expect(status).toBe(1);
    expect(calls.some((call) => call.includes("scripts/click-probe.mjs production "))).toBe(true);
    expect(run("production").status).toBe(1);
  });

  it("app desconhecido é erro de uso, e a escolha de um app só sobe esse app", () => {
    expect(run("", "pos").status).toBe(2);
    const only = run("", "production");
    expect(only.status).toBe(0);
    expect(only.calls.every((call) => !call.startsWith("orders-nuxt|"))).toBe(true);
    expect(only.calls).toHaveLength(3);
  });

  it("o workflow roda o script de madrugada, a pedido e no branch de prova, sem tolerar falha", () => {
    expect(existsSync(workflowPath), ".github/workflows/click-probe.yml existe").toBe(true);
    // Só o que o GitHub lê: comentário não conta.
    const lines = readFileSync(workflowPath, "utf8").split("\n").map((line) => line.trimEnd()).filter((line) => !line.trim().startsWith("#"));
    const workflow = lines.join("\n");
    const triggers = workflow.slice(workflow.indexOf('\n"on":'), workflow.indexOf("\npermissions:"));
    expect(triggers).toContain('  schedule:\n    - cron: "');
    expect(triggers).toContain("\n  workflow_dispatch:");
    expect(triggers).toContain('\n  push:\n    branches:\n      - "click-probe/**"');
    expect(triggers).not.toContain("pull_request");
    expect(triggers).not.toContain("merge_group");
    expect(workflow).not.toContain("continue-on-error");
    // O passo da sonda roda sempre e sem condição: é ele que reprova a rodada.
    expect(workflow).toContain("\n      - name: Sonda\n        run: bash scripts/run_click_probe.sh\n");
    // O navegador entra pelo caminho único (#4883) e o relatório sobe mesmo na falha.
    expect(workflow).toContain("run: node ../../scripts/install_playwright_browsers.mjs chromium --with-deps");
    expect(workflow).toContain("if: always()\n        uses: actions/upload-artifact@");
  });
});
