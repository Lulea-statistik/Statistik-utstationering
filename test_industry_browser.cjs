/* Integration test with real Chart.js, Leaflet and Papa Parse in Chromium.
   Synthetic records and fixture coordinates; no third-party network required. */
const assert=require('node:assert/strict');
const fs=require('node:fs');
const http=require('node:http');
const path=require('node:path');
const {chromium}=require('playwright');
const Papa=require('papaparse');
const I=require('./docs/industry.js');
const old='2026-09-28',latest='2026-12-18';
const row=(date,id,name,place,municipality,n)=>({SnapshotDate:date,Arbetsgivare:name,Plats:place,Kommun:municipality,Arbetstagare:String(n),DetailURL:'https://www.av.se/?id=00000000-0000-0000-0000-'+String(id).padStart(12,'0')});
const raw=[
 row(old,1,'Exempel AB','Testadress 1','Luleå',10),
 row(old,9,'Exempel AB','Testadress 2','Luleå',5),
 row(old,5,'Ej inventerad AB','Testadress 3','Luleå',4),
 row(old,3,'Bygg AB','Testadress 4','Boden',20),
 row(latest,1,'Exempel AB','Testadress 1','Luleå',12),
 row(latest,2,'Okänd AB','Testadress 2','Luleå',3),
 row(latest,3,'Bygg AB','Testadress 4','Boden',25)
];
const csv=arr=>Papa.unparse(arr,{delimiter:';'});
async function run(){
 const industry=await Promise.all(raw.filter(r=>r.SnapshotDate===latest).map(async(r,i)=>({SnapshotDate:latest,RowKey:await I.hash(JSON.stringify(I.identity(r))),Kommun:r.Kommun,Registreringar:'1',Arbetstagare:r.Arbetstagare,Branschkod:['43','00','41'][i],Bransch:['Specialiserad byggverksamhet','Bransch saknas','Byggande av hus'][i],Branschstatus:i===1?'bransch_saknas_kallan':'verifierad'})));
 const coords={'Testadress 1|Luleå':{lat:65.58,lon:22.15,precision:'exact',verified:true},'Testadress 2|Luleå':{lat:65.58,lon:22.15,precision:'exact',verified:true},'Testadress 4|Boden':{lat:65.82,lon:21.69,precision:'exact',verified:true}};
 const server=http.createServer((req,res)=>{
  const p=req.url.split('?')[0];const file={'/':'docs/index.html','/index.html':'docs/index.html','/industry.js':'docs/industry.js','/metod-data.html':'docs/metod-data.html'}[p];
  if(!file){res.writeHead(404);res.end();return}
  res.setHeader('Content-Type',p.endsWith('.js')?'application/javascript; charset=utf-8':'text/html; charset=utf-8');res.end(fs.readFileSync(file));
 });
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
 let browser;
 try{
  browser=await chromium.launch({headless:true,...(process.env.CHROMIUM_EXECUTABLE?{executablePath:process.env.CHROMIUM_EXECUTABLE}:{})});
  const page=await browser.newPage({viewport:{width:1440,height:1000}});
  const errors=[];page.on('pageerror',e=>errors.push(e.message));
  const files={
    'leaflet.js':require.resolve('leaflet/dist/leaflet.js'),
    'leaflet.css':require.resolve('leaflet/dist/leaflet.css'),
    'chart.umd.min.js':path.join(path.dirname(require.resolve('chart.js')),'chart.umd.js'),
    'papaparse.min.js':require.resolve('papaparse/papaparse.min.js')
  };
  await page.route('**/*',async route=>{
   const u=new URL(route.request().url()),p=u.pathname;
   if(u.hostname==='127.0.0.1')return route.continue();
   const lib=files[p.split('/').at(-1)];
   if(lib)return route.fulfill({path:lib,contentType:p.endsWith('.css')?'text/css':'application/javascript'});
   if(u.hostname==='raw.githubusercontent.com'){
    const body=p.endsWith('/data/industry/history.csv')?csv(industry):p.endsWith('/data/history.csv')?csv(raw):p.endsWith('/data/latest.csv')?csv(raw.filter(r=>r.SnapshotDate===latest)):p.endsWith('/data/geocoded_addresses.json')?JSON.stringify(coords):null;
    if(body!==null)return route.fulfill({body,contentType:'text/plain; charset=utf-8',headers:{'Access-Control-Allow-Origin':'*'}});
   }
   return route.abort();
  });
  await page.goto('http://127.0.0.1:'+server.address().port+'/');
  await page.waitForFunction(()=>window.Chart&&Chart.getChart('industryChart')&&document.querySelector('#workers').textContent!=='–',{},{timeout:20000});
  const workers=()=>page.locator('#workers').textContent().then(s=>Number(s.replace(/\s/g,'')));
  const totalBar=()=>page.evaluate(()=>Chart.getChart('industryChart').data.datasets.flatMap(d=>d.data).reduce((a,b)=>a+b,0));
  const set=(id,v)=>page.locator('#'+id).selectOption(v);
  assert.equal(await workers(),40);assert.equal(await totalBar(),40);
  await set('municipality','Luleå');assert.equal(await workers(),15);assert.equal(await totalBar(),15);
  await set('date',old);assert.equal(await workers(),19);assert.equal(await totalBar(),19);
  assert.match(await page.locator('#industrySummary').textContent(),/Skattad: 15/);
  await set('industryMeasure','share');assert(Math.abs(await totalBar()-100)<1e-8);
  await set('industryMeasure','number');
  await set('industry','00');assert.deepEqual(await page.evaluate(()=>Chart.getChart('industryTrend').data.datasets[0].data),[null,3]);
  await set('industry','43');assert.equal(await workers(),15);assert.equal(await totalBar(),15);
  assert.deepEqual(await page.evaluate(()=>Chart.getChart('industryTrend').data.datasets[0].data),[15,12]);
  await set('industryMode','observed');assert.equal(await workers(),0);
  assert.deepEqual(await page.evaluate(()=>Chart.getChart('industryTrend').data.datasets[0].data),[null,12]);
  assert.deepEqual(await page.evaluate(()=>Chart.getChart('municipalityChart').data.datasets[0].data),[null,12]);
  await set('industry','');assert.equal(await workers(),19);assert.equal(await totalBar(),19);
  await set('industryMode','estimated');await set('date',latest);
  assert.equal(await workers(),15);
  await page.locator('#top tr.pick').first().click();
  assert.equal(await page.locator('#address').inputValue(),'');
  assert.equal(await workers(),15);assert.equal(await totalBar(),15);
  assert.match(await page.locator('#addressDescription').textContent(),/Vald adress/);
  assert.match(await page.locator('.leaflet-popup-content').textContent(),/Observerad/);
  const buttons=page.locator('.panel-focus');assert.equal(await buttons.count(),5);
  for(const name of ['Registrerade arbetstagare per adress','Utveckling per kommun','Utveckling per adress','Arbetsgivarens bransch – valt datum','Utveckling per bransch']){
   const button=page.getByRole('button',{name:'Öppna i fokusläge: '+name,exact:true});
   await button.click();assert(await page.locator('#panelFocusDialog').evaluate(d=>d.open));
   assert.equal(await page.locator('#panelFocusContent .focus-panel').count(),1);
   await page.keyboard.press('Escape');
   assert(!(await page.locator('#panelFocusDialog').evaluate(d=>d.open)));
   assert.equal(await page.locator('#panelFocusContent .focus-panel').count(),0);
  }
  await set('municipality','');await page.setViewportSize({width:390,height:844});
  await page.waitForFunction(()=>document.documentElement.scrollWidth<=window.innerWidth,{}, {timeout:5000});
  if(process.env.INDUSTRY_SCREENSHOT){await page.setViewportSize({width:1440,height:1000});await page.locator('#industryChart').scrollIntoViewIfNeeded();await page.waitForTimeout(1200);await page.screenshot({path:process.env.INDUSTRY_SCREENSHOT});}
  assert.deepEqual(errors,[]);
  console.log('PASS: real browser: totals, historical mode, gaps, share, branch filter, popup, 5 dialogs, mobile width.');
 } finally {await browser?.close();await new Promise(resolve=>server.close(resolve));}
}
run().catch(e=>{console.error(e);process.exitCode=1});
