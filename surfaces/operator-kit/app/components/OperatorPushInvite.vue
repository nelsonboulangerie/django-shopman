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
    // silêncio-deliberado: storage negado (aba anônima, cota); o convite nasce sem lembrança.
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

// O toque em "Ativar avisos" que não chegou ao fim (assinar ou gravar falhou) deixa o
// convite à vista, com o erro e o gesto de tentar de novo: nunca some calado (O3).
const gestureFailed = ref(false);
async function activate(): Promise<void> {
  gestureFailed.value = !(await push.activate());
}

/**
 * Convida só quem nunca respondeu: "default" (o navegador ainda não perguntou). Com
 * "granted" e sem assinatura neste app, não convida: a pergunta já foi respondida em outro
 * app da suíte, e ligar este fica a um gesto no menu ⋮ › "Avisos neste dispositivo". Assinar
 * sozinho cada app aberto aumentaria o que chega com a janela minimizada (DEV-2026-1553).
 * Com "granted" o convite só fica se o toque dele mesmo falhou. "denied" nunca; e a consulta
 * que falha não reabre o convite, porque com "granted" ele não aparece sem o toque.
 */
const visible = computed(() => {
  if (dismissed.value || !push.supported.value || push.active.value) return false;
  if (push.permission.value === "default") return true;
  return push.permission.value === "granted" && gestureFailed.value;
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

const description = computed(() => {
  const later = `Para ligar depois: ${laterPlace}, menu ⋮, Avisos neste dispositivo.`;
  if (gestureFailed.value && push.error.value) return `${push.error.value} ${later}`;
  return `Ative neste dispositivo para receber só os avisos ${scope.value}. ${later}`;
});

const actions = computed(() => [
  {
    label: "Agora não",
    secondary: true,
    onClick: dismiss,
  },
  {
    label: push.loading.value ? "Ativando…" : gestureFailed.value ? "Tentar de novo" : "Ativar avisos",
    loading: push.loading.value,
    onClick: activate,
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
    :description="description"
    :actions="alertActions('info', actions)"
  />
</template>
