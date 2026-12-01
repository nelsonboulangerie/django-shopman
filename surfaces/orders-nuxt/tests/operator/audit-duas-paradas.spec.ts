import { expect,test } from '@playwright/test';
import { rmSync } from 'node:fs';
import { shopInstant,travelTo } from './support/clock';
import { customerOrdersDeliveryToday } from './support/customer';
import { cashierAccepts,cashierStartsPreparing } from './support/gestor';
import { acknowledgeOtherOrdersAlarms,lockDevice,managerBindsDevice,managerChoosesPosto,managerSignsIn,operatorUnlocksWithPin } from './support/operator';
import { capture,cast,roleContext,settled,stack } from './support/stack';
test('Caixa reúne dois pedidos de clientes distintos e confere a conclusão de ambos',async({browser,baseURL},info)=>{
 const day='2026-12-01',at=shopInstant(day,10,16);
 await travelTo(at);
 const sc=await roleContext(browser,baseURL!,false,at),shop=await sc.newPage();
 const buyers=[],pages=[],refs=[];
 async function shot(page,name) {
   const text=await page.locator('body').innerText(),w=page.viewportSize()?.width;
   console.log('DUAS_PARADAS '+JSON.stringify({name,w,path:new URL(page.url()).pathname,texto:text.slice(0,3000)}));
   await capture(page,info,name);
 }
 try {
   await acknowledgeOtherOrdersAlarms(shop);await managerSignsIn(shop);await managerBindsDevice(shop,{name:'Gestor do balcão',kind:'Escritório'},'/workstations');
   await shop.goto('/');await managerChoosesPosto(shop,'Gestor do balcão');await lockDevice(shop);await operatorUnlocksWithPin(shop,cast.cashier);
   for(const [k,name] of ['Marta','Laura'].entries()){
     await travelTo(at,[sc,...buyers]);const buyer=await roleContext(browser,stack.store,true,at);buyers.push(buyer);const page=await buyer.newPage();pages.push(page);
     rmSync(process.env.SHOPMAN_E2E_OTP_FILE!,{force:true});
     const ref=await customerOrdersDeliveryToday(page,info,{product:'Croissant',quantity:3,phone:k?'43985961002':'43985961001',name,address:{route:'Rua Jorge Velho',number:k?'152':'140',neighborhood:'Bela Suíça',cep:'86050-480',city:'Londrina',state:'PR'}});
     refs.push(ref);await shot(page,'pedido-'+k);
     await acknowledgeOtherOrdersAlarms(shop,ref);await shop.goto('/?view=board');await settled(shop);
     await cashierAccepts(shop,ref);await cashierStartsPreparing(shop,ref);
   }
   const codes=refs.map(ref=>ref.split('-').pop());
   await shop.goto('/delivery');await settled(shop);await shot(shop,'dois-pedidos-aguardando');
   for(const code of codes){await shop.getByRole('button',{name:new RegExp(code+' ·')}).first().click();}
   await shot(shop,'duas-paradas-em-edicao');const send=shop.getByRole('button',{name:/^Chamar (a corrida|entregador)|^Chamar$/}).filter({visible:true}).last();await expect(send).toBeEnabled();await send.click();
   const confirm=shop.locator('[data-call-sheet-confirm]');if(await confirm.isVisible().catch(()=>false))await confirm.click();
   const ride=shop.locator('[data-ride-mirror]').filter({hasText:codes[0]}).filter({hasText:codes[1]});await expect(ride).toHaveCount(1,{timeout:60000});await shot(shop,'uma-corrida-com-duas-paradas');
   for(const [label,m] of [['aceita',21],['coletada',26],['finalizada',31]] as const){
     await travelTo(shopInstant(day,10,m),[sc,...buyers]);await shop.waitForTimeout(7000);
     await shop.reload();await settled(shop);await shot(shop,label+'-caixa');
     for(const [j,p] of pages.entries()){await p.reload();await settled(p);await shot(p,label+'-cliente-'+j);}
   }
   for(const p of pages)await expect(p.getByText('Concluído',{exact:true}).first()).toBeVisible();
 } finally{
   await shot(shop,'ultima-tela-da-caixa').catch(()=>{});
   for(const [j,p] of pages.entries())await shot(p,'ultima-cliente-'+j).catch(()=>{});
   for(const c of buyers)await c.close();await sc.close();
 }
});
