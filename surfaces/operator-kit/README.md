# operator-kit: Nuxt layer compartilhado das superfícies de operador

Fundação comum das oito superfícies de operador: `pos-nuxt`, `orders-nuxt`,
`kds-nuxt`, `production-nuxt`, `purchase-nuxt`, `marketing-nuxt`, `bi-nuxt` e a
Central (`hub-nuxt`). Centraliza BFF, segurança, resiliência, sessão e a base
do design system sem absorver regras específicas de cada domínio.

**Última verificação dos consumidores:** 2026-09-10, contra os oito
`nuxt.config.ts` do `HEAD`.

O **storefront-nuxt fica de fora** (superfície de cliente, branded, harness próprio).
O `kitchensink-nuxt` é o consumidor de referência e preview; não leva
implementação canônica para fora deste layer.

## UX transversal do WP-UX-13B

Layouts canônicos, matriz visual, scanner geométrico, Splitter, atalhos e catálogo vivo
estão documentados em
[`docs/reference/operator-ux-infrastructure.md`](../../docs/reference/operator-ux-infrastructure.md).

As peças estruturais novas são `<OperatorAppRoot>`, `<OperatorOfficeShell>`,
`<OperatorOperationalShell>`, `<OperatorPage>` e `<OperatorSplitter>`. Elas compõem as
famílias oficiais do Nuxt UI; não são uma anatomia paralela. O catálogo roda somente no
harness e na surface protegida `kitchensink-nuxt`:

```bash
npm run catalog:dev
npm run catalog:build
npm run test:visual
```

`<OperatorSideColumn>` é a coluna da direita de largura ajustável (a `DashboardSidebar`
oficial do lado direito, `resizable`, em rem, num `DashboardGroup` próprio, gravada em
cookie). Primeiro consumidor: a comanda do PDV. Fora da mesa (`docked = false`) o
conteúdo sai num `<aside>` no fluxo.

Nenhum app deve criar shell, Sidebar, NavigationMenu, Page ou Splitter local. Uma
necessidade operacional comprovada entra no ledger com responsável e teste.
O léxico, anatomias, matriz dos oito apps, exceções e guia de adoção ficam em
[`operator-kitchen-sink.md`](../../docs/reference/operator-kitchen-sink.md).

## Como um app consome

No `nuxt.config.ts` do app:

```ts
export default defineNuxtConfig({
  extends: ["../operator-kit"],
  // ... config do app (color-mode, css, app.head, etc.)
});
```

O layer contribui, via auto-import do Nuxt:

| Área | Símbolo | Papel |
|---|---|---|
| `app/utils/httpError.ts` | `httpError`, `isTransientError` | narrowing tipado de erro de rede |
| `app/utils/retryBackoff.ts` | `retryWithBackoff` | backoff exponencial + jitter + teto |
| `app/utils/clientErrorReport.ts` | `reportClientError`, `buildClientErrorReport` | telemetria → `backstage/client-error/` |
| `app/utils/tw-helper.ts` | `tw` | identidade para strings de classes Tailwind (DX/lint) |
| `app/utils/translucent.ts` | `getTranslucentFloatingPanelClasses`, … | classes canônicas de painel flutuante translúcido |
| `app/utils/api.ts` | `apiPath` | prefixa um caminho com o `baseURL` do app (no-op em `/`) |
| `app/composables/useApiPath.ts` | `useApiPath` | `apiPath` já amarrado ao `baseURL` do runtime config — a forma que o app consome |
| `app/utils/operatorSession.ts` | `operatorSessionOnError` | política comum de 401/403 no `useFetch`: reabre o gate com `refreshNuxtData("operator-session")`. O Marketing tem a própria (`marketingSessionOnError`), que distingue `station_locked` e guarda o intent de decisão pendente |
| `server/api/v1/[...path].ts` | — | o `/api/v1/**` do app: rota única do BFF para os oito, sobre `proxyDjangoApi` |
| `server/utils/djangoProxy.ts` | `proxyDjangoApi`, `proxyDjangoPath` | proxy BFF → Django (sessão de operador isolada, CSRF, redirects, X-API-Version) |
| `server/utils/operatorCookies.ts` | `operatorCookieHeaderForDjango`, `operatorSetCookieHeaderForBrowser` | fronteira de cookies entre browser e Django |
| `server/utils/djangoBaseUrl.ts` | `configuredDjangoBaseUrl`, `resolveDjangoBaseUrl` | fail-fast de upstream ausente/local/inseguro em produção |
| `server/plugins/upstream-guard.ts` | — | repete no boot o fail-fast dos apps opt-in, sem confiar no valor embutido no build |
| `server/middleware/operator-security.ts` | — | CSP/frame/nosniff/referrer/permissões, HSTS em HTTPS e cache privado |
| `server/utils/operatorSecurity.ts` | `operatorResponseHeaders`, `applyPrivateNoStore` | política testável de headers e preservação de `Vary` no BFF |
| `server/utils/eventStream.ts` | `proxyEventStream` | streaming SSE same-origin do eventstream do Django |
| `app/utils/resilientEventSource.ts` | `openResilientEventSource` | o lado do browser: EventSource que se recria com backoff (2 s → 60 s) depois de um não-200 na reconexão (502 de deploy) ou de um `stream-error` (canal recusado), e avisa a reabertura para o chamador refazer o fetch canônico |
| `server/routes/health/live.get.ts` | — | `/health/live`: processo/BFF vivo, sem chamar o Django — é o health check da plataforma |
| `server/routes/health/ready.get.ts` | — | `/health/ready`: BFF + `/health/ready/` do Django (smoke e diagnóstico, nunca health check da plataforma) |
| `server/utils/healthProbe.ts` | `ProbeRateLimiter`, `checkDjangoReadiness`, `respondHealthLive`, `respondHealthReady` | corpo pobre (`ok`/`fail`), `no-store` e limitador em memória dos probes |
| `server/utils/apiVersion.ts` | `warnOnApiVersionMismatch` | warning estruturado de major divergente do contrato |
| `app/composables/useConnectivity.ts` | `useConnectivity` | sinal offline + reconciliação no reconnect/foco |
| `app/components/OfflineBanner.vue` | `<OfflineBanner>` | faixa "Sem conexão" (colocar no layout raiz); não cobre nada: os shells do kit descem a altura dela (`--operator-offline-inset`) |
| `app/components/OperatorLoadingFeedback.vue` | `<OperatorLoadingFeedback>` | aviso de espera de navegação ("Carregando…"); montado UMA vez pelo `OperatorAppRoot`, nenhum app o monta |
| `app/plugins/errorReporter.client.ts` | — | captura erro não-tratado → telemetria (inerte em dev) |
| `app/utils/deviceActivity.ts` | `deviceActivityClock`, `createDeviceActivityClock` | relógio de atividade do DISPOSITIVO: cookie `shopman_operator_activity` (epoch ms), host-only com `Path=/` (os apps moram todos na mesma origem, ADR-052), throttle de 5 s no próprio cookie, valor no futuro ignorado; o BFF não o repassa ao Django |
| `app/plugins/deviceActivity.client.ts` | — | todo toque real (pointerdown/keydown/wheel/touchstart/pointermove, na captura) em qualquer app marca o relógio; rota com `definePageMeta({ operatorActivity: false })` fica fora (tela do cliente do PDV). É o que faz a trava do PDV contar a ociosidade do dispositivo, não só a dele |
| `app/utils/requestDeparture.ts` | `recordRequestDepartures`, `departureOf` | a geração do desbloqueio em que cada pedido saiu, presa às opções do pedido (as mesmas do `ctx.options` e do `FetchError.options`) |
| `app/plugins/requestDeparture.client.ts` | — | anota a geração em todo pedido que sai pelo `fetch` da janela; o `useStationLock` descarta sozinho o 403 `station_locked` de um pedido que o desbloqueio atravessou. Recusa montada à mão no `onResponseError` passa por `refusalOf(ctx)` (trava: `guardrails.stationLockDeparture.test.ts`) |
| `app/types/operator.ts` | `OperatorCard`, `OperatorSession`, … | espelho TS da API operator/session\|eligible\|unlock\|lock |
| `app/presentation/operatorLock.ts` | `isLocked`, `buildUnlockPayload`, … | transforms puros do lock (sem I/O) |
| `app/composables/useOperatorLock.ts` | `useOperatorLock` | read/write do lock de operador (PIN/crachá) via proxy |
| `app/components/OperatorLock.vue` | `<OperatorLock>` | overlay de lock (picker + PIN pad + crachá + troca forçada) |
| `app/components/OperatorPinChange.vue` | `<OperatorPinChange>` | numpad de troca de PIN (forçada e voluntária) |
| `app/components/OperatorPinPad.vue` | `<OperatorPinPad>` | o PIN da suíte: campo (4 casas, sempre; só mostra, bolinhas) + teclado de dedo no meio do cartão; usado pela identificação (trava, gerente) e pela troca de PIN |
| `app/components/OperatorNumpad.vue` | `<OperatorNumpad>` | numpad de quantidade (inteiro): POS e quiosque de QC |
| `app/components/OperatorDayPicker.vue` | `<OperatorDayPicker>` | Tipo 1 de data, "Escolha rápida de dia": Hoje, Amanhã, próxima data, Outra data (ver "Datas") |
| `app/components/OperatorPeriodPicker.vue` | `<OperatorPeriodPicker>` | Tipo 2 de data, "Período": botão que diz a janela, chips no popover, ‹ › (ver "Datas") |
| `app/components/OperatorMetric.vue` | `<OperatorMetric>` | métrica: `NuxtCard` com `title`/`description`, a figura e o delta pronto da presentation (`MetricDelta` em `presentation/metric.ts`) num `NuxtBadge`; `size="statement"` diz a resposta em uma frase (ver "Peças de leitura") |
| `app/components/ReadFreshness.vue` | `<ReadFreshness>` | frescor da leitura: "Última leitura útil: 15:36:22 · há 1 s", pelo relógio do servidor (`useNowTick`); `inline` para a linha de recortes (ver "Peças de leitura") |
| `app/composables/useNowTick.ts` | `useNowTick` | o relógio do servidor: um timer só para a tela, ancorado no `server_now_iso`/`generated_at` da projeção |
| `app/components/UiToolbar.vue` | `<UiToolbar>` | barra de trabalho sob o nav: slot padrão à esquerda, slot `end` à direita (com `flex-wrap`) |
| `app/components/UiSearchInput.vue` | `<UiSearchInput>` | busca da barra: ícone, limpar, expand-on-focus, `focus()` exposto para o atalho `/` |
| `app/components/UiFilterChip.vue` | `<UiFilterChip>` | pílula de filtro da barra, com contagem (o chip de contagem) e slot de ícone — alvo de toque de 32 px (`min-h-control`) |
| `app/components/OperatorCountChip.vue` | `<OperatorCountChip>` | o chip de contagem da suíte, no fluxo (ver "Chip de contagem") |
| `app/components/FilterBar.vue` | `<FilterBar>` | filtro universal: "+ Filtro" → campo → valores, chip removível que reabre a edição, painel de baixo no celular (ver "Filtro universal") |
| `app/composables/useRouteFilters.ts` | `useRouteFilters` | o recorte da `FilterBar` na URL (`filtersToQuery`/`filtersFromQuery` em `presentation/filterBar.ts`) |
| `app/components/UiIconButton.vue` | `<UiIconButton>` | ação quadrada de ícone da barra (32 px, `size-control`), com `active` e `spinning` |
| `app/presentation/windowTitle.ts` | `operatorAppName`, `windowTitle` | regra pura do nome e do título: `"<Casa> · <App> · <Página>"`, sempre com ponto médio — ver "Nome do app instalado" |
| `app/composables/useOperatorWindowTitle.ts` | `useOperatorWindowTitle`, `useOperatorAppName` | instala o `titleTemplate` no `app.vue` (e `error.vue`) e expõe o nome resolvido; as páginas passam só o próprio título |
| `app/presentation/nextFocus.ts` | `revealPlan`, `needsInitialReveal`, … | regra pura do próximo foco (alinhamento, movimento, quando rolar na montagem) |
| `app/composables/useNextFocus.ts` | `useNextFocus`, `measureBottomObstruction` | a página declara o foco (chave reativa); o bloco `data-focus-target` vai à linha de foco e recebe o foco de teclado — ver "Próximo foco" |
| `app/presentation/moreBelow.ts` | `hintOffset`, `hintMotionClass`, `shouldHint` | regra pura da dica "tem mais abaixo" |
| `app/composables/useMoreBelow.ts` | `useMoreBelow` | observa o fim do conteúdo (sentinela + IntersectionObserver) descontando o que flutua na base |
| `app/components/MoreBelow.vue` | `<MoreBelow>` | a dica em si: degradê + pílula com chevron, some ao chegar ao fim — ver "Tem mais abaixo" |
| `app/presentation/appLaunch.ts` | `crossAppLinkAttrs`, `sameOrigin`, `EXTERNAL_LINK_ATTRS` | regra pura de como um app manda o operador para OUTRO app — ver "Navegação entre apps instalados" |
| `app/composables/useOperatorAppLink.ts` | `useOperatorAppLink` | `attrsFor(href)` reativo ao modo de exibição (instalar com a tela aberta já muda o link) |
| `app/utils/displayMode.ts` | `isInstalledDisplay` | fonte única do "estou rodando como app instalado?" (standalone/fullscreen/minimal-ui + iOS) |
| `app/presentation/pwaRuntime.ts` | `idleReloadPathAllowed`, `shouldCheckForUpdate`, `idleUpdateBlocker`, `applyIdleUpdate` | regra pura da troca de versão: quando sondar, quando aplicar sozinho e QUAL razão impede |
| `app/composables/usePwaUpdate.ts` | `usePwaUpdate` | worker em espera + `update()` (skipWaiting + reload) + `checkForUpdate()` (sonda) |
| `app/composables/usePwaAutoUpdate.ts` | `usePwaAutoUpdate` | sonda periódica/no foco e aplicação automática em momento seguro — ver "Atualização do app instalado" |
| `app/composables/useOperatorReloadHold.ts` | `useOperatorReloadHold` | a TELA declara, pelo nome, o que impede recarregar agora (venda, comanda, pagamento) |
| `app/composables/useConfirm.ts` | `useConfirm` | a pergunta antes de descartar o que não foi salvo (ou de um ato normal, `tone: "primary"`), no diálogo da casa: devolve `Promise<boolean>` (ver "Pergunta antes de descartar") |
| `app/components/OperatorConfirmDialog.vue` | `<OperatorConfirmDialog>` | a caixa do `useConfirm`; montada UMA vez pelo `OperatorPwaRuntime`, nenhum app a monta |
| `app/components/OperatorFormShell.vue` | `<OperatorFormShell>` | o casco canônico de um cadastro: seções, aviso do que não foi salvo, ação na base (salvar/descartar) e a pergunta antes de descartar (ver "Casco de cadastro") |
| `app/components/OperatorFormSection.vue` | `<OperatorFormSection>` | a seção de um cadastro: título, descrição e a chave do próximo foco (`data-focus-target`) |
| `app/components/OperatorFieldRow.vue` | `<OperatorFieldRow>` | linha responsiva de dois campos relacionados; a prioridade semântica distribui o espaço e o detalhe condicional ocupa uma nova linha inteira |
| `app/composables/useDirtyForm.ts` | `useDirtyForm` | estado sujo de um cadastro: um retrato na abertura e as diferenças a partir dele |
| `app/utils/pwaUpdateReport.ts` | `markPwaUpdateApplied`, `reportPwaUpdateApplied` | marca a troca antes do reload e a relata no boot seguinte (→ `pwa.update_applied` no Django) |
| `app/presentation/orientationLock.ts` | `orientationFamily`, `orientationLockFailure`, `ORIENTATION_LOCK_COPY` | regra pura da trava de giro: família travada, motivo da recusa e cópia ao operador |
| `app/composables/useOrientationLock.ts` | `useOrientationLock` | trava de giro por dispositivo (Screen Orientation API): item "Travar giro" no `OperatorRail` só em dispositivo de toque; trava só com o navegador confirmando (Android/ChromeOS instalado), recusa vira aviso ("use o bloqueio de rotação do sistema") em iOS/Windows; preferência no `localStorage`, reaplicada pelo `OperatorPwaRuntime` no boot do app instalado |
| `app/composables/useCodeScanner.ts` | `useCodeScanner` | leitor de TECLADO (cunha HID): a rajada com o prefixo vira código e a digitação humana volta ao campo; a regra pura é `presentation/codeScan.ts` (ver "Leitor de código") |
| `app/composables/useBarcodeScanner.ts` | `useBarcodeScanner` | leitor de CÂMERA nativo (`BarcodeDetector`); onde o detector não existe, a tela segue no gesto manual (ver "Leitor de código") |

Os testes também têm harness compartilhado: `tests/support/composableEnv.ts`
(`installNuxtGlobals()`, env `node` com Vue real + fronteira de dados mockada) é importado
pelos testes de composables que o adotam — os projetos `unit` desses apps
declaram `resolve.dedupe: ["vue"]` para garantir instância única do Vue.

As jornadas pela tela (Playwright) também têm os gestos de operador num lugar só:
`tests/support/operatorGestures.ts` (#2580). São eles a Gerente que entra com senha
(`managerSignsIn`) e vincula o posto (`managerBindsStation`), alguém que trava
(`lockDevice`) e quem toca no nome e digita o PIN (`operatorUnlocksWithPin`). Entram também a espera de
hidratação (`settled`), a captura numerada (`capture`), um contexto por dispositivo
(`newDevice`, 375 px ou 1366 px) e o elenco do seed (`cast`). O PDV ao vivo
(`pos-nuxt/tests/e2e-live/support/operator.ts`) e as jornadas do Gestor
(`orders-nuxt/tests/operator/support/`) importam daqui e guardam só o que é de cada app.
⚠️ O módulo importa só **tipos** do `@playwright/test`: o kit tem a própria cópia, e
importar o `expect` dela em tempo de execução carregaria um segundo Playwright na suíte
do app. As esperas são de locator (`waitFor`, clique de ensaio).

As superfícies de operador compartilham SSO pelo domínio-pai usando
`shopman_operator_sessionid` e `shopman_operator_csrftoken`. O BFF traduz esses
nomes para `sessionid`/`csrftoken` somente na conexão interna com o Django e
descarta os cookies homônimos diretos do browser, que pertencem ao Admin. Assim,
unlock/lock troca ou encerra a sessão compartilhada dos apps de operador sem
invalidar uma sessão aberta no Admin; cookies de estação e demais cookies não
conflitantes continuam sendo repassados.

**Validade da sessão de operador (decisão de 17/09/2026): renova com o uso, expira
após 7 dias sem uso.** A sessão aberta pelas portas de operador (senha no app, PIN,
crachá) nasce marcada e com prazo de 7 dias; o uso empurra o prazo de volta para 7
dias, gravando no máximo uma vez por dia (quando restam menos de 6), e o Django
reemite o cookie com o novo `Max-Age`, que o BFF repassa como qualquer `Set-Cookie`.
O SSE não renova (o proxy de eventos não repassa cookies); a renovação vem das
requisições REST e dos polls. O Admin fica fora: segue os 14 dias fixos do Django,
com 2FA. Regra e motivo em `shopman/backstage/services/operator_session.py`;
constantes `SHOPMAN_OPERATOR_SESSION_IDLE_SECONDS` e
`SHOPMAN_OPERATOR_SESSION_RENEW_INTERVAL_SECONDS` em `config/settings.py`.

Apps que ativam `runtimeConfig.operatorSecurityHeaders` recebem documentos e APIs
privados (`private, no-store`, `Vary: Cookie`). Assets compilados mantêm o cache do
Nitro. HSTS só é emitido quando a requisição chega como HTTPS; o edge continua
responsável por preservar `X-Forwarded-Proto: https` e a verificação final deve ocorrer
no host publicado. Marketing usa ainda uma política CSP local mais estrita, com nonce e
branch de HMR limitado a desenvolvimento; essa necessidade não foi promovida ao kit
porque ainda não tem dois consumidores comprovados.

A CSP de base do kit só abre por app e por diretiva, em `runtimeConfig.operatorCspAllow`
(SEC-SURF-001, item 5). Aceitam exceção apenas `img-src`, `connect-src`, `font-src`,
`media-src` e `script-src`; `frame-ancestors`, `frame-src`, `default-src`, `style-src`,
`worker-src` e as demais nunca abrem. Nas quatro primeiras, a origem precisa ser `https:`,
um host `https://` explícito, um curinga de subdomínio sobre domínio fixo
(`https://*.googleapis.com`) ou a loopback do próprio dispositivo (`http://127.0.0.1:*`,
`http://localhost:*`). Em `script-src` o funil é mais estreito: só host `https://`
explícito com domínio (`https://maps.googleapis.com`) ou curinga de subdomínio sobre
domínio fixo; `https:`, loopback, `data:` e `blob:` são recusados ali. Em qualquer
diretiva, `*`, `https://*`, curinga sobre sufixo público (`https://*.com`,
`https://*.com.br`) e `'unsafe-*'` levantam erro. Sem a chave, a política é a de base.

A `Permissions-Policy` segue o mesmo desenho em `runtimeConfig.operatorPermissionsAllow`
(ex.: `{ camera: "self" }`): só recursos da lista de base (`browsing-topics`, `camera`,
`geolocation`, `microphone`, `payment`, `screen-wake-lock`, `usb`), e só com o valor
`"self"`; `*` ou outra origem levantam erro. Sem a chave, o header é byte a byte o de base.

Cada exceção leva no `nuxt.config` o comentário com a função que a exige, e a decisão do
dono que a autorizou. Hoje declaram exceções: Pedidos e Central (foto de produto e
ícone de app de host externo, agente de impressão do balcão), PDV (Google Maps do
autocompletar de endereço, ViaCEP, foto de produto, agente do balcão) e Compras (câmera
para ler a NF).

## Identidade do app (`app-identity.json`)

Rótulo, descrição, símbolo, cor e frase de instalação de cada app de operador vivem em
**`operator-kit/app-identity.json`**, e só ali. Um app declara em
`definePwaCapability({ app: "pos", ... })` apenas o que de facto varia: como a janela
abre, se a tela fica acesa, o que ele recebe por push e quais atalhos o SO oferece.

Estavam escritos em seis lugares (`nuxt.config`, `package.json`, `tools/pwa-gate`,
`app.vue` duas vezes, `PWA_ICONS.md`) e derivaram — a Central com ícone ardósia e barra
de título vinho, o Gestor com dois nomes, a Cozinha com três. Ver `PWA_ICONS.md` para a
tabela e para a regra "a barra de título é a cor do ícone".

O que a identidade passa a mandar, sem prop em nenhum call site: `theme_color` e
`background_color` do manifesto, `<title>` e `theme-color` do `<head>`, o rótulo e o
ícone do `<OperatorRail>` e do `<OperatorLogin>`, e o convite de instalação.

### Nome do app instalado (`"Nelson · PDV"`)

Todo app de operador instalado se chama `"<casa> · <App>"`: "Nelson · PDV", "Nelson ·
Cozinha", "Nelson · Gestor de pedidos". A loja do cliente fica fora (é "Nelson
Boulangerie").

- **A casa não mora no código.** A fonte única é `Shop.short_name` ("nome curto (PWA)",
  editável no Admin), servido por `GET /api/v1/backstage/operator/tenant/` (público,
  sem sessão: o navegador busca o manifesto sem cookie). O rótulo vem da identidade;
  nem ele nem a casa se escrevem num app.
- **Lido em runtime, não no build.** `server/utils/operatorTenant.ts` pergunta ao
  Django com cache de 5 min no processo Nitro; a mesma imagem serve todo deployment.
  Falha é macia: vale o último nome que o Django deu (nova tentativa em 30 s) e, sem
  nenhum desde o boot, o app mostra só o rótulo ("PDV"). Não há prefixo de reserva
  escrito no código ou no build — seria uma segunda fonte.
- **Manifesto e janela dizem o mesmo nome.** `/manifest.webmanifest` e
  `/_operator/app-name` usam o mesmo resolvedor. O plugin `runtime/plugins/operatorAppName.ts`
  resolve o nome no SSR (chamada local à rota Nitro), guarda no `useState` (viaja no
  payload) e instala o `titleTemplate` — também na página de erro padrão do Nuxt, que
  renderiza no lugar do `app.vue`.
- **O título começa com o `name` do manifesto.** Se não começar, o Chrome prefixa
  `"<name> - "` na barra da janela do PWA instalado. Por isso a home é `"Nelson · PDV"`,
  a página é `"Nelson · PDV · Filipetas"` e o título que pisca no Gestor também passa
  por `windowTitle`.
- **Nunca hífen na barra.** O separador é o ponto médio; `windowTitle` troca separador
  de hífen/barra que venha de título de página (a página 404 do Nuxt escreve
  "404 - Page not found | Nuxt"). `document.title` escrito à mão só passa montado por
  `windowTitle(...)` ou restaurando um valor guardado.
- **`short_name` é só o rótulo.** Ele aparece onde falta espaço (ícone no launcher
  Android), e lá a casa se repetiria em todo app e cortaria o que distingue um do outro
  ("Nelson · Pro…"). Desktop (macOS, Windows, ChromeOS) mostra o `name`. O
  `apple-mobile-web-app-title` leva o nome inteiro, que é o que o Safari propõe ao
  instalar.
- **Trocar o nome no Admin** chega ao BFF em até 5 min e ao app instalado quando o
  navegador rebusca o manifesto (`max-age=3600`, o contrato do gate estrutural de PWA); o Chrome atualiza o nome do app
  instalado na verificação periódica dele.

A trava é `tests/appName.guardrails.test.ts`: varre os oito apps (rótulo sem casa nem
separador, `nuxt.config` sem rótulo/cor/ícone reescritos, título começando pelo `name`,
nenhum título com hífen de separador, nenhum `document.title` cru, nenhum `app-label` nem
caminho de ícone escrito à mão, e a barra de título na cor do ícone). Do lado do Django,
`shopman/backstage/tests/test_hub_projection_identity.py` mantém os tiles da Central com
os mesmos nomes.

### Convite de instalação: o COMO é comum, o QUÊ é de cada app

`<OperatorPwaInstallInvite>` diz `"Instale {artigo} {rótulo}"` e, embaixo, a frase
`install` do próprio app ("Abra a fila de pedidos direto da tela inicial deste
dispositivo."). O caminho do iOS (Compartilhar → Adicionar à Tela de Início) é o mesmo em
todo app e fica no componente. Os oito diziam **"Instale Shopman"** — o componente lia
`manifest.name`, chave que o manifesto resolvido não tem, e caía no nome da marca — com
"Abra o caixa direto da tela inicial" embaixo, no B.I., na Cozinha e no Marketing.

## Navegação entre apps instalados

Com os oito apps instaláveis, sair de um para outro produzia dois sintomas ao mesmo
tempo (relatado em 17/09/2026): **uma tarja grande no topo**, como se o navegador
tivesse entrado em outro site, e **o título e a cor da barra da janela continuavam
sendo os do primeiro app aberto**, qualquer que fosse ele.

Não é estilo, é o contrato do PWA instalado. Cada app é um **host** próprio (`pdv.`,
`central.`, `cozinha.`…) e o `scope` do manifesto é por origem. Navegar no MESMO frame
para outra origem é sair do escopo: o Chrome preserva a janela — que pertence ao app
que a abriu, com o `name` e o `theme_color` DELE — e desenha por cima a barra de "você
saiu do app". Um sintoma só, visto de dois ângulos.

A saída não é esconder a barra; é **não fazer essa navegação**. O app de destino tem
janela própria, e é nela que ele deve abrir:

| contexto | como o link abre |
|---|---|
| aba de navegador | `_self` — mesma aba, como antes (`_blank` ali empilharia aba a cada troca) |
| app instalado, outra origem | `_blank` + `rel="noopener"` |
| mesma origem | `_self`, sempre |
| loja do cliente (`external`) | `_blank` + `rel="noopener"`, sempre |

⚠️ **O `noopener` aqui não é só higiene de segurança — é a condição de o link abrir no
app certo.** A captura de navegação do Chrome (ligada por padrão desde o Chrome 139) só
age sobre navegações "capturáveis": as que criam um frame novo e **não** abrem num
contexto auxiliar. Um `_blank` comum guarda `opener` e é auxiliar; com `noopener` o
contexto nasce sem opener, é capturável, e o Chrome o entrega à janela do app de
destino. Sem `noopener`, abriria uma janela solta do navegador.

E o manifesto de todo app de operador declara `launch_handler: { client_mode:
"focus-existing" }`: chegar num app que **já está aberto** traz a janela dele para a
frente e descarta o URL. `navigate-existing` recarregaria o PDV com venda na mão só
porque alguém tocou no atalho da Central — a mesma regra do `useOperatorReloadHold`.

Os dois lados do caminho usam a mesma peça: o ícone da Central no `OperatorRail` de
cada app, e os tiles da Central (`hub-nuxt`, `tileLinkAttrs`).

**O que foi recusado:** `scope_extensions` (declarar as origens irmãs como extensão do
escopo) tira a tarja, mas pelo motivo errado — passaria a rodar a Central *dentro* da
janela do PDV, e o título e a cor continuariam sendo os do PDV. É exatamente o sintoma
que se quer eliminar.

## Atualização do app instalado (`usePwaAutoUpdate`)

Medido em 17/09/2026: depois dos deploys das PRs #783 e #789 o contêiner do grupo
`operator-floor` reiniciou com a imagem nova, e o PDV instalado como PWA no desktop
seguiu rodando o bundle antigo — nenhuma chamada de capacidade veio dele depois do
restart, o cliente velho continuava ativo. A causa não foi o deploy: com
`registerType: "prompt"`, `skipWaiting: false` e `clientsClaim: false`, o worker novo
fica em **waiting** até TODAS as janelas do host fecharem, e o aviso só aparece se o
navegador chegar a buscar o `sw.js`. Kiosk e PDV instalado não fecham nunca.

O contrato tem três peças, e nenhuma delas interrompe operação:

**1. Sondar.** `usePwaAutoUpdate` chama `registration.update()` a cada 30 min e ao
voltar do segundo plano, ganhar foco ou reconectar (com piso de 60 s entre sondas,
porque esses gatilhos chegam em rajada ao acordar). Sem a sonda, o navegador só procura
`sw.js` novo em navegação de documento.

**2. Aplicar.** Havendo versão em espera, o aviso ao operador (`OperatorPwaUpdatePrompt`)
continua exatamente como antes. Em paralelo, a versão entra **sozinha** quando as três
condições valem juntas: a rota está em `idleReloadPaths`, a superfície está ociosa
(60 s sem toque) e **nenhuma razão de `useOperatorReloadHold` está de pé**. Faltando
qualquer uma, `blocker` diz qual.

```ts
// Na tela que tem rascunho na mão (PDV, pages/index.vue):
const { hold } = useOperatorReloadHold();
watchEffect(() => {
  hold("tab_open", Boolean(cart.tabRef));
  hold("payment_open", checkoutMode.value || pixStatus.value === "polling");
});
```

Quem declara a rota segura é o app, em `definePwaCapability({ idleReloadPaths })`:
`"*"` no KDS (nenhuma tela dele tem rascunho), `"/board"` na Produção (preserva os
editores de receita), `"/"` no PDV (**só a raiz** — `/session` tem contagem digitada e
`/display` nunca é tocada, então seria "ociosa" para sempre). Lista vazia (Central,
Gestor, Compras, B.I., Marketing) mantém só o aviso.

⚠️ **`skipWaiting` vale para a ORIGEM inteira.** Quem aplica não recarrega só a si: o
`vite-plugin-pwa` registra, em **toda** janela que viu o worker em espera, um listener de
`controlling` que chama `location.reload()`. Duas consequências: (a) janelas irmãs do
mesmo host entram na versão nova juntas, de graça; (b) uma janela que nunca é tocada —
a tela do cliente do PDV — não pode estar em `idleReloadPaths`, porque ela seria
considerada ociosa sempre e quem recarregaria no meio da venda seria a janela do
operador. Apps diferentes são hosts diferentes (`pdv.` × `cozinha.`), então nada disso
atravessa de um app para outro.

ℹ️ **Abrir uma janela nova já traz a versão nova**, mesmo com o worker velho ativo:
a navegação é `NetworkOnly`, o HTML fresco aponta para arquivos com hash novo, e o
precache do worker velho não tem esses nomes — deixa passar para a rede (conferido no
build do PDV: o manifesto de precache não tem nenhuma entrada de navegação, só
`offline.html`). Quem fica preso numa versão é a janela que **não recarrega**, não a que
abre. É por isso que abrir a tela do cliente no PDV leva junto um `checkForUpdate()`:
a janela nova não precisa de ajuda, a do operador precisa.

ℹ️ **Casco sem conexão (`offlineShellPaths`, opt-in; hoje só a venda do PDV, `["/"]`).**
Essas rotas trocam o `NetworkOnly` por `NetworkFirst`: com rede, a regra acima vale igual
(o HTML vem da rede); sem rede, abre o último HTML que a rede devolveu ao dispositivo, num
cache de runtime `<app>-shell`, nunca no precache. O `buildId` do Nuxt entra como literal
no `sw.js`: o HTML só é guardado e só é usado se for da build do próprio worker, então
uma versão nova (ou um rollback) não reabre HTML velho; sem casar, cai no `offline.html`.
O gate (`make pwa app=pos`) confere rota única, cache próprio e o `buildId` da build.

**3. Provar.** A troca termina em `location.reload()`, e nada que fique na memória
sobrevive para contar o que houve. Então a marca vai ao `localStorage` **antes** do
reload e é relatada no boot seguinte, quando as duas versões são conhecidas:
`POST /api/v1/backstage/client-pwa-update/` → `pwa.update_applied` nos logs do Django,
com `app`, `trigger` (`prompt` | `idle`), `from_version` e `to_version`.

**Cabeçalhos.** `/sw.js` e `/operator-push-sw.js` saem com
`cache-control: no-cache, no-store, must-revalidate` (route rule da capability e handler
do push); `/manifest.webmanifest` com `public, max-age=3600` — ele não decide versão de
código. O roteador por Host (`surfaces/operator-router`) repassa tudo intacto, e cada
host serve o SEU worker; a trava está em `operator-router/test/router.test.mjs`.

## Barra de seções (`<OperatorAppBar>`)

O cabeçalho que fica no topo do CONTEÚDO — não é o rail. Ele carrega o `RailToggle`, a
navegação de seções do app e um cluster de ações à direita.

```vue
<OperatorAppBar :sections="sections" label="Seções do Gestor">
  <template #end><UiIconButton icon="lucide:refresh-cw" label="Atualizar" /></template>
</OperatorAppBar>
```

`sections` é uma lista de `OperatorSection` (`app/presentation/appBar.ts`):

| campo | serve para |
|---|---|
| `key` | identidade da seção — é o que o app compara e o que o teste nomeia |
| `label` · `icon` | o que aparece na aba (ícone `lucide:*`) |
| `to` | rota da seção. **Sem `to`, a aba vira botão** e a barra emite `select` — é como o Compras funciona, porque a seção dele é estado (`useState`), não rota |
| `match` | outras rotas que PERTENCEM à seção (`/channels` dentro de Canais, `/templates` dentro de Campanhas) |
| `attention` | aviso curto ao lado do rótulo ("1 desligado"). Ausente = estado normal, sem ruído |
| `shortcut` | a tecla que leva à seção, ENSINADA na própria aba e anunciada em `aria-keyshortcuts` |

A seção ativa sai da rota por `activeSectionKey()`, que é pura e tem teste: vence o
prefixo mais longo, `/` não é prefixo de ninguém, barra final e query não mudam nada, e
rota desconhecida cai na seção raiz — a barra nunca fica sem nenhuma aba acesa, porque
"nenhuma acesa" é a tela dizendo que o operador está em lugar nenhum.

**Por que isto virou peça da layer.** Quatro apps desenhavam a mesma barra à mão e, na
medição de 22/09/2026, "a mesma" já não era a mesma: `min-h-control` (que então media
44px) no Gestor, `h-11` no Marketing e **`h-8`** no B.I. e no Compras, cada app com a
sua altura escrita à mão. Hoje a barra usa o token: `--spacing-control` mede 32 px, a
altura `md` de campos e botões em todos os apps (decisão do dono de 09/10/2026; trava em
`tests/catalog.guardrails.test.ts`). O
`chipClass(active)` do B.I. e o do Compras eram cópia byte a byte. E a aba ativa só era
trazida para dentro da área visível no Marketing — onde o defeito tinha aparecido de
verdade: a 390px cabem duas abas e meia, e em `/platforms` a seção ativa nascia fora da
tela, então o gestor lia a barra e concluía que estava no Painel. Agora isso vale para
todos, junto com o `aria-current="page"` e a remedida depois de `document.fonts.ready`.

**Cabeçalhos ainda não convertidos** — PDV, Cozinha, Produção e Hub — carregam estado
próprio (comanda editável, relógio e dia operacional, progresso do dia, saudação). Não
são deriva: são cabeçalhos ricos, e a conversão é WP próprio.
`tests/guardrails.appBar.test.ts` guarda a lista deles e impede que ela CRESÇA em
silêncio — arquivo novo com `<header>` + `<RailToggle>` reprova até alguém adicioná-lo
de propósito, escrevendo por quê.

## Camada visual da suíte (UX-KIT-V1: rail, cabeçalho, busca, tokens)

O rosto das prévias aprovadas (SUITE-UX-FUNCTION-PLAN §12: "a camada visual da v3,
tokens, rail, cabeçalho, busca, é o rosto das peças"). **É opt-in, por app**: quem não
migrou não muda um pixel. O Gestor é o piloto; os outros apps entram um a um, o PDV por
último.

Como um app migra:

1. Põe `data-suite="v3"` no elemento raiz do `app.vue`. Os primitivos do kit
   (`UiFilterChip`, `UiSearchInput`, `UiIconButton`) trazem o visual novo
   atrás da variante `suite:` e só a vestem dentro desse atributo.
2. Troca `OperatorRail` + `<OperatorAppBar>` por `<OperatorSuiteRail>` (as mesmas
   `OperatorSection`, agora dentro do rail, do tablet para cima) e monta
   `<OperatorSectionBar>` no fim da coluna de conteúdo (as mesmas seções embaixo, no
   celular e no tablet em pé, com o "Mais"; passe `operator-name` e `@lock`). O pé do
   rail é do kit (Avisos, Atalhos, Bloquear, iniciais); o slot `#foot` é só para o que
   é do app antes do traço (o Terminal do PDV). Alertas da operação entram na caixa de
   Avisos por `provideOperatorInboxAlerts`; teclas da tela, na ajuda de atalhos, por
   `provideOperatorShortcuts`.
3. Cada tela abre com `<OperatorPageHeader title="…">`: `#status` (o
   `<OperatorLiveStatus>` e pílulas), `#search` (a busca da suíte, uma vez só; ver abaixo),
   `#actions` (controles), `#filters` (recortes na segunda linha), `#lead` (o voltar),
   `#phone-actions` (ações de polegar da tela na barra de 56px; Avisos o kit já põe).

| peça | o que é | medida da prévia |
|---|---|---|
| `operator-suite.css` | papéis tipográficos `op-display/op-heading/op-figure/op-title/op-body/op-label/op-micro/op-eyebrow`, `tnum`, `live-dot`, `pill-*`, o selo âmbar (`suite-badge`) e a variante `suite:` | `_shared.css` |
| `OperatorSuiteRail` | rail de 76px no tablet deitado e no desktop (variante `rail:`): selo do app na cor dele (volta à Central), seções com ícone, nome, tecla Alt 1…9, selo e ponto; pé da v4 (seções do pé, traço, Avisos, Atalhos, Bloquear, iniciais; `foot-order="inbox-first"` para a Cozinha); "?" e Alt+N | `_rail3top.html`, `_rail3bottom.html` |
| `RailSection` | o item do rail (64px de largura, ≥ 44px de altura, inativo a 80%, ativo com fundo na cor do texto do rail; no toque, `shortLabel` ou só o ícone) | `.rail-item` |
| `OperatorSectionBar` | barra de baixo no celular e no tablet em pé: até 4 seções + "Mais" (o resto, o slot `#more` e o menu do operador) | `orders-phone3.html`, `cozinha-celular4.html` |
| `OperatorPageHeader` | cabeçalho de uma linha; sem rail, barra de 56px com selo, título, ponto ao vivo, lupa, ações de polegar e Avisos; o posto do dispositivo no eyebrow; controles e recortes descem para linhas que rolam | `orders-board3.html` |
| `OperatorToolbar` | a barra de trabalho que o app monta sem tocar a estrutura do Nuxt UI (o ledger proíbe `NuxtDashboardToolbar` direto nos apps): camada fina sobre o `NuxtDashboardToolbar`, slots `#left`, `#right` e o padrão (que ocupa a barra inteira, como no oficial), `as` = `div` (padrão), `header` ou `footer`; `class`, `data-*` e `aria-*` chegam ao elemento. Sem pele própria: o fundo vem do tema (`dashboardToolbar.slots.root` em `app.config.ts`) | DashboardToolbar do Nuxt UI |
| `OperatorLiveStatus` | o ponto ao vivo com a hora; fora do ao vivo o estado se escreve por extenso. Rótulo que cabe: completo → `shortLabel` escrito pelo app ("A cada 30 s") → só o ponto ou o ícone de atualizar, com o completo na dica e no nome acessível. Invólucro em volta do selo leva `min-w-0` | `.live-dot` |
| `OperatorInbox` | "Avisos": UM item no rail e UM sino na barra de 56px; um painel (portal) com duas abas, a operação (alertas do app, capacidade acima do limite) e a caixa pessoal (avisos, Meus acessos); um selo somado | `_rail3bottom.html` |
| `OperatorShortcutsHelp` | a ajuda de atalhos de todo app: "<App>: em qualquer tela" (Alt 1…9, "?") e os grupos da tela | "Atalhos (?)" de `_rail3bottom.html` |
| `OperatorPhoneMenu` | o menu do operador sem o rail: o "Mais" da barra de baixo (`variant="bar"`) ou as iniciais na barra de 56px (`variant="header"`, a Central) | menu de `_rail3bottom.html` |
| `OperatorMenuItems` | o conteúdo do menu do operador (posto, Bloquear no celular, tema, giro, capacidade do serviço escrita) | menu de `_rail3bottom.html` |
| `OperatorAppSeal` | o selo do app na barra de 56px dos cabeçalhos próprios (PDV, Central) | `_rail3top.html` |
| `OperatorSwipeRow` | deslizar uma linha no toque (F7, 09/10/2026): à esquerda revela `actions` (gaveta que fica aberta depois da metade); à direita faz `commit` depois do ponto de compromisso, com o verbo e o alvo atrás da linha. Mouse não desliza; o eixo se decide no começo (rolar nunca vira deslize); `motion-safe:` na volta. Nunca a única porta: o mesmo ato existe num botão visível, e a camada de trás é `aria-hidden` | `cozinha-celular` (a), v4 |
| `OperatorTimedButton` | a ação que só vale até um prazo, com o tempo dentro do botão: o fundo esvazia até a janela fechar; prazo absoluto (`until`), movimento reduzido só com os segundos, rótulo fixo e "Disponível até HH:MM:SS" na descrição; ao fim some ou desabilita. Ver "Ação com prazo" | proposta #1575, aprovada 09/10/2026 |

**O título da barra do topo não se corta** (PR-K5, achado do B.I. a 390 px: "Quem compra
no balc…"). O `NuxtDashboardNavbar` oficial leva `truncate` no título; o tema do kit
(`dashboardNavbar` em `app/app.config.ts`) o troca por quebra de linha (`text-clip
whitespace-normal`, sem `line-clamp`) e a barra passa de `h-(--ui-header-height)` a
`min-h-(--ui-header-height)`: com título de uma linha ela segue com 56 px; com título
longo, cresce e mostra o título inteiro. A coluna da direita é `shrink-0` no oficial: o
título quebra antes de empurrar a lupa, as ações e Avisos para fora. Vale para toda barra
do topo (o `OperatorPageHeader`, o `OperatorOfficeShell`, a do Kitchen Sink operacional,
em `?mode=operational`). Não há `short-title`: o título é o mesmo `h1` para quem enxerga
e para o leitor de tela, e uma tela que precise de título curto o escolhe curto.

Opções do rail e da barra (todas opcionais): `print-shortcuts` (padrão ligado) imprime
a tecla de cada seção sob o nome ("Alt1"), só com ponteiro fino; `dense-labels` usa
rótulos de 10px para nomes longos ("Planejamento"); `OperatorSection.shortLabel` encurta
o rótulo na barra e no rail de toque ("Plano"); `where: "rail" | "bar"` põe a seção num
lugar só; `divider` desenha um traço acima dela no rail.

Onde mora a navegação (V6-KIT, `depois-navegacao.jpg`): rail no tablet deitado e em
qualquer tela de 1024px para cima; no celular e no tablet em pé, barra de 56px em cima e
seções embaixo. A régua é uma só: a variante `rail:` no CSS e `useSuiteRailShown()` no
script. O item do rail, as iniciais do operador e os ícones da linha compacta têm 44px
ou mais (as prévias tinham chips de 40px); os itens da barra de seções e todo campo e
botão das telas ficam na altura `md` (`min-h-control`, 32 px, decisão do dono de
09/10/2026). `prefers-reduced-motion` desliga as transições dentro de
`data-suite`. Contrato em `tests/components/SuiteChrome.test.ts`;
`tests/guardrails.appBar.test.ts` lista quem migrou.

## Conjunto mínimo da suíte (dono, 08/10/2026)

Aprovado no PR #1539, sobre o laudo `docs/plans/WP-BI-CANON-LAUDO.md` (seção F). A
referência viva é a página `/proposal` do Kitchen Sink. O tema do kit (`app/app.config.ts`
e o módulo em `nuxt.config.ts`) fixa o default de cada peça, e a trava
`tests/guardrails.minimalSet.test.ts` conta o que ainda foge do conjunto: o número só
cai. Uso novo fora do conjunto reprova; migrar um uso antigo baixa o teto.

| peça | conjunto | como se escreve |
|---|---|---|
| Botão | tamanho `md` (todo lugar) e `xl` (toque crítico: PDV, Cozinha, quiosque, teclado numérico); variante `solid` (o gesto principal, um por região), `outline` (secundário) e `ghost` (terciário, ícone, menu); cor `primary`, `neutral` e `error` | estado ativo por `active` + `active-variant`/`active-color`, nunca `:variant="ativo ? … : …"`. Botão só de ícone é `square`. Aviso, informação e sucesso moram no selo ou no aviso, não na cor do botão; a exceção é a ação de aviso (abaixo). O default continua o do Nuxt UI (`primary` `solid` `md`): trocá-lo repintaria em silêncio todo botão sem cor escrita |
| Selo (Badge) | uma variante, `soft` (sem borda), nas 6 cores `neutral`, `primary`, `info`, `success`, `warning`, `error` | o tema dá `soft` (`badge.defaultVariants`); ninguém escreve `variant` num selo. O `primary` usa a tinta `--primary-ink` (AA). **Sentença: só a primeira letra maiúscula, na suíte inteira** (dono, 16/11/2026: "Procurando outro entregador", "Loja online"; reverte as iniciais maiúsculas de 03 e 04/11): o `NuxtBadge` do kit (`app/components/NuxtBadge.vue`) substitui o do Nuxt UI pelo mesmo nome e passa `label` e texto do slot por `presentation/badgeCase.ts`, que só garante a primeira maiúscula; o resto fica como foi escrito (nome próprio, marca, sigla, número e unidade). Nenhum app chama `badgeCase` |
| Cartão (Card) | `outline` no topo; `soft` para cartão dentro de outro cartão (só fundo, sem borda dupla) | `outline` é o default; o aninhado escreve `variant="soft"` na chamada. `subtle` e `solid` não entram. Destaque navegável é `NuxtPageCard` |
| Aviso (Alert) | `subtle` × `info`, `success`, `warning`, `error` | fundo opaco pré-composto no tema (compoundVariants). `primary` e `neutral` ainda têm uso e morrem com a migração deles; `secondary` saiu |
| Cores geradas | `primary`, `info`, `success`, `warning`, `error` (e o `neutral`, que o Nuxt UI sempre gera) | `theme.colors` no módulo: cor que não é gerada não existe no tipo do `color` |
| Escolha numa lista | `NuxtSelect` (lista curta e fixa) e `NuxtSelectMenu` (longa, buscável ou que cresce) | ver abaixo. O antigo adaptador nativo foi removido |
| Texto | 5 tamanhos: `text-xs` 12 (rótulo e meta), `text-sm` 14 (texto corrido e controles), `text-base` 16 (título de cartão), `text-xl` (título de tela), `text-2xl` (figura); 2 pesos: `font-medium` e `font-semibold` | nenhum tamanho arbitrário novo (`text-[13px]`, `text-[0.625rem]`); a trava conta os que existem. Os papéis `op-*` de `operator-suite.css` ainda não foram reduzidos a esses cinco |
| Chip | ponto (estado) e número (contagem) com anel de 2 px (`chip.slots.base: 'ring-2'`, o traço dos ícones Lucide), na cor do fundo onde o chip está (`ring-bg`) | exceção declarada: o tamanho `4xl` numerado (16 px, texto 12 px), porque o `3xl` oficial não lê dois dígitos. Número acima de 99 escreve "99+". Toda contagem é o **chip de contagem** (`OperatorCountChip`, ver abaixo); selo com número não existe |
| Rail | dourado pelo tema: `ui.dashboardSidebar.slots` (`root` e `content`) redefine os tokens do Nuxt UI só dentro do rail (`--ui-text*`, `--ui-primary`, `--primary-ink`, `--ui-bg` = `--rail`, `--ui-border`) | nenhuma tela passa `:ui` ao rail. Três estados e sinais no `OperatorSuiteShell` (PR-K4): ver "Barra lateral em três estados" abaixo |
| Raio | ainda o do kit (`--radius` e `--radius-sm/md/lg/xl` em `operator-base.css`) | `--ui-radius` não entrou: nenhum valor único reproduz os raios de hoje (ver o PR-K3) |

**Exceção declarada: a ação de aviso repete a cor do aviso** (dono, 08/10/2026, PR #1545).
O botão de ação dentro de um `NuxtAlert` (no slot `#actions`, no `#description`, ou
declarado em objeto no prop `actions`) usa a cor do próprio aviso: `warning`, `info`,
`success` ou `error`. É a saída daquele aviso; neutro, ele se descola do estado que o
chamou. Fora de um aviso, a cor do botão continua `primary`, `neutral` ou `error`. A
trava `guardrails.minimalSet` não conta em `buttonColor` o botão dentro de um aviso cuja
cor é a do aviso (com a cor do aviso ligada, qualquer cor de aviso passa). Desde 09/10
(dono) a principal é `solid` e a secundária `outline`, as duas na cor do aviso, por
`alertActions` (ver "Ação dentro de aviso", no "Aviso da tela").

### Chip de contagem (`OperatorCountChip`)

Decisão do dono, 09/10/2026, com a barra lateral aberta da Cozinha como referência
("Bancada" com o 7 num círculo âmbar). **Toda contagem da suíte é este chip**, e ele
substitui o contador de cantos arredondados (selo escuro ou contornado com número) que
os botões, abas e recortes usavam ("Todos 7", "Entrega 3", "Atrasados").

| Onde | Posição | Como |
| --- | --- | --- |
| item da barra lateral aberta, botão, aba, recorte (`UiFilterChip`), valor do `FilterBar`, "Filtros" da barra do topo, contagem ao lado de um título | no fluxo: ponta direita da linha, centro vertical | `<OperatorCountChip :count="n" />` (na aba: slot `#trailing` do `NuxtTabs`; no menu: `#item-trailing` do `NuxtNavigationMenu`) |
| barra lateral compactada, barra inferior do celular | canto superior direito do ícone (`inset: false`) | `chip: countChipProps(n)` no item do `NuxtNavigationMenu` (a barra lateral usa `railSignalChip`, que é o mesmo) |
| ícone de app (a grade da Central, 80 px) | canto superior direito do ícone (`inset: false`) | `<NuxtChip v-bind="appIconCountChipProps(n)" position="top-right">`: o `5xl` do kit, 24 px com número de 14 px (dono, 01/12/2026: o de 16 px ficava desproporcional no ícone grande) |

- **Desenho**: o `NuxtChip` canônico, círculo preenchido de 16 px (`4xl` do kit), número
  de 12 px. Vira pílula só quando o número não cabe ("99+"), com as pontas inteiramente
  redondas. Cor da referência: `warning` (o âmbar da casa); a barra lateral passa a cor
  da seção (`tone`). Número em `text-inverted`, AA nos dois temas: branco sobre o âmbar
  queimado no claro, marrom quase preto sobre o âmbar claro no escuro.
- **Anel de 2 px na cor do fundo do pai.** No canto do ícone é `ring-bg` (separa o chip
  do ícone; na barra lateral o `--ui-bg` do escopo é a cor dela). No fluxo o chip não
  cobre nada e o anel é `ring-transparent` (o `:ui` único do componente), que é exatamente o fundo do pai em qualquer
  pai: o dourado do botão ativo, o `soft` translúcido do recorte, a linha ativa da barra
  lateral, o hover.
- **Contraste com o pai** (coordenação, 09/10/2026): círculo × fundo do pai ≥ 3:1 e
  número × círculo AA, nos dois temas. Sobre pai PREENCHIDO de cor próxima o chip
  **inverte**: círculo na cor do texto do pai, número na cor do fundo do pai, mesmo
  tamanho e forma. Inverte na aba ativa preenchida (`NuxtTabs` `pill`, nos dois temas),
  no botão ligado (`aria-pressed="true"`, o `solid` primário do ativo da suíte)
  e na barra lateral clara (latão); nos demais pais fica o âmbar. A inversão sai do
  próprio pai pelo CSS (`COUNT_CHIP_INVERT_CLASSES`, aba ativa do Nuxt UI e escopo
  `.bg-rail`), sem prop nem `:ui` por tela; a tabela `COUNT_CHIP_INVERTED_ON` é medida
  por `tests/countChipContrast.test.ts` contra os tokens do tema.
- **Zero não aparece.** Um círculo âmbar com "0" aponta para o nada. Sem contagem maior
  que zero, o chip não é desenhado; `dot` desenha o ponto de estado (sem número) no
  tamanho padrão do ponto.
- **Descrição acessível**: o número é parte do nome do botão ("Todos 7"). Na barra
  lateral, na gaveta, no "Mais" e na barra inferior, o nome do item é
  `sectionDescription`: "Seção · N pendências" ("1 pendência").
- **Atributos** (`data-*`, `aria-*`) vão no número (o `NuxtChip` não repassa atributos
  sem filho no slot padrão); a classe vai na raiz (`class="ms-auto"`).

Trava: `tests/guardrails.countChip.test.ts` varre o kit e os apps de operador e reprova
`NuxtBadge` com rótulo só numérico, item de aba ou menu com `badge:` numérico e número
escrito à mão numa caixa de cantos não redondos. Contrato do componente em
`tests/components/OperatorCountChip.test.ts`; a parte pura em `presentation/countChip.ts`.

### Rail da suíte em três estados (`OperatorSuiteShell`)

### Barra lateral em três estados (`OperatorSuiteShell`)

Na tela, a peça se chama **barra lateral** (dono, 08/10/2026, PR #1544): nenhum texto
visível nem `aria-label` diz "rail". No código, `rail` continua sendo o nome
(`SUITE_RAIL_*`, `data-suite-rail`, `useSuiteRail`).

Aprovado pelo dono em 08/10/2026 (PR #1539; referência viva em
`kitchensink-nuxt/app/pages/proposal/rail.vue` do branch da proposta). Montado só com
peças oficiais: `NuxtDashboardGroup` (`unit="rem"`), `NuxtDashboardSidebar`
(`collapsible`, `resizable`, 12 a 20 rem aberto, `collapsed-size` 4) e
`NuxtNavigationMenu` vertical com `tooltip` e `popover`. Nenhum `:ui` por instância; o
dourado mora no `ui.dashboardSidebar` deste `app.config`.

| Estado | O que é | Onde mora |
| --- | --- | --- |
| aberto | ícone e nome; a borda redimensiona de 12 a 20 rem | cookie do DashboardGroup (`<storage-key>-sidebar-suite`: `{ size, collapsed }`) |
| compacto | só ícone; o nome (com o sinal) vira tooltip | o mesmo cookie |
| oculto | o sidebar não é montado (só desktop) | cookie do kit `<storage-key>-rail-hidden` |

- **Um botão só** na barra do topo (`OperatorPageHeader`, `data-rail-cycle`, a partir de
  `lg`) percorre aberto → compacto → oculto → aberto; o ícone e o `aria-label` dizem o
  PRÓXIMO estado ("Compactar a barra lateral", "Ocultar a barra lateral", "Mostrar a
  barra lateral"). A tecla
  **C** faz o mesmo (`SUITE_RAIL_SHORTCUT`, listada na ajuda de atalhos). O shell
  entrega o controle à barra por `provideSuiteRail`/`useSuiteRail`; fora do shell a
  barra segue como era.
- Ao voltar do oculto, o sidebar remonta e relê o cookie (compacto): o shell reafirma
  o aberto depois da montagem.
- Arrastar alterna aberto e compacto (canônico); ocultar não é por arrasto. Abaixo de
  `lg`, o comportamento oficial: a barra lateral abre como slideover (a gaveta) pelo ☰
  da barra do topo, e a barra inferior fica embaixo (ver "Barra lateral e barra
  inferior").
- Sem o rail na tela (oculto ou abaixo de `lg`), Avisos sobe para a barra do topo.
- **Sinais** (`sectionRailSignal`, `railSignalChip`, `railSignalLabel` em
  `presentation/suiteChrome.ts`): `badge` numérico maior que zero vira o chip de
  contagem (`4xl` do kit, "99+" acima de 99); `badge: UNKNOWN_COUNT` ("?") é a contagem
  que o servidor não conseguiu fazer, o mesmo chip com "?" e "contagem indisponível" no
  nome acessível (zero diria "nada a fazer"); `attention` vira ponto (tamanho padrão do
  NavigationMenu). A cor é `tone` da seção (`success`, `warning` padrão, `error`).
  Compacto: chip no canto do ícone (`chip` do item, `inset: false`). Aberto: o MESMO
  chip na ponta direita da linha, no centro vertical (`OperatorCountChip` no slot
  `item-trailing`). Tooltip e `aria-label`:
  `sectionDescription(section)`, "Seção · estado" ou "Seção · N pendências"
  ("1 pendência").
- O pé: seções do pé do app, Atalhos (só ponteiro fino), Bloquear, Avisos e o menu do
  operador (o "Ocultar a barra lateral" do menu leva ao estado oculto).
- **Variante "início"** (`home`, só a Central): o selo do topo da barra lateral e da
  gaveta é identidade, sem "voltar à Central" e sem link para a própria tela. Nos outros
  apps o selo leva à Central (`operatorHubUrl`).

Contrato em `tests/components/OperatorSuiteShell.test.ts` e `tests/suiteChrome.test.ts`.

### Barra lateral e barra inferior

Regra única para todo app do shell, inclusive app novo (dono, 08/10/2026, PR #1544):

- **Gaveta** (a barra lateral pelo ☰, abaixo de `lg`) = o menu **completo** do app.
  Sempre disponível.
- **Barra inferior** (`OperatorQuickBar`, só abaixo de `lg`) = o menu **rápido**, de
  **3 a 5 vagas**, escolhidas por importância de uso.

O contrato (`quickBarLayout` e `quickBarProblems` em `presentation/suiteChrome.ts`):

| O app declara | A barra mostra |
| --- | --- |
| nada | as primeiras seções, até 4, e "Mais" quando sobra seção |
| `quick: true` em 1 a 4 seções | essas, na ordem da lista, e "Mais" se alguma ficou de fora |
| `quick: true` em 5 seções | as cinco, **sem** "Mais" (o ☰ já leva ao completo) |
| `quick: true` em mais de 5 | o kit corta em 5, e `quickBarProblems` acusa |

- "Mais" abre a gaveta; só existe quando sobra seção.
- **Quantas vagas aparecem**: de 3 a 5 é a regra; com 2, mostra as 2; com **1, a barra
  some** (`shown: false` no `quickBarLayout`, e o `OperatorQuickBar` não monta). O ☰ já
  dá o menu completo, e um item sozinho embaixo é ruído. É o caso da Central, que tem
  só "Início".
- Menos de 3 vagas (seções + "Mais") é erro de configuração, que o teste das seções do
  app acusa com `expect(quickBarProblems(sections)).toEqual([])`. App com menos de 3
  seções ao todo mostra todas, sem erro.
- **Exceção** só declarada com motivo: `quickBarProblems(sections, "motivo")` dispensa o
  mínimo (nunca o máximo). Hoje não há nenhuma.
- Seção com `where: "rail"` não entra na barra inferior.
- **Desenho**: o exemplo oficial "With bottom tab bar" do `NavigationMenu`
  (<https://ui.nuxt.com/docs/components/navigation-menu#with-bottom-tab-bar>):
  horizontal, `class="w-full"`, ícone em cima e rótulo embaixo, ativo pelo `active` do
  item. O `:ui` do exemplo mora UMA vez no `OperatorQuickBar`, nunca nas telas; o
  `text-[10px]/3` do rótulo é o valor da documentação, exceção declarada no teto da
  trava do conjunto mínimo. O kit soma a fixação embaixo, a área segura
  (`pb-[env(safe-area-inset-bottom)]`) e o alvo de toque (`min-h-control` no link).
- **Sinal**: o mesmo chip da barra lateral (`chip` do item: ponto, ou número `4xl` com
  `inset: false`), e a mesma descrição.

**Descrição de contagem única.** Barra lateral, gaveta e barra inferior dizem a mesma
coisa da mesma seção, por `sectionDescription`: "Seção · N pendências" ("1 pendência")
ou "Seção · estado". A seção não traz contagem por extenso própria (o antigo
`badgeLabel` saiu: a Saída era "2 pedidos na Saída" embaixo e "2 pendências" ao lado).
A barra lateral e a barra do polegar dos apps ainda fora do shell
(`OperatorSuiteRail`, `OperatorSectionBar`) usam a mesma descrição.

Os apps ainda fora do shell seguem com a barra do polegar antiga (`OperatorSectionBar`:
até 4 + "Mais", com o "Mais" guardando também o menu do operador, porque lá não há
gaveta) até a onda de cada um.

Contrato em `tests/suiteChrome.test.ts` (máximo 5, mínimo 3, "Mais" só quando sobra) e
`tests/components/OperatorSuiteShell.test.ts`.

**Com o trocador** (`switcher-sections`, modelo de navegação de 31/10/2026), a forma da
tela decide a barra de baixo, e cada desvio é opt-in do app:

| O shell recebe | Tela do chão | Tela do escritório |
| --- | --- | --- |
| só `switcher-sections` | nenhuma barra (o selo troca) | as seções do escritório; "Mais" abre o trocador |
| `floor-bar` | as seções do chão | as seções do escritório |
| `floor-bar` + `office-uses-floor-bar` | as seções do chão | **as mesmas do chão, nenhuma acesa** |

`office-uses-floor-bar` é para o app cujo escritório é um canto só e cujo celular vive
no chão: o Compras, em que a Base é a única seção do escritório (dono, 04/11/2026). Sem
ela, a vaga única do escritório some (`shown: false`) e o caminho de volta fica só no
selo. Não é regra implícita para todo escritório de uma seção: o app decide.

**A leitura no selo** (`seal-tone` e `seal-time` do `OperatorPageHeader`). Com o
trocador, abaixo de `lg` o cabeçalho mostra o `OperatorCompactSeal`; a tela que passa
`seal-tone` põe nele o ponto da leitura, como a linha do chão (`OperatorCompactBar`), e
declara que o `#status` É a leitura: abaixo de `lg` ele sai, em vez de descer sozinho
para uma segunda linha (era o "● 12:05" solto da Base do Compras). Na mesa o `#status`
segue. Com `#lead`, `#subtitle` ou `eyebrow`, o `#status` fica, porque a linha tem mais
que a leitura.

**O desenho das duas barras de baixo é um só** (`TAB_BAR_UI` em
`presentation/tabBar.ts`): a barra inferior do shell (`OperatorQuickBar`) e a barra do
polegar dos apps ainda fora do shell (`OperatorSectionBar`, com o "Mais" como item da
mesma barra). Ícone em cima, nome **inteiro** embaixo: o rótulo quebra em vez de cortar
(o oficial leva `truncate`, e a 320 px o Marketing dizia "De…", "Age…", "En…").

### Régua de tela (`useScreen`)

Uma régua só, a do CSS: `useScreen()` devolve `belowSm`, `belowMd`, `belowLg` e
`belowXl`, as mesmas bordas do `max-sm:`/`max-md:`/`max-lg:`/`max-xl:` do Tailwind
(`presentation/screen.ts`). O servidor não sabe a largura, então **até a hidratação
terminar toda leitura responde "mesa"** (falso), no servidor e no cliente; depois, a
largura real entra como reatividade comum. Tela montada depois da hidratação (navegação
interna) já nasce com a largura real.

- O que é **só apresentação** decide no CSS (`max-sm:hidden`, `hidden md:inline-flex`):
  o servidor já desenha certo e nada troca.
- O que **muda a árvore** (slot, `v-if`, prop de componente) lê `useScreen()`. Nunca
  `useMediaQuery` de largura na tela, nunca `ssrWidth`: a árvore hidratada tem de ser a
  que o servidor mandou.
- **O primeiro desenho no celular é do celular.** Como a régua responde "mesa" até
  montar, tudo que ela decide aparece primeiro no layout da mesa (em rede lenta,
  segundos). Por isso a barra do topo, a toolbar e as barras de base NÃO decidem por
  ela: declare as duas variantes e deixe o CSS escolher. O `OperatorPageHeader` desenha,
  antes de hidratar, a linha do celular e a toolbar da mesa (`sm:hidden` /
  `max-sm:hidden`) e os dois ⋯, e tira da árvore a que não serve depois de montar. A
  tela passa `phone-actions` sempre (não `isNarrow ? [...] : undefined`), `actions-from`
  para dizer de que largura o `#actions` aparece, `desk-only-filters` quando o
  `#filters` só existe na mesa e `phone-title` para o título curto. `useScreen()` fica
  para o que a árvore precisa mesmo mudar depois de montar (as colunas da fila que
  viram abas, a Fila "Precisa de você" só do `lg`, a direção da gaveta, o puxar para
  atualizar), sempre com um comentário dizendo por quê. Prova:
  `orders-nuxt/tests/ssr/directLoadPhone.spec.ts` abre cada rota a 390 px **sem
  JavaScript** (o HTML do servidor) e exige a barra inteira: título sem nada por cima,
  nenhum controle da mesa visível, nenhum corte na largura.
- Dado lido só no cliente (`useFetch` com `server: false`) segue a mesma regra: o
  esqueleto aparece também antes de hidratar (`pending || !screen.ready`), senão o
  cliente hidrata um nó que o servidor não mandou.

Por quê (alpha, 09/10/2026): o Gestor tinha a régua redeclarada em dez telas (`isNarrow`
valia 639 px em nove e 1279 px na fila) e decidia `v-if` com ela. Na carga direta no
celular (recarregar, PWA, link) a Fila ficava no esqueleto para sempre (`Cannot read
properties of null (reading 'emitsOptions')`) e a toolbar do Histórico, dos Clientes e do
Catálogo sumia. Travas: `tests/guardrails.screen.test.ts` (só a régua e o rail usam
`useMediaQuery` no kit; Gestor e Cozinha são zero; os apps não migrados têm teto que só cai) e
`orders-nuxt/tests/ssr/directLoadPhone.spec.ts` (build de produção, 390 e 1440 px, toda
rota aberta direto: nenhum mismatch, nenhum erro de página).

### Barra do topo no celular

Regra única para todo app (dono, 08/10/2026: "no mobile tem muitas opções na navbar
superior que estão se sobrepondo"). Abaixo de `sm`, a barra do topo
(`OperatorPageHeader`) mostra no máximo:

- **☰** (a gaveta, no shell);
- **o título**, que quebra em até 2 linhas e nunca se corta (a coluna da esquerda ocupa
  a sobra: `dashboardNavbar.slots.left`/`title` em `app.config.ts`);
- **até 2 ícones fixos**: Avisos (onde a barra lateral não está) e a Busca, ou a ação da
  tela de `priority` menor que a da Busca (`SEARCH_PRIORITY`);
- **um ⋯ "Mais ações"** (o `OperatorMoreMenu`, ver "Peças de tela") com todo o resto,
  na ordem declarada. A
  Busca que perde a vaga vira "Buscar" no ⋯.

O que **não** fica na barra: o estado (`#status`, o selo ao vivo) e o posto do
dispositivo descem para uma segunda linha da barra (`data-page-header-status`), em vez de
se espremer por cima do título. O selo do app sai da barra no shell (a gaveta o mostra no
topo). Controles de leitura (período, frescor, recortes) moram na toolbar, nunca na barra.

A tela declara as ações como **dados**, e o kit decide o que transborda
(`phoneHeaderLayout` em `presentation/pageHeader.ts`):

```vue
<OperatorPageHeader
  title="Pedidos"
  :actions="[
    { label: 'Visto', icon: 'i-lucide-check', priority: 1, onSelect: ack },
    { label: 'Atualizar', icon: 'i-lucide-refresh-cw', onSelect: refresh },
    { label: 'Exportar CSV', icon: 'i-lucide-download', onSelect: exportCsv },
  ]"
  actions-label="Mais ações da fila"
/>
```

- Com `actions`, o `#actions` some abaixo de `sm` (o que importa ao polegar está nos
  dados); do `sm` para cima, nada muda: o `#actions` segue como está e as ações
  declaradas aparecem num ⋯ ao lado dele. Quem tem as mesmas ações no `#actions` (ou na
  toolbar) passa `phone-actions`: o mesmo papel no celular, sem ⋯ delas na mesa. Sempre
  declaradas, nunca `isNarrow ? [...] : undefined`: o servidor não sabe a largura e o
  celular nasceria com a barra da mesa (o flash do Gestor, 09/10/2026).
- `actions-from="md"`: o `#actions` só do `md` para cima (pelo CSS), para a tela cujo
  celular vai até o `md` (a fila e o pedido do Gestor).
- `phone-title`: o título curto do celular ("W01" para "Pedido W01"), escolhido pelo CSS.
- Página de leitura: `useReadingPageActions(items)` dá "Copiar link desta leitura" mais
  as da página, e o nome do ⋯ (`actions-label`).
- `#phone-actions` é para o ⋯ PRÓPRIO da tela, quando o menu é um painel e não uma lista
  (o pedido do Gestor): conta como o ⋯.

Trava: `tests/pageHeader.test.ts` (quem ganha a vaga, nada se perde) e
`tests/catalog/phone-header.spec.ts` (no navegador, a 320 e a 390 px, na bancada
`/__operator_kit_catalog/phone-header`: nenhuma caixa se cruza ou sai da largura, título
inteiro em até 2 linhas, no máximo 3 controles à direita, todas as ações no ⋯).

### Linha do chão: o selo (`OperatorCompactBar` + `OperatorCompactSeal`)

No celular (abaixo de `md`), a página que se declara `data-compact-page` troca a barra do
topo pela linha do chão: selo, Busca, Avisos e o ⋮ no canto. O selo diz o app (pequeno) e
o lugar (grande, o `title`), e o `title` também vira o `<h1>` escondido da linha.

- **Dois alvos, com o ▾ dizendo qual é qual.** O ícone com o chip da conexão é um botão de
  44 px: um toque abre o estado da conexão em português, sem jargão, e diz o que ele muda
  para quem opera. Quando está ruim, diz o que fazer (O2): em "Sem conexão", "Confira a
  rede do dispositivo"; em "Leitura atrasada", o mesmo se não voltar sozinha. O texto com o
  ▾ abre o trocador (ou a gaveta, na Central). Sem texto no selo, o painel do estado traz o
  caminho do trocador, para o ícone não virar botão sem saída.
- **O calmo não inventa cadência.** O app escreve a dele (`conn-label` no
  `OperatorCompactBar`, `seal-conn-label` no `OperatorPageHeader`): o Compras diz "Lê ao
  abrir e em Atualizar", o Catálogo do Gestor "Atualiza sozinho a cada 30 s". Sem o rótulo,
  o kit diz "Atualiza de tempos em tempos". A hora da última leitura continua no painel e
  no nome acessível.
- **`seal-app-as-title`** (no `OperatorCompactBar`, repassado ao selo como `app-as-title`):
  para a tela de um lugar só, cujo nome no selo seria repetição. O selo mostra o ícone e o
  nome do app grande, numa linha, com o ▾; a página diz o lugar no próprio `<h1>` visível
  (só no celular, `md:hidden`, porque na mesa o título é o do cabeçalho), e a linha deixa
  de ter o `<h1>` escondido: um `<h1>` só por tela. Uso: a Central (dono, 04/11/2026), que
  mostra "Central" no selo e "Olá, Ana" como título da página, acima de "Apps".
- Sem a prop, nada muda.

Trava: `tests/components/OperatorCompactSeal.test.ts`,
`tests/components/OperatorCompactSealConn.test.ts` e `OperatorCompactBar.test.ts`.

### Toolbar no celular

Abaixo de `sm`, no shell (`phone-filters="drawer"`, o padrão com `OperatorSuiteShell`),
a toolbar do cabeçalho é **uma linha só, de altura fixa**:

| slot | do `sm` para cima | abaixo do `sm` |
| --- | --- | --- |
| `#filters-primary` | começo da linha | na linha (até 2 controles; o período em `compact`) |
| `#filters` | a linha de sempre | no painel "Filtros" (`NuxtDrawer` de baixo), inteiros e rotulados, com "Limpar" e "Ver resultados" |
| `#filters-end` | fim da linha (o frescor, a contagem) | faixa de texto logo abaixo da linha (ou na linha, se não há primário) |
| `active-filters` | (a própria barra mostra) | número no "Filtros" e chips removíveis numa faixa que rola, só quando há algum |

- O botão "Filtros" só existe se há `#filters`; abaixo de 360 px ele fica só com o
  ícone (o nome segue no `aria-label` e no `title`).
- `clear-filters` faz o "Limpar"; sem ele, o kit remove cada recorte ativo.
  `filterBarActiveFilters(dimensions, filtros, atualizar)` converte os campos da
  `FilterBar` em recortes ativos.
- Aba ou segmentado com mais de 3 opções vira `NuxtSelect` no celular (a Coleção do
  Catálogo); com até 3, rola na horizontal, sem cortar rótulo.
- Ação não é filtro: "Atualizar", "Exportar", "Admin" vão para as `actions` da barra,
  nunca para o painel "Filtros".
- Os apps ainda fora do shell seguem com a linha de sempre (`row`) até a onda de cada um;
  `phone-filters="drawer"` os traz antes.
- `desk-only-filters`: o `#filters` só existe na mesa (ali moram ações, que no celular
  já estão nas `phone-actions`); no celular não há "Filtros" nem painel. Melhor que
  `v-if="!isNarrow"` no slot, que só vale depois de montar.
- A linha do celular e a toolbar da mesa vão as duas no HTML do servidor, cada uma
  escondida pelo CSS na largura da outra; depois de montar, a que não serve sai.

Trava: `tests/catalog/phone-header.spec.ts` (linha de no máximo 64 px, primário sem
rolagem escondida, o painel abre, o recorte vira chip e sai pelo ×).

### Escolha numa lista: `NuxtSelect` e `NuxtSelectMenu`

O adaptador nativo foi removido em 23/10/2026, depois de chegar a zero usos de
produção. Escolha nova nasce em Nuxt UI:

- **Lista curta e fixa:** `NuxtSelect`.
- **Lista longa ou que cresce:** `NuxtSelectMenu` com busca. A busca recebe o foco ao
  abrir só onde há teclado físico; no toque, o teclado virtual sobe quando a pessoa toca
  na busca:

```vue
<script setup lang="ts">
import { useMediaQuery } from "@vueuse/core";
const touch = useMediaQuery("(pointer: coarse)");
</script>

<template>
  <NuxtSelectMenu v-model="product" :items="products" :search-input="{ autofocus: !touch }" />
</template>
```

O `UiSelect` também fica fora do conjunto: escolha nova não nasce nele.

### Cartão dentro de cartão

O cartão de topo é `outline` (borda e fundo do cartão). Um cartão dentro dele (o lote
dentro do plano, o item dentro do pedido) é `variant="soft"`: só o fundo, sem a segunda
borda. A regra mora na chamada, não no CSS: um seletor que adivinhasse o aninhamento
pintaria errado o cartão que só está dentro de uma coluna. No diálogo, a superfície dele faz
o papel do cartão de fora: o bloco que agrupa campos de escrever ou escolher lá dentro também
é `soft`, sem borda (o diálogo Cliente do PDV, a taxa do Recebimento, o Suporte).

O campo de formulário dentro do `soft` é branco no claro (dono, 19/12/2026): no tom da página
quase sumia no soft (1,02:1; branco dá 1,10:1). O `soft` declara `--field: var(--field-on-soft)`
e todo campo do kit (os do Nuxt UI e o `UiInput`) pinta `bg-field`. No escuro o cartão fica rente
ao soft (1,04:1), e `--field-on-soft` é o tom da página (1,13:1). Fora do soft, nada muda; nenhuma
tela escreve cor de campo. Trava: `tests/components/fieldOnSoftCard.test.ts`.

### Conteúdo do botão no meio

O `NuxtButton` oficial só centra o conteúdo com `block`. Sem ele, o botão que a grade ou um
`w-full`/`flex-1` esticou (tecla de teclado, ação que divide a linha, opção de um grupo)
deixava rótulo e ícone encostados à esquerda (dono, 10/10/2026). O tema do kit põe
`justify-center` na base do botão, uma vez, para os nove apps. Botão que é LINHA de lista
(rótulo à esquerda de propósito: item de paleta, sugestão de endereço, método de
pagamento) escreve `justify-start` na chamada; o `class` de quem chama vence o tema.

### PIN

O PIN da casa tem exatamente 4 dígitos (`PIN_DIGITS`; no servidor,
`validate_operator_pin`, e o temporário do reset do gerente também nasce com 4). O
`OperatorPinPad` desenha sempre 4 casas; o quinto dígito não entra por porta nenhuma
(pad, teclado físico, leitor: `appendPinDigit` e `captureKey`), e o PIN completo se envia
sozinho (dono, 21/12/2026: "só quatro quadradinhos e ponto final"). O campo só mostra
(bolinhas, nunca o dígito; sem foco, para não abrir o teclado do sistema por cima do pad
nem tirar o Enter e o crachá da captura).

### Idioma das peças do Nuxt UI

O `OperatorAppRoot` passa o `pt_br` oficial do Nuxt UI ao `UApp` (`:locale`): o texto
que as peças escrevem sozinhas (lista vazia, "Selecionar", incrementar e decrementar,
fechar) já sai em português. ⚠️ Duas frases ficam em inglês porque o `reka-ui` as
escreve sem passar pelo locale e sem prop para trocar: o `aria-label` de cada casa do
`NuxtPinInput` ("pin input 1 of 4") e o do grupo do `NuxtStepper` ("progress"). Não se
remenda pelo DOM: o PIN do kit já dá o nome do campo inteiro (o `aria-label` do grupo
no `OperatorPinPad`). Quando o `reka-ui` aceitar o rótulo, ele entra
aqui, uma vez.

### Rótulo que cabe (`OperatorButton`, `OperatorFitGroup`, `op-fixed-lines`)

Pedido do dono (10/10/2026): copy de botão estourando em vários apps. Um tratamento
só na suíte, sem exceção por tela.

**Ação (botão).** O rótulo se adapta ao espaço nesta ordem:

1. o rótulo completo ("Enviar à cozinha");
2. o rótulo curto **declarado pela própria ação** (`short-label`, "Cozinha"). Quem
   conhece a ação escreve o curto: o código nunca abrevia sozinho, e o curto segue a copy
   da casa (inequívoco, vocabulário de `docs/reference/suite-vocabulary.md`, sem travessão);
3. só o ícone, com o rótulo completo no nome acessível (`aria-label`) e na dica (`title`).

Nunca cortar no meio sem reticências, nunca vazar do botão, nunca empurrar a barra para
fora. Ação sem ícone não tem o degrau 3: o último texto fica e quebra linha. Por isso toda
ação que pode ficar apertada declara um ícone.

```vue
<!-- Sozinho: o contêiner mais próximo é quem decide (aqui, a coluna). -->
<div class="op-fit-scope">
  <OperatorButton label="Enviar à cozinha" short-label="Cozinha" icon="i-lucide-chef-hat" />
</div>

<!-- Várias ações na mesma barra: trocam de degrau juntas. -->
<OperatorFitGroup :actions="acoes" class="flex items-center gap-2">
  <OperatorButton v-for="acao in acoes" :key="acao.label" v-bind="acao" />
</OperatorFitGroup>
```

- **A troca é pelo espaço do CONTÊINER, não da tela, e é CSS.** O contêiner declara
  `container-type: inline-size` (`op-fit-scope`, ou o `@container` do Tailwind) e o CSS
  (`assets/css/operator-fit.css`) compara `100cqi` com a largura que a ação precisa
  (`--op-fit-full`, `--op-fit-short`). Essa largura sai de `presentation/actionLabel.ts`,
  calculada do texto com as larguras de glifo da Instrument Sans, igual no servidor e no
  cliente: nada de `window.innerWidth`, nada de medir depois de montar, nenhum flash.
- **O contêiner precisa ter largura dada pelo layout** (`w-full`, `flex-1`, coluna de
  grade): a contenção de tamanho zera a largura que viria do conteúdo. Sem contêiner
  declarado, o navegador compara com a viewport.
- **Uma barra é um grupo.** `OperatorFitGroup` soma as ações e os espaços entre elas e as
  troca juntas, para a barra nunca misturar "Enviar à cozinha" com um ícone solto. As
  barras do kit já fazem isso por dentro: `OperatorActionBar` (as ações aceitam
  `shortLabel`), `OperatorBulkBar` (idem) e `OperatorTimedButton` (`short-label`). O
  `OperatorMoreMenu` e as `actions` do `OperatorPageHeader` não precisam: o item do ⋯
  quebra linha, e no celular a ação vira ícone fixo ou item do ⋯ pela regra da barra do
  topo. Os `OperatorQuickFilters` rolam na faixa, sem cortar, e as abas (`NuxtTabs`,
  pílula e sublinhada) também: o tema do kit tira o encolhimento da aba e deixa a lista
  rolar de lado quando não cabe. O mês do `NuxtCalendar` (o botão que troca a vista)
  quebra linha em vez de cortar.
- **Grade de colunas iguais é `equal`.** Quando as irmãs moram numa grade
  (`grid-cols-n`, cada uma com 1/n da largura), o `OperatorFitGroup equal` pede n vezes a
  MAIS LARGA (não a soma) e as células não são contêiner: o grupo é. Assim "Enviar 3
  marcadas" nunca fica ao lado de um "Transferir" curto. A contagem de uma ação entra
  pelo `reserve` da própria ação, e a tecla pelo `shortcut` dela: as teclas caem juntas
  (`--op-fit-keyed`). Usos: o pé da comanda e os destinos do "Transferir itens" no PDV.
- **A tecla cai primeiro.** `shortcut="F9"` desenha a tecla ao lado do rótulo e ela é
  a primeira a sair quando o espaço aperta (o limite dela é o do completo mais a largura
  da tecla): o verbo fica, a tecla vai. Contagem ao lado do rótulo vem no slot
  `trailing` e entra na conta pelo `reserve` do `OperatorFitGroup`.
- **Grupo numa linha que quebra.** O `OperatorFitGroup`/a barra também publicam
  `--op-fit-min` (todas no último degrau): numa linha com `flex-wrap`, use
  `min-w-(--op-fit-min)` no contêiner, e o grupo desce de linha em vez de vazar.
- **Texto do botão.** O `textContent` do botão é só o completo (o curto é conteúdo
  gerado, `::before`), então `getByRole("button", { name })` e `toHaveText` seguem
  achando o botão pelo nome inteiro.
- O `:ui` mora uma vez na peça; quem chama passa cor, variante e tamanho do conjunto
  mínimo, e o `title` de quem chama (o motivo de uma ação desligada) vence a dica.

**Texto que não é ação, em peça de tamanho fixo** (refinamento do dono, 10/10/2026):
cartão de produto, linha de grade, tile. O nome **reserva sempre a altura de duas
linhas** (`op-fixed-lines`), para o cartão não mudar de tamanho nem deformar com uma ou
duas, e passando de duas **trunca com reticências**, com o texto completo no `title` e no
nome acessível. `--op-lines` muda o número de linhas. Em lista e tabela de leitura, onde a
altura da linha pode variar, o texto continua quebrando: não use a classe lá.

```vue
<p class="op-fixed-lines" :title="produto.nome">{{ produto.nome }}</p>
```

**A trava.** O scanner de geometria (`visual/scanner.ts`) reprova, em toda matriz que o
usa: texto de controle que passa da caixa ou é cortado sem reticência
(`control-text-overflow`; reticência só com o completo na dica ou no nome acessível),
controles sobrepostos (`control-overlap`: só controles da mesma camada, na caixa que
de fato aparece; o que rola por baixo de uma barra fixa é `covered-by-chrome`) e texto de
peça fixa que não reserva as linhas
ou corta sem o completo (`fixed-text`). O catálogo do kit (seção "Rótulo que cabe",
`OperatorKitchenSinkFit.vue`) mostra os três degraus e os cartões de uma, duas e três
linhas, e o spec confere degrau e altura em todos os viewports. Onde a trava roda na
CI: catálogo do kit, Kitchen Sink, Compras e Gestor (a varredura inteira, por
`captureOperatorEvidence`); Cozinha, Marketing e Produção (só a do rótulo, por
`expectOperatorLabelsFit`, porque essas matrizes ainda não passam a varredura inteira).

### Nada se sobrepõe (dono, 07/11/2026)

No cabeçalho do pedido do Gestor, a 1360 px, a seta "Pedido anterior" se desenhava por
cima da hora do selo de atualização e a busca por cima do "Próximo pedido" ("parece
coisa de amador; não pode acontecer, nem nessa tela nem em nenhuma"). A causa era do
kit: a coluna da esquerda do `DashboardNavbar` é `min-w-0` e encolhe abaixo do conteúdo,
que então vaza por baixo da busca.

**A barra do topo que cabe (`usePageHeaderFit`, no `OperatorPageHeader`).** A barra mede a
si mesma (no `ResizeObserver`, depois do layout e antes da pintura) e cede em degraus,
nesta ordem, no atributo `data-page-header-fit`:

1. `full`: tudo na linha, a busca inteira (o selo de atualização já encolhe sozinho);
2. `compact`: a busca vira a lupa (a mesma do celular);
3. `wrap`: as ações descem para uma segunda linha, à direita.

Conta como "não caber" o conteúdo que passa da coluna e o título espremido em duas
linhas. Nenhum degrau é largura fixa: a régua é o que a tela pôs na barra.

**A trava (`expectNoOperatorOverlap`, `visual/playwright.ts`).** Reprova o que se desenha
por cima de outra coisa visível na mesma camada: controle sobre controle
(`control-overlap`) e texto solto (título, selo, hora, "2 de 4") sobre controle ou sobre
outro texto (`content-overlap`, a caixa das próprias letras, linha a linha). Ficam de fora o
que mora em overlay aberto ou atrás de modal, o chip sobre ícone (`[data-slot="chip"]`)
e a camada empilhada de propósito, que a tela declara com
`data-operator-overlap-allowed`. É geometria, não retrato: não precisa de baseline. O
`content-overlap` é opt-in no `scanOperatorGeometry` (`contentOverlap: true`) enquanto as
matrizes dos outros apps não passam por ele. Onde roda na CI: Gestor
(`orders-nuxt/tests/e2e/overlap.spec.ts`, todas as telas em 1440, 1360, 1280, 1024, 768
e 390).

## Peças de tela (fase 2)

As atividades comuns do operador, uma peça para cada uma
(`docs/plans/WP-FASE2-UX-OPERADOR.md`). Cada peça nasce aqui com teste, entra no
catálogo do kit (Kitchen Sink, seção "Peças de tela",
`OperatorKitchenSinkScreenPieces.vue`) no mesmo PR, e o `:ui` mora uma vez na peça.

### Mais ações: o ⋯ único (`OperatorMoreMenu`)

Um ⋯ só na suíte, o mesmo no cabeçalho, no cartão, na linha da tabela e no quadro de
leitura, no celular e na mesa. A tela declara as ações como **dados**; a peça desenha o
botão e o menu:

```vue
<OperatorMoreMenu
  label="Mais ações do pedido 1048"
  :items="[
    [
      { label: 'Atender este pedido', icon: 'i-lucide-user-plus', onSelect: assign },
      {
        label: 'Voltar para a Cozinha',
        icon: 'i-lucide-rotate-ccw',
        disabled: true,
        reason: 'A Cozinha já fechou o pedido 1048.',
      },
    ],
    [{ type: 'label', label: 'Leitura' }, { label: 'Atualizar', icon: 'i-lucide-refresh-cw', kbds: ['R'], onSelect: refresh }],
    [{ label: 'Cancelar pedido', icon: 'i-lucide-x', color: 'error', onSelect: cancel }],
  ]"
/>
```

- **Os itens** têm o formato do `NuxtDropdownMenu` (`OperatorMoreMenuItem`,
  `presentation/moreMenu.ts`): lista simples ou lista de grupos, o rótulo de grupo é um
  item `type: "label"`, a destrutiva é `color: "error"`, atalho em `kbds`, link em `to`.
  Grupo vazio, ou só com o rótulo, some.
- **`reason`**: o motivo de uma ação desabilitada, escrito sob o rótulo (no toque não há
  dica de ponteiro). Ação desabilitada por regra do negócio leva motivo; a desabilitada
  só enquanto um pedido anda dispensa.
- **`label`**: o nome do ⋯, o que ele guarda ("Mais ações do pedido 1048", "Mais ações de
  Pão francês"). Vira `aria-label` e `title`. Padrão: "Mais ações".
- **O botão** é sempre o mesmo: reticências deitadas, `ghost`, `neutral`, quadrado. Nada
  de `outline`, nada de reticências de pé, nada de botão rotulado.
- **Texto da casa não se corta**: o rótulo e o motivo quebram linha, e o menu não passa
  da largura que sobra na tela.
- Atributos (`class`, `data-*`) chegam ao botão; `v-model:open` controla o menu; slot de
  item (`slot: "freshness"` → `#freshness`) passa direto.
- **As ações da barra do topo são o mesmo formato**: o ⋯ do `OperatorPageHeader` (as
  `actions`) é esta peça, e `OperatorHeaderAction` aceita `reason`. O quadro de leitura
  (`OperatorReadingCard`) e o ⋯ da página de leitura (`OperatorReadingPageMenu`) também.

O que **não** é este ⋯: o "Mais" da barra inferior e o menu do operador (navegação, não
ação), e o ⋯ que abre um **painel** (o pedido do Gestor, com o pedido inteiro; o
cenário do B.I., com campo de nome).

Trava: `tests/guardrails.moreMenu.test.ts` reprova o ícone de reticências fora da peça,
com as exceções acima listadas com motivo e teto (o número só cai), e o ⋯ de pé em
qualquer lugar. Os apps ainda fora do shell (Marketing, Compras, Produção, PDV) desenham o
⋯ com `UiPopover`: trocam pela peça na onda de cada um. Contrato em
`tests/components/OperatorMoreMenu.test.ts` e `tests/moreMenu.test.ts`.

### Anterior e próximo (`OperatorRecordNav` + `useRecordTrail`)

"‹ 3 de 18 ›" no detalhe de um registro: anda DENTRO da lista de onde a pessoa veio, com
o recorte dela (a busca, o escopo, a ordenação). "18" são os que ela via.

```ts
// Na lista: grava a ordem que a tela mostra (a cada mudança).
const { remember } = useRecordTrail("orders-queue");
watch(visibleRefs, (refs) => remember(refs, { from: route.fullPath, label: "Pedidos" }), { immediate: true });
```

```vue
<!-- No detalhe, no #status do OperatorPageHeader (a barra do topo; no celular, a 2ª linha). -->
<OperatorRecordNav
  trail="orders-queue"
  :current="orderRef"
  :to="(ref) => `/${ref}`"
  previous-label="Pedido anterior"
  next-label="Próximo pedido"
/>
```

- **A trilha** (`presentation/recordTrail.ts`) mora na sessão do navegador, por chave:
  o detalhe recarregado ainda sabe de que lista veio; outra aba começa sem trilha. Duas
  listas que abrem o mesmo detalhe usam chaves diferentes (a fila e o histórico do
  Gestor), e o detalhe lê a da lista por onde a pessoa chegou.
- **Sem trilha, sem par**: aberto por link, por outro app, ou com o registro fora da
  lista (que já mudou), o par não aparece. Sozinho na lista, também não.
- **Cada lado é um link** (`to`): a URL é a do registro, abre em outra aba, e o voltar do
  navegador volta ao registro anterior. Na ponta, o lado que falta fica desabilitado.
- **Teclas** J (próximo) e K (anterior), e as setas → e ← (`RECORD_NAV_SHORTCUTS`, pela
  infraestrutura de atalhos do kit). Não agem com o foco num campo, com diálogo aberto
  nem onde as setas já têm dono (abas, rádio, menu, lista, divisor:
  `ignoreWithin` do comando de atalho).
- **O lugar** é a barra do topo, o papel "onde estou": o `#status` do `OperatorPageHeader`.
  No celular ele é a segunda linha da barra; nunca uma barra própria.
- No servidor não há trilha: o par aparece depois de montar e nunca diverge na
  hidratação.

Contrato em `tests/components/OperatorRecordNav.test.ts` e `tests/recordTrail.test.ts`.
Primeiro uso: o pedido do Gestor (`orders-nuxt/app/pages/[ref].vue`), com a trilha da
fila (`pages/index.vue`) e a do histórico (`pages/history.vue`).

### Ação na base (`OperatorActionBar`)

A ação do momento no celular e no tablet: a estrutura de sucesso do Storefront
(`.shop-action-dock` da sacola) como regra, não como classe. A linha de contexto (o que a
ação mexe), UMA ação larga e o motivo escrito quando ela não pode, num cartão
**flutuante em superfície invertida** (dono, 09/10/2026): escura no tema claro, creme no
escuro (`bg-inverted`/`text-inverted`, os tokens do tema), com sombra, como a sacola do
Storefront. Contraste AA do rótulo dentro de cada botão e o contorno da segunda ação
contra ela, nos dois temas, travados em `tests/actionBarContrast.test.ts`.

```vue
<OperatorActionBar
  :action="{ label: 'Iniciar preparo', icon: 'i-lucide-lock', disabled: true,
             reason: 'O Pix ainda não caiu. O pedido libera sozinho quando cair.' }"
  :secondary="{ label: 'Recusar', onSelect: reject }"
  context-label="Pedido 1049 · Pix"
  context-value="R$ 93,20"
/>
```

- **Em fluxo**: a tela a põe como irmã do conteúdo que rola, DEPOIS dele (o rodapé do
  painel, a posição do `#footer` do `NuxtDashboardPanel`). Nada de `fixed`, nada de
  `bottom-16` adivinhando a altura da barra inferior.
- **A ação** (`OperatorActionBarAction`, `presentation/actionBar.ts`) leva verbo e alvo
  ("Pronto para retirar"), `xl`. A PRINCIPAL é `primary` `solid` (o dourado); a segunda
  (`secondary`), se houver, é SECUNDÁRIA (`outline`), nunca discreta (`ghost`) (dono,
  09/10/2026). A principal é o `solid` canônico, sem anel (dono, 09/10/2026): o 3:1 de
  componente (WCAG 1.4.11) vale para a informação que identifica o botão, e aqui são o
  rótulo e o ícone, AA dentro dele nos dois temas; o dourado contra a superfície (2,8:1
  no claro, 1,8:1 no escuro) não precisa separar. A segunda leva o contorno da variante,
  na cor do texto invertido, travado em 3:1 contra a superfície. A cor de cada uma é da
  peça, não da tela.
- **`reason`**: com `disabled`, o motivo aparece escrito sob a ação (`role="status"`, e o
  botão aponta para ele com `aria-describedby`).
- **Ação com prazo** (`action.timed = { until, since?, duration?, serverNow?, onExpire? }`,
  o "Desfazer"): a barra NÃO muda (dono, 09/10/2026). Mesmo cartão invertido, mesma
  linha de contexto, mesma segunda ação; o botão tocado fica no lugar, mesma cor,
  variante e tamanho, troca só o texto ("Pronto 0131" vira "Desfazer 0131", com
  `ariaLabel` para o nome completo) e ganha o fundo que esvazia (`OperatorTimedButton`).
  Ao fim do prazo o botão fica no lugar, desligado, até quem chama trocar a ação.
- **Só abaixo de `lg`**: na mesa, a ação sobe para a barra superior primária.
- **Some com o teclado aberto** (`data-keyboard="open"` no `<html>`, do
  `plugins/visualViewport.client.ts`): o campo que a pessoa digita fica com a tela.
- Marca `data-focus-obstruction`: o próximo foco e o "Tem mais abaixo" descontam a altura.

**Convivência na base do celular**, de baixo para cima:

1. a **barra inferior** (`OperatorQuickBar`, 3 a 5 vagas, do shell), sempre visível;
2. a **ação na base**, uma por tela, colada em cima dela;
3. o **conteúdo**, que rola acima das duas e nunca fica coberto.

Enquanto houver seleção numa lista, a barra de seleção (`OperatorBulkBar`, por vir)
ocupa o lugar da ação na base. O polegar da Saída do Gestor no celular (F7, #1564) é
uma ação na base sem linha de contexto: "Entregar U13 a Ana", no rodapé do painel,
depois da área que rola (`orders-nuxt/app/pages/index.vue`, `data-exit-base-action`).
Não existe outra peça de polegar.

Trava: `tests/guardrails.actionBar.test.ts` conta, por arquivo, o texto de classe com
`sticky`/`fixed` e `bottom-*` nos templates dos apps de operador e do kit: uso novo
reprova, e o teto das barras feitas à mão (Cozinha, Marketing, PDV, Compras) só cai.
Contrato em `tests/components/OperatorActionBar.test.ts`. Primeiro uso: o pedido do
Gestor no celular (`orders-nuxt/app/pages/[ref].vue`: a ação primária, "Recusar" como
segunda, o motivo do bloqueio escrito).

### Ação com prazo (`OperatorTimedButton`)

A ação que só vale até um prazo, com o tempo **dentro do botão**: o fundo esvazia até a
janela fechar (dono, 09/10/2026, sobre a proposta #1575: "é exatamente assim: fundo
esvazia! ótimo! poderia canonizar isso para outros casos de uso"). Serve a todo gesto
que o sistema segura por alguns segundos antes de valer: desfazer o Pronto na Cozinha,
desfazer a saída no Gestor.

```vue
<OperatorTimedButton
  :until="handoff.untilIso"
  :since="handoff.sinceIso"
  :server-now="card.server_now_iso"
  label="Desfazer"
  icon="i-lucide-undo-2"
  block
  @click="undo()"
  @expire="closed()"
/>
```

- **Prazo absoluto.** O fim é `until`, não "5 s a partir de agora": montar de novo
  (teleporte para o polegar, foco que muda, recarga da lista) ou a aba dormir em segundo
  plano não reinicia a janela. Na volta da aba, a janela que passou fecha na hora. O
  prazo do servidor vem com `server-now`, e o desvio do relógio do dispositivo sai da
  conta. `since` (ou `duration`) dá o tamanho da janela, para o fundo começar na
  proporção certa; sem nenhum dos dois, conta do primeiro instante em que a peça viu o
  prazo. Quem guarda o prazo é o dono do estado (o quadro, a projeção), nunca a peça.
- **Uma animação só**, em CSS, do tamanho da janela, com atraso negativo para começar
  onde a janela já está. Nada redesenha a cada quadro.
- **A menor interferência possível** (dono, 09/10/2026): o botão com prazo é o MESMO
  botão que ele substitui, no mesmo lugar. Quem chama passa a cor, a variante e o
  tamanho do botão de origem (o padrão é o da ação principal, `primary` `solid` `md`);
  só o texto muda ("Pronto 0131" vira "Desfazer 0131") e o fundo esvazia atrás dele.
  Nada de trocar para contornado ou neutro, nada de mudar altura ou largura. Trava: o
  teste compara, classe por classe, com o `NuxtButton` de mesma cor, variante e tamanho.
- **O esvaziamento se vê de relance, e é um SOBRETOM da cor do botão** (dono,
  09/10/2026: a primeira versão era "muito sutil"; dono, 13/10/2026: o quase branco
  sobre o verde no escuro era "árido e ríspido"). No sólido de cor (`primary`, `error` e
  o verde do Pronto da Cozinha com `fill-tint="inverted"`) são duas partes e o rótulo é
  AA sobre as duas: o que RESTA é a mesma cor um tom mais funda no claro (preto a 35%) e
  um tom mais clara no escuro (branco a 40%), sempre na direção que aumenta o contraste
  do rótulo; o que esvaziou é a cor do botão. A diferença entre as partes fica entre
  1,4:1 e 2,2:1: visível, sem virar quase preto nem quase branco. A borda entre elas é
  seca, sem degradê. Os valores moram no `<style>` da peça
  (`--timed-remaining`, `--timed-spent`) e a trava `tests/timedButtonContrast.test.ts`
  lê de lá. O neutro sólido (`fill-tint="page"`) e o contornado não comportam duas
  partes com o rótulo AA e ficam com o tom leve (contornado: a cor do rótulo a 10%).
  Conjunto mínimo: `md`/`xl` × `outline`/`solid` × `primary`/`neutral`/`error`; as
  cores de aviso (`info`,
  `success`, `warning`) só como ação de um `NuxtAlert` daquela cor (a exceção declarada).
- **Movimento reduzido** (`prefers-reduced-motion: reduce`): nada anima; o botão mostra
  o número de segundos ("4 s"), que muda uma vez por segundo.
- **Leitor de tela**: o nome do botão é o rótulo, fixo (ou o `aria-label` de quem chama:
  "Desfazer o Pronto do pedido W07"). O tempo vai numa descrição fixa, "Disponível até
  10:42:15", que não muda a cada segundo; uma região educada fala duas vezes, ao abrir
  ("Desfazer: disponível até 10:42:15.") e ao fechar ("Desfazer: o prazo acabou."). O
  número visível e a camada do fundo são `aria-hidden`.
- **Ao fim**, `expire` sai uma vez, e o botão some (`when-expired="hide"`, o padrão) ou
  fica no lugar desabilitado (`"disable"`). O toque que chega depois do prazo não sai.
- `class`, `data-*` e `aria-*` chegam ao botão. SFC puro (imports explícitos): os
  harnesses sem runtime Nuxt dos apps montam a peça de verdade.

Onde mora: o Desfazer do Pronto na Cozinha (na mesa, o mesmo Pronto verde do
`KdsCardButton`; no celular, a ação na base com `action.timed`; prazo guardado pelo
`useKdsBoard`) e o Desfazer da saída no Gestor (o primário sólido do `OrderCard`; no
detalhe, o primário do cabeçalho e a ação na base; prazo e começo da janela vindos da
projeção: `undo_until_iso`/`undo_since_iso`). A conta
é pura em `presentation/timedAction.ts`. Trava: `tests/timedAction.test.ts` e
`tests/components/OperatorTimedButton.test.ts`. Vitrine: "Ação com prazo", nas peças de
tela do catálogo.

### Estado da tela (`OperatorScreenState`)

Carregando, vazio, erro e sem conexão, com UMA frase por estado
(`presentation/screenState.ts`). A tela diz o que mostra, com artigo, e a peça escreve:

| estado | peça | frase |
| --- | --- | --- |
| `loading` | `NuxtEmpty loading` | "Carregando a fila" |
| `empty` | `NuxtEmpty` com ícone | o título da tela, no presente e sobre a pessoa ("Nenhum pedido precisa de você agora."); sem título, "Nada para mostrar agora." |
| `error` | `NuxtAlert subtle error` + "Tentar de novo" só com `@retry` | "Não foi possível carregar a fila" (o tom é do dono, 09/10/2026) |
| `offline` | `NuxtAlert subtle warning` | "Sem conexão." + "O que está na tela é de 10:42." |

```vue
<OperatorScreenState v-if="error" state="error" what="os lotes do período" @retry="refresh()" />
<OperatorScreenState v-else-if="pending && !report" state="loading" what="os lotes do período" in-card />
```

- **"Tentar de novo" na cor do aviso** (a exceção declarada do conjunto mínimo), `solid`
  (é a principal do aviso, por `alertActions`),
  tamanho `md` como o resto da suíte: o `xs` que o `NuxtAlert` dá por padrão às ações
  fica fora do conjunto. Vale para toda ação dentro de aviso montada pelo kit.
- **`in-card`**: dentro de um cartão o vazio e o carregando perdem a moldura própria
  (`naked`); no corpo da página, ficam com ela. Uma regra, em vez de cada tela escolher.
- `description` acrescenta a segunda linha (no B.I., "Os números na tela são os da
  leitura anterior."); `#actions`, `exit` ou `calm` dão a saída do vazio. `calm` vira a
  descrição do estado e a marca `data-screen-state-calm`: o operador lê por que não há
  gesto. O `forbidden` aceita `exit`/`calm` e nunca "Tentar de novo"; o `error` sem
  `@retry` não desenha botão inerte.
- Trava: `tests/guardrails.screenStateExit.test.ts` lê os `.vue` do kit e dos apps e
  exige a saída declarada em todo `state="empty"`, `state="error"` e `state="forbidden"`.
  `:state` dinâmico não passa: a tela declara um uso estático por ramo.
- Substituiu o `BiPageState` (3 usos) e os cinco avisos de erro escritos à mão no B.I.

### Aviso da tela (`alerts` do `OperatorPageHeader`)

O que a tela precisa que a pessoa saiba agora tem **um lugar só**: as `alerts` do
cabeçalho, logo abaixo da última barra do topo.

**O aviso vem depois de TODAS as barras do topo e é o primeiro item do conteúdo, em todo
tamanho** (dono, 20/11/2026, DEV-2026-063). As barras são a de 56 px (ou a linha do chão
no celular), as abas e os recortes (as colunas do Gestor no celular: "Novos · Em preparo ·
Prontos"), a linha dos controles e a dos filtros. O cabeçalho desenha o aviso por último,
depois de todas as linhas dele, inclusive o `#below`; o que ele não controla é a barra
que a tela monta FORA dele. Por isso:

- Barra da tela que não cabe nos slots de controle (`#actions`, `#filters-primary`,
  `#filters`, `#filter-panel`, `#selection`) mora no **`#below`**: é ali que "as barras
  acabam", e o aviso vem logo depois. Barra do celular que a linha do chão leva junto
  (o período das Encomendas, as abas dos Ajustes do PDV) pode morar ANTES do cabeçalho,
  como hoje.
- Nunca depois do `</OperatorPageHeader>`: ali ela fica embaixo do aviso. Foi o defeito
  do Gestor de pedidos a 375 px, onde as abas das colunas vinham depois do "Ana espera a
  resposta da equipe".
- Sem `order` no CSS: a ordem visual é a do documento (o invólucro do cabeçalho é
  `contents`, os filhos seguem na coluna da página).
- Travas: `tests/components/OperatorPageHeaderAlertOrder.test.ts` (o kit: o aviso depois
  de barra, controles, filtros, seleção e `#below`) e `tests/guardrails.alertsAfterBars.test.ts`
  (os apps: nenhuma barra logo depois do `</OperatorPageHeader>` ou de um cabeçalho que o
  embrulha).

```vue
<OperatorPageHeader
  title="Pedidos"
  :alerts="[{ id: 'late', color: 'warning', title: '2 pedidos passaram do horário',
              description: 'O 1049 e o 1053 já deveriam ter saído.',
              action: { label: 'Ver os atrasados', onSelect: showLate } }]"
/>
```

- `NuxtAlert subtle` nas 4 cores do conjunto (`info`, `success`, `warning`, `error`); o
  ícone vem da cor se a tela não escolher. A saída (`action`) é a principal do aviso:
  `solid` na cor dele, `md` (ver "Ação dentro de aviso" abaixo).
- **Um aviso inteiro**; os outros ficam atrás de "e mais N avisos", que abre todos. A
  ordem é a da tela: o mais importante primeiro.
- O aviso fica fixo com o cabeçalho (não rola com o conteúdo): o "um inteiro, o resto em
  e mais N" é o que impede que ele coma a tela do celular.
- **Todo aviso fecha, inclusive o crítico, e volta enquanto a causa durar** (dono; no kit
  desde 23/10/2026). O X dispensa por 15 min (`SCREEN_ALERT_DISMISS_MS`): não muda o
  domínio nem grava no navegador. Passada a janela, o aviso volta mesmo que a causa nunca
  tenha saído da fonte; fechar é uma pausa, não um silêncio para o dia inteiro. Para
  voltar antes quando a causa mudar, ponha a grandeza no `id` (`vocation:${count}`): id
  novo é aviso novo.
- **Aviso de `warning`/`error` tem a ação que o resolve ou declara por que não há gesto.**
  `action` exige `to` ou `onSelect`; sem ação, `noAction` começa com `sem gesto:` e é lido
  na revisão, nunca na tela: o cabeçalho desenha só título e descrição, e é a descrição
  que diz à pessoa o que fazer enquanto a causa dura (trava
  `tests/guardrails.noActionOffScreen.test.ts`). `screenExitUsable` recusa rótulo ou destino vazio: um controle vazio não é
  saída. A trava `tests/guardrails.alertHasAction.test.ts` está zerada: nenhum aviso de
  warning/error nasce sem um dos dois.
- `NuxtAlert` solto no topo de uma página, fora das `alerts`, é defeito: perde o X, o
  "e mais N" e a fixação. Aviso junto de um controle (erro de campo, diálogo) segue inline.
- Aviso que não cabe nas `alerts` (convite com duas saídas, título rico, a pílula
  flutuante do Gestor) também tem X: `useAlertDismissals()` dá o mesmo X do cabeçalho
  (`closeProps`) e a dispensa por montagem (`isOpen(chave)`, `onOpen(chave, aberto)`), com
  a grandeza na chave para voltar quando a causa mudar.

**Ação dentro de aviso** (dono, 09/10/2026): a ação acompanha a cor do aviso. A
**principal** é `solid` na cor do aviso; a **secundária**, `outline` na mesma cor. Nunca um
`primary` ou `neutral` "normal" dentro de um aviso `info`/`warning`/`error`/`success`.

```vue
<NuxtAlert color="warning" variant="subtle" title="Seu rascunho foi preservado"
  :actions="alertActions('warning', [
    { label: 'Manter meu rascunho', onClick: keep },
    { label: 'Usar o valor atual', onClick: discard },
  ])" />
```

- `alertActions(cor, ações)` (`app/utils/alertActions.ts`, auto-import) tira a cor e a
  variante do aviso: a primeira é a principal, as outras secundárias; `secondary: true` ou
  `false` diz quando a ordem não é essa (o convite de instalação: "Agora não" antes de
  "Instalar"). O tamanho é `md`.
- O `OperatorPageHeader` (`alerts`), o `OperatorScreenState` (erro), os convites (versão,
  instalação, avisos) e a busca da suíte já passam por ela. Botão no slot `#actions` do
  aviso segue a mesma regra à mão: a cor do aviso, `solid` na principal.
- Trava: `tests/guardrails.alertActions.test.ts` lê o kit e os apps de operador e reprova
  `NuxtAlert`/`UAlert` com `:actions` fora de `alertActions(<cor do aviso>, …)` e botão de
  `#actions` com outra cor.

**Onde cada aviso mora** (a regra; nenhuma tela monta faixa própria):

| o que é | onde mora |
| --- | --- |
| aviso de uma tela ("33 produtos sem vocação", "2 pedidos atrasados") | `alerts` do `OperatorPageHeader` |
| o conteúdo não veio (erro ao carregar, vazio, carregando) | `OperatorScreenState`, no lugar do conteúdo |
| sem rede no app inteiro | `OfflineBanner` (do app) |
| navegação demorando (espera, não erro) | `OperatorLoadingFeedback` (modal), montado uma vez pelo `OperatorAppRoot` |
| prazo correndo que interrompe ("o pedido cancela em 2 min") | `OperatorUrgentAlert` (modal) |
| resultado de uma ação ("Pedido aceito", "Não deu para aceitar") | toast (`useSonner`/`useToast`), ou o erro escrito junto do controle |
| alerta da operação que fica (capacidade, canal parado) | caixa de Avisos (`provideOperatorInboxAlerts`) |

O `#feedback` do cabeçalho segue para sinal que não é aviso (o `ChannelQueueSignal` do
Gestor).

Travas: `tests/components/OperatorScreenState.test.ts` (as frases, sem travessão; a saída
do erro; um aviso inteiro e "e mais N"), `tests/guardrails.alertHasAction.test.ts` (todo
aviso de warning/error com ação ou `noAction`), `tests/guardrails.rawErrorMessage.test.ts`
(o `e.message` cru não chega à tela), `tests/guardrails.writtenPath.test.ts` (o "no Admin"
tem o botão) e `tests/guardrails.toastCeiling.test.ts` (o teto de toasts por app só cai).
No navegador, `tests/catalog/phone-header.spec.ts` cobre a 320, 390 e 1440 px: um aviso
visível, "e mais 2 avisos" abre os três, a saída do aviso no tamanho da suíte e sem
rolagem lateral. Primeiro uso do estado: o B.I. (oito
erros de leitura, em sete telas); do aviso: a bancada do catálogo.

### Espera de navegação (`OperatorLoadingFeedback`)

A irmã do `NavigationFeedback` da loja, adaptada ao tema do balcão: quando uma navegação
demora, um modal diz "Carregando…", para o operador não confundir espera com travamento.
Montado UMA vez pelo `OperatorAppRoot` (que todo app de operador adota): nenhum app o monta
nem o configura.

- **Só aparece depois de 200 ms** (navegação rápida não pisca o aviso); quando aparece,
  fica **ao menos 320 ms** (não some num clarão); um **watchdog de 15 s** solta sozinho se a
  navegação não terminar. `page:start` começa a espera, `page:finish` encerra, e erro ou
  cancelamento (`app:error`, `router.onError`, bfcache `pageshow`) soltam na hora.
- **Estritamente observacional**: `pointer-events-none`, nunca engole clique nem navegação.
- A frase é única e neutra ("Carregando…" / "Só um instante."); o anúncio acessível vai no
  `role="status"` `sr-only`, e o modal em si é `aria-hidden`.
- Trava: `tests/components/OperatorLoadingFeedback.test.ts` (o limiar de 200 ms, o mínimo
  visível, o watchdog e a soltura por erro/bfcache).

### Tabela (`OperatorTable` + `OperatorTableView`)

A `NuxtTable` oficial dentro do cartão branco, com o que toda tabela de operador repete.
Decisões do dono (09/10/2026): **compacta é o padrão**; Confortável é a alternância,
guardada por dispositivo; **a linha aberta não compacta** (o conteúdo de `#expanded`
ganha o respiro da confortável).

```vue
<!-- toolbar da tela (só na mesa; no celular as colunas já são as que cabem) -->
<OperatorTableView table-key="orders-history" />

<OperatorTable
  :data="items"
  :columns="[
    { id: 'order', header: 'Pedido', enableHiding: false },
    { accessorKey: 'customer', header: 'Cliente', enableSorting: true },
    { id: 'payment', header: 'Pagamento', meta: { supporting: true } },
  ]"
  :row-key="(row) => row.ref"
  :row-label="(row) => `o pedido ${row.ref}`"
  :on-select="(row) => open(row.ref)"
  :loading="pending" :error="Boolean(error)" what="o histórico" @retry="refresh()"
  empty-title="Nenhum pedido neste recorte."
  pinned="order" view-key="orders-history" selectable
  v-model:row-selection="selection" v-model:expanded="expanded"
  caption="Pedidos concluídos e cancelados"
>
  <template #order-cell="{ row }">…</template>
  <template #expanded="{ row }">…</template>
  <template #footer><NuxtPagination … /></template>
</OperatorTable>
```

- **Exibir** (`OperatorTableView`, só o ícone): Linhas (Compacta, Confortável) e as colunas
  visíveis, num menu só. Muda a FORMA da tabela, por isso nunca mora no painel de
  filtros. A lista de colunas vem da própria tabela com a mesma chave; ficam de fora a
  que diz `enableHiding: false` e as fixadas.
- **Por dispositivo, sem piscar**: cookie `op-table-<chave>` (lido no servidor, que já
  desenha a densidade e as colunas certas). Guarda as OCULTAS: coluna nova nasce visível.
- **Ordenação pelo cabeçalho**: a coluna que diz `enableSorting: true` ganha o botão com
  a seta e o nome acessível ("Ordenar por total"). Tabela paginada no servidor não liga
  ordenação local (ordenaria só a página da vez).
- **Seleção múltipla** (`selectable`, `v-model:row-selection`): caixa em cada linha e o
  "todos" no cabeçalho; marcar não abre a linha.
- **Linha expansível**: basta o slot `#expanded`; a seta entra sozinha, no começo da
  linha. `expand-at="end"` a põe no fim, presa à direita (some do rolar de lado): a lista
  da Preparação, onde a caixa de "Separado" é o primeiro gesto (dono, 26/11/2026).
- **Coluna fixada** (`pinned`, e `pinned-end` para o ⋯ de uma matriz larga): presa ao
  rolar de lado e, no celular, com largura máxima (o texto dela quebra).
- **Colunas de apoio** (`meta.supporting`): somem no celular por CSS (`max-sm:hidden`),
  nunca por media query em JS.
- **Estado** pelo `OperatorScreenState`: carregando sem linhas, vazio (título da tela,
  `#empty-actions` para a saída) e erro com "Tentar de novo" (as linhas da leitura
  anterior continuam abaixo).
- `fill`: a tabela ocupa a altura que sobra e rola por dentro, com o cabeçalho preso (a
  matriz do Catálogo). `row-class` dá à tela a classe da linha (arrastar); `active-key`
  marca o registro aberto ao lado.
- `in-card`: a tabela mora dentro de outro cartão (o `OperatorReadingCard` do B.I.). O
  cartão da tabela vira `soft` e o vazio e o carregando perdem a moldura: nunca cartão
  `outline` dentro de cartão.
- **A célula quebra** (`whitespace-normal`): texto da casa nunca é cortado. Número e ação
  que não devem quebrar dizem isso na própria célula (`whitespace-nowrap`, `min-w-max`).
- **Sem `:ui` na tela**: a densidade é o único `:ui` da tabela e mora no componente
  (`presentation/operatorTable.ts`).
- Substituiu as cinco tabelas do Gestor (Lista da fila, Histórico, Clientes, Unificações e a
  matriz do Catálogo) e aposentou o `ColumnPicker`.

### Exibir no estreito (`OperatorViewMenu`)

Dono, 07/11/2026: no celular, os controles que mudam COMO uma lista aparece (Grade ou
Lista, densidade, ocultar indisponíveis) não são gestos primários e roubavam a linha da
busca e a dos filtros. No estreito eles viram **um botão "Exibir"**, o mesmo gesto do
`OperatorTableView` das tabelas: só o ícone, que é o estado da vista atual (grade ou
lista); o menu traz uma seção por escolha, com a opção atual marcada, e as preferências
de ligar e desligar juntas no fim. O nome do botão diz o estado inteiro ("Exibir: Grade,
Padrão, indisponíveis ocultos"); preferência ligada deixa o botão `soft`.

```vue
<OperatorViewMenu v-if="narrow" :groups="[
  { kind: 'choice', key: 'layout', label: 'Vista', value: layout, options: LAYOUTS, select: setLayout },
  { kind: 'toggle', key: 'hide', label: 'Ocultar indisponíveis', onLabel: 'indisponíveis ocultos',
    checked: hide, icon: 'lucide:eye-off', toggle: setHide },
]" />
```

- **Quando**: a tela decide pela largura da ÁREA (não da tela). No PDV, área de produtos
  abaixo de 32rem (`collapseViewControls`), que cobre todo celular em pé. Na mesa e no
  tablet, os segmentados e o olho continuam à vista: um clique, estado de relance.
- **Um botão por tela, não um por grupo**: vista, densidade e ocultar vão no mesmo menu,
  como Linhas e Colunas no "Exibir" da tabela. Dois botões de visualização lado a lado no
  celular voltariam a disputar a linha.
- **O que NÃO entra**: filtro (muda O QUE aparece; é do `OperatorFilterPanel`), recorte
  com contagem e ação. Par único de vista (só Grade | Lista) não precisa de menu: no
  estreito vira um botão que alterna, dizendo a vista que abre.
- **Menu aberto depois da escolha**: quem ajusta vê o efeito e ajusta a próxima.
- Desenho puro em `presentation/viewMenu.ts`. Consumidor: `PosProductGrid` (PDV).

### Painel de filtros (`OperatorFilterPanel` + `useSavedViews` + `#filter-panel`)

UM painel, igual no celular e na mesa (dono, 09/10/2026, referência: o Odoo), sobre o
`NuxtCommandPalette` oficial (busca, teclado e submenus de graça), na ordem fixa:

1. **Favoritos** (os da pessoa, fixados primeiro) e "Gerenciar favoritos" (fixar nos
   filtros rápidos, apagar);
2. **Filtros rápidos** (os favoritos fixados e as opções que a tela declara em `quick`);
3. **Data**: o período das LISTAS mora aqui (`period-presets`, `custom-period` abre
   "Escolher as datas"); as setas ‹ › ficam para as telas de leitura (B.I., Fechamento);
4. **Agrupar por** (só onde a tela agrupa, `groups`);
5. **Filtros completos**: cada dimensão de lista abre as opções dela; digitar oferece
   "Cliente contém …" para as dimensões de texto. Intervalos ficam com o `FilterBar`.

No pé, **Limpar** e **Salvar como favorito** (o diálogo pede o nome e "Mostrar nos
filtros rápidos da tela"). O botão: no celular, só o ícone, e o número
no **canto superior direito do ícone**, o mesmo `NuxtChip` do sino (dono, 04/11/2026: em
toda tela, a toolbar do escritório e a linha do chão; nunca ao lado do ícone). Na mesa,
ícone, "Filtros" e o número no fluxo do botão (`OperatorCountChip`), como todo botão com
rótulo da suíte. Contêiner: `NuxtDrawer` de baixo no celular, `NuxtPopover` na mesa.
Na mesa os recortes ativos viram chips ao lado do botão (`chips`); no celular, os chips
são os do cabeçalho (`active-filters`).

```vue
<OperatorPageHeader title="Histórico" :active-filters="activeFilters" :actions="[atualizar]">
  <template #filter-panel>
    <OperatorFilterPanel
      v-model="filters" v-model:period="period"
      :dimensions="dimensions" :period-presets="HISTORY_PRESETS" custom-period
      :default-period="{ preset: 'day', from: '', to: '' }"
      surface="orders" screen="history"
    />
  </template>
</OperatorPageHeader>
```

- O recorte é o mesmo `ActiveFilters` do `FilterBar` (a URL já sabe guardá-lo), mais
  `period` e `group`. O favorito guarda `{ filters, period?, group? }`.
- **Favoritos no servidor, por pessoa** (`useSavedViews(surface, screen)` →
  `/api/v1/backstage/saved-views/`, modelo `SavedView`). Cada tela se registra em
  `shopman/backstage/api/saved_views.py` (`SCREENS`: a permissão de quem lê a tela e a
  gramática do recorte); recorte fora da gramática não salva. O B.I. guarda ali os
  cenários do explorador (`bi`/`explore`; a migração `backstage.0090` levou os antigos
  `BIView` sem perder nenhum). "Publicar para a equipe" (gerente) fica para depois.
- `#filter-panel` do `OperatorPageHeader`: no celular, fixo na ponta da linha da
  toolbar (o último a sair); na mesa, logo depois dos recortes primários.

#### Filtro único da suíte (dono, 04/11/2026)

Toda lista filtra por UMA coisa, este painel, no MESMO lugar e com o MESMO gesto em
todos os apps:

- **Mesa:** `#filter-panel` do `OperatorPageHeader`: "Filtros (n)" no começo da linha de
  baixo, popover, e os chips dos recortes ao lado, cada um com ×.
- **Celular (a linha do chão):** `#filter-panel` do `OperatorCompactBar`, com
  `trigger="icon"` e `:chips="false"`. O gatilho fica na linha do selo, antes da busca
  (selo · Filtros · Busca · Sino · ⋮): ícone fantasma de 44px e o número no **canto
  superior direito do ícone**, o mesmo `NuxtChip` do sino (nunca no fluxo ao lado). Um
  toque abre o painel na gaveta de baixo. O recorte ativo aparece na faixa logo abaixo da
  linha (`filter-active` + `filter-label`), com Limpar.
- Nada de abas, selects ou gaveta paralela repetindo um recorte do painel. O que não é
  filtro fica fora: o modo da lista (`#filters-primary`, o dia da Produção), Ordenar e
  Ver como (no ⋮), e os controles de leitura do B.I. (período ‹ ›, comparar).
- Nunca gaveta dentro de gaveta: o painel não entra no `#filters` do `OperatorCompactBar`.

```vue
<OperatorCompactBar title="Enviados" :filter-active="hasFilters" :filter-label="filterSummary" @clear="clearFilters">
  <template #filter-panel>
    <OperatorFilterPanel v-model="filters" :dimensions="dimensions" trigger="icon" :chips="false" />
  </template>
</OperatorCompactBar>
```

O `#filters` do `OperatorCompactBar` (o painel antigo, por "Filtros" dentro do ⋮) está **a
sair**: fica só até o Gestor (Pedidos), a Produção (`ProductionHeader`) e o B.I.
(`BiCompactBar`) migrarem, um PR por app. Tela nova não o usa.
- Trava: `guardrails.filterPanel.test.ts` (nenhum `FilterBar` no Gestor; toda tela
  que guarda favorito está no registro do servidor).

### Filtros rápidos (`OperatorQuickFilters` + `#filters-primary`)

O recorte de todo dia é UM toque, com a contagem ao lado (dono, P1 de 02/10/2026).
Filtro rápido é navegação secundária: mora na toolbar do `OperatorPageHeader`, à
esquerda (`#filters-primary`), e o `OperatorFilterPanel` segue sendo o lugar dos filtros
completos. Itens como dados `{ key, label, count?, icon?, to?, disabled? }`; três
jeitos, pela forma dos itens:

| jeito | quando | base | teclado e papel |
|---|---|---|---|
| sub-seção | todo item com `to` | `NuxtTabs` que navegam; a ativa é a da rota | `tablist`; setas andam, Enter abre |
| um recorte | `v-model` com uma chave | `NuxtTabs` `pill` | `tablist`; setas trocam |
| vários | `v-model` com várias, `multiple` | `NuxtButton` `outline`; ligado é `active` com `QUICK_ACTIVE` (`solid` primário) e `aria-pressed` | `toolbar`; setas andam, Enter/Espaço ligam |

```vue
<template #filters-primary>
  <OperatorQuickFilters
    v-model="recortes" :items="quickItems" multiple label="Recortes das encomendas"
    surface="pos" screen="preorders" :query="panelQuery" @apply="applyFavorite"
  />
</template>
```

- **Um ativo só na suíte** (coordenação, 09/10/2026): o recorte ligado é `solid`
  primário (`QUICK_ACTIVE`), o mesmo peso da aba dourada do modo de um recorte; o
  desligado é `outline` (o favorito fixado, `ghost`). O `soft` primário de antes ficava
  quase igual ao `outline` e deixava dúvida sobre o que estava ligado; a régua é
  `tests/countChipContrast.test.ts` (ligado × desligado ≥ 3:1 nos dois temas).
- A contagem é o `OperatorCountChip` (zero não aparece); na aba ativa preenchida e no
  botão ligado (`aria-pressed="true"`) ele inverte sozinho.
- **Favoritos fixados** (`surface`/`screen`, os mesmos do painel) entram no FIM da
  faixa, com a estrela; tocar emite `apply` com o recorte inteiro do favorito, e o
  ativo é o que bate com `query`.
- **Celular:** até 3 opções rolam na faixa sem cortar rótulo; mais que isso viram um
  `NuxtSelect` (WP-FASE2-UX-OPERADOR §11; `phone-max` só para exceção declarada). Favorito fixado não vira aba no celular quando as abas já
  não cabem: ele está no topo do painel. As duas formas existem e a régua é CSS.
- O recorte rápido ligado aparece também como chip removível (`active-filters` do
  cabeçalho, chips do painel na mesa).
- Trava: `guardrails.filterPanel.test.ts` (filtro rápido declarado no painel, `:quick`,
  só existe ao lado da faixa na mesma tela; favorito de faixa e de painel só em tela
  registrada no servidor).
- **Sub-seção mora aqui, não na barra lateral.** Consumidores do modo de rota: a Base do
  Compras (`PurchaseBaseSections`) e os Ajustes do Marketing (`MarketingSettingsNav`).
  O `OperatorSuiteShell` não aceita `children` (sub-seção como filha do item da barra
  lateral) de propósito: nenhum app precisa, porque a sub-seção é a faixa da toolbar
  (WP-FASE2-UX-OPERADOR §5). Volta à mesa só com um consumidor real que a faixa não
  resolva.

### Barra de seleção (`OperatorBulkBar` + `#selection` do `OperatorPageHeader`)

Uma por tela, desenhada pela mesma peça em dois lugares (dono, 09/10/2026):

- **Mesa** (do `lg` para cima): no `#selection` do cabeçalho, que **toma o lugar da
  toolbar** enquanto houver marcados. Diz em que recorte a seleção foi feita ("3
  selecionados em Rústicos"): o recorte não muda com marcados fora da vista.
- **Abaixo do `lg`**: `placement="base"`, no lugar e no desenho da `OperatorActionBar`
  (cartão flutuante, em fluxo, entre o conteúdo e a barra inferior), na superfície
  invertida (`bg-inverted`). Campo e botões levam o próprio fundo (`outline`, nunca
  `ghost`, nem o ×) e por isso ficam legíveis sobre ela nos dois temas. O tema do kit
  não muda (mudar o tema repinta as baselines das consumidoras).

```vue
<OperatorPageHeader title="Catálogo">
  <template v-if="selected.size" #selection>
    <OperatorBulkBar :count="selected.size" :scope="collection" :items="items('toolbar')" @clear="clear">
      <template #lead="{ size, block }">
        <NuxtSelect v-model="channel" :items="channels" :size="size" :class="block ? 'w-full' : 'min-w-56'" />
      </template>
      <template #price><ReusePrice /></template>
    </OperatorBulkBar>
  </template>
</OperatorPageHeader>
<!-- … o conteúdo … -->
<OperatorBulkBar v-if="selected.size" placement="base" … />
```

- **Ordem fixa**: quantos | o `#lead` (o campo da tela, ex.: o canal) | as ações, na
  ordem dada | ×. Pares de gestos opostos (Pausar/Ativar, Ocultar/Exibir) vão num
  array: viram um `NuxtFieldGroup`, com o **mesmo peso** (todos `outline`). Uma ação só
  pode ser `primary` (a principal, `solid`).
- **Altura**: campo e botão na mesma altura, `md` na mesa e `lg` no toque. O `#lead`
  recebe `size` e `block` (na base o campo ocupa a linha).
- **Painel**: a ação com `panel: "price"` abre um `NuxtPopover` com o slot `#price`;
  `open`/`onUpdateOpen` são da tela. Com as duas barras na tela, abra só o da largura da
  vez (`useScreen().belowLg`), senão abririam os dois.
- **Modo de seleção** (a Fila): `empty` é a instrução com zero marcados; `clear-label`
  dá o nome do × ("Sair da seleção").
- **Esc** limpa (uma escuta, a da mesa), salvo com lista, menu ou diálogo aberto.
- Na tabela, a célula fixada acompanha a cor da linha marcada (na `OperatorTable`, `PINNED_SELECTED_CELL`; o tema não muda).
- Trava: `guardrails.bulkBar.test.ts` (no Gestor, nenhuma barra de lote à mão; toda
  tela com `#selection` tem a barra nos dois lugares).

## Busca da suíte em níveis (`OperatorSuiteSearch`)

Uma busca, uma tecla, três níveis (fase 2, K6; dono, 09/10/2026: "busca em níveis no
canônico"). O botão é o `NuxtDashboardSearchButton` e o painel é o `NuxtDashboardSearch`
oficial (o `Modal` com o `CommandPalette` do Nuxt UI: teclado, grupos e tela cheia no
celular vêm dele). O `OperatorPageHeader` já a traz (`search = true`): toda tela tem o
botão de 22rem do tablet para cima e a lupa na barra de 56px do celular.

Os níveis são os GRUPOS do painel, em ordem fixa (`preserve-group-order`):

1. **Nesta tela** (só onde a tela filtra a própria lista e passa o `v-model` no
   `#search`): "Filtrar o quadro por “maria”" vira o recorte da tela; com a tela já
   filtrada, "Tirar o filtro “maria” do quadro". O alvo sai do `screen-label`, sempre na
   forma "filtrando <o|a|os|as> <nome>": o artigo que a tela escreve decide a contração
   (do/da/dos/das), nunca a terminação do nome. A trava
   `guardrails.suiteSearch.test.ts` reprova rótulo fora da forma.
2. **No app (Gestor)**: o que a suíte achou no app atual.
3. **Na suíte**: o que achou nos outros apps (`GET /api/v1/backstage/search/?q=`,
   projeção `shopman/backstage/projections/suite_search.py`), cada um com o tipo ao lado
   ("Pedidos", "Clientes") e o link profundo para o app de destino.

- **Digitar não mexe na tela**: o recorte entra quando a pessoa escolhe "Filtrar … por";
  Esc fecha sem mudar nada. Aberto com a tela filtrada, o painel já traz o termo.
- O estado da suíte (falta letra, buscando, não respondeu com "Tentar de novo", nada
  achado) é o último item de "Na suíte", para não sumir atrás do recorte da tela.
- Teclas: `/` fora de campo e Ctrl K (⌘K) em qualquer lugar abrem, pela infraestrutura de
  atalhos do kit (`SUITE_SEARCH_SHORTCUTS`); o atalho próprio do `DashboardSearch` fica
  desligado (`shortcut=""`) para não abrir duas vezes. O clique do botão é desta busca
  (o `toggleSearch` do grupo do Dashboard abriria todas as buscas montadas).
- Câmera (onde o navegador lê código): no pé do painel, "Ler um código com a câmera".
- Variantes: `header` (padrão, em todo app e na Central, que desde a fase 2 usa a busca do
  cabeçalho como os outros) e `hotkey` (sem botão na tela: a Venda e as Encomendas do PDV,
  onde o `/` é do campo do produto; só Ctrl K e a lupa abrem a suíte). A barra grande da
  Central (`hero`) saiu com a fase 2.

Contrato em `tests/components/OperatorSuiteSearch.test.ts` e `tests/suiteSearch.test.ts`;
`tests/guardrails.suiteSearch.test.ts` trava que os oito apps e a Central a têm, que o
`#search` do cabeçalho é sempre ela, e uma só, e que ela é o `NuxtDashboardSearch` (sem
`Modal`, `Tabs` ou `CommandPalette` montados à mão).

## Próximo foco (`useNextFocus`)

Toda tela com sequência de blocos (etapas, campos, cartões que se abrem um após o
outro) usa o mesmo mecanismo para deixar a página **sempre posicionada no que se faz
agora**. A tela diz qual é o foco; o mecanismo leva a página até ele.

```ts
// A página nomeia o foco do momento — um estado, não um evento.
const focusKey = computed(() => (customerEditing.value ? "customer" : activeStep.value));
const { reveal } = useNextFocus(focusKey);
```

```html
<!-- Cada bloco candidato se marca com a chave. `scroll-mt-*` declara a folga
     sob o chrome fixo (o scrollIntoView nativo respeita scroll-margin-top). -->
<section data-focus-target="payment" class="scroll-mt-20 outline-none" tabindex="-1">
  <!-- Se a próxima ação é digitar, o controle recebe o foco no lugar do bloco. -->
  <input data-focus-control />
</section>
```

Contrato:

- **Linha de foco** = topo da área visível, abaixo do chrome fixo. Acima, o feito; na
  linha, o agora; abaixo, o depois. Sempre a mesma posição, o olho não procura.
- Quando a chave muda, o bloco vai à linha (`scrollIntoView` nativo, funciona em
  container aninhado) e recebe o foco de teclado: o controle `data-focus-control` se
  houver, senão o próprio bloco (`tabindex=-1`, para o leitor de tela anunciar).
- `reveal(alvo, { align: "center", focus: false })` para o foco fora do fluxo (um
  erro, um item que chegou). Aceita chave, elemento ou função que resolve o elemento.
- O pedido mais novo vence: trocas rápidas não disputam, e o foco automático da
  renderização passa na frente de um `reveal` do mesmo handler.
- Na montagem só rola se o foco estiver fora da área visível (estado restaurado lá
  embaixo). Respeita `prefers-reduced-motion`. Nunca roda no servidor.

## Tem mais abaixo (`<MoreBelow />`)

A outra metade do contrato com a área visível. O próximo foco responde "onde eu devo
estar agora"; esta responde "ainda há coisa que você não viu". As duas convivem, e
devem: com a ação fixa num card e sem a dica, dá para avançar sem nunca ver as opções
que ficaram abaixo da dobra.

```html
<!-- No fim do CONTEÚDO — antes de qualquer card/barra flutuante, que é chrome. -->
<MoreBelow />
```

Contrato:

- Um sentinela de 1px marca o fim do conteúdo; enquanto ele não aparece, a dica existe.
  IntersectionObserver em vez de contas de rolagem, então redimensionamento, teclado
  virtual e conteúdo que cresce funcionam de graça.
- **O fim só conta ACIMA do obstáculo.** O observador encolhe a área pelo que flutua na
  base (`data-focus-obstruction`, o mesmo fato que o próximo foco lê). Sem isso a dica
  some com conteúdo ainda escondido atrás do card.
- **O degradê ENCOSTA no obstáculo; quem recua é o chevron.** A base da dica se apoia
  no topo do que flutua, e a folga de `HINT_GAP` (12px) mora no recuo interno do
  desenho. Enquanto ela morava no posicionamento, a lavagem parava 12px acima do card
  e sobrava uma faixa de conteúdo cru entre os dois — a dica prometia dissolver e
  largava o texto legível justo na borda. A pílula não se mexeu; só o degradê desceu.
- **O chevron LEVA ATÉ O FIM.** Era decorativo e inerte; virou botão por decisão do
  Pablo, porque já parecia tocável e não era — quem tentava não recebia nada, que é
  pior do que não convidar. O destino é o próprio sentinela, alinhado pela borda de
  baixo, e é o `scroll-margin-bottom` dele (igual ao obstáculo) que faz o fim parar
  ACIMA do card em vez de atrás — o mesmo truque do `scroll-margin-top` do próximo
  foco, do outro lado da tela.
- **A dica mora no painel de conteúdo, nunca na barra lateral.** Ela é `fixed` na
  janela, e as bordas laterais vêm do painel do shell (`data-operator-content-panel`,
  no `DashboardPanel` dos três shells do kit), medidas e reacompanhadas quando a barra
  lateral abre ou compacta. Com `inset-x-0`, a 1366, o degradê lavava o pé da barra
  lateral (Avisos, menu do operador) no B.I., no Compras e no Kitchen Sink (10/10/2026).
  Fora de um shell, vale a janela inteira. Trava: `tests/catalog/more-below.spec.ts`.
- **Só o chevron captura o toque.** A faixa teleportada cobre a largura do painel:
  `pointer-events-none` nela, `pointer-events-auto` no botão. O degradê continua
  `aria-hidden` — ele é desenho.
- **O que a impede de se ler como botão gordo é a translucidez, não o tamanho**: fundo
  sólido com sombra vira chip pesado em qualquer medida. Com o fundo a 33% e sem
  sombra, o que sobra é o chevron, e o círculo só o separa do conteúdo — por isso ela
  pôde crescer de 28 para 48, que é o alvo de toque. Sobre o degradê ela rende pouco
  (fundo da mesma cor); trabalha nas bordas e onde há contraste atrás, que é o caso do
  operador.
- **A seta senta sobre chão liso.** A lavagem tem 80px (`HINT_WASH`) e é sólida até 75%
  (`h-[80px] bg-gradient-to-t from-75% to-transparent`, com a cor da superfície): a
  folga de 12px e a pílula de 48px (`HINT_GAP + HINT_PILL`, 60px) ficam sobre a cor
  cheia, e só acima delas o conteúdo dissolve. Com o degradê inteiro (#856), o texto
  atrás do chevron seguia legível (#3589). Pílula e ícone medem em px (`size-[48px]`,
  `size-[24px]`): em rem a pílula dobrava com a fonte a 200% e saía da faixa sólida. É a
  régua da loja (#3582, #3608). O alcance da dica (`HINT_REACH`) é a altura da lavagem,
  e a linha da comanda do PDV para acima dela (`scroll-mb-[80px]`). Trava:
  `tests/components/MoreBelow.test.ts` (`data-more-below-wash`, nos dois modos e nas duas
  cores).
- `prefers-reduced-motion`: a dica fica **parada**, não some — e o toque salta para o
  fim de uma vez, sem deslizar.
- **Nunca por cima de overlay.** Os overlays do Nuxt UI (gaveta, popover, modal) não
  têm z-index e valem pela ordem no DOM; com `z-30` a dica passava por cima do painel de
  filtros aberto no celular. Com qualquer diálogo aberto (`role=dialog` +
  `data-state=open`) ela some, por CSS (`body:has(...)`).

⚠️ O `BottomSheet` do storefront ainda tem a versão antiga inline. Migrá-lo pede um
tom de degradê por superfície (`card`/`muted`) e marcar o rodapé do sheet como
obstáculo; é o próximo consumidor natural.

Tela cujo foco de teclado é todo explícito (o PDV, com o shell capturando dígitos e
letras fora de input) chama `useNextFocus()` sem fonte e usa só o `reveal` — é o caso
de "levar o foco ao campo que resolve" (`PosPaymentWorkspace`: CPF/e-mail da nota,
forma alternativa ao Pix). O que NÃO é próximo foco: o realce de uma listbox seguindo
as setas (`scrollIntoView({ block: "nearest" })` em `PosCartPanel`/`PosCustomerSearch`)
— isso é manter a opção realçada visível dentro da lista, e fica como está.

O storefront tem cópia espelhada (`storefront-nuxt/app/composables/useNextFocus.ts`);
o checkout (`pages/finalizar.vue`) é o primeiro consumidor; o PDV, o segundo; o login
do storefront (`pages/entrar.vue`: telefone, código, nome — um bloco por passo), o terceiro.

## Leitor de código: teclado, câmera nativa e @zxing

São TRÊS primitivas de leitura, com papéis diferentes, e nenhuma faz o trabalho da outra.
Duas vivem aqui no kit; a terceira, por enquanto, vive nos apps.

- **`useCodeScanner`, leitor de TECLADO (cunha HID), no kit.** O leitor de hardware "digita"
  o código depressa e fecha com Enter. O composable escuta na fase de captura da janela,
  reconhece a rajada pelo PREFIXO e pela cadência de máquina, e não deixa o código cair no
  campo com foco; o que era digitação humana volta para o campo, tecla por tecla. A regra
  pura (o que é rajada de leitor, o que é dedo) vive em `app/presentation/codeScan.ts`,
  testada em `tests/codeScan.test.ts`. O formato (prefixo, padrão e teto) é parâmetro de
  quem chama. Código sem prefixo nosso (código de barras, etiqueta da balança) declara
  `prefix: { digits: 8 }`: a rajada se reconhece pelos dígitos seguidos, e fecha também no
  silêncio, para o leitor configurado sem Enter. Quem tem prefixo ouve antes de quem não tem,
  e nada se guarda entre uma rajada e outra. É a primitiva canônica do kit.
  Consumidores: a conferência de volumes do despacho, em
  `orders-nuxt/app/composables/useVolumeCheck.ts`, e a grade da venda no PDV, em
  `pos-nuxt/app/components/PosProductGrid.vue`.
- **`useBarcodeScanner`, leitor de CÂMERA nativo, no kit.** Usa a `BarcodeDetector` do
  navegador (Chrome/Android). Onde ela não existe, o composable diz que a câmera não lê e a
  tela segue pelo gesto manual. Consumidor: o cadastro de produto do Gestor, em
  `orders-nuxt/app/components/CatalogProductCreatePanel.vue`.
- **`useZxingScanner`, leitor de CÂMERA `@zxing`, nos apps.** Existe porque a
  `BarcodeDetector` não cobre iOS/Safari, e é um composable local de `purchase-nuxt` e
  `production-nuxt`, ainda duplicado entre os dois. O nome diz o motor (`@zxing`) para não
  colidir com a primitiva de teclado do kit. Detalhe e condição de migração na seção abaixo.

A escolha é do ato, não do dispositivo: a cunha lê crachá, QR de conferência e etiqueta
impressa em segundos; a câmera lê o que não passou por um leitor de hardware.

### A câmera `@zxing` dos apps (decisão do dono, 14/10/2026)

`purchase-nuxt` e `production-nuxt` mantêm hoje, cada um, um composable local
`useZxingScanner`, leitor de CÂMERA por `@zxing/browser` (funciona em iOS/Safari, onde a
`BarcodeDetector` não existe): `purchase-nuxt/app/composables/useZxingScanner.ts`, usado por
`CodeScannerSheet.vue` no recebimento, e
`production-nuxt/app/composables/useZxingScanner.ts`, usado por `LotLabelScanner.vue` na
etiqueta de lote.

É a mesma câmera `@zxing` duplicada em dois apps. Decisão do dono (14/10/2026): a duplicata
FICA, documentada, enquanto a primitiva nativa não cobrir iOS/Safari. Quando
`useBarcodeScanner` cobrir o parque, incluindo iOS/Safari, os dois `useZxingScanner` migram
para cá e as cópias morrem. Até lá, comportamento inalterado; a primitiva de teclado não é
substituta deles, e nenhum leitor de câmera foi movido.

## Clique nunca inerte (`usePendingAction`)

Regra da casa: "cliquei e não aconteceu nada" não pode existir. Todo botão que dispara
uma ação assíncrona (`$fetch`, fila de pedidos, navegação que carrega rota) diz que
está em andamento do toque até a resposta.

```ts
const { run: bulkConfirm, pending: bulkConfirming } = usePendingAction(async () => {
  await confirmMany(targets);
});
// Por linha: remover A não trava B.
const { run: removeLine, isPending: removing } = usePendingAction(removeLineNow, { key: (line) => line.sku });
```

```html
<button :disabled="bulkConfirming" :aria-busy="bulkConfirming || undefined" @click="bulkConfirm">
  <Icon :name="bulkConfirming ? 'line-md:loading-loop' : 'lucide:check'" aria-hidden="true" /> Aceitar
</button>
```

Contrato:

- **Pendente do toque até a promessa assentar**, com sucesso ou erro. O botão mostra
  (`aria-busy` + spinner) e fica desabilitado **só durante** o pendente; nunca nasce
  desabilitado "até ficar pronto".
- **Toque repetido enquanto pende é ignorado**, não enfileira uma segunda ação. Com
  `key`, a trava é por chave.
- **O erro sobe para quem chamou.** O composable não engole nem avisa: o aviso de
  erro continua sendo da ação.
- **Spinner empacotado**: `line-md:loading-loop` (coleção instalada na layer, #1316).
  Ícone buscado pela rede no meio do gesto é a mesma inércia por outro caminho.
- **Na raiz, o botão da suíte já cumpre isso sozinho** (DEV-2026-094). O plugin
  `app/plugins/buttonPendingByDefault.ts` liga o `loadingAuto` do Nuxt UI em todo
  `NuxtButton` (e no `OperatorButton`, que o embrulha): o clique que **devolve** a
  promessa (`@click="save"`, `@click="save(linha)"`) gira e trava até ela assentar.
  `usePendingAction` continua sendo o caminho para pendente por chave (linha A não
  trava a B), para o estado que outra peça da tela precisa ler e para o `<button>`
  nativo. Desligar o automático (`:loading-auto="false"`) só com motivo, na lista da
  trava.
- **Item de menu também responde**: o item do `NuxtDropdownMenu` é dado, não botão, e
  o `onSelect` não passa pelo `loadingAuto`. A ação assíncrona declara os três sinais
  no mesmo item: `loading` e `disabled` ligados ao estado do pendente e
  `event.preventDefault()` no handler (o menu não fecha antes de a pessoa saber que o
  gesto pegou). A trava `tests/guardrails.pendingAction.menuSelect.test.ts` reprova
  item novo sem os três; a lista do que já existia só encolhe.
- **Navegação também responde no toque**: o `OperatorLoadingFeedback` (montado pelo
  `OperatorAppRoot`) começa a espera no `page:loading:start`, antes do middleware, com
  uma barra de rota indeterminada no topo (só `transform`, sem fade: o compositor a
  mantém andando mesmo com a thread presa), e marca o link tocado (`aria-busy` +
  `data-navigation-pending`, esmaecido por um estilo global do próprio componente). O atalho que abre
  outro app (origem diferente) ganha a marca, a barra e o modal no toque: no PWA não
  há barra do navegador para dizer que a página está vindo.
- **Pinta antes de trabalhar**: `app/plugins/navigationPaintsFirst.client.ts` faz a
  troca de página esperar um quadro pintado (teto de 50 ms). Sem isso, a montagem da
  tela nova prendia a thread (~380 ms medidos no Compras) e nenhum sinal chegava à tela.
- A trava `tests/guardrails.pendingAction.test.ts` varre a layer e os apps de operador
  do `registry.json`: botão com `@click` numa função `async` do próprio componente
  precisa declarar o pendente (`:loading`, `:aria-busy` ou `:disabled` no mesmo
  elemento), a não ser o botão da suíte que devolve a promessa. Botão da suíte cujo
  handler **joga a promessa fora** (`@click="a(); save()"`) reprova sem lista: o
  automático não a veria. A lista do que já existia zerou em 25/11/2026 e **só
  encolhe**: item novo reprova.

A loja tem cópia espelhada (`storefront-nuxt/app/composables/usePendingAction.ts`), o
mesmo automático no `UiButton` (o clique que devolve promessa gira e trava), a mesma
barra de rota e o mesmo link marcado e,
além dela, o **toque antes da hidratação** (`storefront-nuxt/app/utils/earlyTap.ts`):
o "Adicionar" nasce ativo no HTML do servidor, um script inline no `<head>` guarda o
toque que chega antes do app e o mostra girando, e o componente o executa uma vez ao
montar.

## Diálogo de motivo (`OperatorReasonDialog`)

O gesto destrutivo que o cliente vai ler (cancelar, recusar) pergunta o motivo, diz a
consequência e confirma num diálogo só. Consumidores: o cancelar da encomenda no PDV
(`PosPreorderCancelDialog`), o recusar/cancelar do Gestor (`OrderReasonDialog`), a
ouvidoria resolvida do Gestor e o recusar anúncio do Marketing.

```html
<OperatorReasonDialog
  :open="open" title="Cancelar pedido" :description="consequence"
  confirm-label="Confirmar" :keyed-reasons="cancel_reasons" :busy="busy"
  @update:open="open = $event" @confirm="({ key, reason }) => cancelOrder(key, reason)" />
```

Contrato:

- **A consequência é obrigatória** (`description`): reembolso, para onde vai o motivo.
- **Motivo da lista** (`keyedReasons`): a lista única do backend, a MESMA para recusar e
  cancelar (dono, 07/11/2026). Escolher é obrigatório, a tela mostra a frase que o
  cliente lê, e o texto livre é a observação interna (`{ key, reason }`).
- **Texto livre** (sem lista): o motivo escrito; `required` exige texto para confirmar.
- **Fechar com texto digitado pergunta dentro do diálogo**, nunca por
  `window.confirm`. Ocupado (`busy`), o diálogo não fecha nem confirma de novo.
- A autorização do gerente fica **fora**: o `OperatorManagerAuth` sobe por cima, e o
  motivo digitado continua embaixo.
- **O que decide o gesto fica sempre à vista** (WP-G06): o confirmar, o Voltar, a linha
  do que falta, a pergunta de descarte e a falha moram no rodapé do `NuxtModal`, que não
  rola. O corpo (motivos, frase do cliente, observação) é o que rola. Com oito motivos
  em 850 px de altura o confirmar ficava cortado na base.
- **A falha aparece dentro do diálogo** (`error`): o toast e o cartão de quem chamou
  ficam atrás dele. `errorField` (`key` ou `reason`) marca o campo que a falha aponta,
  no dialeto `{detail, field, errors}`. Quem chama limpa o `error` ao tentar de novo.
- **`blocked`**: a frase de por que ainda não dá para confirmar quando o motivo não é o
  que falta (quem chama ainda lê o que o gesto faz). O confirmar apaga e a linha ao lado
  dele diz a frase; "Escolha um motivo para confirmar." vem antes.
- **`#summary`**: sobre o quê é o gesto e o que ele faz (qual pedido, o destino do
  dinheiro), no topo do corpo, antes da pergunta do motivo. No celular a `description`
  do cabeçalho passa por baixo do X quando é longa: frase longa vai aqui.
- Peças do Nuxt UI, nada do app hospedeiro: `NuxtModal`, `NuxtRadioGroup`,
  `NuxtFormField` com `NuxtTextarea`, `NuxtAlert` e `NuxtButton`.

## Pergunta antes de descartar (`useConfirm`)

Descartar o que o operador digitou e não salvou pergunta antes, no diálogo da casa,
nunca no `window.confirm` do navegador (fonte do sistema, "OK"/"Cancelar" que não dizem
o ato, e no app instalado uma caixa estranha sobre a tela).

```ts
const confirmDiscard = useConfirm();

async function closePrice() {
  if (dirty.value && !(await confirmDiscard({
    title: "Descartar o preço digitado?",
    description: "O novo preço não foi salvo. O produto continua com o preço atual.",
  }))) return false;
  editing.value = null;
  return true;
}

// Guarda de rota: o Vue Router 4 espera a Promise (false = fica na tela).
onBeforeRouteLeave(() => !dirty.value || confirmDiscard({
  title: "Sair sem salvar as alterações do catálogo?",
  description: "O que você alterou e ainda não salvou se perde. O que já foi salvo continua salvo.",
  confirmLabel: "Descartar e sair",
}));
```

Contrato:

- **Nada a montar.** O `<OperatorConfirmDialog>` vive dentro do `OperatorPwaRuntime`, que
  todo app de operador já monta; o app só chama `useConfirm()`.
- **`title` é a pergunta com o ato** ("Descartar o motivo digitado?", "Sair sem salvar…?").
  **`description` é obrigatória e diz o que se perde** (e, quando ajuda, o que fica: "O
  que já foi salvo continua salvo"). Régua da copy: `docs/reference/omotenashi-copy.md`.
- **Dois botões, com o nome do ato.** O destrutivo: `confirmLabel`, padrão "Descartar"
  ("Descartar e sair", "Descartar e trocar" quando o gesto continua). O que fica:
  `cancelLabel`, padrão "Continuar editando" ("Continuar escrevendo" para um motivo, o
  mesmo par do `OperatorReasonDialog`; "Continuar revisando" numa revisão).
- **O tom diz o que o ato é (`tone`).** `"danger"` é o padrão: botão vermelho, para
  descartar ou perder. `"primary"` é o ato normal que só merece confirmação (mudar a
  encomenda de dia, enviar): botão da cor da casa, e aí `confirmLabel` e `cancelLabel`
  são obrigatórios no tipo, porque os padrões falam de perda. Vermelho num ato normal é
  rótulo que mente. Consumidor: o arrastar de dia das Encomendas do PDV
  (`usePosPreorderMove`: "Mudar para qui, 01/10" / "Manter a data").
- **Ficar é o padrão seguro.** O foco nasce em "Continuar editando"; Esc responde ficar;
  toque fora não responde nada (é `AlertDialog`). Só o botão destrutivo descarta.
- **O sim que troca a tela leva o foco adiante (`returnFocusOnConfirm: false`).** Ao fechar,
  a caixa devolve o foco a quem o tinha na abertura. Quando o sim troca a tela, esse
  elemento está de saída e o foco morreria no `body`; com `returnFocusOnConfirm: false` o
  sim não devolve o foco a ninguém, e quem pediu o leva ao gesto que segue quando ele
  aparecer. O não devolve sempre. Consumidor: a "Nova encomenda" do PDV (`openNewOrder`),
  que leva o foco a "Identificar cliente" (#2824).
- **Uma pergunta por vez.** Com uma aberta, a seguinte responde `false` sem abrir: dois
  gatilhos do mesmo gesto (o Esc do campo e o Esc do popover) não empilham caixas.
- **Abre sobre o diálogo do app.** O kit faz `dedupe` do `reka-ui` (`nuxt.config.ts`), para
  que a pergunta e o `NuxtModal` do app dividam a mesma pilha de camadas: o toque dentro
  da pergunta não fecha o diálogo de baixo.
- **A função que só espera a pergunta não é clique inerte.** A trava do "Clique nunca
  inerte" reconhece o `async function` cujos `await` são todos o `useConfirm` (o toque
  abre o diálogo no mesmo instante); a que espera rede depois da pergunta continua
  precisando declarar o pendente.
- ⚠️ **O `beforeunload` continua nativo.** Fechar a aba ou recarregar não deixa página
  nenhuma desenhar a própria caixa; ali o gesto possível segue sendo
  `event.preventDefault()`.
- A trava `tests/guardrails.nativeConfirm.test.ts` varre `app/` de todas as superfícies
  Nuxt e da layer e reprova `window.confirm(` (e o `confirm(` solto). O que ainda existe
  está declarado com motivo numa lista que **só encolhe** (hoje: dois pontos da Produção).

## Casco de cadastro (`OperatorFormShell` + `useDirtyForm`)

O mesmo casco em Compras, Produção e Gestor: a entidade e a condução mudam, o casco
não. Ele nasceu no painel do Gestor (`CatalogProductCreatePanel`, #1786) e reúne o que
todo cadastro precisa e que antes cada tela escrevia por conta própria.

```vue
<OperatorFormShell
  :open="open"
  title="Novo produto"
  description="Cria um produto do zero."
  :dirty="dirty"
  :dirty-count="changedKeys.length"
  :busy="busy"
  save-label="Criar produto"
  :save-disabled="!valid"
  save-disabled-reason="Informe o código e o nome para salvar."
  :active-section="activeSection"
  :save-attrs="{ 'data-testid': 'create-submit' }"
  @update:open="open = $event"
  @save="submit"
>
  <template #actions><!-- ações contextuais do cabeçalho (ex.: "Arquivar") --></template>
  <template #lead><!-- ação extra antes do descarte (ex.: "Trocar intenção") --></template>

  <OperatorFormSection section-key="identity" title="Identificação">
    <NuxtFormField label="SKU" required>
      <NuxtInput v-model="form.sku" data-focus-control />
    </NuxtFormField>
  </OperatorFormSection>

  <OperatorFormSection section-key="price" title="Preço" description="Quanto custa.">
    <NuxtFormField label="Preço (R$)"><NuxtInput v-model="form.priceText" /></NuxtFormField>
  </OperatorFormSection>
</OperatorFormShell>
```

```ts
const { dirty, changedKeys, capture } = useDirtyForm(() => ({
  ...form, intent: intent.value, accepted: [...accepted.value],
}));
// Ao abrir (ou limpar) o cadastro, tira o retrato do que está em tela:
capture();
```

Contrato:

- **O casco é a gaveta lateral.** `OperatorFormShell` desenha o `NuxtSlideover`
  em largura de formulário (`wide`, `sm:max-w-2xl`, tela inteira no celular), com
  `size="standard"` (`sm:max-w-lg`) para gestos curtos como uma duplicação de dois
  campos. Título, descrição, corpo com o slot padrão e barra de ação vêm juntos. Quem chama
  continua dono do formulário e do salvamento: o casco só conduz.
- **Ações contextuais continuam no cabeçalho.** O slot `actions` é encaminhado ao
  cabeçalho da gaveta para gestos sobre o registro inteiro, como arquivar e abrir o
  histórico. Salvar e descartar continuam exclusivamente na barra da base.
- **Seções com nome.** Cada `OperatorFormSection` é um bloco `data-focus-target` com
  `tabindex="-1"`; o título e a descrição são opcionais, e quem chama decide o chrome
  (um `NuxtCard` em volta, ou os campos direto na superfície do painel). O controle que
  deve receber o foco de teclado se marca com `data-focus-control`.
- **Linhas de campos pelo significado.** `OperatorFieldRow` recebe `priority="value"`,
  `priority="context"` ou `priority="balanced"`. O consumidor declara qual lado precisa
  de leitura, não frações ou larguras. Os slots `value` e `context` dividem a primeira
  linha; `detail` abre uma linha inteira quando uma escolha revela outro campo. Abaixo de
  360 px os campos empilham. Assim, conteúdo condicional nunca é espremido numa coluna.
- **Próximo foco por seção.** `active-section` é a chave do momento; quando ela muda, a
  página vai à seção (`useNextFocus`) e foca o controle marcado, ou a própria seção. O
  casco também expõe `reveal(alvo, opções)` para o foco fora do fluxo.
- **Estado sujo com aviso.** `dirty` liga o aviso (`dirtyCountLabel`) e arma a pergunta
  do descarte. O `useDirtyForm` compara o formulário de agora com o retrato tirado em
  `capture()`: o retrato é uma cópia, e o que muda desde a abertura é "não salvo".
- **Barra de ação na base.** Abaixo de `lg` é o `OperatorActionBar` da suíte (principal
  é salvar, secundária é descartar, o motivo escrito quando não pode, e o aviso do que
  não foi salvo na linha de contexto). Na mesa a mesma ação vira a linha do rodapé, com
  o aviso ou o motivo à esquerda. O slot `lead` recebe uma ação extra antes do descarte.
- **A pergunta antes de descartar é da casa.** Com `dirty`, fechar (o X, o Esc ou o
  descartar) chama `useConfirm` com `FORM_DISCARD_COPY` ("Descartar o que você
  preencheu?" / "Continuar preenchendo"); sem alteração, fecha direto. O
  `confirmDiscard` troca a pergunta quando o cadastro tem nome próprio. Nada de
  `window.confirm`.
- **Nada de salvar no escuro.** `save-disabled` com `save-disabled-reason` diz o que
  falta ("Informe o código e o nome para salvar."); o botão continua no lugar.
- Consumidores: criar/duplicar e editar produto no Gestor
  (`CatalogProductCreatePanel.vue` e `CatalogProductPanel.vue`). O próximo é a criação
  de receita da Produção (`recipes/new`), quando a porta Manual virar o formulário
  canônico.
- Testes: `tests/formShell.test.ts` (a conta pura), `tests/composables/useDirtyForm.test.ts`
  e `tests/components/OperatorFormShell.test.ts` (DOM, foco e a caixa da casa).

## Filtro universal (`FilterBar` + `useRouteFilters`)

> Nas telas migradas da fase 2 o recorte de lista é o `OperatorFilterPanel` (acima, em
> "Peças de tela"). O `FilterBar` segue para intervalos e para os apps ainda não migrados.

Uma barra só para recortar qualquer lista, a do plano SUITE-UX ("Filtrar"). Os 3 a 6
recortes mais usados podem continuar como `UiFilterChip` com contagem na linha; o resto
entra pelo "+ Filtro". Consumidores: Histórico e Catálogo do Gestor, Encomendas do PDV.

```html
<FilterBar v-model="filters" :dimensions="dimensions" touch />
```

```ts
const dimensions = computed<FilterDimension[]>(() => [
  { id: "payment", label: "Pagamento", type: "multi-select", options: [{ value: "pix", label: "Pix", count: 12 }] },
  { id: "customer", label: "Cliente", type: "text", options: [], placeholder: "Nome ou telefone" },
  { id: "total", label: "Total", type: "number-range", options: [], formatValue: (q) => brl(q) },
  { id: "closed", label: "Fechado em", type: "date-range", options: [] },
]);
const filters = useRouteFilters(dimensions, { resetKeys: ["page"] });
```

- **Dois passos no mesmo popover**: "+ Filtro" lista os campos; escolher um abre os
  valores dele, com "‹ voltar". Nada de modal: o operador não perde a lista de vista.
- **Campo de lista** (`multi-select`, `single-select`, `boolean`): marca valores; multi
  fica aberto para marcar vários de uma vez. `count` aparece à direita de cada valor.
  A partir de 8 opções (`SEARCH_THRESHOLD`) aparece a busca, sem acento e sem caixa;
  `searchable` força ligar ou desligar.
- **Campo digitado** (`text`, `number-range`, `date-range`): o valor (ou De/Até, qualquer
  lado aberto) e "Aplicar". Valor vazio remove o recorte.
- **Chip** por campo aplicado: "Pagamento: Pix, Cartão", "Total: até R$ 50,00",
  "Fechado em: 01/10 a 03/10". Tocar no chip reabre a edição daquele campo; o × remove;
  "Limpar filtros" tira todos.
- **Celular** (abaixo de `sm`): a linha de chips rola na horizontal e o popover vira
  painel de baixo com fundo escurecido e botão "Pronto".
- **Valor**: `ActiveFilters = Record<id, string[]>`. Lista guarda os valores; texto,
  `[texto]`; intervalo, `[de, até]`. A barra não interpreta nada: quem filtra é o app
  (ou o servidor).
- **URL**: uma chave por campo, com o `id`. Lista → `?payment=pix,card` (valor de opção
  não leva vírgula); texto → `?customer=maria`; intervalo → `?total=1000..5000`,
  `?closed=2026-10-01..` (lado aberto vazio). `filtersFromQuery` descarta valor
  malformado em vez de virar filtro que não casa nada, e NÃO confere opção contra
  `options` (elas podem chegar depois, do servidor). `useRouteFilters` troca só as
  chaves dos campos (período, busca e aba ficam), por `router.replace`, e apaga as
  `resetKeys` a cada troca.
- **Contagem por valor** é do servidor quando a lista é paginada: conte cada recorte com
  os OUTROS aplicados e o próprio solto (marcar Pix não zera Cartão). Referência:
  `shopman/backstage/projections/order_history.py`.
- Testes: `tests/filterBar.test.ts`, `tests/filterBarUrl.test.ts` (ida e volta da URL,
  vários campos e valores) e `tests/components/FilterBar.test.ts` (DOM).

## Primitivos de escolha (`UiCheckbox`, `UiRadioGroup`/`UiRadio`, `UiSelect`)

Até 18/09/2026 **todo** checkbox e **todo** rádio das nove superfícies era o controle
nativo do browser com uma tinta do Tailwind por cima (`size-4 rounded border-border`,
às vezes um `accent-color`): o desenho vinha do sistema operacional, mudava de dispositivo
para dispositivo no meio do desenho da casa, e não tinha estado **indeterminado** — que é
o que falta para um "marcar todos" honesto. O select com busca existia UMA vez,
escondido no Compras como `MaterialPicker`.

Agora os três vivem aqui, com nome global `Ui<Nome>`, e o `MaterialPicker` foi
**promovido** (não reescrito) a `UiSelect`.

```html
<UiCheckbox v-model="birthday" label="Aniversariantes de hoje"
            description="Só quem tem data cadastrada." />

<!-- "marcar todos" honesto: `mixed` quando só parte das linhas está marcada -->
<UiCheckbox :model-value="allSelected" :indeterminate="someSelected && !allSelected"
            aria-label="Selecionar todos" @update:model-value="toggleAll" />

<UiRadioGroup v-model="useSaved" label="Para quem">
  <UiRadio :value="true" label="O público da campanha" description="…" />
  <UiRadio :value="false" label="Escolher agora" variant="inline" />
</UiRadioGroup>
<!-- ou, sem escrever um filho por item -->
<UiRadioGroup v-model="format" :options="formatOptions" label="Formato" />

<UiSelect :options="templateOptions" :model-value="current"
          labelled-by="rotulo-do-campo" placeholder="Sem modelo"
          @update:model-value="choose" />
```

Contrato:

- **Alvo de toque de 32 px pelo token** (altura `md`, decisão do dono de 09/10/2026) (`min-h-control`/`h-control`/`size-control`),
  nunca literal. `UiCheckbox` sem rótulo vira um quadrado de 32 px; com rótulo, a linha
  inteira é o alvo. Quem atende balcão está com uma mão só e o celular na outra.
- **ARIA de verdade, não `<input>` pintado**: `role="checkbox"` com
  `aria-checked="true|false|mixed"`, `role="radiogroup"`/`role="radio"`,
  `aria-haspopup="listbox"` + `role="listbox"` + `aria-activedescendant`.
- **Uma parada de tabulação por grupo de rádio** (a escolhida, ou a primeira
  utilizável). A seta anda, pula opção desabilitada e dá a volta; Home/End vão às
  pontas. Sem isso o Tab passearia por cada opção, que é o erro clássico.
- **Foco por `outline`, não por `ring`.** Anel de foco feito de `box-shadow` some no
  modo de alto contraste do sistema, e quem depende dele fica sem foco visível.
- **Clicar num checkbox indeterminado MARCA tudo.** Sair de "alguns" para "nenhum"
  desfaria o que o operador já escolheu; ele clica o mestre para alcançar o todo.

Do `UiSelect`, três coisas que valem a leitura:

- **Limiar de busca: `SEARCH_THRESHOLD = 12`** (`app/presentation/choice.ts`). Acima
  dele a lista ganha campo de busca; abaixo, degrada para lista simples. O número é
  medido, não chutado: o maior vocabulário FIXO da casa tem 10 itens (`ROLE_OPTIONS` do
  Produção, filtro de desfecho do Histórico), e busca em cima de dez opções escritas no
  código é obstáculo; do outro lado estão as listas reclamadas — os modelos aprovados
  da Meta, os 41 exemplos do Explorar no B.I., os 56 insumos do Compras. O app pode
  forçar (`:searchable="true|false"`) ou mover o limiar (`:search-threshold`).
- **A busca ignora acento** e casa por rótulo, detalhe (`hint`) e palavras-chave
  invisíveis (`keywords` — o `ns` do fluxo, o SKU da etiqueta), com termos soltos em
  qualquer ordem. A contagem vai para uma região viva (`role="status"`).
- ⚠️ **Nunca envolva o `UiSelect` num `<label>`.** Um `<label>` sem `for` adota o botão
  que abre e reencaminha para ele todo clique que caia em parte não interativa —
  inclusive o véu de fechar. O painel fechava e reabria no mesmo gesto. Rotule com um
  `<span id>` e passe `labelledBy`. Isto é memória de um defeito pago no recebimento do
  Compras; o teste que a prende vive em `tests/components/UiChoicePrimitives.test.ts`.

O select nativo foi removido e o `UiSelect` saiu do conjunto (dono, 08/10/2026):
escolha nova é `NuxtSelect` ou `NuxtSelectMenu`. Ver "Conjunto mínimo da suíte",
acima.

### `UiToggleChip` — escolha múltipla desenhada como pílula

```html
<UiToggleChip v-model="semGluten" label="Sem glúten" />

<!-- com ícone e estado ao lado do nome, via slot -->
<UiToggleChip
  :model-value="platforms.includes('whatsapp')"
  @update:model-value="togglePlatform('whatsapp')"
>
  <Icon name="lucide:message-circle" class="size-3.5" />
  WhatsApp <span class="text-xs">· limitada</span>
</UiToggleChip>
```

⚠️ **Não é apelido do `UiCheckbox` e não é o `UiFilterChip`.** As três se parecem e
fazem trabalhos diferentes:

| Peça | Ofício | Como acende |
|---|---|---|
| `UiCheckbox` | marcar item numa lista vertical | quadrado que enche de `primary` |
| `UiToggleChip` | marcar item onde cabem vários na linha | contorno `primary` + tint |
| `UiFilterChip` | **filtrar** uma lista (chrome, sem valor de formulário) | `bg-primary` sólido |

O chip é `role="checkbox"` com `aria-checked`, como o `UiCheckbox` — escolher plataforma
é marcar item, não apertar um botão que fica apertado. Um grupo de chips mora dentro de
um `<fieldset>` com `<legend>` ou de um `role="group"` com nome.

**Não há degrau denso, e é de propósito.** A altura é a do token (`min-h-control`, 32 px,
a altura `md` de campos e botões em todos os apps, decisão do dono de 09/10/2026), e o
`h-9` escrito à mão é justamente a dívida que a cópia do Marketing carregava:
`kitOwnership.guardrails.test.ts` recusa altura literal em primitivo. Grade que não cabe
na altura do token não vira exceção aqui: ela **reflui**. Os sete dias da semana do
Marketing eram o caso difícil e viraram quatro colunas no celular, sete a partir do `sm`.

### ⚠️ `aria-pressed` não é sinal de chip — e quase nunca é

Ao procurar consumidores para este primitivo, varri as 30 ocorrências de `aria-pressed`
nas superfícies de operador esperando encontrar chips escritos à mão. **Nenhuma era.** O
que existe, medido:

- **~17 são escolha EXCLUSIVA** vestida de `aria-pressed` — modo do numpad, tipo de
  entrega, modo de venda, coleção de pagamento, data (hoje/amanhã), paginação, filtro de
  tipo, aba de modo. São controles segmentados: o leitor de tela diz *"pressionado"* onde
  a pessoa está **escolhendo um entre N**. Pedem um `UiSegmentedControl` ou um
  `UiRadioGroup` com variante inline — nenhum dos dois existe hoje, e o conserto atravessa
  três apps. **É WP próprio, não conversão de passagem.**
- **~6 são seleção de LINHA ou CARTÃO** (comanda em lote, pedidos): o alvo é a linha
  inteira, não uma pílula. Alguns pedem `UiCheckbox`; chip não serve.
- **2 são botão booleano solto** (desconto ligado, dividir conta ativo): não estão num
  grupo de escolha.
- **1 parecia chip e não é**: as cédulas e moedas do troco no PDV. A forma É a informação
  — cédula retangular, moeda redonda — e o marcado é um **anel**, não um tom, "porque sob
  a luz do balcão dois tons da mesma cor viram um só". Converter apagaria três decisões
  deliberadas.

Moral: `aria-pressed` num `<button>` é o que se escreve quando não há primitivo, seja
qual for o gesto. **Contar ocorrências superestima o trabalho**; ler uma a uma é o que
diz o que existe.

`tests/kitOwnership.guardrails.test.ts` recusa que qualquer app volte a ter cópia
própria de `Ui/Checkbox.vue`, `Ui/Radio.vue`, `Ui/RadioGroup.vue`, `Ui/Select.vue`,
`Ui/ToggleChip.vue` ou um `MaterialPicker` — duas implementações vivas é como uma garantia se perde em silêncio.
`tests/guardrails.a11y.test.ts` varre as nove superfícies e recusa botão de ícone puro
sem nome acessível (a peça canônica é o `UiIconButton`, que EXIGE `label`).

O inventário do que ainda falta converter, app por app, está em
[`docs/primitivos-de-escolha-inventario.md`](docs/primitivos-de-escolha-inventario.md).

## Datas: dois controles, e só dois (`OperatorDayPicker`, `OperatorPeriodPicker`)

Decisão do dono (02/10/2026): todo controle de data das superfícies de operador é de um
destes dois tipos. A aritmética que eles dividem (datas LOCAIS, nunca `toISOString`, que é
UTC e virava o dia depois das 21h) mora em `app/presentation/dates.ts`, pura e testada em
`tests/dates.test.ts`; os componentes em `tests/components/OperatorDatePickers.test.ts`.

### Tipo 1: "Escolha rápida de dia" (`OperatorDayPicker`)

Passo de wizard e campo de formulário (PDV agendar e reagendar; Compras recebimento).

```html
<OperatorDayPicker v-model="date" :today="storeToday" :min="storeToday"
                   :max="maxDate" :available-dates="openDates" label="Dia da retirada" />
```

- **Quatro botões**, com piso na altura `md` (`min-h-control`, 32 px); um toque escolhe:
  `Hoje / Qui 01/10`, `Amanhã / Sex 02/10`, `<dia da semana por extenso> / 03/10` e
  `Outra data`.
- O terceiro é a **próxima data depois de amanhã que o contexto permite**: pula dia
  fechado (`availableDates`) e respeita `min`/`max`.
- Hoje e amanhã **aparecem sempre**; se o contexto não deixa, ficam apagados com o
  motivo curto no próprio botão (`fechado`, `fora do prazo`, `indisponível`).
- `availableDates` é a lista de dias em que a casa abre. Dia dentro da lista que não
  está nela é fechado; depois da última data, quem decide é o servidor.
- **Outra data** mostra logo abaixo o campo canônico de data (`UiDateField`, com
  `min`/`max`): os segmentos dia/mês/ano e o calendário do Nuxt UI no gatilho do
  campo. Nunca o seletor nativo. Dia fechado escolhido ali é recusado com a frase do
  motivo. A data escolhida por lá vira a legenda do botão.
- `today` é o hoje da LOJA (vem do servidor), não o do dispositivo.
- ARIA: `role="radiogroup"` + `role="radio"`/`aria-checked`, uma parada de tabulação,
  setas andam entre as opções.

### Tipo 2: "Período" (`OperatorPeriodPicker`)

Quadros e análise (B.I., Encomendas, Produção, KDS, Gestor). O desenho é o do B.I.
(promovido de `BiTopBar.vue`): UM botão que DIZ a janela ativa, os chips e o personalizado
no popover dele. Acrescido de ‹ › e de "Voltar para hoje". É o controle universal de
período: o popover tem até quatro grupos, sempre nesta ordem, e cada consumidor liga os
que fazem sentido para ele.

| Grupo | Chips (chave) | O que é |
|---|---|---|
| Período | Dia, Semana, Mês, Ano (`day`, `week`, `month`, `year`) | o período do calendário que contém a âncora; Ontem, Mês passado etc. são ‹ a partir dele |
| Próximos | 7D, 14D, 28D (`next7d`, `next14d`, `next28d`) | os N dias começando hoje (quem trabalha com o que está por vir) |
| Últimos | 7D, 28D, 3M, 6M, 1A, 5A, Máx (`7d` … `max`) | os N dias terminando hoje |
| Personalizado | De/Até (`custom`) | o intervalo escolhido; `max-span-days` recusa o que passa do teto do servidor |

**Os campos de data do popover são os canônicos** (decisão do dono, não se reabre):
De e Até são dois `UiDateField`, um por linha, com o `min`/`max` do consumidor; sem
personalizado, "Ir para o dia" é um `UiDateField`. Nunca `type="date"`, nem pelo
`NuxtInput`: a trava `kitOwnership.guardrails.test.ts` varre o kit e os apps atrás de
`input`, `NuxtInput`, `UInput` e `UiInput` com tipo temporal, literal ou no `:type`.
Por que dois `UiDateField` e não o `UiDateRangeField`: o intervalo oferece "Sem início"
e "Sem fim", e o período precisa das duas pontas; o motivo de recusa (`max-span-days`,
fora de `min`/`max`) aparece num `NuxtAlert` sob os campos depois que as duas datas
existem. Os chips são `NuxtTabs` com `activation-mode="manual"`: o popover põe o foco
no primeiro chip ao abrir, e no modo automático esse foco escolhia "Dia" e fechava o
popover de quem estava em 28D. O nome por extenso do chip ("Próximos 7 dias") vai
escrito para o leitor de tela no conteúdo do gatilho, porque o `NuxtTabs` não repassa
atributo do item.

```html
<!-- B.I.: todo o passado, personalizado, calendário até hoje -->
<OperatorPeriodPicker v-model="selection" :presets="PAST_PERIOD_PRESETS"
                      custom :max="today" :epoch="DATA_EPOCH" label="Período de análise" />
<!-- Encomendas: o calendário, os próximos e os últimos dias, personalizado até 62 dias -->
<OperatorPeriodPicker v-model="period" :presets="PREORDERS_PERIOD_PRESETS" custom
                      :max-span-days="62" label="Período das encomendas" />
<!-- Produção e KDS: só ['day'] -->
```

- **O consumidor declara as granularidades** (`presets`, chaves de `PERIOD_PRESETS`) e se
  aceita `custom`. Sem personalizado, o popover oferece "Ir para o dia".
- **O período mora na URL** (plano SUITE-UX): `periodFromQuery(route.query, { presets,
  custom, fallback })` e `periodToQuery(seleção, fallback)` usam as chaves `period`, `from`
  e `to`; o padrão do consumidor não ocupa a URL, e valor ilegível cai no padrão. O B.I.
  usa assim (`useBiWindow`, e as abas levam a query); as Encomendas mantêm o vocabulário
  próprio (`mode`, `date`, `to`) por causa dos favoritos de kiosk já gravados.
- **O hoje da loja**: `todayIso(agora, STORE_TIME_ZONE)` dá o dia de Londrina
  (`America/Sao_Paulo`) qualquer que seja o fuso do dispositivo.
- **O valor** é `{ preset, from, to }`. No calendário (`day`/`week`/`month`/`year`), `from`
  é a âncora e `""` é "o período que contém hoje" (acompanha a virada do dia); na janela
  móvel do passado (`7d`…`5y`), `to` é o último dia e `""` é "termina hoje"; na do futuro
  (`next7d`…), `from` é o primeiro dia e `""` é "começa hoje"; em `custom`, o intervalo.
  O estado é do consumidor: quem guarda na URL guarda na URL. Quadro que guarda UM dia
  (Abertura, Fechamento, Qualidade, TV, Encomendas) usa a ponte `periodOfDay(preset, dia, hoje)` /
  `periodAnchor(seleção, hoje)` num `computed` com setter.
- **Consumidores hoje**: B.I. (barra e Projeção), Encomendas (Dia a Mês, Próximos, 7D e 28D, personalizado), Produção
  (grade, Fechamento, Qualidade, quadro da TV, Preparação, Relatórios) e Gestor (Histórico). O KDS não
  tem seletor de dia.

### Celular e leitura de um dia (`compact`, `prev-day`/`next-day`)

- **`compact`**: abaixo de `sm`, o botão diz a forma curta da janela (`periodShortLabel`:
  "Ontem", "Ter 29/09", "28D · 04/09 a 01/10"); do `sm` para cima, a frase inteira. O nome
  acessível é sempre a frase inteira. Para a barra do celular, onde a frase longa empurra
  as setas para a segunda linha.
- **Um dia com ‹ ›**: `presets` só com `day` (o padrão). As setas andam um dia de calendário;
  quem sabe que nem todo dia existe na leitura (dia fechado não tem venda) passa
  `prev-day`/`next-day` com o dia aberto anterior/seguinte que o servidor informou, e
  `""` desliga a seta. É o que substitui o `BiDayStepper` do B.I.

```html
<OperatorPeriodPicker v-model="day" compact :max="yesterday"
                      :prev-day="reading.previous" :next-day="reading.next" label="Dia da leitura" />
```

### Campos de data e hora (`UiDateField`, `UiDateRangeField`, `UiTimeField`, `UiTimeRangeField`, `UiDateTimeField`)

Camadas finas sobre `NuxtInputDate`, `NuxtInputTime` e `NuxtCalendar`, com valor ISO no
contrato (`YYYY-MM-DD`, `HH:mm`, `YYYY-MM-DDTHH:mm`). São a única forma de pedir data ou
hora nos apps de operador. Consumidores: os dois tipos acima, B.I. (`UiDateField`) e
Marketing (`UiDateRangeField`, `UiTimeField`, `UiTimeRangeField`, `UiDateTimeField`).

- No `UiDateField`, dia, mês, ano e o botão do calendário são alvos de toque de 32 px; a varredura
  (`visual/scanner.ts`) só deixa de medir o input nativo escondido do reka, que ninguém alcança.
- `UiDateTimeField` divide o instante em data e hora. `min`/`max` são instantes: a data
  recebe o dia, e a hora recebe o limite **só no dia-limite** (no dia de `min`, a hora
  mínima; no de `max`, a máxima; nos outros dias, toda hora vale).
- **‹ › andam um período igual**: dia → dia anterior; semana (segunda a domingo) → semana
  anterior; mês → mês anterior; janela de N dias (7D, 28D, personalizado) → os N dias
  antes; próximos N dias → os N dias depois, e ‹ para em hoje. "Máx" não anda. A seta
  que sairia de `min`/`max` fica desabilitada.
- **`max` muda o que é "o período"**: com `max` = hoje (B.I.), a semana corre de segunda até
  hoje; sem `max` (quadros), é segunda a domingo inteira.
- **Trocar de granularidade guarda a âncora** (quem olhava a quinta passada e toca
  "Semana" vê a semana daquela quinta). Janela móvel recomeça terminando hoje.
- **Rótulo**: dia diz sempre o dia da semana (`Hoje, qui 01/10`, `Ontem, qua 30/09`,
  `Ter 29/09`); o resto diz o nome por extenso e o intervalo (`Semana · 28/09 a 04/10`,
  `Últimos 28 dias · 04/09 a 01/10`, `Próximos 7 dias · 01/10 a 07/10`). O chip diz `7D`
  porque o grupo diz para que lado; o botão não tem grupo. Sem travessão.

## Peças de leitura (`OperatorMetric`, `ReadFreshness`)

Subiram no PR-K2 do WP-BI-CANON-LAUDO, para o B.I., a Central, o Marketing e o Compras
não reescreverem número-herói nem selo de atualização. O Kitchen Sink mostra as duas
(seção "Peças de leitura") junto do período compacto.

- **`OperatorMetric`** é a receita do Kitchen Sink virada peça: `NuxtCard` com `title` e
  `description` (a anatomia do Card, nunca rótulo escrito à mão em `<p>`), a figura
  (`op-figure`; `hero` maior; `statement` para uma frase), a unidade na mesma linha, o
  veredito em `tone` (`error`/`warning`/`success`) e a comparação. **A peça não calcula**:
  o delta chega pronto da presentation como `MetricDelta` (`text` inteiro para o leitor
  de tela, `tone` por melhorou/piorou e não por sinal, `percent` da pílula, `direction`
  da seta, `caption` com o "contra o quê"). Sem base de comparação, `percent` vazio: a
  pílula some e a frase fica.
- **`ReadFreshness`** diz quando o servidor gerou o que está na tela e há quanto tempo,
  pelo relógio do servidor (o dispositivo com hora errada não muda a idade). É a frase
  das leituras sem tempo real, onde um selo "ao vivo" seria rótulo que mente; `failed`
  acrescenta "atualização falhou"; `realtime-label` diz o estado do transporte com o
  vocabulário do app ("Conexão: Ao vivo"), porque conexão e leitura são estados distintos.
  `inline` é a mesma frase sem faixa própria, no fim da linha de recortes. Nasceu no
  Gestor e subiu sem mudar de comportamento.

## Colunas de fila ajustáveis e recolhíveis (`QueueColumnStrip`, `QueueColumnResizeHandle`)

Forma FILA (SUITE-UX §16): uma fila em colunas deixa cada posto arrumar a tela para o
trabalho dele. A coluna aberta tem um **peso** (fração da largura entre as abertas); a
recolhida vira uma **faixa** de 56 px. Primeiro consumidor: o quadro do Gestor (Entrada,
Preparo, Saída), onde o tablet do passe fica só com a Saída.

- **Regras puras** em `app/presentation/queueColumns.ts`: `defaultQueueLayout`,
  `normalizeQueueLayout` (higiene do que veio guardado; nunca devolve todas recolhidas),
  `toggleQueueColumn` (recolher a última aberta não faz nada), `openQueueColumn`,
  `showAllQueueColumns`, `resizeQueueColumns` (a soma dos dois pesos não muda; durante o
  arraste nada fica abaixo de `QUEUE_COLUMN_MIN_PX`; ao soltar abaixo de
  `QUEUE_COLLAPSE_PX`, a coluna recolhe), `nextOpenQueueKey` (com quem a alça divide),
  `queueGridTemplate` (o `grid-template-columns`), `queueColumnForKey` (teclas 1 a 9),
  `queueViewLabel` ("Visão: Saída") e `queueStripLabel` (nome acessível da faixa).
- **`<QueueColumnStrip>`**: a coluna recolhida. Um `<button>` só, a faixa inteira é o
  gancho (`@open`), com chevron de 48 px (`size-action`). Props: `title`, `count`,
  `late` (vira o ponto vermelho e a frase "1 atrasado"), `pulse` (novidade esperando
  alguém olhar: a faixa pulsa, com `motion-safe`), `icon`, `noun` (singular e plural do
  que se conta; padrão pedido/pedidos). No `lg` é faixa vertical com o nome em pé; abaixo,
  barra baixa de largura inteira (as colunas empilham).
- **`<QueueColumnResizeHandle>`**: a alça na borda direita de uma coluna aberta que tem
  vizinha aberta (o pai põe a coluna em `relative`). Não mede nem guarda: `start` (o pai
  mede as duas colunas), `drag(deltaPx)` a cada movimento (prévia), `end(deltaPx)` uma vez
  ao soltar (o pai grava). Setas do teclado andam `QUEUE_KEYBOARD_STEP_PX`. Só aparece no
  `lg`.

**Quem guarda é o app**, e a lei L7 manda guardar no servidor, por posto: o Gestor usa
`orders/board-layout/` (`Terminal.metadata["gestor_board"]`, ver
`docs/reference/data-schemas.md`). Sem servidor, a arrumação padrão (todas abertas).

## Base de CSS (`operator-base.css`)

O núcleo de CSS dos oito apps de operador vive em
`app/assets/css/operator-base.css`, que puxa o `operator-theme.css` (tokens) ao
lado. Cobre: o `@source` do kit, a variante `dark`, fontes, animações e keyframes,
os aliases de `@theme inline`, o bloco-doc da escala de design, o `@layer base`
(reset, scrollbar, `color-scheme`, cursor de botão) e o utilitário `no-scrollbar`.

O `tailwind.css` de cada app fica com três coisas, e só elas:

```css
@import "tailwindcss";
@import "tw-animate-css";
@import "../../../../operator-kit/app/assets/css/operator-base.css";
@plugin "@tailwindcss/forms" { strategy: "class"; }
/* e o tail do app */
```

**Por que `@import "tailwindcss"` e o `@plugin` não sobem para a base:** eles
resolvem por especificador nu, a partir do diretório do arquivo que os declara. O
kit é uma layer do Nuxt, não um app — não tem `node_modules` com o Tailwind, e não
há `node_modules` acima de `surfaces/`. Na base eles não resolveriam.

**Tail legítimo** é o que pertence a um app só: impressão térmica de 80 mm e
`.pos-tile-fallback` no POS; `.date-input-hit-area` e `forced-colors` no Produção;
`@font-face` self-hosted, alvos de toque de 44 px e `prefers-reduced-motion` no
Marketing (piloto do ADR-038). Os outros cinco apps não têm tail.

⚠️ **A armadilha do `@source`:** o caminho é relativo ao arquivo que o declara. Na
base, `../..` é a raiz `operator-kit/app`. Errar não quebra o build — o CSS compila
e as classes usadas só nos componentes do kit (`OperatorRail`, `RailItem`,
`RailToggle`, `OfflineBanner`) somem do bundle em silêncio.
Medido: um `@source` errado derrubou 14 KB do CSS do `production-nuxt` com exit 0 e
zero avisos. `tests/guardrails.test.ts` resolve o caminho declarado e exige que ele
ainda alcance esses componentes; o mesmo arquivo recusa que qualquer app volte a
copiar o núcleo.

## Gráfico e quadro de leitura (`OperatorReadingChart`, `OperatorReadingCard`, `OperatorReadingPageMenu`)

PR-K1 do `docs/plans/WP-BI-CANON-LAUDO.md` (itens C1 e C2). Servem B.I., Gestor, Compras,
Marketing e Central. A parte pura (frase do ponto, legenda, tabela, CSV, teclado, eixo,
domínio) mora em `app/presentation/readingChart.ts`, testada em `tests/readingChart.test.ts`;
os componentes em `tests/components/OperatorReadingChart.test.ts`.

```html
<OperatorReadingPageMenu />  <!-- no cabeçalho da página: "Copiar link desta leitura" -->

<OperatorReadingCard title="Faturamento por dia" description="Esta semana contra a anterior"
                     :csv="readingChartCsv('Dia', series, points, { money: true })" :heading-level="3">
  <OperatorReadingChart title="Faturamento por dia" kind="comparison" axis-label="Dia"
                        :series="series" :points="points" :format="readingMoneyFormat" />
</OperatorReadingCard>
```

- **Cinco formas, e só cinco** (`kind`): `bars` (séries lado a lado), `stacked` (séries
  que são PARTES de um todo, numa barra só: "vendeu" mais "sobrou" é o que a casa fez),
  `comparison` (barras da primeira série e o traço tracejado da segunda, o período de
  comparação), `diverging` (uma série com sinal; `diverging` dá o nome de cada lado,
  "Sobrou" e "Faltou", e do zero) e `line` (linha com área). O desenho é Unovis (o Nuxt
  UI não tem Chart; o template oficial de dashboard usa Unovis), dentro de `<ClientOnly>`
  com `NuxtSkeleton` da mesma altura. Cores só do tema (`READING_TONE_COLOR`), nunca
  hexadecimal.
- **Preenchimento é a segunda codificação** (`fill` da série, nas barras): `solid` (o
  padrão), `tint` (o mesmo tom a 30%, a parte que completa o todo) e `hatch` (listrado,
  a estimativa). Os tons do tema são quentes e vizinhos (latão, âmbar, tijolo): medidos
  com o validador de paleta, latão × âmbar e latão × tijolo não se separam para quem não
  distingue vermelho de verde, e âmbar × latão nem para quem distingue. Dois segmentos
  vizinhos se diferenciam pelo preenchimento, não pela cor. A legenda desenha o mesmo
  preenchimento.
- **Deitado** (`horizontal`, só nas formas de barra): quando o eixo é de NOMES (produto,
  receita), não de datas. As categorias descem pelo eixo vertical, a primeira no topo,
  TODAS com rótulo (até 120 px, quebrando em duas linhas), e a altura cresce com elas
  (`readingHorizontalHeight`: 40 px por faixa mais a régua; `height` não vale). Cada
  faixa tem um trilho discreto que é a régua e o alvo do ponteiro (a barra curta não
  encolhe o alvo); a faixa lida fica cheia e as outras esmaecem. Sem linha de grade: ela
  cruzava as barras por cima.
- **O ponto em leitura é um só** para mouse, toque e teclado: a frase dele fica acima do
  gráfico e o traço vertical marca onde ele está. A área do gráfico é uma parada de
  tabulação (`role="group"`, nome = `title`); setas andam, Home e End vão às pontas,
  Escape solta, e o leitor de tela ouve a frase a cada seta (`role="status"`, que o passar
  do mouse não aciona). O teclado força o traço (`forceShowAt`); o ponteiro não, porque
  forçar travava o traço no primeiro ponto tocado.
- **A tabela equivalente sai no SSR** (`NuxtTable` com `caption`), com os mesmos números já
  formatados; ponto sem dado diz "sem dado", nunca zero. Ela existe sempre para o leitor de
  tela; `table-visible` a mostra também a quem enxerga.
- **O eixo tem formato próprio** (`axis-format`, PR-K5). O eixo vertical é régua e é
  estreito no celular: o dinheiro por extenso quebrava ("R$ 15." numa linha, "000,00" na
  outra). `format` vale para a frase do ponto e para a tabela; `axis-format`, só para o
  eixo. Sem `axis-format`, o eixo usa `format`, com uma exceção: com `readingMoneyFormat`
  (reais por extenso, "R$ 15.000,00"), o eixo vira `readingMoneyAxisFormat` ("R$ 15 mil", <!-- dado-publico: exemplo de formato do eixo -->
  "R$ 1,2 mi"). O gráfico recebe reais; quem tem centavos (`_q`) divide por 100 ao montar
  os pontos. O rótulo do eixo tem 96 px antes de quebrar.
- **Buraco na série** (`null`): a linha quebra, e na forma `line` a área quebra junto. O
  Unovis lê o ponto ausente como zero, e a área descia até a base no buraco; ela agora sai
  trecho a trecho (`readingRuns`), e ponto isolado não vira área. O ponto isolado (sem
  dado antes e depois, ou entre o buraco e a ponta) não tem com quem ligar e a linha o
  desenhava com comprimento zero: ele sai como marcador no tom da série
  (`readingIsolatedIndices`), do tamanho do círculo do ponto em leitura
  (`READING_POINT_SIZE`, 6 px). Nas linhas da `comparison` vale o mesmo.
- **Sem pontos**, o gráfico é o `NuxtEmpty` (`empty-title`, `empty-description`).
- **O quadro** é o `NuxtCard` com `title`/`description` (Nuxt UI 4.7+). O título vira
  cabeçalho (`heading-level`, padrão 2) e nomeia a região. Com `csv`, o ⋯ oferece
  "Exportar CSV deste quadro" (ponto e vírgula, UTF-8 com marca de ordem de bytes, nome do
  arquivo saído do título); `items` acrescenta ações ao mesmo ⋯. O número sai como a
  planilha em português o lê: vírgula decimal e nenhum separador de milhar ("1234,5";
  `readingCsvNumber`), porque "1.2" ela lia como milhar ou texto. Com `{ money: true }` no
  `readingChartCsv`, os valores (em reais) saem com duas casas e sem "R$" ("1500,50";
  `readingCsvMoney`), e o cabeçalho ganha a unidade ("Esta semana (R$)").
- ⚠️ O `VisCrosshair` do `@unovis/vue` 1.7 não declara props e repassa os atributos como
  vieram: atributo hifenizado não vira config. No `OperatorReadingChartPlot.client.vue` ele
  é escrito em camelCase, com o `eslint-disable` da hifenização só em volta dele.

## O que ainda NÃO vive aqui (roadmap — ver docs/plans/completed/BACKSTAGE-EXCELLENCE-HARDENING-PLAN.md)

- **Lock do POS** — o POS mantém deliberadamente a própria variante
  (`usePosOperatorLock` + `PosLockScreen`/`PosPinChange`): auto-lock por inatividade,
  transporte via `usePosAction` e lock local-first. A família canônica
  (`useOperatorLock`/`OperatorLock`/`OperatorPinChange`) vive aqui e serve
  kds/orders/production.
- **Interceptor global de 401/403** (reabre o gate de operador) — plugin compartilhado.
- **Tooling base** (Prettier + vitest 2-projects + Playwright) — configs
  compartilhadas adotadas por cada app no seu WP. O ESLint flat já saiu do roadmap:
  ver "Lint do kit" abaixo.

## Testes do kit

```bash
npm test   # vitest: utils puros + guardrails de design system (paridade de tokens)
npm run lint   # eslint: app/, server/, runtime/, scripts/, tests/ e os configs da raiz
```

Os guardrails (`tests/guardrails.test.ts`) verificam a fonte única de tokens e os
consumidores já incorporados a cada regra. A cobertura cresce por app; a ausência de
um app numa regra específica não deve ser documentada como cobertura existente.

## Lint do kit

O kit se linta a si mesmo por `eslint.config.mjs` (raiz do layer). Ele NÃO nasce de
`./.nuxt/eslint.config.mjs` como os nove apps irmãos, e a diferença é estrutural:
esse arquivo é gerado pelo módulo `@nuxt/eslint`, e o `nuxt.config.ts` do layer não
registra módulo nenhum de propósito — módulo declarado aqui vaza por `extends` para
todas as superfícies hospedeiras. `nuxt prepare` roda no layer (gera tipos), mas
não produz config de ESLint. Então o preset é montado à mão: `@eslint/js` +
`typescript-eslint` + `eslint-plugin-vue`, a MESMA `eslint.config.base.mjs` que os
apps aplicam, e `eslint-config-prettier` por último.

Duas consequências que valem a leitura:

- **`no-undef` fica desligado** no kit. Sem `@nuxt/eslint` para declarar os
  auto-imports (`ref`, `computed`, `defineEventHandler`, `useRuntimeConfig`, …), a
  regra acusaria cada um deles. É o mesmo que o preset do Nuxt faz nos apps.
- **`Ui*.vue` do kit NÃO herda o afrouxamento de `any`.** O bloco
  `app/components/Ui/**` da base existe para as primitivas VENDADAS do ui-thing/reka-ui;
  no kit os `Ui*.vue` são planos e escritos aqui.
  O glob da base não os alcança, e isso é deliberado: `@typescript-eslint/no-explicit-any`
  continua **erro** neles.

## Versões: o kit segue os irmãos, com UMA exceção declarada

A regra do ecossistema (decisão do dono, 18/09/2026) é **a mesma versão em todos os
apps, e a mais recente estável**. O `scripts/check_surface_versions.py` cobra isso em
todo PR, conferindo faixa (`package.json`) **e** versão travada (`package-lock.json`)
de cada pacote declarado por dois ou mais apps de `surfaces/`.

O kit tem **uma** divergência autorizada, e ela está escrita no `EXCEPTIONS` do próprio
guard — não vale como exceção o que não estiver lá:

- **`@iconify-json/lucide` com pino EXATO (`1.2.133`, sem `^`).** O kit define o
  conjunto de ícones que os nove apps herdam por `extends`. Faixa aberta na layer
  deixaria o mesmo nome de ícone resolver para arquivos diferentes em apps diferentes
  na mesma leva — o kit não é um consumidor a mais, é a origem do conjunto.

⚠️ **O pino exato tem um preço, e ele está medido.** Pino sem `^` tira o kit dos grupos
do Dependabot: eles passam a cobrir 9 diretórios em vez de 10, e é daí que saem os PRs
parciais (o #723 é o caso). Duas consequências práticas:

1. **Subir o `@iconify-json/lucide` do kit é passo MANUAL.** Ninguém vai abrir esse PR
   por você.
2. **A versão do kit nunca pode ficar ABAIXO da dos apps.** O guard trata isso como
   falha, de propósito: exceção autoriza *divergir*, não *ficar para trás*. Um app
   excetuado que envelhece atrás dos irmãos é a deriva usando a exceção como
   esconderijo.

Qualquer outra divergência do kit é deriva, não decisão — alinhe pelo
`python scripts/check_surface_versions.py --fix` seguido de `npm install`.
