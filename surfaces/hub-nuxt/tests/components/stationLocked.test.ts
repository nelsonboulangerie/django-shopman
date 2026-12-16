// Central num posto da loja, de manhã, sem ninguém identificado (DEV-2026-1285).
//
// O servidor recusa a leitura da Central com 403 `station_locked`: o posto é
// reconhecido e ninguém disse quem é. A tela dizia "Estação travada / Identifique-se
// com o PIN" e parava ali, sem teclado de PIN, sem crachá e sem "Entrar com senha":
// a pessoa ficava presa, e a única saída era digitar o endereço de outro app (O1).
// A trava do kit (`OperatorLock`) é a porta de quem destrava: a Central a mostra.
import { mockNuxtImport, mountSuspended, registerEndpoint } from "@nuxt/test-utils/runtime";
import { flushPromises, type VueWrapper } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";
import { computed, ref, shallowRef } from "vue";

import App from "~/app.vue";

const STATION_LOCKED = {
  status: 403,
  statusCode: 403,
  data: { detail: "Identifique-se com PIN ou crachá.", error: { code: "station_locked" } },
};

// A leitura da Central, recusada pela trava do posto.
mockNuxtImport("useOperatorHub", () => async () => ({
  data: ref(null),
  hub: computed(() => null),
  tiles: computed(() => []),
  queue: computed(() => null),
  operatorName: computed(() => ""),
  shopName: computed(() => ""),
  pending: ref(false),
  error: shallowRef(STATION_LOCKED),
  refresh: vi.fn(),
}));
mockNuxtImport("useWebPush", () => () => ({
  supported: ref(false),
  permission: ref("default"),
  active: ref(false),
  loading: ref(false),
  unavailableReason: ref(""),
  refresh: vi.fn(),
  activate: vi.fn(),
}));
mockNuxtImport("useConnectivity", () => () => ({ isOnline: ref(true), onReconnect: vi.fn() }));

// A antessala: o posto é reconhecido e ninguém está operando.
registerEndpoint("/api/v1/backstage/operator/session/", () => ({
  station: "balcao-1",
  workstation: null,
  operator: null,
  locked: true,
  pin_must_change: false,
  authorized: false,
  surface_role: null,
  landing_path: "/",
}));

const STUBS = {
  OperatorLock: { name: "OperatorLock", props: ["perm"], template: "<div data-operator-lock />" },
  OperatorStationSetup: true,
  OperatorSuiteShell: { name: "OperatorSuiteShell", template: "<div data-suite-shell />" },
  OfflineBanner: true,
  OperatorSonner: true,
  OperatorPwaRuntime: true,
};

let mounted: VueWrapper | null = null;
afterEach(() => {
  mounted?.unmount();
  mounted = null;
});

describe("Central com o posto travado e ninguém identificado", () => {
  it("mostra a trava do kit (PIN, crachá, senha), e não uma tela sem saída", async () => {
    mounted = (await mountSuspended(App, { route: "/", global: { stubs: STUBS } })) as unknown as VueWrapper;
    await flushPromises();

    expect(mounted.findComponent({ name: "OperatorLock" }).exists()).toBe(true);
    expect(mounted.find("[data-hub-failure]").exists()).toBe(false);
    // Nada da Central por baixo enquanto ninguém se identificou.
    expect(mounted.find("[data-suite-shell]").exists()).toBe(false);
  });
});
