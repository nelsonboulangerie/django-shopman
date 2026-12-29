// Colar de planilha e pilha de edição do tabelão — puro e determinístico.
//
// A planilha chega como TEXTO (o `paste` do navegador): TSV do Excel/Sheets,
// com fallback para ponto e vírgula e vírgula. Célula vazia não vira valor: quem
// decide o que fazer com vazio é a tela (preço vazio não é zero).

export function parseGrid(text: string): string[][] {
  const clean = String(text ?? "")
    .replace(/\r\n?/g, "\n")
    .replace(/\n+$/, "");
  if (!clean) return [];
  // Uma coluna de preços em pt-BR também contém vírgulas. Sem distinguir esse
  // caso, "7,50\n8,25" vira duas colunas e quem consome a primeira grava 7 e 8.
  const decimalCommaColumn = clean.split("\n").every((line) =>
    /^\s*(?:R\$\s*)?-?\d+(?:\.\d{3})*,\d{1,2}\s*$/.test(line),
  );
  const separator = clean.includes("\t")
    ? "\t"
    : clean.includes(";")
      ? ";"
      : decimalCommaColumn
        ? null
        : ",";
  return clean
    .split("\n")
    .map((line) =>
      separator
        ? line.split(separator).map((cell) => cell.trim())
        : [line.trim()],
    );
}

/** O teto do valor digitado: R$ 999.999,99. Acima disso é dedo preso ou código colado no campo. */
export const MAX_MONEY_Q = 99_999_999;

/**
 * Dinheiro digitado ("1.234,50", "12.50", "R$ 3") em centavos; null se não é um valor. É a
 * conta única das telas: com vírgula, ela é o decimal e o ponto é milhar; sem vírgula, o
 * ponto é o decimal. Mais de duas casas ("1.250") é ambíguo e é recusado: nem R$ 1,25 nem
 * R$ 1.250,00 por palpite. Letra, milhar fora do lugar e valor acima do teto também.
 */
export function parseMoneyCell(text: string): number | null {
  const raw = String(text ?? "").replace(/R\$|\s/gi, "");
  const comma = /^(\d*|\d{1,3}(?:\.\d{3})+),(\d{0,2})$/.exec(raw);
  const plain = comma ? `${comma[1]!.replace(/\./g, "")}.${comma[2]}` : raw;
  if (!/^(?:\d+\.?\d{0,2}|\.\d{1,2})$/.test(plain)) return null;
  const cents = Math.round(Number(plain) * 100);
  return cents <= MAX_MONEY_Q ? cents : null;
}

/** A identidade de uma célula do tabelão: linha (SKU) + superfície + campo. */
export function editKey(row: string, surface: string, field: string): string {
  return [row, surface, field].join("|");
}

export function splitEditKey(key: string): [string, string, string] {
  const [row = "", surface = "", field = ""] = key.split("|");
  return [row, surface, field];
}
