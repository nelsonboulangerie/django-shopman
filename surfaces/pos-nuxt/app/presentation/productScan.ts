// Presentation: o código de barras lido com o foco FORA da busca.
//
// Na venda, dígito fora de campo é quantidade da linha (o numpad do carrinho). O leitor
// do balcão também digita, e o EAN lido depois do Esc virava "789" na última linha. Quem
// separa a rajada do dedo é o leitor do kit (`codeScan`); aqui mora só o formato: 8 dígitos
// é o menor código de produto (EAN-8), e menos que isso é gente digitando número.
import type { CodeFormat } from "../../../operator-kit/app/presentation/codeScan";

export const PRODUCT_CODE_FORMAT: CodeFormat = { prefix: { digits: 8 }, pattern: /^[0-9]{8}/, maxLength: 128 };
