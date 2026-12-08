<script setup lang="ts">
import { cartLinkName } from '~/presentation/cart'
import { accountNavEntry } from '~/utils/accountNavEntry'

const route = useRoute()
const { cart } = useCartState()
const { cartPulse } = useCartPulse()
const { isAuthenticated } = useShopSession()

// O último slot diz a VERDADE sobre o que acontece ao ser tocado: deslogado ele
// é a porta ("Entrar"), logado ele é a conta. Antes dizia "Conta" nos dois
// casos, e quem só queria se identificar acabava numa tela que não pediu.
const items = computed(() => [
  { to: '/', label: 'Início', icon: 'lucide:home', showsCartBadge: false },
  { to: '/menu', label: 'Cardápio', icon: 'lucide:utensils', showsCartBadge: false },
  { to: '/sacola', label: 'Sacola', icon: 'lucide:shopping-bag', showsCartBadge: true },
  { ...accountNavEntry(isAuthenticated.value, route.fullPath), showsCartBadge: false }
])

// Nome acessível explícito: o rótulo visível com o contador da sacola junto, para o
// leitor de tela ouvir "Sacola, 2 itens" em vez de um link sem nome (beta 05/11, LOJA-15).
// O da sacola é o mesmo do cabeçalho (`cartLinkName`).
function accessibleName (item: { label: string, showsCartBadge: boolean }) {
  return item.showsCartBadge ? cartLinkName(cart.value) : item.label
}

function active (to: string) {
  if (to === '/') return route.path === '/'
  // O destino de "Entrar" carrega `?next=`; o estado ativo é do CAMINHO.
  const caminho = to.split('?')[0] || to
  return route.path.startsWith(caminho)
}
</script>

<template>
  <nav
    class="shop-bottomnav-bar fixed inset-x-0 bottom-0 z-40 border-t bg-bottomnav pb-[env(safe-area-inset-bottom)] md:hidden"
    data-focus-obstruction
    aria-label="Navegação principal"
  >
    <div class="mx-auto grid h-16 max-w-md grid-cols-4 items-center px-2">
      <NuxtLink
        v-for="item in items"
        :key="item.to"
        :to="item.to"
        class="relative flex min-w-0 flex-col items-center gap-1 rounded-md px-1 py-2 text-sm"
        :class="[active(item.to) ? 'font-semibold text-primary dark:text-foreground' : 'text-muted-foreground', item.showsCartBadge && cartPulse ? 'scale-105 text-primary dark:text-foreground' : '']"
        :aria-current="active(item.to) ? 'page' : undefined"
        :aria-label="accessibleName(item)"
        data-bottom-nav-link
      >
        <Icon
          :name="item.icon"
          class="size-5"
          :class="[active(item.to) ? 'fill-current' : '', item.showsCartBadge ? ['transition-transform', cartPulse ? 'scale-110' : ''] : '']"
        />
        <!-- O espaço é de propósito (#3497): o texto à vista vira "Sacola 1", contido no nome
             "Sacola, 1 item" (WCAG 2.5.3); colado, "Sacola1" não estava. -->
        <span class="truncate">{{ item.label }}</span>{{ ' ' }}
        <UiBadge
          v-if="item.showsCartBadge && !cart.is_empty"
          aria-hidden="true"
          variant="default"
          size="sm"
          class="absolute right-2 top-1 size-5 min-w-5 rounded-full p-0 text-xs font-semibold tabular-nums transition-transform"
          :class="cartPulse ? 'scale-125 ring-2 ring-primary/25' : ''"
        >
          {{ cart.items_count }}
        </UiBadge>
      </NuxtLink>
    </div>
  </nav>
</template>
