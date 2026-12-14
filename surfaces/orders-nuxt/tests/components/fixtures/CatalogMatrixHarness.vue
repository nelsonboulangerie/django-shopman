<script setup lang="ts">
// O molde da página do Catálogo, só com o que importa para o render: estado da página
// (`panel`), a tabela com slot de nome calculado por coluna e a célula que lê o
// "ocupado" por chave. `drawn` conta cada desenho.
import CatalogMatrixCell from "../../../app/components/CatalogMatrixCell.vue";
import CatalogMatrixFrame from "../../../app/components/CatalogMatrixFrame.vue";
import CatalogMatrixHarnessTable from "./CatalogMatrixHarnessTable.vue";
import type { CatalogRowProjection } from "../../../app/types/catalog";

defineProps<{
  rows: CatalogRowProjection[];
  columns: string[];
  busy: Set<string>;
  panel: { open: boolean };
  drawn: (what: string) => string;
}>();
</script>

<template>
  <main :data-panel-open="panel.open">
    <CatalogMatrixFrame>
      <CatalogMatrixHarnessTable :rows="rows" :columns="columns" :drawn="drawn">
        <template
          v-for="column in columns"
          :key="column"
          #[`${column}-cell`]="{ row: tableRow }"
        >
          <CatalogMatrixCell
            v-slot="{ row, surfaceRef }"
            :row="tableRow as CatalogRowProjection"
            :surface-ref="column"
          >
            <span
              :data-cell="`${row.sku}@${surfaceRef}`"
              :data-busy="busy.has(`${row.sku}@${surfaceRef}`)"
              >{{ row.name }}{{ drawn(`${row.sku}@${surfaceRef}`) }}</span
            >
          </CatalogMatrixCell>
        </template>
      </CatalogMatrixHarnessTable>
    </CatalogMatrixFrame>
  </main>
</template>
