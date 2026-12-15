<script setup lang="ts">
// A tabela do molde: como o `OperatorTable`, entrega cada célula por slot de nome
// calculado (`<coluna>-cell`) e desenha todas as linhas no próprio render. A seleção é
// estado da tabela: marcar uma linha redesenha a tabela inteira, como no `NuxtTable`.
defineProps<{
  rows: { sku: string }[];
  columns: string[];
  selected: Set<string>;
  drawn: (what: string) => string;
}>();
</script>

<template>
  <table :data-drawn="drawn('table')">
    <tbody>
      <tr v-for="row in rows" :key="row.sku" :data-selected="selected.has(row.sku)">
        <td v-for="column in columns" :key="column">
          <slot :name="`${column}-cell`" :row="row" />
        </td>
      </tr>
    </tbody>
  </table>
</template>
