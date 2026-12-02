# Virada da suíte para `sistema.boulangerie.com.br`

**Estado:** plano. Nada aqui foi aplicado.
Decisão: [ADR-052](../../decisions/adr-052-suite-numa-instalacao-caminhos-por-app.md).
Compromisso: DEV-2026-110. Roteiro do ensaio: [ENSAIO-FISICO.md](ENSAIO-FISICO.md).

## 0. A decisão (dono, 01/12/2026)

"melhor NÃO manter legado: isso sempre vira bagunça!!! Estamos em pré go-live, lembra?!?
Tudo começa limpo, do zer!"

Por isso:

- sem pista dupla, sem build gêmeo e sem redirect, pela regra pré-go-live do CLAUDE.md:
  rota renomeada não ganha redirect;
- todo app de operador mora só em `sistema.boulangerie.com.br/<caminho>`;
- os oito subdomínios de operador saem: `central.`, `pdv.`, `kds.`, `gestor.`, `prod.`,
  `mkt.`, `bi.` e `compras.`;
- a tela inicial do `sistema.` é a raiz, o próprio sistema (Shopman, sem app "Central"),
  e o único ícone é **Nelson · Shopman**;
- o ensaio físico é feito sobre o estado final.

Ficam como estão:

- `api.`, `admin.`, `backup.` e `status.`;
- a loja (`www.nelsonboulangerie…`);
- o Rotas do entregador. Ele mora na loja, e o entregador não é operador.

## 1. O estado final

| App | Caminho | Grupo |
|---|---|---|
| Shopman, a tela inicial do sistema (o hub; não é um app entre os outros) | `/` | `operator-floor` |
| PDV | `/pdv` | `operator-floor` |
| Cozinha | `/cozinha` | `operator-floor` |
| Gestor de pedidos | `/gestor` | `operator-floor` |
| Produção | `/prod` | `operator-floor` |
| Marketing | `/mkt` | `operator-office` |
| B.I. | `/bi` | `operator-office` |
| Compras | `/compras` | `operator-office` |

- **Build:** cada app é construído uma vez, já com a base do seu caminho
  (`NUXT_APP_BASE_URL=/pdv/`; o hub, `/`). Nada de `.output-suite`.
- **A Central saiu** (dono, 01/12/2026, ADR-052 §1): a tela inicial é a raiz, sem
  `/central` e sem redirecionamento; chama-se Shopman e veste o ✦; não aparece no
  seletor, na barra, nos tiles nem na busca; o selo do Shopman, no topo do seletor,
  leva a ela.
- **Roteador:** atende só por caminho no `sistema.`; o que nenhum caminho pega é da tela
  inicial. Saem `OPERATOR_HOSTS`, `OPERATOR_SUITE_*` e a `entry` do grupo.
- **Links:** o Django diz os endereços novos (`SHOPMAN_*_BASE_URL`). O mapa de links da
  suíte que veio no #3836 (`NUXT_PUBLIC_OPERATOR_SUITE_LINKS`, `suiteHref`) sai.
- **Manifesto:** um só, Nelson · Shopman (`id "/"`, `scope "/"`, `start_url "/"`). A
  tela inicial é ele mesmo e abre sem rede pelo próprio service worker (escopo `/`).

## 2. O que depende dos subdomínios hoje (medido no código, 01/12/2026)

### PR A: antes da virada, sem mudar o ar

Tudo aqui funciona igual nos subdomínios de hoje e no `sistema.`.

1. **Chaves compartilhadas** que, numa origem só, passam a valer para todos os apps.
   Cada uma ganha o prefixo do app (ADR-052 §3):
   - `shopman:operator:pwa-update` (`pwaUpdateReport.ts`);
   - `shopman.stationSetup.dismissed` (`useStationSetupOffer.ts`);
   - `shopman-operator-orientation-lock` (`orientationLock.ts`);
   - `shopman:operator-signed-in-here` (`useOperatorSession.ts`);
   - o cookie `operator-rail` (`useRailState.ts`).
2. **Push:**
   - o service worker registra a assinatura em `/api/v1/…` sem a base
     (`push-worker.ts`). Passa a usar a base;
   - o clique na notificação pode navegar a janela de outro app, por exemplo o PDV no meio
     da venda. Passa a escolher só janela do próprio escopo;
   - no Django, `_safe_action_url` (`notification_push.py`) descarta o caminho da base, e
     o link do push cairia em 404. Passa a manter o caminho.
3. **PDV:** `window.open("/display")` (`useCustomerDisplay.ts`) passa a usar a base.
4. **Cabeçalhos:** `isPublicBuildAsset` confere `/_nuxt/` sem a base
   (`operatorSecurity.ts`, `securityHeaders.ts`). Medir e corrigir.
5. **Redirects absolutos legados** em `routeRules` (PDV, Cozinha, Marketing) saem.
6. **Isolamento entre apps na mesma origem.**
   - O problema: a trava de origem do BFF (`djangoProxy.ts`, `isForeignMutationOrigin`)
     deixa de separar um app do outro. Os scripts de terceiros (o widget do iFood no
     Gestor e o Google Maps) passam a dividir a origem com o PDV.
   - O PR A mede o que cada um alcança e, se der, isola o widget do iFood num iframe sem
     acesso à origem.
   - Se não der, a decisão volta à coordenação antes da virada.

### PR B: a virada

- `surfaces/Dockerfile.operator-group`: cada estágio constrói com o caminho do app, e
  saem `hub-suite`, `pos-suite` e as cópias `.output-suite`.
- `surfaces/operator-router`:
  - atende por caminho no hostname da suíte;
  - sem host por app;
  - sem gêmeo;
  - sem o mapa de links;
  - a sonda de saúde do filho sem `Host` de app.
- Kit:
  - sai `suiteHref`/`hrefFor`/`parseSuiteLinks`;
  - `deviceActivity.ts` grava o cookie só no host, sem o domínio-pai.
- `surfaces/registry.json`, `scripts/new_surface.py` e as travas de registro:
  - `subdomain` vira `path`, e `operator_host` (`sistema`) diz o hostname;
  - o caminho de cada app mora no `operator-router/groups.json` (com a `entry` do chão),
    e a base do build no `Dockerfile.operator-group`; a trava confere os três;
  - a checagem `SHOPMAN_E014` (`shopman/shop/checks.py`) não muda: ela confere que os
    hosts ficam sob o domínio do cookie, e `sistema.` fica.
- Os redirects de rota antiga (`routeRules` do PDV, da Cozinha e do Marketing) saem: rota
  renomeada antes do go-live não ganha redirect, e sob a base do caminho eles mandariam
  para fora do app.
- `.do/app.alpha-subdomains.yaml` e `.do/app.subdomains.yaml`: o mesmo resultado do
  `spec_virada.py` (§4).
- Comentários e docs que ainda dizem subdomínio:
  - `station_trust.py`;
  - `useStationProvision.ts`;
  - `config/settings.py`;
  - `.env.example`;
  - o README do agente do balcão.
- Bancada (`prototype/suite.mjs`) e o e2e da suíte sobre o modo final.

## 3. O que é do dispositivo e recomeça do zero

Tudo isto mora na **origem** do subdomínio e não passa para o `sistema.`:

- **Vínculo de posto.** O cookie `doorman_dt_station_<ref>` só vale no host que
  provisionou (`device_trust.py`). Todo PDV, Cozinha e totem da Produção é
  reprovisionado no `sistema.`.
- **Fila offline do PDV.** São o IndexedDB `shopman-pos-offline` e os rascunhos e Pix
  pendentes no `localStorage`. A fila de cada PDV precisa estar vazia antes da virada.
- **Escolhas locais.** A estação da Cozinha e os cronômetros da Produção; a equipe
  escolhe de novo.
- **Ícones instalados.** Todo ícone antigo ("Nelson · PDV", "Nelson · Central"…) para de
  abrir. Cada dispositivo remove o antigo e instala Nelson · Shopman.
- **Agente do balcão** (`tools/pos-counter-agent`).
  - O `allowed_origins` é por máquina e diz `https://pdv.boulangerie.com.br`.
  - Cada instalação passa a `https://sistema.boulangerie.com.br`.
  - Até isso, a impressora e a gaveta recusam.
- **Passkey do selo do Marketing.** Ela fica presa ao domínio em que foi cadastrada.
  Conferir o RP ID de hoje; se for `mkt.`, cadastrar de novo.

## 4. A ordem da virada

1. **PR A na fila** (§2). Não muda o ar.
2. **Conferência antes**, só de leitura, pela coordenação:
   - nenhum PDV com venda guardada esperando envio. O PDV vivo da casa é o Yooga;
     confirmar que nenhum terminal vende pelo Shopman;
   - a lista de postos provisionados e de agentes do balcão instalados (Admin). É a lista
     do reprovisionamento;
   - no painel do iFood, se o widget está preso ao domínio `gestor.`;
   - o RP ID da passkey do Marketing;
   - a chave do Google Maps, restrita por referer, ganha `sistema.boulangerie.com.br/*`
     (Google Cloud, mão do dono).
3. **Palavra do dono** para a virada, numa pergunta só, com o spec montado, fora do
   expediente.
4. **Virada.** O PR B vai à fila. O deploy dele publica as imagens novas e cria um
   deployment contra o spec VIVO, que ainda tem `OPERATOR_HOSTS`: o roteador novo recusa
   o boot (código 78), o deployment falha e a plataforma mantém no ar a versão de antes.
   O vermelho desse run é esperado. Com as imagens publicadas, a coordenação aplica o spec
   da virada, gerado na hora a partir do spec vivo; o `update` cria o deployment que
   resolve as tags nas imagens novas:

   ```bash
   doctl apps spec get <app> --format yaml > vivo.yaml
   python3 spec_virada.py vivo.yaml virada.yaml
   diff -u vivo.yaml virada.yaml
   doctl apps update <app> --spec virada.yaml
   ```

   - `spec_virada.py` mora na pasta de notas da coordenação (`dev110-virada-sistema/`),
     com a prévia gerada do backup de 30/11.
   - O spec muda assim:
     - saem os domínios dos oito subdomínios, com os registros ALIAS na zona da DO, e a
       regra de ingress de cada um;
     - o `sistema.` manda `/mkt`, `/bi` e `/compras` para o `operator-office` e o resto
       para o `operator-floor`, com `preserve_path_prefix`;
     - saem `OPERATOR_HOSTS`, `OPERATOR_PATHS`, `OPERATOR_SUITE_*` e o
       `NUXT_APP_BASE_URL=/` dos grupos (o caminho de cada app vem do `groups.json`);
     - `SHOPMAN_*_BASE_URL`, `NUXT_PUBLIC_*_URL`, `CSRF_TRUSTED_ORIGINS` e
       `SHOPMAN_MARKETING_MEDIA_HOSTS` passam ao `sistema.`.
   - Entre o merge e o `update`, o ar segue na versão de antes (o deployment do PR B
     falha e não troca nada). Os subdomínios saem no `update`; até o deployment dele
     ficar ativo (estimado pela medida de deploy, merge→ar 6 min; não medido para esta
     troca), o `sistema.` novo ainda não responde. Por isso fora do expediente.
   - Merge de outro PR nesse intervalo também falha no deploy, pelo mesmo motivo: a fila
     fica parada até o `update`.
5. **Conferência depois:**
   - cada caminho responde;
   - `/` é a tela inicial, sem redirecionamento (e `/central` não existe);
   - cada subdomínio antigo deixa de responder;
   - cada tile da tela inicial abre no `sistema.`;
   - o push abre o caminho certo.
6. **Reinstalação na casa:**
   - reprovisionar cada posto;
   - instalar Nelson · Shopman;
   - acertar o agente do balcão;
   - cadastrar de novo a passkey do Marketing, se preciso.
7. **Ensaio físico** sobre o estado final (`ENSAIO-FISICO.md`, #3797): Android e iPhone,
   com o modo avião.

**Volta.** Se a virada der errado, reaplica-se o `vivo.yaml` salvo no passo 4 e reverte-se
o PR B. A volta não recupera o que mora no dispositivo, mas isso já recomeça do zero na
virada.
