<script setup lang="ts">
// Autorização do gerente (spec §1.4/§3): a tela focada que sobe quando a review
// exige `requires_manager_approval`.
//
// ⚠️ A identificação NÃO mora aqui. Crachá, lista e teclado de PIN vêm do
// `OperatorIdentify` do operator-kit — a MESMA peça que a tela de bloqueio usa.
//
// Antes eram dois componentes desenhando o mesmo seletor e o mesmo teclado, e o
// custo não era código repetido: era que só um deles sabia ler crachá. Sangria e
// pedido de troco são a hora em que o gerente mais aparece no balcão, e era
// exatamente ali que o crachá no pescoço dele não servia para nada.
//
// O gerente é ESCOLHIDO NUMA LISTA, não digitado. O nome nunca foi decoração: o
// servidor resolve o usuário por `username`, confere `cashman.adjust_shift` e
// valida contra a credencial daquela pessoa. Nome errado grava a assinatura
// errada em `Entry.approved_by` — justamente a segunda assinatura que a sangria
// existe para ter.
//
// ⚠️ Lista vazia NÃO vira campo de nome digitado. Ele existiu como "porta de
// saída" e virou o caminho normal (ver `OperatorIdentify`, `emptyTitle`). Sem
// gerente com PIN, a tela diz isso e o crachá continua valendo. O gerente que
// está operando aparece na lista (em primeiro) e assina com o próprio PIN.
//
// ⚠️ Toda autorização de gerente da suíte passa por ESTE componente. Quem precisa
// de contexto do ato (o motivo do cancelamento, o prazo) usa o slot `context`,
// nunca uma moldura própria em volta do `OperatorIdentify` — a trava em
// `operator-kit/tests/guardrails.managerAuth.test.ts` reprova.
import type { HouseAccountLimitInput, ManagerAction } from "../presentation/managerAuth";
import {
  managerAuthReason,
  managerAuthTitle,
} from "../presentation/managerAuth";
import type { ManagerOption } from "../types/manager";

const props = defineProps<{
  open: boolean;
  /**
   * O operador que CONTINUA depois da assinatura.
   *
   * ⚠️ É a linha que separa autorizar de logar, e é texto — não cor. As duas
   * telas pedem PIN num teclado igual, e o operador pode ler "digite o PIN"
   * como "sua sessão vai trocar". Não vai: `validate_manager_override` resolve o
   * gerente, confere a permissão e o PIN e devolve o objeto —
   * nunca chama `login()`. Dizer isso na tela é mais barato que consertar a
   * confusão depois, e vale para qualquer autorização (desconto, sangria,
   * destrave), não só a da gaveta.
   */
  operatorName?: string;
  /** O ato que está sendo autorizado. A copy inteira sai daqui — ver `managerAuth`. */
  action?: ManagerAction;
  thresholdQ?: number;
  /** O desconto manual da venda, que o gerente assina (motivo `discount_over_threshold`). */
  discountQ?: number | null;
  /** O valor que o gerente assina, em centavos (sangria, troco, devolução, estorno). */
  amountQ?: number | null;
  /** O complemento do ato (o motivo da sangria, as ordens abertas). */
  detail?: string;
  /** Códigos vindos da review (`approval_reasons`) — dizem POR QUE o gerente foi chamado. */
  reasons?: string[];
  /** Conta na casa acima do limite (`review.house_account_limit`): o diálogo diz saldo, limite e quanto passa. */
  houseAccountLimit?: HouseAccountLimitInput | null;
  /** Quem pode assinar (`POSProjection.managers`). Vazio mostra que não há outro gerente. */
  managers?: ManagerOption[];
  busy?: boolean;
  /**
   * O que acontece enquanto `busy`, quando a espera é longa por um motivo que
   * o gerente não vê (o estorno no cartão vai ao gateway dentro do pedido).
   * Sem isto, eram seis segundos de spinner mudo no botão (beta 06/11, F12).
   */
  busyText?: string;
  error?: string;
}>();

const emit = defineEmits<{
  "update:open": [boolean];
  /** PIN: `(username, pin)`. Crachá: `(  "", "", token)`. Ver `authorizePayload`. */
  authorize: [string, string];
  authorizeBadge: [string];
}>();

const identify = ref<{ reset: (keepPicked?: boolean) => void } | null>(null);

const managers = computed(() => props.managers ?? []);
const reason = computed(() =>
  managerAuthReason({
    action: props.action,
    amountQ: props.amountQ,
    detail: props.detail,
    reasons: props.reasons,
    thresholdQ: props.thresholdQ,
    discountQ: props.discountQ,
    houseAccountLimit: props.houseAccountLimit,
  }),
);
const title = computed(() => managerAuthTitle(props.action));

// Campos limpos a cada abertura. Quando o servidor recusa, some só o PIN: quem
// foi escolhido continua escolhido, senão o gerente reescolheria o próprio nome
// a cada erro de digitação.
watch(
  () => props.open,
  (open) => {
    if (!open) return;
    identify.value?.reset(Boolean(props.error));
  },
);

// A prop oficial `content` do Modal repassa ao DialogContent do reka; o tipo dela só
// lista as props do reka, não atributos `data-*`, que chegam ao elemento como attrs
// (o PDV prova: `sessionIndex.layout.test.ts`, "o PIN do gerente sobe POR CIMA").
const dialogContent = { "data-drawer-manager-auth": "" } as Record<string, string>;

// A assinatura sobe na camada das sobreposições. O `NuxtModal` não declara camada, e o
// diálogo que pede a assinatura pode ser um `UiDialog` (a trava da gaveta e a revisão
// da encomenda, no PDV), que declara: a assinatura nascia por baixo dele, borrada e sem
// toque (ensaio de 27/12/2026, DEV-2026-1750). No empate, vale a ordem em que se monta.
const layer = { overlay: "z-[var(--op-layer-overlay)]", content: "z-[var(--op-layer-overlay)]" };

function onPin(payload: { username: string; pin: string }) {
  if (props.busy || !payload.username || !payload.pin) return;
  emit("authorize", payload.username, payload.pin);
}

function onBadge(token: string) {
  if (props.busy) return;
  emit("authorizeBadge", token);
}
</script>

<template>
  <!-- `data-drawer-manager-auth` mora no DialogContent (prop oficial `content`),
       onde está o `data-state`: a trava da gaveta do PDV (`PosDrawerLockDialog`)
       procura `[data-drawer-manager-auth][data-state="open"]` para não roubar o Esc
       desta tela. Numa div interna o seletor nunca casava.
       Camada 3, cromática: a borda de aviso (`class` oficial do Modal, que vai para o
       conteúdo) é a mais fraca das três e nunca anda sozinha. Quem carrega o sentido
       é o texto (camada 1) e o modal com a venda visível atrás (camada 2).
       Largura do diálogo = a do teclado do PIN (`sm:max-w-sm`): o aviso, a lista,
       o campo e as teclas batem borda com borda, sem tecla esticada. -->
  <NuxtModal
    :open="open"
    :title="title"
    :description="reason"
    :content="dialogContent"
    :ui="layer"
    class="border border-warning/50 sm:max-w-sm"
    @update:open="(value: boolean) => emit('update:open', value)"
  >
    <template #body>
      <div class="grid gap-4">
        <!-- O2: o próprio PIN do gerente, logo abaixo -->
        <NuxtAlert
          v-if="operatorName"
          color="warning"
          variant="subtle"
          icon="i-lucide-shield-check"
          :title="`Você continua como ${operatorName}.`"
        />
        <slot name="context" />
        <p
          v-if="busy && busyText"
          class="flex items-center gap-2 text-sm text-muted-foreground"
          role="status"
          aria-live="polite"
          data-manager-auth-busy
        >
          <Icon name="lucide:loader-circle" class="size-4 shrink-0 animate-spin" />
          {{ busyText }}
        </p>
        <OperatorIdentify
          ref="identify"
          :people="managers"
          :busy="busy"
          :error="error"
          :badge-enabled="open"
          empty-title="Nenhum gerente com PIN"
          empty-description="Cadastre o PIN de um gerente no Admin, ou chame um gerente com crachá."
          prompt="Quem autoriza?"
          change-label="Trocar gerente"
          @pin="onPin"
          @badge="onBadge"
        />
      </div>
    </template>
  </NuxtModal>
</template>
