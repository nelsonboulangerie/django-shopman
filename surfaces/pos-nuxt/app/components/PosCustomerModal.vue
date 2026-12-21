<script setup lang="ts">
import { toast } from "vue-sonner";
import { createReusableTemplate } from "@vueuse/core";
// Customer picker (spec — Odoo "Choose Customer" clone, redesign 2026-06-10;
// estrutura única 2026-09-16).
// One SHARED modal for both the comanda header and the payment screen. UMA
// estrutura, sempre a mesma — a diferença "existente × novo" é dita por um
// SELO, não por abas:
//   1. the decision (contact conflict / receipt identity), when there is one,
//      above everything: it is what blocks the sale;
//   2. a prominent search → rich results list (shared PosCustomerSearch),
//      always on top: Enter decides, named acts;
//   3. the state badge: "Cadastro existente · Nome" (with "Remover cliente",
//      memory and alerts) or "Cliente novo";
//   4. the SAME form for both (nome, WhatsApp, CPF/CNPJ, e-mail);
//   5. "Padrões deste cliente" — the PERSISTENT defaults, only with a ref.
// ⚠️ The receipt of THIS sale (print / e-mail / CPF on the invoice) does NOT
// live here: it is the "Nota e comprovante" column of the payment screen. The
// modal sets the customer's DEFAULTS; the column decides the sale of NOW.
// Renders intent; the shell owns clearCustomer / resolveCustomer / search.
import type {
  POSCustomerLookupProjection,
  POSCustomerSearchResult,
} from "~/types/pos";
import { cpfTail } from "~/presentation/customerSearch";
import type { CustomerDecision, ServerConflictCandidate } from "~/presentation/customerDecision";
import { candidateSubtitle, candidateValue, customerDecisionCopy, firstName as firstNameOf } from "~/presentation/customerDecision";

const props = withDefaults(defineProps<{
  /** O texto que a busca da venda já tinha ("Maria"): a busca de cliente nasce com ele. */
  seedQuery?: string;
  open: boolean;
  customerName: string;
  customerPhone: string;
  customerTaxId: string;
  customerEmail: string;
  customerLookup: POSCustomerLookupProjection | null;
  searchResults: POSCustomerSearchResult[];
  searchBusy: boolean;
  /** A última busca de cliente falhou: a frase do porquê ("Não consegui buscar…"). */
  searchError?: string;
  lookupBusy: boolean;
  /** O cliente associado foi CRIADO AGORA (resolve just-in-time): a confirmação
   *  visual distingue "cadastro novo" de "cadastro encontrado". */
  resolvedNew?: boolean;
  /** A ESCOLHA QUE É DO OPERADOR, não do sistema: o WhatsApp digitado já é de
   *  outro cadastro, ou o contato do cliente associado vai mudar. Enquanto ela
   *  existe, o modal fica aberto e "Concluir" espera a resposta. */
  customerDecision?: CustomerDecision | null;
  /** A unificação está em voo — o botão não pode disparar duas vezes. */
  customerMergeBusy?: boolean;
  /** A liberação do contato está em voo — mesmo motivo. */
  customerReleaseBusy?: boolean;
  /** Rascunho dos PADRÕES do cliente NOVO. Mora no shell (é ele que o manda
   *  no "Cadastrar cliente" como `fiscal_prefs`); o modal só o lê e pede a
   *  mudança por `applyPreference`. Com cadastro, a fonte é o lookup. */
  newCustomerPrefs?: { cpf_na_nota?: boolean; email_receipt?: boolean };
  /** SEM MOLDURA (#2578): o mesmo corpo, montado no lugar, no cartão da etapa
   *  Cliente do assistente da encomenda. `open` é a etapa à vista; `update:open`
   *  com `false` é o concluir, e com `true`, a pergunta que pede a etapa de volta.
   *  Sem moldura não há botão próprio: quem conclui é o Continuar do assistente,
   *  pelo `conclude` exposto, e é para ele (`concludeTarget`) que o foco vai. */
  inline?: boolean;
  concludeTarget?: () => HTMLElement | null;
}>(), {
  customerDecision: null,
  customerMergeBusy: false,
  customerReleaseBusy: false,
  resolvedNew: false,
  newCustomerPrefs: () => ({}),
});

const emit = defineEmits<{
  "update:open": [boolean];
  "update:customerName": [string];
  "update:customerPhone": [string];
  "update:customerTaxId": [string];
  "update:customerEmail": [string];
  search: [string];
  selectResult: [POSCustomerSearchResult];
  clear: [];
  resolveCustomer: [done: (saved: boolean) => void];
  /** O operador assumiu a mudança (trocar de cliente / trocar o contato). */
  decisionConfirm: [ownerRef?: string];
  /** LIBERAR o contato preso num cadastro desativado — o valor a soltar viaja
   *  junto porque na LISTA ele é o da linha, não o do painel. */
  decisionRelease: [value: string];
  /** O operador ficou com o que estava — o valor digitado é descartado. */
  decisionCancel: [];
  /** É a MESMA pessoa: unificar os dois cadastros. */
  decisionMerge: [candidate?: ServerConflictCandidate];
  /** Da LISTA de candidatos: atender ESTE. */
  decisionPick: [ServerConflictCandidate];
  applyCustomerFavorite: [];
  repeatCustomerLastOrder: [];
  /** Um padrão virado vale NESTA venda, na hora — o shell aplica ao carrinho
   *  (e, sem cadastro, guarda o rascunho que viaja no cadastrar). */
  applyPreference: [key: "cpf_na_nota" | "email_receipt", value: boolean];
}>();

// ── Preferências persistentes do cliente (painel do balcão) ──────────────────
// Draft local sincronizado do lookup; salvar é POST parcial no perfil. Os
// toggles salvam no clique; textos salvam no blur (menos requests, zero botão).
const apiPathProfile = useApiPath();
const profileSaving = ref(false);
const profileDraft = reactive({
  cpf_na_nota: false,
  email_receipt: false,
  dietary_restrictions: "",
  notes: "",
});
watch(() => props.customerLookup, (lookup) => {
  profileDraft.cpf_na_nota = !!lookup?.fiscal_prefs?.cpf_na_nota;
  profileDraft.email_receipt = !!lookup?.fiscal_prefs?.email_receipt;
  profileDraft.dietary_restrictions = lookup?.dietary_restrictions || "";
  profileDraft.notes = lookup?.notes || "";
}, { immediate: true });

async function saveProfile(body: Record<string, unknown>) {
  const customerRef = props.customerLookup?.ref;
  if (!customerRef) return;
  profileSaving.value = true;
  try {
    await $fetch(apiPathProfile(`/api/v1/backstage/pos/customer/${encodeURIComponent(customerRef)}/profile/`), {
      method: "POST", credentials: "include", body,
    });
  } catch {
    toast.error("A preferência do cliente não foi salva. O cadastro segue como estava. Tente de novo.");
  } finally {
    profileSaving.value = false;
  }
}

// O interruptor lê do cadastro (rascunho sincronizado do lookup) ou, sem
// cadastro, do rascunho que o shell guarda para o cadastrar.
function prefOn(key: "cpf_na_nota" | "email_receipt"): boolean {
  return props.customerLookup?.ref ? profileDraft[key] : Boolean(props.newCustomerPrefs?.[key]);
}
// Virar o interruptor: com cadastro, grava no perfil (POST parcial); sem
// cadastro, o shell guarda o rascunho. Nos dois casos a venda de AGORA muda
// na hora — "vale nesta venda e nas próximas".
function setProfilePref(key: "cpf_na_nota" | "email_receipt", value: boolean) {
  if (props.customerLookup?.ref) {
    profileDraft[key] = value;
    void saveProfile({ fiscal_prefs: { [key]: value } });
  }
  emit("applyPreference", key, value);
}

function saveProfileText() {
  void saveProfile({
    dietary_restrictions: profileDraft.dietary_restrictions,
    notes: profileDraft.notes,
  });
}

// Só um cadastro carregado representa cliente associado; texto digitado é rascunho.
const hasCustomer = computed(() => Boolean(props.customerLookup?.ref));
const displayName = computed(() =>
  props.customerName || props.customerLookup?.name || props.customerLookup?.email || props.customerLookup?.tax_id || "Cliente",
);
// O SELO diz o estado; o formulário é o mesmo nos dois. "Criado agora" é o
// cadastro que acabou de nascer pelo resolve — existente, mas não "encontrado".
const stateBadge = computed(() => {
  if (!hasCustomer.value) return "Cliente novo";
  return `${props.resolvedNew ? "Cadastro criado agora" : "Cadastro existente"} · ${displayName.value}`;
});
// O formulário DIVERGE do cadastro? Decide o rótulo do rodapé: com o cadastro
// intocado, "Concluir" só fecha — salvar o que não mudou era um POST à toa.
const formDirty = computed(() => {
  const lookup = props.customerLookup;
  if (!lookup?.ref) return false;
  const differs = (typed: string, stored: string | null | undefined) => typed.trim() !== (stored || "").trim();
  return differs(props.customerName, lookup.name)
    || differs(props.customerPhone, lookup.phone)
    || differs(props.customerTaxId, lookup.tax_id)
    || differs(props.customerEmail, lookup.email);
});
// Algum dado no formulário sem cadastro: o rodapé vira "Cadastrar cliente".
// E-mail entra porque o resolve do shell também o aceita sozinho.
const formFilled = computed(() =>
  [props.customerName, props.customerPhone, props.customerTaxId, props.customerEmail].some((v) => v.trim()),
);
const footerAction = computed<"conclude" | "save" | "create">(() => {
  if (hasCustomer.value) return formDirty.value ? "save" : "conclude";
  return formFilled.value ? "create" : "conclude";
});
const footerLabel = computed(() =>
  footerAction.value === "save" ? "Salvar cadastro" : footerAction.value === "create" ? "Cadastrar cliente" : "Concluir",
);
const memory = computed(() => props.customerLookup?.memory || null);
const identityChips = computed(() =>
  [props.customerPhone, props.customerTaxId, props.customerEmail].map((v) => v.trim()).filter(Boolean),
);

// Reset the shared search field whenever the modal reopens fresh. Sem moldura o
// campo continua montado (a etapa só sai de vista), e o texto dele sai junto.
watch(() => props.open, (open) => {
  if (open) return;
  emit("search", "");
  if (props.inline) searchRef.value?.reset();
});

// O X FECHA SEM SALVAR (beta test de 05/11/2026). Os campos escrevem direto na
// comanda, então o rascunho de um cadastro que não aconteceu (recusado por CPF
// inválido, ou só abandonado) ficava na venda como se fosse o cliente. Ao
// fechar sem salvar, sem escolher e sem remover, o formulário volta a ser o
// que era quando o modal abriu.
type CustomerFields = { name: string; phone: string; taxId: string; email: string };
const draftBaseline = ref<{ fields: CustomerFields; ref: string } | null>(null);
const draftCommitted = ref(false);
function currentFields(): CustomerFields {
  return { name: props.customerName, phone: props.customerPhone, taxId: props.customerTaxId, email: props.customerEmail };
}
function markCommitted() { draftCommitted.value = true; }
watch(() => props.open, (open) => {
  if (open) {
    draftBaseline.value = { fields: currentFields(), ref: props.customerLookup?.ref || "" };
    draftCommitted.value = false;
    return;
  }
  const baseline = draftBaseline.value;
  draftBaseline.value = null;
  if (!baseline || draftCommitted.value) return;
  // Outro cliente associado enquanto o modal estava aberto (busca, decisão):
  // o formulário agora é o dele, e não há rascunho a desfazer.
  if ((props.customerLookup?.ref || "") !== baseline.ref) return;
  const now = currentFields();
  if (now.name !== baseline.fields.name) emit("update:customerName", baseline.fields.name);
  if (now.phone !== baseline.fields.phone) emit("update:customerPhone", baseline.fields.phone);
  if (now.taxId !== baseline.fields.taxId) emit("update:customerTaxId", baseline.fields.taxId);
  if (now.email !== baseline.fields.email) emit("update:customerEmail", baseline.fields.email);
}, { immediate: true });

// A RECUSA TRAZ A TELA DE VOLTA. O "Concluir" fecha o modal e só depois a
// resposta do servidor chega: sem isto, a recusa nasceria atrás de uma tela
// fechada e o operador veria a venda seguir com o cliente errado.
const isReceiptDecision = computed(() => props.customerDecision?.kind === "receipt_identity");
const receiptTitleRef = ref<HTMLElement | null>(null);
const receiptActionRef = ref<{ $el?: HTMLElement } | null>(null);
const decisionCopy = computed(() =>
  props.customerDecision ? customerDecisionCopy(props.customerDecision) : null,
);
watch(() => props.customerDecision, (decision, previous) => {
  if (decision && !props.open) emit("update:open", true);
  if (!decision && previous?.kind === "receipt_identity") emit("update:open", false);
  if (decision?.kind === "receipt_identity") void nextTick(() => receiptTitleRef.value?.focus());
});
// O contato que o painel libera: o que o operador digitou, ou o valor do dono
// quando a recusa veio sem o digitado.
const decisionReleaseValue = computed(
  () => props.customerDecision?.typed || props.customerDecision?.other?.value || "",
);

/**
 * A SEGUNDA palavra, e ela é assimétrica de propósito.
 *
 * Dois gestos aqui não são reversíveis: passar a venda para outro cadastro
 * (troca a identidade fiscal, a faixa de preço e as restrições do pedido) e
 * liberar um contato (apaga o registro do cadastro desativado). Os dois param e
 * perguntam de novo.
 *
 * ⚠️ O que NÃO pergunta de novo é a saída frequente — "Não, é só a nota",
 * "Manter Ana". Ela é um toque, sempre, e é isso que mantém a reconfirmação com
 * significado: fricção no caminho comum vira clique de reflexo, e aí a proteção
 * do caminho raro já não protege nada.
 *
 * `null` = ninguém está sendo perguntado. `""` = a liberação do painel (que não
 * tem valor por linha); qualquer outra string é a linha da lista de candidatos.
 */
const confirmingRelease = ref<string | null>(null);
const confirmingAttend = ref(false);

// A pergunta some quando a recusa muda: uma confirmação pendurada de outra
// decisão seria a pior espécie de sim — o operador respondendo a pergunta que
// não está mais na tela.
watch(() => props.customerDecision, () => {
  confirmingRelease.value = null;
  confirmingAttend.value = false;
});

const receiptPanelRef = ref<HTMLElement | null>(null);
const selectedReceiptOwner = ref("");
const receiptFields = computed(() => (props.customerDecision?.receiptFields || (props.customerDecision?.other ? [{
  field: props.customerDecision.field === "tax_id" ? "tax_id" as const : "email" as const,
  value: props.customerDecision.typed, owner: props.customerDecision.other,
  active: props.customerDecision.candidates?.find(c => c.ref === props.customerDecision?.other?.ref)?.owner_inactive !== true,
}] : [])).map(field => ({ ...field, owner: { ...field.owner, name: field.owner.name || (field.owner.ref ? formatReceiptValue(field.field, field.value) : '') } })));
const receiptOwners = computed(() => [...new Map(receiptFields.value.filter(f => f.owner.ref).map(f => [f.owner.ref, f])).values()]);
const receiptActiveOwners = computed(() => receiptOwners.value.filter(f => f.active !== false));
const receiptNewFieldsLabel = computed(() => receiptFields.value.filter(f => !f.owner.ref).map(f => f.field === 'tax_id' ? 'CPF' : 'e-mail').join(' e '));
const receiptActions = computed(() => {
  const choices: Array<{ ref: string; label: string }> = [];
  if (props.customerDecision?.receiptTaxIdOverwrite) return [{ ref: '__save_confirmed__', label: 'Trocar CPF e vincular ao pedido' }, { ref: '', label: 'Usar dados só neste pedido' }];
  if (props.customerDecision?.receiptCreate) choices.push({ ref: '__create__', label: 'Cadastrar e vincular ao pedido' });
  if (props.customerDecision?.receiptSave) choices.push({ ref: '__save__', label: `Salvar no cadastro de ${props.customerDecision.current?.name || 'cliente'}` });
  for (const field of receiptActiveOwners.value) choices.push({ ref: field.owner.ref,
    label: receiptNewFieldsLabel.value ? `Vincular ${field.owner.name} e salvar ${receiptNewFieldsLabel.value}`
      : receiptOwners.value.length === 1 ? 'Sim, vincular ao pedido' : `Vincular ${field.owner.name}` });
  choices.push({ ref: '', label: 'Usar dados só neste pedido' });
  // Pergunta de sim ou não ("Este pedido é de Fulano?") se responde com as duas
  // palavras que a respondem. Com um lado abrindo em "Sim," e o outro em
  // "Usar…", o operador lê duas ofertas soltas e precisa reconstruir sozinho
  // qual delas é o não — no balcão, com o cliente na frente. O "Não" não
  // acrescenta informação: ele devolve o contraste.
  //
  // A condição é o próprio par na tela, não uma cópia da regra que o monta:
  // enquanto a primeira opção disser "Sim,", a última diz "Não,". Nenhuma
  // mudança lá em cima pode separar os dois sem que isto acompanhe.
  const first = choices[0];
  const last = choices[choices.length - 1];
  if (choices.length === 2 && first !== last && first?.label.startsWith('Sim,')) {
    last!.label = 'Não, usar dados só neste pedido';
  }
  return choices;
});
const receiptTitle = computed(() => {
  if (props.customerDecision?.receiptTaxIdOverwrite) return `Trocar CPF do cadastro${props.customerDecision.receiptTaxIdOverwrite.customerName ? ' de ' + props.customerDecision.receiptTaxIdOverwrite.customerName : ''}?`;
  if (confirmingAttend.value) {
    if (selectedReceiptOwner.value === '__create__') return 'Cadastrar e vincular ao pedido?';
    if (selectedReceiptOwner.value === '__save__') return `Salvar ${receiptNewFieldsLabel.value} no cadastro de ${props.customerDecision?.current?.name || 'cliente'}?`;
    return `Vincular ${receiptOwners.value.find(f => f.owner.ref === selectedReceiptOwner.value)?.owner.name || 'cliente'} ao pedido?`;
  }
  if (props.customerDecision?.receiptCreate) return 'Cadastrar o cliente deste pedido?';
  if (props.customerDecision?.receiptSave && !receiptOwners.value.length) return 'Salvar os dados no cadastro?';
  return receiptOwners.value.length === 1 ? `Este pedido é de ${receiptOwners.value[0]!.owner.name}?` : 'Quem é o cliente deste pedido?';
});
/** O que o "Confirmar cliente" grava no cadastro; vincular sem gravar nada não tem linha. */
const receiptConfirmDetail = computed(() => {
  if (selectedReceiptOwner.value === '__create__') return 'Os dados serão salvos em um novo cadastro.';
  if (selectedReceiptOwner.value.startsWith('__save')) return 'Os dados do cadastro serão alterados.';
  return receiptNewFieldsLabel.value ? `Salvar ${receiptNewFieldsLabel.value} no cadastro escolhido.` : '';
});
function activateReceiptAction(index: number) {
  const action = receiptActions.value[index];
  if (!action || props.lookupBusy) return;
  if (!action.ref) void cancelDecision();
  else chooseReceiptOwner(action.ref);
}
function formatReceiptValue(field: string, value: string) {
  return field === "tax_id" && /^\d{11}$/.test(value)
    ? value.replace(/^(\d{3})(\d{3})(\d{3})(\d{2})$/, "$1.$2.$3-$4") : value;
}
function chooseReceiptOwner(ref: string) {
  if (props.lookupBusy) return;
  selectedReceiptOwner.value = ref;
  confirmingAttend.value = true;
}
function receiptButtons() {
  return [...(receiptPanelRef.value?.querySelectorAll<HTMLButtonElement>("button:not(:disabled)") || [])];
}
watch(confirmingAttend, () => {
  if (isReceiptDecision.value) void nextTick(() => receiptTitleRef.value?.focus());
});
function onReceiptKey(event: KeyboardEvent) {
  if (!isReceiptDecision.value || event.altKey || event.ctrlKey || event.metaKey || event.isComposing) return;
  const key = event.key;
  if (!["1", "2", "3", "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Enter", " ", "Escape"].includes(key)) return;
  event.stopPropagation();
  if (props.lookupBusy || event.repeat) { event.preventDefault(); return; }
  if (key === "Escape") {
    event.preventDefault();
    if (confirmingAttend.value) confirmingAttend.value = false;
    else emit("update:open", false);
    return;
  }
  if (key.startsWith("Arrow")) {
    event.preventDefault();
    const buttons = receiptButtons();
    const current = buttons.indexOf(document.activeElement as HTMLButtonElement);
    const direction = key === "ArrowLeft" || key === "ArrowUp" ? -1 : 1;
    buttons[current < 0 ? (direction > 0 ? 0 : buttons.length - 1) : (current + direction + buttons.length) % buttons.length]?.focus();
  } else if (!confirmingAttend.value && ["1", "2", "3"].includes(key)) {
    event.preventDefault();
    activateReceiptAction(Number(key) - 1);
  }
  // Enter/Space usam o clique nativo do botão focado. Tab mantém a navegação do diálogo.
}

function askRelease(value: string) {
  if (!decisionCopy.value?.release?.prompt) {
    emit("decisionRelease", value);
    return;
  }
  confirmingRelease.value = value;
}
function askConfirm() {
  if (!decisionCopy.value?.requiresConfirmation) {
    emit("decisionConfirm");
    return;
  }
  confirmingAttend.value = true;
}

async function cancelDecision() {
  if (props.lookupBusy) return;
  const decision = props.customerDecision;
  emit("decisionCancel");
  if (decision?.kind !== "existing_customer") return;
  await nextTick();
  const input = decision.field === "phone" ? phoneInputRef : decision.field === "email" ? emailInputRef : taxIdInputRef;
  input.value?.inputRef?.focus();
}

// ESCOLHIDO O CADASTRO, O FOCO VAI AO GESTO QUE SEGUE (#2825). Pelo teclado (F6,
// telefone, seta, Enter), o foco ficava na busca, e o "Concluir" estava a 11 Tabs,
// atrás do formulário inteiro. O cadastro escolhido chega pelo lookup do shell: quando
// ele chega, o foco vai ao "Concluir"; se chegou com uma pergunta (a decisão), vai à
// pergunta, que se responde antes de fechar. O diálogo NÃO fecha sozinho: o operador
// confere quem escolheu (o selo, o formulário, os alertas) e o Enter conclui.
// Só move o foco que ainda está onde o gesto o deixou (a busca, ou lugar nenhum): se o
// operador já foi a outro campo enquanto o cadastro chegava, o foco é dele.
const { reveal } = useNextFocus();
const pickedRef = ref("");
const concludeRef = ref<{ $el?: HTMLElement } | null>(null);
const decisionPanelRef = ref<HTMLElement | null>(null);
function focusStillAtPick() {
  const active = document.activeElement;
  return !active || active === document.body || active.matches("input[aria-label='Buscar cliente']");
}
watch(
  () => [pickedRef.value, props.lookupBusy, props.customerLookup?.ref, props.customerDecision, identityChips.value.length] as const,
  ([picked, busy, lookupRef, decision, contacts]) => {
    if (!picked || busy) return;
    if (!decision && lookupRef !== picked) return;
    // Os contatos do cadastro chegam ao cartão um tique depois do lookup: rolar antes deixava o Continuar abaixo da borda (J12, 375 px).
    const lookup = props.customerLookup;
    if (!decision && !contacts && (lookup?.phone || lookup?.email || lookup?.tax_id)) return;
    pickedRef.value = "";
    if (!focusStillAtPick()) return;
    if (decision) {
      // A pergunta do documento tem o próprio foco (o título); a de contato, o primeiro gesto.
      if (decision.kind !== "receipt_identity") {
        reveal(() => decisionPanelRef.value?.querySelector<HTMLButtonElement>("button:not(:disabled)"), { align: "center" });
      }
      return;
    }
    reveal(() => {
      if (props.inline) return props.concludeTarget?.() ?? null;
      const button = concludeRef.value?.$el as HTMLButtonElement | undefined;
      return button && !button.disabled ? button : null;
    }, { align: "center" });
  },
  { flush: "post" },
);

function onSelect(result: POSCustomerSearchResult) {
  markCommitted();
  pickedRef.value = result.ref;
  emit("selectResult", result);
}
const concludePending = ref(false);
function onConclude() {
  // Uma pergunta aberta na tela não se responde fechando a tela.
  if (props.customerDecision || props.lookupBusy || concludePending.value) return;
  // Nada a salvar (cadastro intocado, ou formulário vazio): concluir só fecha.
  if (footerAction.value === "conclude") {
    emit("update:open", false);
    return;
  }
  concludePending.value = true;
  emit("resolveCustomer", (saved) => {
    concludePending.value = false;
    if (saved) {
      markCommitted();
      emit("update:open", false);
    }
  });
}

// ── Atos NOMEADOS vindos do PosCustomerSearch ───────────────────────────────
// O formulário está sempre na tela: transferir é preencher o campo E levar o
// foco ao próximo dado que falta. Cadastrar continua exigindo o botão próprio.
// CPF sem resultado: o documento vai ao cadastro para revisão. Documento só
// para a nota permanece no fluxo fiscal separado.
function onResolveCpf(cpf: string) {
  emit("update:customerTaxId", cpf);
  void nextTick(() => nameInputRef.value?.inputRef?.focus());
}
// Telefone sem resultado: transfere para o campo do cadastro novo.
function onTransfer(payload: { field: "phone"; value: string }) {
  emit("update:customerPhone", payload.value);
  void nextTick(() => nameInputRef.value?.inputRef?.focus());
}
// Nome sem resultado vai ao formulário; o WhatsApp é o próximo dado que falta.
function onCreateNameOnly(name: string) {
  emit("update:customerName", name);
  void nextTick(() => phoneInputRef.value?.inputRef?.focus());
}

// Foco garantido na BUSCA ao abrir: sem isto o foco inicial do diálogo caía no
// primeiro focável — "Remover cliente", o pior lugar para um Enter distraído.
const searchRef = ref<{ focus: () => void; reset: () => void; seed: (value: string) => void } | null>(null);
const nameInputRef = ref<{ inputRef?: HTMLInputElement } | null>(null);
const phoneInputRef = ref<{ inputRef?: HTMLInputElement } | null>(null);
const emailInputRef = ref<{ inputRef?: HTMLInputElement } | null>(null);
const taxIdInputRef = ref<{ inputRef?: HTMLInputElement } | null>(null);
const bodyRef = ref<HTMLElement | null>(null);
// A PEÇA (#2578): o corpo é um só, com a moldura do diálogo (cabeçalho e pagamento)
// ou sem ela (o cartão do assistente da encomenda).
const [DefineBody, ReuseBody] = createReusableTemplate();
// Ao FECHAR, quem diz para onde o foco vai é quem abriu (`PosTabHeader` devolve ao
// chip e avisa a página, que leva o foco à etapa seguinte do assistente;
// `PosPaymentWorkspace` volta à entrada do cliente). O Reka devolveria o foco,
// DEPOIS da animação de saída, a quem estava com ele na abertura, e passaria por
// cima dessa escolha: no assistente da encomenda, aberto pelo chip, o foco voltava
// ao chip em vez de ir ao dia (#2778).
function onCloseAutoFocus(event: Event) {
  event.preventDefault();
}
// O foco de quem chega: a busca (com o texto que veio da venda), ou o nome do
// cadastro já associado. Sem moldura, quem chega é a etapa (`entry`, pelo `useNextFocus`).
function entry(): HTMLElement | null {
  if (isReceiptDecision.value) return receiptTitleRef.value;
  if (hasCustomer.value) return nameInputRef.value?.inputRef ?? null;
  if (props.seedQuery) searchRef.value?.seed(props.seedQuery);
  return bodyRef.value?.querySelector<HTMLElement>("input[aria-label='Buscar cliente']") ?? null;
}
// Sem cadastro e sem nada escrito, não há o que concluir.
const canConclude = computed(() =>
  !props.customerDecision && !props.lookupBusy && !concludePending.value && (footerAction.value !== "conclude" || hasCustomer.value),
);
defineExpose({ entry, conclude: onConclude, canConclude, concludePending });
function onOpenAutoFocus(event: Event) {
  event.preventDefault();
  void nextTick(() => entry()?.focus());
}

// Confirmação visual do cadastro criado agora: "Cliente novo · CPF ···789-00".
const newCustomerNote = computed(() => {
  if (!props.resolvedNew) return "";
  const tail = cpfTail(props.customerTaxId);
  return tail ? `Cliente novo · CPF ${tail}` : "Cliente novo";
});
</script>

<template>
  <DefineBody>
      <div ref="bodyRef">
        <!-- `grid-cols-1` (uma coluna `minmax(0, 1fr)`), não a coluna `auto` implícita:
             coluna `auto` não fica menor que o conteúdo mínimo dos itens, e um texto que
             corta com reticências (`truncate`) conta a frase inteira como mínimo. Com o
             contato longo (telefone, CPF e e-mail) o diálogo do balcão crescia 124 px para
             fora (#2885). A coluna fica na largura do diálogo; quem não cabe quebra ou corta. -->
        <div class="grid grid-cols-1 gap-5">
          <!-- 1 · A PERGUNTA — e ela vem antes do resto porque é o que trava
               a venda. Duas situações, uma forma: o sistema NÃO decide sozinho.

               · o WhatsApp digitado já é de outro cadastro (trocar de cliente é
                 legítimo, mas pela porta da frente — nunca como efeito colateral
                 de digitar num formulário de edição);
               · o contato do cliente associado vai mudar (o telefone errado
                 finalmente tem conserto no balcão, com os dois valores ditos
                 antes de acontecer).

               Âmbar porque é ATENÇÃO, não destruição — a paleta do operador é
               neutra e cor aqui só existe por função. -->
          <div v-if="isReceiptDecision && decisionCopy" ref="receiptPanelRef" class="grid gap-4" data-receipt-choice aria-live="polite">
            <template v-if="!confirmingAttend">
              <div v-if="customerDecision?.receiptTaxIdOverwrite" class="grid gap-1 text-sm">
                <p>Atual: {{ formatReceiptValue('tax_id', customerDecision.receiptTaxIdOverwrite.from) }}</p>
                <p>Novo: {{ formatReceiptValue('tax_id', customerDecision.receiptTaxIdOverwrite.to) }}</p>
              </div>
              <div class="grid gap-3">
                <div v-for="field in receiptFields" :key="field.field" class="grid gap-1">
                  <p class="text-xs text-muted-foreground">{{ field.field === 'tax_id' ? 'CPF na nota' : 'Enviar por e-mail' }}</p>
                  <p class="text-sm break-all">{{ formatReceiptValue(field.field, field.value) }}</p>
                  <p v-if="receiptOwners.length > 1 && field.owner.ref" class="text-sm font-medium">{{ field.owner.name }}{{ field.active === false ? ' (inativo)' : '' }}</p>
                </div>
                <div v-if="receiptOwners.length === 1">
                  <p class="text-xs text-muted-foreground">Cadastro encontrado</p>
                  <p class="text-sm font-medium">{{ receiptOwners[0]!.owner.name }}{{ receiptOwners[0]!.active === false ? ' (inativo)' : '' }}</p>
                </div>
                <p v-if="customerDecision?.current" class="text-xs text-muted-foreground">Cliente do pedido: {{ customerDecision.current.name }}</p>
              </div>
              <div class="grid gap-2">
                <NuxtButton v-for="(action, index) in receiptActions" :key="action.ref" type="button" color="neutral" variant="outline" class="min-h-12 h-auto justify-between whitespace-normal py-3 text-left" :disabled="lookupBusy" :aria-keyshortcuts="String(index + 1)" @click="activateReceiptAction(index)">
                  {{ action.label }} <kbd aria-hidden="true" class="text-xs opacity-70">{{ index + 1 }}</kbd>
                </NuxtButton>
              </div>
            </template>
            <template v-else>
              <!-- Sem previsão de preço: se o cadastro mudar o total, a venda para e a
                   tela diz o total novo (`resumeSaleAfterDetour`); se não mudar, não há o
                   que avisar. -->
              <p v-if="receiptConfirmDetail" class="text-xs text-muted-foreground">{{ receiptConfirmDetail }}</p>
              <div class="grid gap-2">
                <NuxtButton type="button" color="neutral" variant="outline" class="min-h-12" :disabled="lookupBusy" @click="$emit('decisionConfirm', selectedReceiptOwner)">Confirmar cliente</NuxtButton>
                <NuxtButton type="button" color="neutral" variant="outline" class="min-h-12" :disabled="lookupBusy" @click="confirmingAttend = false">Voltar</NuxtButton>
              </div>
            </template>
            <p class="text-xs text-muted-foreground">{{ confirmingAttend ? '' : '1–' + receiptActions.length + ' escolher · ' }}Tab / ↑ ↓ navegar<br>Enter acionar · Esc voltar</p>
          </div>
          <div
            v-if="customerDecision && decisionCopy && !isReceiptDecision"
            ref="decisionPanelRef"
            class="grid gap-3 rounded-md border border-warning/60 bg-warning/10 p-4"
            role="alertdialog"
            aria-live="assertive"
          >
            <p class="flex items-center gap-2 text-sm font-semibold text-warning">
              <Icon name="lucide:triangle-alert" class="size-4 shrink-0" />
              {{ decisionCopy.title }}
            </p>
            <p class="text-sm">{{ decisionCopy.body }}</p>

            <!-- A SEGUNDA PALAVRA. Aparece no lugar dos botões, não por cima
                 deles: um overlay sobre um alertdialog empilha duas camadas de
                 atenção e a de baixo some. Aqui o painel troca de pergunta, e a
                 saída de um toque ("não") continua a um toque. -->
            <div
              v-if="confirmingRelease !== null && decisionCopy.release?.prompt"
              class="grid gap-2 rounded-md border border-warning bg-background p-3"
              role="alertdialog"
              aria-live="assertive"
            >
              <p class="text-sm font-medium">{{ decisionCopy.release.prompt }}</p>
              <div class="grid gap-2 sm:grid-cols-2">
                <NuxtButton
                  type="button"
                  :disabled="customerReleaseBusy"
                  class="h-8 justify-center gap-2"
                  @click="$emit('decisionRelease', confirmingRelease); confirmingRelease = null"
                >
                  <Icon
                    :name="customerReleaseBusy ? 'lucide:loader-circle' : decisionCopy.release.icon"
                    class="size-4 shrink-0"
                    :class="customerReleaseBusy ? 'animate-spin' : ''"
                  />
                  <span class="min-w-0">Sim, liberar</span>
                </NuxtButton>
                <NuxtButton
                  type="button"
                  color="neutral" variant="outline"
                  class="h-8 justify-center gap-2"
                  @click="confirmingRelease = null"
                >
                  <Icon name="lucide:undo-2" class="size-4 shrink-0" />
                  <span class="min-w-0">Não liberar</span>
                </NuxtButton>
              </div>
            </div>

            <div
              v-else-if="confirmingAttend && decisionCopy.confirmPrompt"
              class="grid gap-2 rounded-md border border-warning bg-background p-3"
              role="alertdialog"
              aria-live="assertive"
            >
              <p class="text-sm font-medium">{{ decisionCopy.confirmPrompt }}</p>
              <div class="grid gap-2 sm:grid-cols-2">
                <NuxtButton
                  type="button"
                  class="h-8 justify-center gap-2"
                  @click="confirmingAttend = false; $emit('decisionConfirm')"
                >
                  <Icon :name="decisionCopy.confirmIcon" class="size-4 shrink-0" />
                  <span class="min-w-0">Sim, tenho certeza</span>
                </NuxtButton>
                <NuxtButton
                  type="button"
                  color="neutral" variant="outline"
                  class="h-8 justify-center gap-2"
                  @click="confirmingAttend = false"
                >
                  <Icon name="lucide:undo-2" class="size-4 shrink-0" />
                  <span class="min-w-0">Voltar</span>
                </NuxtButton>
              </div>
            </div>

            <!-- Sem UM campo culpado (dois ou mais intrusos, por campos
                 diferentes): a escolha é por LINHA. Antes disto o payload rico
                 já chegava do servidor e virava um toast que sumia. -->
            <ul
              v-if="customerDecision.kind === 'candidate_list' && confirmingRelease === null && !confirmingAttend"
              class="grid gap-2"
            >
              <li
                v-for="row in (customerDecision.candidates || [])"
                :key="row.ref"
                class="flex items-center gap-3 rounded-md border bg-background p-2"
              >
                <div class="min-w-0 flex-1">
                  <!-- Linha sem rosto: o nome do servidor é vazio ou o rótulo
                       de espera ("Cliente 0011"). Mostrá-lo aqui apresentaria um
                       dado guardado como se fosse gente. -->
                  <p class="truncate text-sm font-medium">
                    {{ row.owner_unnamed ? 'Sem nome' : row.name }}
                    <span v-if="row.is_current" class="text-xs font-normal text-muted-foreground">· na comanda</span>
                    <span v-else-if="row.owner_inactive" class="text-xs font-normal text-muted-foreground">· desativado</span>
                    <span v-else-if="row.owner_unnamed" class="text-xs font-normal text-muted-foreground">· só o dado, sem cadastro</span>
                  </p>
                  <p class="truncate text-xs text-muted-foreground">{{ candidateSubtitle(row) }}</p>
                </div>
                <!-- Dono DESATIVADO não se atende: ele não aparece nem na
                     busca. A linha ficava com um botão desabilitado e nada
                     mais — o nome de quem segura o contato, e zero saída.
                     Liberar é a saída que o merge não dá. -->
                <NuxtButton
                  v-if="row.owner_inactive && decisionCopy.release"
                  type="button"
                  size="md"
                  :disabled="customerReleaseBusy"
                  class="h-9 shrink-0 gap-2"
                  @click="askRelease(candidateValue(row, customerDecision.field))"
                >
                  <Icon
                    :name="customerReleaseBusy ? 'lucide:loader-circle' : decisionCopy.release.icon"
                    class="size-4 shrink-0"
                    :class="customerReleaseBusy ? 'animate-spin' : ''"
                  />
                  {{ decisionCopy.release.label }}
                </NuxtButton>
                <!-- Linha SEM ROSTO: um dado guardado sozinho, não uma pessoa.
                     "Atender este" aqui trocaria o cliente do pedido por uma
                     ficha vazia e perderia quem está na comanda — o erro crasso
                     que a lista deixava a um toque de distância. O que se faz
                     com um dado solto é entregá-lo a quem é dele. -->
                <NuxtButton
                  v-else-if="row.owner_unnamed && !row.is_current && customerDecision.current"
                  type="button"
                  size="md"
                  :disabled="customerMergeBusy"
                  class="h-9 shrink-0 gap-2"
                  @click="$emit('decisionMerge', row)"
                >
                  <Icon
                    :name="customerMergeBusy ? 'lucide:loader-circle' : 'lucide:user-round-check'"
                    class="size-4 shrink-0"
                    :class="customerMergeBusy ? 'animate-spin' : ''"
                  />
                  É de {{ firstNameOf(customerDecision.current.name) }}
                </NuxtButton>
                <NuxtButton
                  v-else
                  type="button"
                  size="md"
                  :color="row.is_current ? 'neutral' : 'primary'"
                  :variant="row.is_current ? 'outline' : 'solid'"
                  :disabled="row.owner_inactive || row.owner_unnamed"
                  class="h-9 shrink-0 gap-2"
                  @click="$emit('decisionPick', row)"
                >
                  <Icon name="lucide:user-round-check" class="size-4 shrink-0" />
                  Atender este
                </NuxtButton>
              </li>
            </ul>

            <!-- LIBERAR — a saída do contato preso num cadastro desativado, e a
                 ação PRINCIPAL desse caso: atender não existe (o dono não
                 aparece na busca) e unificar o Core recusa. Na lista ela mora
                 na linha; aqui, em cima do par que fica. -->
            <NuxtButton
              v-if="decisionCopy.release && customerDecision.kind !== 'candidate_list' && confirmingRelease === null && !confirmingAttend"
              type="button"
              :disabled="customerReleaseBusy"
              class="h-8 w-full justify-center gap-2"
              @click="askRelease(decisionReleaseValue)"
            >
              <Icon
                :name="customerReleaseBusy ? 'lucide:loader-circle' : decisionCopy.release.icon"
                class="size-4 shrink-0"
                :class="customerReleaseBusy ? 'animate-spin' : ''"
              />
              <span class="min-w-0 truncate">{{ decisionCopy.release.label }}</span>
            </NuxtButton>

            <!-- O par que fica, e a unificação. A ORDEM é a hierarquia.
                 Quando o par já tem um caminho para a frente ("Atender
                 Fulano"), unificar é a terceira saída: discreta, por último.
                 Quando não tem — o dono do valor é um dado solto, sem rosto, e
                 entregá-lo ao cliente da comanda é a única coisa que resolve —
                 ela sobe para o primeiro lugar e vira o botão principal. Um
                 painel cuja única saída é um botão fantasma embaixo é como o
                 operador ficou preso: dois botões grandes, nenhum resolvendo. -->
            <!-- ⚠️ Dois blocos, e não um com `order-last`: `order` do CSS move
                 a PINTURA e não o DOM, e o DOM é a ordem do Tab e a ordem que o
                 leitor de tela anuncia. Um único botão reposicionado por classe
                 ficaria certo aos olhos e primeiro no teclado, justo no painel
                 em que o primeiro do teclado é o gesto grande. -->
            <NuxtButton
              v-if="decisionCopy.merge && !decisionCopy.confirmLabel && confirmingRelease === null && !confirmingAttend"
              type="button"
              :disabled="customerMergeBusy"
              class="h-8 w-full justify-center gap-2"
              @click="$emit('decisionMerge')"
            >
              <Icon
                :name="customerMergeBusy ? 'lucide:loader-circle' : decisionCopy.merge.icon"
                class="size-4 shrink-0"
                :class="customerMergeBusy ? 'animate-spin' : ''"
              />
              <span class="min-w-0 truncate">{{ decisionCopy.merge.label }}</span>
            </NuxtButton>

            <div
              v-if="confirmingRelease === null && !confirmingAttend"
              class="grid gap-2"
              :class="decisionCopy.confirmLabel ? 'sm:grid-cols-2' : ''"
            >
              <NuxtButton
                v-if="isReceiptDecision"
                ref="receiptActionRef"
                type="button"
                :disabled="lookupBusy"
                class="h-8 justify-center gap-2"
                @click="cancelDecision"
              >
                <Icon :name="decisionCopy.cancelIcon" class="size-4 shrink-0" />
                <span class="min-w-0 truncate">{{ decisionCopy.cancelLabel }}</span>
              </NuxtButton>
              <NuxtButton
                v-if="decisionCopy.confirmLabel"
                type="button"
                :disabled="lookupBusy"
                :color="isReceiptDecision ? 'neutral' : 'primary'"
                :variant="isReceiptDecision ? 'outline' : 'solid'"
                class="h-8 justify-center gap-2"
                @click="askConfirm()"
              >
                <Icon :name="decisionCopy.confirmIcon" class="size-4 shrink-0" />
                <span class="min-w-0 truncate">{{ decisionCopy.confirmLabel }}</span>
              </NuxtButton>
              <NuxtButton v-if="!isReceiptDecision" type="button" color="neutral" variant="outline" class="h-8 justify-center gap-2" @click="cancelDecision">
                <Icon :name="decisionCopy.cancelIcon" class="size-4 shrink-0" />
                <span class="min-w-0 truncate">{{ decisionCopy.cancelLabel }}</span>
              </NuxtButton>
            </div>

            <!-- A TERCEIRA saída: os dois cadastros são a MESMA pessoa. Aqui o
                 par já tem um caminho para a frente ("Atender Bruno"), então
                 unificar vem por último e discreta — não é o caminho comum. -->
            <NuxtButton
              v-if="decisionCopy.merge && decisionCopy.confirmLabel && confirmingRelease === null && !confirmingAttend"
              type="button"
              color="neutral" variant="ghost"
              :disabled="customerMergeBusy"
              class="h-8 w-full justify-center gap-2"
              @click="$emit('decisionMerge')"
            >
              <Icon
                :name="customerMergeBusy ? 'lucide:loader-circle' : decisionCopy.merge.icon"
                class="size-4 shrink-0"
                :class="customerMergeBusy ? 'animate-spin' : ''"
              />
              <span class="min-w-0 truncate">{{ decisionCopy.merge.label }}</span>
            </NuxtButton>
          </div>

          <!-- 2 · the picker, SEMPRE no topo: prominent search + rich results
               list. Enter decide (seleciona / cria por CPF / transfere / nomeia
               o cadastro só com o nome / conclui). Escolher um resultado ou
               transferir preenche o formulário logo abaixo — não há painel para
               trocar. -->
          <PosCustomerSearch
            v-if="!isReceiptDecision"
            ref="searchRef"
            :results="searchResults"
            :busy="searchBusy"
            :error="searchError"
            :has-customer-ref="hasCustomer"
            :pending-name="hasCustomer ? '' : customerName"
            :nested="inline"
            @search="$emit('search', $event)"
            @select="onSelect"
            @resolve-cpf="onResolveCpf"
            @transfer="onTransfer"
            @create-name-only="onCreateNameOnly"
            @conclude="onConclude"
          />

          <!-- 3 · UMA estrutura: selo de estado + o MESMO formulário para
               existente e novo. O selo é a única diferença nítida —
               abas "buscar × cadastrar" faziam o operador escolher um modo
               antes de saber se a pessoa já tinha cadastro. -->
          <!-- O cartão mede a si mesmo (`@container`), não a janela (#2885): no celular
               o selo com o nome e o "Remover cliente" não cabem lado a lado, e a linha
               que não quebrava empurrava o diálogo inteiro 90 px para fora da tela.
               Estreito, o botão desce para baixo do selo e o selo quebra linha em vez
               de cortar o nome; largo (o balcão), tudo como sempre foi. -->
          <!-- Dentro do cartão da etapa ou do diálogo, o bloco é cartão `soft`, sem borda (D1),
               e o campo dentro dele fica branco no claro (regra do kit, DEV-2026-1442). -->
          <NuxtCard
            v-if="!isReceiptDecision"
            variant="soft"
            :ui="{ body: '@container grid grid-cols-1 gap-3' }"
            data-customer-state
          >
            <div class="flex flex-col items-start gap-3 @sm:flex-row @sm:justify-between" data-customer-state-header>
              <div class="min-w-0 self-stretch @sm:self-auto">
                <p class="flex items-center gap-1.5 text-base font-semibold" role="status">
                  <Icon
                    :name="hasCustomer ? 'lucide:user-check' : 'lucide:user-round-plus'"
                    class="size-4 shrink-0"
                    :class="hasCustomer ? 'text-primary' : 'text-muted-foreground'"
                  />
                  <span class="min-w-0 wrap-anywhere">{{ stateBadge }}</span>
                  <span
                    v-if="newCustomerNote"
                    class="inline-flex shrink-0 items-center gap-1 rounded-full bg-primary/10 px-2 py-0.5 text-xs font-medium text-(--primary-ink)"
                  >
                    <Icon name="lucide:sparkles" class="size-3" />
                    {{ newCustomerNote }}
                  </span>
                </p>
                <p v-if="hasCustomer && identityChips.length" class="mt-0.5 text-sm tabular-nums text-muted-foreground wrap-anywhere @sm:truncate">
                  {{ identityChips.join(" · ") }}
                </p>
                <p v-else-if="!hasCustomer" class="mt-0.5 text-sm text-muted-foreground">
                  Preencha o que souber; só o nome já basta.
                </p>
              </div>
              <NuxtButton v-if="hasCustomer" type="button" color="neutral" variant="outline" size="md" class="shrink-0 text-destructive" @click="markCommitted(); $emit('clear')">
                <Icon name="lucide:user-x" class="size-4" />
                Remover cliente
              </NuxtButton>
            </div>
            <!-- Guestman memory (warmer than Odoo's raw "All Orders"): favourite +
                 last order, one tap to apply. -->
            <div v-if="hasCustomer && memory && (memory.favorite_item?.sku || memory.last_order_items?.length || memory.total_orders)" class="flex flex-wrap items-center gap-2">
              <span v-if="memory.total_orders" class="rounded-full bg-muted px-2 py-0.5 text-xs font-medium text-muted-foreground">
                {{ memory.total_orders }} {{ memory.total_orders === 1 ? "pedido" : "pedidos" }}
              </span>
              <NuxtButton v-if="memory.favorite_item?.sku" type="button" color="neutral" variant="outline" size="md" @click="$emit('applyCustomerFavorite')">
                <Icon name="lucide:heart" class="size-3.5" /> Favorito
              </NuxtButton>
              <NuxtButton v-if="memory.last_order_items?.length" type="button" color="neutral" variant="outline" size="md" @click="$emit('repeatCustomerLastOrder')">
                <Icon name="lucide:rotate-ccw" class="size-3.5" /> Último pedido
              </NuxtButton>
            </div>

            <!-- Alertas do balcão: só existem quando há dado (a tela não cresce à toa).
                 Restrição alimentar é SEGURANÇA — sempre visível, cor funcional. -->
            <div v-if="hasCustomer && (customerLookup?.dietary_restrictions || customerLookup?.group_discount_label || customerLookup?.is_birthday_today || customerLookup?.is_birthday_month)" class="flex flex-wrap items-center gap-2">
              <span v-if="customerLookup?.dietary_restrictions" class="inline-flex items-center gap-1 rounded-full border border-warning/50 bg-warning/10 px-2 py-0.5 text-xs font-medium text-warning">
                <Icon name="lucide:triangle-alert" class="size-3.5" /> {{ customerLookup.dietary_restrictions }}
              </span>
              <!-- O grupo do cliente tem desconto no balcão: o motor aplica sozinho. -->
              <UiBadge
                v-if="customerLookup?.group_discount_label"
                variant="secondary"
                :title="`Desconto do grupo ${customerLookup.group_discount_label}, aplicado sozinho na venda`"
              >
                <Icon name="lucide:tag" /> {{ customerLookup.group_discount_label }}
              </UiBadge>
              <!-- Selo em latão: o texto escreve com a tinta `--primary-ink` (o latão puro
                   sobre latão a 10%, no cartão já tingido, media 4,09:1; a tinta mede 4,75:1),
                   e maiúscula só na primeira letra, como todo selo (#2894). -->
              <span v-if="customerLookup?.is_birthday_today" class="inline-flex items-center gap-1 rounded-2xl border border-primary/50 bg-primary/10 px-2 py-0.5 text-xs font-medium text-(--primary-ink)" data-customer-birthday-today>
                🎂 Aniversário hoje{{ customerLookup?.birthday_promo_label ? ` · ${customerLookup.birthday_promo_label}` : "" }}
              </span>
              <span v-else-if="customerLookup?.is_birthday_month" class="inline-flex items-center gap-1 rounded-full bg-muted px-2 py-0.5 text-xs font-medium text-muted-foreground">
                🎂 Aniversariante do mês ({{ customerLookup?.birthday_display }})
              </span>
            </div>

            <!-- 4 · the form — o MESMO para existente e novo. O e-mail daqui é
                 o do CADASTRO, e só grava no "Salvar cadastro"; o e-mail do
                 comprovante desta venda mora na tela de pagamento. -->
            <div class="grid gap-3 sm:grid-cols-2">
              <label class="grid gap-1.5 text-sm">
                <span class="font-medium text-muted-foreground">Nome</span>
                <UiInput ref="nameInputRef" :model-value="customerName" placeholder="Nome no balcão" @update:model-value="$emit('update:customerName', String($event || ''))" />
              </label>
              <label class="grid gap-1.5 text-sm">
                <span class="font-medium text-muted-foreground">WhatsApp</span>
                <UiInput ref="phoneInputRef" :model-value="customerPhone" inputmode="tel" placeholder="(43) 99999-0000" @update:model-value="$emit('update:customerPhone', String($event || ''))" />
              </label>
              <label class="grid gap-1.5 text-sm">
                <span class="font-medium text-muted-foreground">CPF/CNPJ</span>
                <UiInput ref="taxIdInputRef" :model-value="customerTaxId" inputmode="numeric" placeholder="Documento do cadastro" @update:model-value="$emit('update:customerTaxId', String($event || ''))" />
              </label>
              <label class="grid gap-1.5 text-sm">
                <span class="font-medium text-muted-foreground">E-mail</span>
                <UiInput ref="emailInputRef" :model-value="customerEmail" type="email" placeholder="cliente@email.com" @update:model-value="$emit('update:customerEmail', String($event || ''))" />
              </label>
            </div>

            <!-- 5 · PADRÕES do cliente: valem NESTA venda, na hora, e nas
                 próximas. Liga E desliga aqui — "hoje não" é desmarcar na
                 venda; "nunca mais" é desligar AQUI. Com cadastro, grava no
                 perfil; sem cadastro, o rascunho viaja no "Cadastrar cliente".
                 INTERRUPTORES, não botões-com-check: padrão é ESTADO ("sempre
                 assim"), e o switch diz de longe se está ligado. -->
            <div class="grid gap-2 border-t pt-3" :class="hasCustomer ? 'border-primary/20' : ''" data-customer-defaults>
              <p class="text-xs font-medium uppercase tracking-wide text-muted-foreground">Padrões deste cliente</p>
              <p class="text-xs text-muted-foreground">Vale nesta venda e nas próximas.</p>
              <NuxtCard variant="soft" :ui="{ body: 'grid divide-y p-0 sm:p-0' }" data-customer-defaults-list>
                <label class="flex cursor-pointer items-center justify-between gap-3 px-3 py-2 text-sm">
                  <span class="flex min-w-0 items-center gap-2 font-medium">
                    <Icon name="lucide:id-card" class="size-4 shrink-0 text-muted-foreground" />
                    CPF na nota
                  </span>
                  <UiSwitch
                    :model-value="prefOn('cpf_na_nota')"
                    :disabled="profileSaving"
                    aria-label="CPF na nota"
                    @update:model-value="setProfilePref('cpf_na_nota', $event)"
                  />
                </label>
                <label class="flex cursor-pointer items-center justify-between gap-3 px-3 py-2 text-sm">
                  <span class="flex min-w-0 items-center gap-2 font-medium">
                    <Icon name="lucide:mail" class="size-4 shrink-0 text-muted-foreground" />
                    Nota por e-mail
                  </span>
                  <UiSwitch
                    :model-value="prefOn('email_receipt')"
                    :disabled="profileSaving"
                    aria-label="Nota por e-mail"
                    @update:model-value="setProfilePref('email_receipt', $event)"
                  />
                </label>
              </NuxtCard>
              <!-- A resposta à pergunta do dono, visível: o fechamento da venda
                   LIGA o padrão sozinho (`_remember_fiscal_prefs` só liga);
                   desligar é gesto daqui. -->
              <p class="text-xs text-muted-foreground">Usar CPF ou e-mail numa venda liga o padrão sozinho; desligar é aqui.</p>
              <template v-if="hasCustomer">
                <label class="grid gap-1 text-sm">
                  <span class="text-xs font-medium text-muted-foreground">Restrições alimentares</span>
                  <UiInput v-model="profileDraft.dietary_restrictions" placeholder="Ex: alérgico a nozes" @blur="saveProfileText" />
                </label>
                <label class="grid gap-1 text-sm">
                  <span class="text-xs font-medium text-muted-foreground">Observações do balcão</span>
                  <NuxtTextarea v-model="profileDraft.notes" :rows="2" class="w-full" placeholder="Ex: prefere pão bem assado; busca às 17h" @blur="saveProfileText" />
                </label>
              </template>
              <p v-else class="text-xs text-muted-foreground">Restrições e observações ficam disponíveis depois de cadastrar.</p>
            </div>
          </NuxtCard>
        </div>
      </div>
  </DefineBody>

  <!-- SEM MOLDURA (#2578): só o corpo, no cartão da etapa Cliente. O gesto que
       conclui é um só, o Continuar do assistente, como nas outras etapas. -->
  <div v-if="inline" data-pos-customer-inline>
    <ReuseBody />
  </div>
  <!-- A decisão do documento usa largura compacta; o cadastro mantém seu formulário.
       As teclas da decisão (1 2 3, setas, Enter, Esc) são ouvidas na captura do
       conteúdo inteiro, inclusive com o foco no título. -->
  <NuxtModal
    v-else
    :open="open"
    :title="isReceiptDecision ? receiptTitle : 'Cliente'"
    :description="isReceiptDecision ? undefined : 'Busque por nome, telefone, CPF ou e-mail. Depois, escolha um cadastro ou crie um novo.'"
    :content="{ onOpenAutoFocus, onCloseAutoFocus, ...({ onKeydownCapture: onReceiptKey } as object) }"
    :ui="{ content: isReceiptDecision ? 'w-[calc(100%-2rem)] max-w-[360px] sm:max-w-[360px]' : 'sm:max-w-lg', title: isReceiptDecision ? 'pr-4 text-left' : undefined }"
    data-pos-customer-modal
    @update:open="$emit('update:open', Boolean($event))"
  >
    <template #title>
      <span ref="receiptTitleRef" :tabindex="isReceiptDecision ? -1 : undefined" class="outline-none" data-pos-customer-title>{{ isReceiptDecision ? receiptTitle : "Cliente" }}</span>
    </template>
    <template #body>
      <ReuseBody />
    </template>
    <template v-if="!isReceiptDecision" #footer>
      <NuxtButton
        ref="concludeRef"
        size="xl"
        block
        color="primary"
        :label="footerLabel"
        :loading="concludePending"
        :disabled="Boolean(customerDecision) || lookupBusy || concludePending"
        data-pos-customer-conclude
        @click="onConclude"
      />
    </template>
  </NuxtModal>
</template>
