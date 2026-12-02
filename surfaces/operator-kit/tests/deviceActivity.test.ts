import { describe, expect, it } from "vitest";
import {
  DEVICE_ACTIVITY_COOKIE_NAME,
  DEVICE_ACTIVITY_THROTTLE_MS,
  createDeviceActivityClock,
  parseDeviceActivity,
  type DeviceActivityEnv,
} from "../app/utils/deviceActivity";

/**
 * Navegador de mentira: um cookie é identificado por (nome, domínio), e
 * `document.cookie` devolve todos os homônimos (o de agora, host-only, e um
 * `Domain=` de antes da origem única, se houver).
 */
function fakeBrowser(opts: { secure?: boolean } = {}) {
  let now = Date.parse("2026-09-17T10:00:00Z");
  const jar = new Map<string, string>(); // "domain|name" → value
  const written: string[] = [];
  const env: DeviceActivityEnv = {
    secure: opts.secure ?? true,
    now: () => now,
    readCookies: () => [...jar].map(([key, value]) => `${key.split("|")[1]}=${value}`).join("; "),
    writeCookie(serialized) {
      written.push(serialized);
      const [pair = ""] = serialized.split(";").map((part) => part.trim());
      const [name = "", value = ""] = pair.split("=");
      jar.set(`host|${name}`, value);
    },
  };
  return {
    env,
    jar,
    written,
    advance(ms: number) { now += ms; },
    get now() { return now; },
  };
}

describe("parseDeviceActivity", () => {
  const now = 1_000_000;

  it("vale o maior entre homônimos (host-only e um `Domain=` de antes)", () => {
    expect(parseDeviceActivity(`a=1; ${DEVICE_ACTIVITY_COOKIE_NAME}=900000; ${DEVICE_ACTIVITY_COOKIE_NAME}=950000`, now)).toBe(950_000);
  });

  it("ignora valor no FUTURO — relógio forjado não desliga a trava", () => {
    expect(parseDeviceActivity(`${DEVICE_ACTIVITY_COOKIE_NAME}=${now + 1}`, now)).toBeNull();
    expect(parseDeviceActivity(`${DEVICE_ACTIVITY_COOKIE_NAME}=${now + 1}; ${DEVICE_ACTIVITY_COOKIE_NAME}=10`, now)).toBe(10);
  });

  it("ignora lixo, zero, negativo e nome parecido", () => {
    expect(parseDeviceActivity(`${DEVICE_ACTIVITY_COOKIE_NAME}=abc; ${DEVICE_ACTIVITY_COOKIE_NAME}=0; ${DEVICE_ACTIVITY_COOKIE_NAME}=-5; x_${DEVICE_ACTIVITY_COOKIE_NAME}=900`, now)).toBeNull();
    expect(parseDeviceActivity("", now)).toBeNull();
  });
});

describe("createDeviceActivityClock", () => {
  it("escreve host-only no caminho raiz, Lax, Secure em https, sem dado além do instante", () => {
    const browser = fakeBrowser();
    const clock = createDeviceActivityClock(browser.env);
    expect(clock.mark()).toBe(true);
    expect(browser.written).toEqual([
      `${DEVICE_ACTIVITY_COOKIE_NAME}=${browser.now}; Path=/; Max-Age=86400; SameSite=Lax; Secure`,
    ]);
    expect(clock.read()).toBe(browser.now);
  });

  it("o toque no Gestor é lido pelo PDV (a mesma origem, o mesmo pote)", () => {
    const browser = fakeBrowser();
    createDeviceActivityClock(browser.env).mark();
    expect(createDeviceActivityClock(browser.env).read()).toBe(browser.now);
  });

  it("throttle mora no cookie: dentro de 5 s ninguém reescreve, nem de outro app", () => {
    const browser = fakeBrowser();
    const pdv = createDeviceActivityClock(browser.env);
    const gestor = createDeviceActivityClock(browser.env);
    expect(pdv.mark()).toBe(true);
    for (let i = 0; i < 50; i++) expect(pdv.mark()).toBe(false);
    browser.advance(DEVICE_ACTIVITY_THROTTLE_MS - 1);
    expect(gestor.mark()).toBe(false);
    browser.advance(1);
    expect(gestor.mark()).toBe(true);
    expect(browser.written).toHaveLength(2);
  });

  it("force ignora o throttle (travar re-ancora)", () => {
    const browser = fakeBrowser();
    const clock = createDeviceActivityClock(browser.env);
    clock.mark();
    browser.advance(1);
    expect(clock.mark(true)).toBe(true);
    expect(clock.read()).toBe(browser.now);
  });

  it("valor forjado no futuro não segura o throttle: a próxima atividade sobrescreve", () => {
    const browser = fakeBrowser();
    browser.jar.set(`host|${DEVICE_ACTIVITY_COOKIE_NAME}`, String(browser.now + 10 * 60_000));
    const clock = createDeviceActivityClock(browser.env);
    expect(clock.read()).toBeNull();
    expect(clock.mark()).toBe(true);
    expect(clock.read()).toBe(browser.now);
  });

  it("em http (dev) sai sem Secure", () => {
    const browser = fakeBrowser({ secure: false });
    const clock = createDeviceActivityClock(browser.env);
    clock.mark();
    expect(browser.written).toEqual([`${DEVICE_ACTIVITY_COOKIE_NAME}=${browser.now}; Path=/; Max-Age=86400; SameSite=Lax`]);
  });

  it("sem cookie (leitura ou escrita lançam) degrada sem quebrar quem chama", () => {
    const broken: DeviceActivityEnv = {
      secure: true,
      now: () => 1,
      readCookies: () => { throw new Error("SecurityError"); },
      writeCookie: () => { throw new Error("SecurityError"); },
    };
    const clock = createDeviceActivityClock(broken);
    expect(clock.read()).toBeNull();
    expect(clock.mark()).toBe(false);
    expect(clock.mark(true)).toBe(false);
  });
});
