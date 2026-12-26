# Referência de Configurações

> Gerado a partir dos arquivos `conf.py` e `apps.py` do código atual.

---

## Convenções

- Configurações são lidas via dicts no `settings.py` do Django (ex.: `STOCKMAN = {"HOLD_TTL_MINUTES": 30}`)
- Cada app core usa um padrão de `conf.py` com lazy proxy ou função `get_setting()`
- Settings do orquestrador (framework) usam prefixo `SHOPMAN_*` como settings flat
- Valores monetários são sempre em **centavos** (inteiro) — veja [ADR-002](../decisions/adr-002-centavos.md)

---

## Storefront — Continuum 0.2

**Arquivo:** `config/settings.py`
**Dict:** `SHOPMAN_CONTINUUM`

| Variável de ambiente | Tipo | Default | Descrição |
|---|---:|---:|---|
| `SHOPMAN_CONTINUUM_CATALOG_SHADOW_ENABLED` | bool | `false` | Compara a projeção estrutural com o menu canônico sem mudar a resposta visível. |
| `SHOPMAN_CONTINUUM_CATALOG_SNAPSHOT_ENABLED` | bool | `false` | Expõe o endpoint público versionado do snapshot. Só é promovido depois do shadow. |
| `SHOPMAN_CONTINUUM_KILL_SWITCH` | bool | `false` | Domina os dois switches e interrompe shadow/snapshot. |
| `SHOPMAN_CONTINUUM_FRESH_FOR_MS` | int | `30000` | Horizonte declarado de frescor do snapshot. |
| `SHOPMAN_CONTINUUM_RECONCILE_AFTER_MS` | int | `30000` | Idade máxima antes de revalidar a read model contra o construtor canônico, mesmo sem signal. O runtime limita o valor efetivo a `FRESH_FOR_MS`. |
| `SHOPMAN_CONTINUUM_STALE_IF_ERROR_MS` | int | `120000` | Janela HTTP de `stale-if-error`. |
| `SHOPMAN_CONTINUUM_SNAPSHOT_CACHE_SECONDS` | int | `300` | TTL dos bytes imutáveis de cada tuple versionada no cache. |

As specs de alpha e produção declaram explicitamente shadow e snapshot desligados. A promoção é
uma mudança separada e o kill switch não depende de publicar outro cliente.

---

## Offerman (Catálogo)

**Arquivo:** `packages/offerman/shopman/offerman/conf.py`
**Dict:** `OFFERMAN = {}`

| Setting | Tipo | Default | Descrição |
|---------|------|---------|-----------|
| `MAX_COLLECTION_DEPTH` | int | `10` | Profundidade máxima de aninhamento de coleções |
| `BUNDLE_MAX_DEPTH` | int | `5` | Profundidade máxima de bundles (prevenção de ciclos) |
| `COST_BACKEND` | str \| None | `None` | Dotted path do backend de custo. Carregado como singleton thread-safe |

**Guia:** [offerman.md](../guides/offerman.md)

---

## Stockman (Estoque)

**Arquivo:** `packages/stockman/shopman/stockman/conf.py`
**Dict:** `STOCKMAN = {}`

| Setting | Tipo | Default | Descrição |
|---------|------|---------|-----------|
| `SKU_VALIDATOR` | str | `""` | Dotted path do validador de SKU externo |
| `HOLD_TTL_MINUTES` | int | `0` | TTL padrão de holds em minutos. `0` = sem expiração |
| `EXPIRED_BATCH_SIZE` | int | `200` | Tamanho do batch para `release_expired` |
| `VALIDATE_INPUT_SKUS` | bool | `True` | Valida SKUs via backend externo antes de operações |

**Guia:** [stockman.md](../guides/stockman.md)

### Stockman — Alertas

**Arquivo:** `packages/stockman/shopman/stockman/contrib/alerts/conf.py`
**Dict:** `STOCKMAN_ALERTS = {}` ou settings flat

| Setting | Tipo | Default | Descrição |
|---------|------|---------|-----------|
| `STOCKMAN_ALERT_COOLDOWN_MINUTES` | int | `60` | Cooldown entre re-notificações do mesmo alerta |

---

## Craftsman (Produção)

**Arquivo:** `packages/craftsman/shopman/craftsman/conf.py`
**Dict:** `CRAFTSMAN = {}` ou settings flat `CRAFTSMAN_*`

| Setting | Tipo | Default | Descrição |
|---------|------|---------|-----------|
| `INVENTORY_BACKEND` | str \| None | `None` | Dotted path do backend de inventário |
| `CATALOG_BACKEND` | str \| None | `None` | Dotted path do backend de catálogo |
| `DEMAND_BACKEND` | str \| None | `None` | Dotted path do backend de demanda |
| `SAFETY_STOCK_PERCENT` | Decimal | `0.20` | Percentual de estoque de segurança (20%) |
| `HISTORICAL_DAYS` | int | `28` | Janela de dados históricos em dias |
| `SAME_WEEKDAY_ONLY` | bool | `True` | Comparar apenas mesmo dia da semana no histórico |
| `SCALE_PRECISION_G` | Decimal | `2` | Divisão da balança de bancada, em gramas. É propriedade do **equipamento** (uma balança serve todas as fichas), por isso settings e não `Recipe.meta`. A etiqueta arredonda cada alvo para o próximo múltiplo desta divisão, nunca para baixo (101 g → 102 g; 102 g → 102 g). A futura conferência aceita do alvo até uma divisão acima; a margem de rendimento continua orçando excesso esperado de **meia** divisão por peça. |
| `MIXER_LOSS_G` | Decimal | `150` | Perda da masseira por fornada, em gramas — **estimativa não auditada**, usada quando a ficha não declara `Recipe.meta["mixer_loss_g"]`. Fixa por fornada, não por peça. |
| `YIELD_MARGIN_SIGMAS` | Decimal | `3` | Colchão de variância, em desvios-padrão da soma dos arredondamentos (`d·√(N/12)`). Encolhe em proporção quando a fornada cresce. |

As três últimas orçam a margem de segurança do rendimento das massas
(`shopman.craftsman.services.yield_margin`). Ela entra **só** no planejamento —
`craft.needs(..., yield_margin=True)` e a lista de separação do app de Produção.
O consumo lançado no ledger nasce do snapshot congelado em
`CraftExecution.finish` e **não** leva margem: contaminá-lo inflaria a sugestão
de compra todo dia, em silêncio.

**Guia:** [craftsman.md](../guides/craftsman.md)

---

## Orderman (Pedidos)

**Arquivo:** `packages/orderman/shopman/orderman/conf.py`
**Dict:** `OMNIMAN = {}`

| Setting | Tipo | Default | Descrição |
|---------|------|---------|-----------|
| `DEFAULT_PERMISSION_CLASSES` | list | `["rest_framework.permissions.IsAuthenticated"]` | Permissões padrão das APIs REST |
| `ADMIN_PERMISSION_CLASSES` | list | `["rest_framework.permissions.IsAdminUser"]` | Permissões das APIs administrativas |

**Guia:** [orderman.md](../guides/orderman.md)

---

## Guestman (Clientes)

**Arquivo:** `packages/guestman/shopman/guestman/conf.py`
**Dict:** `GUESTMAN`

| Setting | Tipo | Default | Descrição |
|---------|------|---------|-----------|
| `DEFAULT_REGION` | str | `"BR"` | Região padrão para normalização de telefone |
| `EVENT_CLEANUP_DAYS` | int | `90` | Dias para manter ProcessedEvent antes de cleanup |
| `ORDER_HISTORY_BACKEND` | str | `shopman.guestman.adapters.orderman.OrdermanOrderHistoryBackend` | Dotted path do backend de histórico de pedidos |

**Guia:** [guestman.md](../guides/guestman.md)

### Guestman — Insights (RFM)

**Arquivo:** `packages/guestman/shopman/guestman/contrib/insights/conf.py`
**Dict:** `GUESTMAN_INSIGHTS = {}` ou settings flat

| Setting | Tipo | Default | Descrição |
|---------|------|---------|-----------|
| `RFM_RECENCY_THRESHOLDS` | list[tuple] | `[(7,5), (30,4), (90,3), (180,2)]` | Thresholds de recência (dias, score) |
| `RFM_FREQUENCY_THRESHOLDS` | list[tuple] | `[(20,5), (10,4), (5,3), (2,2)]` | Thresholds de frequência (pedidos, score) |
| `RFM_MONETARY_THRESHOLDS` | list[tuple] | `[(1000000,5), (500000,4), (200000,3), (50000,2)]` | Thresholds monetários (centavos, score) |

### Guestman — Loyalty

**Arquivo:** `packages/guestman/shopman/guestman/contrib/loyalty/conf.py`
**Dict:** `GUESTMAN_LOYALTY = {}` ou settings flat

| Setting | Tipo | Default | Descrição |
|---------|------|---------|-----------|
| `TIER_THRESHOLDS` | list[tuple] | `[(5000,"platinum"), (2000,"gold"), (500,"silver"), (0,"bronze")]` | Thresholds de nível por lifetime_points |

---

## Doorman (Autenticação)

**Arquivo:** `packages/doorman/shopman/doorman/conf.py`
**Dict:** `DOORMAN = {}`

### Access Link (chat → web)

| Setting | Tipo | Default | Descrição |
|---------|------|---------|-----------|
| `ACCESS_LINK_EXCHANGE_TTL_MINUTES` | int | `5` | TTL do access link (Manychat/API) |
| `ACCESS_LINK_API_KEY` | str | `""` | **Obrigatório em produção.** Shared secret para `POST /api/auth/access/create/` (a ponte do ManyChat; o deployment não monta `/auth/access/create/`) |

### Access Link (email login)

| Setting | Tipo | Default | Descrição |
|---------|------|---------|-----------|
| `ACCESS_LINK_ENABLED` | bool | `True` | Habilita login por email (one-click) |
| `ACCESS_LINK_TTL_MINUTES` | int | `15` | TTL do access link por email |
| `ACCESS_LINK_RATE_LIMIT_MAX` | int | `5` | Máx. access links por janela |
| `ACCESS_LINK_RATE_LIMIT_WINDOW_MINUTES` | int | `15` | Janela de rate limit |

### Código de Verificação (OTP)

| Setting | Tipo | Default | Descrição |
|---------|------|---------|-----------|
| `ACCESS_CODE_TTL_MINUTES` | int | `10` | TTL do código OTP |
| `ACCESS_CODE_MAX_ATTEMPTS` | int | `5` | Máx. tentativas de verificação |
| `ACCESS_CODE_COOLDOWN_SECONDS` | int | `60` | Cooldown entre pedidos de código |
| `IP_RATE_LIMIT_MAX` | int | `100` | Máx. códigos e access links por IP na janela (G10); alto por causa do IP compartilhado do 4G |
| `IP_RATE_LIMIT_WINDOW_MINUTES` | int | `60` | Janela do teto por IP |
| `ACCESS_CODE_RATE_LIMIT_MAX` | int | `5` | Máx. códigos por janela |
| `ACCESS_CODE_RATE_LIMIT_WINDOW_MINUTES` | int | `15` | Janela de rate limit |
| `ACCESS_CODE_MAX_FAILURES_PER_TARGET` | int | `15` | Máx. códigos errados por telefone/e-mail na janela, somados entre códigos — o reenvio não zera (G13) |
| `ACCESS_CODE_FAILURE_WINDOW_HOURS` | int | `24` | Janela do teto de códigos errados |

### Device Trust

| Setting | Tipo | Default | Descrição |
|---------|------|---------|-----------|
| `DEVICE_TRUST_ENABLED` | bool | `True` | Habilita confiança de dispositivo |
| `DEVICE_TRUST_TTL_DAYS` | int | `30` | TTL do cookie (dias) |
| `DEVICE_TRUST_COOKIE_NAME` | str | `"doorman_dt"` | Nome do cookie |

### Delivery (envio de códigos)

| Setting | Tipo | Default | Descrição |
|---------|------|---------|-----------|
| `MESSAGE_SENDER_CLASS` | str | `"...ConsoleSender"` | Sender único, usado **só quando `DELIVERY_CHAIN` está vazia**. Sender que revela o código (`reveals_code = True`) é recusado no boot fora de DEBUG. |
| `DELIVERY_CHAIN` | list | `[]` | Cadeia de fallback: `["whatsapp", "sms", "email"]` |
| `DELIVERY_SENDERS` | dict | `{}` | Map método → classe sender para a chain |
| `WHATSAPP_ACCESS_TOKEN` | str | `""` | Token da WhatsApp Cloud API |
| `WHATSAPP_PHONE_ID` | str | `""` | Phone ID do WhatsApp Cloud |
| `WHATSAPP_CODE_TEMPLATE` | str | `"verification_code"` | Nome do template WhatsApp |

### Integração

| Setting | Tipo | Default | Descrição |
|---------|------|---------|-----------|
| `IDENTITY_RESOLVER_CLASS` | str | `"...NoopIdentityResolver"` | Resolver `resolve(kind, value)` para autenticação |
| `MANYCHAT_IDENTITY_BRIDGE_CLASS` | str | `""` | Bridge opcional de enriquecimento ManyChat |
| `AUTH_ADAPTER` | str | `"...DefaultAuthAdapter"` | Adapter (ponto de customização) |
| `AUTO_CREATE_CUSTOMER` | bool | `True` | Criar customer automaticamente no primeiro login |
| `PRESERVE_SESSION_KEYS` | list \| None | `None` | Keys da sessão a preservar no login (ex: `["cart_session_key"]`) |

### URLs e Segurança

| Setting | Tipo | Default | Descrição |
|---------|------|---------|-----------|
| `DEFAULT_DOMAIN` | str | `"localhost:8000"` | Domínio para URLs geradas. **Não usar localhost em produção** (boot check impede). |
| `USE_HTTPS` | bool | `True` | Usar HTTPS nas URLs geradas |
| `LOGIN_REDIRECT_URL` | str | `"/"` | Redirecionamento pós-login |
| `LOGOUT_REDIRECT_URL` | str | `"/"` | Redirecionamento pós-logout |
| `ALLOWED_REDIRECT_HOSTS` | set | `set()` | Hosts permitidos no parâmetro `next` |
| `TRUSTED_PROXY_DEPTH` | int | `1` | Profundidade de X-Forwarded-For para IP |

`SHOPMAN_BFF_PROXY_SECRET` (setting Django, env de mesmo nome, default `""` = desligado):
segredo que os BFFs Nuxt apresentam em `X-Shopman-Proxy-Secret` — o da loja
(`storefront-nuxt`) e o dos apps de operador (layer `operator-kit`, `runtimeConfig.djangoProxySecret`)
— no Nuxt, `NUXT_DJANGO_PROXY_SECRET`, mesmo valor em cada componente. Com ele, `shopman.shop.services.auth.client_ip`
lê um salto a mais do X-Forwarded-For — o BFF chama o `api.` pela rede pública e o
N-ésimo da direita seria o IP de saída do Nitro. Sem ele, o cabeçalho é ignorado.

### Templates

| Setting | Tipo | Default |
|---------|------|---------|
| `TEMPLATE_CODE_REQUEST` | str | `"auth/code_request.html"` |
| `TEMPLATE_CODE_VERIFY` | str | `"auth/code_verify.html"` |
| `TEMPLATE_ACCESS_LINK_INVALID` | str | `"auth/access_link_invalid.html"` |
| `TEMPLATE_ACCESS_LINK_REQUEST` | str | `"auth/access_link_request.html"` |
| `TEMPLATE_ACCESS_LINK_EMAIL_TXT` | str | `"auth/email_access_link.txt"` |
| `TEMPLATE_ACCESS_LINK_EMAIL_HTML` | str | `"auth/email_access_link.html"` |

### Boot Checks (produção)

O app **recusa iniciar** com `DEBUG=False` se:
- `ACCESS_LINK_API_KEY` está vazio
- `DELIVERY_CHAIN` está vazia **e** `MESSAGE_SENDER_CLASS` aponta para um sender
  que revela o código em vez de entregá-lo (`reveals_code = True` — hoje
  `ConsoleSender` e `LogSender`). A pergunta é de capability, não de nome: a
  trava comparava `ConsoleSender` por string e deixava o irmão passar.
- `DEFAULT_DOMAIN` contém "localhost"

### Exemplo de configuração para produção

```python
# settings.py
DOORMAN = {
    "ACCESS_LINK_API_KEY": os.environ["DOORMAN_ACCESS_LINK_API_KEY"],
    "DEFAULT_DOMAIN": os.environ.get("AUTH_DEFAULT_DOMAIN", "shop.example.com"),
    "USE_HTTPS": True,
    "PRESERVE_SESSION_KEYS": ["cart_session_key"],
    "MESSAGE_SENDER_CLASS": "shopman.doorman.senders.WhatsAppCloudAPISender",
    "WHATSAPP_ACCESS_TOKEN": os.environ["WHATSAPP_ACCESS_TOKEN"],
    "WHATSAPP_PHONE_ID": os.environ["WHATSAPP_PHONE_ID"],
}
```

**Guia:** [doorman.md](../guides/doorman.md)

---

## Payments (Pagamentos)

Os gateways são configurados no orquestrador (`SHOPMAN_PAYMENT_ADAPTERS`) e em `ChannelConfig.payment`. O Payman lê uma chave só:

**Arquivo:** `packages/payman/shopman/payman/conf.py`
**Dict:** `PAYMAN`

| Setting | Tipo | Default | Descrição |
|---------|------|---------|-----------|
| `REFUND_BACKEND` | str | vazio (o settings do projeto usa `shopman.shop.adapters.payman_refund.GatewayRefundBackend`) | Dotted path do `RefundBackend` que o Admin de cobranças usa para devolver pelo gateway. Vazio = o Admin não estorna |

Veja [Shopman — Orquestrador](#shopman--orquestrador) para `SHOPMAN_PAYMENT_ADAPTERS`.

---

## Shopman — Orquestrador

Settings flat no `settings.py` do Django (sem dict wrapper).

### Backends

| Setting | Tipo | Default | Descrição |
|---------|------|---------|-----------|
| `SHOPMAN_STOCK_BACKEND` | str | *(auto-detecção)* | Backend de estoque. Se omitido, usa backend interno → fallback `NoopStockBackend` |
| `SHOPMAN_PAYMENT_ADAPTERS` | dict | mock por método | Adapters de pagamento por método (`pix`, `card`, `cash`, `external`) |
| `SHOPMAN_PIX_ADAPTER` | env str | `shopman.shop.adapters.payment_mock` | Override do adapter PIX; staging real usa `shopman.shop.adapters.payment_efi` |
| `SHOPMAN_CARD_ADAPTER` | env str | `shopman.shop.adapters.payment_mock` | Override do adapter cartão; staging real usa `shopman.shop.adapters.payment_stripe`. `disabled` desliga o cartão online (e o link do balcão, se `SHOPMAN_LINK_ADAPTER` não disser outra coisa): ninguém oferece, e a cobrança antiga segue consultável |
| `SHOPMAN_FISCAL_ADAPTER` | str | *(sem default)* | Adapter fiscal. Se ausente, handlers fiscais não são registrados |
| `SHOPMAN_FOCUS_NFE` | dict | homologação | Configuração do adapter `shopman.shop.adapters.fiscal_focusnfe.FocusNFeBackend` |
| `SHOPMAN_FISCAL_EMISSION_RESOLVER` | env str | `shopman.shop.fiscal_resolvers.on_request_or_tax_id,shopman.shop.fiscal_resolvers.on_requested_receipt,shopman.shop.fiscal_resolvers.intermediated_sale` | Política de QUANDO emitir NFC-e: caminho(s) pontilhado(s) para `callable(order) -> bool`, vários separados por vírgula = OR. `intermediated_sale` emite a venda por marketplace (iFood), presencial quando sem CPF (ADR-035). Com adapter fiscal ligado e canal de venda ativo, vazio **bloqueia o deploy** (`SHOPMAN_E013`); caminho que não importa reprova TODO `check`, inclusive o `migrate` do PRE_DEPLOY (`SHOPMAN_E028`), e em runtime vira log de erro + alerta crítico — silêncio fiscal é o pior modo de falha |
| `SHOPMAN_FISCAL_REQUIRE_CLASSIFICATION_ON_PUBLISH` | env bool | `false` | Porteiro fiscal do catálogo: publicar vendável em canal de venda exige classificação completa (perfil + NCM; CEST na revenda), em qualquer porta. Desligado no pré-go-live; ligar junto com o adapter fiscal. **Não ligue sem o procedimento** — ver "Ligar o porteiro fiscal do catálogo" abaixo |
| `SHOPMAN_EFI` | dict | sandbox | Configuração Efí PIX (`sandbox`, `client_id`, `client_secret`, `certificate_path`, `pix_key`) |
| `SHOPMAN_EFI_WEBHOOK` | dict | vazio | Segredo de webhook Efí e header mTLS opcional |
| `SHOPMAN_GEOCODE_REVERSE_DAILY_LIMIT` | env int | `300` | Teto diário GLOBAL de chamadas pagas ao Google no geocoding reverso ("usar minha localização" e o pin do WhatsApp), somado no cache compartilhado; acerto de cache não gasta. Atingido, o reverso recusa até a virada do dia (429 `geocode_daily_limit_reached`, "Digite o endereço") e a TI recebe um alerta; contador ilegível também recusa. `0` fecha a porta. 300/dia fica dentro da faixa gratuita do Geocoding |
| `SHOPMAN_STRIPE` | dict | vazio | Configuração Stripe Checkout (`publishable_key`, `secret_key`, `webhook_secret`, `capture_method`, `domain`) |
| `SHOPMAN_POS_DISCOUNT_APPROVAL_THRESHOLD_Q` | int | `500` | Padrão do deploy para o teto de aprovação de desconto no PDV, em centavos. `0` **desativa** o teto (nenhum desconto passa a exigir gerente por valor; D-1 e preço alterado seguem exigindo). A loja sobrepõe em `Shop.defaults["pos"]["discount_approval_threshold_q"]` pelo Admin; quem lê os dois é `shop.services.pos.discount_approval_threshold_q` |
| `SHOPMAN_ACCOUNTING_BACKEND` | str | *(sem default)* | Backend de contabilidade. Se ausente, handler de accounting não é registrado |
| `SHOPMAN_NOTIFICATIONS` | str | `"console"` | Backend padrão de notificações |
| `SHOPMAN_CONSENT_IP_RETENTION_DAYS` | int | `90` | Prazo do IP bruto nas provas de consentimento (R11). Aceita 1–90 dias; acima de 90 vira 90, abaixo de 1 vira 1. Quem aplica é o `purge_consent_ip --apply`, manual: nada roda sozinho. Finalidade, texto, hashes, estado e instante da prova ficam |
| `SHOPMAN_COSMOS_TOKEN` | env str | `""` | Token da API **Cosmos (Bluesoft)** para a sugestão de catálogo por GTIN (`shop.services.product_enrichment`, `manage.py fetch_product_enrichment`): nome, marca, NCM, CEST, peso e foto de referência. **Vazio = Cosmos inerte**: a sugestão segue com a NF-e de compra e o Open Food Facts, e o rascunho registra que a Cosmos "ficou de fora (sem SHOPMAN_COSMOS_TOKEN)" — a ausência sai com o escopo colado. Plano Basic grátis: 25 consultas/dia (o comando já limita a 25). É segredo: vai no ambiente, nunca no repositório |
| `SHOPMAN_ENRICHMENT_ALLOW_IN_DEBUG` | env bool | `false` | Opt-in para a sugestão por GTIN consultar Cosmos/Open Food Facts em `DEBUG` (dev não gasta a cota sem pedir). Fora de `DEBUG` não tem efeito |

Para staging/homologação de POS, `make smoke-gateways-sandbox` exige Focus NFe
em homologação, Efí sandbox e Stripe test. Configurações live/producao nesses
provedores são tratadas como erro de prontidão fora de produção.

Focus NFe NFC-e usa `SHOPMAN_FISCAL_ADAPTER=shopman.shop.adapters.fiscal_focusnfe.FocusNFeBackend`.
Em homologação, deixe `FOCUS_NFE_ENVIRONMENT=homologacao` e não force
`FOCUS_NFE_BASE_URL`; o adapter resolve para `https://homologacao.focusnfe.com.br`.
O token é enviado por HTTP Basic Auth como usuário e senha vazia. O CNPJ do
emitente vem de `FOCUS_NFE_CNPJ_EMITENTE` quando definido; caso contrário, o
adapter usa `Shop.document`, mantendo o perfil do estabelecimento como fonte
canônica. A emissão usa `POST /v2/nfce?ref=...&completa=1`,
`local_destino=1`, `presenca_comprador=1`, `modalidade_frete=9` e só é
enfileirada quando o pedido carrega `data.fiscal.issue_document=true`.

**Guia:** [lifecycle.md](../guides/lifecycle.md)

### Arquivos de usuário (Cloudflare R2)

`STORAGES["default"]` vem de `config/media_storage.py`. O estático (`STORAGES["staticfiles"]`)
não muda: segue no WhiteNoise.

| Env | Tipo | Default | Descrição |
|-----|------|---------|-----------|
| `SHOPMAN_MEDIA_STORAGE` | env str | `""` (= `local`) | `local`: em desenvolvimento, o disco; no servidor, todo envio é recusado com a frase que diz que a foto não foi guardada (DEV-2026-1688). `r2`: Cloudflare R2, com o balde fechado. Outro valor derruba o boot |
| `R2_ACCOUNT_ID` | env str | | Identificador da conta Cloudflare; monta o endpoint `https://<id>.r2.cloudflarestorage.com` |
| `R2_BUCKET` | env str | | Nome do bucket |
| `R2_ACCESS_KEY_ID` | env segredo | | Chave de acesso do token R2 (Object Read & Write, restrito ao bucket) |
| `R2_SECRET_ACCESS_KEY` | env segredo | | Chave secreta do token R2 |
| `R2_URL_EXPIRE_SECONDS` | env int | `3600` | Validade do link assinado do arquivo privado. A foto pública (produto, anúncio, logotipo) sai pelo endereço fixo `<loja>/media/…`, sem prazo |

Com `r2` e qualquer uma das quatro primeiras faltando, o boot cai com `ImproperlyConfigured`
listando as que faltam. Bucket privado: o R2 não tem ACL por objeto (`default_acl=None`), cada
`.url` de arquivo privado sai assinada (`querystring_auth=True`) e nome repetido não sobrescreve
(`file_overwrite=False`). Decisão: [D-010](../coordination/DECISIONS.md). Passo a passo do dono:
[r2-passo-a-passo-do-dono.md](../runbooks/r2-passo-a-passo-do-dono.md).

### Ligar o porteiro fiscal do catálogo

`SHOPMAN_FISCAL_REQUIRE_CLASSIFICATION_ON_PUBLISH` nasce **desligada** de
propósito: no pré-go-live o catálogo ainda está sendo classificado com o contador,
e um porteiro ligado cedo demais recusa `save()` de produto e de item de vitrine em
**qualquer** porta — Admin, `seed`, sync de catálogo do iFood, script. O preço de
ligar sem medir não é um erro de validação simpático: é o `seed` quebrando no meio.

Por isso o flip tem pré-requisito, e ele é um comando, não uma impressão:

**1. Meça.** `fiscal_audit_catalog` não depende da chave nem de adapter fiscal, e
só lê — é seguro rodar em produção a qualquer hora.

```bash
python manage.py fiscal_audit_catalog          # leitura humana
python manage.py fiscal_audit_catalog --json   # para script/CI
```

**2. Zere as faltas.** Cada linha da saída traz SKU, vitrines e o que falta (perfil,
NCM de 8 dígitos, CEST na revenda). Preencha em **Admin → Produtos → Fiscal**. Se a
falta é padrão do catálogo e não classificação de produto específico, o lugar é o
`seed` (`fiscal_metadata_for_sku` em `config/management/commands/seed.py`).

⚠️ **NCM e CEST não se inventam.** São dado do contador; código fiscal chutado numa
NFC-e autorizada é erro de documento fiscal, não bug de software.

**3. Confirme com o gate.** `--strict` é o pré-requisito formal do flip:

```bash
python manage.py fiscal_audit_catalog --strict   # exit 0 == pode ligar
```

Ele sai **1** em duas situações, não uma: quando há vendável publicado incompleto,
**e** quando não há canal de venda ativo para auditar — auditoria que não varreu
nada não atesta nada, e um verde colhido contra um banco sem canal configurado seria
um verde falso. Em JSON a mesma resposta vem em `ready_to_enforce`.

**4. Só então ligue a env var**, junto com o adapter fiscal
(`SHOPMAN_FISCAL_ADAPTER`) — porteiro ligado sem adapter cobra classificação para
uma nota que ninguém emite.

```
SHOPMAN_FISCAL_REQUIRE_CLASSIFICATION_ON_PUBLISH=true
```

Ligue **em staging primeiro** e rode o `seed` uma vez: o `seed` publica catálogo pelo
ORM e é o consumidor que mais depressa denuncia uma classificação faltando.

**Estado da medição:** o catálogo do staging foi auditado em 19/08/2026 — 59 de 59
vendáveis publicados com classificação completa, zero pendências de completude.
Resta a **correção de perfil** (11 SKUs de revenda com o perfil default), que é
decisão do contador e não bloqueia o flip. Números e lista em
[auditoria do catálogo fiscal](../reports/auditoria-catalogo-fiscal-2026-08-19.md).

**Comando:** [fiscal_audit_catalog](commands.md#fiscal_audit_catalog) ·
**Parametrização:** [fiscal-parametrizacao-nfce.md](fiscal-parametrizacao-nfce.md)

### Piloto automático de staging

O staging se opera sozinho para quem testa de fora — sem cozinha e sem gestor do
outro lado, o pedido percorre `novo → aceito → em preparo → pronto → concluído`
por conta própria, pelos mesmos services do gestor.

| Setting | Tipo | Default | Descrição |
|---------|------|---------|-----------|
| `SHOPMAN_STAGING_AUTOPILOT` | env bool | `false` | Liga o piloto **e** faz o `seed` abrir a loja 24/7, sem feriados |
| `SHOPMAN_STAGING_AUTOPILOT_DELAY_SECONDS` | env int | `30` | Espera entre um passo e o outro |
| `SHOPMAN_STAGING_AUTOPILOT_CHANNELS` | env CSV | vazio (= todos) | `channel_ref`s cobertos; preencher deixa os demais na mão do operador |

⚠️ **Nunca em produção.** `SHOPMAN_E012` recusa o boot com
`SHOPMAN_ENVIRONMENT=production`; em staging o boot emite `SHOPMAN_W011`.
Mudou a flag? Rode o `seed` de novo — o horário 24/7 é dado, não código.

**Guia:** [staging-autopilot.md](../guides/staging-autopilot.md)

### Pilha de teste local: relógio e nota simulada

A suíte de operador (`surfaces/orders-nuxt/tests/operator/`) roda contra o Django de
verdade. Duas peças deixam a pilha local exercitar o que dependia do relógio real e
de um emissor externo (#2585):

| Setting | Tipo | Default | Descrição |
|---------|------|---------|-----------|
| `TEST_STACK_CONTROL_DIR` | env path | vazio (desligado) | Pasta de controle que a suíte escreve. O arquivo `clock` dentro dela fixa o "agora" do processo (`config/test_clock.py`); o adapter fiscal de simulação guarda ali as notas e o roteiro de recusa |
| `SHOPMAN_FISCAL_ADAPTER` | str | — | `shopman.shop.adapters.fiscal_simulated.SimulatedFiscalBackend` responde como a SEFAZ sem rede, em homologação |

- **Relógio:** `clock` contém um instante ISO 8601 com fuso (`2026-11-23T15:50:00-03:00`).
  O relógio vale esse instante no momento da gravação do arquivo e anda dali no ritmo
  real; gravar de novo é outra viagem, sem reiniciar. Sem arquivo, ou vazio, é a hora
  real. Muda `timezone.now` e tudo que passa por ele; quem lê `datetime.now()` direto
  segue a hora real.
- **Nota simulada:** toda emissão autoriza, com número sequencial e chave de 44 dígitos
  válida. `fiscal.json` com `{"deny_next": 1, "error_message": "Rejeição 778: ..."}`
  recusa a próxima emissão com esse motivo; a seguinte (o "Reprocessar NFC-e") autoriza.
  Sem XML nem DANFE hospedados.

⚠️ **Só na pilha local.** O settings recusa subir com `TEST_STACK_CONTROL_DIR` fora de
`DJANGO_DEBUG=true` ou em produção; o simulador fiscal fora de DEBUG é `SHOPMAN_E029`; e
os dois são portas de teste abertas no `SHOPMAN_E027`.

### Webhook

**Dict:** `SHOPMAN_WEBHOOK = {}`

| Setting | Tipo | Default | Descrição |
|---------|------|---------|-----------|
| `AUTH_TOKEN` | str \| None | `None` | Token de autenticação para webhooks |
| `DEFAULT_CHANNEL` | str | `"whatsapp"` | Canal padrão do webhook |
| `AUTH_HEADER` | str | `"X-Webhook-Token"` | Header HTTP de autenticação |

### ManyChat

Settings flat usados pela integração ManyChat:

| Setting | Tipo | Default | Descrição |
|---------|------|---------|-----------|
| `MANYCHAT_API_TOKEN` | str | `""` | Token da API ManyChat para chamadas outbound Shopman -> ManyChat. Não autentica chamadas inbound do ManyChat |
| `MANYCHAT_WEBHOOK_SECRET` | str | `""` | Segredo HMAC para webhooks inbound do ManyChat. Não envia mensagens outbound |
| `MANYCHAT_SUBSCRIBER_RESOLVER` | str | `shopman.guestman.contrib.manychat.resolver.ManychatSubscriberResolver.resolve` | Callable para resolver telefone/customer em subscriber_id ManyChat |
| `MANYCHAT_WHATSAPP_ID_FIELD_ID` | str | `""` | ID do Custom User Field que espelha `WhatsApp ID`; usado antes de `phone` para localizar subscribers WhatsApp-only |
| `MANYCHAT_API_BASE` | str | `https://api.manychat.com/fb` | Base URL da API ManyChat |
| `MANYCHAT_API_TIMEOUT` | int | `15` | Timeout em segundos das chamadas ManyChat |
| `SHOPMAN_MANYCHAT` | dict | derivado das envs acima | Configuração canônica consumida por `notification_manychat` e `otp_manychat` |
| `MANYCHAT_FLOW_MAP` | dict | — | Mapa de evento → flow ID do ManyChat |

Para `POST /api/auth/access/create/` originado do ManyChat, use
`DOORMAN_ACCESS_LINK_API_KEY` via header `X-Api-Key` ou `Authorization: Bearer`.
Esse segredo pertence ao Doorman, nao ao ManyChat API token.

### Marketing — execução, URLs, mídia e assistência

| Setting | Tipo | Default | Descrição |
|---------|------|---------|-----------|
| `SHOPMAN_MARKETING_BASE_URL` | URL | vazio | Host público do cockpit. Vazio remove o atalho da Central/Admin em vez de criar link morto. |
| `SHOPMAN_MARKETING_OUTBOX_CONSUMER_ENABLED` | bool | `false` | Autoriza somente o handoff da outbox transacional. Não autoriza tentativa de provider. |
| `SHOPMAN_MARKETING_DELIVERY_CONSUMER_ENABLED` | bool | `false` | Autoriza a passada de entrega de destinos, que roda dentro do `maintenance_worker` (sem componente próprio). Ainda exige adapter configurado e pronto. |
| `SHOPMAN_MARKETING_DELIVERY_ADAPTERS` | dict por plataforma | `{}` | Registro Python dos adapters de entrega. Ausência deixa a plataforma indisponível; não existe fallback entre plataformas. |
| `SHOPMAN_MARKETING_WHATSAPP_DELIVERY_ENABLED` | bool | `false` | Registra `marketing_delivery_whatsapp` em `SHOPMAN_MARKETING_DELIVERY_ADAPTERS`: campanha de WhatsApp aprovada passa do ledger durável ao ManyChat. Não decide quem recebe — isso é `SHOPMAN_MARKETING_WHATSAPP_MODE`, conferido de novo na última porta. `settings_marketing_demo` mantém o simulador local. |
| `SHOPMAN_MARKETING_WHATSAPP_MODE` | `blocked` \| `canary` \| `open` | `blocked` | Abertura do Marketing por WhatsApp (campanha e "Me avise"). `canary` e `open` exigem cache compartilhado (Redis); com cache local o estado fica bloqueado. Valor desconhecido conta como `blocked`. Ver ADR-009 (emenda 17/09). |
| `SHOPMAN_MARKETING_WHATSAPP_CANARY_CUSTOMER_REFS` | CSV de `customer_ref` | vazio | Contatos que recebem no modo `canary`. Vazio mantém o bloqueio. Assinatura anônima nunca entra. A tela mostra só a contagem. |
| `SHOPMAN_MANYCHAT_FLOW_SETTLE_SECONDS` | int | `120` | Janela de assentamento de uma mensagem com flow: o assinante fica reservado no cache e outra mensagem com flow para ele volta depois (`subscriber_busy`). Zero, negativo ou inválido volta ao padrão. |
| `SHOPMAN_MARKETING_TARGET_HMAC_KEY` | segredo | vazio | Chave exclusiva para fingerprint de destino. Vazio bloqueia a materialização segura. Nunca reutilizar `DJANGO_SECRET_KEY`. |
| `SHOPMAN_MARKETING_TARGET_HMAC_KEY_VERSION` | int | `1` | Versão monotônica para rotação da chave sem reescrever histórico. |
| `SHOPMAN_MARKETING_TEST_TARGETS` / `SHOPMAN_MARKETING_TEST_TARGETS_JSON` | mapa / JSON | `{}` | Catálogo server-side de alvos sandbox ou com posse verificada. A API devolve ref/label, nunca recipient. |
| `SHOPMAN_MARKETING_MEDIA_HOSTS` | CSV de hosts exatos | vazio | Hosts HTTPS controlados cujas imagens podem aparecer no browser do operador e ser entregues a providers. O host de `SHOPMAN_STOREFRONT_BASE_URL` entra automaticamente. Wildcards, URLs completas, portas e IPs privados são inválidos. |
| `SHOPMAN_MARKETING_AI_ASSIST_V2` | bool | `false` | Exibe assistência de texto somente quando a policy abaixo também está aprovada. Nunca publica. |
| `SHOPMAN_MARKETING_AI_PROVIDER_POLICY_APPROVED` | bool | `false` | Registro do gate humano de retenção/no-training/transferência do fornecedor. Credencial sozinha não habilita. |
| `SHOPMAN_MARKETING_AI_TIMEOUT_SECONDS` | float | `12` | Timeout da sugestão; falha preserva o rascunho do operador. |

Links de campanha não têm allowlist separada: são restritos ao mesmo origin de
`SHOPMAN_STOREFRONT_BASE_URL`, nas rotas canônicas de produto/oferta, sem query ou
fragment. Mídia aceita somente HTTPS em host confiável (ou caminho relativo local),
sem credenciais/porta/fragment; query é limitada a parâmetros de transformação de
imagem. O default vazio bloqueia mídia externa nova em vez de confiar no host digitado.

Os dois consumers são switches separados por desenho: `true/false` não substitui
capability, consentimento, prontidão, CAS, idempotência, freeze ou limites. Simulação,
bypass de horário e catálogo de fluxos locais vivem somente em
`config.settings_marketing_demo`; não são knobs de deploy público. Owner, failsafe e
revisão de cada flag estão no
[`contrato da superfície Marketing`](marketing-surface-contract.md#flags-e-configuração-segura).

---

## Shop (Loja)

**App:** `shopman/shop/`
**Model:** `Shop` (singleton via `Shop.load()`)

A loja é configurada via Admin — não há settings no `settings.py`. O model `Shop` armazena:

| Campo | Tipo | Descrição |
|-------|------|-----------|
| `name` | str | Nome completo da loja |
| `legal_name` | str | Razão social |
| `document` | str | CNPJ |
| `phone` | str | Telefone principal |
| `default_ddd` | str | DDD padrão para normalização de telefones |
| `currency` | str | Moeda (default: `"BRL"`) |
| `timezone` | str | Timezone (default: `"America/Sao_Paulo"`) |
| `opening_hours` | JSON | Horários de funcionamento |
| `branding` | JSON | `brand_name`, `short_name`, `tagline`, `primary_color`, `background_color`, `logo_url` |
| `social` | JSON | `website`, `instagram`, `whatsapp` |
| `defaults` | JSON | `ChannelConfig` dict — defaults globais para canais (cascata) |

### Cascata de Configuração de Canal

**`ChannelConfig` é o mecanismo primário de configuração de canais.**

```
ChannelConfig efetivo = Channel.config ← Shop.defaults ← ChannelConfig.defaults()
```

Cada campo de `ChannelConfig` é resolvido na ordem: canal específico → defaults da loja → defaults hardcoded. Veja `ChannelConfig.for_channel()` em `shopman/shop/config.py`.

Não há dispatch por classes `Flow`; `lifecycle.py` usa `ChannelConfig.for_channel()` e phase handlers funcionais.

**Guia:** [lifecycle.md](../guides/lifecycle.md)

### ChannelConfig — Estrutura

| Seção | Campos principais | Descrição |
|-------|-------------------|-----------|
| `confirmation` | `mode` (immediate\|auto_confirm\|auto_cancel\|manual), `timeout_minutes`, `preorder_timeout_minutes` (encomenda para outro dia; sem chave vale o `timeout_minutes`) | Modo de confirmação |
| `payment` | `method` (cash\|pix\|card\|external ou lista), `timing`, `timeout_minutes`, `link_timeout_minutes` | Método e timing de pagamento; janela do link de pagamento do PDV (default 120 min, teto — o link vence antes se o compromisso do pedido chegar antes) |
| `stock` | `hold_ttl_minutes`, `safety_margin`, `planned_hold_ttl_hours` | Configuração de reservas |
| `notifications` | `backend`, `fallback_chain`, `routing` | Roteamento de notificações |
| `rules` | `validators`, `modifiers`, `checks` | Regras de negócio do canal |
| `lifecycle` | `transitions`, `terminal_statuses` | Overrides de máquina de estados gravados no snapshot |

### Promoções e Cupons

Configurados via Admin no model `Promotion` e `Coupon` (app `shop`):

| Model | Campos | Descrição |
|-------|--------|-----------|
| `Promotion` | `type` (percent\|fixed), `value`, `valid_from`, `valid_until`, `skus`, `collections`, `min_order_q` | Promoção automática ou por cupom |
| `Coupon` | `code`, `promotion` (FK), `max_uses`, `uses_count` | Cupom que ativa uma promoção |
