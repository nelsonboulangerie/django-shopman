<script setup lang="ts">
// Tem mais abaixo — a dica de que ainda há conteúdo, e onde ela flutua.
//
// Some sozinha quando o fim do conteúdo aparece. Vive acima do que flutua na
// base (card de ação, barra), lendo o mesmo `data-focus-obstruction` que o
// próximo foco usa para saber o que está mesmo à vista.
//
// O CHEVRON LEVA ATÉ O FIM. Era decorativa e sem captura de clique; virou
// botão por decisão do Pablo, porque a dica já parecia tocável e não era —
// quem tentava não recebia nada, que é pior do que não convidar. O alvo
// interativo é SÓ o chevron (`pointer-events-auto` nele; o degradê continua
// inerte, senão ele engoliria o toque na faixa inteira da tela).
//
// O QUE A IMPEDE DE SE LER COMO BOTÃO GORDO É A TRANSLUCIDEZ, NÃO O TAMANHO.
// Fundo sólido com sombra vira chip clicável em qualquer medida; com o fundo a
// 33% e sem sombra, o que sobra é o CHEVRON, e o círculo só o separa do
// conteúdo. Por isso ela pôde crescer: 28 (a versão antiga, inline no
// bottom-sheet) passava despercebida, e o tamanho deixou de ser o que a define.
// Está em 48 por decisão do Pablo — é o alvo de toque, e mesmo assim não se lê
// como controle pesado. O anel fica bem fraco para garantir a borda sobre fundo
// escuro (KDS). Comparado em 375x667.
//
// ⚠️ Sobre o DEGRADÊ a translucidez rende pouco, porque ele já lava o fundo
// para a cor da página — fundo translúcido sobre a mesma cor parece opaco. Ela
// trabalha nas bordas e onde o conteúdo atrás tem contraste — um cartão, uma
// foto, um bloco escuro. Está em 33% por decisão do Pablo.
//
// ⚠️ A SETA NUNCA SENTA SOBRE TEXTO. A lavagem é sólida na faixa da pílula (folga
// + chevron, 60px) e só dissolve acima dela: com a lavagem toda em degradê, a
// linha "Quando · A partir das 15h" do checkout aparecia legível ATRÁS do chevron
// (OC-33 B1, capturas de 24/11; o main tinha o mesmo defeito).
//
// ⚠️ O DEGRADÊ ENCOSTA NO OBSTÁCULO. A folga de 12px é do chevron e mora no
// recuo interno (`pb-3`), não no posicionamento: enquanto ela empurrava a dica
// inteira para cima, sobrava uma faixa de conteúdo cru entre a lavagem e o card
// suspenso — visível e feia no checkout da loja. A pílula fica exatamente onde
// estava; só o degradê desceu.
//
// ⚠️ A DICA MEDE EM PX, NÃO EM REM (#3608, DEV-2026-263). Ela é moldura, não
// texto: com a fonte a 200 %, em rem ela dobrava (chevron de 96, degradê de 160)
// e, na folha "Revise seu pedido", cobria a parte que rola inteira (134 px) e o
// preço embaixo dela. Em px fica nos 48 da decisão com qualquer fonte.
import { HINT_GAP, hintMotionClass, hintScrollBehavior } from '~/presentation/moreBelow'

// Dentro de uma caixa que rola (o corpo da folha, #2414), a dica mora na própria
// caixa: grudada na base dela (`sticky`), sem teleporte, e o degradê desbota para
// a cor da caixa, não da página.
// `contained` decide o modo e não muda depois: o `container` chega só depois de a
// caixa montar (a ref nasce vazia), e a decisão não pode esperar por ele.
const props = withDefaults(defineProps<{
  contained?: boolean
  container?: HTMLElement | null
  fadeFrom?: string
}>(), { contained: false, container: null, fadeFrom: 'from-background' })
const { sentinel, visible, offset, scrollToEnd } = useMoreBelow(
  props.contained ? { container: () => props.container } : {}
)

// Menos movimento: a dica fica PARADA, não some. A informação é a mesma.
const reducedMotion = ref(false)
onMounted(() => {
  if (typeof window.matchMedia !== 'function') return
  const consulta = window.matchMedia('(prefers-reduced-motion: reduce)')
  reducedMotion.value = consulta.matches
  useEventListener(consulta, 'change', event => { reducedMotion.value = (event as MediaQueryListEvent).matches })
})
const motionClass = computed(() => hintMotionClass(reducedMotion.value))

function irAteOFim() {
  scrollToEnd(hintScrollBehavior(reducedMotion.value))
}
</script>

<template>
  <!-- O sentinela nasce AQUI, no fim do conteúdo: é a posição dele que responde
       "já cheguei ao fim?", e é para ele que o toque na dica leva. A margem de
       rolagem pela borda de baixo é o que faz o fim parar ACIMA do que flutua,
       em vez de atrás dele — o mesmo truque do `scroll-margin-top` do próximo
       foco, do outro lado da tela. A dica é teleportada para fora, para não
       herdar recorte nem contexto de empilhamento de quem a chamou. -->
  <span
    ref="sentinel"
    aria-hidden="true"
    class="block h-px w-full"
    :style="{ scrollMarginBottom: `${offset}px` }"
    data-more-below-sentinel
  />
  <!-- Na caixa: altura zero e `sticky` na base, para a dica ficar na borda de baixo
       da área à vista enquanto o conteúdo rola, sem somar altura ao fim dele. -->
  <div v-if="contained" class="pointer-events-none sticky bottom-0 z-10 h-0" data-more-below-contained>
    <Transition
      enter-active-class="transition-opacity duration-300"
      leave-active-class="transition-opacity duration-200"
      enter-from-class="opacity-0"
      leave-to-class="opacity-0"
    >
      <div v-if="visible" class="absolute inset-x-0 bottom-0" data-more-below>
        <div class="absolute inset-x-0 bottom-0 h-[80px] bg-gradient-to-t from-75% to-transparent" :class="fadeFrom" aria-hidden="true" data-more-below-wash />
        <div class="relative flex justify-center" :style="{ paddingBottom: `${HINT_GAP}px` }">
          <UiButton
            type="button"
            variant="ghost"
            size="icon"
            class="pointer-events-auto size-[48px] rounded-full bg-background/33 text-foreground ring-1 ring-border/40 backdrop-blur-sm hover:bg-background/60"
            :class="motionClass"
            aria-label="Ir para o fim do conteúdo"
            data-more-below-jump
            @click="irAteOFim"
          >
            <Icon name="lucide:chevron-down" class="size-[24px]" />
          </UiButton>
        </div>
      </div>
    </Transition>
  </div>
  <ClientOnly v-else>
    <Teleport to="body">
      <Transition
        enter-active-class="transition-opacity duration-300"
        leave-active-class="transition-opacity duration-200"
        enter-from-class="opacity-0"
        leave-to-class="opacity-0"
      >
        <div v-if="visible" class="pointer-events-none fixed inset-x-0 z-30" :style="{ bottom: `${offset}px` }" data-more-below>
          <!-- O degradê é metade da dica: sem ele a pílula boia sobre um texto
               qualquer e vira artefato. Com ele, o conteúdo DISSOLVE para baixo,
               que é a própria mensagem. Mesmo par do bottom-sheet da loja.
               Mais alto que a pílula de propósito: ela precisa ficar DENTRO da
               lavagem, e a lavagem precisa chegar colada no card. -->
          <!-- A FAIXA DA PÍLULA É CHÃO LISO (OC-33 B1, Coordenação 24/11): os 60px de baixo
               (folga + chevron) são cor de página, sem texto atrás; só os 20px de cima
               dissolvem. A seta é chrome e nunca senta sobre conteúdo legível: o que rola
               por baixo some como some atrás do card, e a pílula continua translúcida. -->
          <div class="absolute inset-x-0 bottom-0 h-[80px] bg-gradient-to-t from-background from-75% to-transparent" aria-hidden="true" data-more-below-wash />
          <div class="relative flex justify-center" :style="{ paddingBottom: `${HINT_GAP}px` }">
            <!-- ⚠️ `UiButton`, nunca o controle nativo cru: a loja trava isso em
                 `app/pages` e `app/components` (tests/surfaceGuardrails), e a
                 trava lê a FONTE — citar a tag num comentário já derruba. O
                 `ghost` já traz foco de teclado e o `active`; o resto da
                 aparência é a translucidez de sempre, que é o que impede a
                 dica de se ler como controle pesado. -->
            <UiButton
              type="button"
              variant="ghost"
              size="icon"
              class="pointer-events-auto size-[48px] rounded-full bg-background/33 text-foreground ring-1 ring-border/40 backdrop-blur-sm hover:bg-background/60"
              :class="motionClass"
              aria-label="Ir para o fim do conteúdo"
              data-more-below-jump
              @click="irAteOFim"
            >
              <Icon name="lucide:chevron-down" class="size-[24px]" />
            </UiButton>
          </div>
        </div>
      </Transition>
    </Teleport>
  </ClientOnly>
</template>
