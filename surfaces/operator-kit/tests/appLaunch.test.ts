import { describe, expect, it } from "vitest";
import {
  crossAppLinkAttrs,
  EXTERNAL_LINK_ATTRS,
  houseHref,
  parseSuiteLinks,
  sameOrigin,
  suiteHref,
} from "../app/presentation/appLaunch";

const PDV = "https://pdv.boulangerie";
const CENTRAL = "https://central.boulangerie/";

describe("sameOrigin", () => {
  it("relativo é sempre a própria origem", () => {
    expect(sameOrigin("/session", PDV)).toBe(true);
    expect(sameOrigin("/display", PDV)).toBe(true);
  });

  it("o subdomínio irmão é OUTRA origem — é disso que nasce a tarja", () => {
    expect(sameOrigin(CENTRAL, PDV)).toBe(false);
    expect(sameOrigin("https://cozinha.boulangerie/", PDV)).toBe(false);
  });

  it("a mesma origem escrita por extenso continua a mesma", () => {
    expect(sameOrigin("https://pdv.boulangerie/session", PDV)).toBe(true);
  });

  it("href quebrado não vira navegação para fora", () => {
    expect(sameOrigin("::não é url::", PDV)).toBe(true);
  });
});

describe("crossAppLinkAttrs", () => {
  it("INSTALADO: o outro app abre na janela dele, e o `noopener` é o que permite isso", () => {
    // Capturável = cria frame novo e não é contexto auxiliar. `_blank` sem `noopener`
    // guarda `opener`, é auxiliar, e o Chrome NÃO captura — abriria uma janela solta
    // do navegador em vez do app.
    expect(crossAppLinkAttrs({ installed: true, href: CENTRAL, currentOrigin: PDV }))
      .toEqual({ target: "_blank", rel: "noopener" });
  });

  it("NAVEGADOR: segue na mesma aba — `_blank` ali só empilharia aba a cada troca", () => {
    expect(crossAppLinkAttrs({ installed: false, href: CENTRAL, currentOrigin: PDV }))
      .toEqual({ target: "_self" });
  });

  it("mesma origem nunca sai da janela, instalado ou não", () => {
    for (const installed of [true, false]) {
      expect(crossAppLinkAttrs({ installed, href: "/session", currentOrigin: PDV }))
        .toEqual({ target: "_self" });
    }
  });

  it("href vazio não vira link para lugar nenhum", () => {
    expect(crossAppLinkAttrs({ installed: true, href: "", currentOrigin: PDV }))
      .toEqual({ target: "_self" });
  });

  it("link para fora da casa abre em outra janela sempre", () => {
    expect(EXTERNAL_LINK_ATTRS).toEqual({ target: "_blank", rel: "noopener" });
  });
});

// Coordenação, 21/11/2026: link para FORA da casa abre em nova aba, sempre. O operador
// não perde o Gestor para ir ao Portal. Entre apps da casa, a regra de sempre.
describe("houseHref: app da casa × site de fora", () => {
  const GESTOR = "https://gestor.boulangerie.com.br";

  it("o irmão sob o mesmo domínio e a API são da casa", () => {
    expect(houseHref("https://pdv.boulangerie.com.br/", GESTOR)).toBe(true);
    expect(houseHref("https://api.boulangerie.com.br/admin/", GESTOR)).toBe(true);
    expect(houseHref("https://boulangerie.com.br/", GESTOR)).toBe(true);
    expect(houseHref(CENTRAL, PDV)).toBe(true); // o local, `.boulangerie`
  });

  it("em dev, outra porta no mesmo host é da casa", () => {
    expect(houseHref("http://127.0.0.1:3002/", "http://127.0.0.1:3004")).toBe(true);
    expect(houseHref("http://192.168.0.9:3002/", "http://127.0.0.1:3004")).toBe(false);
    // `localhost` e `127.0.0.1` são esta máquina: o mesmo lugar.
    expect(houseHref("http://127.0.0.1:3005/", "http://localhost:3000")).toBe(true);
  });

  it("Portal do iFood, ManyChat, Google, WhatsApp e a loja do cliente são de fora", () => {
    for (const href of [
      "https://portal.ifood.com.br/",
      "https://app.manychat.com/fb123/chat/9",
      "https://merchants.google.com/",
      "https://wa.me/5543999990000",
      "https://www.nelsonboulangerie.com.br/pedido/A17",
    ])
      expect(houseHref(href, GESTOR)).toBe(false);
  });

  it("sufixo público nunca vira domínio da casa", () => {
    expect(houseHref("https://outra-loja.com.br/", "https://boulangerie.com.br")).toBe(false);
    expect(houseHref("https://qualquer.com/", "https://loja.com")).toBe(false);
  });

  it("relativo e inválido não viram navegação para fora", () => {
    expect(houseHref("/pedidos", GESTOR)).toBe(true);
    expect(houseHref("::não é url::", GESTOR)).toBe(true);
  });
});

describe("crossAppLinkAttrs: site de fora", () => {
  it("abre em nova aba instalado ou não, com noopener", () => {
    for (const installed of [true, false]) {
      expect(
        crossAppLinkAttrs({ installed, href: "https://portal.ifood.com.br/", currentOrigin: "https://gestor.boulangerie.com.br" }),
      ).toEqual({ target: "_blank", rel: "noopener" });
    }
  });

  it("o app irmão segue a regra de sempre: na aba, a mesma; instalado, a janela dele", () => {
    const href = "https://pdv.boulangerie.com.br/";
    const currentOrigin = "https://gestor.boulangerie.com.br";
    expect(crossAppLinkAttrs({ installed: false, href, currentOrigin })).toEqual({ target: "_self" });
    expect(crossAppLinkAttrs({ installed: true, href, currentOrigin })).toEqual({ target: "_blank", rel: "noopener" });
  });
});

describe("suíte (ADR-052): o link de outro app fica no hostname da suíte", () => {
  const links = parseSuiteLinks(JSON.stringify({ "pdv.boulangerie.com.br": "/pdv/", "central.boulangerie.com.br": "/central/" }));
  const here = "sistema.boulangerie.com.br";

  it("subdomínio de app montado vira o caminho dele no mesmo host, sem esquema", () => {
    expect(suiteHref("https://central.boulangerie.com.br", links, here)).toBe("//sistema.boulangerie.com.br/central/");
    expect(suiteHref("https://pdv.boulangerie.com.br/session?x=1#y", links, here)).toBe("//sistema.boulangerie.com.br/pdv/session?x=1#y");
  });

  it("app fora da suíte, relativo, vazio ou fora da suíte: como veio", () => {
    expect(suiteHref("https://gestor.boulangerie.com.br/pedido/1", links, here)).toBe("https://gestor.boulangerie.com.br/pedido/1");
    expect(suiteHref("/catalog", links, here)).toBe("/catalog");
    expect(suiteHref("", links, here)).toBe("");
    expect(suiteHref("https://pdv.boulangerie.com.br/", {}, here)).toBe("https://pdv.boulangerie.com.br/");
    expect(suiteHref("https://pdv.boulangerie.com.br/", links, "")).toBe("https://pdv.boulangerie.com.br/");
  });

  it("o endereço reescrito é da mesma origem: abre na mesma janela, instalado ou não", () => {
    const href = suiteHref("https://central.boulangerie.com.br", links, here);
    expect(crossAppLinkAttrs({ installed: true, href, currentOrigin: `https://${here}` })).toEqual({ target: "_self" });
  });

  it("o mapa aceita texto JSON ou objeto e descarta o que não é caminho de um nível", () => {
    expect(parseSuiteLinks("")).toEqual({});
    expect(parseSuiteLinks("{lixo")).toEqual({});
    expect(parseSuiteLinks({ "PDV.x": "/pdv/", "y": "/a/b/", "z": 3 })).toEqual({ "pdv.x": "/pdv/" });
  });
});
