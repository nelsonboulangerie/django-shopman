export type DrawerCalibrationState = "idle" | "measuring" | "armed" | "failed";

interface DrawerCalibrationDeps {
  /** `useCounterAgent.calibrate`, os dois tempos no agente da estação. */
  calibrate: (step: "closed" | "open") => Promise<{ ok: boolean; reason: string }>;
  /** `useDrawerOpening.open`: a abertura fica no livro-caixa. */
  openDrawer: () => Promise<{ ok: boolean; reason: string }>;
  /** A trava ligou: quem mostra o aviso sonda o agente de novo. */
  onArmed: () => void;
}

/** O salto da gaveta depois do pulso, antes da segunda leitura. */
const SETTLE_MS = 800;

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

function sentence(reason: string): string {
  const text = reason.trim();
  return /[.!?]$/.test(text) ? text : `${text}.`;
}

/**
 * Ligar a trava da gaveta num toque (DEV-2026-1483). A medição era comando de
 * terminal que ninguém fez; aqui o operador fecha a gaveta e toca: o agente lê
 * fechada, o PDV abre a gaveta pelo livro-caixa, o agente lê aberta e grava.
 * Quem abre é o sistema, então a medição não sai invertida por engano.
 * Nunca lança: impressora que não informa a gaveta recebe a resposta honesta.
 */
export function useDrawerCalibration({ calibrate, openDrawer, onArmed }: DrawerCalibrationDeps) {
  const open = ref(false);
  const state = ref<DrawerCalibrationState>("idle");
  const message = ref("");

  function start() {
    state.value = "idle";
    message.value = "";
    open.value = true;
  }

  function fail(text: string) {
    state.value = "failed";
    message.value = text;
  }

  async function measure(): Promise<void> {
    if (state.value === "measuring") return;
    state.value = "measuring";
    message.value = "";

    const closed = await calibrate("closed");
    if (!closed.ok) {
      fail(`Não deu para ler a gaveta: ${sentence(closed.reason)} As vendas seguem sem a trava. Tente de novo ou chame o gerente.`);
      return;
    }
    const opened = await openDrawer();
    if (!opened.ok) {
      fail(`A gaveta não abriu para a medição: ${sentence(opened.reason)} Tente de novo.`);
      return;
    }
    await sleep(SETTLE_MS);
    const read = await calibrate("open");
    if (!read.ok) {
      fail(`Este balcão não informa se a gaveta está aberta: ${sentence(read.reason)} As vendas seguem sem a trava. Chame o gerente.`);
      return;
    }
    state.value = "armed";
    message.value = "Trava ligada. Feche a gaveta: a próxima venda só começa com ela fechada.";
    onArmed();
  }

  return { open, state, message, start, measure };
}
