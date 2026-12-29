import { afterEach, describe, expect, it } from "vitest";
import { mountSuspended } from "@nuxt/test-utils/runtime";

import PosPaymentWorkspace from "~/components/PosPaymentWorkspace.vue";
import type { POSCartItem, POSSaleReviewProjection } from "~/types/pos";
import { formatBRL } from "~/utils/posIntent";

import { warmUpMount } from "../support/mountWarmup";
import { unmountMounted } from "../support/mountedWrappers";

// Este arquivo roda no primeiro lote, com o Vite frio: o primeiro mount paga a
// raiz do app num hook, fora do primeiro teste (ver `mountWarmup.ts`).
warmUpMount();

function item(overrides: Partial<POSCartItem> & { sku: string; name: string }): POSCartItem {
  return { price_q: 1000, qty: 1, notes: "", ...overrides };
}

function review(overrides: Partial<POSSaleReviewProjection> = {}): POSSaleReviewProjection {
  return {
    total_q: 1000,
    total_display: "R$ 10,00",
    subtotal_q: 1000,
    subtotal_display: "R$ 10,00",
    requires_manager_approval: false,
    ...overrides,
  } as POSSaleReviewProjection;
}

function props(overrides: Record<string, unknown> = {}) {
  return {
    tabDisplay: "M1",
    items: [item({ sku: "PAO", name: "Pão" })],
    hasOpenTab: true,
    fulfillmentOptions: [{ ref: "pickup", label: "Retirada", description: "", requires_address: false }],
    paymentMethods: [
      { ref: "cash", label: "Dinheiro" },
      { ref: "pix", label: "Pix" },
      { ref: "card", label: "Cartão" },
      { ref: "mixed", label: "Misto" },
    ],
    paymentCollections: [],
    checkoutContract: { capabilities: {}, receipt_channels: [] },
    addressAutocomplete: null,
    customerLookup: null,
    searchResults: [],
    searchBusy: false,
    review: review(),
    discountTypes: [],
    discountReasons: [],
    discountType: "percent",
    discountValue: "",
    discountReason: "",
    managerApproved: false,
    managers: [],
    fulfillmentType: "pickup",
    fulfillmentConfirmed: true,
    paymentCollection: "terminal",
    paymentTenders: [],
    splitCount: 0,
    splitPaidCount: 0,
    splitNote: "",
    selectedTenderIndex: -1,
    selectedTenderMethod: "",
    paymentTotalQ: 1000,
    paymentRemainingQ: 1000,
    paymentChangeQ: 0,
    paymentCovered: false,
    customerName: "",
    customerPhone: "",
    customerTaxId: "",
    customerEmail: "",
    deliveryAddress: "",
    deliveryAddressStructured: {},
    deliveryStreetNumber: "",
    deliveryNeighborhood: "",
    deliveryComplement: "",
    deliveryInstructions: "",
    deliveryDate: "",
    deliveryTimeSlot: "",
    deliveryFeeInput: "",
    deliveryFeeQ: 0,
    deliverySlots: [],
    scheduleToday: "",
    changeForInput: "",
    orderNotes: "",
    receiptChannels: [],
    receiptEmail: "",
    saveReceiptContact: null,
    saveReceiptTaxId: null,
    loading: false,
    lookupBusy: false,
    ...overrides,
  };
}

// Os quatro rótulos que o botão principal assume. "Tentar de novo" entrou quando
// a revisão que falha deixou de girar para sempre e virou a própria saída.
const cta = (w: Awaited<ReturnType<typeof mountSuspended>>) =>
  w.findAll("button").find((b) => /Validar|Pedir autorização|Calculando o total|Tentar de novo/.test(b.text()));

// A FAIXA ÚNICA DE AVISOS, no topo da coluna do valor: o bloqueio primeiro (com
// o toque que resolve), depois as consequências, depois as ressalvas da review.
const avisos = (w: Awaited<ReturnType<typeof mountSuspended>>) => w.find('[aria-label="Avisos"]');
const linhasDeAviso = (w: Awaited<ReturnType<typeof mountSuspended>>) =>
  w.findAll('[aria-label="Avisos"] li').map((li) => li.text());

// A leitura viva (Restante/Troco/Pago) só aparece depois de injetar um tender.
const tender = { method: "cash", amount_q: 1000, collection: "terminal" as const };

describe("PosPaymentWorkspace — instrumento de pagamento", () => {
  it("mostra os métodos injetáveis e esconde 'mixed'", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, { props: props() });
    const text = wrapper.text();
    expect(text).toContain("Dinheiro");
    expect(text).toContain("Pix");
    expect(text).toContain("Cartão");
    expect(text).not.toContain("Misto"); // injectableMethods filtra "mixed"
  });

  it("tocar num método lança um tender (addTender com o ref)", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, { props: props() });
    const pix = wrapper.findAll("button").find((b) => b.text().includes("Pix"));
    await pix!.trigger("click");
    expect(wrapper.emitted("addTender")?.[0]).toEqual(["pix"]);
  });
});

describe("PosPaymentWorkspace — seções semânticas da coluna de trabalho", () => {
  it("cada coluna tem um assunto: instrumento à esquerda, pedido à direita", async () => {
    // Cliente, recebimento e desconto saíram daqui: são fatos da venda,
    // decididos antes e revisados de relance, e aqui empurravam a Nota fiscal
    // para baixo da dobra — as perguntas que se faz com o cliente na frente.
    // Odoo e Square fazem o mesmo corte. Eles agora moram na COLUNA DE CONTEXTO
    // (uma terceira coluna, a partir de `xl`), então a checagem é por coluna e
    // não pela tela inteira: o que não pode voltar é o instrumento acumular.
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({ discountTypes: [{ ref: "percent", label: "Percentual" }] }),
    });
    const instrument = wrapper.find(".order-2");
    const inInstrument = instrument.findAll("section[aria-label]").map((s) => s.attributes("aria-label"));
    // A coluna do instrumento tem DUAS seções e a ordem importa: o que age sobre
    // a LINHA em cima (métodos + teclado), o que age sobre o VALOR embaixo.
    // A Nota fiscal saiu daqui — ela é o que sai do PEDIDO, e foi para a coluna
    // do pedido.
    expect(inInstrument).toEqual(["Ajustes da conta", "Forma de pagamento"]);

    // A coluna da direita ficou com UM trabalho: o resumo do pedido. Cliente e
    // recebimento saíram para a barra do topo, que segue visível no checkout —
    // eles são fatos do PEDIDO, decididos na abertura do atendimento.
    const context = wrapper.find(".order-3");
    const inContext = context.findAll("section[aria-label]").map((s) => s.attributes("aria-label"));
    expect(inContext).toEqual(["Resumo do pedido"]);
    // Com NFC-e no contrato, a Nota fiscal é a segunda — fixa embaixo do resumo.
    const comFiscal = await mountSuspended(PosPaymentWorkspace, {
      props: props({ checkoutContract: { capabilities: { supports_fiscal_document: true }, receipt_channels: [] } }),
    });
    expect(comFiscal.find(".order-3").findAll("section[aria-label]").map((s) => s.attributes("aria-label")))
      .toEqual(["Resumo do pedido", "Nota fiscal"]);
    expect(comFiscal.find(".order-2").text()).not.toContain("CPF na nota?");
  });

  it("a entrega usa o mesmo teclado sem campo paralelo de troco", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        fulfillmentType: "delivery",
        paymentCollection: "on_delivery",
        changeForInput: "5,00",
        paymentTotalQ: 1000,
      }),
    });
    // ONDE se recebe é forma de pagamento, não contexto da venda.
    const receiving = wrapper.find('section[aria-label="Forma de pagamento"]');
    // Rótulo diz o MOMENTO: "troco" sozinho confundia com o troco do numpad,
    // que é dinheiro na mão agora — este é o pagamento na porta, depois.
    expect(receiving.text()).not.toContain("Com quanto vai pagar na porta?");
    expect(receiving.find('[aria-label="Teclado de valor"]').exists()).toBe(true);
    // Na retirada o campo não existe.
    const pickup = await mountSuspended(PosPaymentWorkspace, { props: props() });
    expect(pickup.text()).not.toContain("Com quanto vai pagar na porta?");
  });
});

describe("PosPaymentWorkspace — leitura viva (Restante/Troco)", () => {
  it("mostra 'Restante' enquanto não cobre", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({ paymentTenders: [{ ...tender, amount_q: 500 }], selectedTenderIndex: 0, paymentCovered: false, paymentRemainingQ: 500 }),
    });
    expect(wrapper.text()).toContain("Restante");
  });

  // Coberto exatamente = "Restante R$ 0,00". O rótulo "Pago" sobre um zero lia-se
  // como "não pagou nada" bem na hora em que o cliente entregou o dinheiro.
  it("mostra 'Restante R$ 0,00' quando coberto exatamente, nunca 'Pago'", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({ paymentTenders: [tender], selectedTenderIndex: 0, paymentCovered: true, paymentRemainingQ: 0 }),
    });
    const text = wrapper.text();
    expect(text).toContain("Restante");
    // formatBRL usa espaço não-quebrável; comparar com o próprio formatador.
    expect(text).toContain(formatBRL(0));
    expect(text).not.toContain("Pago");
  });

  it("mostra 'Troco' quando há troco", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({ paymentTenders: [{ ...tender, amount_q: 1500 }], selectedTenderIndex: 0, paymentCovered: true, paymentChangeQ: 500 }),
    });
    expect(wrapper.text()).toContain("Troco");
  });
});

describe("PosPaymentWorkspace — gate do Validar", () => {
  it("Validar fica desabilitado enquanto não cobre o total", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, { props: props({ paymentCovered: false }) });
    expect(cta(wrapper)!.attributes("disabled")).toBeDefined();
  });

  it("coberto + review presente → 'Validar' habilita e emite submit", async () => {
    // Com tender: `isPaymentCovered` exige pelo menos uma linha, e o bloqueio do
    // CTA e o `disabled` passaram a ser a MESMA lista — sem linha nenhuma o
    // botão travava por "Escolha a forma de pagamento", que é o certo.
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({ paymentTenders: [tender], paymentCovered: true, paymentRemainingQ: 0 }),
    });
    const button = cta(wrapper)!;
    expect(button.text()).toContain("Validar");
    expect(button.attributes("disabled")).toBeUndefined();
    await button.trigger("click");
    expect(wrapper.emitted("submit")).toHaveLength(1);
  });

  it("salvamento do cliente em voo trava clique e atalho de Validar", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        paymentTenders: [tender], paymentCovered: true, paymentRemainingQ: 0, lookupBusy: true,
      }),
    });
    expect(cta(wrapper)!.attributes("disabled")).toBeDefined();
    await cta(wrapper)!.trigger("click");
    expect(wrapper.emitted("submit")).toBeUndefined();
  });

  it("review sem total (stale) mostra 'Calculando o total…' e mantém desabilitado", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({ review: null, paymentCovered: true }),
    });
    const button = cta(wrapper)!;
    expect(button.text()).toContain("Calculando o total");
    expect(button.attributes("disabled")).toBeDefined();
  });

  it("aprovação de gerente pendente → 'Pedir autorização' NÃO finaliza direto", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        paymentCovered: true,
        review: review({ requires_manager_approval: true }),
        managerApproved: false,
      }),
    });
    const button = cta(wrapper)!;
    expect(button.text()).toContain("Pedir autorização");
    await button.trigger("click");
    expect(wrapper.emitted("submit")).toBeUndefined(); // abre o diálogo de autorização
  });
});

describe("PosPaymentWorkspace — numpad edita o tender selecionado", () => {
  it("dígitos ficam desabilitados sem tender selecionado", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, { props: props({ selectedTenderIndex: -1 }) });
    expect(wrapper.find('[aria-label="Dígito 5"]').attributes("disabled")).toBeDefined();
  });

  it("com um tender selecionado, o dígito emite tenderDigit", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        paymentTenders: [{ method: "cash", amount_q: 1000, collection: "terminal" }],
        selectedTenderIndex: 0,
        selectedTenderMethod: "cash",
      }),
    });
    const five = wrapper.find('[aria-label="Dígito 5"]');
    expect(five.attributes("disabled")).toBeUndefined();
    await five.trigger("click");
    expect(wrapper.emitted("tenderDigit")?.[0]).toEqual(["5"]);
  });

  it("cédulas de dinheiro só aparecem com o método cash selecionado", async () => {
    const noCash = await mountSuspended(PosPaymentWorkspace, {
      props: props({ paymentTenders: [{ method: "pix", amount_q: 1000, collection: "terminal" }], selectedTenderIndex: 0, selectedTenderMethod: "pix" }),
    });
    expect(noCash.find('[aria-label="Cédulas recebidas"]').exists()).toBe(false);

    const cash = await mountSuspended(PosPaymentWorkspace, {
      props: props({ paymentTenders: [{ method: "cash", amount_q: 1000, collection: "terminal" }], selectedTenderIndex: 0, selectedTenderMethod: "cash" }),
    });
    expect(cash.find('[aria-label="Cédulas recebidas"]').exists()).toBe(true);
  });
});

describe("PosPaymentWorkspace — Exato e Limpar na coluna do numpad", () => {
  const cashSelected = {
    paymentTenders: [{ method: "cash", amount_q: 400, collection: "terminal" }],
    selectedTenderIndex: 0,
    selectedTenderMethod: "cash",
  };

  it("Exato emite tenderExact quando há linha selecionada", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, { props: props(cashSelected) });
    const exact = wrapper.find('[aria-label="Exato: a linha assume o restante"]');
    expect(exact.attributes("disabled")).toBeUndefined();
    await exact.trigger("click");
    expect(wrapper.emitted("tenderExact")).toHaveLength(1);
  });

  it("Limpar emite tenderClear quando há linha selecionada", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, { props: props(cashSelected) });
    const clear = wrapper.find('[aria-label="Limpar: zera o valor da linha"]');
    await clear.trigger("click");
    expect(wrapper.emitted("tenderClear")).toHaveLength(1);
  });

  it("sem linha selecionada, Exato e Limpar ficam desabilitados", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, { props: props({ selectedTenderIndex: -1 }) });
    expect(wrapper.find('[aria-label="Exato: a linha assume o restante"]').attributes("disabled")).toBeDefined();
    expect(wrapper.find('[aria-label="Limpar: zera o valor da linha"]').attributes("disabled")).toBeDefined();
  });
});

describe("PosPaymentWorkspace — total que ainda pode mudar não aparece como total", () => {
  // Regra do dono: sem a revisão do servidor, o herói não mostra número. Nem o
  // interino do composable (último total vencido ou estimativa do carrinho),
  // nem o bruto dos itens. O valor bruto aparecer noutro lugar da tela é
  // legítimo (o resumo do pedido lista a linha pelo preço dela), então a
  // negativa é sobre o herói.
  it("em cálculo, o herói diz 'Calculando…' e nenhum valor", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({ review: null, paymentTotalQ: 900 }), // itens brutos = 1000
    });
    const hero = wrapper.find("[data-pos-total]");
    expect(hero.attributes("data-pos-total-state")).toBe("calculating");
    expect(hero.attributes("aria-busy")).toBe("true");
    expect(hero.text()).toContain("Calculando…");
    expect(hero.text()).not.toMatch(/R\$/);
  });

  it("com troco na mesa e total em cálculo, nem troco nem restante aparecem", async () => {
    // O troco é conta sobre o total: com o interino, a tela anunciaria um troco
    // que o total confirmado desmente (o desconto acabou de mudar).
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        review: null, paymentTotalQ: 1000, paymentTenders: [{ ...tender, amount_q: 2000 }],
        paymentChangeQ: 1000, paymentRemainingQ: 0, paymentCovered: true,
      }),
    });
    const hero = wrapper.find("[data-pos-total]");
    expect(hero.text()).not.toContain("Troco");
    expect(hero.text()).not.toMatch(/R\$/);
    expect(wrapper.text()).toContain("espera o total");
  });

  it("falhou: o herói diz que não há total e por quê", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({ review: null, reviewFailed: true, reviewFailureReason: "Sem conexão com o servidor." }),
    });
    const hero = wrapper.find("[data-pos-total]");
    expect(hero.attributes("data-pos-total-state")).toBe("failed");
    expect(hero.text()).toContain("Total não calculado");
    expect(hero.text()).toContain("Sem conexão com o servidor.");
    expect(hero.text()).not.toMatch(/R\$/);
  });

  it("confirmado: o herói mostra o total do servidor", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({ review: review({ total_q: 850, total_display: "R$ 8,50" }), paymentTotalQ: 850 }),
    });
    const hero = wrapper.find("[data-pos-total]");
    expect(hero.attributes("data-pos-total-state")).toBe("confirmed");
    expect(hero.text()).toContain("R$ 8,50");
  });
});

describe("PosPaymentWorkspace — a coluna de contexto", () => {
  it("o RESUMO DO PEDIDO lista o que está sendo cobrado, item a item", async () => {
    // O checkout mostrava um total e mais nada. O operador saía da tela de venda,
    // onde via a lista, e chegava numa tela onde a lista não existe — justo
    // quando o cliente pergunta "por que deu isso?".
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        items: [
          { sku: "CROISSANT", name: "Croissant Tradicional", qty: 2, price_q: 1300, notes: "" },
          { sku: "PAO", name: "Pão", qty: 1, price_q: 500, notes: "" },
        ],
      }),
    });
    const summary = wrapper.find('section[aria-label="Resumo do pedido"]');
    const text = summary.text();
    expect(text).toContain("Croissant Tradicional");
    expect(text).toContain(formatBRL(2600));
    expect(text).toContain("Pão");
    expect(text).toContain(formatBRL(500));
    expect(text).toContain("3 itens");
  });

  it("sem nada lançado, o resumo diz isso em vez de ficar em branco", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, { props: props({ items: [] }) });
    expect(wrapper.find('section[aria-label="Resumo do pedido"]').text()).toContain("Nada lançado");
  });

  it("review sem os escopos separados (deploy em voo) volta a UMA linha de desconto", async () => {
    // Um bloco que abre "Subtotal" e "Taxa" e esconde o desconto não fica
    // incompleto — fica MENTINDO, porque as linhas visíveis deixam de somar o
    // total. Somar errado é pior do que detalhar de menos.
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        review: review({
          subtotal_q: 5100, subtotal_display: formatBRL(5100),
          discount_q: 510, discount_display: formatBRL(510),
          line_discount_q: 0, order_discount_q: 0,
          total_q: 4590, total_display: formatBRL(4590),
        }),
      }),
    });
    const dl = wrapper.find('section[aria-label="Resumo do pedido"] dl');
    expect(dl.findAll("dt").map((dt) => dt.text())).toEqual(["Subtotal", "Descontos", "Total"]);
    expect(dl.text()).toContain(formatBRL(510));
  });

  it("subtotal, desconto e taxa só aparecem quando existem", async () => {
    // Subtotal sozinho ao lado de um total igual a ele é uma linha que não
    // informa nada — a decomposição existe para explicar uma diferença.
    const plain = await mountSuspended(PosPaymentWorkspace, { props: props() });
    expect(plain.find('section[aria-label="Resumo do pedido"] dl').exists()).toBe(false);

    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        review: review({
          subtotal_q: 5100,
          subtotal_display: formatBRL(5100),
          discount_q: 510,
          discount_display: formatBRL(510),
          order_discount_q: 510,
          order_discount_display: formatBRL(510),
          delivery_fee_q: 800,
          delivery_fee_display: formatBRL(800),
          total_q: 5390,
          total_display: formatBRL(5390),
        }),
      }),
    });
    const dl = wrapper.find('section[aria-label="Resumo do pedido"] dl');
    expect(dl.exists()).toBe(true);
    expect(dl.text()).toContain(formatBRL(5100));
    expect(dl.text()).toContain(formatBRL(510));
    expect(dl.text()).toContain(formatBRL(800));
  });

  it("cliente e recebimento NÃO existem nesta tela — moram na barra do topo", async () => {
    // Eles estavam aqui em duas formas ao mesmo tempo (linha de chips e coluna),
    // e a barra do topo já os carregava na tela de venda. Três lugares para dois
    // fatos. Agora a barra é o único dono, e ela acompanha a venda inteira.
    const wrapper = await mountSuspended(PosPaymentWorkspace, { props: props() });
    expect(wrapper.findAll("[data-context-entry]")).toHaveLength(0);
    expect(wrapper.find(".order-2").text()).not.toContain("Sem cliente");
  });

  it("desconto e divisão são AJUSTES DA CONTA, e vêm ANTES da forma de pagamento", async () => {
    // O desconto ficava sob o cabeçalho "Forma de pagamento", ensinando a
    // categoria errada. Depois os dois foram para o rodapé da coluna, abaixo do
    // teclado — lugar aonde o operador só chega DEPOIS de lançar a primeira
    // forma, e aí já é tarde: o desconto muda o valor de cada parte, e ligar a
    // divisão não reparte o que já está na tela.
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({ discountTypes: [{ ref: "percent", label: "Percentual" }] }),
    });
    expect(wrapper.find('section[aria-label="Forma de pagamento"]').text()).not.toContain("Desconto");
    const ajustes = wrapper.find('section[aria-label="Ajustes da conta"]');
    expect(ajustes.text()).toContain("Desconto");
    expect(ajustes.text()).toContain("Dividir conta");
    // A ORDEM é o conteúdo do teste: ajuste antes de instrumento.
    const html = wrapper.html();
    expect(html.indexOf('aria-label="Ajustes da conta"')).toBeLessThan(
      html.indexOf('aria-label="Forma de pagamento"'),
    );
  });

  it("os dois ajustes são DUAS COLUNAS — é o que os separa da pilha de tenders", async () => {
    // As formas de pagamento são uma pilha vertical de linha inteira. Se os
    // ajustes tivessem o mesmo arranjo, virariam mais dois tenders na lista.
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({ discountTypes: [{ ref: "percent", label: "Percentual" }] }),
    });
    const ajustes = wrapper.find('section[aria-label="Ajustes da conta"]');
    expect(ajustes.find(".grid-cols-2").exists()).toBe(true);
  });

  it("o Validar fecha a COLUNA DO PEDIDO — não há barra atravessando a tela", async () => {
    // Ele morava no fim da coluna da esquerda, que ROLA: num monitor de 768px de
    // altura, com a Nota fiscal aberta, saía da tela junto com o aviso que
    // explicava por que estava travado. Depois virou uma barra de largura total,
    // que roubava a largura das três colunas para dois botões e cortava o
    // desenho embaixo do valor. Agora encerra a coluna que responde "o que estou
    // cobrando": lista, totais, nota fiscal, botão.
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({ discountTypes: [{ ref: "percent", label: "Percentual" }] }),
    });
    expect(wrapper.find("footer").exists()).toBe(false);
    expect(wrapper.find(".order-3").text()).toContain("Validar");
    expect(wrapper.find(".order-2").text()).not.toContain("Validar");
    expect(wrapper.find(".order-1").text()).not.toContain("Validar");
  });

  it("o VOLTAR não se repete: quem o carrega é a barra do topo do shell", async () => {
    // Um segundo botão de voltar ao lado do que FECHA a venda é o clique errado
    // do balcão cheio — e a setinha do cabeçalho é a mesma de todas as telas.
    const wrapper = await mountSuspended(PosPaymentWorkspace, { props: props() });
    expect(wrapper.findAll("button").some((b) => b.text().trim().startsWith("Voltar Esc"))).toBe(false);
  });

  it("sem tipo de desconto no contrato, o DIVIDIR CONTA continua de pé", async () => {
    // As duas ações moravam sob um `v-if="discountTypes.length"`: uma loja sem
    // tipo de desconto cadastrado perdia TAMBÉM o dividir conta, que não
    // depende de contrato nenhum — é aritmética da tela.
    const wrapper = await mountSuspended(PosPaymentWorkspace, { props: props({ discountTypes: [] }) });
    const ajustes = wrapper.find('section[aria-label="Ajustes da conta"]');
    expect(ajustes.exists()).toBe(true);
    expect(ajustes.text()).toContain("Dividir conta");
    // Desconto, Dividir conta e Cupom: o cupom é regra da loja, não tipo de desconto.
    expect(ajustes.findAll("button")).toHaveLength(3);
    expect(ajustes.find("[data-pos-coupon-button]").attributes("disabled")).toBeUndefined();
    expect(ajustes.find('[aria-label="Desconto na venda"]').attributes("disabled")).toBeDefined();
  });

  it("o botão diz SOZINHO se o ajuste está ligado, e de quanto", async () => {
    // Botão que não muda de cara quando está ligado obriga o operador a abrir o
    // modal só para conferir — com o cliente na frente. O badge é o estado.
    const desligado = await mountSuspended(PosPaymentWorkspace, {
      props: props({ discountTypes: [{ ref: "percent", label: "Percentual" }] }),
    });
    const semAjuste = desligado.find('section[aria-label="Ajustes da conta"]');
    expect(semAjuste.find("[class*='ring-primary']").exists()).toBe(false);
    expect(semAjuste.text()).toContain("F9");

    const ligado = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        discountTypes: [{ ref: "percent", label: "Percentual" }],
        discountType: "percent",
        discountValue: "10",
      }),
    });
    const comAjuste = ligado.find('section[aria-label="Ajustes da conta"]');
    expect(comAjuste.text()).toContain("10%");
    // O atalho cede o canto ao valor: o estado vale mais que a tecla.
    expect(comAjuste.text()).not.toContain("F9");
  });

  it("ARMADO e EM USO são estados diferentes na divisão: \"3\" vira \"1/3\"", async () => {
    // Desarmar uma divisão armada é gratuito; desarmar uma em uso mexe em
    // linhas de pagamento que já estão na tela. O operador tem que ver a
    // diferença sem abrir nada.
    const armado = await mountSuspended(PosPaymentWorkspace, {
      props: props({ splitCount: 3, splitPaidCount: 0 }),
    });
    const botaoArmado = armado
      .find('section[aria-label="Ajustes da conta"]')
      .findAll("button")
      .find((b) => b.text().includes("Dividir conta"))!;
    expect(botaoArmado.text()).toContain("3");
    expect(botaoArmado.attributes("aria-pressed")).toBe("true");

    const emUso = await mountSuspended(PosPaymentWorkspace, {
      props: props({ splitCount: 3, splitPaidCount: 1 }),
    });
    const botaoEmUso = emUso
      .find('section[aria-label="Ajustes da conta"]')
      .findAll("button")
      .find((b) => b.text().includes("Dividir conta"))!;
    expect(botaoEmUso.text()).toContain("1/3");
  });

  it("com link de pagamento lançado, dividir fica indisponível — e diz por quê", async () => {
    // O link cobra a venda inteira (`link_requires_full_payment` no commit).
    // Esta é a gêmea na tela, não a trava.
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        paymentTenders: [{ method: "link", amountQ: 1000, label: "Link", amountDisplay: "R$ 10,00" }],
      }),
    });
    const botao = wrapper
      .find('section[aria-label="Ajustes da conta"]')
      .findAll("button")
      .find((b) => b.text().includes("Dividir conta"))!;
    expect(botao.attributes("disabled")).toBeDefined();
    expect(botao.attributes("title")).toContain("venda inteira");
  });
});

describe("PosPaymentWorkspace — o resumo diz o preço normal, o cobrado e o porquê", () => {
  const discounted = () => ({
    sku: "TAB",
    name: "Tabatière",
    qty: 2,
    price_q: 510,
    charged_price_q: 510,
    list_price_q: 600,
    notes: "",
    pricing_discount: { type: "promotion", label: "Semana do Pão", amount_q: 90, percent: 15 },
  });

  it("risca a etiqueta, mostra o cobrado e diz o motivo — como no resumo da loja", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, { props: props({ items: [discounted()] }) });
    const summary = wrapper.find('section[aria-label="Resumo do pedido"]');
    expect(summary.find("span.line-through").text()).toBe(formatBRL(1200));
    expect(summary.text()).toContain(formatBRL(1020));
    expect(summary.text()).toContain("Semana do Pão −15%");
  });

  it("o desconto da ETIQUETA é dito na linha, não somado de novo embaixo", async () => {
    // Havia DUAS linhas de desconto no bloco de totais e elas contavam a mesma
    // cortesia: "Desconto nos itens" era etiqueta − COBRADO (e o cobrado já
    // reflete o manual de linha), "Desconto do operador" era `review.discount_q`
    // (que soma pedido + linha). Mesmo número, duas vezes, e só uma fecha a
    // aritmética. O porquê continua onde o cliente pergunta: na linha.
    const wrapper = await mountSuspended(PosPaymentWorkspace, { props: props({ items: [discounted()] }) });
    const summary = wrapper.find('section[aria-label="Resumo do pedido"]');
    expect(summary.text()).toContain("Semana do Pão −15%");
    expect(summary.text()).not.toContain("Desconto nos itens");
  });

  it("sem desconto nenhum, nada de riscos — e nem bloco de totais", async () => {
    // Subtotal ao lado de um total igual a ele não informa nada, e o herói já
    // diz o total em 96px.
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({ items: [{ sku: "PAO", name: "Pão", qty: 1, price_q: 500, charged_price_q: 500, list_price_q: 500, notes: "" }] }),
    });
    const summary = wrapper.find('section[aria-label="Resumo do pedido"]');
    expect(summary.find("span.line-through").exists()).toBe(false);
    expect(summary.find("dl").exists()).toBe(false);
  });

  it("quando o bloco de totais aparece, ele FECHA a própria conta", async () => {
    // Um bloco que abre a aritmética e não a fecha obriga o operador a somar de
    // cabeça com o cliente perguntando "por que deu isso?".
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        items: [discounted()],
        review: review({
          subtotal_q: 1020, subtotal_display: formatBRL(1020),
          discount_q: 102, discount_display: formatBRL(102),
          order_discount_q: 102, order_discount_display: formatBRL(102),
          delivery_fee_q: 800, delivery_fee_display: formatBRL(800),
          total_q: 1718, total_display: formatBRL(1718),
        }),
      }),
    });
    const dl = wrapper.find('section[aria-label="Resumo do pedido"] dl');
    const linhas = dl.findAll("dt").map((dt) => dt.text());
    expect(linhas).toEqual(["Subtotal", "Desconto na venda", "Taxa de entrega", "Total"]);
    expect(dl.text()).toContain(formatBRL(1718));
  });

  it("cada desconto na sua linha, com o escopo no rótulo", async () => {
    // A tela lista os itens pelo preço COBRADO e o Subtotal é a soma dos
    // `unit_price_q` — PRÉ desconto manual de linha. Com cortesia por item,
    // somar as linhas com o olho não dava o Subtotal, dava o Total: a conta
    // fechava, mas só para quem soubesse que o desconto tinha duas origens.
    // Separados, a diferença tem nome.
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        items: [discounted()],
        review: review({
          subtotal_q: 1020, subtotal_display: formatBRL(1020),
          discount_q: 200, discount_display: formatBRL(200),
          line_discount_q: 120, line_discount_display: formatBRL(120),
          order_discount_q: 80, order_discount_display: formatBRL(80),
          total_q: 820, total_display: formatBRL(820),
        }),
      }),
    });
    const dl = wrapper.find('section[aria-label="Resumo do pedido"] dl');
    expect(dl.findAll("dt").map((dt) => dt.text()))
      .toEqual(["Subtotal", "Desconto nos itens", "Desconto na venda", "Total"]);
    expect(dl.text()).toContain(formatBRL(120));
    expect(dl.text()).toContain(formatBRL(80));
  });
});

describe("PosPaymentWorkspace — agendado sem cliente trava o Validar, com caminho", () => {
  // O servidor recusa encomenda anônima (`customer_required_for_scheduled`):
  // o botão trava ANTES, diz o porquê e oferece o toque que resolve.
  const scheduled = (overrides: Record<string, unknown> = {}) => props({
    scheduleToday: "2026-09-01",
    deliveryDate: "2026-09-02",
    paymentTenders: [tender],
    paymentCovered: true,
    paymentRemainingQ: 0,
    ...overrides,
  });

  it("agendado sem nome nem telefone: Validar desabilitado e o motivo AO LADO dele", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, { props: scheduled() });
    expect(cta(wrapper)!.attributes("disabled")).toBeDefined();
    // A frase que trava o botão abre a faixa de avisos, em corpo de leitura.
    expect(avisos(wrapper).text()).toContain("Encomenda precisa de cliente.");
    // O porquê continua na tela — é o que o operador DIZ ao cliente —, mas em
    // segunda linha: a frase que trava o botão precisa ser lida de longe.
    expect(avisos(wrapper).text()).toContain("Identifique quem vai receber a entrega ou retirar o pedido combinado.");
    expect(linhasDeAviso(wrapper)[0]).toContain("Encomenda precisa de cliente.");
  });

  it("o motivo não é só texto: 'Identificar cliente' abre o modal de Cliente", async () => {
    // O UiDialog teleporta para o body e testes anteriores deixam restos lá:
    // zera antes para que o diálogo encontrado seja o que ESTE clique abriu.
    document.body.innerHTML = "";
    const wrapper = await mountSuspended(PosPaymentWorkspace, { props: scheduled() });
    const action = wrapper.findAll("button").find((b) => b.text().includes("Identificar cliente"));
    expect(action).toBeTruthy();

    await action!.trigger("click");
    await wrapper.vm.$nextTick();

    const dialogs = Array.from(document.querySelectorAll('[role="dialog"]'));
    expect(dialogs.some((d) => (d.textContent || "").includes("Cliente"))).toBe(true);
    wrapper.unmount();
    document.body.innerHTML = "";
  });

  it("um identificador basta: com telefone o Validar volta", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: scheduled({ customerPhone: "43999990000" }),
    });
    expect(cta(wrapper)!.attributes("disabled")).toBeUndefined();
    expect(wrapper.text()).not.toContain("Encomenda precisa de cliente");
  });

  it("a pendência fala UMA vez: o aviso do servidor não repete o bloqueio", async () => {
    // Eram dois cartazes para a mesma pendência — um que falava (o aviso da
    // review, sem caminho e com mais palavras) e outro que resolvia (o bloqueio
    // do CTA, com o toque que abre o Cliente). Dois avisos para uma coisa é o
    // que faz o operador parar de ler os dois. Além disso, a review só é refeita
    // quando o CARRINHO muda: o do servidor podia ficar defasado ao lado de um
    // cabeçalho já com o nome do cliente.
    const staleReview = review({
      warnings: [{
        code: "customer_required_for_scheduled",
        field: "customer_phone",
        message: "Pedido agendado precisa de um cliente identificado: é o contato se algo mudar até a data.",
      }],
    });
    const semCliente = await mountSuspended(PosPaymentWorkspace, {
      props: scheduled({ review: staleReview }),
    });
    expect(semCliente.text()).not.toContain("precisa de um cliente identificado");
    // uma frase só, e ela abre a faixa
    expect(linhasDeAviso(semCliente)[0]).toContain("Encomenda precisa de cliente.");

    const comCliente = await mountSuspended(PosPaymentWorkspace, {
      props: scheduled({ review: staleReview, customerName: "Seu Jorge" }),
    });
    expect(comCliente.text()).not.toContain("precisa de um cliente identificado");
    expect(comCliente.text()).not.toContain("Encomenda precisa de cliente.");
  });

  it("retirada combinada hoje exige identificação", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: scheduled({ deliveryDate: "2026-09-01" }),
    });
    expect(cta(wrapper)!.attributes("disabled")).toBeDefined();
    expect(wrapper.text()).toContain("Identificar cliente");
  });
});

describe("PosPaymentWorkspace — um lugar para o que acontece, outro para o que falta", () => {
  // As duas faixas da coluna do valor. Em cima o que ACONTECE ao finalizar,
  // embaixo o que FALTA. Antes esses dois assuntos estavam em quatro lugares:
  // legenda de campo, linha de 12px sob o total, lista solta no meio da coluna e
  // parágrafo espremido acima do Validar, na coluna que rola.
  const covered = (overrides: Record<string, unknown> = {}) => props({
    paymentTenders: [tender],
    paymentCovered: true,
    paymentRemainingQ: 0,
    ...overrides,
  });

  it("a consequência da cozinha é AVISO, e mora no topo da coluna do valor", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, { props: covered() });
    expect(avisos(wrapper).exists()).toBe(true);
    expect(avisos(wrapper).text()).toContain("vai para a cozinha");
    // Esta faixa nunca pede ação: é o que a separa do rodapé. O corte é por
    // AÇÃO, não por severidade.
    expect(avisos(wrapper).findAll("button")).toHaveLength(0);
  });

  it("a bobina e o troco do entregador deixaram de ser legenda de campo", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: covered({
        checkoutContract: { capabilities: { supports_fiscal_document: true, receipt_requests_emission: true }, receipt_channels: [] },
        receiptChannels: ["print"],
        fulfillmentType: "delivery",
        paymentCollection: "on_delivery",
        changeForInput: "50,00",
        paymentTotalQ: 1000,
      }),
    });
    expect(avisos(wrapper).text()).toContain("Pedir papel já pede a nota: ela imprime sozinha assim que for autorizada.");
    expect(avisos(wrapper).text()).toContain("Dinheiro pendente. O troco calculado será separado no despacho.");
    // e não voltaram a aparecer dentro da coluna do instrumento
    expect(wrapper.find(".order-2").text()).not.toContain("Imprime sozinha");
    expect(wrapper.find(".order-2").text()).not.toContain("troco separado");
  });

  // "Pedir papel já pede a nota" só é verdade quando o CONTRATO diz que a regra
  // fiscal lê o canal de impressão (`receipt_requests_emission`). Sem essa
  // palavra, prometer "imprime sozinha" num dinheiro sem CPF é a mentira antiga.
  it("a promessa da bobina obedece ao contrato: sem `receipt_requests_emission`, diz quando a nota sai", async () => {
    const semPalavra = await mountSuspended(PosPaymentWorkspace, {
      props: covered({
        checkoutContract: { capabilities: { supports_fiscal_document: true }, receipt_channels: [] },
        receiptChannels: ["print"],
      }),
    });
    expect(avisos(semPalavra).text()).toContain("A nota impressa sai quando houver NFC-e (CPF, cartão ou Pix).");
    expect(avisos(semPalavra).text()).not.toContain("imprime sozinha");
    semPalavra.unmount();

    const explicitoFalso = await mountSuspended(PosPaymentWorkspace, {
      props: covered({
        checkoutContract: { capabilities: { supports_fiscal_document: true, receipt_requests_emission: false }, receipt_channels: [] },
        receiptChannels: ["print"],
      }),
    });
    expect(avisos(explicitoFalso).text()).toContain("A nota impressa sai quando houver NFC-e (CPF, cartão ou Pix).");
    explicitoFalso.unmount();

    const comPalavra = await mountSuspended(PosPaymentWorkspace, {
      props: covered({
        checkoutContract: { capabilities: { supports_fiscal_document: true, receipt_requests_emission: true }, receipt_channels: [] },
        receiptChannels: ["print"],
      }),
    });
    expect(avisos(comPalavra).text()).toContain("Pedir papel já pede a nota: ela imprime sozinha assim que for autorizada.");
    comPalavra.unmount();
  });

  // A palavra do servidor mora em `capabilities`, ao lado de
  // `supports_fiscal_document`. A tela a lia no TOPO do contrato, onde ela
  // nunca vem: a faixa dizia ao operador que o papel NÃO pedia a nota, com a
  // regra do servidor emitindo. No topo, ela não conta.
  it("a promessa lê `capabilities.receipt_requests_emission`, não o topo do contrato", async () => {
    const noTopo = await mountSuspended(PosPaymentWorkspace, {
      props: covered({
        checkoutContract: { capabilities: { supports_fiscal_document: true }, receipt_channels: [], receipt_requests_emission: true },
        receiptChannels: ["print"],
      }),
    });
    expect(avisos(noTopo).text()).not.toContain("imprime sozinha");
    noTopo.unmount();
  });

  // "Por e-mail?" pede a nota como "Impressa?" e "CPF na nota?": a faixa diz.
  it("pedir por e-mail também promete a nota", async () => {
    const soEmail = await mountSuspended(PosPaymentWorkspace, {
      props: covered({
        checkoutContract: { capabilities: { supports_fiscal_document: true, receipt_requests_emission: true }, receipt_channels: [] },
        receiptChannels: ["email"],
        receiptEmail: "cliente@example.org",
      }),
    });
    expect(avisos(soEmail).text()).toContain("Pedir por e-mail já pede a nota: o e-mail sai assim que ela for autorizada.");
    soEmail.unmount();

    const osDois = await mountSuspended(PosPaymentWorkspace, {
      props: covered({
        checkoutContract: { capabilities: { supports_fiscal_document: true, receipt_requests_emission: true }, receipt_channels: [] },
        receiptChannels: ["print", "email"],
        receiptEmail: "cliente@example.org",
      }),
    });
    expect(avisos(osDois).text()).toContain("Papel e e-mail já pedem a nota");
    osDois.unmount();
  });

  it("o campo legado não interfere mais no pagamento informado pelo teclado", async () => {
    // Isto NÃO é consequência de finalizar: é o que só aquele campo sabe dizer.
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: covered({
        fulfillmentType: "delivery",
        paymentCollection: "on_delivery",
        changeForInput: "5,00",
        paymentTotalQ: 1000,
      }),
    });
    expect(wrapper.find('section[aria-label="Forma de pagamento"]').text()).not.toContain("Menor que o total");
    expect(avisos(wrapper).text()).not.toContain("Menor que o total");
  });

  it("comanda vazia: o aviso diz o que é, e oferece a saída", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, { props: props({ items: [] }) });
    expect(avisos(wrapper).text()).toContain("Comanda vazia.");
    const back = avisos(wrapper).findAll("button").find((b) => b.text().includes("Voltar à comanda"));
    await back!.trigger("click");
    expect(wrapper.emitted("back")).toHaveLength(1);
  });

  it("gerente exigido: o aviso explica, mas NÃO duplica o botão que autoriza", async () => {
    // O caminho É o botão do rodapé, que neste estado se chama "Pedir
    // autorização". Um segundo botão faria o mesmo gesto — o mais delicado da
    // tela — em dois lugares, e nenhum dos dois seria o óbvio.
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: covered({ review: review({ requires_manager_approval: true }) }),
    });
    expect(avisos(wrapper).text()).toContain("Esta venda precisa de um gerente.");
    // a faixa não ganha um segundo botão de autorizar
    expect(avisos(wrapper).findAll("button")).toHaveLength(0);
    // ⚠️ O botão ABRE o teclado do gerente: ele não autoriza nem valida, e não
    // pode prometer nenhum dos dois. Só o último passo — o gerente digitando o
    // PIN — diz o verbo do ato.
    expect(cta(wrapper)!.text()).toContain("Pedir autorização");
    expect(cta(wrapper)!.text()).not.toContain("Autorizar e validar");
  });

  it("sem pendência nenhuma, a faixa só carrega consequência", async () => {
    // Nada de frase inventada para preencher espaço: sobra o que finalizar VAI
    // fazer, e nada mais.
    const wrapper = await mountSuspended(PosPaymentWorkspace, { props: covered() });
    expect(linhasDeAviso(wrapper)).toHaveLength(1);
    expect(linhasDeAviso(wrapper)[0]).toContain("vai para a cozinha");
  });

  it("nada trava: a faixa passa a dizer quanto pedir à pessoa da vez", async () => {
    // É a frase que o operador fala em voz alta, e some sozinha quando a conta
    // fecha. Ainda há quem pague? Ela abre a faixa, no topo da coluna, e o que
    // falta para validar vem embaixo: a instrução nunca some atrás do bloqueio.
    const comSplit = await mountSuspended(PosPaymentWorkspace, {
      props: covered({ splitCount: 3, splitNote: "Peça R$ 21,00 · pessoa 3 de 3" }),
    });
    expect(linhasDeAviso(comSplit)[0]).toContain("Peça R$ 21,00 · pessoa 3 de 3");

    const travado = await mountSuspended(PosPaymentWorkspace, {
      props: props({ paymentTenders: [], paymentCovered: false, splitCount: 3, splitNote: "Peça R$ 21,00 · pessoa 3 de 3" }),
    });
    expect(linhasDeAviso(travado)[0]).toContain("Peça R$ 21,00 · pessoa 3 de 3.");
    expect(linhasDeAviso(travado)[0]).toContain("Escolha a forma de pagamento.");
  });

  it("o bloqueio abre a faixa; a ressalva da review vem depois", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        paymentTenders: [],
        paymentCovered: false,
        review: review({
          warnings: [{ code: "availability", field: "items", message: "Pão pode faltar no balcão." }],
        }),
      }),
    });
    const linhas = linhasDeAviso(wrapper);
    expect(linhas[0]).toContain("Escolha a forma de pagamento.");
    expect(linhas[linhas.length - 1]).toContain("Pão pode faltar no balcão.");
  });
});

describe("PosPaymentWorkspace — toda recusa do commit tem gêmea na tela", () => {
  // O servidor recusa a venda em oito portões; a tela replicava três. Os outros
  // cinco viravam 422 seco com o cliente na frente, depois de o combinado já ter
  // sido feito em voz alta.
  const ready = (overrides: Record<string, unknown> = {}) => props({
    paymentTenders: [tender],
    paymentCovered: true,
    paymentRemainingQ: 0,
    ...overrides,
  });
  it("CPF com taxa de entrega mantém o pagamento disponível", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: ready({ customerName: "Maria", wantsCpfOnInvoice: true, invoiceTaxId: "52998224725", fulfillmentType: "delivery", deliveryFeeQ: 800 }),
    });
    expect(cta(wrapper)!.attributes("disabled")).toBeUndefined();
    expect(wrapper.text()).not.toContain("Tirar o CPF");
  });

  it("comprovante por e-mail sem endereço nenhum trava", async () => {
    // `pos_intent` recusa com `receipt_email_required`. O composable cobre o
    // caso comum (cai no e-mail do cadastro); com os dois vazios, vinha 422.
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: ready({ receiptChannels: ["email"], receiptEmail: "", customerEmail: "" }),
    });
    expect(cta(wrapper)!.attributes("disabled")).toBeDefined();
    expect(avisos(wrapper).text()).toContain("Falta o e-mail do comprovante.");

    // com o e-mail do cadastro, o commit passa — e a tela também
    const comCadastro = await mountSuspended(PosPaymentWorkspace, {
      props: ready({ receiptChannels: ["email"], receiptEmail: "", customerEmail: "jorge@casa.com" }),
    });
    expect(cta(comCadastro)!.attributes("disabled")).toBeUndefined();
  });

  it("horário que virou impossível trava, e oferece trocar", async () => {
    // `_validate_schedule` recusa. O chip do topo já ficava vermelho; o Validar
    // seguia verde, e a recusa subia como 422 sem campo nenhum.
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: ready({
        customerName: "Maria",
        deliveryTimeSlot: "09:00",
        deliverySlots: [{ ref: "09:00", label: "09:00 às 09:30", enabled: false, reason: "A baguete só fica pronta 10:30." }],
      }),
    });
    expect(cta(wrapper)!.attributes("disabled")).toBeDefined();
    expect(avisos(wrapper).text()).toContain("O horário combinado não cabe mais.");
    expect(avisos(wrapper).text()).toContain("A baguete só fica pronta 10:30.");
    expect(avisos(wrapper).findAll("button").some((b) => b.text().includes("Escolher horário"))).toBe(true);
  });

  it("excedente em cartão/Pix TRAVA — não há troco que o desfaça", async () => {
    // Era um aviso amarelo convivendo com "Restante R$ 0,00" e um Validar verde:
    // três estados discordando sobre o mesmo dinheiro. O servidor grava o valor
    // inflado como recebido.
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: ready({
        paymentTenders: [{ method: "card", amount_q: 4200, collection: "terminal" as const }],
        paymentTotalQ: 1000,
      }),
    });
    expect(cta(wrapper)!.attributes("disabled")).toBeDefined();
    expect(avisos(wrapper).text()).toContain(`Cartão ou Pix ${formatBRL(3200)} acima do total.`);
  });

  it("na entrega, cartão e Pix nem são oferecidos", async () => {
    // `invalid_on_delivery_tender_payment`: só dinheiro. A tela oferecia os três,
    // o operador combinava por telefone, e a recusa vinha no Validar.
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({ fulfillmentType: "delivery", paymentCollection: "on_delivery" }),
    });
    const method = (label: string) => wrapper.findAll("button").find((b) => b.text().includes(label))!;
    expect(method("Dinheiro").attributes("disabled")).toBeUndefined();
    expect(method("Cartão").attributes("disabled")).toBeDefined();
    expect(method("Pix").attributes("disabled")).toBeDefined();
  });

  it("o cadastro só-com-CPF identifica a encomenda: o servidor aceita, a tela também", async () => {
    // O servidor aceita qualquer um dos três (`_payload_identifies_customer`).
    // A tela olhava só nome e telefone, e travava com o cliente já fixado.
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: ready({
        scheduleToday: "2026-09-01",
        deliveryDate: "2026-09-02",
        customerLookup: { ref: "cust-1", name: "", phone: "", email: "", tax_id: "52998224725" },
      }),
    });
    expect(cta(wrapper)!.attributes("disabled")).toBeUndefined();
  });

  it("o alerta do gerente diz O QUE ele vai assinar", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: ready({
        review: review({
          requires_manager_approval: true,
          approval_reasons: ["discount_over_threshold"],
          manager_approval_threshold_q: 5000,
        }),
      }),
    });
    expect(avisos(wrapper).text()).toContain(`Desconto acima de ${formatBRL(5000)}.`);
  });

  it("conta na casa acima do limite: o aviso diz em aberto, limite e quanto passa", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: ready({
        review: review({
          requires_manager_approval: true,
          approval_reasons: ["house_account_over_limit"],
          house_account_limit: { balance_q: 18000, limit_q: 20000, charge_q: 5000, over_q: 3000 },
        }),
      }),
    });
    const text = avisos(wrapper).text();
    expect(text).toContain("Esta venda precisa de um gerente.");
    expect(text).toContain(
      `Conta na casa acima do limite. Em aberto ${formatBRL(18000)}, limite ${formatBRL(20000)}: esta venda passa ${formatBRL(3000)}.`,
    );
  });

  it("avisos de pagamento do servidor não sobrevivem: a tela responde por eles ao vivo", async () => {
    // A review só é refeita quando o CARRINHO muda. Um aviso "os pagamentos não
    // cobrem o total" ficava congelado dez centímetros acima de um "Restante
    // R$ 0,00" vivo e de um Validar verde — sem gesto capaz de calá-lo.
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: ready({
        review: review({
          warnings: [
            { code: "payment_tenders_total_mismatch", field: "payment_tenders", message: "Os pagamentos informados não cobrem o total da venda." },
            { code: "change_for_below_total", field: "change_for_q", message: "Troco para R$ 30,00 é menor que o total." },
            { code: "availability", field: "items", message: "Pão pode faltar no balcão." },
          ],
        }),
      }),
    });
    const text = wrapper.text();
    expect(text).not.toContain("não cobrem o total");
    expect(text).not.toContain("é menor que o total");
    expect(avisos(wrapper).text()).toContain("Pão pode faltar no balcão.");
  });
});

describe("PosPaymentWorkspace — o número que muda é o herói", () => {
  it("com troco na mesa, o TROCO assume o tamanho grande e o total recolhe", async () => {
    // O troco nasce agora, é dito agora e sai da gaveta; o total o operador já
    // leu na tela de venda e ele volta nas linhas e no resumo. A hierarquia
    // estava invertida bem onde o erro custa dinheiro.
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        paymentTenders: [{ ...tender, amount_q: 5000 }],
        selectedTenderIndex: 0,
        paymentCovered: true,
        paymentChangeQ: 4000,
      }),
    });
    const hero = wrapper.find('[aria-label="Troco"]');
    expect(hero.exists()).toBe(true);
    expect(hero.text()).toContain(formatBRL(4000));
    // o total não some — vira linha de conferência dentro do próprio herói
    expect(hero.text()).toContain("Total a cobrar");
    // e o mesmo número não aparece duas vezes em dois tamanhos
    expect(wrapper.text()).not.toContain("Restante");
  });

  it("sem troco, o herói continua sendo o total", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({ paymentTenders: [tender], selectedTenderIndex: 0, paymentCovered: true, paymentRemainingQ: 0 }),
    });
    expect(wrapper.find('[aria-label="Total a cobrar"]').exists()).toBe(true);
    expect(wrapper.text()).toContain("Restante");
  });
});

describe("PosPaymentWorkspace — a tela não promete o que não confere", () => {
  const fiscal = (taxId: string) => props({
    checkoutContract: { capabilities: { supports_fiscal_document: true }, receipt_channels: [] },
    wantsCpfOnInvoice: true,
    invoiceTaxId: taxId,
  });

  it("documento com dígito verificador errado não vira 'Sai na nota'", async () => {
    // Onze dígitos quaisquer viravam um check verde. O operador lia de volta com
    // confiança e a rejeição da NFC-e chegava com o cliente já na rua.
    const wrapper = await mountSuspended(PosPaymentWorkspace, { props: fiscal("11111111111") });
    expect(wrapper.text()).toContain("Documento inválido. Confira com o cliente.");
    expect(wrapper.text()).not.toContain("Sai na nota");
  });

  it("CPF válido é ecoado por inteiro, pontuado", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, { props: fiscal("52998224725") });
    expect(wrapper.text()).toContain("Sai na nota: CPF 529.982.247-25");
  });

  it("a cédula fala português: R$ e centavos, não '25.5'", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        checkoutContract: { capabilities: {}, receipt_channels: [], cash_tender_delta_presets_q: [2550] },
        paymentTenders: [tender],
        selectedTenderIndex: 0,
        selectedTenderMethod: "cash",
      }),
    });
    const rail = wrapper.find('[aria-label="Cédulas recebidas"]');
    expect(rail.text()).toContain(formatBRL(2550));
    expect(rail.text()).not.toContain("25.5");
  });

  it("o desconto em reais é formatado e não passa do subtotal", async () => {
    // "R$ 5.5" (ponto, sem centavos) e "R$ 50" numa venda de R$ 20 — o servidor
    // aplica min(subtotal, pedido) e a coluna que mostra o aplicado só existe a
    // partir de `lg`. Abaixo de 1280px o operador só via o número errado.
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        discountTypes: [{ ref: "fixed", label: "Valor" }],
        discountType: "fixed",
        discountValue: "50",
        review: review({ subtotal_q: 2000 }),
      }),
    });
    const ajustes = wrapper.find('section[aria-label="Ajustes da conta"]');
    expect(ajustes.text()).toContain(formatBRL(2000));
    expect(ajustes.text()).not.toContain("R$ 50 ");
  });

  it("remover um pagamento não é filho do botão que o seleciona", async () => {
    // `<button>` dentro de `<button>` é markup inválido: o nome acessível da
    // linha vinha contaminado, e o gesto que APAGA dividia alvo com o que só
    // seleciona.
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({ paymentTenders: [tender], selectedTenderIndex: 0 }),
    });
    const remover = wrapper.findAll("button").find((b) => (b.attributes("aria-label") || "").startsWith("Remover"))!;
    expect(remover.element.closest("button")).toBe(remover.element);
    await remover.trigger("click");
    expect(wrapper.emitted("removeTender")?.[0]).toEqual([0]);
    expect(wrapper.emitted("selectTender")).toBeUndefined();
  });
});

describe("PosPaymentWorkspace — a revisão que falha tem saída", () => {
  // ⚠️ O PDV travava para SEMPRE. `scheduleAutoReview` zera a review e agenda o
  // refetch; se ele lançasse (um piscar de Wi-Fi), o catch emitia um toast que
  // some em segundos e a review ficava `null` sem ninguém reagendar. O operador
  // ficava com um botão desabilitado, girando, escrito "Atualizando…" — e o
  // motivo do bloqueio devolvia string vazia justo nesse ramo. Com o cliente na
  // frente, a única saída era F4 (não documentado) ou Esc, que derruba o checkout.
  const falhou = (overrides: Record<string, unknown> = {}) => props({
    review: null,
    reviewFailed: true,
    paymentTenders: [tender],
    paymentCovered: true,
    paymentRemainingQ: 0,
    ...overrides,
  });

  it("o botão deixa de fingir que carrega e vira o retry", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, { props: falhou() });
    const botao = cta(wrapper)!;
    expect(botao.text()).toContain("Tentar de novo");
    expect(botao.attributes("disabled")).toBeUndefined();
    await botao.trigger("click");
    expect(wrapper.emitted("submit")).toHaveLength(1);
  });

  it("e a tela diz o que aconteceu, em vez de girar calada", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, { props: falhou() });
    expect(avisos(wrapper).text()).toContain("O total não foi calculado.");
    expect(avisos(wrapper).text()).toContain("Confira a conexão e tente de novo.");
  });

  it("com o motivo em mãos, o aviso diz o motivo", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: falhou({ reviewFailureReason: "O servidor demorou para responder." }),
    });
    expect(avisos(wrapper).text()).toContain("O total não foi calculado.");
    expect(avisos(wrapper).text()).toContain("O servidor demorou para responder.");
  });

  it("review em trânsito (sem falha) continua sendo 'Calculando o total…' e travado", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: falhou({ reviewFailed: false }),
    });
    const botao = cta(wrapper)!;
    expect(botao.text()).toContain("Calculando o total");
    expect(botao.attributes("disabled")).toBeDefined();
  });
});

describe("PosPaymentWorkspace — o link cobra a venda inteira", () => {
  // ⚠️ Em venda MISTA o servidor liquidaria o link com `asserted_at_terminal`,
  // como se o dinheiro tivesse entrado — e sem gerar URL nenhuma. Venda paga,
  // cliente sem link, dinheiro que nunca chega. O servidor recusa
  // (`link_requires_full_payment`); a tela impede antes de chegar lá.
  const comLink = { method: "link", amount_q: 1000, collection: "terminal" as const };
  const metodos = [
    { ref: "cash", label: "Dinheiro" },
    { ref: "link", label: "Link de pagamento" },
  ];
  const botao = (w: Awaited<ReturnType<typeof mountSuspended>>, texto: string) =>
    w.findAll("button").find((b) => b.text().includes(texto))!;

  it("com link lançado, as outras formas ficam indisponíveis", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({ paymentMethods: metodos, paymentTenders: [comLink], paymentCovered: true, paymentRemainingQ: 0 }),
    });
    expect(botao(wrapper, "Dinheiro").attributes("disabled")).toBeDefined();
    expect(botao(wrapper, "Dinheiro").attributes("title")).toContain("venda inteira");
  });

  it("com outra forma lançada, o link fica indisponível", async () => {
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({ paymentMethods: metodos, paymentTenders: [tender] }),
    });
    expect(botao(wrapper, "Link de pagamento").attributes("disabled")).toBeDefined();
  });

  it("nada é apagado: se as duas convivem, o Validar trava com o motivo", async () => {
    // Desabilitar não pode ser a única defesa — a comanda restaurada pode
    // chegar com as duas. Aí a recusa é dita, não escondida.
    const wrapper = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        paymentMethods: metodos,
        paymentTenders: [tender, comLink],
        paymentCovered: true, paymentRemainingQ: 0,
        customerPhone: "43999990000",
      }),
    });
    expect(cta(wrapper)!.attributes("disabled")).toBeDefined();
    expect(avisos(wrapper).text()).toContain("O link cobra a venda inteira.");
  });

  it("o gatilho de dividir carrega o estado: armado diz \"3\", em uso diz \"1/3\"", async () => {
    // ⚠️ O controle deixou de ser uma linha com cinco números presa na coluna e
    // virou MODAL: ele ocupava altura fixa em TODA venda para uma pergunta que
    // quase nunca se faz. O estado não podia sumir junto — ele agora mora no
    // BADGE do gatilho. E são dois estados, não um: ARMADO ("3") e EM USO
    // ("1/3"). O segundo é o que impede o operador de desligar a divisão sem
    // perceber que já lançou uma parte.
    const desligado = await mountSuspended(PosPaymentWorkspace, {
      props: props({ discountTypes: [{ ref: "percent", label: "%" }] }),
    });
    const gatilho = (w: typeof desligado) =>
      w.findAll("button").find((b) => b.text().includes("Dividir conta"))!;
    expect(gatilho(desligado).attributes("aria-pressed")).toBe("false");
    // Desligado o canto carrega o ATALHO, nunca uma contagem: "Dividir conta"
    // com um número ao lado seria a tela dizendo que já há divisão armada.
    expect(gatilho(desligado).text()).toBe("Dividir contaF10");

    const armado = await mountSuspended(PosPaymentWorkspace, {
      props: props({ discountTypes: [{ ref: "percent", label: "%" }], splitCount: 3 }),
    });
    expect(gatilho(armado).attributes("aria-pressed")).toBe("true");
    // Ligado, o gatilho é o `outline` primário do conjunto mínimo (anel primário).
    expect(gatilho(armado).classes().join(" ")).toMatch(/\bring-primary/);
    expect(gatilho(armado).text()).toContain("3");
  });

  it("com link lançado, dividir a conta fica indisponível", async () => {
    // O link cobra a venda inteira: dividir seria oferecer o que o Validar
    // recusa depois. A regra não mudou com o modal — mudou onde ela aparece:
    // o próprio gatilho fica desabilitado, e o title diz por quê.
    const w = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        discountTypes: [{ ref: "percent", label: "%" }],
        paymentMethods: metodos,
        paymentTenders: [comLink],
      }),
    });
    const gatilho = w.findAll("button").find((b) => b.text().includes("Dividir conta"))!;
    expect(gatilho.attributes("disabled")).not.toBeUndefined();
    expect(gatilho.attributes("title")).toContain("cobra a venda inteira");
  });

  it("a sobra na cozinha é dita ao lado do Validar, sem travar a venda", async () => {
    // ⚠️ A linha foi com 3 e a conta cobra 1: o operador está prestes a cobrar
    // por 1 o que o fogão fez 3 vezes. Não trava — reduzir a linha é gesto
    // legítimo (o cliente desistiu) —, mas ninguém fecha sem ter lido.
    const w = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        items: [item({ sku: "PAO", name: "Pão", qty: 1, fired: true, fired_qty: 3 })],
        paymentTenders: [{ method: "cash", amount_q: 1000, collection: "terminal" }],
        paymentCovered: true,
        paymentRemainingQ: 0,
      }),
    });
    expect(avisos(w).text()).toContain("A cozinha preparou 2 itens a mais do que esta conta cobra.");
    expect(cta(w)!.attributes("disabled")).toBeUndefined();
  });

  it("o link exige contato — é uma URL que alguém precisa RECEBER", async () => {
    const semContato = await mountSuspended(PosPaymentWorkspace, {
      props: props({ paymentMethods: metodos, paymentTenders: [comLink], paymentCovered: true, paymentRemainingQ: 0 }),
    });
    expect(cta(semContato)!.attributes("disabled")).toBeDefined();
    expect(avisos(semContato).text()).toContain("O link precisa de um contato.");
    expect(avisos(semContato).findAll("button").some((b) => b.text().includes("Identificar cliente"))).toBe(true);

    // ⚠️ Nome NÃO basta: o que se quer aqui é PARA ONDE mandar, não de quem é.
    const soNome = await mountSuspended(PosPaymentWorkspace, {
      props: props({ paymentMethods: metodos, paymentTenders: [comLink], paymentCovered: true, paymentRemainingQ: 0, customerName: "Seu Jorge" }),
    });
    expect(avisos(soNome).text()).toContain("O link precisa de um contato.");

    const comTelefone = await mountSuspended(PosPaymentWorkspace, {
      props: props({ paymentMethods: metodos, paymentTenders: [comLink], paymentCovered: true, paymentRemainingQ: 0, customerPhone: "43999990000" }),
    });
    expect(cta(comTelefone)!.attributes("disabled")).toBeUndefined();

    const comEmail = await mountSuspended(PosPaymentWorkspace, {
      props: props({ paymentMethods: metodos, paymentTenders: [comLink], paymentCovered: true, paymentRemainingQ: 0, customerEmail: "jorge@casa.com" }),
    });
    expect(cta(comEmail)!.attributes("disabled")).toBeUndefined();
  });
});

describe("PosPaymentWorkspace — as teclas do checkout têm dono único", () => {
  const comLink = { method: "link", amount_q: 1000, collection: "terminal" as const };
  const comFiscal = { capabilities: { supports_fiscal_document: true }, receipt_channels: [] };
  // O diálogo é teleportado para o `body`, então quem responde "está aberto?" é
  // o documento. O `afterEach` limpa o resto de um teste para o seguinte não ler
  // o modal do anterior como se fosse o seu.
  const modalDeDividir = () => document.body.textContent?.includes("Em quantas pessoas") ?? false;
  afterEach(() => { unmountMounted(); document.body.innerHTML = ""; });
  // As teclas do checkout entram pelo `defineExpose` — o mesmo objeto que o
  // shell (`pages/index.vue`) segura no `paymentWorkspaceRef`. O `mountSuspended`
  // não o promove ao `vm`; ele fica na instância, em `$.exposed`.
  const exposto = (w: Awaited<ReturnType<typeof mountSuspended>>) =>
    (w.vm as unknown as { $: { exposed: Record<string, unknown> } }).$.exposed as unknown as {
      openSplit: () => void;
      toggleCpfOnInvoice: () => boolean;
    };

  it("F10 abre o modal de dividir a conta", async () => {
    const w = await mountSuspended(PosPaymentWorkspace, { props: props() });
    expect(modalDeDividir()).toBe(false);
    exposto(w).openSplit();
    await w.vm.$nextTick();
    expect(modalDeDividir()).toBe(true);
  });

  it("com link lançado, a TECLA recusa como o botão recusa", async () => {
    // A tecla e o botão dizem a mesma coisa ou a tela mente: abrir pelo teclado
    // o modal que o dedo não abre é oferecer uma divisão que o Validar recusa
    // depois. Uma verdade só (`splitAvailable`), lida nos dois lugares.
    const w = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        paymentMethods: [{ ref: "cash", label: "Dinheiro" }, { ref: "link", label: "Link de pagamento" }],
        paymentTenders: [comLink],
      }),
    });
    exposto(w).openSplit();
    await w.vm.$nextTick();
    expect(modalDeDividir()).toBe(false);
  });

  it("com a divisão JÁ armada, o link não fecha a porta — é por ali que se desfaz", async () => {
    const w = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        paymentMethods: [{ ref: "cash", label: "Dinheiro" }, { ref: "link", label: "Link de pagamento" }],
        paymentTenders: [comLink],
        splitCount: 3,
      }),
    });
    exposto(w).openSplit();
    await w.vm.$nextTick();
    expect(modalDeDividir()).toBe(true);
  });

  it("F liga o CPF na nota e leva o foco ao campo", async () => {
    const w = await mountSuspended(PosPaymentWorkspace, {
      props: props({ checkoutContract: comFiscal }),
    });
    const teveDono = exposto(w).toggleCpfOnInvoice();
    expect(teveDono).toBe(true);
    expect(w.emitted("update:wantsCpfOnInvoice")?.[0]).toEqual([true]);

    // Ligado, a tecla desliga — e sem foco nenhum a perseguir.
    const ligado = await mountSuspended(PosPaymentWorkspace, {
      props: props({ checkoutContract: comFiscal, wantsCpfOnInvoice: true, invoiceTaxId: "52998224725" }),
    });
    exposto(ligado).toggleCpfOnInvoice();
    expect(ligado.emitted("update:wantsCpfOnInvoice")?.[0]).toEqual([false]);
  });

  it("sem NFC-e no contrato, o F não tem dono e a tecla segue o caminho dela", async () => {
    const w = await mountSuspended(PosPaymentWorkspace, { props: props() });
    const teveDono = exposto(w).toggleCpfOnInvoice();
    expect(teveDono).toBe(false);
    expect(w.emitted("update:wantsCpfOnInvoice")).toBeUndefined();
  });

  it("o botão de dividir carrega o atalho no mesmo canto do badge", async () => {
    const desligado = await mountSuspended(PosPaymentWorkspace, {
      props: props({ discountTypes: [{ ref: "percent", label: "%" }] }),
    });
    const gatilho = (w: typeof desligado) =>
      w.findAll("button").find((b) => b.text().includes("Dividir conta"))!;
    expect(gatilho(desligado).text()).toContain("F10");

    // Armado, o badge toma o lugar do atalho: ele é o estado.
    const armado = await mountSuspended(PosPaymentWorkspace, {
      props: props({ discountTypes: [{ ref: "percent", label: "%" }], splitCount: 3 }),
    });
    expect(gatilho(armado).text()).not.toContain("F10");
  });

  it("o card do CPF anuncia a tecla F", async () => {
    const w = await mountSuspended(PosPaymentWorkspace, { props: props({ checkoutContract: comFiscal }) });
    const fiscalSection = w.find('section[aria-label="Nota fiscal"]');
    expect(fiscalSection.findAll("kbd").map((k) => k.text())).toEqual(["F", "I", "M"]);
  });
});

// O QUE A VENDA VAI FAZER COM O CADASTRO, dito no RESUMO — e não só junto do
// campo. Quem fecha pelo teclado nunca vê o popover, e ninguém pode descobrir
// depois que um cadastro mudou.
describe("PosPaymentWorkspace — a linha do fechamento sobre o cadastro", () => {
  const comFiscal = { capabilities: { supports_fiscal_document: true }, receipt_channels: [] };
  const registryLines = (w: Awaited<ReturnType<typeof mountSuspended>>) =>
    w.findAll('[aria-label="Cadastro do cliente"] li').map((li) => li.text());
  afterEach(() => { unmountMounted(); document.body.innerHTML = ""; });

  it("e-mail de comprovante não anuncia cadastro sem uma escolha explícita", async () => {
    const w = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        checkoutContract: comFiscal,
        receiptChannels: ["email"],
        receiptEmail: "novo@example.org",
      }),
    });
    expect(registryLines(w)).toEqual([]);
  });

  it("desmarcar cala a linha", async () => {
    const w = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        checkoutContract: comFiscal,
        receiptChannels: ["email"],
        receiptEmail: "novo@example.org",
        saveReceiptContact: false,
      }),
    });

    expect(registryLines(w)).toEqual([]);
  });

  it("e-mail DIFERENTE do cadastro não promete nada — o cadastro fica intacto", async () => {
    const w = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        checkoutContract: comFiscal,
        customerLookup: { ref: "cust-1", name: "Ana Prado", phone: "", email: "ana@example.org", tax_id: "" },
        receiptChannels: ["email"],
        receiptEmail: "contador@example.org",
      }),
    });

    expect(registryLines(w)).toEqual([]);
  });

  it("mandando atualizar, a linha diz o que vai acontecer com o cadastro de quem", async () => {
    const w = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        checkoutContract: comFiscal,
        customerLookup: { ref: "cust-1", name: "Ana Prado", phone: "", email: "ana@example.org", tax_id: "" },
        receiptChannels: ["email"],
        receiptEmail: "contador@example.org",
        saveReceiptContact: true,
      }),
    });

    expect(registryLines(w)).toEqual([
      "E-mail de Ana: ana@example.org → contador@example.org.",
    ]);
  });

  it("digitar e-mail não abre uma oferta automática sobre o checkout", async () => {
    await mountSuspended(PosPaymentWorkspace, {
      props: props({
        checkoutContract: comFiscal,
        receiptChannels: ["email"],
        receiptEmail: "novo@example.org",
      }),
    });

    const panel = document.querySelector('[role="dialog"][aria-label]');
    expect(panel).toBeNull();
  });

  it("o CPF da nota tem a linha dele, com o mesmo interruptor à vista", async () => {
    const w = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        checkoutContract: comFiscal,
        customerLookup: { ref: "cust-1", name: "Ana Prado", phone: "", email: "", tax_id: "" },
        wantsCpfOnInvoice: true,
        invoiceTaxId: "52998224725",
        saveReceiptTaxId: true,
      }),
    });

    expect(registryLines(w)).toEqual(["CPF de Ana: 52998224725."]);
    const fiscal = w.find('section[aria-label="Nota fiscal"]');
    expect(fiscal.text()).not.toContain("Salvar no cadastro de Ana");
  });
});

it("na entrega oferece crédito e débito sem exigir cobrança antecipada na maquininha", async () => {
  const wrapper = await mountSuspended(PosPaymentWorkspace, {
    props: props({
      fulfillmentType: "delivery", paymentCollection: "on_delivery",
      paymentMethods: [{ ref: "credit", label: "Crédito" }, { ref: "debit", label: "Débito" }],
      paymentTenders: [{ method: "credit", amount_q: 1000, collection: "on_delivery" }],
      paymentCovered: true, paymentRemainingQ: 0,
      customerPhone: "+5543999990001", deliveryAddress: "Rua de teste, 1",
    }),
  });
  for (const label of ["Crédito", "Débito"]) {
    const button = wrapper.find('section[aria-label="Forma de pagamento"]').findAll("button").find((b) => b.text().includes(label))!;
    expect(button.attributes("disabled")).toBeUndefined();
  }
  const validate = wrapper.findAll("button").find((b) => b.text().includes("Validar"))!;
  expect(validate.attributes("disabled")).toBeUndefined();
  await validate.trigger("click");
  expect(wrapper.emitted("submit")).toHaveLength(1);
  expect(wrapper.text()).not.toContain("OK, cobrei na maquininha");
});

describe("recebimento explícito", () => {
  it("exibe ação para escolher mesmo com cliente e data preenchidos", async () => {
    const w = await mountSuspended(PosPaymentWorkspace, { props: props({
      fulfillmentConfirmed: false, customerName: "Maria", deliveryDate: "2026-09-01",
      scheduleToday: "2026-09-01", paymentTenders: [tender],
    }) });
    expect(w.text()).toContain("Como o cliente vai receber?");
    expect(w.text()).toContain("Escolher entrega ou retirada");
    await w.setProps({ fulfillmentConfirmed: true });
    expect(w.text()).not.toContain("Como o cliente vai receber?");
  });
});

it("explica antecipação e cobrança pendente no modo encomendas", async () => {
  const w = await mountSuspended(PosPaymentWorkspace, { props: props({
    salesMode: "order", fulfillmentType: "delivery", paymentCollection: "on_delivery",
    paymentCollections: [
      { ref: "terminal", label: "Receber no caixa", fulfillment_types: ["pickup", "delivery"], payment_method_refs: ["cash"] },
      { ref: "on_delivery", label: "Receber ao entregar o pedido", fulfillment_types: ["pickup", "delivery"], payment_method_refs: ["cash", "credit"] },
    ],
    paymentTenders: [{ method: "credit", amount_q: 1000, collection: "on_delivery" }],
  }) });
  expect(w.text()).toContain("Pagamento da encomenda");
  expect(w.text()).toContain("No balcão");
  expect(w.text()).toContain("Na entrega");
  expect(w.text()).toContain("o entregador recebe e o Gestor registra");
  expect(w.text()).toContain("Levar maquininha");
  await w.setProps({ fulfillmentType: "pickup", paymentCollection: "terminal", paymentTenders: [{ method: "pix", amount_q: 1000, collection: "terminal" }] });
  expect(w.text()).toContain("até o provedor confirmar");
  expect(w.text()).not.toContain("Na entrega");

  await w.setProps({
    fulfillmentType: "pickup",
    paymentCollection: "on_delivery",
    paymentTenders: [{ method: "cash", amount_q: 1000, collection: "on_delivery" }],
  });
  expect(w.text()).toContain("Na retirada");
  expect(w.text()).toContain("Quando o cliente vier buscar, receba em Encomendas");
  expect(w.text()).not.toContain("Na entrega");
});

describe("PosPaymentWorkspace — o link é só da encomenda", () => {
  // Venda de balcão com link fechava aberta e o recibo dizia "A nota fiscal sai
  // na retirada" de um pão já entregue (PDV-260930-R62). O servidor recusa
  // (`link_requires_order_mode`); a tela nem oferece.
  const metodos = [
    { ref: "cash", label: "Dinheiro", sales_modes: ["counter", "order"] },
    { ref: "link", label: "Link de pagamento", sales_modes: ["order"] },
  ];
  const botaoDoLink = (w: Awaited<ReturnType<typeof mountSuspended>>) => w.find('[data-payment-method="link"]');

  it("no Balcão o botão do link não existe", async () => {
    const w = await mountSuspended(PosPaymentWorkspace, { props: props({ salesMode: "counter", paymentMethods: metodos }) });
    expect(botaoDoLink(w).exists()).toBe(false);
    expect(w.find('[data-payment-method="cash"]').exists()).toBe(true);
  });

  it("uma linha de link que sobrou no Balcão trava o Validar com a frase do servidor", async () => {
    const w = await mountSuspended(PosPaymentWorkspace, { props: props({
      salesMode: "counter", paymentMethods: metodos, customerPhone: "43999990000",
      paymentTenders: [{ method: "link", amount_q: 1000, collection: "terminal" }],
      paymentCovered: true, paymentRemainingQ: 0,
    }) });
    expect(w.text()).toContain("O link de pagamento é só para encomenda.");
  });

  it("em Encomendas o botão do link aparece", async () => {
    const w = await mountSuspended(PosPaymentWorkspace, { props: props({ salesMode: "order", paymentMethods: metodos }) });
    expect(botaoDoLink(w).exists()).toBe(true);
  });
});

it("balcão não abre entrega ou agenda pelos atalhos expostos", async () => {
  const w = await mountSuspended(PosPaymentWorkspace, { props: props({ salesMode: "counter" }) });
  const vm = (w.vm as unknown as { $: { exposed: { openFulfillment(): void; openSchedule(): void } } }).$.exposed;
  vm.openFulfillment();
  vm.openSchedule();
  await nextTick();
  expect(document.querySelector('[role="dialog"]')).toBeNull();
  expect(w.text()).not.toContain("Como o cliente vai receber?");
});

// P1-7: o Pix da venda mista não liquida pela palavra solta. Antes de validar, o
// mesmo degrau da maquininha pede a conferência, e o botão diz o que afirma.
describe("Pix na venda mista: Recebi o Pix", () => {
  afterEach(() => { unmountMounted(); document.body.innerHTML = ""; });
  const mixed = [
    { method: "cash", amount_q: 200, collection: "terminal" as const },
    { method: "pix", amount_q: 800, collection: "terminal" as const },
  ];

  it("Validar abre a conferência do Pix; confirmar marca e só então submete", async () => {
    const w = await mountSuspended(PosPaymentWorkspace, {
      props: props({ paymentTenders: mixed, paymentCovered: true, paymentRemainingQ: 0 }),
    });
    await cta(w)!.trigger("click");
    await w.vm.$nextTick();
    expect(w.emitted("submit")).toBeUndefined();
    expect(document.body.textContent).toContain("Confira o Pix");
    const confirm = document.querySelector<HTMLButtonElement>("[data-pos-machine-charged]")!;
    expect(confirm.textContent).toContain("Recebi o Pix");
    confirm.click();
    await w.vm.$nextTick();
    expect(w.emitted("confirmPix")).toHaveLength(1);
    expect(w.emitted("submit")).toHaveLength(1);
  });

  it("o selo da forma diz Pix, com maiúscula só na primeira letra (nada de caixa alta por CSS)", async () => {
    const w = await mountSuspended(PosPaymentWorkspace, {
      props: props({ paymentTenders: mixed, paymentCovered: true, paymentRemainingQ: 0 }),
    });
    await cta(w)!.trigger("click");
    await w.vm.$nextTick();
    const badges = [...document.querySelectorAll<HTMLElement>("[data-pos-confirm-method]")];
    expect(badges.map((badge) => badge.textContent!.trim())).toEqual(["Pix"]);
    for (const badge of badges) {
      expect(badge.className).not.toMatch(/\buppercase\b/);
      expect(badge.className).not.toMatch(/\btracking-(wide|wider|widest)\b/);
    }
  });

  it("o mesmo selo na maquininha: Crédito e Pix, como se escrevem", async () => {
    const w = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        paymentMethods: [{ ref: "credit", label: "Crédito" }, { ref: "pix", label: "Pix" }],
        paymentTenders: [
          { method: "credit", amount_q: 200, collection: "terminal" as const },
          { method: "pix", amount_q: 800, collection: "terminal" as const },
        ],
        paymentCovered: true, paymentRemainingQ: 0,
      }),
    });
    await cta(w)!.trigger("click");
    await w.vm.$nextTick();
    const badges = [...document.querySelectorAll<HTMLElement>("[data-pos-confirm-method]")];
    expect(badges.map((badge) => badge.textContent!.trim())).toEqual(["Crédito", "Pix"]);
    expect(badges.every((badge) => !/\buppercase\b/.test(badge.className))).toBe(true);
  });

  it("Pix sozinho segue sem o gesto: quem confirma é o provedor", async () => {
    const w = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        paymentTenders: [{ method: "pix", amount_q: 1000, collection: "terminal" as const }],
        paymentCovered: true, paymentRemainingQ: 0,
      }),
    });
    await cta(w)!.trigger("click");
    expect(w.emitted("submit")).toHaveLength(1);
    expect(w.emitted("confirmPix")).toBeUndefined();
  });

  it("encomenda já na cozinha não valida com Pix pendente (gêmea de preorder_fired_unpaid)", async () => {
    const w = await mountSuspended(PosPaymentWorkspace, {
      props: props({
        salesMode: "order",
        items: [item({ sku: "QUICHE", name: "Quiche", fired: true, fired_qty: 1 })],
        paymentTenders: [{ method: "pix", amount_q: 1000, collection: "terminal" as const }],
        paymentCovered: true, paymentRemainingQ: 0,
      }),
    });
    expect(cta(w)!.attributes("disabled")).toBeDefined();
    expect(w.text()).toContain("Esta encomenda já está na cozinha.");
  });
});
