import { describe, expect, it } from "vitest";

import {
  dateLabel,
  firstFittingWindow,
  isScheduled,
  lastBookableDate,
  parseLocalDate,
  readinessNote,
  resolveWindowLabel,
  scheduledNeedsCustomer,
  scheduleLabel,
  selectedWindowConflict,
  shortDate,
  windowLabel,
  type ScheduleWindow,
} from "~/presentation/schedule";

const HOJE = "2026-09-08"; // uma terça
const AMANHA = "2026-09-09";
const QUINTA = "2026-09-10";

describe("parseLocalDate — a data do servidor é a data da tela", () => {
  it("lê a ISO no fuso local", () => {
    const date = parseLocalDate(QUINTA)!;
    expect(date.getFullYear()).toBe(2026);
    expect(date.getMonth()).toBe(8); // setembro
    expect(date.getDate()).toBe(10);
  });

  it("NÃO recua um dia a oeste de Greenwich", () => {
    // `new Date("2026-09-10")` lê como UTC e devolveria o dia 9 no Brasil — a
    // quinta viraria quarta na etiqueta do botão.
    expect(parseLocalDate(QUINTA)!.getDate()).toBe(10);
  });

  it("lixo devolve null em vez de uma data inventada", () => {
    expect(parseLocalDate("amanhã")).toBeNull();
    expect(parseLocalDate("")).toBeNull();
    expect(parseLocalDate("2026-9-10")).toBeNull();
  });
});

describe("shortDate", () => {
  it("dd/mm com zero à esquerda", () => {
    expect(shortDate("2026-09-08")).toBe("08/09");
  });

  it("data ilegível não vira texto torto", () => {
    expect(shortDate("nada")).toBe("");
  });
});

describe("dateLabel — como o operador fala com o cliente", () => {
  it("hoje é 'Hoje'", () => {
    expect(dateLabel(HOJE, HOJE)).toBe("Hoje");
  });

  it("amanhã é 'Amanhã'", () => {
    expect(dateLabel(AMANHA, HOJE)).toBe("Amanhã");
  });

  it("de depois de amanhã em diante, o dia da semana vem junto", () => {
    // "que dia da semana?" é a pergunta que o cliente faz de verdade.
    expect(dateLabel(QUINTA, HOJE)).toBe("qui, 10/09");
  });

  it("vazio é vazio", () => {
    expect(dateLabel("", HOJE)).toBe("");
  });
});

describe("scheduleLabel — o botão da barra de contexto", () => {
  it("sem combinado, afirma 'Para hoje'", () => {
    // Afirmação, não campo vazio: a maioria das vendas é para agora, e a barra
    // não pode parecer que falta preencher alguma coisa.
    expect(scheduleLabel("", "", HOJE)).toBe("Sem agendamento");
    expect(scheduleLabel(HOJE, "", HOJE)).toBe("Hoje, o quanto antes");
  });

  it("hoje com hora marcada carrega a hora", () => {
    expect(scheduleLabel(HOJE, "14:00 às 14:30", HOJE)).toBe("Hoje, 14:00 às 14:30");
    // O rótulo do servidor começa maiúsculo ("A partir das 9h"); na frase, minúsculo.
    expect(scheduleLabel(HOJE, "A partir das 9h", HOJE)).toBe("Hoje, a partir das 9h");
    expect(scheduleLabel(HOJE, windowLabel([], "slot-09"), HOJE)).toBe("Hoje, a partir das 9h");
  });

  it("outro dia sem hora carrega o dia", () => {
    expect(scheduleLabel(QUINTA, "", HOJE)).toBe("qui, 10/09");
  });

  it("outro dia com hora carrega os dois", () => {
    expect(scheduleLabel(QUINTA, "10:00 às 10:30", HOJE)).toBe("qui, 10/09, 10:00 às 10:30");
  });
});

describe("isScheduled", () => {
  it("hoje (ou em branco) não é agendamento", () => {
    expect(isScheduled("", HOJE)).toBe(false);
    expect(isScheduled(HOJE, HOJE)).toBe(false);
  });

  it("outro dia é", () => {
    expect(isScheduled(QUINTA, HOJE)).toBe(true);
  });
});

const JANELAS: ScheduleWindow[] = [
  { ref: "09:00-09:30", label: "9h às 9h30", enabled: false, reason: "Baguette de Tradition disponível a partir das 12h." },
  { ref: "12:00-12:30", label: "12:00 às 12:30", enabled: true, reason: "" },
];

describe("windowLabel", () => {
  it("resolve pelo ref", () => {
    expect(windowLabel(JANELAS, "12:00-12:30")).toBe("12:00 às 12:30");
  });

  it("ref fora da grade não deixa a tela em branco", () => {
    // O expediente do dia pode ter mudado depois; o ref se lê sozinho.
    // Ref fora da lista NUNCA vira texto cru: o dono viu "Hoje, slot-09".
    expect(windowLabel(JANELAS, "23:00-23:30")).toBe("23h às 23h30");
    expect(windowLabel([], "slot-09")).toBe("a partir das 9h");
    expect(windowLabel([], "slot-15")).toBe("a partir das 15h");
    expect(windowLabel([], "qualquer-coisa")).toBe("horário combinado");
  });

  it("sem ref, sem rótulo", () => {
    expect(windowLabel(JANELAS, "")).toBe("");
  });
});

describe("selectedWindowConflict — a escolha que virou impossível sozinha", () => {
  it("janela compatível não acusa nada", () => {
    expect(selectedWindowConflict(JANELAS, "12:00-12:30")).toBe("");
  });

  it("janela incompatível devolve o motivo do servidor", () => {
    // O operador escolheu 09:00 e SÓ DEPOIS lançou a baguete. Descobrir isso na
    // tela de pagamento é tarde: o cliente já ouviu o horário.
    expect(selectedWindowConflict(JANELAS, "09:00-09:30")).toBe(
      "Baguette de Tradition disponível a partir das 12h.",
    );
  });

  it("janela fora da grade NÃO é tratada como conflito", () => {
    // Mesma calibração do servidor: a grade diz o que se oferece, não o que se
    // aceita. Só a prontidão é promessa quebrada.
    expect(selectedWindowConflict(JANELAS, "23:00-23:30")).toBe("");
  });

  it("sem escolha, nada a acusar", () => {
    expect(selectedWindowConflict(JANELAS, "")).toBe("");
  });
});

describe("readinessNote", () => {
  it("diz o motivo uma vez, em vez de dez vezes nas janelas apagadas", () => {
    expect(readinessNote("Baguette de Tradition", "12:00")).toBe(
      "Baguette de Tradition disponível a partir das 12h. Antes disso não dá para prometer.",
    );
  });

  it("sem gargalo, sem frase", () => {
    expect(readinessNote("", "")).toBe("");
    expect(readinessNote("Croissant", "")).toBe("");
  });
});

describe("scheduledNeedsCustomer — a régua da tela não pode ser mais apertada que a do servidor", () => {
  const base = {
    deliveryDate: "2026-09-02",
    today: "2026-09-01",
    customerName: "",
    customerPhone: "",
    customerRef: "",
  };

  it("encomenda anônima pede cliente", () => {
    expect(scheduledNeedsCustomer(base)).toBe(true);
  });

  it("qualquer um dos TRÊS identificadores basta — é o que o servidor aceita", () => {
    // `pos._payload_identifies_customer` aceita ref, telefone ou nome. A tela
    // olhava só dois, e o cadastro só-com-CPF (sem telefone) existe: com ele o
    // `customer_ref` viajava, o servidor aceitava, e a tela travava o Validar
    // com o cliente já fixado no cabeçalho.
    expect(scheduledNeedsCustomer({ ...base, customerName: "Seu Jorge" })).toBe(false);
    expect(scheduledNeedsCustomer({ ...base, customerPhone: "43999990000" })).toBe(false);
    expect(scheduledNeedsCustomer({ ...base, customerRef: "cust-1" })).toBe(false);
  });

  it("espaço em branco não identifica ninguém", () => {
    expect(scheduledNeedsCustomer({ ...base, customerName: "   " })).toBe(true);
  });

  it("retirada combinada hoje exige cliente; venda imediata não", () => {
    expect(scheduledNeedsCustomer({ ...base, deliveryDate: "2026-09-01" })).toBe(true);
    expect(scheduledNeedsCustomer({ ...base, deliveryDate: "", deliveryTimeSlot: "15:00-15:30" })).toBe(true);
    expect(scheduledNeedsCustomer({ ...base, deliveryDate: "", fulfillmentType: "delivery" })).toBe(true);
    expect(scheduledNeedsCustomer({ ...base, deliveryDate: "" })).toBe(false);
  });
});

describe("resolveWindowLabel — o rótulo real antes do deduzido", () => {
  const CANONICOS: ScheduleWindow[] = [
    { ref: "slot-09", label: "A partir das 9h" },
    { ref: "slot-12", label: "A partir das 12h" },
    { ref: "slot-15", label: "A partir das 15h" },
  ];

  it("com os canônicos carregados, `slot-09` é o rótulo DO SERVIDOR", () => {
    expect(resolveWindowLabel("slot-09", [[], CANONICOS])).toBe("A partir das 9h");
  });

  it("sem canônicos (e sem grade), o ref é humanizado — nunca cru", () => {
    expect(resolveWindowLabel("slot-09", [[], []])).toBe("a partir das 9h");
    expect(resolveWindowLabel("slot-09", [])).toBe("a partir das 9h");
  });

  it("a grade do dia vence os canônicos quando conhece o ref", () => {
    const grade: ScheduleWindow[] = [{ ref: "slot-09", label: "Manhã (9h)" }];
    expect(resolveWindowLabel("slot-09", [grade, CANONICOS])).toBe("Manhã (9h)");
  });

  it("ref vazio é vazio", () => {
    expect(resolveWindowLabel("", [CANONICOS])).toBe("");
  });
});

describe("lastBookableDate — o limite de dias da casa, lido da mesma resposta", () => {
  it("é a última data ofertada", () => {
    expect(lastBookableDate(["2026-09-12", "2026-09-14", "2026-10-12"])).toBe("2026-10-12");
  });
  it("sem datas, não há teto", () => {
    expect(lastBookableDate([])).toBe("");
  });
});

describe("firstFittingWindow (beta test de 05/11/2026, PDV2-09)", () => {
  const grid = [
    { ref: "09:00", label: "A partir das 09h", enabled: false, reason: "Baguete Gergelim disponível a partir das 15h." },
    { ref: "12:00", label: "A partir das 12h", enabled: false },
    { ref: "15:00", label: "A partir das 15h", enabled: true },
    { ref: "18:00", label: "A partir das 18h", enabled: true },
  ];
  it("oferece o primeiro horário que cabe depois do escolhido", () => {
    expect(firstFittingWindow(grid, "09:00")?.ref).toBe("15:00");
  });
  it("sem horário que caiba no dia, não oferece nenhum", () => {
    expect(firstFittingWindow(grid.slice(0, 2), "09:00")).toBeNull();
  });
});
