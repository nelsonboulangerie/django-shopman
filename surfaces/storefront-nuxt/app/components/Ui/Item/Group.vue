<template>
  <Primitive
    role="list"
    data-slot="item-group"
    v-bind="forwarded"
    :class="itemGroupStyles({ class: normalizeClass(props.class) || undefined })"
  >
    <slot />
  </Primitive>
</template>

<script lang="ts">
  import { Primitive } from "reka-ui";
  import type { PrimitiveProps } from "reka-ui";
  import { normalizeClass } from "vue";
  import type { HTMLAttributes, InjectionKey } from "vue";

  export const ITEM_IN_GROUP: InjectionKey<boolean> = Symbol("ui-item-in-group");

  export const itemGroupStyles = tv({
    base: "group/item-group flex flex-col",
  });

  export type ItemGroupProps = PrimitiveProps & {
    /** Additional classes to apply to the parent element. */
    class?: HTMLAttributes["class"];
  };
</script>

<script lang="ts" setup>
  const props = withDefaults(defineProps<ItemGroupProps>(), {});

  // A lista diz aos itens que estão nela: o `UiItem` vira `listitem` (#3497).
  provide(ITEM_IN_GROUP, true);

  const forwarded = reactiveOmit(props, ["class"]);
</script>
