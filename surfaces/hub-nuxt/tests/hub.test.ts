import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

import { OPERATOR_APPS } from "../../operator-kit/appIdentity";
import {
  HUB_NAME,
  HUB_NAMED_OF,
  hubSections,
  needTimeText,
  hubBrandLine,
  hubFailure,
  hubFailureCopy,
  hubGreeting,
  hubIsEmpty,
  HUB_REFRESH_LABEL,
  HUB_REFRESH_SHORT_LABEL,
  readClockLabel,
  staleQueueAlert,
  tileIcon,
  tileIconStyle,
  tileIconUrl,
  tileLinkAttrs,
} from "../app/presentation/hub";
import type { HubTileProjection } from "../app/types/hub";

const tile = (over: Partial<HubTileProjection> = {}): HubTileProjection => ({
  ref: "pos",
  label: "PDV",
  description: "Vender no balcão",
  icon: "shopping-basket",
  url: "http://127.0.0.1:3002/",
  kind: "launch",
  status_attention: "",
  attention_count: 0,
  status_summary: "",
  status_positive: "",
  ...over,
});

describe("presentation/hub", () => {
  it("tileIcon prefixa lucide: quando falta e preserva quando já tem", () => {
    expect(tileIcon({ ref: "loja", icon: "store" })).toBe("lucide:store");
    expect(tileIcon({ ref: "loja", icon: "lucide:store" })).toBe("lucide:store");
    // App de operador: o símbolo da arte, nunca o nome do Django (croissant ≠ baguete).
    expect(tileIcon({ ref: "production", icon: "croissant" })).toBe("tabler:baguette");
    expect(tileIcon({ ref: "pos", icon: "shopping-basket" })).toBe("lucide:shopping-basket");
  });

  it("tileIconUrl aponta para o PNG da família PWA na origem do próprio tile", () => {
    expect(tileIconUrl(tile({ url: "http://127.0.0.1:3002/" }))).toBe(
      "http://127.0.0.1:3002/pwa/pwa-192x192.png?v=3",
    );
    // A query do tile não vaza no ícone.
    expect(tileIconUrl(tile({ url: "https://pdv.boulangerie.com.br/?x=1" }))).toBe(
      "https://pdv.boulangerie.com.br/pwa/pwa-192x192.png?v=3",
    );
    // A Loja (external) publica a mesma família — mesma regra.
    expect(tileIconUrl(tile({ kind: "external", url: "https://boulangerie.com.br/" }))).toBe(
      "https://boulangerie.com.br/pwa/pwa-192x192.png?v=3",
    );
    // Na suíte (ADR-052) o app mora num caminho e publica os ícones sob ele.
    expect(tileIconUrl(tile({ url: "https://sistema.boulangerie.com.br/pdv/" }))).toBe(
      "https://sistema.boulangerie.com.br/pdv/pwa/pwa-192x192.png?v=3",
    );
    // Como o servidor manda a base: sem a barra final (02/12/2026, todo tile mostrava o ✦).
    expect(tileIconUrl(tile({ url: "https://sistema.boulangerie.com.br/pos" }))).toBe(
      "https://sistema.boulangerie.com.br/pos/pwa/pwa-192x192.png?v=3",
    );
  });

  it("tileIconStyle desenha o ícone de reserva como o PNG: creme sobre a cor do app", () => {
    expect(tileIconStyle(tile({ ref: "pos" }))).toEqual({ background: OPERATOR_APPS.pos.color, color: "#FCF7EE" });
    // O tile do Gestor de pedidos se chama `gestor`; a cor é a do app `orders`.
    expect(tileIconStyle(tile({ ref: "gestor" }))?.background).toBe(OPERATOR_APPS.orders.color);
    // A Loja não é app de operador: fica no tom da casa.
    expect(tileIconStyle(tile({ ref: "storefront", kind: "external" }))).toBeNull();
  });

  it("tileIconUrl devolve null para URL que não resolve — a tela cai no Lucide", () => {
    expect(tileIconUrl(tile({ url: "" }))).toBeNull();
    expect(tileIconUrl(tile({ url: "/admin/" }))).toBeNull();
  });

  describe("tileLinkAttrs — como o tile abre", () => {
    const HUB = "https://central.boulangerie/";
    const PDV = "https://pdv.boulangerie/";
    const browser = { installed: false, currentOrigin: HUB };
    const installed = { installed: true, currentOrigin: HUB };

    it("Central em ABA: o app abre na mesma aba, como antes", () => {
      expect(tileLinkAttrs(tile({ kind: "launch", url: PDV }), browser)).toEqual({ target: "_self" });
    });

    it("Central INSTALADA: o app abre na janela DELE — é o conserto da tarja", () => {
      // Abrir dentro da janela da Central sai do `scope` dela: o Chrome desenha a
      // barra de "você saiu do app" e a janela continua com o nome e a cor da
      // Central, não do PDV.
      expect(tileLinkAttrs(tile({ kind: "launch", url: PDV }), installed))
        .toEqual({ target: "_blank", rel: "noopener" });
    });

    it("a loja do cliente abre em outra janela sempre", () => {
      const store = tile({ kind: "external", url: "https://boulangerie.com.br/" });
      for (const context of [browser, installed]) {
        expect(tileLinkAttrs(store, context)).toEqual({ target: "_blank", rel: "noopener" });
      }
    });

    it("tile que aponta para a própria Central não sai da janela", () => {
      expect(tileLinkAttrs(tile({ kind: "launch", url: HUB }), installed)).toEqual({ target: "_self" });
    });
  });

  it("hubIsEmpty reflete a ausência de tiles", () => {
    expect(hubIsEmpty([])).toBe(true);
    expect(hubIsEmpty([tile()])).toBe(false);
  });

  it("hubGreeting personaliza com o nome ou cai no nome do app", () => {
    expect(hubGreeting("Ana")).toBe("Olá, Ana");
    expect(hubGreeting("  ")).toBe("Shopman");
    expect(hubGreeting("")).toBe("Shopman");
  });

  it("a linha de marca é o sistema com a casa do Shop ao lado, nunca uma loja fixa", () => {
    expect(hubBrandLine("Nelson")).toBe("Shopman · Nelson");
    expect(hubBrandLine("  Outra Casa ")).toBe("Shopman · Outra Casa");
    expect(hubBrandLine("")).toBe("Shopman");
    expect(hubBrandLine(null)).toBe("Shopman");
  });

  it("as frases sobre a Central seguem o artigo da identidade", () => {
    expect(HUB_NAMED_OF).toBe("do Shopman");
    expect(hubFailureCopy("forbidden").title).toBe("Você não tem acesso ao Shopman");
  });
});


// ── Por que a Central falhou ────────────────────────────────────────────
//
// ⚠️ `useFetch` popula `error` em qualquer não-2xx, e a Central reduzia CINCO causas
// a um booleano que subia o formulário de senha. No balcão: API fora do ar → senha;
// deploy em andamento → senha; estação travada → SENHA, onde a credencial é PIN.

// Os utilitários reais do kit, resumidos aqui para o teste ser puro (o kit tem os
// seus próprios). O que se prova é a CLASSIFICAÇÃO, não o narrowing do kit.
const helpers = {
  isUnauthenticated: (e: any) =>
    e?.status === 401 || (e?.status === 403 && e?.data?.error?.code === "not_authenticated"),
  isStationLocked: (e: any) => e?.status === 403 && e?.data?.error?.code === "station_locked",
  isTransient: (e: any) => e?.status === 0 || [502, 503, 504].includes(e?.status),
  status: (e: any) => Number(e?.status ?? 0),
};

describe("hubFailure — cada causa tem a sua saída", () => {
  it("sem erro é 'none'", () => {
    expect(hubFailure(null, helpers)).toBe("none");
    expect(hubFailure(undefined, helpers)).toBe("none");
  });

  it("sessão caída pede login — e ela chega como 403, não 401", () => {
    // O backstage roda com um authenticator só, e o DRF rebaixa o 401.
    const caida = { status: 403, data: { error: { code: "not_authenticated" } } };
    expect(hubFailure(caida, helpers)).toBe("login");
    expect(hubFailure({ status: 401 }, helpers)).toBe("login");
  });

  it("estação travada pede PIN, e NÃO senha", () => {
    const travada = { status: 403, data: { error: { code: "station_locked" } } };

    expect(hubFailure(travada, helpers)).toBe("station");
    expect(hubFailureCopy("station").hint).toContain("PIN");
    // Nada de "tentar de novo": quem destrava é a pessoa, não o botão.
    expect(hubFailureCopy("station").retry).toBe(false);
  });

  it("403 comum diz 'sem permissão' e aponta o gerente", () => {
    expect(hubFailure({ status: 403, data: { detail: "Acesso restrito." } }, helpers)).toBe("forbidden");
    expect(hubFailureCopy("forbidden").hint).toContain("gerente");
    expect(hubFailureCopy("forbidden").retry).toBe(false);
  });

  it("rede e 5xx dizem 'indisponível' — e SÓ aqui aparece tentar de novo", () => {
    for (const status of [0, 502, 503, 504, 500]) {
      expect(hubFailure({ status }, helpers)).toBe("unavailable");
    }
    expect(hubFailureCopy("unavailable").retry).toBe(true);
  });

  it("a ordem importa: estação travada é um 403 e não pode cair em 'sem permissão'", () => {
    const travada = { status: 403, data: { error: { code: "station_locked" } } };
    expect(hubFailure(travada, helpers)).not.toBe("forbidden");
  });

  it("só 'login' manda o operador digitar senha", () => {
    const pedeSenha = (["login", "station", "forbidden", "unavailable"] as const).filter(
      (f) => hubFailureCopy(f).title === "Sua sessão expirou",
    );
    expect(pedeSenha).toEqual(["login"]);
  });
});


// ── Um app, UM nome ──────────────────────────────────────────────────────────
//
// O nome do launcher já esteve escrito em três lugares com três grafias, e nada
// travava a divergência: bastava alguém consertar uma tela para os outros dois ficarem
// para trás — foi assim que o Gestor virou "Gestor" na janela e "Gestor de pedidos" no
// tile. Agora a tela inteira lê `HUB_NAME`, que sai do `app-identity.json`: a mesma
// fonte do manifesto, da barra de título e do ícone. O que este bloco impede é a volta
// do literal digitado à mão, que é a forma que a divergência tem de renascer.
const APP_DIR = resolve(dirname(fileURLToPath(import.meta.url)), "..", "app");

/** Comentário é prosa, não tela: sai antes da varredura (mesma regra do kit). */
function withoutComments(source: string): string {
  return source
    .replace(/<!--[\s\S]*?-->/g, "")
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/(^|\s)\/\/[^\n]*/g, "$1");
}

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((entry) => {
    const path = join(dir, entry);
    if (statSync(path).isDirectory()) return sourceFiles(path);
    return /\.(vue|ts)$/.test(entry) ? [path] : [];
  });
}

describe("camada da suíte (prévia v4)", () => {
  it("Precisa de você: o tempo de cada item na frase da fila, pela hora do servidor", () => {
    const now = Date.parse("2026-12-01T15:00:00-03:00");
    const item = {
      key: "k", app: "gestor", app_label: "Gestor", kind: "order_to_accept", title: "Pedido K7Q2 para aceitar",
      detail: "", waiting_since: "2026-12-01T14:48:00-03:00", due_at: "2026-12-01T15:04:00-03:00",
      due_label: "aceita sozinho em", due_style: "countdown", due_clock: "", time_mode: "until",
      attention: true, action_label: "Aceitar", url: "https://x.test/",
    };
    expect(needTimeText(item, now)).toBe("aceita sozinho em 4 min");
    expect(needTimeText({ ...item, due_style: "clock", due_clock: "15:30", due_label: "retira às" }, now)).toBe("retira às 15h30");
    expect(needTimeText({ ...item, due_label: "", due_style: "" }, now)).toBe("espera há 12 min");
    expect(needTimeText({ ...item, due_at: "2026-12-01T14:59:00-03:00" }, now)).toBe("passou do prazo");
  });

  it("a hora em destaque, com o dia embaixo, é a peça do kit (a do KDS), na mesa e no celular", () => {
    const app = readFileSync(resolve(APP_DIR, "app.vue"), "utf8");
    // Dono, 02/12/2026: a hora no mesmo peso da saudação, à direita; o dia embaixo.
    expect(app).toMatch(/data-hub-clock>\s*<OperatorClock part="time" :offset-ms="clockOffset" class="font-semibold text-highlighted" \/>/);
    expect(app).toContain('<OperatorClock part="day" :offset-ms="clockOffset" class="absolute top-full right-0 mt-1" />');
    expect(app).toMatch(/data-hub-phone-greeting[\s\S]{0,120}<\/h1>\s*<OperatorClock\s+part="time"[\s\S]{0,120}text-xl font-semibold text-highlighted/);
    expect(app).toMatch(/text-right[^"]*" data-hub-clock-phone-day>\s*<OperatorClock part="day"/);
    // A bolinha: aberto verde, fechado apagado, para a loja e para o caixa.
    expect(app).toContain("line.tone === 'positive' || line.tone === 'off'");
    expect(app).toContain("data-hub-clock-phone");
  });

  it("Início e Precisa de você no topo da barra lateral; Configurações só com o endereço", () => {
    expect(hubSections().map(section => section.label)).toEqual(["Início", "Precisa de você"]);
    expect(hubSections({ settingsUrl: "https://admin.example.test/admin/" }).map(section => section.label)).toEqual([
      "Início",
      "Precisa de você",
      "Configurações",
    ]);
  });
});

describe("um app, um nome", () => {
  const name = OPERATOR_APPS.hub.label;

  it("a tela chama o app pelo nome do manifesto", () => {
    expect(HUB_NAME).toBe(name);
    expect(hubGreeting("")).toBe(name);
    expect(hubFailureCopy("forbidden").title).toContain(name);
    expect(hubFailureCopy("unavailable").title).toContain(name);
  });

  it("nenhuma tela reescreve o nome à mão", () => {
    const offenders = sourceFiles(APP_DIR).filter(file => withoutComments(readFileSync(file, "utf8")).includes(name));
    expect(offenders, `o nome do app vem de HUB_NAME, nunca de um literal`).toEqual([]);
  });

  it("a tela de offline (HTML estático, sem JS) acompanha o nome", () => {
    // Este é o ÚNICO lugar que precisa do literal: é servido pelo service worker com a
    // rede caída, sem bundle para importar nada. Por isso o teste vem buscá-lo aqui.
    const offline = readFileSync(resolve(APP_DIR, "..", "public", "offline.html"), "utf8");
    expect(offline).toContain(name);
  });
});

// Fase 2 (WP-FASE2-UX-OPERADOR, onda da Central): a Central no shell da suíte, com as
// peças do kit no lugar delas e o conjunto mínimo.
describe("a Central no shell da suíte (fase 2)", () => {
  const app = readFileSync(resolve(APP_DIR, "app.vue"), "utf8");
  const template = app.slice(app.indexOf("<template>"));

  it("veste o shell e o cabeçalho do kit, com aviso e ⋯ nos lugares declarados", () => {
    expect(template).toContain("<OperatorSuiteShell");
    expect(template).toContain(':sections="sections"');
    expect(template).toContain("<OperatorPageHeader");
    expect(template).toContain(':alerts="alerts"');
    expect(template).toContain(':actions="headerActions"');
    // A variante "início": o selo é identidade, sem caminho de volta.
    expect(template).toMatch(/<OperatorAppSeal\s+home\b/);
  });

  it("estado da tela pelo OperatorScreenState: sem app e falha", () => {
    expect(template.match(/<OperatorScreenState\b/g)?.length ?? 0).toBeGreaterThanOrEqual(2);
  });

  it("conjunto mínimo: nada cru, nada nativo, nenhuma régua de largura no script", () => {
    expect(template).not.toMatch(/<button\b|<table\b|UiNativeSelect|<select\b/);
    expect(app).not.toMatch(/useMediaQuery|useSuiteRailShown|data-suite=/);
  });
});

describe("selo, aviso e nome acessível do bloco", () => {
  it("o selo diz a cadência pela voz aprovada, só no curto (dono, 01/12/2026)", () => {
    expect(HUB_REFRESH_LABEL).toBe("Atualiza sozinho a cada 30 s");
    expect(HUB_REFRESH_SHORT_LABEL).toBe("A cada 30 s");
    const app = readFileSync(resolve(APP_DIR, "app.vue"), "utf8");
    expect(app).toContain(':label="HUB_REFRESH_SHORT_LABEL"');
    expect(app).not.toContain(':label="HUB_REFRESH_LABEL"');
  });

  it("a releitura que falha diz de quando é a tela, e nunca usa travessão", () => {
    expect(staleQueueAlert("10h42")).toEqual({
      title: "Os apps não foram atualizados.",
      description: "O que está na tela é de 10h42.",
    });
    expect(staleQueueAlert("").description).toBe("O que está na tela pode estar desatualizado.");
    expect(readClockLabel(Date.parse("2026-10-03T13:42:00Z"), "America/Sao_Paulo")).toBe("10h42");
    expect(readClockLabel(Number.NaN)).toBe("");
  });
});
