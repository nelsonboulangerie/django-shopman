import { describe, expect, it } from "vitest";
import {
  ANNOUNCED_CAP,
  announcedStorageKey,
  deviceDay,
  previousDay,
  readAnnounced,
  rememberAnnounced,
  type AnnouncedStorage,
} from "../app/utils/announcedFacts";

// A memória do kit dos fatos já anunciados (DEV-2026-1555): por identidade, por dia,
// com teto, e lida com a véspera.

function storage(initial: Record<string, unknown> = {}): AnnouncedStorage & { map: Map<string, string> } {
  const map = new Map(Object.entries(initial).map(([key, value]) => [key, typeof value === "string" ? value : JSON.stringify(value)]));
  return {
    map,
    getItem: (key) => map.get(key) ?? null,
    setItem: (key, value) => { map.set(key, value); },
    removeItem: (key) => { map.delete(key); },
    key: (index) => [...map.keys()][index] ?? null,
    get length() { return map.size; },
  };
}

describe("announcedFacts", () => {
  it("a chave é a do Gestor (`<escopo>_seen_<dia>`) e a véspera é aritmética de calendário", () => {
    expect(announcedStorageKey("gestor", "2026-09-16")).toBe("gestor_seen_2026-09-16");
    expect(previousDay("2026-03-01")).toBe("2026-02-28");
    expect(previousDay("2027-01-01")).toBe("2026-12-31");
    expect(previousDay("ontem")).toBe("");
    expect(deviceDay(new Date(2026, 11, 22, 23, 59))).toBe("2026-12-22");
  });

  it("guarda o anunciado e o devolve numa leitura nova (a recarga da tela)", () => {
    const local = storage();
    rememberAnnounced("kds", "2026-12-22", ["active:1"], local);
    rememberAnnounced("kds", "2026-12-22", ["active:1", "change:1:9:1"], local);
    expect([...readAnnounced("kds", "2026-12-22", local)].sort()).toEqual(["active:1", "change:1:9:1"]);
    expect(readAnnounced("pos_ready", "2026-12-22", local).size).toBe(0);
  });

  it("à meia-noite a véspera vale e passa para o dia novo; os dias velhos saem", () => {
    const local = storage({ "kds_seen_2026-12-20": ["active:0"], "kds_seen_2026-12-21": ["active:1"] });
    expect([...readAnnounced("kds", "2026-12-22", local)]).toEqual(["active:1"]);
    expect(JSON.parse(local.map.get("kds_seen_2026-12-22")!)).toEqual(["active:1"]);
    expect(local.map.has("kds_seen_2026-12-20")).toBe(false);
  });

  it("a tela que vira o dia aberta e grava antes de ler leva a véspera junto", () => {
    const local = storage();
    rememberAnnounced("kds", "2026-12-21", ["active:1"], local);
    rememberAnnounced("kds", "2026-12-22", ["active:2"], local);
    expect([...readAnnounced("kds", "2026-12-23", local)].sort()).toEqual(["active:1", "active:2"]);
  });

  it("os dias velhos saem já na leitura", () => {
    const local = storage({ "kds_seen_2026-12-10": ["active:1"] });
    expect(readAnnounced("kds", "2026-12-22", local).size).toBe(0);
    expect(local.map.has("kds_seen_2026-12-10")).toBe(false);
  });

  it("tem teto por dia: as identidades mais antigas saem primeiro", () => {
    const local = storage();
    rememberAnnounced("kds", "2026-12-22", Array.from({ length: ANNOUNCED_CAP + 5 }, (_, i) => `active:${i}`), local);
    const kept = readAnnounced("kds", "2026-12-22", local);
    expect(kept.size).toBe(ANNOUNCED_CAP);
    expect(kept.has("active:0")).toBe(false);
    expect(kept.has(`active:${ANNOUNCED_CAP + 4}`)).toBe(true);
  });

  it("memória ilegível ou sem storage não quebra a tela", () => {
    expect(readAnnounced("kds", "2026-12-22", storage({ "kds_seen_2026-12-22": "{quebrado" })).size).toBe(0);
    expect(readAnnounced("kds", "2026-12-22", null).size).toBe(0);
    expect(() => rememberAnnounced("kds", "2026-12-22", ["active:1"], null)).not.toThrow();
  });
});
