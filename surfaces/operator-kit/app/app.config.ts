import { WRAP_TEXT } from "./presentation/wrapText";

// Tokens do Nuxt UI redefinidos dentro do rail (ver `ui.dashboardSidebar`).
const RAIL_SCOPE = [
  "bg-rail text-rail-foreground",
  "[--ui-text:var(--rail-foreground)]",
  "[--ui-text-muted:var(--rail-foreground)]",
  "[--ui-text-dimmed:var(--rail-foreground)]",
  "[--ui-text-toned:var(--rail-foreground)]",
  "[--ui-text-highlighted:var(--rail-foreground)]",
  "[--primary:var(--rail-foreground)]",
  "[--ui-primary:var(--rail-foreground)]",
  "[--primary-ink:var(--rail-foreground)]",
  "[--ui-bg-elevated:rgb(0_0_0/0.4)]",
  "[--ui-bg:var(--rail)]",
  "[--ui-border:color-mix(in_srgb,var(--rail-foreground)_25%,transparent)]",
].join(" ");

const FIELD_OUTLINE = "bg-field"; // o fundo do campo de formulário (ver `ui.input` e `ui.card`)

// Cabeçalho de diálogo e de gaveta lateral com o X na linha (ver `ui.modal`).
const OVERLAY_HEADER_WITH_CLOSE = {
  wrapper: "min-w-0 flex-1",
  // `ms-auto`: sem título, o X continua na ponta da direita.
  close: "static ms-auto shrink-0 self-start sm:-me-2",
};

export default defineAppConfig({
  ui: {
    // O título da barra do topo não se corta ("cópia não se corta"; achado do B.I.,
    // PR-K5): o oficial leva `truncate`, e a 390 px saía "Quem compra no balc…". Aqui
    // ele quebra em linhas (`WRAP_TEXT` desfaz as três propriedades do `truncate` na
    // cascata) e a barra cresce além dos 56 px só quando precisa (`min-h`). A
    // coluna da direita é `shrink-0` no oficial: o título nunca empurra os botões.
    //
    // No celular (abaixo de `sm`, README "Barra do topo no celular"), a coluna da
    // esquerda ocupa a sobra (`flex-1`) e pode quebrar (`flex-wrap`): o título fica com
    // toda a largura que sobra ao lado do ☰ e do voltar (`flex-1 basis-0`), e o estado
    // (`data-page-header-status`, `basis-full`) desce para a segunda linha em vez de se
    // espremer por cima do título.
    dashboardNavbar: {
      slots: {
        root: "bg-card h-auto min-h-(--ui-header-height) py-1",
        left: "max-sm:flex-1 max-sm:flex-wrap max-sm:gap-y-0.5",
        // `min-w-min`: o título quebra entre palavras, mas nunca fica mais estreito que a
        // maior delas. Com `min-w-0` a barra cheia da mesa do Gestor espremia "Pedidos"
        // em 47 px, e o "s" ficava por baixo do selo de atualização (03/11/2026).
        title: `${WRAP_TEXT} text-pretty min-w-min max-sm:flex-1 max-sm:basis-0`,
      },
    },
    dashboardToolbar: { slots: { root: "bg-card" } },
    checkbox: {
      slots: {
        base: "relative overflow-visible after:absolute after:content-[''] after:start-1/2 after:top-1/2 after:-translate-x-1/2 after:-translate-y-1/2 after:size-control",
        indicator: "rounded-[inherit]",
      },
    },
    switch: {
      slots: {
        base: "relative after:absolute after:content-[''] after:start-1/2 after:top-1/2 after:-translate-x-1/2 after:-translate-y-1/2 after:size-control",
      },
    },
    radioGroup: {
      slots: {
        base: "relative overflow-visible after:absolute after:content-[''] after:start-1/2 after:top-1/2 after:-translate-x-1/2 after:-translate-y-1/2 after:size-control",
        indicator: "rounded-full",
      },
    },
    // O maior tamanho oficial (3xl) basta para presença, mas não para contagens
    // como “6” e “9+”. Só o Chip numérico recebe um degrau extra. Mantemos o
    // círculo de 16 px aprovado, com texto de 12 px para manter a leitura compacta.
    // Anel de 2 px, a espessura do traço dos ícones Lucide (dono, 08/10/2026,
    // PR #1539). O anel é `ring-bg` do Nuxt UI: tem a cor do fundo onde o chip
    // está e o descola do ícone (no rail dourado, o `--ui-bg` do escopo do rail).
    // O `4xl` numerado é exceção declarada: o `3xl` oficial não lê dois dígitos.
    // O `5xl` é o do ícone de app da Central (80 px): 16 px ali sumia ao lado do ícone
    // (dono, 01/12/2026: "desproporcional, precisa aumentar"), e 24 px com número de
    // 14 px é a proporção do contador de um ícone de app no celular.
    chip: {
      slots: { base: "ring-2" },
      variants: {
        size: {
          "4xl": "h-4 min-w-4 px-1 text-[12px]/none",
          "5xl": "h-6 min-w-6 px-1.5 text-sm/none font-semibold",
        },
      },
    },
    // `soft` é uma variante oficial do Kbd. Defini-la aqui evita que atalhos
    // idênticos mudem de aparência conforme a tela ou o componente consumidor.
    kbd: {
      defaultVariants: { variant: "soft" },
    },
    // Botão: o conjunto mínimo (dono, 08/10/2026, PR #1539) é tamanho `md` ou
    // `xl`, variante `solid`/`outline`/`ghost` e cor `primary`/`neutral`/`error`;
    // estado ativo por `active` + `active-variant`/`active-color`, nunca por ternário
    // no `variant`. A trava é `tests/guardrails.minimalSet.test.ts`. O default do
    // tema continua o oficial (`primary` `solid` `md`): trocá-lo repintaria em
    // silêncio cada `<NuxtButton>` sem cor escrita, que hoje é o gesto principal.
    //
    // Texto latão sobre latão a 10% (`soft`) precisa do tom de tinta do tema para
    // passar o AA (4,5:1); ver `--primary-ink` em operator-theme.css. Só a cor do
    // texto muda; anatomia e variantes continuam as do Nuxt UI. Fica para o estado
    // ativo do rail (`active-variant="soft"`).
    //
    // Conteúdo no MEIO do botão (dono, 10/10/2026). O oficial só centra com `block`;
    // sem ele, o botão esticado pela grade ou por `w-full` (tecla do teclado de PIN,
    // ação que divide a linha) deixava o rótulo encostado à esquerda. Botão que é
    // linha de lista (rótulo à esquerda de propósito) diz `justify-start`.
    button: {
      slots: { base: "justify-center" },
      compoundVariants: [
        { color: "primary", variant: "soft", class: "text-(--primary-ink)" },
        // O `solid` oficial clareia o fundo com `bg-primary/75` no hover/active: no
        // claro o branco cai para 3,07:1. O token `--primary-hover` é opaco e passa
        // o AA nos dois temas (trava: `tests/primarySolidContrast.test.ts`).
        { color: "primary", variant: "solid", class: "hover:bg-(--primary-hover) active:bg-(--primary-hover)" },
      ],
    },
    // Selo: uma variante só, `soft` (sem borda), nas 6 cores neutral, primary,
    // info, success, warning e error (dono, 08/10/2026, PR #1539). Ninguém escreve
    // `variant` num selo; a trava é `tests/guardrails.minimalSet.test.ts`. AA medido
    // na proposta: mínimo 4,59:1; o primary usa a tinta `--primary-ink`.
    badge: {
      defaultVariants: { variant: "soft" },
      compoundVariants: [
        { color: "primary", variant: "soft", class: "text-(--primary-ink)" },
      ],
    },
    // Rail dourado (dono, 08/10/2026, PR #1539): todo DashboardSidebar da suíte
    // redefine os tokens do Nuxt UI SÓ dentro dele, e as peças canônicas que moram
    // ali (Button, NavigationMenu, Chip, Tooltip de gatilho) leem o dourado sem
    // classe nova nem `:ui` por instância. `--ui-bg` = o rail, para o anel do Chip
    // (`ring-bg`) ter a cor do fundo; `--primary-ink` também, porque o estado ativo
    // (`primary` `soft`) usa essa tinta e ela é resolvida no `:root` (latão sobre
    // latão). `content` é o mesmo rail aberto como slideover abaixo de `lg`.
    dashboardSidebar: {
      slots: {
        root: RAIL_SCOPE,
        content: RAIL_SCOPE,
      },
      variants: {
        side: { left: { root: "border-e-0" } },
      },
    },
    popover: { slots: { content: "bg-popover" } },
    // O X do cabeçalho entra na linha do título, em vez de flutuar por cima dela.
    // O oficial posiciona o fechar em `absolute top-4 end-4` e não reserva o lugar
    // dele: título ou descrição que chegam à borda passam por baixo do X (no PDV, a
    // 375 px, o X cobria uma palavra da frase do Recebimento, #2806). Aqui o fechar
    // é o último item da linha flexível do cabeçalho, no alto (`self-start`), e o
    // texto ganha o resto da largura e quebra antes dele. O lugar na tela é o mesmo
    // do oficial (16 px do topo e da borda; o `sm:-me-2` desfaz os 8 px a mais do
    // `sm:px-6`). A trava está em `tests/components/OverlayHeader.test.ts`.
    slideover: { slots: { content: "bg-card", ...OVERLAY_HEADER_WITH_CLOSE } },
    modal: { slots: { content: "bg-card", ...OVERLAY_HEADER_WITH_CLOSE } },
    drawer: { slots: { content: "bg-card" } },
    tooltip: { slots: { content: "bg-popover text-default" } },
    dropdownMenu: { slots: { content: "bg-popover" } },
    contextMenu: { slots: { content: "bg-popover" } },
    // O `subtle` oficial usa cor/10, portanto é translúcido. Nas superfícies de
    // operador os Alerts também aparecem sobre conteúdo rolável; a tinta precisa
    // ser pré-composta com a superfície do tema para continuar sutil, mas opaca.
    // A anatomia, o padding, a borda e as variantes continuam sendo do Nuxt UI.
    // Conjunto mínimo (dono, 08/10/2026): `subtle` × info/success/warning/error.
    // `primary` e `neutral` estão fora do conjunto, mas ainda têm uso no próprio kit
    // (1 e 6 escritos, mais os ligados do OperatorInbox, contados em 08/10 depois de o
    // Gestor zerar os seus); ficam até a migração desses avisos e morrem com ela.
    //
    // Descrição na cor plena em todo aviso (dono, 10/10/2026: "aplica em todos"). O
    // oficial a desenha com `opacity-90` e, sobre o fundo pré-composto, 5 de 10
    // combinações ficavam abaixo do AA (success/warning/error no claro, info/error no
    // escuro; 4,24:1 no `warning`). Na cor plena todas passam de 4,9:1. Mescla com o
    // default: o `text-sm` fica. O `primary` ainda ficaria abaixo no claro (latão
    // sobre latão a 10%, 4,35:1) e usa a tinta `--primary-ink`, como o Badge e o
    // Button `soft`. A trava é `tests/alertContrast.test.ts`.
    //
    // Botões que empilham ocupam a largura toda (dono, 27/10/2026): no celular os botões
    // do aviso vão um por linha, esticados; da tela `sm` para cima, seguem lado a lado no
    // tamanho do texto. A régua é a tela e não o aviso: `@container` no aviso fixa a
    // largura dele, e o aviso dentro de um popover (o "Por que espera" do quadro do
    // Gestor) encolhia a zero e sumia.
    //
    // O fechar tem 44 px de área de toque (#2746). O oficial desenha o X com 20 px e
    // sem preenchimento (`p-0`): medido no navegador, o alvo efetivo era de 18 px, e
    // no tablet do balcão o toque errava. O ícone continua pequeno; quem cresce é a
    // área que recebe o toque (`after:-inset-3`: 12 px para cada lado, 20 + 24 = 44).
    // `ms-1.5` afasta o X da ação vizinha, para a área maior não roubar o toque dela.
    // Quem desenha o fechar com outro tamanho (`size-8`, 32 px, na faixa do cabeçalho
    // e no `useAlertDismissals`) ajusta a sobra (`after:-inset-1.5`). A trava é
    // `tests/alertCloseTarget.test.ts`.
    alert: {
      slots: {
        description: "opacity-100",
        root: "max-sm:flex-wrap max-sm:items-start",
        actions: "max-sm:basis-full max-sm:flex-col max-sm:items-stretch",
        close: "relative ms-1.5 after:absolute after:-inset-3",
      },
      compoundVariants: [
        {
          // No aviso vertical a ação mora sob o texto (o `actions` dentro do wrapper, que
          // segue largo no celular), e o `actions` filho direto da raiz só guarda o
          // fechar: ele fica no canto superior direito também no celular, sem descer
          // para uma linha própria que gasta altura (dono, 02/11/2026).
          orientation: "vertical",
          class: {
            root: "max-sm:*:data-[slot=actions]:basis-auto max-sm:*:data-[slot=actions]:flex-row",
          },
        },
        {
          color: "primary",
          variant: "subtle",
          class: {
            root: "bg-[color-mix(in_srgb,var(--primary)_10%,var(--card))] text-(--primary-ink)",
          },
        },
        {
          color: "success",
          variant: "subtle",
          class: {
            root: "bg-[color-mix(in_srgb,var(--success)_10%,var(--card))]",
          },
        },
        {
          color: "info",
          variant: "subtle",
          class: {
            root: "bg-[color-mix(in_srgb,var(--info)_10%,var(--card))]",
          },
        },
        {
          color: "warning",
          variant: "subtle",
          class: {
            root: "bg-[color-mix(in_srgb,var(--warning)_10%,var(--card))]",
          },
        },
        {
          color: "error",
          variant: "subtle",
          class: {
            root: "bg-[color-mix(in_srgb,var(--destructive)_10%,var(--card))]",
          },
        },
        {
          color: "neutral",
          variant: "subtle",
          class: {
            root: "bg-[color-mix(in_srgb,var(--muted)_50%,var(--card))]",
          },
        },
      ],
    },
    // Abas (pílula e sublinhada) são uma faixa de escolha, como os `OperatorQuickFilters`: o rótulo
    // nunca corta em reticência ("Story no Instag…", Marketing a 390 px). Cabendo,
    // nada muda (as abas crescem e dividem a faixa); não cabendo, a faixa rola de lado
    // com cada aba inteira (o rótulo que cabe, dono 10/10/2026).
    tabs: {
      compoundVariants: [
        {
          variant: "pill",
          orientation: "horizontal",
          class: {
            list: "overflow-x-auto overscroll-x-contain [scrollbar-width:none]",
            trigger: "shrink-0",
          },
        },
        {
          // Na aba sublinhada a rolagem recorta o que passa da caixa da lista: o traço
          // da aba ativa sobe para dentro dela (antes ficava 1 px sobre a borda).
          // Dentro de uma `OperatorToolbar` a linha é a da faixa: a lista não desenha a
          // dela, senão ficam duas linhas com um vão entre elas (dono, 02/11/2026); e
          // sem o `-mb-px` oficial, que punha o traço da aba ativa sob a borda da faixa,
          // onde a rolagem da faixa o recortava.
          variant: "link",
          orientation: "horizontal",
          class: {
            list: "overflow-x-auto overscroll-x-contain [scrollbar-width:none] in-data-operator-toolbar:mb-0 in-data-operator-toolbar:border-b-0",
            trigger: "shrink-0",
            indicator: "bottom-0",
          },
        },
      ],
    },
    // O mês do calendário é o botão que troca a vista: "outubro de 2026" cortava em
    // reticência entre as setas a 390 px. Sem ícone para onde encolher, o rótulo quebra
    // linha (o rótulo que cabe, dono 10/10/2026). Cabendo, nada muda.
    calendar: {
      slots: {
        heading:
          "[&_[data-slot=label]]:whitespace-normal [&_[data-slot=label]]:overflow-visible [&_[data-slot=label]]:text-clip",
      },
    },
    accordion: {
      // O rótulo do item é item flex sem `min-w-0` no Nuxt UI: um texto longo no
      // slot default empurra a seta para fora e `truncate` nunca corta. Com
      // `min-w-0 flex-1` o rótulo cede espaço e a seta fica na borda (Em andamento
      // do Gestor, dono, 08/10/2026: a linha da situação trunca).
      slots: { label: "min-w-0 flex-1" },
    },
    // Cartão: o de topo é `outline` (default); cartão dentro de outro cartão é
    // `soft` (só fundo, sem borda dupla), escrito na chamada (dono, 08/10/2026).
    // `subtle` não entra. Não há regra de CSS que force o aninhado: é a chamada que
    // diz, e a trava proíbe `subtle`/`solid` novos.
    card: {
      // Densidade operacional única. O UCard oficial sobe para 24 px no body em
      // `sm`; no Gestor isso desperdiça uma linha útil em cada unidade da fila.
      // Conservamos anatomia, variantes e divisores do Nuxt UI, mas fixamos os
      // três slots em 16 px — exatamente o contrato documentado no Kitchen Sink.
      // Tabela que é o conteúdo inteiro do card fica integrada a ele, sem padding
      // (dono, 07/10/2026): a borda e o fundo branco são do card, as linhas vão de
      // ponta a ponta. Com mais coisas no corpo (o resumo do pedido), o padding fica.
      // Accordion como conteúdo inteiro é uma lista emoldurada: sem padding vertical,
      // o gatilho de cada item já dá o respiro (Em andamento, dono, 07/10/2026).
      // O `[data-state]` separa o item do Accordion do item do Timeline, que tem a
      // mesma anatomia (root > item) e precisa do padding: sem ele a Linha do tempo
      // do detalhe encostava no cabeçalho e na base do card (dono, 08/10/2026).
      // Destaque semântico do item da vez num Card (dono, 08/10/2026): o mesmo traço
      // do `PageCard highlight` (anel de 2 px na primária). O Card oficial não tem a prop;
      // quem usa marca `data-highlight` e o tema desenha, uma vez só para os 9 apps.
      // `data-highlight="ready"` é o próximo a sair, na anatomia da moldura do KDS (borda
      // de 2 px, fundo e halo), no dourado da primária (dono, 02/11/2026: o anel fino
      // deixava dúvida sobre qual era o da vez; a cor é a da casa, não o verde).
      slots: {
        root: "data-[highlight=true]:ring-2 data-[highlight=true]:ring-primary data-[highlight=ready]:ring-2 data-[highlight=ready]:ring-primary data-[highlight=ready]:bg-primary/8 data-[highlight=ready]:shadow-[0_0_0_6px_color-mix(in_oklab,var(--primary)_15%,transparent)]",
        header: "p-4 sm:p-4",
        body: "p-4 sm:p-4 has-[>[data-slot=root]:only-child>table]:p-0 has-[>[data-slot=root]:only-child>[data-slot=item][data-state]]:py-0",
        footer: "p-4 sm:p-4",
      },
      variants: {
        variant: {
          outline: { root: "bg-card" },
          // Campo dentro do soft (cartão dentro de cartão) pinta `--field-on-soft`: branco
          // no claro, o tom da página no escuro (dono, 19/12/2026; `operator-theme.css`).
          soft: { root: "[--field:var(--field-on-soft)]" },
          solid: { description: "text-inverted opacity-100" },
        },
      },
      defaultVariants: { variant: "outline" },
    },
    // PageCard fica reservado a cartões navegáveis ou destaques semânticos. Sua
    // densidade acompanha UCard para não criar uma segunda escala de padding.
    pageCard: {
      slots: {
        container: "p-4 sm:p-4",
      },
      // Mesmo fundo do UCard outline: cartão é branco, também o horizontal da Grade
      // (dono, 07/10/2026). O bege fica só para a página.
      variants: {
        variant: {
          outline: { root: "bg-card" },
        },
      },
    },
    // Altura de controle: os tamanhos oficiais do Nuxt UI, sem exceção por app. Campo,
    // select e item de lista ficam na altura `md` (32 px), a mesma do botão, em todos
    // os apps, inclusive PDV e Cozinha (dono, 09/10/2026, opção 1). O opt-in de toque
    // de 44 px dos sete apps não migrados saiu: nenhuma regra infla controle por app.
    // Todo campo pinta `bg-field` no lugar do `bg-default` oficial: o tom da página, a não
    // ser dentro do cartão `soft`, que troca o `--field` (ver `card` acima).
    input: { variants: { variant: { outline: FIELD_OUTLINE } } },
    // Dia, mês e ano são alvos de toque de 32 px; a margem negativa guarda a altura do campo.
    inputDate: { slots: { segment: "min-h-8 -my-1 content-center not-data-[segment=literal]:min-w-8" }, variants: { variant: { outline: FIELD_OUTLINE } } },
    inputMenu: { variants: { variant: { outline: FIELD_OUTLINE } } },
    inputNumber: { variants: { variant: { outline: FIELD_OUTLINE } } },
    inputTags: { variants: { variant: { outline: FIELD_OUTLINE } } },
    inputTime: { variants: { variant: { outline: FIELD_OUTLINE } } },
    pinInput: { variants: { variant: { outline: FIELD_OUTLINE } } },
    textarea: { variants: { variant: { outline: FIELD_OUTLINE } } },
    select: {
      slots: { content: "bg-popover" },
      variants: { variant: { outline: `${FIELD_OUTLINE} disabled:bg-field` } },
    },
    selectMenu: {
      slots: { content: "bg-popover" },
      variants: { variant: { outline: `${FIELD_OUTLINE} disabled:bg-field` } },
    },
    // Tabela mora dentro do card branco (dono, 07/10/2026). O cabeçalho fixo e a
    // coluna fixada do Nuxt UI pintam `bg-default/75`, que aqui é o bege da página
    // a 75%: a tabela ficava creme por cima do card, e o que rola por baixo da coluna
    // fixada vazava por ela. Mesmo fundo do card, opaco; o resto é o oficial.
    table: {
      // Tabela integrada ao card (sem padding): o contêiner rolável, quando focável
      // pelo teclado, desenha o anel PARA DENTRO. Para fora, o recorte do card o
      // cortava (a varredura de geometria do Kitchen Sink reprovava o foco).
      slots: {
        root: "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary",
      },
      variants: {
        pinned: {
          true: { th: "sticky bg-card z-1", td: "sticky bg-card z-1" },
        },
        sticky: {
          true: {
            thead: "sticky top-0 inset-x-0 bg-card z-1",
            tfoot: "sticky bottom-0 inset-x-0 bg-card z-1",
          },
          header: { thead: "sticky top-0 inset-x-0 bg-card z-1" },
          footer: { tfoot: "sticky bottom-0 inset-x-0 bg-card z-1" },
        },
      },
    },
  },
});
