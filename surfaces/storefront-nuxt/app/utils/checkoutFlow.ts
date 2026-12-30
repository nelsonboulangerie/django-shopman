import { compactText, formatCount } from './display'
import type { CheckoutFormState, FulfillmentType } from './checkoutPayload'
import type { CheckoutProjection, PickupSlotProjection, Action } from '~/types/shopman'

export type CheckoutStep = 'fulfillment' | 'address' | 'when' | 'payment'

// Ordem canônica dos campos do checkout, de cima para baixo no fluxo — usada para
// escolher QUAL erro trazer ao cliente primeiro quando um gate de validação falha.
export const CHECKOUT_FIELD_ORDER = [
  'name', 'phone',
  'fulfillment_type',
  'delivery_address', 'fiscal_tax_id',
  'delivery_date', 'delivery_time_slot',
  'payment_method', 'recipient_name', 'recipient_phone'
] as const

export interface CheckoutFieldError {
  key: string
  message: string
}

// Primeiro erro a exibir (por prioridade de fluxo, com fallback pro que houver).
// O gate de validação nunca pode falhar em silêncio: essa mensagem "vem até o
// cliente" (toast) em vez de ficar quietinha num campo fora da tela.
export function firstCheckoutError (
  errors: Record<string, string>,
  order: readonly string[] = CHECKOUT_FIELD_ORDER
): CheckoutFieldError | null {
  for (const key of order) {
    if (errors[key]) return { key, message: errors[key]! }
  }
  const fallback = Object.keys(errors).find(key => errors[key])
  return fallback ? { key: fallback, message: errors[fallback]! } : null
}
export type CheckoutSectionState = 'done' | 'current' | 'upcoming' | 'blocked' | 'error'
export type ClosedDateEntry = string | { date?: string, from?: string, to?: string }
export type DatepickerDisabledDate = Date | { start: Date | null, end: Date | null }

export interface CheckoutDateBounds {
  minDate: Date
  maxDate: Date
  todayValue: string
  tomorrowValue: string
  maxDateValue: string
  /** Primeira data que o pedido pode ter: hoje, ou a fornada da sacola quando
   *  ela sai depois de hoje (um pedido, uma data). */
  floorValue: string
}

export interface CheckoutQuickDateOption {
  label: string
  value: string
  disabled: boolean
}

export interface CheckoutStepStateInput {
  step: CheckoutStep
  steps: CheckoutStep[]
  activeStep: CheckoutStep
  fieldErrors: Record<string, string>
  action?: Action | null
}

export interface CheckoutStepSummaryInput {
  step: CheckoutStep
  form: CheckoutFormState
  availableFulfillment: FulfillmentType[]
  savedAddressesCount: number
  fieldErrors: Record<string, string>
  activeStep: CheckoutStep
  fulfillmentLabel: string
  addressSummary: string
  whenSummary: string
  paymentMethodLabel: string
  action?: Action | null
}

export const checkoutStepLabels: Record<CheckoutStep, string> = {
  fulfillment: 'Como receber',
  address: 'Endereço de entrega',
  when: 'Quando',
  payment: 'Pagamento'
}

export const checkoutStepIcons: Record<CheckoutStep, string> = {
  fulfillment: 'lucide:package-check',
  address: 'lucide:map-pin',
  when: 'lucide:clock',
  payment: 'lucide:credit-card'
}

export function localDateValue (value: Date): string {
  const year = value.getFullYear()
  const month = `${value.getMonth() + 1}`.padStart(2, '0')
  const day = `${value.getDate()}`.padStart(2, '0')
  return `${year}-${month}-${day}`
}

export function parseLocalDate (value: string): Date | null {
  const [year, month, day] = value.split('-').map(Number)
  if (!year || !month || !day) return null
  const date = new Date(year, month - 1, day)
  date.setHours(0, 0, 0, 0)
  return date
}

/**
 * O "agora" do checkout: a meia-noite do HOJE DA LOJA (`checkout.today`, escrito pelo
 * servidor no fuso dela). "Hoje", "Amanhã" e os limites do calendário saem daqui. O
 * relógio do aparelho só entra quando a projeção ainda não chegou ou veio sem a data:
 * aparelho com o relógio errado, ou em outro fuso, mostrava "Hoje" no dia errado, e a
 * cliente só descobria no envio (plano EXCELENCIA-STOREFRONT, P2-08).
 */
export function checkoutNow (checkout?: Pick<CheckoutProjection, 'today'> | null): Date {
  return (checkout?.today ? parseLocalDate(checkout.today) : null) || new Date()
}

/** O hoje da loja em ISO (`AAAA-MM-DD`), para as contas de data da sacola. */
export function checkoutTodayValue (checkout?: Pick<CheckoutProjection, 'today'> | null): string {
  return localDateValue(startOfCheckoutDay(checkoutNow(checkout)))
}

export function startOfCheckoutDay (now = new Date()): Date {
  const date = new Date(now)
  date.setHours(0, 0, 0, 0)
  return date
}

export function checkoutDateBounds (
  checkout: Pick<CheckoutProjection, 'max_preorder_days'> | null | undefined,
  now = new Date(),
  cartFloorValue = ''
): CheckoutDateBounds {
  const today = startOfCheckoutDay(now)
  const todayValue = localDateValue(today)
  // A sacola presa a uma fornada futura não vira pedido de antes dela: o
  // calendário começa no dia da fornada. Piso no passado (ou ilegível) não
  // conta: hoje continua sendo o começo.
  const floorDate = cartFloorValue > todayValue ? parseLocalDate(cartFloorValue) : null
  const minDate = floorDate || today
  const maxDate = new Date(today)
  // A janela é a da casa (`max_preorder_days`, o mesmo teto que o servidor
  // confere no commit e que a home promete). Sem a projection, o calendário não
  // inventa número: só o dia de hoje.
  maxDate.setDate(maxDate.getDate() + (checkout?.max_preorder_days ?? 0))

  const tomorrowDate = new Date(today)
  tomorrowDate.setDate(tomorrowDate.getDate() + 1)

  return {
    minDate,
    maxDate,
    todayValue,
    tomorrowValue: localDateValue(tomorrowDate),
    maxDateValue: localDateValue(maxDate),
    floorValue: floorDate ? localDateValue(floorDate) : todayValue
  }
}

export function isClosedDateEntry (entry: unknown): entry is ClosedDateEntry {
  if (typeof entry === 'string') return !!entry
  if (!entry || typeof entry !== 'object') return false
  const candidate = entry as Record<string, unknown>
  return typeof candidate.date === 'string' || typeof candidate.from === 'string' || typeof candidate.to === 'string'
}

export function parseClosedDateEntries (closedDatesJson: string | null | undefined): ClosedDateEntry[] {
  try {
    const parsed = JSON.parse(closedDatesJson || '[]')
    return Array.isArray(parsed) ? parsed.filter(isClosedDateEntry) : []
  } catch {
    // silêncio-deliberado: o JSON é do servidor (json.dumps); data fechada o servidor recusa no date_refusal
    return []
  }
}

export function datepickerDisabledDates (
  entries: ClosedDateEntry[],
  closedWeekdays: number[] | readonly number[] = [],
  endedDate = ''
): Array<DatepickerDisabledDate | { repeat: { weekdays: number[] } }> {
  const out: Array<DatepickerDisabledDate | { repeat: { weekdays: number[] } }> = entries
    .map(entry => {
      if (typeof entry === 'string') return parseLocalDate(entry)
      if (entry.date) return parseLocalDate(entry.date)
      if (entry.from || entry.to) {
        return {
          start: parseLocalDate(entry.from || ''),
          end: parseLocalDate(entry.to || '')
        }
      }
      return null
    })
    .filter((entry): entry is DatepickerDisabledDate => !!entry)
  const ended = parseLocalDate(endedDate)
  if (ended) out.push(ended)
  // v-calendar usa 1=domingo…7=sábado; converte do índice Python (0=seg…6=dom).
  if (closedWeekdays.length) {
    out.push({ repeat: { weekdays: closedWeekdays.map(index => (index + 1) % 7 + 1) } })
  }
  return out
}

type DateRangeBounds = Pick<CheckoutDateBounds, 'todayValue' | 'maxDateValue'> & Partial<Pick<CheckoutDateBounds, 'floorValue'>>

export function isDateWithinPreorderRange (value: string, bounds: DateRangeBounds): boolean {
  const floor = bounds.floorValue && bounds.floorValue > bounds.todayValue ? bounds.floorValue : bounds.todayValue
  return value >= floor && value <= bounds.maxDateValue
}

export function isClosedDateValue (value: string, entries: ClosedDateEntry[]): boolean {
  return entries.some(entry => {
    if (typeof entry === 'string') return entry === value
    if (entry.date) return entry.date === value
    if (entry.from && entry.to) return value >= entry.from && value <= entry.to
    if (entry.from) return value >= entry.from
    if (entry.to) return value <= entry.to
    return false
  })
}

// Dias da semana sem expediente (closed_weekdays do backend, 0=segunda…6=domingo,
// padrão Python weekday()). Converte do getDay() do JS (0=domingo…6=sábado).
export function isClosedWeekday (value: string, closedWeekdays: number[] | readonly number[] = []): boolean {
  if (!closedWeekdays.length) return false
  const date = parseLocalDate(value)
  if (!date) return false
  const pythonWeekday = (date.getDay() + 6) % 7
  return closedWeekdays.includes(pythonWeekday)
}

export function isCheckoutDateUnavailable (
  value: string,
  bounds: DateRangeBounds,
  entries: ClosedDateEntry[],
  closedWeekdays: number[] | readonly number[] = []
): boolean {
  return !isDateWithinPreorderRange(value, bounds)
    || isClosedDateValue(value, entries)
    || isClosedWeekday(value, closedWeekdays)
}

export function quickCheckoutDateOptions (
  bounds: Pick<CheckoutDateBounds, 'todayValue' | 'tomorrowValue' | 'maxDateValue'> & Partial<Pick<CheckoutDateBounds, 'floorValue'>>,
  entries: ClosedDateEntry[],
  closedWeekdays: number[] | readonly number[] = []
): CheckoutQuickDateOption[] {
  return [
    { label: 'Hoje', value: bounds.todayValue },
    { label: 'Amanhã', value: bounds.tomorrowValue }
  ].filter(option => option.value <= bounds.maxDateValue).map(option => ({
    ...option,
    disabled: isCheckoutDateUnavailable(option.value, bounds, entries, closedWeekdays)
  }))
}

export interface CheckoutDateChoice {
  value: string
  title: string
  disabled: boolean
}

/**
 * As caixas de data a partir das datas que a casa opera (`available_dates`):
 * "Hoje" (quando hoje opera) + a próxima data. Com a sacola presa a uma
 * fornada futura (`bounds.floorValue`), o que vem antes dela aparece
 * DESABILITADO, nunca some calado (a frase do motivo sai acima das caixas), e
 * o dia da fornada entra como caixa própria quando não for uma delas.
 */
export function checkoutDateChoices (
  available: string[],
  bounds: Pick<CheckoutDateBounds, 'todayValue' | 'floorValue'>,
  titleFor: (value: string) => string
): CheckoutDateChoice[] {
  const [firstDate, secondDate] = available
  const out: CheckoutDateChoice[] = []
  if (!firstDate) return out
  const floor = bounds.floorValue > bounds.todayValue ? bounds.floorValue : bounds.todayValue
  const push = (value: string, title: string) => out.push({ value, title, disabled: value < floor })
  if (firstDate === bounds.todayValue) {
    push(firstDate, 'Hoje')
    if (secondDate) push(secondDate, titleFor(secondDate))
  } else {
    // Hoje está fechado → a opção mais próxima JÁ é a próxima data disponível
    // ("Amanhã" se for o dia seguinte; senão "Próxima fornada").
    push(firstDate, titleFor(firstDate))
  }
  if (floor > bounds.todayValue && !out.some(option => option.value === floor)) {
    const floorOption = available.find(value => value >= floor) || floor
    if (!out.some(option => option.value === floorOption)) push(floorOption, titleFor(floorOption))
  }
  return out
}

/**
 * A data com que o Quando abre: a lembrada, se ainda vale; senão a primeira
 * que a casa opera a partir do piso (nunca "Hoje" quando a sacola espera uma
 * fornada de outro dia).
 */
export function initialCheckoutDate (
  restored: string,
  restoredValid: boolean,
  available: string[],
  bounds: Pick<CheckoutDateBounds, 'todayValue' | 'floorValue'>,
  fallback: string
): string {
  if (restored && restoredValid) return restored
  const floor = bounds.floorValue > bounds.todayValue ? bounds.floorValue : ''
  if (floor) return available.find(value => value >= floor) || floor
  return available[0] || fallback
}

export function displayCheckoutDate (value: string, now = new Date(), long = false): string {
  if (!value) return ''
  const [year, month, day] = value.split('-').map(Number)
  if (!year || !month || !day) return value
  const date = new Date(year, month - 1, day)
  const bounds = checkoutDateBounds(null, now)
  if (value === bounds.todayValue) return 'Hoje'
  if (value === bounds.tomorrowValue) return 'Amanhã'
  const label = new Intl.DateTimeFormat('pt-BR', {
    weekday: long ? 'long' : 'short',
    day: '2-digit',
    month: '2-digit'
  }).format(date).replace('.', '')
  // Forma longa ("quarta-feira, 08/07") vira "Quarta-feira, 08/07" — dia da
  // semana por extenso e capitalizado, padronizando com as caixas Hoje/Amanhã.
  return long ? label.charAt(0).toUpperCase() + label.slice(1) : label
}

export function otherCheckoutDateLabel (deliveryDate: string, quickOptions: Array<Pick<CheckoutQuickDateOption, 'value'>>, now = new Date()): string {
  if (!deliveryDate || quickOptions.some(option => option.value === deliveryDate)) return 'Outra data'
  return displayCheckoutDate(deliveryDate, now)
}

// Descrição complementar do dia (dia da semana + data explícita), p/ as
// opções de data ficarem padronizadas como as demais escolhas (título + sub).
export function weekdayDateLabel (value: string): string {
  const [year, month, day] = value.split('-').map(Number)
  if (!year || !month || !day) return ''
  const date = new Date(year, month - 1, day)
  const label = new Intl.DateTimeFormat('pt-BR', { weekday: 'long', day: '2-digit', month: '2-digit' }).format(date)
  return label.charAt(0).toUpperCase() + label.slice(1)
}

/**
 * A data do pedido mudou sem a cliente escolher (#2411): a sacola passou a esperar
 * uma fornada depois da data que ela tinha (outra aba pôs um item de amanhã, por
 * exemplo), e o checkout levou a data para o novo piso. Antes, a tela dizia só "Sua
 * sacola mudou" e a data trocava calada: ela podia enviar para um dia que não
 * escolheu sem perceber. A frase diz o dia novo, no meio da frase:
 * "amanhã, domingo, 22/11", "segunda-feira, 23/11".
 *
 * Só fala quando quem mudou a data foi a SACOLA: a data anterior era de hoje em diante
 * e ficou antes do piso da fornada (`bounds.floorValue`). A data de ontem num
 * rascunho velho, ou o dia que o calendário fechou, também mudam, mas aí "Sua sacola
 * mudou" seria mentira. Vazio também sem data anterior (a primeira escolha é da
 * tela) ou com a mesma data.
 */
export function orderDateMovedNotice (
  before: string,
  after: string,
  bounds: Pick<CheckoutDateBounds, 'todayValue' | 'floorValue'>,
  now = new Date()
): string {
  if (!before || !after || before === after) return ''
  if (before < bounds.todayValue || before >= bounds.floorValue) return ''
  const relative = displayCheckoutDate(after, now)
  const full = weekdayDateLabel(after).toLowerCase()
  if (!full) return ''
  const day = relative === 'Hoje' ? `hoje, ${full}` : relative === 'Amanhã' ? `amanhã, ${full}` : full
  return `Sua sacola mudou, e o pedido passou para ${day}. Confira os itens e a data antes de enviar.`
}

export function isCustomCheckoutDate (deliveryDate: string, quickOptions: Array<Pick<CheckoutQuickDateOption, 'value'>>): boolean {
  return !!deliveryDate && !quickOptions.some(option => option.value === deliveryDate)
}

export function availableFulfillmentOptions (checkout: CheckoutProjection | null | undefined): FulfillmentType[] {
  return (checkout?.fulfillment_options || []).filter((value): value is FulfillmentType => value === 'pickup' || value === 'delivery')
}

export function enabledPickupSlots (slots: PickupSlotProjection[]): PickupSlotProjection[] {
  return slots.filter(slot => slot.enabled)
}

export function selectedPickupSlot (slots: PickupSlotProjection[], slotRef: string): PickupSlotProjection | null {
  return slots.find(slot => slot.ref === slotRef) || null
}

export function firstEnabledPickupSlot (slots: PickupSlotProjection[]): PickupSlotProjection | null {
  return enabledPickupSlots(slots)[0] || null
}

/**
 * As janelas que valem para o recebimento escolhido. Retirada lê os turnos de
 * retirada; entrega lê a grade de entrega (a mesma da concierge: meia hora hoje,
 * turno na encomenda), que o servidor confere no commit.
 */
export function checkoutWindows (
  checkout: Pick<CheckoutProjection, 'pickup_slots' | 'delivery_windows'> | null | undefined,
  fulfillmentType: FulfillmentType
): PickupSlotProjection[] {
  if (fulfillmentType === 'delivery') return checkout?.delivery_windows || []
  return checkout?.pickup_slots || []
}

export function earliestCheckoutWindowRef (
  checkout: Pick<CheckoutProjection, 'earliest_slot_ref' | 'earliest_delivery_window_ref'> | null | undefined,
  fulfillmentType: FulfillmentType
): string | null {
  if (fulfillmentType === 'delivery') return checkout?.earliest_delivery_window_ref || null
  return checkout?.earliest_slot_ref || null
}

/**
 * A janela que fica escolhida depois que a grade muda (data, recebimento,
 * carrinho). A do cliente fica enquanto continuar na grade e habilitada; senão
 * vale a mais cedo. Grade vazia não deixa nada escolhido: um turno de retirada
 * herdado não pode viajar num pedido de entrega.
 */
export function reconciledWindowRef (
  currentSlotRef: string,
  slots: PickupSlotProjection[],
  earliestSlotRef: string | null | undefined
): string {
  if (!slots.length) return ''
  const selected = selectedPickupSlot(slots, currentSlotRef)
  if (currentSlotRef && selected?.enabled) return currentSlotRef
  return earliestSlotRef || firstEnabledPickupSlot(slots)?.ref || ''
}

export function checkoutSteps (fulfillmentType: FulfillmentType): CheckoutStep[] {
  const steps: CheckoutStep[] = ['fulfillment']
  if (fulfillmentType === 'delivery') steps.push('address')
  steps.push('when', 'payment')
  return steps
}

export function checkoutStepIndex (steps: CheckoutStep[], step: CheckoutStep): number {
  return steps.indexOf(step)
}

export function isCheckoutStepDone (steps: CheckoutStep[], activeStep: CheckoutStep, step: CheckoutStep): boolean {
  return checkoutStepIndex(steps, step) >= 0 && checkoutStepIndex(steps, step) < checkoutStepIndex(steps, activeStep)
}

export function isCheckoutStepUpcoming (steps: CheckoutStep[], activeStep: CheckoutStep, step: CheckoutStep): boolean {
  return checkoutStepIndex(steps, step) > checkoutStepIndex(steps, activeStep)
}

export function checkoutStepErrorKeys (step: CheckoutStep): string[] {
  if (step === 'fulfillment') return ['fulfillment_type']
  if (step === 'address') return ['delivery_address', 'street_number', 'saved_address_id', 'fiscal_tax_id']
  if (step === 'when') return ['delivery_date', 'delivery_time_slot']
  return ['payment_method', 'recipient_name', 'recipient_phone']
}

export function checkoutStepHasError (step: CheckoutStep, fieldErrors: Record<string, string>): boolean {
  return checkoutStepErrorKeys(step).some(key => !!fieldErrors[key])
}

export function firstCheckoutStepError (step: CheckoutStep, fieldErrors: Record<string, string>): string {
  return checkoutStepErrorKeys(step).map(key => fieldErrors[key]).find(Boolean) || ''
}

export function checkoutStepState ({ step, steps, activeStep, fieldErrors, action }: CheckoutStepStateInput): CheckoutSectionState {
  if (checkoutStepHasError(step, fieldErrors)) return 'error'
  if (activeStep === step && step === 'payment' && action && !action.enabled) return 'blocked'
  if (activeStep === step) return 'current'
  if (isCheckoutStepDone(steps, activeStep, step)) return 'done'
  return 'upcoming'
}

export function checkoutStepSummary ({
  step,
  fulfillmentLabel,
  addressSummary,
  whenSummary,
  paymentMethodLabel
}: CheckoutStepSummaryInput): string {
  if (step === 'fulfillment') return fulfillmentLabel
  if (step === 'address') return addressSummary || 'Informe onde receber'
  if (step === 'when') return whenSummary || 'Escolha data e horário'
  return paymentMethodLabel
}

export function activeCheckoutStepSummary ({
  step,
  availableFulfillment,
  savedAddressesCount,
  fulfillmentLabel,
  paymentMethodLabel,
  action
}: CheckoutStepSummaryInput): string {
  if (step === 'fulfillment') return availableFulfillment.length > 1 ? 'Retirada ou entrega' : fulfillmentLabel
  if (step === 'address') return savedAddressesCount ? 'Escolha ou informe o endereço' : 'Informe o endereço'
  if (step === 'when') return 'Escolha data e horário'
  return action?.reason && !action.enabled ? action.reason : paymentMethodLabel || 'Forma de pagamento'
}

export function checkoutStepHeaderSummary (input: CheckoutStepSummaryInput): string {
  if (checkoutStepHasError(input.step, input.fieldErrors)) return firstCheckoutStepError(input.step, input.fieldErrors)
  if (input.activeStep === input.step) return activeCheckoutStepSummary(input)
  return checkoutStepSummary(input)
}

export function checkoutStepForField (field: string): CheckoutStep | null {
  const steps: CheckoutStep[] = ['fulfillment', 'address', 'when', 'payment']
  return steps.find(step => checkoutStepErrorKeys(step).includes(field)) || null
}

// Poka-yoke: o servidor recusou o endereço de entrega (fora de área) mas a
// retirada existe — oferecer a troca em 1 clique em vez de beco sem saída.
// Só quando o cliente JÁ informou um endereço; "endereço vazio" é erro de
// preenchimento, não de cobertura.
export interface PickupSwapOfferInput {
  field: string | null | undefined
  fulfillmentType: FulfillmentType
  hasPickup: boolean
  hasAddress: boolean
}

export function shouldOfferPickupSwap ({ field, fulfillmentType, hasPickup, hasAddress }: PickupSwapOfferInput): boolean {
  return field === 'delivery_address' && fulfillmentType === 'delivery' && hasPickup && hasAddress
}

// Subtítulo do método de pagamento — diz ao cliente o que esperar (omotenashi),
// no lugar do antigo "Padrão da loja" (que não significava nada pra ele).
export function paymentMethodHint (ref: string, cardProvider = ''): string {
  const value = ref.toLowerCase()
  if (value.includes('pix')) return 'Pague com Pix no app do banco'
  if (value.includes('card') || value.includes('cart') || value.includes('credito') || value.includes('debito')) {
    // Nomear o provedor reconhecido (Stripe/Efí) dá previsibilidade e
    // confiança — reduz a hesitação de digitar cartão. Provedor vem do
    // backend (config); sem ele, mensagem genérica de segurança.
    return cardProvider ? `Pagamento seguro via ${cardProvider}` : 'Pagamento em ambiente seguro'
  }
  if (value.includes('cash') || value.includes('dinheiro')) return 'Pague ao receber'
  return ''
}

export function paymentIcon (ref: string): string {
  const value = ref.toLowerCase()
  if (value.includes('pix')) return 'lucide:qr-code'
  if (value.includes('card') || value.includes('cartao') || value.includes('credito') || value.includes('debito')) return 'lucide:credit-card'
  if (value.includes('cash') || value.includes('dinheiro')) return 'lucide:banknote'
  return 'lucide:wallet'
}

export function paymentMethodLabel (checkout: CheckoutProjection | null | undefined, paymentMethodRef: string): string {
  return checkout?.payment_methods.find(method => method.ref === paymentMethodRef)?.label || paymentMethodRef || 'Pagamento'
}

export function fulfillmentLabel (fulfillmentType: FulfillmentType): string {
  return fulfillmentType === 'delivery' ? 'Entrega' : 'Retirada'
}

export function fulfillmentIcon (fulfillmentType: FulfillmentType): string {
  return fulfillmentType === 'delivery' ? 'lucide:truck' : 'lucide:store'
}

export function contactComplete (form: Pick<CheckoutFormState, 'name'>, phoneDisplay: string): boolean {
  return !!form.name.trim() && !!phoneDisplay.trim()
}

export function contactSummary (form: Pick<CheckoutFormState, 'name'>, phoneDisplay: string): string {
  return compactText([form.name, phoneDisplay], ' · ')
}

export function addressSummary (form: Pick<CheckoutFormState, 'delivery_address' | 'delivery_complement'>): string {
  return compactText([form.delivery_address, form.delivery_complement], ' · ')
}

export function whenSummary (deliveryDate: string, slotLabel: string, now = new Date()): string {
  return compactText([displayCheckoutDate(deliveryDate, now), slotLabel], ' · ')
}

export function fulfillmentSummary (fulfillment: string, scheduleSummary: string): string {
  return compactText([fulfillment, scheduleSummary], ' · ')
}


export function confirmSheetDescription (checkout: CheckoutProjection | null | undefined): string {
  return `${formatCount(checkout?.cart.items_count || 0, 'item', 'itens')} · ${checkout?.cart.grand_total_display || 'R$ 0,00'}`
}

export function canContinueCheckoutWhen (
  form: Pick<CheckoutFormState, 'delivery_date' | 'delivery_time_slot' | 'fulfillment_type'>,
  slots: PickupSlotProjection[],
  selectedSlot: PickupSlotProjection | null,
  bounds: Pick<CheckoutDateBounds, 'todayValue' | 'maxDateValue'>,
  closedDates: ClosedDateEntry[],
  closedWeekdays: number[] | readonly number[] = []
): boolean {
  if (!form.delivery_date || isCheckoutDateUnavailable(form.delivery_date, bounds, closedDates, closedWeekdays)) return false
  // Entrega sem janela no dia não segue: o servidor recusaria, e a escolha é do cliente.
  if (!slots.length) return form.fulfillment_type !== 'delivery'
  return !!selectedSlot?.enabled
}

// Toggle "Adicionar observação": fechar NÃO destrói o texto — ele vai para um
// rascunho interno e volta ao reabrir. Com o toggle fechado, `notes` fica
// vazio, então observação dispensada nunca viaja escondida no payload
// (buildCheckoutPayload envia `state.notes` como está).
export interface NotesToggleState {
  notes: string
  stashed: string
}

export function notesToggleState (open: boolean, notes: string, stashed: string): NotesToggleState {
  const kept = notes.trim() ? notes : stashed
  if (open) return { notes: kept, stashed: '' }
  return { notes: '', stashed: kept }
}

// Recusa de zona (beta SMS-05/06). Entrega num endereço que a loja ainda não
// atende não sai do passo do endereço: nem pelo `confirmed` do picker, nem pelo
// "Continuar", nem pela revisão. O aviso (com "Mudar para retirada" quando a
// loja tem retirada) é o próximo foco, nunca um texto no topo que ninguém vê.
export interface DeliveryZoneRefusalInput {
  fulfillmentType: FulfillmentType | string
  pickupSwapOffer: boolean
  deliveryUncovered: boolean
  zoneError?: boolean | null
}

export function deliveryZoneRefused ({ fulfillmentType, pickupSwapOffer, deliveryUncovered, zoneError }: DeliveryZoneRefusalInput): boolean {
  return fulfillmentType === 'delivery' && (pickupSwapOffer || deliveryUncovered || !!zoneError)
}

// A recusa de área (com ou sem a troca por retirada) é alvo do próximo foco: o
// `data-focus-target` traz a régua (`scroll-margin-top`), e o aviso para inteiro
// abaixo do cabeçalho fixo, com título, frase e gesto à vista (#3281).
export const DELIVERY_ZONE_REFUSAL_FOCUS = 'zone-refusal'

// Observação e "Lembrar destas escolhas" falam do pedido que a pessoa está
// fazendo (beta PIXEXP-12, SMS-21). Na retirada não há interfone nem endereço;
// troco tem campo próprio no pagamento em dinheiro e não entra em nenhum dos dois.
export interface CheckoutNotesCopy {
  description: string
  placeholder: string
}

export function checkoutNotesCopy (isPickup: boolean): CheckoutNotesCopy {
  if (isPickup) {
    return {
      description: 'Algum recado para quem vai preparar.',
      placeholder: 'Ex: quem vai retirar é outra pessoa, sem sacola…'
    }
  }
  return {
    description: 'Ponto de referência, interfone…',
    placeholder: 'Ex: tocar o interfone, ponto de referência…'
  }
}

export function rememberChoicesDescription (isPickup: boolean): string {
  return isPickup ? 'Pagamento e horário.' : 'Endereço, pagamento e horário.'
}

// Cupom que ficou na sacola mas não descontou nada (beta SMS-04): o cartão não
// pode dizer "aplicado" ao lado de um total que não mudou. O MOTIVO vem do
// servidor (beta 06/11): adivinhar aqui dizia "nenhum item recebe" a quem só
// não tinha chegado ao pedido mínimo.
export type CouponZeroReason =
  | ''
  | 'unavailable'
  | 'customer'
  | 'fulfillment'
  | 'minimum'
  | 'items'
  | 'already_discounted'

export interface CouponCardInput {
  coupon_code?: string | null
  coupon_discount_q?: number | null
  coupon_discount_display?: string | null
  coupon_zero_reason?: CouponZeroReason | string | null
  coupon_missing_display?: string | null
  coupon_fulfillment_types?: readonly string[] | null
}

export interface CouponCardState {
  status: 'none' | 'applied' | 'no_discount'
  description: string
}

function couponFulfillmentCopy (types: readonly string[] | null | undefined): string {
  const only = types?.length === 1 ? types[0] : ''
  if (only === 'delivery') return 'Este cupom vale só para entrega.'
  if (only === 'pickup') return 'Este cupom vale só para retirada.'
  return 'Este cupom não vale para esta forma de receber o pedido.'
}

export function couponZeroDescription (cart: CouponCardInput): string {
  switch (cart.coupon_zero_reason) {
    case 'minimum':
      return cart.coupon_missing_display
        ? `Faltam ${cart.coupon_missing_display} para usar este cupom.`
        : 'Esta sacola ainda não chegou ao pedido mínimo deste cupom.'
    case 'fulfillment':
      return couponFulfillmentCopy(cart.coupon_fulfillment_types)
    case 'customer':
      return 'Este cupom não vale para esta conta.'
    case 'items':
      return 'Nenhum item desta sacola recebe o desconto dele.'
    case 'already_discounted':
      return 'Os itens deste cupom já têm um desconto igual ou maior, e os descontos não se somam.'
    case 'unavailable':
      return 'Este cupom não está mais disponível.'
    default:
      return ''
  }
}

export function couponCardState (cart: CouponCardInput | null | undefined): CouponCardState {
  if (!cart?.coupon_code) return { status: 'none', description: '' }
  if ((cart.coupon_discount_q ?? 0) > 0) {
    return { status: 'applied', description: cart.coupon_discount_display ? `Desconto de ${cart.coupon_discount_display}` : '' }
  }
  return { status: 'no_discount', description: couponZeroDescription(cart) }
}

export function couponAppliedToast (cart: CouponCardInput | null | undefined): { kind: 'success' | 'info', message: string } {
  const state = couponCardState(cart)
  if (state.status === 'applied') return { kind: 'success', message: 'Cupom aplicado.' }
  return { kind: 'info', message: state.description || 'Este cupom não dá desconto nesta sacola.' }
}

// O motivo da janela riscada é um só nas duas grades: o item que segura o
// pedido ("Brioche sai às 15:00."). Sai UMA vez acima dos horários, como na
// entrega (beta SMS-10). Horário que já passou não chega aqui: a grade de hoje
// só traz o que ainda dá. O pedido grande tem uma linha só, "Sem horário
// marcado", e a frase dela diz quando a casa avisa.
export function checkoutWindowsReason (slots: Array<Pick<PickupSlotProjection, 'enabled' | 'reason'>>): string {
  if (slots.length === 1 && slots[0]?.enabled) return slots[0].reason
  const reason = slots.find(slot => !slot.enabled && slot.reason)?.reason || ''
  if (!reason) return ''
  return slots.some(slot => slot.enabled) ? `${reason} Antes disso, os horários ficam riscados.` : reason
}

/**
 * Grade compacta de meias horas: a entrega sempre, e a retirada de HOJE (as
 * meias horas que ainda dão até o fechamento). A retirada de encomenda é lista
 * de turnos da casa ("A partir das 9h").
 */
export function usesWindowGrid (
  checkout: Pick<CheckoutProjection, 'pickup_grid'> | null | undefined,
  fulfillmentType: FulfillmentType
): boolean {
  if (fulfillmentType === 'delivery') return true
  return checkout?.pickup_grid === 'half_hour'
}

/**
 * Por que "Hoje" não está entre as datas: a loja abriu hoje, e as retiradas e
 * entregas de hoje já acabaram (`today_over`, decidido pela grade do servidor).
 * Sem esta frase, "Hoje" some às 18h e o cliente não sabe se a tela travou.
 */
export function todayOverMessage (fulfillmentType: FulfillmentType): string {
  return fulfillmentType === 'delivery'
    ? 'Hoje já encerramos as entregas.'
    : 'Hoje já encerramos as retiradas.'
}

/**
 * A frase do dia sem horário nenhum. Hoje: o expediente já não comporta mais
 * um horário. Outro dia: a loja não abre.
 */
export function noWindowsMessage (fulfillmentType: FulfillmentType, isToday = false): string {
  if (isToday) return `${todayOverMessage(fulfillmentType)} Escolha outra data.`
  return fulfillmentType === 'delivery'
    ? 'Não há horário de entrega nesse dia. Escolha outra data.'
    : 'Não há horário de retirada nesse dia. Escolha outra data.'
}
