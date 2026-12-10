<script setup lang="ts">
// Unificações — a trilha e o desfazer.
//
// O `MergeService` aceita desfazer por 24 horas. Esta tela é a porta dele no Gestor
// (o Admin tem a mesma, para quem prefere lá): o que foi unificado, por quem, o que
// passou de um cadastro para o outro, e quanto tempo ainda resta.
import type { MergeAuditRowProjection } from "~/generated/ordersContract";
import { customerLabel, undoMergeDescription } from "~/presentation/customers";

const undoDescription = undoMergeDescription;

useHead({ title: "Unificações de clientes" });

const { merges, pending, error, refresh, readMetadata, undo, busyId, message } =
  useCustomerMerges();
const confirming = ref<MergeAuditRowProjection | null>(null);
// Movimentação é de apoio (some no celular); a unificação e o desfazer ficam.
const mergeColumns = [
  { id: "merge", header: "Unificação" },
  { id: "details", header: "Movimentação", meta: { supporting: true } },
  { id: "status", header: "Estado" },
  { id: "actions", header: "Ações" },
];

async function confirmUndo() {
  const row = confirming.value;
  if (!row) return;
  const ok = await undo(row.id);
  confirming.value = null;
  if (ok)
    useSonner.success(
      `Unificação desfeita: ${customerLabel(row.source_name, row.source_ref)} voltou a ser um cadastro separado.`,
    );
}
// Celular (abaixo de `sm`, README do kit "Barra do topo no celular" e "Toolbar no
// celular"): as ações da toolbar vão para o ⋯ da barra do topo e a leitura (frescor)
// desce para a faixa de texto abaixo da linha. Do `sm` para cima, tudo como está.
const phoneHeaderActions = computed(() => [
  { label: "Atualizar", icon: "i-lucide-refresh-cw", onSelect: () => void refresh() },
]);
</script>

<template>
  <main class="flex min-h-0 flex-1 flex-col">
    <OperatorPageHeader
      title="Unificações"
      :filters-wrap="false"
      :phone-actions="phoneHeaderActions"
      desk-only-filters
    >
      <template #lead>
        <NuxtButton
          to="/customers"
          icon="i-lucide-chevron-left"
          color="neutral"
          variant="ghost"
          square
          aria-label="Voltar para Clientes"
        />
      </template>
      <template #filters>
        <NuxtButton
          icon="i-lucide-refresh-cw"
          label="Atualizar"
          color="neutral"
          variant="outline"
          :loading="pending"
          @click="refresh()"
        />
      </template>
      <template #filters-end>
        <ReadFreshness
          inline
          :metadata="readMetadata"
          :failed="Boolean(error)"
        />
      </template>
    </OperatorPageHeader>

    <section class="min-h-0 flex-1 space-y-4 overflow-auto p-4 sm:p-6">
      <p v-if="merges" class="text-sm text-muted-foreground">
        Cada unificação pode ser desfeita por
        {{ merges.undo_window_hours }} horas. Pontos de fidelidade somados numa
        unificação não voltam com o desfazer.
      </p>
      <!-- O2: o próprio botão de desfazer, abaixo -->
      <NuxtAlert
        v-if="message"
        color="error"
        variant="subtle"
        icon="i-lucide-circle-alert"
        :description="message"
      />
      <OperatorTable
        :data="merges?.items ?? []"
        :columns="mergeColumns"
        :row-key="(row: MergeAuditRowProjection) => String(row.id)"
        :row-label="(row: MergeAuditRowProjection) => `a unificação de ${row.source_ref}`"
        :loading="pending"
        :error="Boolean(error)"
        what="as unificações"
        empty-icon="i-lucide-merge"
        empty-title="Nenhuma unificação até agora."
        caption="Histórico de unificações de clientes"
        data-merge-list
        retryable
        @retry="refresh()"
      >
        <template #merge-cell="{ row }">
          <div :data-merge-row="row.original.id">
            <span v-if="row.original.source_name" class="font-medium">{{
              row.original.source_name
            }}</span>
            <span
              class="font-mono text-xs"
              :class="row.original.source_name ? 'ms-1 text-muted-foreground' : ''"
              >{{ row.original.source_ref }}</span
            >
            <Icon
              name="lucide:arrow-right"
              class="mx-1 inline-block size-3.5 align-middle text-muted-foreground"
            />
            <NuxtLink
              :to="`/customers/${encodeURIComponent(row.original.target_ref)}`"
              class="font-medium hover:underline"
            >
              {{ row.original.target_name || row.original.target_ref }}
            </NuxtLink>
            <span
              v-if="row.original.target_name"
              class="ms-1 font-mono text-xs text-muted-foreground"
              >{{ row.original.target_ref }}</span
            >
          </div>
        </template>
        <template #details-cell="{ row }">
          <span class="block text-xs text-muted-foreground">
            {{ row.original.merged_at_display
            }}<template v-if="row.original.actor">
              · por {{ row.original.actor }}</template
            >
          </span>
          <span class="text-xs text-muted-foreground">{{
            row.original.moved_label
          }}</span>
        </template>
        <template #status-cell="{ row }">
          <span
            class="text-xs"
            :class="
              row.original.can_undo
                ? 'text-foreground'
                : 'text-muted-foreground'
            "
            >{{ row.original.undo_label }}</span
          >
        </template>
        <template #actions-cell="{ row }">
          <NuxtButton
            v-if="row.original.can_undo"
            type="button"
            label="Desfazer"
            color="neutral"
            variant="outline"
            :disabled="Boolean(busyId)"
            :data-merge-undo="row.original.id"
            @click="confirming = row.original"
          />
          <NuxtBadge
            v-else
            color="neutral"
            :label="row.original.status_label"
          />
        </template>
      </OperatorTable>
    </section>

    <NuxtModal
      :open="Boolean(confirming)"
      title="Desfazer a unificação?"
      :description="
        confirming
          ? undoDescription(confirming)
          : ''
      "
      @update:open="
        (open) => {
          if (!open && !busyId) confirming = null;
        }
      "
    >
      <template #footer>
        <NuxtButton
          type="button"
          label="Voltar"
          color="neutral"
          variant="outline"
          :disabled="Boolean(busyId)"
          @click="confirming = null"
        />
        <NuxtButton
          type="button"
          :label="busyId ? 'Desfazendo…' : 'Desfazer a unificação'"
          color="error"
          :loading="Boolean(busyId)"
          :disabled="Boolean(busyId)"
          data-merge-undo-confirm
          @click="confirmUndo"
        />
      </template>
    </NuxtModal>
  </main>
</template>
