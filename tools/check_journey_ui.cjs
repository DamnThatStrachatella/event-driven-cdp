/* Optional Playwright development check. Runtime needs no Node dependencies.
 * node tools/check_journey_ui.cjs NEW_OUTPUT_DIRECTORY
 * PYTHON / CRM_BROWSER_EXECUTABLE can select installed runtimes.
 */
const {chromium}=require('playwright');
const fs=require('node:fs/promises'),path=require('node:path'),assert=require('node:assert/strict');
const {spawn}=require('node:child_process');
async function main(){
 const output=path.resolve(process.argv[2]||'.runs/journey-ui');await fs.mkdir(output);
 const server=spawn(process.env.PYTHON||'python',['-B','-X','utf8','-m','crm_core.dashboard','--port','0'],{cwd:path.resolve(__dirname,'..'),windowsHide:true,stdio:['ignore','pipe','pipe']});
 let browser,capture,recording=false;const logs=[],errors=[],external=[];server.stderr.on('data',d=>logs.push(d.toString()));
 try{
  const origin=await new Promise((resolve,reject)=>{const timeout=setTimeout(()=>reject(Error('server timeout')),10000);server.once('error',e=>{clearTimeout(timeout);reject(e);});server.stdout.once('data',d=>{clearTimeout(timeout);resolve(d.toString().split(/\r?\n/)[0]);});});
  browser=await chromium.launch({headless:true,...(process.env.CRM_BROWSER_EXECUTABLE?{executablePath:process.env.CRM_BROWSER_EXECUTABLE}:{})});
  const page=await browser.newPage({viewport:{width:1440,height:1100}});
  page.on('pageerror',e=>errors.push(e.message));await page.route('**/*',r=>{if(new URL(r.request().url()).origin!==origin){external.push(r.request().url());return r.abort();}return r.continue();});
  const button=name=>page.getByRole('button',{name,exact:true});
  await page.goto(origin);await page.waitForFunction(()=>document.querySelector('#next').textContent==='Receive signup');
  // Pausing prevents subsequent transitions; an already accepted HTTP step may finish.
  await button('Play scenario →').click();await page.waitForFunction(()=>document.querySelector('#phase').textContent==='CAPTURED');await button('Pause scenario').click();
  const paused=await page.locator('#phase').textContent();await page.waitForTimeout(1100);assert.equal(await page.locator('#phase').textContent(),paused);
  await button('Resolve identity').click();await page.waitForFunction(()=>document.querySelector('#phase').textContent==='RESOLVED');
  await button('Inspect identity').click();assert.match(await page.locator('#inspect-detail').textContent(),/scoped by tenant/);
  await button('Reset ↺').click();await page.waitForFunction(()=>document.querySelector('#phase').textContent==='READY');
  const box=await page.locator('.toolbar').boundingBox(),metrics=await page.locator('.metrics').boundingBox();
  const clip={x:box.x,y:box.y,width:box.width,height:metrics.y+metrics.height-box.y};let frames=0;recording=true;
  capture=(async()=>{while(recording){await page.screenshot({path:path.join(output,'frame-'+String(frames++).padStart(4,'0')+'.png'),clip});await page.waitForTimeout(180);}})();
  await button('Play scenario →').click();await page.waitForFunction(()=>document.querySelector('#phase').textContent==='COMPLETE');await page.waitForTimeout(650);
  assert.equal(await page.locator('#sends').textContent(),'1');assert.equal(await page.locator('#revenue').textContent(),'USD 39.00');
  await button('Replay source retries').click();await page.waitForFunction(()=>document.querySelector('#receipts').textContent==='4 source receipts');await page.waitForTimeout(650);
  assert.equal(await page.locator('#events').textContent(),'3');assert.equal(await page.locator('#sends').textContent(),'1');assert.equal(await page.locator('#revenue').textContent(),'USD 39.00');
  recording=false;await capture;await page.screenshot({path:path.join(output,'journey-conversion.png'),fullPage:true});
  await page.selectOption('#app','beta');await page.waitForFunction(()=>document.querySelector('#phase').textContent==='READY');assert.equal(await page.locator('#events').textContent(),'0');assert.equal(await page.locator('#revenue').textContent(),'USD 0.00');
  await page.selectOption('#app','alpha');await page.waitForFunction(()=>document.querySelector('#phase').textContent==='COMPLETE');assert.equal(await page.locator('#sends').textContent(),'1');
  for(const scenario of ['purchase','consent']){
   await page.selectOption('#scenario',scenario);await page.waitForFunction(()=>document.querySelector('#phase').textContent==='READY');await button('Play scenario →').click();await page.waitForFunction(()=>document.querySelector('#phase').textContent==='SUPPRESSED');
   assert.equal(await page.locator('#sends').textContent(),'0');assert.equal(await page.locator('#revenue').textContent(),'USD 0.00');assert.equal(await page.locator('#blocked').textContent(),'1 suppressed');
   if(scenario==='purchase')assert.match(await page.locator('#orders').textContent(),/no_prior_click/);
   await page.screenshot({path:path.join(output,'journey-'+scenario+'.png'),fullPage:true});
  }
  await page.setViewportSize({width:390,height:844});assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),390);await page.screenshot({path:path.join(output,'journey-mobile.png'),fullPage:true});
  const downloading=page.waitForEvent('download');await button('JSON ↓').click();const download=await downloading;await download.saveAs(path.join(output,'exported-evidence.json'));const data=JSON.parse(await fs.readFile(path.join(output,'exported-evidence.json'),'utf8'));assert.equal(data.apps.alpha.sent,0);assert.equal(data.apps.alpha.consent,false);
  await page.goto(origin+'/event-lab');await page.waitForSelector('body');assert.equal((await page.request.get(origin+'/journey.js')).status(),200);
  assert.equal(errors.length,0);assert.equal(external.length,0);
  await fs.writeFile(path.join(output,'report.json'),JSON.stringify({passed:true,frames,scenarios:['conversion','purchase','consent'],checks:['pause','manual step','node inspection','scoped app switch','replay deduplication','dispatch guards','attribution evidence','JSON export','390px overflow','original Event Lab'],javascript_errors:errors,external_requests:external,model_calls:0,recording:'Actual UI and pipeline transitions, paced for readability; not a latency benchmark.'},null,2));
  console.log('JOURNEY_UI_PASS frames='+frames+' javascript_errors=0 external_requests=0');
 }finally{recording=false;if(capture)await capture.catch(()=>{});if(browser)await browser.close();server.kill();await fs.writeFile(path.join(output,'server.log'),logs.join(''));}
}
main().catch(e=>{console.error(e);process.exitCode=1;});
