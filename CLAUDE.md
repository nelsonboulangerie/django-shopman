# CLAUDE.md: Django Shopman

Regras para todo agente (Claude, Codex, quem for) e para humano. `AGENTS.md` é link para este
arquivo. Cada regra aqui é curta; o detalhe mora no documento citado.

## 1. Princípios do dono (valem acima de tudo)

0. **Omotenashi-first e Kaizen-first, em toda linha** ([Constituição §0](docs/constitution.md#0-princípios-do-produto), ADR-053). Antes de
   qualquer edit, responda: a pessoa que está ali entende na hora, sabe o que fazer e nunca
   fica sem saída? O que este gesto gera vira fato (quem, quando, por quê) que alimenta uma
   decisão melhor, ou se perde? Não é roupa nem copy: são as invariantes O1 a O6 e K1 a K6 de
   `docs/reference/principios-omotenashi-kaizen.md`, travadas por `make constitution-guards`,
   pelo catálogo de fatos (`docs/reference/fact-catalog.json`, modelo novo nasce
   classificado) e pelos guardrails do operator-kit. Lacuna nova reprova; dívida só encolhe.
1. **Sem gambiarra.** Solução super simples, robusta e elegante. Core enxuto, agnóstico e
   flexível. Mínimo por desenho, nunca por preguiça.
2. **Conserte na camada certa, não onde o sintoma apareceu.** Antes do primeiro edit de código,
   escreva a decisão de camada (o hook `scripts/layer_decision_guard.py` barra até isso existir)
   e a repita na seção `## Camada` do PR:
   `Camada:` onde o problema mora · `A base já resolve:` o que o Core ou o framework já oferecem
   · `Por que não é remendo:`.
3. **Confie no Core, desconfie da sua compreensão.** Se parece que o Core não resolve, leia os
   services, handlers e testes até achar onde ele resolve. Mudança em `packages/` só com prova
   escrita de que o Core não resolve.
4. **Não invente:** nem feature durante refatoração, nem jargão, nem problema sem consultar
   ADRs e o estado atual.
5. **Comércio conversacional:** o produto é o framework genérico
   (`packages/conversational-commerce`); a Concierge (Nice) é a primeira instância, e é só
   perfil, portas e frases da casa. Antes de mexer em qualquer um dos dois, leia
   `docs/research/INTELIGENCIA-COMERCIO-CONVERSACIONAL-v2.md` (§0, §1.3, §4.1, §4.3, §4.6) e
   `docs/research/2026-11-30-concierge-clausulas-petreas.md`. Plano vigente:
   `docs/plans/CONCIERGE-RECONSTRUCAO-PLANO.md`.

## 2. Repositório compartilhado

Várias sessões trabalham ao mesmo tempo. O checkout principal é chão comum.

- **Escreveu, entrou num worktree antes** (`EnterWorktree`). No principal só se lê, busca,
  testa e roda `git status/log/diff`. O hook `~/.claude/hooks/guard-paralelo.sh` bloqueia o
  resto ali; se ele barrar, entre no worktree, nunca o contorne.
- **No principal, `git add` só de arquivo nomeado.** Nunca `-A`, `.`, `-u` ou diretório.
- **`git stash` é do repositório inteiro.** Use `git diff > /tmp/x.patch` ou branch de rascunho.
- **Scratchpad é da worktree pai**, dividido entre agentes: nome único por frente
  (`pr888-nota.md`, nunca `pr.md`) e releia antes de publicar.
- **Migração:** antes do PR, `ls <app>/migrations | sed 's/_.*//' | sort | uniq -d` (número
  repetido só acusa no `migrate`).
- **PR `CONFLICTING` não dispara workflow.** Ausência de check é bloqueio:
  `gh pr view <N> --json mergeable`. "Na fila" é `autoMergeRequest` ligado (esperando os
  checks) ou, depois que entrou, `mergeQueueEntry` no GraphQL, quando o `autoMergeRequest`
  fica vazio.
- **`pg_dump`/`pg_restore` do alpha só pela conexão direta** (porta `25060`, banco `shopman`).
  Pelo pool (`25061`) quebra o `directive-worker`.
- **Teste na worktree pelo `make`** (ele põe a worktree no `PYTHONPATH` e usa a `.venv` da
  raiz; `python3 scripts/local_ci.py origin` prova de onde o código vem). Fora do `make`, `PYTHONPATH` e `PYTHON` explícitos. Django só por
  `.venv/bin/python manage.py`, nunca o `python` global.

**Coordenação.** Antes de agir e ao relatar: `make inflight` (`make audit-branches` vê só branch remota),
`git worktree list`, `gh pr list`. Trabalho
de agente externo costuma morar numa worktree sem PR: liste os arquivos dele antes de dividir.
O checkout principal pode estar muito atrás do `main`: pergunte ao ref, não ao arquivo. Uma
tarefa = um branch = um PR; paralelismo é bem-vindo (diga no relatório como dividiu), dois
trabalhos no mesmo branch não. Confira se o `main` já resolveu. Conflito se resolve no seu branch. PRs da mesma frente que tocam os mesmos arquivos e entrariam em série (Dependabot incluído) se juntam num PR só ou se empilham, com o conflito resolvido na hora; o Chefe acha isso a cada ronda e não pergunta ao dono. Branch na fila recusa push: ajuste é PR
de seguimento. Sessão sugerida (chip) só para o que não tem dono: antes de sugerir ou aceitar,
confira PR aberto e sessão viva; se já tem dono, não sugira (escreva no PR dele) e dispense o
chip que duplica; sugestão obsoleta se retira. Retrato/baseline visual só regera
quem tem o browser da CI, numa sessão só.

## 3. A esteira: aprovado vira commit, push, PR e fila no mesmo turno

- **Aprovação ou pedido do dono autoriza a esteira inteira:** commit, push, PR, fila, deploy (push no
  `main` é o deploy do alpha). Não pergunte "posso commitar?". **Trilho rápido, até a tag `go-live-v1`:** conserto é UM PR (ficha `"trilho": "rapido"` já FECHADA, aceite e código), a CI prova vermelho-verde e o `make ready` não pede preflight (`ESQUEMA-CHEFE-REVISOR-EXECUTOR.md` §3.8).
- **Pede a palavra do dono:** reseed do alpha; credencial dele; decisão de produto ou de
  escopo; apagar dado ou branch não comprovadamente redundante. Publique o que existe e
  escreva a pergunta no relatório, com o número do PR.
- **Local leve, preflight na nuvem:** `make check-fast` a cada iteração; o preflight pesado
  roda na nuvem: `git push origin HEAD:refs/heads/ci-preflight/<nome>`; com o run verde,
  `make ready pr=<N>` enfileira (exige árvore limpa, push feito, corpo do PR aprovado e
  preflight verde da árvore exata do HEAD, da nuvem ou local). Exceção declarada, só por urgência, agente sem
  ambiente local ou PR só de docs: `make ready pr=<N> sem_preflight="motivo"`; no `gh` direto,
  `SHOPMAN_SEM_PREFLIGHT="motivo" gh pr merge <N> --auto`. Detalhe:
  `docs/plans/CI-DX-LOCAL-FIRST-PLAN.md`. CI leve no PR, pesada na fila:
  `docs/reference/ci-escopo.md`.
- **Corpo do PR:** `Compromisso: DEV-AAAA-NNN`, `## Camada` (PR de código) e
  `## Ficou de fora` (`nada`, ou um item por linha com `#issue` de label `ficou-de-fora`: o que
  falta, por quê, de qual PR, quando está pronto), aberta no mesmo turno. Quem fecha a issue é o PR que faz o trabalho
  (`Closes #N`); decidir não fazer nunca é issue fechada como `not planned`. Os três são checados na CI e no
  `make ready`.
- **Nenhum turno termina com trabalho dormente.** Cada frente fica, e o relatório diz qual com
  o número do PR: mergeada · na fila · PR vermelho com causa e próximo passo · esperando
  decisão do dono com PR (draft) aberto. Trabalho parcial vira PR draft `WIP:`. O hook de
  `Stop` (`scripts/esteira-stop-hook.sh`) cobra isso uma vez por turno; a segunda tentativa
  passa só se o pendente foi dito e o trabalho está publicado. Não o contorne: publique.
- **Relate fato:** saída de comando, não contagem. Estimativa nunca aparece como medida.
  Evidência local nunca dispensa check remoto.
- **Desempenho da suíte é decisão guardada:** teste que roda o `seed` completo conta em
  `scripts/test-cost-baseline.json` (`make test-cost`); shards por peso
  (`scripts/test_shards.py`); teto da fila em `scripts/ci-time-budget.json`. Afrouxar é
  decisão escrita no PR.

## 4. A solicitação: a fala do dono vira linha antes do primeiro edit

`make intake q="<as palavras dele, literais>" dono="Engenharia"` devolve o `DEV-AAAA-NNN` que o
PR cita (se virar issue, cite o número na linha). O relatório final lista os IDs tocados e o
estado de cada um. A regra de adiamento mora no `## Ficou de fora`; não a repita no corpo. Um arquivo por entrada em `docs/coordination/commitments/` (regras no `README.md`
dali; nada de índice commitado: `make commitments-index`). Pedido que não virou trabalho também
é linha. `make commitments` mostra o vencido; o ritual de revisão é do Chefe, e
item sem ninguém assumindo é `BLOQUEADO`, não `ABERTO`.

## 5. Mapa

Árvore completa: `README.md`; superfícies: `surfaces/registry.json`; termos:
`docs/reference/glossary.md`.

- `packages/`: os cores pip-instaláveis, sem dependência entre si (`offerman` catálogo,
  `stockman` estoque, `craftsman` produção, `orderman` pedidos, `guestman` clientes,
  `doorman` auth, `payman` pagamento, `buyman` compras, `fiscalman` fiscal, `cashman` caixa,
  `watchman` saúde, `refs`, `utils`) e `conversational-commerce` (Python puro, só stdlib, K38).
- `shopman/shop`: orquestrador. O lifecycle é config-driven por `ChannelConfig` (sem classe nem
  herança de lifecycle); services usam o Core por adapters (`get_adapter`, trocáveis por
  settings); regras configuráveis por `RuleConfig`. `Promotion`, `Coupon` e `DeliveryZone`
  e `DeliveryDistanceBand` moram em `shop/models/`.
- `shopman/storefront` (`/api/v1/`) e `shopman/backstage` (`/api/v1/backstage/`, SSE em
  `/events/`): APIs JSON e projections, **sem HTML** (exceto o Admin/Unfold). As telas são os
  apps Nuxt de `surfaces/`, via BFF. Os apps de operador estendem a layer `operator-kit`
  (o Storefront não); o roteamento por host é do `operator-router` (`groups.json`).
- `config/`: projeto Django; o `seed` mora só em `config/management/commands/`.
- **Tenant = config + dados + marca, zero código.** "Nelson" é a `Shop` + dados + assets +
  settings do deployment.
- **Dependência:** `storefront → shop ← backstage`; `shop → packages`; storefront e backstage
  nunca se importam; cores nunca se importam.
- **Efeito em outro app** (lei: ADR-001; exemplos: `docs/guides/lifecycle.md`): anunciar sem
  esperar retorno é **signal**; retorno síncrono é **adapter/Protocol**, só com duas
  implementações reais; comando assíncrono confiável é **Directive** (ADR-003). Backend de
  escrita plugável onde um signal basta é proibido; seam de leitura só com consumidor real.

## 6. Core é sagrado

1. Não adicione campo a modelo do Core sem necessidade comprovada: `Session`, `Order`,
   `Channel`, `Directive` já têm JSONField (`data`, `config`, `payload`, `snapshot`). Campo
   próprio só se discute para dado estrutural e consultado em escala.
2. Dado contextual mora no JSON, sem migração.
3. Chave nova em JSONField entra antes em `docs/reference/data-schemas.md`.
4. `CommitService` é o contrato Session→Order: chave nova se propaga na lista de `_do_commit()`.

## 7. Convenções

**Nomes e dados**
- `ref`, não `code` (exceções: `Product.sku`, `WorkOrder.code`). Dinheiro em centavos inteiros,
  sufixo `_q`.
- Identificador em inglês. Três exceções que são regra: `cpf`/`cnpj`/`cep`; prosa (docstring,
  comentário, copy) em português; campo de API de terceiro fica com o nome dele e morre na
  entrada (o `valor` da Efí vira `amount`).
- Chaves de projection em inglês; mudança de contrato é BE+FE atômica.
- Até o `git tag go-live-v1`: rename zera tudo (sem resíduo, sem alias). Depois, expand-contract
  (ADR-015).
- Confirmação otimista: o pedido se confirma se o operador não cancelar no prazo.

**Catálogo e compra**
- Offerman tem só o que se vende; insumo fica em Stockman/Craftsman.
- Comprável (`buyman.Material`) e vendável (`offerman.Product`, decisão explícita) são dois
  cadastros do mesmo SKU, com a mesma unidade e o mesmo estoque (trava SHOPMAN_W015). Os gestos
  se chamam "Permitir revenda" (Compras, pede só o preço, maior que zero) e "Permitir compra" (Catálogo). Não
  existe marca de "revenda" no produto. O Compras recebe sempre pelo cadastro de compra; SKU com
  ficha ativa é produzido aqui e não entra pela compra. "Vendido por peso" é
  `Product.unit == "kg"`: o preço vira "Preço por kg" e o item fica só no balcão.

**URL**
- Inglês nas superfícies de operador, Admin, SSE e APIs, sem exceção por tela. Antes do
  go-live, rota renomeada não ganha redirect e não se cria 301; depois, vale o ADR-015.
- O Storefront fala português (decisão do dono): `/conta`, `/entrar`, `/sacola`, `/finalizar`,
  `/produto/<sku>`, `/pedido/<ref>`, `/privacidade`, `/termos`, `/documentos-legais/…`. A API
  dele (`/api/v1/storefront/…`) é inglês.
- É sobre o caminho: o texto da tela continua em português. Subdomínio é hostname (DNS), não
  URL.

**Palavras e copy**
- "Dispositivo" é o que o operador segura; "maquininha" é a do cartão. "Aparelho" não existe,
  nem em código, nem em comentário. O Storefront é exceção inteira (diz "aparelho" ao cliente).
  Troca mecânica não serve: leia a linha e escolha. Travas:
  `shopman/backstage/tests/test_vocabulario_de_tela.py` e
  `surfaces/operator-kit/tests/guardrails.vocabulary.test.ts`.
- Caixa: "Saída de caixa" / "Entrada de caixa" (`cash_out`/`cash_in`); sangria e suprimento só
  como `kind` da API.
- Copy: primeiro inequívoca, depois curta (`docs/reference/omotenashi-copy.md`). Vocabulários
  fechados: `docs/reference/suite-vocabulary.md`.
- Nenhum texto visível ao usuário usa travessão, inclusive default, seed e notificação.
- Erro JSON das APIs: `{detail, field, errors}` (`docs/reference/errors.md`).

**Configuração e superfícies**
- Configuração de loja não entra por env nem `settings` (ADR-042): mora na `Shop`, no
  descritor `config/instances/` ou no cofre. Trava: `scripts/check_tenant_config.py`.
- Uma versão só por pacote compartilhado em `surfaces/`, a mais alta, em faixa e lock (trava
  `make test-surface-versions`; exceção declarada no `EXCEPTIONS` do guard).
- Superfície nova nasce por `make new-surface` (registro em `surfaces/registry.json` e em todo
  lugar que enumera superfícies; trava `make test-surface-registry`).
- Tempo real por SSE sobre um fetch canônico, que segue sendo a verdade; poll só como queda.
  Canal nomeado com permissão no `ShopmanChannelManager`, proxy pelo `proxyEventStream` do BFF
  (ADR-016).
- Sequência de blocos usa `useNextFocus` (nunca `scrollIntoView` ad hoc); conteúdo abaixo da
  dobra usa `<MoreBelow />` (contratos no `surfaces/operator-kit/README.md`).
- Envelope de segurança das superfícies de operador é opt-in do `operator-kit`; o Marketing é o
  piloto e não se enfraquece para imitar os outros (ADR-038).
- Marketing: leia `docs/reference/marketing-surface-contract.md` antes de mexer; rode
  `make marketing-docs`.
- Telas Admin/Unfold (as únicas Django-rendered): HTMX fala com o servidor, Alpine cuida do DOM;
  nunca `onclick=`, `onchange=`, `document.getElementById`, `classList.*` (exceção: API do browser sem
  equivalente Alpine, como IntersectionObserver e clipboard).

## 8. Admin/Unfold

Backstage novo nasce no Admin/Unfold (POS e Storefront são exceções). Antes de tocar em
`admin_console`, `shopman/backstage/admin/`, `contrib/admin_unfold` ou template Admin de pacote,
leia `.codex/skills/unfold-admin-canonical/SKILL.md` e os três documentos que ele cita.
Componente canônico vence classe copiada; componente se chama por
`{% component "unfold/components/..." %}` (incluir direto é bypass); modal só por
`BaseDialogForm`, sem overlay novo; página custom segue `UnfoldModelAdminViewMixin`, estende
`admin/base.html` e consome uma projection registrada. Superfície legado pode existir, não
crescer. Antes do PR: `make admin`
(`make admin url=/admin/...` para iterar).

## 9. Comandos

`make test` · `make test-<core>` · `make test-framework` · `make test-conversational-commerce`
· `make lint` · `make run` (localhost:8000) · `make seed` · `make migrate` · `make admin` ·
`make check-fast` · `make preflight` · `make ready pr=<N>` · `make intake` · `make inflight`.
Lista completa: `docs/reference/commands.md`.

## 10. Leia antes de mudar

- Quem assume o cargo de Chefe lê `docs/plans/ESQUEMA-CHEFE-REVISOR-EXECUTOR.md` e roda `make estado`.
- Chaves de JSONField: `docs/reference/data-schemas.md`.
- Arquitetura do orquestrador: `docs/guides/lifecycle.md`.
- Projections: `docs/reference/projection-contracts.md`.
- Produção e upgrades depois do go-live: `docs/guides/production-upgrades.md`.
- Índice de toda a documentação: `docs/README.md`.
