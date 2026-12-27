# Pré-flight de go-live

> Verificações antes do corte. Estado, owner e evidência ficam somente na
> [matriz canônica](../plans/GO-LIVE-READINESS-PLAN.md). Este runbook não contém
> cronologia nem autoriza efeitos externos.

## Pré-condições

- commit candidato e ambiente alvo identificados;
- fases, domínio comercial e escopo v1 aprovados pelo owner;
- cada integração aplicável classificada na
  [matriz de credenciais](../plans/GO-LIVE-CREDENTIALS-MATRIX.md);
- incident commander, janela e canal de comunicação definidos;
- autorização contextual reservada para qualquer pagamento, estorno, emissão
  fiscal, envio ou corrida real.

Se qualquer pré-condição estiver ausente, registrar `PENDENTE`, `BLOQUEADO` ou
`DESCONHECIDO` na matriz e parar.

## 1. Identidade da release

- [ ] `git rev-parse HEAD` coincide com o SHA candidato da matriz.
- [ ] Gates exigidos pelo branch estão verdes no PR/merge group.
- [ ] `Deploy Images` produziu manifesto para o SHA correto.
- [ ] O deployment do ambiente nasceu depois do manifesto e ficou `ACTIVE`.
- [ ] `Pre-go-live Smoke` terminou no mesmo SHA.

## 2. Runtime e migrations

- [ ] `make test-migrations` e `make production-contract` verdes.
- [ ] `make production-readiness target=1 context=shopman-do-app-admin` verde
  contra o app vivo (spec via `doctl`, só leitura, mais `/health/` e `/ready/`);
  e `make production-readiness read_only=1` no banco alvo, com evidência
  externa e QA exigidas pelo perfil.
- [ ] `/ready/` confirma banco, cache, migrations e workers/filas.
- [x] Pool PgBouncer do banco do app com **10** conexões, modo transaction: feito no painel em 26/12/2026, 19h47 (a conta:
  [deploy-digitalocean](../guides/deploy-digitalocean.md#quantas-conexões-o-balcão-pede-medido-em-21122026-l152)).
  O `production-readiness target=1` acusa `target.db_pool` e imprime o comando
  `doctl --context shopman-do-app-admin databases pool update dd2ca658-a9bd-4188-8b8a-9eea6618b7c3
  shopman-staging-pool --size 10 --mode transaction --db shopman --user shopman`, mas o
  token desse contexto dá **403** nele (medido em 22/12/2026 02:22Z; o `pool get` passa).
  O caminho que existe é o painel, com o dono logado: Databases →
  `shopman-staging-postgres` → Connection Pools → `shopman-staging-pool` → Edit →
  10, modo transaction, conferindo o nome duas vezes. Fora de qualquer ensaio que use o
  pool; depois, conferir `doctl databases pool get` (tamanho 10), `/ready/` em 200 e o
  `target.db_pool` em `[OK]`. Voltar é o mesmo gesto com 5. Se o cutover §0b restaurar para um cluster novo, o pool vem com o tamanho
  da origem; conferir no cluster que o app usa.
- [ ] `git tag -l go-live-v1` e o estado da ADR-015 coincidem com a matriz.
- [ ] Qualquer plano de migration foi classificado como aditivo, backfill ou
  contract antes do deploy.

Não executar reset/squash como “limpeza”. Se houver decisão específica de
compactação no corte, ela exige plano próprio, backup, restore ensaiado e
autorização.

## 3. Recuperação

- [ ] Política real de backup/PITR identificada no ambiente alvo.
- [ ] Referência/ponto de restauração pré-corte registrado sem segredo.
- [x] Restore ensaiado em destino isolado; RTO/RPO e validação de dados anexados.
  01/10/2026: fork pelo painel em cerca de 7 min, ponto mais recente (RPO de minutos), 191
  tabelas conferidas, 0 migração pendente. Evidência: [backup-e-restore.md §1b](backup-e-restore.md).
  16/12/2026: de novo pelo painel, RTO medido de 5 min 36 s até `online` e 7 min 44 s até o
  dado conferido, 243 tabelas, 0 migração pendente. Evidência: [Ensaio de 16/12/2026](backup-e-restore.md#ensaio-de-16122026).
  Reapontar o app para o cluster restaurado não foi ensaiado.
- [ ] Deployment anterior e procedimento de rollback identificados.
- [ ] [Rollback de deploy](rollback-de-deploy.md) revisado pelo incident commander.

## 4. Integrações externas

> ⛔ **Pix real ensaiado ANTES da virada, não no dia dela.** Efí, Stripe e Focus
> são as últimas chaves a **LIGAR**, não as últimas a **ENSAIAR**.
>
> - [ ] **Ensaio do Pix real no alpha:** Pix em `payment_efi` com
>   `EFI_SANDBOX=true` **e** `SHOPMAN_EXPOSE_MOCK_CAPTURE=false`. Com isso o
>   botão público "Simular pagamento" (o cliente quita o próprio pedido) fecha
>   **por construção**: `mock_capture_allowed`
>   (`shopman/shop/services/payment.py`) exige que o adapter efetivo do método
>   seja o simulado. Não basta desligar só a flag: perde-se o ensaio. Prova
>   esperada: um Pix de sandbox cobrado, webhook recebido, pedido pago pelo
>   caminho real, e a tela de Pix sem o botão.
> - [ ] **Rotacionar `EFI_WEBHOOK_TOKEN` antes de ligar a Efí de produção**
>   (D22, [PENDING-DECISIONS](../reports/go-live-acceleration-20260930-diag/PENDING-DECISIONS.md)):
>   o token atual é de sandbox e, em produção, é a autenticação única do
>   webhook. Rotacionar = trocar o segredo e recadastrar a URL na Efí.
> - [ ] Stripe (`sk_test_`/webhook de teste) e Focus (homologação) exercidos
>   no alpha pelo caminho real antes de trocar para as chaves de produção.
>
> Origem: D-006 em [DECISIONS](../coordination/DECISIONS.md) (Pix simulado
> permanece no alpha por decisão do dono, aceitável em alpha e **bloqueador em
> produção**). Enquanto este item não estiver `VERIFICADO`, o cutover para na
> regra de parada.

Para cada integração aprovada no escopo v1:

- [ ] nome da credencial declarado no secret store correto;
- [ ] adapter selecionado e boot gate aprovado;
- [ ] sandbox/homologação exercida, quando aplicável;
- [ ] webhook, replay/idempotência e evento fora de ordem verificados;
- [ ] reconciliação/dry-run sem divergência;
- [ ] fallback e kill switch conhecidos pelo operador.

Presença de variável, fixture ou teste hermético não fecha esses itens. Probes
com efeito real só acontecem com autorização explícita no momento da ação.

## 5. Segurança e operação física

- [ ] **antes do go-live**, trocar a senha provisória `admin/admin` do Admin de
  produção por uma credencial forte do dono. Decisão de 29/10/2026: ela pode
  permanecer durante o alpha, mas a troca é bloqueador obrigatório do corte;
- [ ] enrollment/recovery de 2FA concluído antes de qualquer flag global;
- [ ] ingress/admin aprovado; origem e proxy validados;
- [ ] alerta sintético recebido por pessoa autorizada;
- [ ] QA física de loja, operador, cozinha e gerente anexada com data/dispositivo
  (roteiro: [qa-fisica-e-canario.md](qa-fisica-e-canario.md));
- [ ] impressão, gaveta, som e rede degradada testados no equipamento real;
- [ ] catálogo, estoque, preços, parâmetros fiscais e validade aprovados pelos
  respectivos owners.

## 6. Resultado

Atualizar a matriz canônica. Só abrir o [cutover](go-live-cutover.md) quando toda
linha aplicável estiver `VERIFICADO` ou `N/A`. CI verde isoladamente não atende
este critério.
