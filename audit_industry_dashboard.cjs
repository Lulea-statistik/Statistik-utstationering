/* Reproducible audit of the same classification used by the dashboard. */
const fs=require('node:fs');
const {spawnSync}=require('node:child_process');
const assert=require('node:assert/strict');
const I=require('./docs/industry.js');
const statuses=Object.keys(I.statusLabel);
const amount=r=>Number(String(r.Arbetstagare).replace(/\s/g,'').replace(',','.'));
const group=(items,key)=>{const m=new Map();for(const r of items){const k=key(r);if(!m.has(k))m.set(k,[]);m.get(k).push(r)}return m};
function readInput(){
 // Optional compact file is useful for offline testing without duplicating repository history.
 if(process.env.INDUSTRY_AUDIT_COMPACT){
  const c=JSON.parse(fs.readFileSync(process.env.INDUSTRY_AUDIT_COMPACT,'utf8'));
  return {rows:c.d.map(([d,i,n])=>{const [Kommun,DetailURL,Arbetsgivare,Plats]=c.dict[i];return {SnapshotDate:c.dates[d],Kommun,DetailURL,Arbetsgivare,Plats,Arbetstagare:n}}),industry:c.ind};
 }
 const py=spawnSync('python3',['-c',`import csv,json
def read(p):
 with open(p, encoding="utf-8-sig", newline="") as f: return list(csv.DictReader(f,delimiter=";"))
hist=read("data/history.csv")
latest=read("data/latest.csv")
dates={r["SnapshotDate"] for r in latest}
print(json.dumps({"rows":[r for r in hist if r["SnapshotDate"] not in dates]+latest,"industry":read("data/industry/history.csv")},ensure_ascii=False))`],{encoding:'utf8',maxBuffer:64*1024*1024});
 if(py.status!==0)throw Error(py.stderr||String(py.error));
 return JSON.parse(py.stdout);
}
function tally(rows,estimated){
 const result={registrations:rows.length,workers:0,...Object.fromEntries(statuses.map(s=>[s,0]))};
 for(const r of rows){
  const w=amount(r),e=I.effective(r,estimated);
  assert(Number.isSafeInteger(w)&&w>=0,'Invalid worker quantity');
  assert(statuses.includes(e.status),'Invalid classification status');
  if(e.status.endsWith('_estimate'))assert(e.date>r.SnapshotDate&&e.code!=='00','Estimate must use later nonzero industry evidence');
  if(e.status==='observed'||e.status==='source_missing')assert.equal(e.date,r.SnapshotDate);
  assert.equal(e.code==='00',e.status==='source_missing');
  result.workers+=w;result[e.status]+=w;
 }
 const aggregate=I.aggregate(rows,estimated);
 assert.equal(aggregate.reduce((s,x)=>s+x.total,0),result.workers);
 for(const s of statuses)assert.equal(aggregate.reduce((n,x)=>n+x[s],0),result[s]);
 assert.equal(statuses.reduce((s,k)=>s+result[k],0),result.workers);
 return result;
}
async function audit(){
 const {rows,industry}=readInput();
 assert(rows.length&&industry.length,'Missing data');
 assert(rows.every(r=>/^\d{4}-\d{2}-\d{2}$/.test(r.SnapshotDate)&&['Luleå','Boden'].includes(r.Kommun)),'Unexpected dates or municipality');
 const result=await I.classify(rows,industry);
 const daily=[];
 for(const a of group(rows,r=>r.SnapshotDate+'|'+r.Kommun).values()){
  const yes=tally(a,true),no=tally(a,false);
  assert.equal(yes.workers,no.workers);
  assert.equal(yes.observed,no.observed);assert.equal(yes.source_missing,no.source_missing);
  assert.equal(no.unknown,yes.unknown+yes.identity_estimate+yes.employer_estimate);
  daily.push({date:a[0].SnapshotDate,municipality:a[0].Kommun,...yes});
 }
 daily.sort((a,b)=>a.date.localeCompare(b.date)||a.municipality.localeCompare(b.municipality,'sv'));
 const conflicts=(key)=>[...group(rows.filter(r=>r.industryObserved?.status==='observed'),key).values()].filter(a=>new Set(a.map(r=>r.industryObserved.code)).size>1).length;
 const employerKey=r=>I.clean(r.Arbetsgivare).normalize('NFKC').toLocaleLowerCase('sv-SE');
 const conflictingEmployers=conflicts(employerKey),conflictingIdentities=conflicts(r=>r.industryIdentity);
 const latest=rows.map(r=>r.SnapshotDate).sort().at(-1);
 const firstIndustry=industry.map(r=>r.SnapshotDate).sort()[0];
 const historical=[...group(rows.filter(r=>r.SnapshotDate<firstIndustry),r=>r.Kommun).entries()].map(([municipality,a])=>({municipality,...tally(a,true)}));
 const summary={firstDate:daily[0].date,lastDate:latest,firstIndustry,days:new Set(daily.map(x=>x.date)).size,rows:rows.length,industryGroups:industry.length,matchedGroups:result.matchedGroups,mismatchedGroups:result.mismatchedGroups,conflictingEmployers,conflictingIdentities,historical,latest:daily.filter(x=>x.date===latest),daily};
 fs.mkdirSync('audit-output',{recursive:true});
 fs.writeFileSync('audit-output/industry_dashboard_quality.json',JSON.stringify(summary,null,2)+'\n');
 fs.writeFileSync('audit-output/industry_dashboard_daily.csv',[Object.keys(daily[0]).join(';'),...daily.map(r=>Object.values(r).join(';'))].join('\n')+'\n');
 console.log(JSON.stringify({...summary,daily:undefined},null,2));
 if(process.env.GITHUB_STEP_SUMMARY)fs.appendFileSync(process.env.GITHUB_STEP_SUMMARY,'## Branschdashboard – numerisk avstämning\n\n'+
  'Kontrollerade '+summary.days+' datum och '+summary.rows+' registreringsobservationer. '+summary.matchedGroups+' källgrupper matchade, '+summary.mismatchedGroups+' avvikande.\n\n'+
  '| Kommun | Historiska arbetstagarobservationer | Registreringsskattning | Namnskattning | Ej klassificerade |\n|---|---:|---:|---:|---:|\n'+historical.map(r=>'| '+r.municipality+' | '+r.workers+' | '+r.identity_estimate+' | '+r.employer_estimate+' | '+r.unknown+' |').join('\n')+'\n\nMotstridiga arbetsgivarnamn: '+conflictingEmployers+'. Motstridiga registreringsidentiteter: '+conflictingIdentities+'.\n');
 // Mismatches may indicate separately updated snapshots; do not silently approve.
 assert.equal(result.matchedGroups+result.mismatchedGroups,industry.length,'Malformed or duplicate industry rows');
 assert.equal(result.mismatchedGroups,0,'Industry groups failed reconciliation');
}
audit().catch(e=>{console.error(e);process.exitCode=1});
