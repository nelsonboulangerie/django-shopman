<script setup lang="ts">
const props = withDefaults(
  defineProps<{
    title: string;
    description: string;
    icon: string;
    iconSrc?: string;
    loginUrl: string;
    largeFields?: boolean;
    reloadOnSuccess?: boolean;
    heading?: boolean;
    /**
     * O papel do texto do título visível. `h1` na página (o formulário é a tela);
     * `div` no diálogo, onde o `DialogTitle` oculto do Modal já é o nome do diálogo e
     * o segundo heading fazia o leitor de tela ouvir a mesma frase duas vezes
     * (reka-ui 2.11, #3708).
     */
    headingTag?: "h1" | "div";
    /** Campos a mais no corpo do POST (a trava manda o `perm` da superfície). */
    extraBody?: Record<string, string>;
  }>(),
  {
    iconSrc: "",
    largeFields: false,
    reloadOnSuccess: true,
    heading: false,
    headingTag: "h1",
    extraBody: () => ({}),
  },
);

const emit = defineEmits<{ success: [] }>();

const LOGIN_TIMEOUT_MESSAGE = "O sistema demorou para responder e você não entrou. Tente entrar de novo.";
const LOGIN_NO_ANSWER_MESSAGE = "O sistema não respondeu e você não entrou. Tente entrar de novo.";
// Alvo de toque do `main` (`min-h-control`, 32 px; com campos grandes,
// `min-h-action`, 48 px) só nas páginas que vestem a suíte (`suite-page:`, os sete apps
// não migrados): o Gestor fica no tamanho oficial.
// Os campos ganham o mesmo envelope pelo `app.config` (input `lg`/`xl`); o botão, aqui.
const touchAction = computed(() =>
  props.largeFields ? "suite-page:min-h-action" : "suite-page:min-h-control",
);
const username = ref("");
const password = ref("");
const pending = ref(false);
const error = ref("");
// Qual campo a recusa marca. A senha errada é dos dois (não se sabe qual errou);
// o campo que ficou em branco é só dele.
const invalid = ref<{ username: boolean; password: boolean }>({ username: false, password: false });
const usernameInput = ref<{ inputRef?: HTMLInputElement } | null>(null);
const { reset: resetSession, rememberSignedIn } = useOperatorSession();

onMounted(() => nextTick(() => usernameInput.value?.inputRef?.focus()));

// O Entrar não fica apagado esperando os dois campos: apagado, o toque não dizia
// nada e a pessoa não sabia o que faltava (beta 05/11, CEN-15). O toque diz.
function missingFields(): string {
  const semUsuario = !username.value.trim();
  const semSenha = !password.value;
  invalid.value = { username: semUsuario, password: semSenha };
  if (semUsuario && semSenha) return "Informe usuário e senha.";
  if (semUsuario) return "Informe o usuário.";
  if (semSenha) return "Informe a senha.";
  return "";
}

async function submit() {
  if (pending.value) return;
  error.value = missingFields();
  if (error.value) return;
  pending.value = true;
  try {
    await $fetch(props.loginUrl, {
      method: "POST",
      credentials: "same-origin",
      body: { ...props.extraBody, username: username.value.trim(), password: password.value },
    });
    // Antes do reload: se a sessão cair logo depois de entrar, o login que voltar
    // diz que ela terminou, em vez de abrir vazio (#3194).
    rememberSignedIn();
    await refreshNuxtData("operator-session");
    resetSession();
    emit("success");
    if (props.reloadOnSuccess && import.meta.client) {
      window.location.reload();
    } else {
      pending.value = false;
    }
  } catch (cause) {
    // Falha de TRANSPORTE (sem resposta, o BFF sem o Django) não é culpa do que
    // foi digitado: os campos não ficam vermelhos. E a demora tem frase de login:
    // a do BFF ("Confira se a operação aconteceu antes de repetir") é de quem
    // grava dinheiro; entrar de novo é sempre seguro (#3194, P2-15).
    const transport = isTransientError(cause);
    invalid.value = { username: !transport, password: !transport };
    error.value =
      httpErrorCode(cause) === "upstream_timeout"
        ? LOGIN_TIMEOUT_MESSAGE
        : httpErrorMessage(
            cause,
            transport ? LOGIN_NO_ANSWER_MESSAGE : "Não foi possível entrar. Confira usuário e senha.",
          );
    pending.value = false;
  }
}
</script>

<template>
  <NuxtForm :state="{ username, password }" @submit="submit">
    <div class="flex flex-col gap-4">
      <!-- Decorativo: o título do diálogo já diz o app. `alt=""` tira a imagem da
           árvore de acessibilidade (axe `image-alt` reprova img sem alt). -->
      <NuxtAvatar class="mx-auto" size="3xl" :src="iconSrc" :icon="icon" alt="" />
      <div v-if="heading" class="grid gap-1.5 text-center">
        <h1 v-if="headingTag === 'h1'" class="text-lg font-semibold">{{ title }}</h1>
        <div v-else class="text-lg font-semibold">{{ title }}</div>
        <p class="text-sm text-muted-foreground">{{ description }}</p>
      </div>

      <div class="grid gap-3 text-left">
        <!-- O erro é dos DOIS campos (não se sabe qual errou). O FormField é quem
             escreve `aria-invalid`/`aria-describedby` no input (sobrescreve o que se
             passa à mão), então o erro entra por ele: `error` booleano marca o campo e
             o slot `#error` dá ao leitor de tela o texto que o descreve. O texto visível
             e anunciado é um só, o Alert abaixo (região viva assertiva, o mesmo anúncio de
             um papel de alerta, sem recriar papel ARIA sobre o componente oficial). -->
        <NuxtFormField label="Usuário" :error="Boolean(error) && invalid.username">
          <NuxtInput
            id="operator-login-username"
            ref="usernameInput"
            v-model="username"
            class="w-full"
            type="text"
            autocomplete="username"
            autocapitalize="none"
            autocorrect="off"
            placeholder="Usuário"
            :disabled="pending"
            :size="largeFields ? 'xl' : 'lg'"
          />
          <template #error>
            <span class="sr-only">{{ error }}</span>
          </template>
        </NuxtFormField>
        <NuxtFormField label="Senha" :error="Boolean(error) && invalid.password">
          <NuxtInput
            id="operator-login-password"
            v-model="password"
            class="w-full"
            type="password"
            autocomplete="current-password"
            placeholder="Senha"
            :disabled="pending"
            :size="largeFields ? 'xl' : 'lg'"
          />
          <template #error>
            <span class="sr-only">{{ error }}</span>
          </template>
        </NuxtFormField>
        <!-- O2: o próprio formulário (corrigir e entrar de novo) -->
        <NuxtAlert
          v-if="error"
          id="operator-login-error"
          aria-live="assertive"
          aria-atomic="true"
          color="error"
          variant="subtle"
          :title="error"
          data-operator-login-error
        />
      </div>

      <NuxtButton
        type="submit"
        block
        icon="i-lucide-log-in"
        :size="largeFields ? 'xl' : 'lg'"
        :class="touchAction"
        :loading="pending"
        :disabled="pending"
        :label="pending ? 'Entrando…' : 'Entrar'"
      />
    </div>
  </NuxtForm>
</template>
