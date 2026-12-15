import { readdirSync, readFileSync } from "node:fs";
import { extname } from "node:path";
import {
  baseParse,
  NodeTypes,
  type ElementNode,
  type RootNode,
  type TemplateChildNode,
} from "@vue/compiler-dom";
import { parse as parseSfc } from "@vue/compiler-sfc";
import { describe, expect, it } from "vitest";

const appRoot = new URL("../app/", import.meta.url);

function vueFiles(path = appRoot): URL[] {
  return readdirSync(path, { withFileTypes: true }).flatMap((entry) => {
    const child = new URL(
      `${entry.name}${entry.isDirectory() ? "/" : ""}`,
      path,
    );
    if (entry.isDirectory()) return vueFiles(child);
    return extname(entry.name) === ".vue" ? [child] : [];
  });
}

const sources = vueFiles().map((url) => ({
  file: url.pathname.split("/app/")[1],
  source: readFileSync(url, "utf8"),
}));

// Segue o grafo real de componentes: uma lista manual já deixou escapar o Splitter
// e dois auxiliares transitivos. Se o Gestor passar a renderizar outra peça do kit,
// ela entra nesta auditoria automaticamente no mesmo commit.
const operatorComponentsRoot = new URL(
  "../../operator-kit/app/components/",
  import.meta.url,
);
const operatorComponents = new Map(
  vueFiles(operatorComponentsRoot).map((url) => [
    url.pathname
      .split("/")
      .at(-1)!
      .replace(/\.vue$/, ""),
    url,
  ]),
);
const reachableShared = new Map<string, URL>();
const componentQueue = sources.map(({ source }) => source);
while (componentQueue.length) {
  const source = componentQueue.shift()!;
  for (const match of source.matchAll(/<([A-Z][A-Za-z0-9]+)/g)) {
    const name = match[1]!;
    const url = operatorComponents.get(name);
    if (!url || reachableShared.has(name)) continue;
    reachableShared.set(name, url);
    componentQueue.push(readFileSync(url, "utf8"));
  }
}

const sharedSources = [...reachableShared.entries()].map(([name, url]) => ({
  file: `operator-kit/${name}.vue`,
  source: readFileSync(url, "utf8"),
}));

const runtimeSources = [...sources, ...sharedSources];

function offenders(pattern: RegExp): string[] {
  return sources
    .filter(({ source }) => pattern.test(source))
    .map(({ file }) => file);
}

function runtimeOffenders(pattern: RegExp): string[] {
  return runtimeSources
    .filter(({ source }) => pattern.test(source))
    .map(({ file }) => file);
}

// Captura a tag inteira sem parar no `>` de uma expressão Vue entre aspas. O
// guard anterior usava `[^>]*` e, por isso, uma prop como `:items="rows.map((row) =>
// row.value)"` podia esconder os atributos que vinham depois dela.
function componentTags(
  componentPattern: string,
  pool = runtimeSources,
): Array<{ file: string; tag: string }> {
  const tagPattern = new RegExp(
    `<Nuxt(?:${componentPattern})\\b(?:[^>"']|"[^"]*"|'[^']*')*>`,
    "gs",
  );
  return pool.flatMap(({ file, source }) =>
    [...source.matchAll(tagPattern)].map(([tag]) => ({ file, tag })),
  );
}

function elementProp(node: ElementNode, name: string) {
  return node.props.find(
    (prop) =>
      (prop.type === NodeTypes.ATTRIBUTE && prop.name === name) ||
      (prop.type === NodeTypes.DIRECTIVE &&
        prop.arg?.type === NodeTypes.SIMPLE_EXPRESSION &&
        prop.arg.content === name),
  );
}

function elementChildren(
  node: RootNode | TemplateChildNode,
): TemplateChildNode[] {
  return "children" in node ? node.children : [];
}

/**
 * Um botão dentro do slot de ações do Alert não é hierarquia independente:
 * ele repete a cor semântica do aviso, `solid` na principal e `outline` na
 * secundária (dono, 09/10/2026). As `:actions` passam por `alertActions`, que
 * tira a cor e a variante do aviso (a trava do kit confere a cor do argumento). A
 * auditoria usa o AST do template para não confundir botões vizinhos nem parar
 * em `>` dentro de expressões Vue.
 */
function alertActionViolations(): string[] {
  const failures: string[] = [];

  for (const { file, source } of runtimeSources) {
    const template = parseSfc(source).descriptor.template?.content;
    if (!template) continue;
    const root = baseParse(template);

    const inspectAlert = (alert: ElementNode) => {
      const colorProp = elementProp(alert, "color");
      const alertColor =
        colorProp?.type === NodeTypes.ATTRIBUTE
          ? colorProp.value?.content
          : colorProp?.type === NodeTypes.DIRECTIVE
            ? colorProp.exp?.loc.source.replaceAll(/\s+/g, " ").trim()
            : undefined;
      const actionsProp = elementProp(alert, "actions");

      if (actionsProp?.type === NodeTypes.DIRECTIVE) {
        const raw = (actionsProp.exp?.loc.source ?? "").trim();
        if (!raw.startsWith("alertActions(")) {
          failures.push(
            `${file}:${alert.loc.start.line}: ações sem alertActions`,
          );
        }
      }

      const inspectSlot = (node: TemplateChildNode) => {
        if (node.type !== NodeTypes.ELEMENT) return;
        if (node.tag === "NuxtButton") {
          const variant = elementProp(node, "variant");
          const color = elementProp(node, "color");
          if (
            variant?.type !== NodeTypes.ATTRIBUTE ||
            !["solid", "outline"].includes(variant.value?.content ?? "")
          ) {
            failures.push(
              `${file}:${node.loc.start.line}: botão de Alert nem solid nem outline`,
            );
          }
          if (!color) {
            failures.push(
              `${file}:${node.loc.start.line}: botão de Alert sem color`,
            );
          } else if (
            colorProp?.type === NodeTypes.ATTRIBUTE &&
            color.type === NodeTypes.ATTRIBUTE &&
            color.value?.content !== alertColor
          ) {
            failures.push(
              `${file}:${node.loc.start.line}: ${color.value?.content} em Alert ${alertColor}`,
            );
          } else if (
            colorProp?.type === NodeTypes.DIRECTIVE &&
            color.type === NodeTypes.DIRECTIVE &&
            color.exp?.loc.source.replaceAll(/\s+/g, " ").trim() !== alertColor
          ) {
            failures.push(
              `${file}:${node.loc.start.line}: expressão de cor diverge do Alert`,
            );
          }
        }
        for (const child of node.children) inspectSlot(child);
      };

      for (const child of alert.children) {
        if (
          child.type === NodeTypes.ELEMENT &&
          child.tag === "template" &&
          elementProp(child, "actions")
        ) {
          for (const nested of child.children) inspectSlot(nested);
        }
      }
    };

    const visit = (node: RootNode | TemplateChildNode) => {
      if (node.type === NodeTypes.ELEMENT && node.tag === "NuxtAlert") {
        inspectAlert(node);
      }
      for (const child of elementChildren(node)) visit(child);
    };
    visit(root);
  }

  return failures;
}

describe("Gestor canônico em Nuxt UI", () => {
  it("não mantém controles HTML ou wrappers visuais paralelos", () => {
    // "Tem mais abaixo" é a peça da suíte para conteúdo que passa da dobra (CLAUDE.md,
    // "Tem mais abaixo (site-wide)"), e o chevron dela é um botão nativo translúcido por
    // decisão do dono, registrada no próprio componente: um `NuxtButton` ali se leria
    // como controle pesado. A caixa de cada linha do `OperatorTable` (#5179, PR #5187) é o
    // HTML do `NuxtCheckbox`, do mesmo tema, com o indicador já montado: com o
    // `NuxtCheckbox`, "Selecionar todas" montava oito componentes por linha (118 a 127 ms
    // no Catálogo a 375 px; com a caixa da linha, 76 a 80). O aceite do kit
    // (`OperatorTableSelectAll.test.ts`) compara o HTML dela com o de um `NuxtCheckbox`.
    // Admitidas PELO NOME, sem curinga (WP-G03): qualquer outro controle HTML continua
    // reprovando.
    const nativeByName = new Set(["operator-kit/MoreBelow.vue", "operator-kit/OperatorTableRowCheckbox.vue"]);
    expect(
      runtimeOffenders(/<(?:button|input|select|textarea|form|table)\b/i).filter(
        (file) => !nativeByName.has(file),
      ),
    ).toEqual([]);
    // Os cinco campos de data e hora da suíte são o cânone por decisão do dono (brief
    // do WP-OPERADOR-NUXTUI-ONDAS, #1529): camadas finas sobre InputDate, InputTime e
    // Calendar, com o locale, o passo e os limites da casa. Admitidos PELO NOME, sem
    // curinga: qualquer outro <Ui…> continua reprovando.
    expect(
      runtimeOffenders(
        /<Ui(?!(?:DateField|DateRangeField|TimeField|TimeRangeField|DateTimeField)\b)[A-Z]/,
      ),
    ).toEqual([]);
    // `:ui` por instância: nenhum, com exceções nominais que moram UMA vez numa peça
    // do kit, nunca no shell nem nas telas. A barra inferior do celular é o exemplo
    // oficial "With bottom tab bar" do NavigationMenu, cujo desenho É um `:ui` (dono,
    // 08/10/2026, PR #1544), no `OperatorQuickBar`. O ⋯ único (`OperatorMoreMenu`,
    // fase 2) e a ação na base (`OperatorActionBar`) trocam o corte do rótulo pela
    // quebra de linha: texto da casa não se corta. A tabela da suíte (`OperatorTable`)
    // guarda ali a densidade (compacta ou confortável): o único `:ui` de tabela. O aviso
    // da tela (`OperatorPageHeader`) põe a descrição na cor plena: o `opacity-90` oficial
    // reprova o AA (4,24:1 no `warning`), e no tema repintaria toda consumidora.
    const kitPieceUi = new Set([
      "operator-kit/OperatorPageHeader.vue",
      "operator-kit/OperatorQuickBar.vue",
      "operator-kit/OperatorMoreMenu.vue",
      "operator-kit/OperatorActionBar.vue",
      "operator-kit/OperatorTable.vue",
      // A busca da suíte troca o corte do item do painel pela quebra de linha.
      "operator-kit/OperatorSuiteSearch.vue",
      // O chip de contagem (dono, 09/10/2026): no fluxo o anel é transparente, a cor
      // do fundo do pai em qualquer pai; no canto do ícone continua o `ring-bg` do tema.
      "operator-kit/OperatorCountChip.vue",
      // Os filtros rápidos (fase 2, K4): a faixa rola no celular e o rótulo da aba não
      // se corta nem estica (as abas do Nuxt UI crescem e truncam por padrão).
      "operator-kit/OperatorQuickFilters.vue",
      // O PIN da suíte (dono, 10/10/2026): o campo só mostra (casas sem a opacidade
      // de desabilitado, bolinha do tamanho do texto) e fica no centro.
      "operator-kit/OperatorPinPad.vue",
      // A caixa de Avisos (P1-12, 14/10/2026): a descrição preserva as quebras de
      // linha, para o aviso que traz os dados um por linha (a nota de estorno).
      "operator-kit/OperatorInbox.vue",
      // A faixa invertida (dono, 13/11/2026): o ícone leva o tom do aviso, porque o
      // fundo é um só para todas as gravidades.
      "operator-kit/OperatorBand.vue",
    ]);
    expect(
      runtimeOffenders(/\b:ui=|\bui="/).filter((file) => !kitPieceUi.has(file)),
    ).toEqual([]);
    // Import de TIPO do reka-ui não desenha nada (os campos de data tipam o range com
    // ele); o que a trava proíbe é montar primitiva do reka por fora do Nuxt UI.
    expect(
      runtimeOffenders(/^import\s+(?!type\b)[^;]*from ["']reka-ui["']/m),
    ).toEqual([]);
    expect(offenders(/role="button"/)).toEqual([]);
    expect(
      offenders(/<(?:div|span|img|p|li)\b[^>]*@(?:click|keydown)=/s),
    ).toEqual([]);
    expect(
      componentTags("Card")
        .filter(({ tag }) =>
          /\bclass="[^"]*\b(?:bg-|border(?:-|\b)|ring-|rounded|shadow|p[xy]?)-/.test(
            tag,
          ),
        )
        .map(({ file }) => file),
    ).toEqual([]);
  });

  it("não recria overlays, menus, tabs ou alerts por ARIA manual", () => {
    // O estado da tela (`OperatorScreenState`) não recria o aviso: ele dá ao `NuxtAlert`
    // oficial, que não declara papel nenhum, o `role="alert"` do erro de carga.
    expect(
      runtimeOffenders(
        /role="(?:alert|dialog|menu|menuitem|menuitemcheckbox|option|tab|tablist)"/,
      ).filter((file) => file !== "operator-kit/OperatorScreenState.vue"),
    ).toEqual([]);
  });

  it("não aplica skin local aos controles Nuxt UI", () => {
    const controls =
      "Button|Input|Textarea|Switch|Checkbox|Select|Badge|Alert|Tabs|Progress|RadioGroup|CheckboxGroup|Kbd|Chip|NavigationMenu|InputNumber";
    const tags = componentTags(controls);
    const skin =
      /(?:^|[\s'"`])(?:bg-|border(?:-|\b)|ring-|rounded|shadow|text-(?:primary|secondary|success|info|warning|error|neutral|foreground|muted|accent|rail|popover|white|black))/;
    expect(
      tags
        .filter(({ tag }) => {
          const classValues = [
            ...tag.matchAll(/\b:?class\s*=\s*"([^"]*)"/g),
          ].map((match) => match[1]!);
          return classValues.some((value) => skin.test(value));
        })
        .map(({ file }) => file),
    ).toEqual([]);
    expect(
      tags
        .filter(({ tag }) => /\b:?style\s*=/.test(tag))
        .map(({ file }) => file),
    ).toEqual([]);
    const buttons = componentTags("Button", sources);
    expect(
      buttons
        .filter(
          ({ tag }) =>
            /\b:size=/.test(tag) || /\bsize="(?!xs")[^"]+"/.test(tag),
        )
        .map(({ file }) => file),
    ).toEqual([]);
    expect(
      componentTags("Badge|Tabs|Switch", sources)
        .filter(({ tag }) => /\bsize=/.test(tag))
        .map(({ file }) => file),
    ).toEqual([]);
    // Selo: o tema dá `soft` (conjunto mínimo, dono 08/10/2026). Selo sem `variant`
    // é o certo; os `soft`/`subtle` escritos que restam são teto na trava do kit
    // (`operator-kit/tests/guardrails.minimalSet.test.ts`) e só caem.
    expect(
      componentTags("Badge")
        .filter(
          ({ tag }) =>
            /\bvariant=/.test(tag) && !/\bvariant="(?:soft|subtle)"/.test(tag),
        )
        .map(({ file }) => file),
    ).toEqual([]);
    expect(offenders(/<kbd\b/i)).toEqual([]);
  });

  it("dimensiona USkeleton sem substituir sua aparência canônica", () => {
    const tags = sources.flatMap(({ file, source }) =>
      [...source.matchAll(/<NuxtSkeleton\b[^>]*\/?\s*>/gs)].map(([tag]) => ({
        file,
        tag,
      })),
    );
    expect(tags.length).toBeGreaterThan(0);
    expect(
      tags
        .filter(({ tag }) => !/\bclass="[^"]*(?:\bh-|\bw-|\bsize-)/.test(tag))
        .map(({ file }) => file),
    ).toEqual([]);
    expect(
      tags
        .filter(({ tag }) =>
          /\bclass="[^"]*\b(?:bg|border|rounded|shadow|ring|animate)-/.test(
            tag,
          ),
        )
        .map(({ file }) => file),
    ).toEqual([]);
  });

  it("usa somente as cores semânticas do tema Shopman", () => {
    expect(
      runtimeOffenders(
        /\b(?:bg|text|border|ring|divide)-(?:slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)-\d/,
      ),
    ).toEqual([]);
    expect(runtimeOffenders(/\b(?:bg|text|border|ring)-destructive\b/)).toEqual(
      [],
    );
  });

  it("não reativa a pele visual legada da suíte", () => {
    expect(runtimeOffenders(/\b:?class="[^"]*\bsuite:/s)).toEqual([]);
    expect(runtimeOffenders(/data-suite=["']v3["']/)).toEqual([]);
  });

  // P0-5/F3 do laudo do Gestor: o selo ao vivo tinha virado "On/Off" verde, em inglês,
  // e esta trava exigia isso. O contrato é o do README do kit, confirmado pelo dono em
  // 08/10/2026: quatro tons, cada um com cor E texto próprios, e o "Sem conexão" com o
  // ponto vermelho (PR #1539). O comportamento é provado no `SuiteChrome.test.ts` do kit.
  it("o selo ao vivo fala português em quatro tons, nunca On/Off", () => {
    const live = readFileSync(
      new URL(
        "../../operator-kit/app/components/OperatorLiveStatus.vue",
        import.meta.url,
      ),
      "utf8",
    );
    expect(live).toMatch(/live:\s*"success"/);
    expect(live).toMatch(/calm:\s*"neutral"/);
    expect(live).toMatch(/late:\s*"warning"/);
    expect(live).toMatch(/off:\s*"error"/);
    expect(live).toContain('"Sem conexão"');
    expect(live).toContain("Última leitura às");
    const code = live.replace(/^\s*\/\/.*$/gm, "");
    expect(code).not.toMatch(/["'`]O(?:n|ff)["'`]/);
    // Selo e chip sem variante própria: o `soft` e o `ring-2` vêm do tema do kit.
    expect(live).not.toMatch(/<NuxtBadge[^>]*\bvariant=/s);
  });

  // P2-9 do laudo do Gestor: carregando é o `loading` do componente (NuxtButton,
  // NuxtEmpty), com o ícone e o giro do tema; nunca um spinner trocado à mão no `icon`.
  it("carregando usa o loading canônico, sem spinner à mão", () => {
    expect(runtimeOffenders(/i-line-md-loading-loop/)).toEqual([]);
  });

  it("escolhe variantes de Alert por uso e mantém o subtle opaco no tema", () => {
    const appConfig = readFileSync(
      new URL("../../operator-kit/app/app.config.ts", import.meta.url),
      "utf8",
    );
    expect(appConfig).toMatch(/\balert:\s*\{/);
    // `secondary` saiu das cores geradas (conjunto mínimo, dono 08/10/2026).
    expect(appConfig).not.toMatch(/color: ["']secondary["']/);
    for (const color of [
      "primary",
      "success",
      "info",
      "warning",
      "error",
      "neutral",
    ]) {
      expect(appConfig).toMatch(
        new RegExp(
          `color: ["']${color}["'][\\s\\S]{0,100}variant: ["']subtle["']`,
        ),
      );
    }
    expect(appConfig).toContain("color-mix(in_srgb");
    expect(appConfig).toContain('"4xl": "h-4 min-w-4 px-1 text-[12px]/none"');
    // O número no ícone do app da Central é o único chip maior (dono, 01/12/2026:
    // "precisa aumentar... canonicamente"): um tamanho declarado, nunca outro por tela.
    expect(appConfig).toContain('"5xl": "h-6 min-w-6 px-1.5 text-sm/none font-semibold"');
    expect(appConfig).not.toContain('"6xl"');
    const inbox = readFileSync(
      new URL(
        "../../operator-kit/app/components/OperatorInbox.vue",
        import.meta.url,
      ),
      "utf8",
    );
    expect(inbox).toContain('size="4xl"');
    const chips = componentTags("Chip");
    expect(chips.length).toBeGreaterThan(0);
    expect(
      chips.filter(({ tag }) => !/\binset\b/.test(tag)).map(({ file }) => file),
    ).toEqual([]);
    // A regra aprovada: Chip com número é o numérico (4xl, texto de 12 px); sem
    // número é o indicativo (2xl); o ponto do selo ao vivo é xl. A única expressão aceita é o
    // tamanho amarrado ao próprio texto: `:size="X ? '4xl' : '2xl'"` com `:text="X"`.
    const chipSizeOk = ({ file, tag }: { file: string; tag: string }) => {
      if (file.endsWith("OperatorLiveStatus.vue")) return /\bsize="xl"/.test(tag);
      // O chip de contagem da suíte (dono, 09/10/2026): o tamanho sai de
      // `presentation/countChip.ts` (número 4xl; ponto no tamanho padrão), com teste
      // próprio em `operator-kit/tests/components/OperatorCountChip.test.ts`.
      if (file.endsWith("OperatorCountChip.vue")) return /:size="size"/.test(tag);
      const bound = tag.match(/:size="([\w.]+) \? '4xl' : '2xl'"/);
      if (bound) return tag.includes(`:text="${bound[1]}"`);
      const hasText = /(?:^|\s):?text=/.test(tag);
      return hasText ? /\bsize="4xl"/.test(tag) : /\bsize="2xl"/.test(tag);
    };
    expect(
      chips.filter((chip) => !chipSizeOk(chip)).map(({ file }) => file),
    ).toEqual([]);
    expect(appConfig).toMatch(
      /kbd:\s*\{[\s\S]*?defaultVariants:\s*\{\s*variant:\s*["']soft["']\s*\}/,
    );
    expect(
      componentTags("Kbd")
        .filter(
          ({ tag }) => /\bvariant=/.test(tag) && !/\bvariant="soft"/.test(tag),
        )
        .map(({ file }) => file),
    ).toEqual([]);
    for (const component of [
      "OperatorPwaUpdatePrompt.vue",
      "OperatorPushInvite.vue",
    ]) {
      const notice = readFileSync(
        new URL(
          `../../operator-kit/app/components/${component}`,
          import.meta.url,
        ),
        "utf8",
      );
      // A cor e a variante saem do aviso (`alertActions`, dono 09/10/2026).
      expect(notice).toContain(":actions=\"alertActions('info', actions)\"");
    }
    const alerts = runtimeSources.flatMap(({ file, source }) =>
      [...source.matchAll(/<NuxtAlert\b[^>]*>/gs)].map(([tag]) => ({
        file,
        tag,
      })),
    );
    expect(
      alerts
        .filter(({ tag }) => !/\bvariant=/.test(tag))
        .map(({ file }) => file),
    ).toEqual([]);
    const infoActionSources = [
      readFileSync(new URL("../app/pages/[ref].vue", import.meta.url), "utf8"),
      readFileSync(
        new URL("../app/components/CatalogBindingReview.vue", import.meta.url),
        "utf8",
      ),
    ];
    for (const source of infoActionSources) {
      expect(source).toContain("alertActions('info', [");
    }
  });

  it("faz toda ação de Alert repetir sua cor semântica (solid ou outline)", () => {
    expect(alertActionViolations()).toEqual([]);
  });

  it("usa o shell, o cabeçalho e as tabs canônicas no piloto", () => {
    const app = readFileSync(
      new URL("../app/app.vue", import.meta.url),
      "utf8",
    );
    const board = readFileSync(
      new URL("../app/pages/index.vue", import.meta.url),
      "utf8",
    );
    const boardColumn = readFileSync(
      new URL("../app/components/OrderBoardColumn.vue", import.meta.url),
      "utf8",
    );
    const boardHeading = readFileSync(
      new URL("../app/components/OrderBoardHeading.vue", import.meta.url),
      "utf8",
    );
    expect(app).toContain("<OperatorAppRoot>");
    expect(app).toContain("<OperatorSuiteShell");
    expect(app).toContain("operatorSurfaceGate({");
    expect(app).toContain('v-if="surface.showPage && !redirectingToRoleLanding"');
    expect(app).toContain('navigateTo("/catalog", { replace: true })');
    expect(app).toContain('v-else-if="surface.showForbidden"');
    expect(app).toContain('v-else-if="surface.showChecking"');
    expect(app).toContain('v-if="surface.showUnavailable"');
    expect(app).toContain('v-if="surface.showLogin"');
    expect(app).toContain('v-else-if="surface.showLock"');
    expect(app).not.toContain('v-show="canIdentify');
    expect(app).toContain('empty-to="/workstations"');
    expect(app).not.toContain("<GestorNav");
    expect(board).toContain("<OperatorPageHeader");
    expect(
      (board.match(/<NuxtTabs\b/g)?.length ?? 0) +
        (boardColumn.match(/<NuxtTabs\b/g)?.length ?? 0) +
        (boardHeading.match(/<NuxtTabs\b/g)?.length ?? 0),
      // Abas das colunas no celular e no tablet em pé, e a visão Grade | Lista.
    ).toBeGreaterThanOrEqual(2);
    // O escopo da Fila é o modo da lista (filtro rápido); o recebimento e o canal moram
    // SÓ no filtro único da suíte (dono, 04/11/2026): o painel na mesa e o ícone na linha
    // do chão, sem abas, seletor de canal nem gaveta paralelos.
    expect(board.match(/<OperatorQuickFilters\b/g)?.length ?? 0).toBe(1);
    expect(board).toContain('data-queue-scopes');
    expect(board.match(/<OperatorFilterPanel\b/g)?.length ?? 0).toBe(2);
    expect(board).toMatch(/<OperatorFilterPanel\b[^>]*trigger="icon"[^>]*:chips="false"/s);
    expect(board).not.toContain("data-fulfillment-filters");
    expect(board).not.toContain("data-channel-picker");
    expect(board).not.toContain("Filtros e ações da fila");
    expect(board).not.toMatch(/<OperatorCompactBar[\s\S]*?<template[^>]*#filters>[\s\S]*?<\/OperatorCompactBar>/);
    expect(board).toContain("<OperatorSplitter");
    expect(board).not.toContain("<QueueColumnResizeHandle");
    expect(board).not.toContain("<QueueColumnStrip");
    expect(board).toContain('v-if="hasChannelQueueSignal || showSystemBand" #feedback');
    // A coluna é um bloco só, com o cabeçalho dentro (dono, 13/11/2026, prévia
    // `gestor-d`): nada de faixa de toolbar com linha embaixo.
    expect(boardColumn).toMatch(/<header\s+v-if="!phone && heading"/);
    expect(boardColumn).not.toContain("<OperatorToolbar");
    expect(boardColumn).toContain("<OrderBoardHeading");
    // O posto Saída usa o mesmo painel de filtros; não há cabeçalho de coluna na toolbar.
    expect(board).not.toContain('v-if="exitPostView && desktopZones[0]"');
    expect(board).toContain(':heading="!exitPostView"');
    // As colunas em abas são a última barra do topo: moram no `#below` do cabeçalho, e o
    // aviso da tela vem depois delas (dono, 20/11/2026, DEV-2026-063).
    expect(board).toMatch(
      /<template v-if="boardAsTabs && view === 'board' && zones\.length" #below>\s*<OperatorToolbar class="items-end pt-2 pb-0" data-board-zone-bar>/,
    );
    const header = board.slice(
      board.indexOf("<OperatorPageHeader"),
      board.indexOf("</OperatorPageHeader>"),
    );
    expect(header).not.toContain('size="lg"');
    expect(header).toMatch(/<NuxtTabs[\s\S]*?data-view-switch/);
    expect(header).not.toMatch(
      /<NuxtTabs\b(?=[^>]*data-view-switch)[^>]*color="neutral"/s,
    );
    // O `#below` é a navegação secundária (as colunas em abas), dentro do cabeçalho; o
    // sinal do canal mora no `#feedback`, nunca ali.
    expect(header).toContain("data-board-zone-bar");
    expect(runtimeOffenders(/<template\b[^>]*#below\b/)).toEqual(["pages/index.vue"]);
    const below = header.slice(header.indexOf("#below>"), header.indexOf("</OperatorToolbar>", header.indexOf("#below>")));
    expect(below).not.toContain("ChannelQueueSignal");
    expect(
      componentTags("Tabs", sources)
        .filter(({ tag }) => !/:content="false"/.test(tag))
        .map(({ file }) => file),
    ).toEqual([]);
  });

  it("mantém metadados dentro da anatomia canônica dos menus", () => {
    const boardMenu = readFileSync(
      new URL("../app/components/BoardMenu.vue", import.meta.url),
      "utf8",
    );
    const catalog = readFileSync(
      new URL("../app/pages/catalog.vue", import.meta.url),
      "utf8",
    );
    for (const source of [boardMenu, catalog]) {
      expect(source).not.toContain("#content-top");
      expect(source).toContain('slot: "freshness"');
      expect(source).toContain("<template #freshness>");
    }
    const freshness = readFileSync(
      new URL("../../operator-kit/app/components/ReadFreshness.vue", import.meta.url),
      "utf8",
    );
    expect(freshness).toContain("font-normal");
    expect(freshness).toContain("whitespace-normal");
    expect(freshness).not.toContain("whitespace-nowrap");
  });

  it("mantém login e filtros em formulários Nuxt UI", () => {
    const login = readFileSync(
      new URL(
        "../../operator-kit/app/components/OperatorLogin.vue",
        import.meta.url,
      ),
      "utf8",
    );
    const loginForm = readFileSync(
      new URL(
        "../../operator-kit/app/components/OperatorLoginForm.vue",
        import.meta.url,
      ),
      "utf8",
    );
    const filters = readFileSync(
      new URL(
        "../../operator-kit/app/components/FilterBar.vue",
        import.meta.url,
      ),
      "utf8",
    );
    expect(login).toContain("<NuxtModal");
    expect(login).not.toContain('role="dialog"');
    expect(loginForm).toContain("<NuxtForm");
    expect(login).not.toContain('as="form"');
    expect(filters).toContain("<NuxtForm");
  });

  it("não empilha cards dentro do modal de atalhos", () => {
    const shortcuts = readFileSync(
      new URL(
        "../../operator-kit/app/components/OperatorShortcutsHelp.vue",
        import.meta.url,
      ),
      "utf8",
    );
    expect(shortcuts).toContain("<NuxtModal");
    expect(shortcuts).toContain("<NuxtKbd");
    expect(shortcuts).toContain("<NuxtSeparator");
    expect(shortcuts).not.toContain("<NuxtCard");
  });

  it("mantém as ações dos avisos na cor semântica do Alert", () => {
    const inbox = readFileSync(
      new URL(
        "../../operator-kit/app/components/OperatorInbox.vue",
        import.meta.url,
      ),
      "utf8",
    );
    const actionSlots = [
      ...inbox.matchAll(/<template #actions\b[^>]*>([\s\S]*?)<\/template>/g),
    ].map((match) => match[1]!);
    expect(actionSlots.length).toBeGreaterThanOrEqual(4);
    // A principal é `solid` na cor do aviso; a secundária ("Visto", "Marcar como
    // lida") é `outline` (dono, 09/10/2026).
    for (const slot of actionSlots) {
      expect(slot).toMatch(/variant="(?:solid|outline)"/);
      expect(slot).not.toMatch(/variant="(?:link|ghost)"/);
    }
    expect(inbox).toContain(':color="alertColor(alert.tone)"');
    expect(inbox).toContain('class="min-w-0 basis-0 flex-[2]"');
    expect(inbox).toContain('class="min-w-0 basis-0 flex-1"');
    expect(inbox).toContain(
      ":color=\"isHighlighted(item) ? 'warning' : 'neutral'\"",
    );
    expect(inbox.match(/variant="solid"/g)?.length).toBeGreaterThanOrEqual(4);
  });

  it("padroniza os metadados dos cards de consciência da fila", () => {
    const queue = readFileSync(
      new URL("../app/components/QueueView.vue", import.meta.url),
      "utf8",
    );
    expect(queue).toMatch(
      /data-queue-progress[\s\S]*?color="neutral"[\s\S]*?:label="`\$\{workingCount\} /,
    );
    expect(queue).toMatch(
      /data-queue-system[\s\S]*?color="neutral"[\s\S]*?:label="`\$\{awareness\?\.system_window_minutes \?\? 15\} min`"/,
    );
    expect(queue).toContain("'grid-cols-[minmax(0,1fr)_minmax(0,2fr)]'");
    // O item da vez: destaque semântico oficial (PageCard highlight), dono 07/10.
    expect(queue).toContain(':highlight="item.card.ref === focusRef"');
    expect(queue).toContain('highlight-color="primary"');
  });

  it("não usa cards como simples divisores dentro de outros cards", () => {
    const negotiations = readFileSync(
      new URL("../app/components/OrderIFoodNegotiations.vue", import.meta.url),
      "utf8",
    );
    const feeds = readFileSync(
      new URL("../app/pages/feeds.vue", import.meta.url),
      "utf8",
    );
    const unavailable = readFileSync(
      new URL(
        "../../operator-kit/app/components/OperatorSessionUnavailable.vue",
        import.meta.url,
      ),
      "utf8",
    );
    const channelHealth = readFileSync(
      new URL("../app/components/ChannelHealthChecklist.vue", import.meta.url),
      "utf8",
    );
    // A negociação é UM card de primeiro nível, abaixo do card do pedido
    // (#after-summary, dono, 08/10/2026); dentro dele, cada solicitação se separa
    // por Separator, nunca por outro card.
    expect(negotiations.match(/<NuxtCard\b/g)).toHaveLength(1);
    expect(negotiations).toContain("<NuxtSeparator");
    const page = readFileSync(new URL("../app/pages/[ref].vue", import.meta.url), "utf8");
    const afterSummary = page.slice(page.indexOf("<template #after-summary>"));
    expect(afterSummary.indexOf("<OrderIFoodNegotiations")).toBeGreaterThan(0);
    expect(page.slice(page.indexOf("<template #summary>"), page.indexOf("<template #after-summary>"))).not.toContain("<OrderIFoodNegotiations");
    expect(feeds).toMatch(/<NuxtAlert[\s\S]*?data-automatic-row/);
    expect(feeds).not.toMatch(/<NuxtCard[^>]*data-automatic-row/);
    expect(unavailable).toContain("<NuxtEmpty");
    expect(unavailable).not.toContain("<NuxtCard");
    expect(channelHealth).toContain("<NuxtAlert");
    expect(channelHealth).toContain("<NuxtSeparator");
    expect(channelHealth).not.toContain("<NuxtCard");
  });

  it("entrega cards e estados de feedback aos componentes Nuxt UI", () => {
    const appConfig = readFileSync(
      new URL("../../operator-kit/app/app.config.ts", import.meta.url),
      "utf8",
    );
    const card = readFileSync(
      new URL("../app/components/OrderCard.vue", import.meta.url),
      "utf8",
    );
    const cardActions = readFileSync(
      new URL("../app/components/OrderCardActions.vue", import.meta.url),
      "utf8",
    );
    const feeds = readFileSync(
      new URL("../app/pages/feeds.vue", import.meta.url),
      "utf8",
    );
    const courier = readFileSync(
      new URL("../app/components/OrderCourierPanel.vue", import.meta.url),
      "utf8",
    );
    const catalog = readFileSync(
      new URL("../app/pages/catalog.vue", import.meta.url),
      "utf8",
    );
    const customers = readFileSync(
      new URL("../app/pages/customers/[ref].vue", import.meta.url),
      "utf8",
    );
    const bindings = readFileSync(
      new URL("../app/components/CatalogBindingReview.vue", import.meta.url),
      "utf8",
    );
    const workstations = readFileSync(
      new URL("../app/pages/workstations.vue", import.meta.url),
      "utf8",
    );
    const productPanel = readFileSync(
      new URL("../app/components/CatalogProductPanel.vue", import.meta.url),
      "utf8",
    );
    expect(appConfig).toMatch(
      /card:\s*\{[\s\S]*?header:\s*["']p-4 sm:p-4["'][\s\S]*?body:\s*["']p-4 sm:p-4 has-\[>\[data-slot=root\]:only-child>table\]:p-0 has-\[>\[data-slot=root\]:only-child>\[data-slot=item\]\[data-state\]\]:py-0["'][\s\S]*?footer:\s*["']p-4 sm:p-4["']/,
    );
    expect(appConfig).toMatch(
      /pageCard:\s*\{[\s\S]*?container:\s*["']p-4 sm:p-4["']/,
    );
    expect(card).toMatch(/<NuxtCard\s+(?:v-(?:if="compact"|else)\s+)?as="article"/);
    expect(card).toContain(
      // 1fr, não minmax(0,1fr): numa grade que rola, o corpo não pode encolher
      // abaixo do conteúdo (o rodapé subia por cima dele na Saída). Sem h-full
      // (dono, 08/10/2026): esticado até o mais alto da linha, o cartão curto da
      // Saída larga ganhava uma faixa vazia acima do rodapé.
      'class="grid grid-cols-[minmax(0,1fr)] grid-rows-[auto_1fr_auto]"',
    );
    expect(card).toContain(":variant=\"selected ? 'subtle' : 'outline'\"");
    expect(card).toContain("<template #header>");
    expect(card).toContain("<template #footer>");
    // 1/3 + 2/3 quando o rodapé tem largura para isso; abaixo, empilha legível.
    // O rodapé de gestos é um componente só (cartão inteiro e compacto do Painel).
    expect(card).toContain("<OrderCardActions");
    expect(cardActions).toContain("'@[22rem]:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]'");
    // A linha dos botões continua alinhada pela base; o porquê de um botão travado
    // vai escrito logo abaixo dela, dentro do mesmo contêiner (WP-G06).
    expect(cardActions).toContain('class="@container flex flex-col gap-1.5"');
    expect(cardActions).toContain('class="flex items-end gap-2"');
    expect(cardActions).toContain("data-card-blocked-reason");
    // Cartão sem cabeçalho nem rodapé destacados (conjunto mínimo, regra do dono): o
    // título e as ações moram no corpo, sem a divisória dos slots oficiais. O
    // `OrderCard` (acima) é a exceção da Saída: o cartão do pedido tem cabeçalho.
    for (const source of [feeds, workstations, catalog, bindings]) {
      expect(source).not.toContain("#header");
      expect(source).not.toContain("#footer");
    }
    // O painel do produto delega gaveta, rodapé e descarte ao casco canônico.
    expect(productPanel).not.toContain("#header");
    expect(productPanel).toContain("<OperatorFormShell");
    expect(productPanel).toContain("<OperatorFormSection");
    expect(productPanel).not.toContain("<template #footer>");
    expect(courier).not.toContain("#header");
    expect(courier).not.toContain("#footer");
    expect(catalog).not.toContain('<NuxtCard v-if="loading"');
    // O carregando, o vazio e o erro da matriz são o estado da tela da `OperatorTable`.
    expect(catalog).toContain(':loading="pending"');
    expect(catalog).toContain('what="o catálogo"');
    expect(customers).not.toContain("#header");
    expect(customers).not.toContain("#footer");
    expect(card).not.toContain("data-card-pack-declare");
    expect(offenders(/<article\b/)).toEqual([]);
    expect(offenders(/<style\b/)).toEqual([]);
  });

  it("mantém chrome fora da rolagem e filas responsivas no celular", () => {
    const shell = readFileSync(
      new URL(
        "../../operator-kit/app/components/OperatorSuiteShell.vue",
        import.meta.url,
      ),
      "utf8",
    );
    const queue = readFileSync(
      new URL("../app/components/QueueView.vue", import.meta.url),
      "utf8",
    );
    const board = readFileSync(
      new URL("../app/pages/index.vue", import.meta.url),
      "utf8",
    );
    const pageHeader = readFileSync(
      new URL(
        "../../operator-kit/app/components/OperatorPageHeader.vue",
        import.meta.url,
      ),
      "utf8",
    );
    expect(shell).not.toContain('class="min-h-0 flex-1 overflow-y-auto"');
    // A barra inferior é o componente do kit (o exemplo oficial "With bottom tab bar");
    // o `:ui` dela mora no `OperatorQuickBar`, nunca no shell nem nas telas.
    expect(shell).toContain("<OperatorQuickBar");
    expect(shell).toContain("data-suite-rail-footer");
    expect(shell).toContain("flex-col items-center");
    expect(shell).toContain("data-suite-rail-navigation");
    // Rail em três estados (PR-K4, dono 08/10/2026): só peças oficiais. Seções no
    // NavigationMenu vertical recolhível, com tooltip e popover; sidebar recolhível e
    // redimensionável de 12 a 20 rem; nenhum `:ui` por instância.
    expect(shell).toMatch(
      /<NuxtNavigationMenu\s+:collapsed="isCollapsed"[\s\S]*?orientation="vertical"\s+tooltip\s+popover[\s\S]*?data-suite-rail-navigation/,
    );
    expect(shell).toMatch(
      /<NuxtDashboardSidebar[\s\S]*?collapsible\s+resizable\s+:collapsed-size="4"[\s\S]*?:min-size="12"\s+:max-size="20"/,
    );
    expect(shell).not.toMatch(/\s:ui="/);
    expect(shell).not.toContain('class="w-fit self-center"');
    expect(shell).toContain('<OperatorInbox placement="rail" />');
    expect(queue).toContain("sm:grid-cols-[80px_minmax(0,1fr)]");
    // Três colunas só a partir do xl, com 240 px para total e gesto; abaixo disso
    // o gesto desce para baixo do conteúdo (184 px cortavam "Recusar | Aceitar").
    expect(queue).toContain("xl:grid-cols-[92px_minmax(0,1fr)_240px]");
    expect(queue).toContain('<template v-if="printedKey(item)" #trailing>');
    expect(queue).toMatch(
      /<NuxtKbd\s+value="enter"\s+size="sm"\s+variant="soft"\s+data-queue-key/,
    );
    expect(queue).not.toContain('size="xl"');
    expect(pageHeader).toContain("flex-nowrap overflow-x-auto no-scrollbar");
    const timeSurfaces = [
      board,
      readFileSync(
        new URL("../app/components/OrderCard.vue", import.meta.url),
        "utf8",
      ),
    ]
      .join("\n")
      .replaceAll(/\s+/g, " ");
    expect(timeSurfaces).toMatch(
      /clock\.tone === ['"]late['"][^?]{0,80}\? ['"]error['"]/,
    );
    expect(timeSurfaces).not.toMatch(
      /clock\.tone === ['"]late['"][^?]{0,80}\? ['"]warning['"]/,
    );
  });

  it("não mistura o estado da visão com a fileira de botões do cabeçalho", () => {
    const board = readFileSync(
      new URL("../app/pages/index.vue", import.meta.url),
      "utf8",
    );
    expect(board).not.toContain("data-board-view-label");
    // O título é sempre "Pedidos" (D, 13/11/2026): o balcão é o mesmo painel com
    // colunas recolhidas, não uma tela com outro nome; não há selo repetindo a visão.
    expect(board).toContain('title="Pedidos"');
    expect(board).not.toContain("viewLabel");
  });

  it("tabela no card é branca de ponta a ponta, e a do Catálogo cabe no card", () => {
    const appConfig = readFileSync(
      new URL("../../operator-kit/app/app.config.ts", import.meta.url),
      "utf8",
    ).replaceAll(/\s+/g, " ");
    // O oficial pinta cabeçalho fixo e coluna fixada com `bg-default/75` (o bege da
    // página): a tabela ficava creme dentro do card branco (dono, 07/10/2026).
    expect(appConfig).toContain(
      'pinned: { true: { th: "sticky bg-card z-1", td: "sticky bg-card z-1" }',
    );
    expect(appConfig).toContain(
      'header: { thead: "sticky top-0 inset-x-0 bg-card z-1" }',
    );
    const catalog = readFileSync(
      new URL("../app/pages/catalog.vue", import.meta.url),
      "utf8",
    );
    // Grade sem coluna declarada deixa a tabela crescer até o conteúdo e o card
    // corta a ponta direita, onde mora o ⋯ fixado.
    // A grade mora na `OperatorTable` (`fill`); o Catálogo só pede.
    const table = readFileSync(
      new URL("../../operator-kit/app/components/OperatorTable.vue", import.meta.url),
      "utf8",
    );
    expect(table).toContain(
      "grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)] grid-rows-[minmax(0,1fr)]",
    );
    expect(catalog).toMatch(/\n\s+fill\n/);
    expect(catalog).toContain('pinned-end="actions"');
    expect(catalog).toContain("#actions-cell");
    // Sem grade de planilha: só a divisa entre canais e feeds.
    expect(catalog).not.toContain("border-l border-l-border");
    // O selo "Oculto" já diz; riscar o nome repetia, e o Switch neutral pintava escuro.
    expect(catalog).not.toContain("line-through decoration-1");
    expect(catalog).not.toContain("rowStatuses[row.sku]?.off ? 'neutral' : 'success'");
  });

  it("Em andamento agrupa cada grupo numa lista emoldurada", () => {
    const queue = readFileSync(
      new URL("../app/components/QueueView.vue", import.meta.url),
      "utf8",
    );
    expect(queue).toContain(':data-queue-working-list="group.key"');
    // Duas linhas (dono, 08/10): código · nome em cima; a situação embaixo, truncada,
    // com o tempo e a seta na linha dela.
    expect(queue).toContain("data-queue-working-row");
    expect(queue).toMatch(/class="truncate op-micro[^"]*"\s+:title="item.summary"/);
    expect(queue).toContain("ms-auto flex shrink-0 items-center gap-2 self-end");
    // Sem isto no tema o truncate não corta: o rótulo do Accordion cresce com o texto.
    expect(
      readFileSync(new URL("../../operator-kit/app/app.config.ts", import.meta.url), "utf8"),
    ).toContain('slots: { label: "min-w-0 flex-1" }');
    const appConfig = readFileSync(
      new URL("../../operator-kit/app/app.config.ts", import.meta.url),
      "utf8",
    );
    expect(appConfig).toContain(
      "has-[>[data-slot=root]:only-child>[data-slot=item][data-state]]:py-0",
    );
  });

  it("menu de ação é o ⋯ do kit ou ActionList; NavigationMenu é do kit (ledger)", () => {
    const offenders = readdirSync(new URL("../app", import.meta.url), {
      recursive: true,
    })
      .map(String)
      .filter((path) => path.endsWith(".vue"))
      .filter((path) =>
        readFileSync(
          new URL(`../app/${path}`, import.meta.url),
          "utf8",
        ).includes("<NuxtNavigationMenu"),
      );
    expect(offenders).toEqual([]);
    const cardMenu = readFileSync(
      new URL("../app/components/OrderCardMenu.vue", import.meta.url),
      "utf8",
    );
    expect(cardMenu).toContain("<OperatorMoreMenu");
    expect(cardMenu).toContain("<NuxtModal");
  });
});
