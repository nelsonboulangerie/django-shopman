import { hasPendingWhatsappReturn } from '~/composables/useWhatsappReturn'
import { isInstalledApp } from '~/utils/installedApp'

/**
 * O app instalado volta à espera da entrada pelo WhatsApp (DEV-2026-112).
 *
 * No iPhone, o app da tela de início pode ser encerrado enquanto a pessoa está no
 * WhatsApp; ao tocar no ícone de novo ele abre no começo, e não em /entrar, onde a
 * espera pergunta se a entrada foi liberada. Com uma espera ainda no prazo, ele volta
 * para lá, e a tela entra sozinha. Na aba do navegador não precisa: o Safari reabre a
 * aba descartada no mesmo endereço.
 */
export default defineNuxtPlugin(() => {
  if (!isInstalledApp() || !hasPendingWhatsappReturn()) return
  const router = useRouter()
  void router.isReady().then(() => {
    if (router.currentRoute.value.path !== '/entrar') void navigateTo('/entrar', { replace: true })
  })
})
