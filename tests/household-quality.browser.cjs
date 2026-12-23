const {chromium}=require(process.env.REEL_QOL_BROWSER);
const assert=require('node:assert/strict');
(async()=>{
 const [base,comp]=process.argv.slice(2);
 const browser=await chromium.launch({executablePath:process.env.REEL_CHROMIUM||undefined,headless:true,args:['--no-sandbox']});
 try{
   const phone=await browser.newPage({viewport:{width:390,height:850}});
   const tv=await browser.newPage();
   const errors=[];for(const p of [phone,tv])p.on('pageerror',e=>errors.push(e.message));
   await tv.goto(comp+'/tv/');await tv.locator('#qr-start').click();
   await tv.waitForFunction(()=>document.querySelector('#qr-image').naturalWidth>0);
   const code=(await tv.locator('#qr-code').textContent()).match(/[A-F0-9]{8}/)[0];
   await phone.goto(base+'/#pair='+code);
   await phone.locator('#username').fill('owner');await phone.locator('#password').fill('household-demo');await phone.locator('#login-button').click();
   await phone.getByLabel('Reel account').selectOption('viewer');
   await phone.getByRole('button',{name:'Approve TV sign-in'}).click();
   await tv.waitForFunction(()=>document.querySelector('#app').hidden===false);
   await phone.locator('#settings-button').click();
   await phone.getByRole('button',{name:'Library Doctor',exact:true}).click();
   await phone.locator('.household-card summary').first().click();await phone.getByLabel('Title',{exact:true}).fill('Browser correction');
   await phone.getByLabel('Episode',{exact:true}).fill('2');await phone.getByRole('button',{name:'Save this correction'}).click();
   await phone.getByText(/→ Browser correction/).waitFor();
   await phone.getByRole('button',{name:'Keep editing'}).click();
   await phone.getByRole('button',{name:'Save this correction'}).click();
   await phone.getByRole('button',{name:'Apply corrections'}).click();
   await phone.getByText('No entries need review.').waitFor();
   await phone.locator('.household-close').click();await phone.getByRole('button',{name:'Server health'}).click();
   await phone.getByRole('heading',{name:'Household phones'}).waitFor();
   const idle=await browser.newPage();let version='2.8.2',loads=0;
   await idle.route('**/client-qa',route=>{loads++;return route.fulfill({contentType:'text/html',body:'<dialog id="player"></dialog><script>window.setInterval=fn=>{window.checkUpdate=fn;}</script><script src="/update-client.js"></script>'});});
   await idle.route('**/api/status',route=>route.fulfill({json:{version}}));await idle.goto(base+'/client-qa');
   await idle.evaluate(()=>document.querySelector('dialog').showModal());version='2.8.3';
   await idle.evaluate(()=>window.checkUpdate());assert.equal(loads,1);
   await idle.evaluate(()=>document.querySelector('dialog').close());
   await Promise.all([idle.waitForEvent('load'),idle.evaluate(()=>window.checkUpdate())]);assert.equal(loads,2);
   console.log('An active player kept its page. The idle client reloaded after the version changed.');
   assert.deepEqual(errors,[]);console.log('Phone and TV screens completed scan-to-login, Doctor correction and Health check through their UI.');
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
