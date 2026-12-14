<script setup lang="ts">
// Fronteira de render da matriz do Catálogo (#5149).
//
// A página do Catálogo guarda o estado de tudo (painel do produto, lote, importação), e
// a tabela recebe os slots das colunas por nome calculado. Slot de nome calculado obriga
// o Vue a redesenhar o filho a cada render do pai: fechar o painel do produto, ou
// qualquer outro gesto fora da tabela, redesenhava as 50 linhas.
//
// Dentro desta peça a tabela é desenhada pelo render DESTA peça: ela só refaz quando
// muda algo que a tabela lê (linhas, colunas, seleção, ordem), não quando a página
// muda. Sem props e sem nome calculado, o slot é estável e a página não a toca.
</script>

<template>
  <slot />
</template>
