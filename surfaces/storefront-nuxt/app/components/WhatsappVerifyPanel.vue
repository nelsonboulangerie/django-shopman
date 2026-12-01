<script setup lang="ts">
import { phoneDisplay } from '~/utils/authPhone'
import type { WhatsappStartStatus } from '~/composables/useWhatsappVerify'
import type { WhatsappReturnState } from '~/composables/useWhatsappReturn'

// Painel APRESENTACIONAL do login pelo WhatsApp. Duas fases, e cada uma responde a
// uma queixa dos testadores:
//
// 1. ANTES do toque — "pra que eu tenho que fazer isso?" e "o que eu tenho que
//    fazer?". O porquê vem primeiro (é por lá que a casa avisa do pedido), depois os
//    três passos, depois UM botão. Não há nada competindo com ele.
// 2. DEPOIS do toque — a tela espera a mensagem. Quando ela chega, a aba entra sozinha
//    (useWhatsappReturn), então o terceiro passo é só voltar. O envio manual mora aqui,
//    como plano B de quem viu o WhatsApp não abrir — não na primeira tela, onde era
//    uma segunda coisa a entender antes da primeira.
//
// Copy vem por props (configurável no Admin via OMOTENASHI_DEFAULTS).
const props = withDefaults(defineProps<{
  deepLink?: string
  appLink?: string
  code?: string
  message?: string
  waNumber?: string
  status?: WhatsappStartStatus
  waiting?: boolean
  returnState?: WhatsappReturnState
  checking?: boolean
  notArrived?: boolean
  awaitingRelease?: boolean
  helpHref?: string
  why?: string
  steps?: string[]
  ctaLabel?: string
  waitingTitle?: string
  waitingMessage?: string
  arrivedTitle?: string
  arrivedMessage?: string
  manualTitle?: string
  manualIntro?: string
}>(), {
  deepLink: '',
  appLink: '',
  code: '',
  message: '',
  waNumber: '',
  status: 'idle',
  waiting: false,
  returnState: 'idle',
  checking: false,
  notArrived: false,
  awaitingRelease: false,
  helpHref: '/faq',
  why: '',
  steps: () => [],
  ctaLabel: 'Abrir o WhatsApp',
  waitingTitle: 'Mensagem enviada?',
  waitingMessage: 'Volte para esta tela. Estamos conferindo e vamos entrar automaticamente.',
  arrivedTitle: 'Sua mensagem chegou',
  arrivedMessage: 'Agora, na resposta do WhatsApp, toque no botão de liberar. Esta tela entra logo depois.',
  manualTitle: 'O WhatsApp não abriu?',
  manualIntro: 'Mande a mensagem abaixo para {phone} no WhatsApp.'
})

// `used`: a tela começa a esperar quando a pessoa sai para o WhatsApp. Mantém o mesmo
// código/mensagem: ele só é consumido quando o backend recebe a mensagem, não no toque.
const emit = defineEmits<{ regenerate: [], used: [], check: [], useSms: [] }>()

const codeCopied = ref(false)
const isStarting = computed(() => props.status === 'idle' || props.status === 'loading')
const canOpenWhatsApp = computed(() => !!props.deepLink)
// No celular o botão abre o APP (`whatsapp://`), na mesma aba: o `wa.me` com
// `target=_blank` abria outra aba (no app instalado, uma folha do Safari por cima da loja),
// e era ELA que aparecia na volta do WhatsApp, com esta tela, a que entra sozinha,
// escondida atrás (DEV-2026-120). No computador segue o `wa.me` numa aba nova.
const openHref = computed(() => props.appLink || props.deepLink || undefined)
const openTarget = computed(() => props.appLink ? undefined : '_blank')
const ctaText = computed(() => canOpenWhatsApp.value ? props.ctaLabel : 'Gerando link')
const isWaiting = computed(() => props.waiting || ['waiting', 'slow', 'offline-or-error'].includes(props.returnState))
// A mensagem chegou e falta o toque em "Liberar o Chrome" (só no computador): a tela diz
// o que é verdade e o que falta, em vez de "ainda não chegou" (#3271). Vem antes da
// demora, que seria meia verdade; a falha de rede vem antes de tudo, porque a última
// conferência não respondeu.
const waitingView = computed(() => {
  if (props.returnState === 'offline-or-error') {
    return {
      icon: 'lucide:wifi-off',
      title: 'Não consegui conferir agora',
      message: 'Confira sua internet. Sua mensagem e sua sacola continuam guardadas.',
      spin: false
    }
  }
  if (props.awaitingRelease) {
    return { icon: 'lucide:message-circle-check', title: props.arrivedTitle, message: props.arrivedMessage, spin: false }
  }
  if (props.returnState === 'slow') {
    return {
      icon: 'lucide:clock-3',
      title: 'Está demorando mais que o normal',
      message: 'Não precisa enviar outra mensagem. Vamos continuar conferindo por aqui.',
      spin: false
    }
  }
  return { icon: 'lucide:loader-circle', title: props.waitingTitle, message: props.waitingMessage, spin: props.returnState === 'waiting' }
})
const arrived = computed(() => props.awaitingRelease && props.returnState !== 'offline-or-error')
const checkLabel = computed(() => arrived.value ? 'Já liberei. Conferir agora' : 'Já enviei. Conferir agora')
const manualMessage = computed(() => props.message || (props.code ? `#menu ${props.code}` : ''))
// A frase quebra a linha onde precisar, mas a referência NB-… não se parte no hífen:
// "NB-" numa linha e o resto na outra confunde quem copia à mão (#3271).
const manualMessageParts = computed(() => manualMessage.value
  .split(/(NB-[A-Za-z0-9]+)/)
  .filter(Boolean)
  .map(text => ({ text, isRef: /^NB-[A-Za-z0-9]+$/.test(text) })))
// 554333231997 → "(43) 3323-1997"; chat "cru" (sem mensagem) para o envio manual.
const waNumberDisplay = computed(() => props.waNumber ? phoneDisplay(`+${props.waNumber}`) : '')
const chatLink = computed(() => props.waNumber ? `https://wa.me/${props.waNumber}` : '')
// `{phone}` marca onde o número entra na frase (a copy é editável no Admin).
// Sem o marcador, o número vai para o fim — nunca some da instrução.
const manualIntroParts = computed(() => {
  const [before = '', ...rest] = props.manualIntro.split('{phone}')
  if (rest.length) return { before, after: rest.join('') }
  return { before: `${before.trimEnd()} `, after: '.' }
})

async function copyMessage () {
  if (!import.meta.client || !manualMessage.value) return
  try {
    await navigator.clipboard.writeText(manualMessage.value)
    codeCopied.value = true
    useSonner.success('Mensagem copiada. Envie no nosso WhatsApp.')
    setTimeout(() => { codeCopied.value = false }, 2500)
  } catch {
    // Clipboard indisponível: a mensagem continua visível para digitar — mas quem tocou
    // em "Copiar" e não viu nada acontecer conclui que o botão está quebrado.
    useSonner.info('Seu navegador não deixou copiar. A mensagem está aí em cima para você digitar.')
  }
}
</script>

<template>
  <section class="shop-stack-block" data-login-whatsapp aria-live="polite">
    <div v-if="status === 'unavailable'" class="rounded-lg border bg-card p-4 shop-stack-block" data-login-whatsapp-unavailable>
      <UiAlert variant="warning" icon="lucide:message-circle-off">
        <UiAlertTitle>O WhatsApp da loja não está disponível agora</UiAlertTitle>
        <UiAlertDescription>Você ainda pode entrar por SMS. Se precisar, a gente mostra como falar com a loja.</UiAlertDescription>
      </UiAlert>
      <UiButton type="button" size="lg" icon="lucide:smartphone" class="w-full justify-center" @click="emit('useSms')">
        Receber código por SMS
      </UiButton>
      <UiButton :to="helpHref" variant="link" size="sm" icon="lucide:circle-help" class="mx-auto">
        Preciso de ajuda
      </UiButton>
    </div>

    <template v-else-if="status === 'error'">
      <div class="rounded-lg border bg-card p-4 shop-stack-block">
        <UiAlert variant="destructive">
          <UiAlertTitle>Não consegui gerar seu link agora</UiAlertTitle>
          <UiAlertDescription>Tente novamente ou use o SMS.</UiAlertDescription>
        </UiAlert>
        <UiButton type="button" size="lg" icon="lucide:rotate-cw" class="w-full justify-center" @click="emit('regenerate')">
          Tentar de novo
        </UiButton>
      </div>
    </template>

    <div v-else-if="returnState === 'expired'" class="rounded-lg border bg-card p-4 shop-stack-block" data-login-whatsapp-expired>
      <UiAlert variant="warning" icon="lucide:clock-alert">
        <UiAlertTitle>Essa tentativa expirou</UiAlertTitle>
        <UiAlertDescription>Por segurança, a mensagem vale por 10 minutos. Gere uma nova ou entre por SMS.</UiAlertDescription>
      </UiAlert>
      <UiButton type="button" size="lg" icon="lucide:rotate-cw" class="w-full justify-center" @click="emit('regenerate')">
        Gerar nova mensagem
      </UiButton>
      <UiButton type="button" variant="link" size="sm" icon="lucide:smartphone" class="mx-auto" @click="emit('useSms')">
        Receber código por SMS
      </UiButton>
    </div>

    <!-- Fase 1: o porquê, os passos, um botão. -->
    <div
      v-else-if="!isWaiting"
      class="rounded-lg border bg-card p-4 shop-stack-block"
      data-login-whatsapp-open
      :aria-busy="isStarting && !canOpenWhatsApp"
    >
      <p v-if="why" class="shop-body text-balance" data-login-whatsapp-why>{{ why }}</p>
      <ol v-if="steps.length" class="shop-stack-micro" data-login-whatsapp-steps>
        <li v-for="(step, index) in steps" :key="index" class="flex items-start gap-3">
          <span
            class="flex size-6 shrink-0 items-center justify-center rounded-full bg-foreground text-xs font-semibold text-background tabular-nums"
            aria-hidden="true"
          >{{ index + 1 }}</span>
          <span class="shop-body pt-0.5">{{ step }}</span>
        </li>
      </ol>
      <UiButton
        :href="openHref"
        :target="openTarget"
        rel="noopener"
        size="lg"
        icon="lucide:message-circle"
        class="w-full justify-center"
        :loading="isStarting && !canOpenWhatsApp"
        :disabled="!canOpenWhatsApp"
        @click="emit('used')"
      >
        {{ ctaText }}
      </UiButton>
    </div>

    <!-- Fase 2: esperando a mensagem. O plano B aparece só aqui. -->
    <div v-else class="rounded-lg border bg-card p-4 shop-stack-block" data-login-whatsapp-waiting>
      <div class="flex items-start gap-3">
        <Icon
          :name="waitingView.icon"
          :size="22"
          :class="['mt-0.5 shrink-0', arrived ? 'text-foreground' : 'text-muted-foreground', waitingView.spin ? 'animate-spin' : '']"
          aria-hidden="true"
        />
        <div class="min-w-0" :data-login-whatsapp-arrived="arrived ? '' : undefined">
          <p class="shop-item-title font-semibold">{{ waitingView.title }}</p>
          <p :class="['mt-1', arrived ? 'shop-body' : 'shop-muted']">{{ waitingView.message }}</p>
        </div>
      </div>

      <UiButton
        type="button"
        variant="outline"
        size="lg"
        icon="lucide:refresh-cw"
        class="w-full justify-center"
        :loading="checking"
        data-login-whatsapp-check
        @click="emit('check')"
      >
        {{ checkLabel }}
      </UiButton>
      <!-- A resposta ao toque: conferiu e a mensagem ainda não chegou. Sem isto o botão
           só girava e voltava igual (beta 05/11). -->
      <p
        v-if="notArrived && !arrived && !checking && returnState !== 'offline-or-error'"
        class="shop-meta text-center"
        role="status"
        data-login-whatsapp-not-arrived
      >
        Conferimos agora e sua mensagem ainda não chegou. Se você já enviou, espere alguns segundos: seguimos conferindo por aqui.
      </p>

      <!-- O plano B é para quem viu o WhatsApp não abrir. Com a mensagem já recebida, ele
           seria uma segunda coisa a entender no lugar do toque que falta. -->
      <div v-if="manualMessage && !arrived" class="shop-surface-faubourg rounded-md border p-4 shop-stack-micro" data-login-whatsapp-manual>
        <p v-if="manualTitle" class="shop-body font-semibold" data-login-whatsapp-manual-title>{{ manualTitle }}</p>
        <p class="shop-meta" data-login-whatsapp-manual-intro>
          {{ manualIntroParts.before }}<span v-if="waNumberDisplay" class="whitespace-nowrap font-semibold text-foreground">{{ waNumberDisplay }}</span>{{ manualIntroParts.after }}
        </p>
        <!-- `bg-card`, não `bg-background`: sobre o Faubourg o canvas creme some. -->
        <!-- A mensagem é uma frase inteira, e a referência NB-… fica no fim: ela QUEBRA a
             linha, nunca se corta. Quem digita à mão precisa ler tudo (#3271). -->
        <div class="flex items-start gap-2 rounded-md border bg-card py-1 pr-1 pl-3">
          <span class="min-w-0 flex-1 self-center py-2 font-mono text-base break-words text-foreground" data-login-whatsapp-manual-message><template v-for="(part, index) in manualMessageParts" :key="index"><span v-if="part.isRef" class="whitespace-nowrap" data-login-whatsapp-manual-ref>{{ part.text }}</span><template v-else>{{ part.text }}</template></template></span>
          <UiButton
            type="button"
            variant="ghost"
            size="icon-lg"
            :icon="codeCopied ? 'lucide:check' : 'lucide:copy'"
            :aria-label="codeCopied ? 'Mensagem copiada' : 'Copiar mensagem'"
            @click="copyMessage"
          />
        </div>
        <div class="flex flex-wrap items-center gap-x-4">
          <UiButton
            :href="openHref"
            :target="openTarget"
            rel="noopener"
            variant="link"
            size="sm"
            icon="lucide:message-circle"
            class="justify-start px-0"
            :disabled="!canOpenWhatsApp"
            data-login-whatsapp-reopen
            @click="emit('used')"
          >
            Abrir de novo
          </UiButton>
          <UiButton
            :href="chatLink || undefined"
            target="_blank"
            rel="noopener"
            variant="link"
            size="sm"
            icon="lucide:external-link"
            class="justify-start px-0"
            :disabled="!chatLink"
          >
            Abrir a conversa vazia
          </UiButton>
        </div>
      </div>
    </div>
  </section>
</template>
