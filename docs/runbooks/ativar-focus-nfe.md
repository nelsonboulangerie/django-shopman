# Runbook — Ativar Focus NFe (NFC-e): homologação → produção

> Passo-a-passo objetivo para ligar a emissão de NFC-e via Focus NFe. A "parte de regra"
> (CFOP 5102/5405, CSOSN 102/500, PIS-COFINS 99) já está aplicada e validada pelo contador
> — ver [fiscal-parametrizacao-nfce](../reference/fiscal-parametrizacao-nfce.md). Este runbook
> cobre só **conta + credenciais + ligar no ambiente**.

## Bucket 1 — Lado Focus NFe + SEFAZ (Pablo + contador)

Pré-requisitos que vivem **no painel da Focus / na SEFAZ**, não no nosso env:

1. **Reativar a conta Focus NFe.**
2. **Certificado digital A1 (eCNPJ)** — *só A1* (A3 não serve: servidores em nuvem). Upload no painel da Focus.
3. **Cadastrar a empresa** no painel: CNPJ, **Inscrição Estadual** ativa, regime = Simples Nacional
   (casa com os CSOSN 102/500 definidos pelo contador).
4. **CSC + ID do CSC** (SEFAZ-PR) — contador solicita online; cadastrar token+ID no painel Focus.
   É o que gera o **QR Code** da NFC-e (sem ele a nota sai, mas o consumidor não valida o QR).
5. **Tokens da API** no painel Focus: um de **homologação** (até a virada) e um de **produção** (do dia D em diante).

### Série e numeração, antes da primeira nota de produção

O Shopman não numera a nota: manda sem número, e manda a série só se `FOCUS_NFE_NFCE_SERIE` existir
no ambiente (`fiscal_focusnfe.py`). Sem a variável, valem a série e o próximo número cadastrados na
Focus para o CNPJ, no ambiente de produção.

O sistema de caixa antigo já emitiu NFC-e por este CNPJ. A SEFAZ recusa número repetido na mesma
série. Antes da virada, quem tem login na Focus confere:

- [ ] a série da NFC-e de produção na Focus é uma que o sistema antigo **não** usou (o contador diz quais usou);
- [ ] ou, se for a mesma, o próximo número é maior que o último autorizado, e o sistema antigo parou de emitir;
- [ ] a comparação foi feita com o **último** cupom com nota de cada caixa do sistema antigo, depois da última venda nele;
- [ ] CSC e ID do CSC cadastrados no ambiente de **produção**, que são outros que não os de homologação.

A limpeza dos dados de teste não mexe na numeração: ela mora na Focus.

**Colidiu com a loja vendendo:** a venda está feita e a nota fica pendente. Corrigir a série ou o próximo número no painel
da Focus e tocar em "Reprocessar NFC-e" em cada pedido.

O comando `fiscal_probe_numbering` descobre o número livre emitindo e cancelando uma nota. Em produção é documento fiscal
real: só com a palavra do dono naquela hora.

## Bucket 2 — Ligar no ambiente (engenharia)

O **CNPJ emitente** vem automaticamente da config da loja (`Shop.document`, Admin → config da loja).
Só sobrescrever via `FOCUS_NFE_CNPJ_EMITENTE` se o emitente for diferente do CNPJ da loja.

### Até a virada (homologação)
No DigitalOcean → Apps → `shopman-nelson` → Settings → App-Level Environment Variables (Encrypt nos segredos):
```
SHOPMAN_FISCAL_ADAPTER=shopman.shop.adapters.fiscal_focusnfe.FocusNFeBackend
FOCUS_NFE_TOKEN=<token de homologação>     (Encrypt)
FOCUS_NFE_ENVIRONMENT=homologacao
# FOCUS_NFE_CNPJ_EMITENTE=                  # só se diferente de Shop.document
```
Redeploy → emitir uma **NFC-e de teste** (sem validade fiscal) para validar ponta-a-ponta.

### No dia D (produção)
Na mesma gravação do [delta do spec](go-live-delta-do-spec.md), nunca sozinhas: com `SHOPMAN_ENVIRONMENT=staging`
o `SHOPMAN_E027` recusa a publicação.
```
FOCUS_NFE_TOKEN=<token de produção>         (Encrypt)
FOCUS_NFE_ENVIRONMENT=producao
```
⚠️ Token de produção é **diferente** do de homologação. Não receber dinheiro real sem a NFC-e
saindo (gate de prontidão do alpha — ver [GO-LIVE-CREDENTIALS-MATRIX](../plans/GO-LIVE-CREDENTIALS-MATRIX.md) §3).

## Verificação

A prontidão `integration_readiness.focus_nfe_readiness` verifica adapter, token, CNPJ emitente e ambiente. O modo de staging recusa produção; o modo runtime em produção recusa homologação. O `check --deploy` incorpora essa última guarda por `SHOPMAN_E022`; não substitui a prontidão completa.

## Referências
- [GO-LIVE-CREDENTIALS-MATRIX](../plans/GO-LIVE-CREDENTIALS-MATRIX.md) — matriz por fase + gate do alpha
- [fiscal-parametrizacao-nfce](../reference/fiscal-parametrizacao-nfce.md) — CFOP/CSOSN/PIS-COFINS (contador)
- [Focus NFe — CSC](https://focusnfe.com.br/blog/o-que-e-token-csc/) · [A1 vs A3](https://focusnfe.com.br/blog/nfe-saibas-as-diferencas-entre-os-certificados-a1-e-a3/)


O `check --deploy` inclui a guarda de ambiente de produção `SHOPMAN_E022`. Para a verificação completa de credenciais, catálogo fiscal e evidência externa, execute também `make production-readiness`; aprovação estática não comprova autorização de uma NFC-e nem validade operacional do certificado instalado.
