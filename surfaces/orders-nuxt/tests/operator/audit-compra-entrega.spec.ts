import { expect,test } from '@playwright/test';
import { shopInstant, travelTo } from './support/clock';
import { customerOrdersDeliveryToday } from './support/customer';
import { cashierAccepts, cashierStartsPreparing, revealCard } from './support/gestor';
import { kitchenMarksReady } from './support/kitchen';
import { acknowledgeOtherOrdersAlarms, lockDevice, managerBindsDevice, managerChoosesPosto, managerSignsIn, operatorUnlocksWithPin } from './support/operator';
import { capture,cast,roleContext,settled,stack } from './support/stack';

test('Cliente pede, Caixa chama, provedor local atende, cliente confere',async({browser,baseURL},info)=>{
 const w=Number(process.env.AUDIT_WIDTH), day='2026-12-01', at=shopInstant(day,10,16);await travelTo(at);
 const sellerCtx=await roleContext(browser,baseURL!,w===375,at), seller=await sellerCtx.newPage();
 const buyerCtx=await roleContext(browser,stack.store,w===375,at), buyer=await buyerCtx.newPage();
 const floorCtx=await roleContext(browser,stack.kitchen,w===375,at), floor=await floorCtx.newPage();
 async function evidence(page,name) {
   if(page.url()==='about:blank')return;
   const text=(await page.locator('body').innerText()).replace(/\n{2,}/g,'\n');
   console.log('COMPRA_ENTREGA '+JSON.stringify({largura:page.viewportSize()?.width,nome:name,path:new URL(page.url()).pathname,texto:text.slice(0,2800)}));await capture(page,info,name);
 }
 try {
   await acknowledgeOtherOrdersAlarms(seller);
   await managerSignsIn(seller);await managerBindsDevice(seller,{name:'Gestor do balcão',kind:'Escritório'},'/workstations');
   await seller.goto('/');await managerChoosesPosto(seller,'Gestor do balcão');await lockDevice(seller);await operatorUnlocksWithPin(seller,cast.cashier);
   await evidence(seller,'Caixa-com-PIN');
   const ref=await customerOrdersDeliveryToday(buyer,info,{product:'Croissant',quantity:4,phone:'43987260'+(w===375?'375':'136'),name:'Marta',address:{route:'Rua Jorge Velho',number:'140',neighborhood:'Bela Suíça',cep:'86050-480',city:'Londrina',state:'PR'}});
   const code=ref.split('-').pop(); await evidence(buyer,'pedido-pago');
   await acknowledgeOtherOrdersAlarms(seller,ref);await seller.goto('/?view=board');await settled(seller);await cashierAccepts(seller,ref);await cashierStartsPreparing(seller,ref);
   await managerSignsIn(floor);await floor.getByRole('button',{name:'Usar sem vincular'}).click();await floor.getByRole('link',{name:/^Separação/}).first().click();await lockDevice(floor);await operatorUnlocksWithPin(floor,cast.kitchen);
   await kitchenMarksReady(floor,ref);
   const volume=floor.getByRole('button',{name:/Confirmar|Pronto|Separad/i}).filter({visible:true});const dlg=floor.getByRole('dialog').filter({hasText:/sacola|volume/i});
   if(await dlg.isVisible().catch(()=>false)){await evidence(floor,'conferir-sacolas');await dlg.getByRole('button',{name:/Confirmar|Pronto|Separad|Continuar/i}).last().click();}
   await evidence(floor,'cozinha-pronto');
   await seller.goto('/delivery');await settled(seller);await evidence(seller,'espera-entregador');
   const choice=seller.getByRole('button',{name:new RegExp(code!+' ·')}).first();
   await expect(choice).toBeVisible({timeout:35000});await choice.click();
   await evidence(seller,'editar-corrida');
   const send=seller.getByRole('button',{name:/^Chamar (a corrida|entregador)|^Chamar$/}).filter({visible:true}).last();
   await expect(send).toBeEnabled();await send.click();
   const confirm=seller.locator('[data-call-sheet-confirm]');if(await confirm.isVisible().catch(()=>false))await confirm.click();
   const ride=seller.locator('[data-ride-mirror]').filter({hasText:code});await expect(ride.first()).toBeVisible({timeout:45000});await evidence(seller,'corrida-chamada');
   for(const [stage,m] of [['aceito',21],['coletado',26],['entregue',31],['retorno',36]] as const){
    await travelTo(shopInstant(day,10,m),[sellerCtx,buyerCtx,floorCtx]);await seller.waitForTimeout(5000);await seller.reload();await buyer.reload();await settled(seller);await settled(buyer);await evidence(seller,stage+'-caixa');await evidence(buyer,stage+'-cliente');
   }
   await expect(buyer.getByText(/Entregue|Recebido|Pedido concluído/i).first()).toBeVisible({timeout:35000});
 }finally{
   for(const [p,n] of [[buyer,'ultima-cliente'],[seller,'ultima-caixa'],[floor,'ultima-cozinha']] as const)await evidence(p,n).catch(()=>{});
   await buyerCtx.close();await sellerCtx.close();await floorCtx.close();
 }
});
