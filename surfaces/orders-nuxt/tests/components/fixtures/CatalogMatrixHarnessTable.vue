<script setup lang="ts">
// A tabela do molde: como o `OperatorTable`, entrega cada célula por slot de nome
// calculado (`<coluna>-cell`) e desenha todas as linhas no próprio render.
defineProps<{
  rows: { sku: string }[];
  columns: string[];
  drawn: (what: string) => string;
}>();
</script>

<template>
  <table :data-drawn="drawn('table')">
    <tbody>
      <tr v-for="row in rows" :key="row.sku">
        <td v-for="column in columns" :key="column">
          <slot :name="`${column}-cell`" :row="row" />
        </td>
      </tr>
    </tbody>
  </table>
</template>
