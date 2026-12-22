<script setup lang="ts">
// "os avisos DESTA ÁREA" era a mesma frase nos seis apps que montam o convite, e
// "esta área" nunca aparecia escrita em lugar nenhum — o operador tinha que adivinhar
// se estava ligando os avisos da Cozinha, do PDV ou de tudo. O nome do app já é dado
// canônico (`app-identity.json`, via `runtimeConfig.public.operatorPwa.identity`), o
// mesmo que nomeia o convite de instalação e a barra de título; aqui ele entra na
// frase, com o artigo contraído pela gramática da identidade.
import { operatorAppNamed } from "../../appIdentity";
import { alertActions } from "../utils/alertActions";
interface OperatorPushIdentity {
  label: string;
  article: string;
}

const props = defineProps<{
  /** Sobrescreve a identidade canônica — existe para o harness de teste. */
  identity?: OperatorPushIdentity;
}>();

const push = useWebPush();

// "Agora não" vale 30 dias neste dispositivo, para a suíte inteira: a permissão do
// navegador é da origem, e o "não" dado no PDV voltava como a mesma pergunta a cada
// abertura e em cada app (DEV-2026-1553). Uma chave só, de propósito (é do dispositivo,
// não do app: `appScopedKey`), no padrão do convite de instalar (`usePwaInstall`).
const DISMISS_KEY = "shopman-operator-push-invite-dismissed-until";
const DISMISS_DAYS = 30;
function storedDismissal(): number | null {
  try {
    const stored = Number.parseInt(localStorage.getItem(DISMISS_KEY) || "", 10);
    return Number.isFinite(stored) ? stored : null;
  } catch {
    return null;
  }
}
const dismissedUntil = ref<number | null>(import.meta.client ? storedDismissal() : null);
const dismissed = computed(() => (dismissedUntil.value || 0) > Date.now());
function dismiss(): void {
  const until = Date.now() + DISMISS_DAYS * 24 * 60 * 60 * 1_000;
  dismissedUntil.value = until;
  try {
    localStorage.setItem(DISMISS_KEY, String(until));
  } catch {
    // silêncio-deliberado: sem storage, a escolha vale em memória.
  }
}

// Permissão já dada (em outro app da suíte, ou aqui antes) e nenhuma assinatura neste app:
// assina sozinho, sem pergunta. O convite só volta se isso falhar, para o gesto do toque.
const silent = ref<"idle" | "pending" | "done" | "failed">("idle");
watch(
  () => push.known.value && push.permission.value === "granted" && !push.active.value,
  async (missing) => {
    if (!missing || silent.value !== "idle") return;
    silent.value = "pending";
    silent.value = (await push.subscribeSilently()) ? "done" : "failed";
  },
  { immediate: true },
);

/**
 * Convida só quem nunca respondeu: com "default" (o navegador ainda não perguntou), ou com
 * "granted" quando assinar sozinho falhou. "denied" nunca; consulta que falhou, nunca
 * (não se sabe se os avisos já estão ligados aqui).
 */
const visible = computed(() => {
  if (dismissed.value || !push.supported.value || push.active.value) return false;
  if (push.permission.value === "default") return true;
  return push.permission.value === "granted" && silent.value === "failed";
});

const runtimeIdentity = (
  useRuntimeConfig().public?.operatorPwa as
    { identity?: OperatorPushIdentity } | undefined
)?.identity;
const identity = computed<OperatorPushIdentity | null>(
  () => props.identity || runtimeIdentity || null,
);

/** "o PDV" → "do PDV"; "a Cozinha" → "da Cozinha"; "as Compras" → "das Compras". */
const CONTRACTION: Record<string, string> = {
  o: "do",
  a: "da",
  os: "dos",
  as: "das",
};
const scope = computed(() => {
  const value = identity.value;
  if (!value) return "deste aplicativo";
  const contraction = CONTRACTION[value.article.toLowerCase()];
  return contraction
    ? `${contraction} ${value.label}`
    : `de ${value.article} ${value.label}`;
});

/** Onde ligar depois do "Agora não": "na Central", com o artigo da identidade. */
const laterPlace = operatorAppNamed("hub", "em");

const actions = computed(() => [
  {
    label: "Agora não",
    secondary: true,
    onClick: dismiss,
  },
  {
    label: push.loading.value ? "Ativando…" : "Ativar avisos",
    loading: push.loading.value,
    onClick: push.activate,
  },
]);
</script>

<template>
  <NuxtAlert
    v-if="visible"
    data-operator-push-invite
    color="info"
    variant="subtle"
    icon="i-lucide-bell-ring"
    title="Avisos mesmo com o app fechado"
    :description="`Ative neste dispositivo para receber só os avisos ${scope}. Para ligar depois: ${laterPlace}, menu ⋮, Avisos neste dispositivo.`"
    :actions="alertActions('info', actions)"
  />
</template>
