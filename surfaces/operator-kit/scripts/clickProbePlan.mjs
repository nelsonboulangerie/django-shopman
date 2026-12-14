// O plano da sonda de clique (DEV-2026-094, versionada na DEV-2026-1178): quais telas
// com parâmetro ela abre, como reconhece o mesmo alvo depois de recarregar e quando a
// rodada reprova. Só lógica, sem navegador: o `click-probe.mjs` é quem toca.
//
// A sonda antiga achava o alvo pela POSIÇÃO na lista de botões da página. A lista mudava
// entre uma recarga e outra, a posição passava a apontar para outro elemento e o alvo era
// pulado em silêncio (442 de 1.211 na medição de 25/11/2026). Aqui o alvo tem chave
// própria, dentro da âncora `data-probe-screen` da tela, e alvo pulado reprova a rodada.

/** As telas com parâmetro: um caminho concreto por tela, servido pelo backend hermético
 *  do app (`scripts/run_click_probe.sh` sobe os dois). */
export const SCREENS = [
  { app: "orders", screen: "order", path: "/WEB-261006-F90" },
  { app: "orders", screen: "customer", path: "/customers/CLI-007" },
  { app: "orders", screen: "catalog-product", path: "/catalog?sku=CHA-ACONCHEGO-KANFA-L50" },
  { app: "production", screen: "recipe", path: "/recipes/pao-frances" },
];

/** Gesto que sai da tela, fecha a sessão ou abre diálogo do sistema: fica fora da medição,
 *  declarado no relatório (`status: "excluded"`), nunca pulado calado. */
export const EXCLUDED = /bloquear|recarregar|trocar operador|sair|logout|encerrar sess|desconectar|excluir conta|apagar conta|instalar|baixar|imprimir/i;

/** O alvo que não entra na medição, e por quê: `null` quando ele é medido. A aba que já
 *  está aberta (`current`) não tem o que responder: tocar nela não muda a tela (decisão
 *  escrita na DEV-2026-1185, #5149); o motivo vai no relatório. */
export function outOfMeasure(target) {
  if (target.current) return { note: "aba já aberta" };
  return target.external || EXCLUDED.test(target.label) ? {} : null;
}

/** Sinal visível em até este tempo, com a rede atrasada, é resposta ao toque. */
export const RESPONSE_BUDGET_MS = 100;

/** A chave de cada alvo: o que ele é (papel, rótulo, destino) e qual das repetições, na
 *  ordem da tela. Não depende de quantos alvos DIFERENTES existem antes dele. */
export function assignKeys(targets) {
  const seen = new Map();
  return targets.map((target) => {
    const base = [target.role || target.tag, target.label, target.href || ""].join("|");
    const n = (seen.get(base) || 0) + 1;
    seen.set(base, n);
    return { ...target, key: `${base}#${n}` };
  });
}

/** A posição do alvo de chave `key` na lista lida depois da recarga, ou -1 se ele sumiu. */
export function locate(targets, key) {
  return assignKeys(targets).findIndex((target) => target.key === key);
}

export function classify(firstMs) {
  if (firstMs == null) return "no-response";
  return firstMs > RESPONSE_BUDGET_MS ? "slow" : "ok";
}

const MEASURED = new Set(["ok", "slow", "no-response"]);

/** O veredito da rodada. Reprova quando uma tela não abriu, quando abriu sem alvo nenhum
 *  ou quando qualquer alvo ficou sem medida (sumiu na recarga, estava coberto). Lento e
 *  sem resposta são o RESULTADO da medição: vão no relatório, não reprovam a rodada. */
export function verdict(screens, results) {
  const of = (screen) => results.filter((row) => row.app === screen.app && row.screen === screen.screen);
  const unopened = screens.filter((screen) => of(screen).some((row) => row.status === "unopened"));
  const empty = screens.filter((screen) => !of(screen).some((row) => MEASURED.has(row.status)) && !unopened.includes(screen));
  const skipped = results.filter((row) => row.status === "missing" || row.status === "covered");
  const count = (status) => results.filter((row) => row.status === status).length;
  return {
    ok: !unopened.length && !empty.length && !skipped.length,
    unopened,
    empty,
    skipped,
    measured: results.filter((row) => MEASURED.has(row.status)).length,
    slow: count("slow"),
    noResponse: count("no-response"),
    excluded: count("excluded"),
  };
}

/** O relatório em texto: o que reprova primeiro, depois o que a medição achou. */
export function report(screens, results) {
  const v = verdict(screens, results);
  const name = (row) => `${row.app} ${row.path} ${row.tag} "${row.label}"${row.href ? ` ${row.href}` : ""}${row.note ? ` (${row.note})` : ""}`;
  const lines = [
    `Sonda de clique: ${v.measured} alvos medidos em ${screens.length} telas; ${v.slow} lentos, ${v.noResponse} sem resposta, ${v.excluded} fora da medição.`,
    ...v.unopened.map((screen) => `REPROVA: a tela ${screen.app} ${screen.path} não abriu (âncora data-probe-screen="${screen.screen}" ausente).`),
    ...v.empty.map((screen) => `REPROVA: a tela ${screen.app} ${screen.path} abriu sem alvo medido.`),
    ...v.skipped.map((row) => `REPROVA: alvo pulado (${row.status === "missing" ? "sumiu na recarga" : "coberto por outro elemento"}): ${name(row)}`),
    ...results.filter((row) => row.status === "no-response").map((row) => `sem resposta: ${name(row)}`),
    ...results.filter((row) => row.status === "slow").map((row) => `lento ${row.first_ms} ms: ${name(row)}`),
    ...results.filter((row) => row.status === "excluded").map((row) => `fora da medição: ${name(row)}`),
  ];
  return { ...v, text: lines.join("\n") };
}
