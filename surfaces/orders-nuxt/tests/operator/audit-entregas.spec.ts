import { expect, test, type Page, type TestInfo } from '@playwright/test';
import { shopInstant, travelTo } from './support/clock';
import { capture, cast, roleContext, settled, stack } from './support/stack';
import { acknowledgeOtherOrdersAlarms, lockDevice, managerBindsDevice, managerChoosesPosto, managerSignsIn, operatorUnlocksWithPin } from './support/operator';

const width = Number(process.env.AUDIT_WIDTH);
const day = "2026-12-01";
const role = async (browser, base, at) => roleContext(browser, base, width === 375, at);
async function read(page: Page, info: TestInfo, name: string) {
  const body=(await page.locator('body').innerText()).replace(/\n{2,}/g,'\n');
  console.log("ENTREGAS_UI "+JSON.stringify({width:page.viewportSize()?.width,step:name,path:new URL(page.url()).pathname,text:body.slice(0,2800)}));
  await capture(page,info,name);
}
async function cashier(page: Page) {
  await acknowledgeOtherOrdersAlarms(page); await managerSignsIn(page);
  await managerBindsDevice(page,{name:'Gestor do balcão',kind:'Escritório'},'/workstations');
  await page.goto('/'); await managerChoosesPosto(page,'Gestor do balcão');
  await lockDevice(page); await operatorUnlocksWithPin(page,cast.cashier);
}
test('Caixa opera as entregas da massa regular e confere o pedido no fim', async ({browser,baseURL},info)=>{
  const at=shopInstant(day,10,16); await travelTo(at);
  const ctx=await role(browser,baseURL!,at);const page=await ctx.newPage();
  try {
    await cashier(page); await page.goto('/delivery'); await settled(page); await read(page,info,'Caixa-aguardando');
    const choices=page.getByRole('heading',{name:/^Aguardando/}).locator('..').getByRole('button').filter({hasText:/·/});
    expect(await choices.count(),'pedidos que o seed deixou aguardando na tela').toBeGreaterThan(0);
    const chosen=choices.first();const text=await chosen.innerText();const code=text.trim().split(/\s|·/)[0]; await chosen.click();
    await read(page,info,'Caixa-editando');
    const send=page.getByRole('button',{name:/^Chamar (a corrida|entregador)|^Chamar$/}).filter({visible:true}).last();
    await expect(send).toBeEnabled({timeout:12000}); await send.click();
    const confirm=page.locator('[data-call-sheet-confirm]');
    if(await confirm.isVisible().catch(()=>false)) await confirm.click();
    await expect(page.locator('[data-ride-mirror]').filter({hasText:code}).first()).toBeVisible({timeout:45000});
    await read(page,info,'Caixa-chamou');
    for(const [label,m] of [['aceite',21],['coleta',26],['entrega',31],['volta',36]] as const){
      await travelTo(shopInstant(day,10,m),[ctx]); await page.waitForTimeout(3500);
      await page.reload(); await settled(page); await read(page,info,label);
      const back=page.getByRole('button',{name:/entregador voltou/i}).filter({visible:true}).first();
      if(await back.isVisible().catch(()=>false)){await back.click();await read(page,info,'Conferir-volta');const ok=page.getByRole('button',{name:/Conferido|Confirmar volta/i}).last();if(await ok.isVisible().catch(()=>false)){await ok.click();await read(page,info,'Volta-conferida');}break;}
    }
  } finally {await read(page,info,'ultima-tela-corrida').catch(()=>{});await ctx.close();}
});
test('Caixa e cliente atravessam expediente e virada', async({browser,baseURL},info)=>{
  const at=shopInstant(day,8,58);await travelTo(at);
  const ctx=await role(browser,baseURL!,at);const page=await ctx.newPage();
  const buyer=await role(browser,stack.store,at);const store=await buyer.newPage();
  try {
    await cashier(page);
    for(const [date,h,m] of [[day,8,59],[day,9,1],[day,16,59],[day,17,1],[day,17,29],[day,17,31],[day,17,59],[day,18,1],[day,23,59],['2026-12-02',0,1]] as const){
      await travelTo(shopInstant(date,h,m),[ctx,buyer]);await Promise.all([page.goto('/delivery'),store.goto('/menu')]);
      await Promise.all([settled(page),settled(store)]);
      await read(page,info,'Caixa-'+date+'-'+h+'-'+m);
      await read(store,info,'Cliente-'+date+'-'+h+'-'+m);
    }
  }finally{await ctx.close();await buyer.close();}
});
