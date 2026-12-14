<script setup lang="ts">
// Fronteira de render de UMA célula da matriz do Catálogo (#5149).
//
// A tabela desenha as células por slot, e slot roda dentro do render de quem o chama:
// sem esta peça, tudo o que uma célula lê (ocupado, preço em edição, produto abrindo)
// era dependência da tabela inteira, e um toque no painel do produto redesenhava as 50
// linhas (200 ms de script por toque, medido pela sonda de clique em 14/12/2026).
//
// Aqui cada célula tem o próprio render: o que ela lê reexecuta só ela. A peça devolve
// ao slot o que recebeu (`row`, `surfaceRef`). O conteúdo usa SÓ esses nomes, nunca a
// variável do slot da tabela: é isso que deixa o slot estável para o Vue, e a célula
// fica parada quando a tabela é redesenhada com a mesma linha.
import type { CatalogRowProjection } from "~/types/catalog";

withDefaults(
  defineProps<{
    row: CatalogRowProjection;
    /** A superfície da coluna; vazio na célula do produto e na do menu da linha. */
    surfaceRef?: string;
  }>(),
  { surfaceRef: "" },
);
</script>

<template>
  <slot :row="row" :surface-ref="surfaceRef" />
</template>
