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

/**
 * Preço em pt-BR ("1.234,50") ou simples ("12.50") em centavos; null se inválido. Com
 * vírgula, ela é o decimal e o ponto é milhar; sem vírgula, o ponto é o decimal. Mais de
 * duas casas ("1.250") é ambíguo e é recusado: nem R$ 1,25 nem R$ 1.250,00 por palpite.
 */
export function parseMoneyCell(text: string): number | null {
  const raw = String(text ?? "")
    .replace(/[^\d,.-]/g, "")
    .trim();
  if (!raw) return null;
  const normalized = raw.includes(",")
    ? raw.replace(/\./g, "").replace(",", ".")
    : raw;
  if (!/^(?:\d+\.?\d{0,2}|\.\d{1,2})$/.test(normalized)) return null;
  return Math.round(Number(normalized) * 100);
}

/** A identidade de uma célula do tabelão: linha (SKU) + superfície + campo. */
export function editKey(row: string, surface: string, field: string): string {
  return [row, surface, field].join("|");
}

export function splitEditKey(key: string): [string, string, string] {
  const [row = "", surface = "", field = ""] = key.split("|");
  return [row, surface, field];
}
