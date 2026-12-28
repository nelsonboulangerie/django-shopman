# Fechamento do dia e sobras (por lote)

Guia operacional e de sistema: **informe de não vendidos** às cegas e o destino
das sobras decidido pelo **LOTE** (validade + conformidade), sem posição
especial de véspera.

---

## Ideia central

1. **Listagem / canal** definem *o que pode ser ofertado*.
2. **Fechamento do dia** registra *quanto sobrou fisicamente* na loja, **sem depender** do fechamento automático de vendas no caixa (informe **às cegas** em relação ao ticket — ver abaixo).
3. **A sobra não se move.** O que decide o destino é o lote de cada quant:
   - lote **não conforme** → write-off imediato (`perda_nao_conformidade:<data>`);
   - lote **vencido** para a data do fechamento (ou produto do dia sem lote, `shelf_life_days == 0`) → write-off (`perda_vencido:<data>`);
   - lote **com validade** → **fica onde está**, como lote datado na própria vitrine. No dia seguinte, o gate de validade por canal (`expiry_margin_days`, `sells_nonconforming`) e o preço por lote (`percent_for_lot`) decidem o que cada canal oferece e por quanto. Esse lote só vale para a VENDA do dia: ele nunca lastreia encomenda (`shop/policies/promise_expiry_margin.py`, #2693). Quem encomenda para uma data recebe da fornada planejada para ela.
   - a **peça começada** (0,8 do pão que virou croque) sai como perda junto com o lote que vence ou não é conforme, com o mesmo motivo, também quando a contagem é zero. Lote com validade guarda a sua. Vendido por peso não entra nessa regra;
   - o **reservado** não é baixado, e não impede o dia de fechar: fica no estoque, e o snapshot guarda quanto e de qual pedido (`reserved`). A linha do pedido, na lista dos que seguem abertos, diz o que está reservado e vence, também no pedido de outro dia.
4. Cada SKU fecha com uma **classificação**: `keep` (tudo fica), `expired` (tudo virou perda) ou `mixed` — o POS mostra "Fica / Parte vence / Vira perda".

---

## Qual dia se fecha

O dia que a tela mostrou: ela manda `closing_date`, e a régua mora em `closing_day()` (`shopman/backstage/services/closing.py`). Vale hoje ou ontem, ainda sem fechamento; sem o dia, ou com outro, o servidor recusa (409 `closing_day_refused`) e diz o que fazer. "Encerrar todos como não retirado" manda o mesmo dia e confere a lista dele.

A validade, a perda, a produção, os pedidos e o caixa se medem pelo dia do fechamento (`closing_date`), nunca pelo relógio na hora do toque. O movimento de estoque guarda a hora do toque; o dia da perda se lê do motivo (`loss_day()`).

O caixa segue a regra dele: o turno conta no dia em que **fechou**.

---

## Informe “não vendidos” (às cegas)

- O operador informa, **SKU a SKU**, apenas a quantidade que **sobrou fisicamente**.
- A tela não exibe saldo disponível, destino, perda ou classificação interna. Isso evita viés na contagem.
- O sistema decide automaticamente o destino da sobra pelas regras de lote acima.
- Esse número **não é validado** contra somatório de vendas do PDV no mesmo passo: é uma **conferência física** (o que ainda está na loja ao fechar).
- **Por quê?** Porque na prática há diferenças (amostras, erro de caixa, furto, ajuste manual). A auditoria cruzada (produzido vs vendido vs informado) é **relatório**, não bloqueio automático do formulário.
- **A contagem vira o estoque** (decisão do dono, 28/12/2026). O que falta sai e o que sobra entra como "Diferença de contagem no fechamento de DD/MM/AAAA", com quem contou e a hora; não é perda. O snapshot guarda a diferença em `qty_adjusted`.
- A falta sai do lote que vence antes; a sobra entra no mais novo. O reservado para encomenda não sai, e a encomenda já separada, fora da vitrine, não vira falta.
- Campo em branco não vale zero: o servidor recusa e pede o 0 digitado.

Se no futuro o produto exigir **confirmação explícita** do tipo “revisei todas as linhas” antes de gravar, isso será um requisito de UX no assistente de fechamento — hoje o registro é o snapshot em `DayClosing`.

---

## Exemplo: sobraram 10 pães de forma

1. No fechamento, o operador informa **10** em “sobraram” para esse SKU.
2. O sistema olha os lotes desse saldo:
   - 3 unidades de um lote marcado não conforme → `perda_nao_conformidade:<data>`;
   - o produto tem `shelf_life_days == 1` e o lote de hoje vence amanhã → as 7 restantes **ficam** na vitrine como lote datado.
3. **No dia seguinte**: o canal remoto só oferece o lote se a margem de validade do canal permitir; o balcão vende com o desconto congelado no lote (`percent_for_lot`). O que vencer morre no próximo fechamento como `perda_vencido`.

---

## O que o código já faz

| Peça | Onde |
|------|------|
| Tela de fechamento | Antesala do PDV: `surfaces/pos-nuxt/app/pages/session/closing.vue` |
| API (GET/POST) | `shopman/backstage/api/operations.py` → `DayClosingView` (`/api/v1/backstage/closing/`) |
| Registro auditável | `DayClosing` (`date`, `closed_by`, `data` = snapshot por SKU com `qty_kept`, `qty_expired`, `qty_nonconforming`) |
| Write-off por lote | `shopman/backstage/services/closing.py::_write_off_lots` (WASTE com motivo auditável) |
| Classificação por SKU | `keep` / `expired` / `mixed` — derivada do snapshot, exibida no POS |

Permissão: `shop.add_dayclosing`.

---

## Roadmap / lacunas (produto)

- **Relatório** produzido vs vendido vs não vendido informado vs perda — base para auditoria sem substituir o informe às cegas.
- **Superfície operacional**: antesala do PDV (`pos.<zona>/session/closing`), consumindo `GET/POST /api/v1/backstage/closing/` (mesma projection `build_day_closing()` e mesmo service). A tela Admin/Unfold foi removida (ADMIN-ROLE-PLAN WP-ADM-3); `DayClosingAdmin` mantém auditoria e histórico readonly.

---

## Leitura relacionada

- [Stockman](stockman.md) — posições, quants, movimentos.
- [Lifecycle](lifecycle.md) — orquestração de pedidos (independente do fechamento físico).
- `docs/reference/data-schemas.md` — chaves em `Order.data` / sessão quando necessário cruzar com vendas.
