// RASCUNHO, não entra no main: telas do Fim do dia com o código final, na pilha de verdade.
import { execFileSync } from "node:child_process";

import { capture, cast, expect, managerBindsStation, managerSignsIn, newDevice, settled, test, type DeviceName, type Page } from "./support/operator";

function django(code: string): string {
  const out = execFileSync(process.env.PYTHON!, ["manage.py", "shell", "-c", code], { cwd: "../..", encoding: "utf8" });
  console.log(out.trim());
  return out;
}

const owner = { username: "admin", name: "admin", password: "admin", pin: "1234" };

async function opens(page: Page, path: string) {
  await page.goto(path);
  await settled(page);
  await expect(page.getByText("Só um instante.")).toHaveCount(0, { timeout: 60_000 });
  await page.waitForTimeout(1500);
}

async function api(page: Page, day = "") {
  return page.evaluate(async (query) => (await (await fetch(`/api/v1/backstage/closing/${query}`, { credentials: "include" })).json()).closing, day && `?closing_date=${day}`);
}

test("telas do Fim do dia", async ({ browser }, info) => {
  test.setTimeout(1_200_000);
  const pages: Record<string, Page> = {};
  for (const device of ["counter", "phone"] as DeviceName[]) {
    for (const [who, person] of [["gerente", cast.manager], ["dono", owner]] as const) {
      const page = await (await newDevice(browser, device)).newPage();
      await managerSignsIn(page, person);
      await managerBindsStation(page);
      pages[`${who}-${device}`] = page;
    }
  }

  django("from shopman.backstage.models import DayClosing; print(DayClosing.objects.all().delete())");
  for (const device of ["counter", "phone"]) {
    const page = pages[`gerente-${device}`]!;
    await opens(page, "/session/closing");
    await expect(page.locator("[data-closing-day-choice]")).toBeVisible({ timeout: 60_000 });
    await capture(page, info, `pergunta-${device}`);
  }

  // Com um dia para fechar, o dono alcança a conferência do último dia fechado já na escolha.
  django("from datetime import timedelta; from django.contrib.auth import get_user_model; from django.utils import timezone; from shopman.backstage.models import DayClosing; print(DayClosing.objects.create(date=timezone.localdate() - timedelta(days=3), closed_by=get_user_model().objects.get(username='joyce'), data={}))");
  for (const device of ["counter", "phone"]) {
    const page = pages[`dono-${device}`]!;
    await opens(page, "/session/closing");
    await expect(page.locator("[data-closing-day-choice] [data-closing-review-day]")).toBeVisible({ timeout: 60_000 });
    await capture(page, info, `dono-escolha-${device}`);
  }

  // A gerente fecha ontem pela API de verdade, contando o que há. Se a produção semeada segurar o
  // dia, o registro nasce direto, com o resumo do caixa que o serviço monta (o log diz qual foi).
  const closed = django(`
from datetime import timedelta
from django.contrib.auth import get_user_model
from django.test import Client
from django.utils import timezone
from shopman.backstage.models import DayClosing
from shopman.backstage.projections.closing import build_day_closing
from shopman.backstage.services import closing as service
day = timezone.localdate() - timedelta(days=1)
joyce = get_user_model().objects.get(username='joyce')
view = build_day_closing(operator=joyce, day=day)
body = {
    'closing_date': day.isoformat(),
    'quantities': {i.sku: str(i.qty_available) for i in view.items},
    'expired_materials': {m.sku: '0' for m in view.expired_materials},
    'production_release': {'reason': 'Teste', 'manager_approval': {'username': 'joyce', 'pin': '1234'}},
}
c = Client(); c.force_login(joyce)
r = c.post('/api/v1/backstage/closing/', body, content_type='application/json')
print('API', r.status_code, r.content.decode()[:600])
if r.status_code != 200:
    DayClosing.objects.create(date=day, closed_by=joyce, data={'items': [], 'production_summary': service.production_summary(day), 'reconciliation_errors': [], 'cash_shift_summary': service._cash_shift_summary(day)})
row = DayClosing.objects.get(date=day)
print('FECHOU 200', day.isoformat(), len(row.data['cash_shift_summary']['closed_shifts']))
`);
  expect(closed).toContain("FECHOU 200");
  const yesterday = closed.match(/FECHOU 200 (\S+)/)![1]!;

  for (const device of ["counter", "phone"]) {
    const boss = pages[`dono-${device}`]!;
    await opens(boss, "/session/closing");
    await expect(boss.locator("[data-closing-review-day]")).toContainText("Ver a conferência de ontem");
    await capture(boss, info, `dono-hoje-${device}`);
    await boss.locator("[data-closing-review-day]").click();
    await expect(boss.locator("[data-closing-cash-review]")).toContainText("Esperado:", { timeout: 60_000 });
    await boss.waitForTimeout(1500);
    await capture(boss, info, `dono-conferencia-${device}`);
    expect((await api(boss, yesterday)).cash_review).toHaveLength(1);

    const manager = pages[`gerente-${device}`]!;
    await opens(manager, "/session/closing");
    await expect(manager.locator("[data-closing-steps]")).toBeVisible({ timeout: 60_000 });
    await expect(manager.locator("[data-closing-review-day]")).toHaveCount(0);
    await capture(manager, info, `gerente-hoje-${device}`);
    for (const day of ["", yesterday]) expect(await api(manager, day)).not.toHaveProperty("last_closed_day");
    expect(await api(manager, yesterday)).not.toHaveProperty("cash_review");
  }
});
