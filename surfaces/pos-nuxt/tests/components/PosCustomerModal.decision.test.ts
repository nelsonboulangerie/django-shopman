// A GÊMEA NA TELA da recusa do servidor. O 422 `customer_conflict` não pode
// virar toast seco: o operador digitou um telefone, o sistema disse não, e ele
// precisa das duas saídas de um toque — trocar de cliente assumindo a troca, ou
// ficar com quem está e descartar o que digitou.
//
// Prova-se aqui o que a regra pura (customerDecision) não alcança: a recusa
// aparece, ela TRAZ O MODAL DE VOLTA quando "Concluir" já o havia fechado, e
// "Concluir" não passa por cima da pergunta.
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, describe, expect, it } from "vitest";

import PosCustomerModal from "~/components/PosCustomerModal.vue";
import type { CustomerDecision, ServerConflictCandidate } from "~/presentation/customerDecision";

const CONFLICT: CustomerDecision = {
  kind: "contact_conflict",
  field: "phone",
  typed: "(43) 99999-0022",
  current: { ref: "CUST-A", name: "Ana Prado", value: "+5543999990011" },
  other: { ref: "CUST-B", name: "Bruno Souza", value: "+5543999990022" },
};

function candidate(overrides: Partial<ServerConflictCandidate> = {}): ServerConflictCandidate {
  return {
    ref: "CUST-A",
    name: "Ana Prado",
    phone: "+5543999990011",
    email: "",
    tax_id: "",
    matched_by: ["ref"],
    is_current: true,
    owner_inactive: false,
    ...overrides,
  };
}

const INACTIVE_OWNER: CustomerDecision = {
  kind: "inactive_owner",
  field: "phone",
  typed: "(43) 99999-0022",
  current: { ref: "CUST-A", name: "Ana Prado", value: "+5543999990011" },
  other: { ref: "CUST-OLD", name: "Cadastro Antigo", value: "+5543999990022" },
};

const CANDIDATE_LIST: CustomerDecision = {
  kind: "candidate_list",
  field: "",
  typed: "",
  current: { ref: "CUST-A", name: "Ana Prado", value: "" },
  other: null,
  candidates: [
    candidate(),
    candidate({ ref: "CUST-B", name: "Bruno Souza", phone: "+5543999990022", matched_by: ["phone"], is_current: false }),
    candidate({ ref: "CUST-C", name: "Célia Dias", tax_id: "52998224725", matched_by: ["document"], is_current: false }),
  ],
};

const CHANGE: CustomerDecision = {
  kind: "contact_change",
  field: "phone",
  typed: "(43) 98888-7777",
  current: { ref: "CUST-A", name: "Ana Prado", value: "+5543999990011" },
  other: null,
};

type Wrapper = Awaited<ReturnType<typeof mountSuspended>>;

// O UiDialog TELEPORTA o conteúdo para o body, fora da árvore do wrapper: as
// buscas são no documento, e a limpeza evita que o diálogo de um teste
// sobreviva e o próximo clique caia no botão do anterior.
let mounted: Wrapper | null = null;

async function mount(props: Record<string, unknown> = {}): Promise<Wrapper> {
  mounted = await mountSuspended(PosCustomerModal, {
    props: {
      open: true,
      customerName: "Ana Prado",
      customerPhone: "(43) 99999-0022",
      customerTaxId: "",
      customerEmail: "",
      customerLookup: null,
      searchResults: [],
      searchBusy: false,
      lookupBusy: false,
      ...props,
    },
    global: { stubs: { Icon: true } },
  });
  return mounted;
}

afterEach(() => {
  mounted?.unmount();
  mounted = null;
  document.body.innerHTML = "";
});

function buttonByText(text: string): HTMLButtonElement | undefined {
  return Array.from(document.querySelectorAll("button"))
    .find((b) => (b.textContent || "").includes(text));
}

function screenText(): string {
  return document.body.textContent || "";
}

describe("PosCustomerModal — a recusa tem motivo E caminho", () => {
  it("o conflito diz de quem é o telefone, quem está na comanda, e as duas saídas", async () => {
    await mount({ customerDecision: CONFLICT });
    const text = screenText();

    expect(text).toContain("Este WhatsApp já é de outro cadastro");
    expect(text).toContain("Bruno Souza");
    expect(text).toContain("Ana Prado");
    expect(buttonByText("Atender Bruno")).toBeTruthy();
    expect(buttonByText("Manter Ana")).toBeTruthy();
  });

  it("trocar de cliente é EXPLÍCITO: sai do botão, nunca do formulário", async () => {
    const wrapper = await mount({ customerDecision: CONFLICT });
    buttonByText("Atender Bruno")!.click();
    await wrapper.vm.$nextTick();
    expect(wrapper.emitted("decisionConfirm")).toHaveLength(1);
    expect(wrapper.emitted("decisionCancel")).toBeUndefined();
  });

  it("manter o cliente atual descarta o valor digitado", async () => {
    const wrapper = await mount({ customerDecision: CONFLICT });
    buttonByText("Manter Ana")!.click();
    await wrapper.vm.$nextTick();
    expect(wrapper.emitted("decisionCancel")).toHaveLength(1);
  });

  it("a correção de contato diz DE onde PARA onde antes de acontecer", async () => {
    await mount({ customerDecision: CHANGE });
    expect(screenText()).toContain("Trocar o WhatsApp de Ana Prado?");
    expect(screenText()).toContain("De +5543999990011 para (43) 98888-7777");
    expect(buttonByText("Trocar o WhatsApp")).toBeTruthy();
    expect(buttonByText("Manter +5543999990011")).toBeTruthy();
  });

  it("uma pergunta aberta não se responde fechando a tela: Concluir espera", async () => {
    const wrapper = await mount({ customerDecision: CONFLICT });
    const concluir = buttonByText("Cadastrar cliente")!;
    expect(concluir.disabled).toBe(true);
    concluir.click();
    await wrapper.vm.$nextTick();
    expect(wrapper.emitted("resolveCustomer")).toBeUndefined();
    expect(wrapper.emitted("update:open")).toBeUndefined();
  });

  // "Concluir" fecha o modal e SÓ DEPOIS a resposta do servidor chega: sem
  // isto, a recusa nasceria atrás de uma tela fechada e o operador veria a
  // venda seguir com o cliente errado.
  it("a recusa que chega com o modal fechado traz o modal de volta", async () => {
    const wrapper = await mount({ open: false, customerDecision: null });
    expect(wrapper.emitted("update:open")).toBeUndefined();

    await wrapper.setProps({ customerDecision: CONFLICT });
    expect(wrapper.emitted("update:open")?.at(-1)).toEqual([true]);
  });

  // ── As três saídas que faltavam ─────────────────────────────────────────

  // ⚠️ Sem isto, o cliente cadastrado DUAS vezes só tinha "escolha um dos dois":
  // "atender Bruno" e "manter Ana" resolvem quando são duas pessoas.
  it("o conflito oferece UNIFICAR quando os dois são a mesma pessoa", async () => {
    const wrapper = await mount({ customerDecision: CONFLICT });
    const unificar = buttonByText("É a mesma pessoa: unificar cadastros");
    expect(unificar).toBeTruthy();

    unificar!.click();
    await wrapper.vm.$nextTick();
    expect(wrapper.emitted("decisionMerge")).toHaveLength(1);
  });

  it("a unificação em voo não dispara duas vezes", async () => {
    await mount({ customerDecision: CONFLICT, customerMergeBusy: true });
    expect(buttonByText("É a mesma pessoa: unificar cadastros")!.disabled).toBe(true);
  });

  // ⚠️ O dono está DESATIVADO: não aparece na busca do operador, e o Core
  // recusa unificar com um lado inativo. Antes disto era o beco mais fechado
  // de todos — a frase seca sobre um cadastro invisível.
  it("dono desativado tem frase própria e oferece LIBERAR, não unificar", async () => {
    const wrapper = await mount({ customerDecision: INACTIVE_OWNER });
    const text = screenText();

    expect(text).toContain("Este WhatsApp está preso num cadastro desativado");
    expect(text).toContain("Cadastro Antigo");
    expect(buttonByText("É a mesma pessoa: unificar cadastros")).toBeFalsy();

    // UM botão de liberar, não dois: o rótulo vinha no `confirmLabel` e no
    // campo `release`, e sobrava um caminho morto na estrutura da decisão.
    const liberar = Array.from(document.querySelectorAll("button"))
      .filter((b) => (b.textContent || "").includes("Liberar o WhatsApp"));
    expect(liberar).toHaveLength(1);

    // ⚠️ O PRIMEIRO toque PERGUNTA. Liberar apaga o contato do cadastro
    // desativado e não tem desfazer: a fricção mora no ato destrutivo, e sem a
    // segunda palavra nada é emitido.
    liberar[0]!.click();
    await wrapper.vm.$nextTick();
    expect(wrapper.emitted("decisionRelease")).toBeUndefined();
    expect(screenText()).toContain("Liberar apaga este WhatsApp");
    // E a frase promete o que o rastro do servidor sustenta: dá para refazer.
    expect(screenText()).toContain("dá para refazer o cadastro depois");

    buttonByText("Sim, liberar")!.click();
    await wrapper.vm.$nextTick();
    expect(wrapper.emitted("decisionRelease")?.[0]).toEqual(["(43) 99999-0022"]);
    expect(wrapper.emitted("decisionConfirm")).toBeUndefined();
  });

  // A gêmea na tela da recusa do servidor: sem a segunda palavra, nada sai.
  it("liberar SEM reconfirmar não acontece — 'Não liberar' devolve a escolha", async () => {
    const wrapper = await mount({ customerDecision: INACTIVE_OWNER });

    buttonByText("Liberar o WhatsApp")!.click();
    await wrapper.vm.$nextTick();
    buttonByText("Não liberar")!.click();
    await wrapper.vm.$nextTick();

    expect(wrapper.emitted("decisionRelease")).toBeUndefined();
    // E o painel volta inteiro: o operador não fica sem saída por ter recuado.
    expect(buttonByText("Liberar o WhatsApp")).toBeTruthy();
  });

  it("a liberação em voo não dispara duas vezes", async () => {
    await mount({ customerDecision: INACTIVE_OWNER, customerReleaseBusy: true });
    expect(buttonByText("Liberar o WhatsApp")!.disabled).toBe(true);
  });

  // ⚠️ VENDA ANÔNIMA — sem cliente na comanda a recusa chega com UM lado só. A
  // tela caía no formato de lista, onde "Atender este" nasce DESABILITADO para
  // dono desativado: o operador via o nome de quem segura o e-mail e não tinha
  // um único botão que resolvesse.
  it("venda anônima com dono desativado ainda tem um botão que resolve", async () => {
    const wrapper = await mount({
      customerDecision: {
        kind: "inactive_owner",
        field: "email",
        typed: "bia@example.org",
        current: null,
        other: { ref: "CUST-OLD", name: "Cadastro Antigo", value: "bia@example.org" },
      } satisfies CustomerDecision,
    });
    expect(screenText()).toContain("Este e-mail está preso num cadastro desativado");
    // "Manter o" era o primeiro nome de "o cliente da comanda".
    expect(screenText()).not.toContain("Manter o ");
    expect(buttonByText("Descartar este e-mail")).toBeTruthy();

    buttonByText("Liberar o e-mail")!.click();
    await wrapper.vm.$nextTick();
    buttonByText("Sim, liberar")!.click();
    await wrapper.vm.$nextTick();
    expect(wrapper.emitted("decisionRelease")?.[0]).toEqual(["bia@example.org"]);
  });

  // A mesma saída dentro da LISTA: a linha do dono desativado trocava um botão
  // desabilitado por nada.
  it("na lista, a linha do dono desativado LIBERA em vez de não fazer nada", async () => {
    const wrapper = await mount({
      customerDecision: {
        kind: "candidate_list",
        field: "email",
        typed: "bia@example.org",
        current: null,
        other: null,
        candidates: [
          candidate({ ref: "CUST-A", email: "ana@example.org", is_current: true }),
          candidate({
            ref: "CUST-OLD", name: "Cadastro Antigo", email: "bia@example.org",
            matched_by: ["email"], is_current: false, owner_inactive: true,
          }),
        ],
      } satisfies CustomerDecision,
    });

    const liberar = buttonByText("Liberar o e-mail");
    expect(liberar).toBeTruthy();
    expect(liberar!.disabled).toBe(false);

    liberar!.click();
    await wrapper.vm.$nextTick();
    // A reconfirmação vale na LISTA também, e ela carrega o valor DA LINHA.
    expect(wrapper.emitted("decisionRelease")).toBeUndefined();
    buttonByText("Sim, liberar")!.click();
    await wrapper.vm.$nextTick();
    expect(wrapper.emitted("decisionRelease")?.[0]).toEqual(["bia@example.org"]);
  });

  // ⚠️ Dois ou mais intrusos por campos diferentes: o payload rico já vinha do
  // servidor e a tela o descartava, caindo num toast que sumia.
  it("sem UM campo culpado, a tela LISTA os candidatos com 'Atender este'", async () => {
    const wrapper = await mount({ customerDecision: CANDIDATE_LIST });
    const text = screenText();

    expect(text).toContain("Os dados apontam para cadastros diferentes");
    expect(text).toContain("Bruno Souza");
    expect(text).toContain("Célia Dias");

    const atender = Array.from(document.querySelectorAll("button"))
      .filter((b) => (b.textContent || "").includes("Atender este"));
    expect(atender).toHaveLength(3);

    atender[1]!.click();
    await wrapper.vm.$nextTick();
    expect(wrapper.emitted("decisionPick")?.[0]?.[0]).toMatchObject({ ref: "CUST-B" });
  });

  it("sem pergunta pendente, Concluir só fecha depois que o servidor confirma", async () => {
    const wrapper = await mount();
    buttonByText("Cadastrar cliente")!.click();
    await wrapper.vm.$nextTick();
    expect(wrapper.emitted("resolveCustomer")).toHaveLength(1);
    expect(wrapper.emitted("update:open")).toBeUndefined();
    const done = wrapper.emitted("resolveCustomer")![0]![0] as (saved: boolean) => void;
    done(true);
    await wrapper.vm.$nextTick();
    expect(wrapper.emitted("update:open")?.at(-1)).toEqual([false]);
  });

  it("erro ao salvar mantém o modal aberto e libera nova tentativa", async () => {
    const wrapper = await mount();
    buttonByText("Cadastrar cliente")!.click();
    const done = wrapper.emitted("resolveCustomer")![0]![0] as (saved: boolean) => void;
    done(false);
    await wrapper.vm.$nextTick();
    // O botão da suíte trava durante o próprio clique (DEV-2026-094) e solta na volta
    // seguinte; o que importa é que a nova tentativa fica livre logo depois.
    await new Promise((resolve) => setTimeout(resolve, 0));
    await wrapper.vm.$nextTick();
    expect(wrapper.emitted("update:open")).toBeUndefined();
    expect(buttonByText("Cadastrar cliente")!.disabled).toBe(false);
  });
});

describe("cadastro novo com telefone existente", () => {
  it("mantém a decisão aberta e só seleciona após conferir o dono", async () => {
    const wrapper = await mount({
      customerName: "Outra Pessoa",
      customerDecision: { ...CONFLICT, kind: "existing_customer", current: null },
    });
    expect(document.body.textContent).toContain("Nenhum cadastro foi alterado");
    expect(buttonByText("Cadastrar cliente")?.disabled).toBe(true);
    expect(buttonByText("unificar")).toBeUndefined();
    buttonByText("Usar cadastro de Bruno Souza")!.click();
    await wrapper.vm.$nextTick();
    expect(wrapper.emitted("decisionConfirm")).toBeUndefined();
    expect(document.body.textContent).toContain("O cliente atendido é Bruno Souza?");
    buttonByText("Sim, tenho certeza")!.click();
    expect(wrapper.emitted("decisionConfirm")).toHaveLength(1);
  });
});

describe("busca e formulário convivem na mesma tela", () => {
  // Não há mais abas: a diferença existente × novo é um SELO, e a busca fica
  // sempre no topo. O que as abas provavam continua provado — navegar entre
  // buscar e editar nunca desassocia o cliente.
  it("com cadastro associado, o selo diz quem é e a busca segue disponível sem desassociar", async () => {
    const wrapper = await mount({
      customerLookup: { ref: "CUST-A", name: "Ana Prado", phone: "+5543999990022", email: "", tax_id: "" },
    });
    expect(document.querySelector('[role="tablist"]')).toBeNull();
    expect(document.querySelectorAll('[role="tab"]')).toHaveLength(0);
    expect(screenText()).toContain("Cadastro existente · Ana Prado");
    expect(document.querySelector('input[aria-label="Buscar cliente"]')).not.toBeNull();
    expect((document.querySelector('input[placeholder="Nome no balcão"]') as HTMLInputElement).value).toBe("Ana Prado");
    const search = document.querySelector('input[aria-label="Buscar cliente"]') as HTMLInputElement;
    search.value = "Bru";
    search.dispatchEvent(new Event("input", { bubbles: true }));
    await wrapper.vm.$nextTick();
    expect(wrapper.emitted("clear")).toBeUndefined();
    expect(wrapper.emitted("selectResult")).toBeUndefined();
    expect(screenText()).toContain("Cadastro existente · Ana Prado");
  });

  it("digitar telefone no cadastro novo e sair do campo não busca nem seleciona", async () => {
    const wrapper = await mount({ customerName: "", customerPhone: "" });
    // Busca E formulário na mesma tela, sem trocar de painel.
    expect(document.querySelector('input[aria-label="Buscar cliente"]')).not.toBeNull();
    const phone = document.querySelector('input[inputmode="tel"]') as HTMLInputElement;
    expect(phone).not.toBeNull();
    phone.value = "43999990022";
    phone.dispatchEvent(new Event("input", { bubbles: true }));
    phone.dispatchEvent(new Event("blur", { bubbles: true }));
    await wrapper.vm.$nextTick();
    expect(wrapper.emitted("update:customerPhone")?.at(-1)).toEqual(["43999990022"]);
    expect(wrapper.emitted("search")).toBeUndefined();
    expect(wrapper.emitted("selectResult")).toBeUndefined();
    expect(wrapper.emitted("resolveCustomer")).toBeUndefined();
    expect(document.body.textContent).not.toContain("Remover cliente");
    await wrapper.setProps({ customerPhone: "43999990022" });
    buttonByText("Cadastrar cliente")!.click();
    expect(wrapper.emitted("resolveCustomer")).toHaveLength(1);
  });

  it("digitar na busca preserva o rascunho de cadastro", async () => {
    const wrapper = await mount({ customerName: "Outra Pessoa", customerPhone: "43999990022" });
    const search = document.querySelector('input[aria-label="Buscar cliente"]') as HTMLInputElement;
    search.value = "Ana";
    search.dispatchEvent(new Event("input", { bubbles: true }));
    await wrapper.vm.$nextTick();
    expect(wrapper.emitted("clear")).toBeUndefined();
    expect(wrapper.emitted("update:customerName")).toBeUndefined();
    expect((document.querySelector('input[inputmode="tel"]') as HTMLInputElement).value).toBe("43999990022");
  });
});


describe("decisão do documento", () => {
  it("prioriza só documento e pede confirmação para associar", async () => {
    const wrapper = await mount({ customerDecision: {
      ...CONFLICT, kind: "receipt_identity", field: "tax_id", typed: "52998224725", fromReceipt: true,
    } });
    expect(screenText()).toContain("CPF na nota");
    // Sem busca, sem selo, sem formulário: a decisão do documento é a tela inteira.
    expect(document.querySelector("[data-customer-state]")).toBeNull();
    expect(screenText()).not.toContain("Cliente novo");
    expect(screenText()).not.toContain("Cadastro existente");
    expect(buttonByText("Concluir")).toBeUndefined();
    expect(document.querySelector('input')).toBeNull();
    expect(document.activeElement?.closest("h2")?.contains(document.querySelector("[data-pos-customer-title]"))).toBe(true);
    const actions = Array.from(document.querySelectorAll('button'));
    expect(actions.indexOf(buttonByText("Não, usar dados só neste pedido")!)).toBeGreaterThan(actions.indexOf(buttonByText("Sim, vincular ao pedido")!));
    expect(screenText()).toContain("529.982.247-25");
    expect(screenText()).toContain("Bruno Souza");
    expect(buttonByText("unificar")).toBeUndefined();
    buttonByText("Sim, vincular ao pedido")!.click();
    await wrapper.vm.$nextTick();
    expect(wrapper.emitted("decisionConfirm")).toBeUndefined();
    expect(screenText()).toContain("Vincular Bruno Souza ao pedido?");
    // Vincular sem gravar nada não prevê preço: se o total mudar, a venda para e
    // diz o total novo (DEV-2026-1482). Previsão sem consequência é ruído.
    expect(screenText()).not.toContain("serão revisados");
    buttonByText("Voltar")!.click();
    await wrapper.vm.$nextTick();
    buttonByText("Não, usar dados só neste pedido")!.click();
    expect(wrapper.emitted("decisionCancel")).toHaveLength(1);
  });
  it("corrigir WhatsApp devolve foco ao campo sem apagar o rascunho", async () => {
    const wrapper = await mount({ customerDecision: { ...CONFLICT, kind: "existing_customer", current: null } });
    buttonByText("Corrigir WhatsApp")!.click();
    await wrapper.vm.$nextTick();
    expect(document.activeElement).toBe(document.querySelector('input[inputmode="tel"]'));
    expect(wrapper.emitted("update:customerPhone")).toBeUndefined();
  });
});


describe("atalhos da decisão do documento", () => {
  const decision = { ...CONFLICT, kind: "receipt_identity", field: "tax_id", typed: "52998224725", fromReceipt: true };
  function key(value: string, options: KeyboardEventInit = {}) {
    document.activeElement?.dispatchEvent(new KeyboardEvent("keydown", { key: value, bubbles: true, cancelable: true, ...options }));
  }
  it("setas navegam, 2 pede confirmação e Escape volta sem aceitar", async () => {
    const wrapper = await mount({ customerDecision: decision });
    key("ArrowRight");
    expect(document.activeElement).toBe(buttonByText("Sim, vincular ao pedido"));
    key("ArrowLeft");
    expect(document.activeElement).toBe(buttonByText("Não, usar dados só neste pedido"));
    key("1");
    await wrapper.vm.$nextTick();
    await wrapper.vm.$nextTick();
    expect(document.activeElement?.closest("h2")?.contains(document.querySelector("[data-pos-customer-title]"))).toBe(true);
    expect(wrapper.emitted("decisionConfirm")).toBeUndefined();
    key("Escape");
    await wrapper.vm.$nextTick();
    await wrapper.vm.$nextTick();
    expect(document.activeElement?.closest("h2")?.contains(document.querySelector("[data-pos-customer-title]"))).toBe(true);
    key("Escape");
    expect(wrapper.emitted("update:open")).toEqual([[false]]);
    expect(wrapper.emitted("decisionCancel")).toBeUndefined();
  });
  it("1 aceita só o documento; modificadores, repetição e espera não aceitam", async () => {
    const wrapper = await mount({ customerDecision: decision });
    key("2", { ctrlKey: true });
    key("2", { repeat: true });
    expect(wrapper.emitted("decisionCancel")).toBeUndefined();
    await wrapper.setProps({ lookupBusy: true });
    document.querySelector("[data-receipt-choice]")?.dispatchEvent(new KeyboardEvent("keydown", { key: "2", bubbles: true }));
    expect(wrapper.emitted("decisionCancel")).toBeUndefined();
    await wrapper.setProps({ lookupBusy: false });
    buttonByText("Não, usar dados só neste pedido")!.focus();
    key("2");
    expect(wrapper.emitted("decisionCancel")).toHaveLength(1);
    expect(wrapper.emitted("decisionConfirm")).toBeUndefined();
  });
});


describe("documentos reunidos", () => {
  const fields = [
    { field: "tax_id", value: "52998224725", owner: { ref: "B", name: "Bruno Souza", value: "52998224725" } },
    { field: "email", value: "ana@example.org", owner: { ref: "A", name: "Ana Prado", value: "ana@example.org" } },
  ];
  it("mostra os dois titulares e o atalho 3 confirma apenas o escolhido", async () => {
    const wrapper = await mount({ customerDecision: { ...CONFLICT, kind: "receipt_identity", receiptFields: fields } });
    expect(screenText()).toContain("Quem é o cliente deste pedido?");
    expect(screenText()).toContain("529.982.247-25");
    expect(screenText()).toContain("ana@example.org");
    expect(document.querySelectorAll('[data-receipt-choice] button')).toHaveLength(3);
    document.activeElement?.dispatchEvent(new KeyboardEvent("keydown", { key: "2", bubbles: true }));
    await wrapper.vm.$nextTick();
    expect(screenText()).toContain("Vincular Ana Prado ao pedido?");
    expect(wrapper.emitted("decisionConfirm")).toBeUndefined();
    buttonByText("Confirmar cliente")!.click();
    expect(wrapper.emitted("decisionConfirm")).toEqual([["A"]]);
  });
  it("deduplica o mesmo titular e não oferece associação a inativos", async () => {
    const wrapper = await mount({ customerDecision: { ...CONFLICT, kind: "receipt_identity", receiptFields: [fields[0], { ...fields[1], owner: fields[0]!.owner }] } });
    expect(document.querySelectorAll('[data-receipt-choice] button')).toHaveLength(2);
    await wrapper.setProps({ customerDecision: { ...CONFLICT, kind: "receipt_identity", receiptFields: fields.map(f => ({ ...f, active: false })) } });
    expect(document.querySelectorAll('[data-receipt-choice] button')).toHaveLength(1);
    expect(screenText()).toContain("(inativo)");
  });
});

describe("cadastro pelo documento", () => {
  const newField = { field: 'email', value: 'novo@example.org', owner: { ref: '', name: '', value: 'novo@example.org' }, active: true };
  it('prioriza cadastrar sem aceitar o Enter usado para abrir', async () => {
    const wrapper = await mount({ customerDecision: { ...CONFLICT, kind: 'receipt_identity', receiptCreate: true, current: null, other: null, receiptFields: [newField] } });
    expect(screenText()).toContain('Cadastrar o cliente deste pedido?');
    expect(document.activeElement?.closest("h2")?.contains(document.querySelector("[data-pos-customer-title]"))).toBe(true);
    document.activeElement?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    expect(wrapper.emitted('decisionConfirm')).toBeUndefined();
    document.activeElement?.dispatchEvent(new KeyboardEvent('keydown', { key: '1', bubbles: true }));
    await wrapper.vm.$nextTick();
    expect(screenText()).toContain('Os dados serão salvos em um novo cadastro.');
    buttonByText('Confirmar cliente')!.click();
    expect(wrapper.emitted('decisionConfirm')).toEqual([['__create__']]);
  });
  it('explicita salvar o dado novo junto da associação ao titular conhecido', async () => {
    await mount({ customerDecision: { ...CONFLICT, kind: 'receipt_identity', receiptFields: [
      { field: 'tax_id', value: '52998224725', owner: CONFLICT.other }, newField,
    ] } });
    expect(buttonByText('Vincular Bruno Souza e salvar e-mail')).toBeDefined();
    expect(buttonByText('Cadastrar e vincular')).toBeUndefined();
  });
  it('troca de CPF mostra antigo e novo antes da confirmação explícita', async () => {
    const wrapper = await mount({ customerDecision: { ...CONFLICT, kind: 'receipt_identity', receiptSave: true,
      receiptTaxIdOverwrite: { from: '52998224725', to: '11144477735' }, receiptFields: [newField] } });
    expect(screenText()).toContain('Atual: 529.982.247-25');
    expect(screenText()).toContain('Novo: 111.444.777-35');
    buttonByText('Trocar CPF e vincular')!.click();
    await wrapper.vm.$nextTick();
    expect(wrapper.emitted('decisionConfirm')).toBeUndefined();
    buttonByText('Confirmar cliente')!.click();
    expect(wrapper.emitted('decisionConfirm')).toEqual([['__save_confirmed__']]);
  });
});

// ──────────────────────────────────────────────────────────────────────────
// O dado solto e o dono — o beco, pela tela
// ──────────────────────────────────────────────────────────────────────────

const ORPHAN: CustomerDecision = {
  kind: "orphan_value",
  field: "tax_id",
  typed: "11144477735",
  current: { ref: "CUST-F", name: "Fulano Silva", value: "" },
  other: { ref: "CUST-GHOST", name: "", value: "11144477735", unnamed: true },
};

describe("o CPF guardado sem nome reencontra o dono", () => {
  it("dois botões, sim e não — e nenhum deles é 'atender ninguém'", async () => {
    await mount({ customerDecision: ORPHAN });

    expect(buttonByText("Sim, é de Fulano")).toBeTruthy();
    expect(buttonByText("Não, não é o CPF de Fulano")).toBeTruthy();
    expect(buttonByText("Atender")).toBeUndefined();
    // A palavra de mecanismo não aparece: o operador está dizendo de quem é um
    // CPF, não administrando cadastro.
    expect(screenText()).not.toContain("unificar cadastros");
  });

  it("o SIM vem antes do NÃO na ordem de leitura", async () => {
    await mount({ customerDecision: ORPHAN });

    const botoes = Array.from(document.querySelectorAll("button"));
    expect(botoes.indexOf(buttonByText("Sim, é de Fulano")!))
      .toBeLessThan(botoes.indexOf(buttonByText("Não, não é o CPF de Fulano")!));
  });

  it("o sim é um toque: unifica sem segunda palavra", async () => {
    const wrapper = await mount({ customerDecision: ORPHAN });

    buttonByText("Sim, é de Fulano")!.click();
    await wrapper.vm.$nextTick();

    expect(wrapper.emitted("decisionMerge")).toHaveLength(1);
  });

  it("o não devolve a tela ao operador, sem deixar a pergunta pendurada", async () => {
    const wrapper = await mount({ customerDecision: ORPHAN });

    buttonByText("Não, não é o CPF de Fulano")!.click();
    await wrapper.vm.$nextTick();

    expect(wrapper.emitted("decisionCancel")).toHaveLength(1);
  });

  it("no conflito com PESSOA, unificar continua sendo a terceira saída, por último", async () => {
    await mount({ customerDecision: CONFLICT });

    const botoes = Array.from(document.querySelectorAll("button"));
    expect(botoes.indexOf(buttonByText("É a mesma pessoa")!))
      .toBeGreaterThan(botoes.indexOf(buttonByText("Atender Bruno")!));
  });
});

describe("a LISTA não deixa atender um dado solto", () => {
  const COM_FANTASMA: CustomerDecision = {
    ...CANDIDATE_LIST,
    candidates: [
      candidate(),
      candidate({
        ref: "CUST-GHOST", name: "", phone: "", tax_id: "11144477735",
        matched_by: ["document"], is_current: false, owner_unnamed: true,
      }),
      candidate({ ref: "CUST-C", name: "Célia Dias", phone: "+5543999990033", matched_by: ["phone"], is_current: false }),
    ],
  };

  it("a linha sem rosto oferece entregar o dado, não atender", async () => {
    const wrapper = await mount({ customerDecision: COM_FANTASMA });

    expect(buttonByText("É de Ana")).toBeTruthy();
    expect(screenText()).toContain("Sem nome");
    expect(screenText()).toContain("só o dado, sem cadastro");

    buttonByText("É de Ana")!.click();
    await wrapper.vm.$nextTick();

    const merged = wrapper.emitted("decisionMerge");
    expect(merged).toHaveLength(1);
    expect((merged![0] as ServerConflictCandidate[])[0]!.ref).toBe("CUST-GHOST");
  });

  it("as linhas de gente seguem com 'Atender este'", async () => {
    await mount({ customerDecision: COM_FANTASMA });

    expect(buttonByText("Atender este")).toBeTruthy();
    expect(screenText()).toContain("Célia Dias");
  });
});
