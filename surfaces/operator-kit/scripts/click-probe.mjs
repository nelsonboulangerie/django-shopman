// Sonda de clique (DEV-2026-094): para cada botão ou link das telas com parâmetro, mede o
// tempo do toque até o PRIMEIRO sinal visível (ocupado, desabilitado, barra de rota,
// painel que abre ou começa a fechar, troca de tela), com a rede atrasada em LATENCY ms. O plano (telas,
// chave do alvo, veredito) mora em `clickProbePlan.mjs`.
//
//   node click-probe.mjs <app> <baseUrl>      # app: orders | production
//
// Cada alvo é medido numa sessão nova do navegador (nada do toque anterior sobra) e
// reencontrado pela chave dentro da âncora `data-probe-screen` da tela. Tela que não
// abre e alvo que some ou fica coberto reprovam a rodada (saída 1): a sonda não pula
// calada. Quem sobe os apps e o backend hermético é o `scripts/run_click_probe.sh`.
import { chromium } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";

import { EXCLUDED, SCREENS, assignKeys, classify, locate, report } from "./clickProbePlan.mjs";

const [app, base] = process.argv.slice(2);
const screens = SCREENS.filter((screen) => screen.app === app);
if (!base || !screens.length) {
  console.error(`uso: node click-probe.mjs <${[...new Set(SCREENS.map((screen) => screen.app))].join("|")}> <baseUrl>`);
  process.exit(2);
}
const LATENCY = Number(process.env.LATENCY || 800);
const WAIT = Number(process.env.WAIT || 2200);
const SETTLE = Number(process.env.SETTLE || 1000);
const OUT = resolve(process.env.OUT || "click-probe-out");
const SELECTOR = 'button, a[href], [role="button"], [role="tab"], [role="menuitem"]';

const browser = await chromium.launch();

/** Abre a tela numa sessão nova e espera a âncora dela; `null` se a tela não abriu. */
async function open(screen) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: "pt-BR" });
  const page = await context.newPage();
  try {
    await page.goto(base + screen.path, { waitUntil: "load", timeout: 30_000 });
    await page.locator(`[data-probe-screen="${screen.screen}"]`).first().waitFor({ state: "visible", timeout: 30_000 });
    await page.waitForTimeout(SETTLE);
    return { context, page };
  } catch {
    mkdirSync(OUT, { recursive: true });
    await page.screenshot({ path: join(OUT, `${app}-${screen.screen}-unopened.png`) }).catch(() => {});
    await context.close();
    return null;
  }
}

/** Os alvos visíveis dentro da âncora da tela (ou do painel que a contém), na ordem da
 *  tela. Os elementos ficam em `window.__probeEls`, na mesma ordem, para o toque. */
function collect(page, screen) {
  return page.evaluate(([name, selector]) => {
    const anchor = document.querySelector(`[data-probe-screen="${name}"]`);
    if (!anchor) return [];
    const scope = anchor.closest('[role="dialog"]') ?? anchor;
    const els = [];
    const out = [];
    for (const el of scope.querySelectorAll(selector)) {
      const rect = el.getBoundingClientRect();
      if (!rect.width || !rect.height || !el.checkVisibility({ visibilityProperty: true, opacityProperty: true })) continue;
      if (el.disabled || el.getAttribute("aria-disabled") === "true") continue;
      const href = el.getAttribute("href") || "";
      els.push(el);
      out.push({
        tag: el.tagName.toLowerCase(),
        role: el.getAttribute("role") || "",
        label: (el.getAttribute("aria-label") || el.textContent || "").replace(/\s+/g, " ").trim().slice(0, 60),
        href,
        // Abre outra aba ou outro programa: o sinal não é desta tela.
        external: el.getAttribute("target") === "_blank" || /^(tel:|mailto:|whatsapp:|https?:\/\/(?!127\.|localhost))/.test(href),
        // A aba que já está aberta: tocar nela não muda a tela, e não há o que medir
        // (decisão escrita na DEV-2026-1185, #5149).
        current: el.getAttribute("role") === "tab" && el.getAttribute("aria-selected") === "true",
      });
    }
    window.__probeEls = els;
    window.__probeScope = scope;
    return out;
  }, [screen.screen, SELECTOR]);
}

async function measure(page, cdp, screen, target) {
  const index = locate(await collect(page, screen), target.key);
  if (index < 0) return { status: "missing" };
  // A rolagem vem antes da linha de base: o que ela faz aparecer não é resposta ao toque.
  await page.evaluate((i) => window.__probeEls[i].scrollIntoView({ block: "center", inline: "center" }), index);
  await page.evaluate(() => {
    const w = window;
    w.__noise = new Set();
    w.__muts = [];
    w.__phase = "baseline";
    w.__obs = new MutationObserver((records) => {
      const t = performance.now();
      for (const r of records) {
        const node = r.target.nodeType === 1 ? r.target : r.target.parentElement;
        // O <head> (título, estilo injetado) não é sinal visível para quem tocou.
        if (!node || node === document.head || document.head.contains(node)) continue;
        // O que já muda sozinho (relógio, polling) fica fora.
        if (w.__phase === "baseline") { w.__noise.add(node); continue; }
        if ([...w.__noise].some((n) => n === node || n.contains(node))) continue;
        if (r.type === "attributes" && /^(data-hover|data-highlighted|aria-describedby)$/.test(r.attributeName)) continue;
        w.__muts.push({ t, kind: r.type, attr: r.attributeName || "", tag: node.tagName });
      }
    });
    w.__obs.observe(document, { subtree: true, childList: true, attributes: true, characterData: true });
  });
  await page.waitForTimeout(500);
  await cdp.send("Network.emulateNetworkConditions", { offline: false, latency: LATENCY, downloadThroughput: -1, uploadThroughput: -1 });
  const box = await page.evaluate((i) => {
    // Amostrador por quadro: o que se VÊ mudou? (não basta o DOM mexer e voltar na mesma volta)
    const el = window.__probeEls[i];
    // Com a tela num painel, o que está atrás dele não responde ao toque: o texto que
    // conta é o do painel e o dos avisos. Ler a página inteira a cada quadro, com uma
    // lista longa por trás, atrasava o próprio toque (medido em 14/12/2026).
    const scope = window.__probeScope;
    const text = () => (scope.matches('[role="dialog"]')
      ? scope.innerText.length + "/" + document.querySelectorAll("[data-sonner-toast]").length
      : document.body.innerText.length);
    const state = () => {
      const busy = el.getAttribute("aria-busy") === "true" || el.matches(":disabled") || el.hasAttribute("data-navigation-pending") || !!el.closest("[aria-busy=true]");
      const bar = document.querySelector(".nuxt-loading-indicator");
      const barOn = (!!bar && parseFloat(getComputedStyle(bar).opacity) > 0 && bar.getBoundingClientRect().width > 0)
        || !!document.querySelector("[data-operator-route-bar], [data-navigation-route-bar]");
      const overlays = document.querySelectorAll('[role="dialog"], [role="alertdialog"], [role="menu"], [role="listbox"], [data-navigation-wait-overlay], [data-operator-loading-overlay]').length;
      // O painel da tela começou a sair (`data-state="closed"` dispara a animação de
      // saída): quem tocou em fechar já vê a resposta, antes de o painel sumir do DOM.
      const panel = scope.matches('[role="dialog"]') ? scope.getAttribute("data-state") : "";
      return [location.href, busy, barOn, overlays, panel, el.getAttribute("aria-expanded"), el.getAttribute("aria-pressed"), el.getAttribute("aria-current"), el.getAttribute("aria-selected"), el.getAttribute("data-state"), text()].join("|");
    };
    window.__vis = null;
    window.__t0 = null;
    const pre = state();
    const tick = () => {
      if (window.__t0 != null && state() !== pre) window.__vis = performance.now() - window.__t0;
      if (window.__vis == null) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
    window.__phase = "measure";
    for (const type of ["pointerdown", "click"]) {
      document.addEventListener(type, () => { window.__t0 ??= performance.now(); }, { capture: true, once: true });
    }
    const rect = el.getBoundingClientRect();
    const x = rect.left + rect.width / 2;
    const y = rect.top + rect.height / 2;
    const hit = document.elementFromPoint(x, y);
    return { x, y, covered: !(hit && (hit === el || el.contains(hit))) };
  }, index);
  if (box.covered) return { status: "covered" };
  let navigatedMs = null;
  const clickedAt = Date.now();
  page.on("framenavigated", (frame) => { if (frame === page.mainFrame()) navigatedMs ??= Date.now() - clickedAt; });
  const urlBefore = page.url();
  await page.mouse.click(box.x, box.y);
  await page.waitForFunction(() => window.__vis != null, null, { timeout: WAIT }).catch(() => {});
  const seen = await page.evaluate(() => ({
    vis: window.__vis,
    first: window.__t0 == null ? null : (window.__muts || []).find((m) => m.t >= window.__t0) || null,
    t0: window.__t0,
  })).catch(() => null);
  // A resposta VISÍVEL (amostrada por quadro) manda; sem ela, a navegação de documento.
  const firstMs = seen?.vis != null ? Math.round(seen.vis) : navigatedMs;
  return {
    status: classify(firstMs),
    first_ms: firstMs,
    first_mutation_ms: seen?.first ? Math.round(seen.first.t - seen.t0) : null,
    navigated: page.url() !== urlBefore ? new URL(page.url()).pathname : "",
  };
}

const results = [];
for (const screen of screens) {
  const first = await open(screen);
  if (!first) {
    results.push({ app, screen: screen.screen, path: screen.path, status: "unopened" });
    continue;
  }
  const targets = assignKeys(await collect(first.page, screen));
  await first.context.close();
  console.error(`${app} ${screen.path}: ${targets.length} alvos`);
  for (const target of targets) {
    const row = { app, screen: screen.screen, path: screen.path, tag: target.tag, label: target.label, href: target.href, key: target.key };
    if (target.external || target.current || EXCLUDED.test(target.label)) {
      results.push({ ...row, status: "excluded", ...(target.current ? { note: "aba já aberta" } : {}) });
      continue;
    }
    const opened = await open(screen);
    if (!opened) {
      results.push({ ...row, status: "missing" });
      continue;
    }
    const cdp = await opened.context.newCDPSession(opened.page);
    await cdp.send("Network.enable");
    const measured = await measure(opened.page, cdp, screen, target)
      .catch((error) => ({ status: "missing", note: String(error.message).slice(0, 300) }));
    results.push({ ...row, ...measured });
    console.error(`  ${measured.status.padEnd(11)} ${String(measured.first_ms ?? "-").padStart(5)} ms ${target.tag} "${target.label}"`);
    await opened.context.close();
  }
}
await browser.close();

const outcome = report(screens, results);
mkdirSync(OUT, { recursive: true });
writeFileSync(join(OUT, `${app}.json`), JSON.stringify(results, null, 1));
writeFileSync(join(OUT, `${app}.txt`), outcome.text + "\n");
console.log(outcome.text);
process.exitCode = outcome.ok ? 0 : 1;
