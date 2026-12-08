<template>
  <UiButton
    data-slot="alert-dialog-action"
    :variant
    :size
    :disabled
    :class="normalizeClass(props.class) || undefined"
    @click="confirm"
  >
    <slot>{{ text }} </slot>
  </UiButton>
</template>

<script lang="ts" setup>
  // O SIM DA CAIXA FECHA DEPOIS DA AÇÃO (#4459, DEV-2026-266). Era o `AlertDialogAction` do
  // reka, um `DialogClose`: a caixa sumia no toque e a ação corria depois, sem sinal. Agora
  // é o `UiButton`, que gira e trava enquanto a promessa do clique corre, e a caixa fecha
  // quando ela assenta, com sucesso ou erro. A ação que devolve `false` (direto ou na
  // promessa) mantém a caixa aberta, com o erro nela. Clique sem promessa fecha na hora.
  import { injectDialogRootContext } from "reka-ui";
  import { normalizeClass } from "vue";

  import type { buttonStyles } from "~/components/Ui/Button.vue";

  const props = withDefaults(
    defineProps<{
      /** Ação do sim; a caixa espera a promessa dela. */
      onClick?: (event: MouseEvent) => unknown;
      /** Text to display in the button. */
      text?: string;
      /** Custom class(es) to add to the button. */
      class?: any;
      /** Whether the button is disabled. */
      disabled?: boolean;
      /** The button's visual variant. */
      variant?: VariantProps<typeof buttonStyles>["variant"];
      /** The button's visual size. */
      size?: VariantProps<typeof buttonStyles>["size"];
    }>(),
    {
      text: "Continuar",
      variant: "default",
      size: "default",
    }
  );

  const dialog = injectDialogRootContext();

  async function confirm(event: MouseEvent) {
    let keepOpen = false;
    try {
      keepOpen = (await props.onClick?.(event)) === false;
    } finally {
      if (!keepOpen) dialog.onOpenChange(false);
    }
  }
</script>
