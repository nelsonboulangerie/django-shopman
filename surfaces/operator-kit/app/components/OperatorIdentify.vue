<script setup lang="ts">
// IDENTIFICAR UMA PESSOA: crachá, ou escolher da lista e digitar o PIN.
//
// Este componente existe porque a mesma pergunta era feita em dois lugares por
// dois componentes diferentes: a tela de bloqueio (`OperatorLock`) e o diálogo
// de autorização do gerente (`OperatorManagerAuth`). Os dois desenhavam o mesmo
// seletor e o mesmo teclado — e só um sabia ler crachá.
//
// A consequência não era estética. Sangria e pedido de troco são a hora em que o
// gerente mais aparece no balcão, e era exatamente ali que o crachá no pescoço
// dele não servia para nada: só o login normal lia. Duplicar estrutura não custa
// código repetido, custa recurso que existe num lugar e falta no outro.
//
// O que MUDA entre os dois usos é a moldura (tela cheia × diálogo), quem pode
// aparecer, e o que acontece no sucesso. Nada disso é identificação, então nada
// disso mora aqui: o componente emite `pin` ou `badge` e quem chamou decide.
import { PIN_DIGITS, canSubmitPin } from "../presentation/operatorLock";
import { useIdentityCapture } from "../composables/useIdentityCapture";

/** O mínimo que serve para escolher alguém. `OperatorCard` e o gerente do PDV cabem. */
export interface IdentifiablePerson {
  username: string;
  name: string;
  /** Quantos dígitos o servidor diz que o PIN tem (4, #3223). Ausente ou `null`
   *  (troca pendente) vale o mesmo `PIN_DIGITS`: o PIN da casa é um só. */
  pin_digits?: number | null;
}

const props = withDefaults(
  defineProps<{
    people?: readonly IdentifiablePerson[];
    busy?: boolean;
    error?: string;
    /** Desliga o leitor (ex.: enquanto um formulário de texto está aberto). */
    badgeEnabled?: boolean;
    /** Pergunta acima da lista. */
    prompt?: string;
    /** Rótulo do voltar. "Trocar operador" / "Trocar gerente". */
    changeLabel?: string;
    /**
     * Lista vazia: ninguém para escolher. NUNCA vira campo de nome digitado.
     *
     * ⚠️ Existiu um campo de nome livre aqui, "porta de saída" da lista vazia
     * (19/08). Ele virou o caminho normal sem ninguém notar: no alpha a Joyce era
     * a única gerente com PIN, a lista tirava quem está operando, e todo
     * cancelamento do Gestor pedia o nome DIGITADO (dono, 28/10/2026: "erro
     * crasso, já tínhamos resolvido"). Nome digitado não abre porta nenhuma: o
     * servidor só aceita quem tem PIN e permissão, e esses estão na lista. Sem
     * ninguém nela, o que resta é o crachá, e a tela diz isso.
     */
    emptyTitle?: string;
    emptyDescription?: string;
  }>(),
  {
    people: () => [],
    badgeEnabled: true,
    prompt: "Quem está operando?",
    changeLabel: "Trocar operador",
    emptyTitle: "Ninguém para escolher",
    emptyDescription: "",
  },
);

const emit = defineEmits<{
  pin: [{ person: IdentifiablePerson | null; username: string; pin: string }];
  badge: [string];
  /** Quem está escolhido agora (`null` ao voltar à lista). A trava precisa saber
   *  ANTES do PIN: o "Trocar meu PIN" é da pessoa escolhida, e sem este aviso a
   *  trava só descobria quem era no primeiro PIN digitado (beta 05/11, CEN-02 e
   *  PDV-03: o botão não fazia nada, e depois trocava o PIN de outra pessoa). */
  pick: [IdentifiablePerson | null];
}>();

const picked = ref<IdentifiablePerson | null>(null);
watch(picked, (person) => emit("pick", person));

const hasList = computed(() => props.people.length > 0);
const username = computed(() => picked.value?.username ?? "");
// O PIN só faz sentido depois de escolher DE QUEM é.
const showPad = computed(() => picked.value !== null);
const canSubmit = computed(() =>
  canSubmitPin(username.value || null, pin.value),
);

// UM caminho de captura para tudo: crachá, teclado físico e botões do pad
// alimentam o mesmo buffer, na hora — dígito nenhum se perde por cadência, e a
// decisão crachá×PIN fica para o Enter (`resolveEnter`). O crachá vale em
// QUALQUER momento desta tela, sem depender de onde está o foco — quem captura
// é o documento; tocar num nome ou no pad não cega o leitor. `busy` nunca
// bloqueia a DIGITAÇÃO (bloquear submissão não pode custar dígito): ele só
// segura o Enter-submete e a resolução de crachá (autorizar duas vezes pelo
// mesmo gesto).
// A moldura modal em volta (overlay da trava ou diálogo): campo de texto dela é
// do dono (o motivo do cancelamento, o nome livre); o que ficou focado FORA dela
// (a busca do PDV atrás do overlay) não recebe as teclas. Ver `useIdentityCapture`.
const root = ref<HTMLElement | null>(null);
const frame = () =>
  root.value?.closest("[data-operator-lock], [role='dialog']") ?? root.value;

const { pin, pressDigit, backspace, clear } = useIdentityCapture({
  frame,
  padVisible: () => showPad.value,
  badgeEnabled: () => props.badgeEnabled !== false && !props.busy,
  canSubmitEnter: () => canSubmit.value && !props.busy,
  onBadge: (token) => emit("badge", token),
  onSubmit: () => submit(),
  // O PIN tem 4 fixos para todo mundo: completo, ele se envia sozinho.
  autoSubmitAt: () => PIN_DIGITS,
});

// Escolher quem é: toque, clique, ou setas e Enter. NUNCA o número: a lista já foi
// numerada ("2" escolhia o segundo), e quem digitava o PIN direto, sem escolher o
// nome, caía no teclado do primeiro da lista sem perceber (dono, 21/12/2026: "no
// PDV, ficou só a Fran"). As setas só movem o foco; o Enter é o do botão focado.
function moveFocus(event: KeyboardEvent) {
  const step = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[event.key];
  if (!step || picked.value || !hasList.value || event.ctrlKey || event.metaKey || event.altKey) return;
  // Só a seta de quem está na lista (ou na moldura, ou em lugar nenhum): a seta num
  // campo do diálogo (o motivo do cancelamento) é do campo.
  const target = event.target instanceof Node ? event.target : null;
  if (target && target !== document.body && target !== frame() && !root.value?.contains(target)) return;
  const buttons = [...(root.value?.querySelectorAll<HTMLElement>("[data-operator-identify-person]") ?? [])];
  if (!buttons.length) return;
  const at = buttons.indexOf(document.activeElement as HTMLElement);
  const next = at < 0 ? (step > 0 ? 0 : buttons.length - 1) : (at + step + buttons.length) % buttons.length;
  event.preventDefault();
  buttons[next]!.focus();
}
onMounted(() => document.addEventListener("keydown", moveFocus));
onBeforeUnmount(() => document.removeEventListener("keydown", moveFocus));

// Recusa apaga só o PIN: quem foi escolhido continua escolhido, senão a pessoa
// reescolheria o próprio nome a cada dedo errado no teclado.
watch(
  () => props.error,
  (e) => {
    if (e) clear();
  },
);

// A recusa está à vista no teclado até a pessoa voltar a digitar (o teclado
// dispensa o aviso no primeiro dígito). Enquanto está, ela ocupa o lugar da dica
// do crachá: com as duas, a trava passava da tela do celular (pin-erro em
// 375x548, matriz `operator-lock.spec.ts`), e quem acabou de errar precisa ler o
// erro. A dica volta com o próximo dígito.
const errorShowing = ref(Boolean(props.error));
watch(
  () => props.error,
  (e) => {
    errorShowing.value = Boolean(e);
  },
);
watch(
  () => pin.value.length,
  (length) => {
    if (length > 0) errorShowing.value = false;
  },
);

function pick(person: IdentifiablePerson) {
  picked.value = person;
  clear();
}

function unpick() {
  picked.value = null;
  clear();
}

function submit() {
  if (!canSubmit.value || props.busy) return;
  emit("pin", {
    person: picked.value,
    username: username.value,
    pin: pin.value,
  });
}

/** Para o pai limpar entre aberturas sem conhecer o estado interno. */
function reset(keepPicked = false) {
  clear();
  if (keepPicked) return;
  picked.value = null;
}

defineExpose({ reset });
</script>

<template>
  <div ref="root" class="grid w-full gap-4 [@media(max-height:43.75rem)]:gap-3">
    <!-- Escolher quem é -->
    <template v-if="hasList && !picked">
      <p class="text-center text-sm text-muted-foreground">{{ prompt }}</p>
      <div class="grid grid-cols-2 gap-2" role="group" :aria-label="prompt">
        <!-- Alvo de dedo (`xl`), todos da MESMA altura (dono, 10/10/2026: irmãos
             nunca com alturas diferentes): o nome reserva duas linhas e o que
             passar de duas corta com reticências, com o nome inteiro na dica e no
             nome acessível. É lista: o número e o nome começam à esquerda
             (`justify-start`, a exceção declarada do botão centrado). -->
        <NuxtButton
          v-for="person in people"
          :key="person.username"
          block
          color="neutral"
          variant="outline"
          size="xl"
          class="h-auto justify-start py-2"
          :title="person.name"
          :aria-label="person.name"
          data-operator-identify-person
          @click="pick(person)"
        >
          <span class="grid h-[2lh] min-w-0 items-center text-start">
            <span class="line-clamp-2 [overflow-wrap:anywhere]">{{ person.name }}</span>
          </span>
        </NuxtButton>
      </div>
      <!-- Uma linha só, o gesto de cada dispositivo (beta 05/11, CEN-12). -->
      <p class="text-center text-xs text-muted-foreground" data-operator-identify-hint>
        <span class="pointer-fine:hidden">Toque</span><span class="hidden pointer-fine:inline">Clique</span>
        no seu nome para digitar o PIN{{ badgeEnabled !== false ? ", ou passe o crachá" : "" }}.
      </p>
      <!-- O2: o próprio formulário (tentar a identificação de novo) -->
      <NuxtAlert
        v-if="error && !showPad"
        color="error"
        variant="subtle"
        :title="error"
      />
    </template>

    <!-- Ninguém na lista: diz por quê e deixa o crachá valendo. -->
    <template v-if="!hasList">
      <NuxtEmpty
        variant="soft"
        icon="i-lucide-user-x"
        :title="emptyTitle"
        :description="emptyDescription || undefined"
        data-operator-identify-empty
      />
      <p
        v-if="badgeEnabled !== false"
        class="text-center text-xs text-muted-foreground"
      >
        Passe o crachá no leitor.
      </p>
      <!-- O2: o próprio formulário (tentar a identificação de novo) -->
      <NuxtAlert v-if="error" color="error" variant="subtle" :title="error" />
    </template>

    <!-- PIN -->
    <template v-if="showPad">
      <!-- Quem foi escolhido, no centro, e o voltar logo abaixo do nome: o
           gesto fica junto da coisa que ele troca. -->
      <div v-if="picked" class="grid justify-items-center gap-1">
        <p class="text-base font-semibold" data-operator-identify-picked>
          {{ picked.name }}
        </p>
        <NuxtButton
          color="neutral"
          variant="ghost"
          icon="i-lucide-chevron-left"
          :label="changeLabel"
          @click="unpick"
        />
      </div>

      <OperatorPinPad
        :pin="pin"
        :error="error"
        :can-submit="canSubmit"
        :busy="busy"
        @digit="pressDigit"
        @backspace="backspace"
        @submit="submit"
      />

      <!-- O crachá segue valendo aqui: a frase existe para o operador saber que
           não precisa terminar de digitar se estiver com ele no pescoço. -->
      <p
        v-if="badgeEnabled !== false && !errorShowing"
        class="text-center text-xs text-muted-foreground"
        data-operator-identify-badge-hint
      >
        Ou passe o crachá no leitor.
      </p>

      <slot name="footer" />
    </template>
  </div>
</template>
