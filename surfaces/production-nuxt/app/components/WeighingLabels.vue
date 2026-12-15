<script setup lang="ts">
// Etiquetas de pesagem — SÓ IMPRESSÃO (papel físico, medium ≠ tela). Dois papéis:
//   · CEGAS: código do dia + ingrediente + peso + data, SEM o nome da receita (o
//     colaborador pesa sem correlacionar; o mapa código↔preparo é visão de gestor);
//   · INTERNAS: identificação planejada do preparo, inequivocamente separada
//     de qualquer rótulo de venda.
// Os tamanhos aqui são fixos para a etiquetadora, não os papéis tipográficos de tela —
// por isso este componente é allowlistado no guardrail de tipografia (como o PosReceipt).
import { computed, onMounted, ref, watch } from "vue";
import { lotLabelPayload } from "~/presentation/production";
import type {
  ProductionBlindLabel,
  ProductionPreparationLabelTicket,
} from "~/types/productionPrinting";
import {
  operationalTargetDisplay,
  projectedQuantityDisplay,
} from "~/presentation/weighing";

const props = withDefaults(
  defineProps<{
    printMode: "pesagem" | "preparo";
    labels: ProductionBlindLabel[];
    tickets: ProductionPreparationLabelTicket[];
    copyNumber?: number;
    labelWidthMm?: number;
    labelHeightMm?: number;
  }>(),
  { copyNumber: 1, labelWidthMm: 60, labelHeightMm: 40 },
);

const labelStyle = computed(() => ({
  width: `${props.labelWidthMm}mm`,
  height: `${props.labelHeightMm}mm`,
}));

// O QR do lote na etiqueta de preparo (o mesmo conteúdo da impressão pelo relay):
// a Finalização lê ("Ler etiqueta do lote"). Gerado no navegador, só quando há
// etiqueta de preparo a imprimir.
const qrSvgs = ref<Record<string, string>>({});
function qrKey(ticket: ProductionPreparationLabelTicket): string {
  return ticket.ticket_ref || ticket.output_sku;
}
async function renderQrs() {
  if (props.printMode !== "preparo" || !import.meta.client) return;
  // Um QR por etiqueta (WP-F21): leva o SKU e os lotes da receita, então duas
  // etiquetas do mesmo produto têm QRs diferentes.
  const missing = props.tickets.filter(
    (ticket) => ticket.output_sku && !qrSvgs.value[qrKey(ticket)],
  );
  if (!missing.length) return;
  try {
    const { BrowserQRCodeSvgWriter } = await import("@zxing/browser");
    const writer = new BrowserQRCodeSvgWriter();
    const next = { ...qrSvgs.value };
    for (const ticket of missing) {
      next[qrKey(ticket)] = writer
        .write(lotLabelPayload(ticket.output_sku, ticket.lot_refs ?? []), 96, 96).outerHTML;
    }
    qrSvgs.value = next;
  } catch {
    // silêncio-deliberado: sem o QR a etiqueta continua válida: o código do lote se digita no leitor.
  }
}
onMounted(renderQrs);
watch(() => [props.printMode, props.tickets], renderQrs);
</script>

<template>
  <!-- Etiquetas CEGAS de pesagem: uma por (preparo × ingrediente). -->
  <section
    v-if="printMode === 'pesagem'"
    class="weighing-label-sheet hidden print:block"
    aria-hidden="true"
  >
    <div class="grid grid-cols-1 gap-2">
      <div
        v-for="label in labels"
        :key="label.key"
        class="production-print-label flex break-inside-avoid flex-col gap-0.5 overflow-hidden rounded border border-black p-2"
        :style="labelStyle"
      >
        <span class="text-center text-[0.6rem] font-bold uppercase">Pesagem interna</span>
        <span
          v-if="copyNumber > 1"
          class="text-center text-[0.65rem] font-bold uppercase"
          >{{ copyNumber }}ª via</span
        >
        <div class="flex items-baseline justify-between gap-2">
          <span class="font-mono text-2xl font-bold tracking-widest">{{
            label.code
          }}</span>
          <span class="text-[0.65rem]">{{ label.date }}</span>
        </div>
        <span class="text-sm font-semibold">{{ label.ingredient }}</span>
        <span class="font-mono text-[0.65rem]">{{ label.sku }}</span>
        <span class="text-lg font-bold tabular-nums">{{ label.weight }}</span>
        <span v-if="label.annotation" class="text-xs">{{ label.annotation }}</span>
      </div>
    </div>
  </section>

  <!-- Identificação interna do preparo: uma por preparo. -->
  <section
    v-else
    class="weighing-label-sheet hidden print:block"
    aria-hidden="true"
  >
    <div class="grid grid-cols-1 gap-2">
      <div
        v-for="ticket in tickets"
        :key="ticket.ticket_ref || ticket.output_sku"
        class="production-print-label flex break-inside-avoid flex-col gap-0.5 overflow-hidden rounded border border-black p-2"
        :style="labelStyle"
      >
        <span class="text-center text-[0.6rem] font-bold uppercase">Preparo interno</span>
        <span
          v-if="copyNumber > 1"
          class="text-center text-[0.65rem] font-bold uppercase"
          >{{ copyNumber }}ª via</span
        >
        <div class="flex items-baseline justify-between gap-2">
          <span class="text-lg font-bold uppercase leading-tight">{{
            ticket.name
          }}</span>
          <span class="text-xs font-semibold tabular-nums"
            >Preparo {{ ticket.made_display }} · Validade
            {{ ticket.expiry_display }}</span
          >
        </div>
        <span class="font-mono text-[0.7rem]">{{ ticket.output_sku }}</span>
        <span
          v-if="ticket.total_weight_display || ticket.dough_weight_display"
          class="text-base font-bold tabular-nums"
        >
          Alvo total:
          {{
            operationalTargetDisplay(
              ticket.total_weight_display,
              ticket.dough_weight_display,
            )
          }}
        </span>
        <span v-if="ticket.output_quantity_display" class="text-xs"
          >Rendimento previsto:
          {{ projectedQuantityDisplay(ticket.output_quantity_display) }}</span
        >
        <span v-if="ticket.sources_display" class="text-xs"
          >Objetivo: {{ ticket.sources_display }}</span
        >
        <div class="mt-auto flex items-end justify-between gap-2">
          <span class="font-mono text-[0.65rem]">{{ ticket.blind_code }}</span>
          <!-- SVG gerado aqui pelo zxing a partir do SKU (sem entrada livre). -->
          <span
            v-if="qrSvgs[qrKey(ticket)]"
            class="block size-[14mm] shrink-0 [&_svg]:size-full"
            data-label-lot-qr
            :innerHTML="qrSvgs[qrKey(ticket)]"
          />
        </div>
      </div>
    </div>
  </section>
</template>

<style>
@media print {
  /* A mídia física vem do terminal. O driver continua responsável por estar
     configurado com o mesmo tamanho; cada cartão ocupa exatamente uma folha. */
  .weighing-label-sheet {
    box-sizing: border-box;
    width: max-content;
    margin: 0 auto;
  }

  .weighing-label-sheet > div { gap: 0; }

  .production-print-label {
    break-after: page;
    page-break-after: always;
  }

  .production-print-label:last-child {
    break-after: auto;
    page-break-after: auto;
  }
}
</style>
