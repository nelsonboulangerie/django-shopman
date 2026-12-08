<template>
  <component
    :is="elementType"
    v-bind="forwarded"
    :class="
      buttonStyles({
        hasIcon: !!icon,
        disabled: disabled || busy,
        variant: variant,
        size: size,
        class: normalizeClass(props.class) || undefined,
        effect: props.effect,
        skeuomorphic: props.skeuomorphic,
        grow: grows,
        floor: floors,
      })
    "
    :disabled="isDisabled"
    :aria-busy="busy || undefined"
    :aria-disabled="isDisabled || undefined"
    :tabindex="isDisabled && isLink ? -1 : undefined"
    :data-acknowledged="acknowledged || undefined"
    @click.capture="handleClick"
  >
    <slot name="iconLeft">
      <div
        v-if="icon && !busy && iconPlacement == 'left'"
        class="flex shrink-0 items-center"
      >
        <Icon :name="icon" class="size-4" />
      </div>
    </slot>
    <slot name="loading">
      <Icon v-if="busy" class="size-4 shrink-0" :name="loadingIcon" aria-hidden="true" />
    </slot>
    <slot>
      <span v-if="text">{{ text }}</span>
    </slot>
    <slot name="iconRight">
      <div
        v-if="icon && !busy && iconPlacement == 'right'"
        class="flex shrink-0 items-center"
      >
        <Icon :name="icon" class="size-4" />
      </div>
    </slot>
    <span v-if="busy" class="sr-only">Aguarde.</span>
  </component>
</template>

<script lang="ts">
  import { reactiveOmit } from "@vueuse/core";
  import { useForwardProps } from "reka-ui";
  import { normalizeClass } from "vue";
  import type { HtmlHTMLAttributes } from "vue";

  import type { NuxtLinkProps } from "#app/components";

  /** Exported button styles that can be used by other components.
   *
   *  `grow` (X11, OC-30): o botão COM RÓTULO quebra a linha e cresce em vez de vazar. Com a
   *  fonte do sistema a 200 %, "Encomendar para amanhã" e "Prefere receber um código por
   *  SMS?" saíam da tela com o `whitespace-nowrap`. Aí a altura do tamanho vira MÍNIMA e o
   *  botão nunca passa da largura de quem o contém. Só vale para botão com rótulo e sem
   *  altura própria: controle de tamanho fixo (pontos do carrossel `h-2 w-2 p-0`, ícones
   *  `size-*`, pílula `h-9`) fica exatamente como era, porque o piso de altura transformava
   *  o ponto de 8 px numa barra de 36 px. O botão-link `h-auto` quebra a linha sem ganhar
   *  piso (`floor`). Quem decide é o componente (`grows`/`floors` abaixo), não a página.
   *
   *  O DESBOTADO NÃO ANIMA (#3613): com `transition-all`, o botão religado ficava 150 ms desbotado
   *  sem se declarar `disabled` (axe 2,43:1). A opacidade troca no mesmo quadro que o `disabled`. */
  export const buttonStyles = tv({
    base: "group focus-visible:border-ring focus-visible:ring-ring/50 aria-invalid:border-destructive aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40 inline-flex shrink-0 items-center justify-center gap-2 rounded-md text-sm font-medium whitespace-nowrap transition-[color,background-color,border-color,box-shadow,translate] outline-none focus-visible:ring-[3px] active:translate-y-px data-[acknowledged=true]:ring-2 data-[acknowledged=true]:ring-ring/40 disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4",
    variants: {
      variant: {
        default: "bg-primary text-primary-foreground hover:bg-primary/90 shadow-xs",
        destructive:
          "bg-destructive hover:bg-destructive/90 focus-visible:ring-destructive/20 dark:bg-destructive/60 dark:focus-visible:ring-destructive/40 text-white shadow-xs",
        outline:
          "bg-background hover:bg-foreground/8 dark:border-input dark:bg-input/30 dark:hover:bg-foreground/12 border shadow-xs",
        secondary: "bg-secondary text-secondary-foreground hover:bg-secondary/80 shadow-xs",
        ghost: "hover:bg-foreground/8 dark:hover:bg-foreground/12",
        link: "text-primary underline-offset-4 hover:underline",
        gradient:
          "text-primary-foreground bg-[linear-gradient(314deg,color-mix(in_oklch,var(--primary),white_33%),var(--primary))] shadow-xs transition-[filter] hover:brightness-110",
      },
      effect: {
        expandIcon: "group relative gap-0",
        ringHover: "hover:ring-ring/50 transition-all duration-300 hover:ring-3",
        shine:
          "before:animate-shine relative overflow-hidden bg-position-[0s_ease] before:absolute before:inset-0 before:rounded-[inherit] before:bg-[linear-gradient(45deg,transparent_25%,rgba(255,255,255,0.5)_50%,transparent_75%,transparent_100%)] before:bg-size-[250%_250%,100%_100%] before:bg-no-repeat",
        shineHover:
          "relative overflow-hidden before:absolute before:inset-0 before:rounded-[inherit] before:bg-[linear-gradient(45deg,transparent_25%,rgba(255,255,255,0.5)_50%,transparent_75%,transparent_100%)] before:bg-size-[250%_250%,100%_100%] before:bg-position-[200%_0,0_0] before:bg-no-repeat before:transition-[background-position_0s_ease] before:duration-1000 hover:before:bg-position-[-100%_0,0_0]",
        gooeyRight:
          "relative z-0 overflow-hidden duration-500 before:absolute before:inset-0 before:-z-10 before:translate-x-[150%] before:translate-y-[150%] before:scale-[2.5] before:rounded-[100%] before:bg-linear-to-r before:from-white/40 before:transition-transform before:duration-1000 hover:before:translate-x-[0%] hover:before:translate-y-[0%]",
        gooeyLeft:
          "relative z-0 overflow-hidden duration-500 after:absolute after:inset-0 after:-z-10 after:translate-x-[-150%] after:translate-y-[150%] after:scale-[2.5] after:rounded-[100%] after:bg-linear-to-l after:from-white/40 after:transition-transform after:duration-1000 hover:after:translate-x-[0%] hover:after:translate-y-[0%]",
        underline:
          "after:bg-primary relative no-underline! after:absolute after:bottom-2 after:h-px after:w-2/3 after:origin-bottom-left after:scale-x-100 after:transition-transform after:duration-300 after:ease-in-out hover:after:origin-bottom-right hover:after:scale-x-0",
        hoverUnderline:
          "after:bg-primary relative no-underline! after:absolute after:bottom-2 after:h-px after:w-2/3 after:origin-bottom-right after:scale-x-0 after:transition-transform after:duration-300 after:ease-in-out hover:after:origin-bottom-left hover:after:scale-x-100",
        gradientSlideShow:
          "animate-gradient-flow bg-[linear-gradient(-45deg,var(--gradient-lime),var(--gradient-ocean),var(--gradient-wine),var(--gradient-rust))] bg-size-[400%] text-white",
      },
      size: {
        xs: "h-7 gap-1 px-2.5 text-xs has-[>svg]:px-2",
        sm: "h-8 gap-1.5 px-3 has-[>svg]:px-2.5",
        default: "h-9 px-4 py-2 has-[>svg]:px-3",
        lg: "h-10 px-6 has-[>svg]:px-4",
        "icon-xs": "size-7",
        "icon-sm": "size-8",
        icon: "size-9",
        "icon-lg": "size-10",
      },
      disabled: {
        true: "pointer-events-none opacity-50",
      },
      hasIcon: {
        false: "gap-2",
      },
      grow: {
        true: "max-w-full whitespace-normal text-center",
      },
      floor: {
        true: "h-auto",
      },
      skeuomorphic: {
        true: "[box-shadow:0px_0px_0px_1px_rgba(0,0,0,0.18)_inset,0px_-2px_0px_0px_rgba(0,0,0,0.05)_inset,var(--shadow-xs)]",
      },
    },
    compoundVariants: [
      { floor: true, size: "xs", class: "min-h-7" },
      { floor: true, size: "sm", class: "min-h-8 py-1" },
      // `py-1.5`, não o `py-2` do tamanho: com altura automática, o `py-2` mais a borda do
      // `outline` davam 38 px onde o main tem 36; assim o piso manda e nada muda na fonte normal.
      { floor: true, size: "default", class: "min-h-9 py-1.5" },
      { floor: true, size: "lg", class: "min-h-10 py-2" },
    ],
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  });
  export type ButtonVariants = VariantProps<typeof buttonStyles>;
  // `NuxtLinkProps` extends `Omit<RouterLinkProps, "to">`, which @vue/compiler-sfc
  // cannot resolve through vue-router 5's re-exported .d.ts — it aborts the build.
  // `/* @vue-ignore */` treats the base props as runtime fallthrough attrs (they
  // still bind to the root NuxtLink via $attrs); the props this component's own
  // logic reads (`to`/`href`/`target`) are re-declared explicitly below so they
  // remain real props.
  export interface ButtonProps extends /* @vue-ignore */ NuxtLinkProps {
    /** Route location the button links to (renders as NuxtLink). */
    to?: NuxtLinkProps["to"];
    /** External href the button links to (renders as NuxtLink). */
    href?: NuxtLinkProps["href"];
    /** Anchor target, e.g. `_blank` (renders as NuxtLink). */
    target?: NuxtLinkProps["target"];
    /** The type for the button. */
    type?: "button" | "submit" | "reset";
    /** Whether the button is disabled. */
    disabled?: boolean;
    /** Whether the button is loading. */
    loading?: boolean;
    /** The action to perform when the button is clicked. */
    onClick?: any;
    /** The element to render the button as. */
    as?: string;
    /** Custom class(es) to add to parent element. */
    class?: HtmlHTMLAttributes["class"];
    /** The variant of the button. */
    variant?: ButtonVariants["variant"];
    /** The size of the button. */
    size?: ButtonVariants["size"];
    /** The effect to apply to the button. */
    effect?: ButtonVariants["effect"];
    /** The text to display in the button. */
    text?: string;
    /** Should the icon be displayed on the `left` or the `right`? */
    iconPlacement?: "left" | "right";
    /** The icon to display in the button. */
    icon?: string;
    /** The icon to display when the button is loading. */
    loadingIcon?: string;
    /** Applies an inset skeuomorphic shadow for a tactile, raised appearance. */
    skeuomorphic?: boolean;
  }
</script>

<script setup lang="ts">
  const props = withDefaults(defineProps<ButtonProps>(), {
    type: "button",
    loadingIcon: "line-md:loading-loop",
    iconPlacement: "left",
    loading: false,
  });

  const elementType = computed(() => {
    if (props.as) return props.as;
    if (props.href || props.to || props.target) return resolveComponent("NuxtLink");
    return "button";
  });

  const isLink = computed(() => elementType.value !== "button");

  // Só o botão que TEM rótulo, num tamanho de texto, quebra a linha (`grow`). Quem fixou a
  // altura (`h-9`, `size-*`, `min-h-*`, o ponto `h-2`) fica exatamente como no main. O
  // botão-link sem moldura (`h-auto p-0`, "Observação deste item") quebra a linha mas não
  // ganha piso (`floor`): a altura dele é a do texto, como no main.
  const slots = useSlots();
  const FIXED_HEIGHT = /(?:^|\s)(?:[\w[\]&>-]+:)*(?:h-(?!auto\b)|size-|min-h-)/;
  const AUTO_HEIGHT = /(?:^|\s)(?:[\w[\]&>-]+:)*h-auto\b/;
  const grows = computed(() => {
    if (String(props.size || "").startsWith("icon")) return false;
    if (!slots.default && !props.text) return false;
    return !FIXED_HEIGHT.test(normalizeClass(props.class) || "");
  });
  const floors = computed(() => grows.value && !AUTO_HEIGHT.test(normalizeClass(props.class) || ""));
  // Clique nunca inerte na raiz (DEV-2026-094): o clique que devolve promessa deixa o
  // botão ocupado (giro, `aria-busy`, desabilitado) até ela assentar, com sucesso ou
  // erro, e o toque repetido nesse meio tempo é ignorado. É o contrato da
  // `usePendingAction` sem depender de cada tela lembrar; quem já declara `:loading`
  // continua mandando. Clique síncrono não muda nada.
  const autoPending = ref(false);
  const busy = computed(() => props.loading || autoPending.value);
  const isDisabled = computed(() => props.disabled || busy.value);
  const acknowledged = ref(false);
  let acknowledgementTimer: ReturnType<typeof setTimeout> | null = null;

  function handleClick(event: MouseEvent) {
    if (isDisabled.value) {
      event.preventDefault();
      event.stopImmediatePropagation();
      return;
    }

    acknowledged.value = true;
    if (acknowledgementTimer) clearTimeout(acknowledgementTimer);
    acknowledgementTimer = setTimeout(() => {
      acknowledged.value = false;
      acknowledgementTimer = null;
    }, 450);

    const handlers = Array.isArray(props.onClick) ? props.onClick : [props.onClick];
    const pending: PromiseLike<unknown>[] = [];
    for (const handler of handlers) {
      if (typeof handler !== "function") continue;
      const result = handler(event);
      if (result && typeof (result as PromiseLike<unknown>).then === "function") pending.push(result);
    }
    if (!pending.length) return;
    autoPending.value = true;
    // O erro continua sendo de quem chamou (o aviso é da ação); aqui só se solta o botão.
    Promise.allSettled(pending).finally(() => {
      autoPending.value = false;
    });
  }

  onBeforeUnmount(() => {
    if (acknowledgementTimer) clearTimeout(acknowledgementTimer);
  });

  const forwarded = useForwardProps(
    reactiveOmit(
      props,
      "class",
      "text",
      "icon",
      "iconPlacement",
      "size",
      "variant",
      "as",
      "loading",
      "disabled",
      "loadingIcon",
      "onClick",
      "effect",
      "skeuomorphic"
    )
  );
</script>
