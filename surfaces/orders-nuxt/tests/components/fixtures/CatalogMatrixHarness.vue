<script setup lang="ts">
// O molde da página do Catálogo, só com o que importa para o render: estado da página
// (`panel`), a tabela com slot de nome calculado por coluna, a seleção que a tabela lê
// e a célula (`catalogMatrixColumnCell`, a mesma da página) que lê o "ocupado" por chave.
// `drawn` conta cada desenho.
import CatalogMatrixFrame from "../../../app/components/CatalogMatrixFrame.vue";
import CatalogMatrixHarnessTable from "./CatalogMatrixHarnessTable.vue";
import { catalogMatrixColumnCell } from "../../../app/utils/catalogMatrixCell";
import type { CatalogRowProjection } from "../../../app/types/catalog";

defineProps<{
  rows: CatalogRowProjection[];
  columns: string[];
  busy: Set<string>;
  selected: Set<string>;
  panel: { open: boolean };
  drawn: (what: string) => string;
}>();

const [DefineCell, Cell] = catalogMatrixColumnCell();
</script>

<template>
  <main :data-panel-open="panel.open">
    <DefineCell v-slot="{ row, surfaceRef }">
      <span
        :data-cell="`${row.sku}@${surfaceRef}`"
        :data-busy="busy.has(`${row.sku}@${surfaceRef}`)"
        >{{ row.name }}{{ drawn(`${row.sku}@${surfaceRef}`) }}</span
      >
    </DefineCell>
    <CatalogMatrixFrame>
      <CatalogMatrixHarnessTable
        :rows="rows"
        :columns="columns"
        :selected="selected"
        :drawn="drawn"
      >
        <template
          v-for="column in columns"
          :key="column"
          #[`${column}-cell`]="{ row: tableRow }"
        >
          <Cell :row="tableRow as CatalogRowProjection" :surface-ref="column" />
        </template>
      </CatalogMatrixHarnessTable>
    </CatalogMatrixFrame>
  </main>
</template>
