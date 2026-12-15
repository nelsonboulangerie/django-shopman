// A célula da matriz do Catálogo (#5149, #3628).
//
// O conteúdo de cada célula é escrito uma vez no template da página (`DefineX`) e
// desenhado por linha por um componente SEM slot (`X`), com a linha e a coluna como
// props. É isso que deixa a célula parada quando a tabela se redesenha: a tabela entrega
// a célula por slot de nome calculado, o Vue patcheia o que vem desse slot sem
// otimização, e nesse caminho componente com slot é redesenhado à força, enquanto
// componente sem slot só redesenha se as props mudarem.
//
// Medido pela sonda de clique a 375 px: com a célula de slot, marcar UMA linha
// redesenhava as 1.310 células (131 linhas, 10 colunas) e "Selecionar" levava 207 a
// 262 ms até o sinal (runs 49415168973 e 49416158086). O que a célula lê da página
// (ocupado por chave, preço em edição) continua redesenhando só ela.
//
// O conteúdo usa SÓ `row` e `surfaceRef`, nunca a variável do slot da tabela.
import { createReusableTemplate } from "@vueuse/core";
import type { PropType } from "vue";

import type { CatalogRowProjection } from "~/types/catalog";

const row = { type: Object as PropType<CatalogRowProjection>, required: true } as const;

/** A célula da linha (produto, menu da linha). */
export function catalogMatrixCell() {
  return createReusableTemplate<{ row: CatalogRowProjection }>({
    name: "CatalogMatrixCell",
    props: { row },
  });
}

/** A célula de uma coluna de canal: a linha e a superfície da coluna. */
export function catalogMatrixColumnCell() {
  return createReusableTemplate<{ row: CatalogRowProjection; surfaceRef: string }>({
    name: "CatalogMatrixCell",
    props: { row, surfaceRef: { type: String, required: true } },
  });
}
