<template>
  <Primitive
    :as
    :as-child
    data-slot="field-label"
    :class="fieldTitleStyles({ class: normalizeClass(props.class) || undefined })"
  >
    <slot />
  </Primitive>
</template>
<script lang="ts">
  import { Primitive } from "reka-ui";
  import type { PrimitiveProps } from "reka-ui";
  import { normalizeClass } from "vue";
  import type { HTMLAttributes } from "vue";

  // Quebra a linha (#3609, DEV-2026-263): título e selo ("Casa", "Padrão") a 200 % não cabem lado a lado.
  export const fieldTitleStyles = tv({
    base: [
      "flex w-fit flex-wrap items-center gap-2 text-sm leading-snug font-medium group-data-[disabled=true]/field:opacity-50",
    ],
  });
</script>
<script lang="ts" setup>
  const props = defineProps<
    PrimitiveProps & {
      /** Additional classes to apply to the element. */
      class?: HTMLAttributes["class"];
    }
  >();
</script>
