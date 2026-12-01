<script setup lang="ts">
import { ref } from "vue";
// Bancada da caixa de Avisos (`OperatorInbox`): 16 alertas, mais do que cabem na tela do
// celular, para a trava `tests/catalog/inbox-scroll.spec.ts` medir no navegador que a lista
// rola até o último (relato do dono, 01/12/2026: "a tela fica travada, não rola"). Só
// existe no harness do catálogo.
import type { OperatorSection } from "../app/presentation/appBar";
import type { OperatorInboxAlert } from "../app/composables/useSuiteChrome";

const ROUTE = "/__operator_kit_catalog/inbox";
const sections: OperatorSection[] = [
  { key: "reading", label: "Leitura", icon: "i-lucide-chart-line", to: ROUTE },
  { key: "history", label: "Histórico", icon: "i-lucide-history", to: `${ROUTE}?s=history` },
];

// ?answer=1: o aviso da Concierge com prazo vencido e resposta escrita, que a tela abre
// como janela (`OperatorUrgentAlert`) por cima de tudo.
// ?answer=late: o prazo vence 3 s depois, com o painel de Avisos já aberto.
const mode = useRoute().query.answer;
const withAnswer = mode === "1" || mode === "late";
const seenKeys = ref<string[]>([]);
const concierge = (): OperatorInboxAlert[] => withAnswer
  ? [{
      key: "concierge-1",
      tone: "critical",
      eyebrow: "Concierge",
      origin: "WhatsApp",
      subject: "Cliente esperando a equipe",
      message: "Cliente esperando a equipe há 10 min. Quer saber se a encomenda de sábado ainda cabe.",
      respondByIso: new Date(Date.now() + (mode === "late" ? 3000 : -600_000)).toISOString(),
      seen: seenKeys.value.includes("concierge-1"),
      deadlineKind: "house",
      canAck: true,
      answer: { label: "Responder ao cliente", placeholder: "Escreva a resposta", maxLength: 500, altLabel: "Assumir a conversa" },
    }]
  : [];

provideOperatorInboxAlerts(() => ({
  title: "Gerais",
  count: 16,
  answer: async () => null,
  answerAlt: async () => null,
  items: [...concierge(), ...Array.from({ length: 16 }, (_, index) => ({
    key: `alerta-${index + 1}`,
    tone: index % 3 === 0 ? ("critical" as const) : ("warning" as const),
    eyebrow: "Concierge",
    message: `Cliente esperando a equipe há ${10 + index} min (aviso ${index + 1}).`,
    meta: "10:00",
    href: ROUTE,
    hrefLabel: "Abrir conversa",
    canAck: true,
  }))],
  ack: (key) => { seenKeys.value = [...seenKeys.value, String(key)]; },
}));
</script>

<template>
  <OperatorAppRoot>
    <OperatorSuiteShell storage-key="kit-inbox" :sections="sections" label="Seções da bancada">
      <main class="flex min-h-0 flex-1 flex-col">
        <OperatorPageHeader title="Avisos da bancada" eyebrow="Bancada" />
        <section class="p-4 text-sm">Conteúdo da tela.</section>
      </main>
    </OperatorSuiteShell>
  </OperatorAppRoot>
</template>

<style>
@import "./catalog.css";
</style>
