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

  // A gerente fecha ontem pela API de verdade.
  const closed = django(`
from datetime import timedelta
from django.contrib.auth import get_user_model
from django.test import Client
from django.utils import timezone
day = timezone.localdate() - timedelta(days=1)
c = Client(); c.force_login(get_user_model().objects.get(username='joyce'))
r = c.post('/api/v1/backstage/closing/', {'closing_date': day.isoformat(), 'quantities': {}, 'nothing_to_count': True}, content_type='application/json')
print('FECHOU', r.status_code, day.isoformat(), r.content.decode()[:600])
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
