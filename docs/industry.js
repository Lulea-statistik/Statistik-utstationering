/* Industry integration: exact same-day linkage and explicitly estimated history. */
(function(root){
 'use strict';
 const UNKNOWN='__unknown';
 // Python re whitespace + trim without applying Unicode normalization to hash input.
 const clean=s=>String(s??'').replace(/[\u0009-\u000d\u001c-\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+/g,' ').replace(/^ +| +$/g,'');
 const employerKey=s=>clean(s).normalize('NFKC').toLocaleLowerCase('sv-SE');
 const quantity=s=>Number(String(s??'').replace(/\s/g,'').replace(',','.'))||0;
 const day=s=>/^\d{4}-\d{2}-\d{2}$/.test(s||'');
 const code=s=>/^\d{2}$/.test(s||'');
 function identity(row){
  let id='';
  try{
   const url=new URL(row.DetailURL);
   const ids=url.searchParams.getAll('id');
   if(['www.av.se','av.se'].includes(url.hostname)&&ids.length===1&&/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(ids[0])&&clean(row.Arbetsgivare)&&clean(row.Plats))id=ids[0].toLowerCase();
  }catch{}
  return id?[row.Kommun,id,clean(row.Arbetsgivare),clean(row.Plats)]:['invalid',row.Kommun,clean(row.DetailURL),clean(row.Arbetsgivare),clean(row.Plats)];
 }
 async function hash(text){
  if(!root.crypto?.subtle)throw Error('Säker kontext för branschkoppling saknas');
  const bytes=await root.crypto.subtle.digest('SHA-256',new TextEncoder().encode(text));
  return Array.from(new Uint8Array(bytes),b=>b.toString(16).padStart(2,'0')).join('');
 }
 function addEvidence(map,key,observation,date){
  if(!key||observation.code==='00')return;
  if(!map.has(key))map.set(key,new Map());
  const m=map.get(key),old=m.get(observation.code);
  if(!old||date>old.date)m.set(observation.code,{...observation,date});
 }
 function uniqueLater(map,key,date){
  const m=map.get(key);
  if(!m||m.size!==1)return null;
  const item=m.values().next().value;
  return item.date>date?item:null;
 }
 const statusLabel={observed:'Observerad',source_missing:'Bransch saknas hos källan',identity_estimate:'Skattad via registrering',employer_estimate:'Skattad via arbetsgivarnamn',unknown:'Ej klassificerad'};
 async function classify(rows,industryRows){
  const names=new Map([[UNKNOWN,'Ej klassificerad'],['00','00 – Bransch saknas']]);
  const hashes=new Map(),groups=new Map(),source=new Map(),invalid=new Set();
  for(const r of rows){
   delete r.industryObserved;delete r.industryEstimate;
   const ident=JSON.stringify(identity(r));
   if(!hashes.has(ident))hashes.set(ident,hash(ident));
   r.industryIdentity=ident;
  }
  await Promise.all(hashes.values());
  const resolved=new Map(await Promise.all([...hashes].map(async([k,v])=>[k,await v])));
  for(const r of rows){
   const k=r.SnapshotDate+'|'+resolved.get(r.industryIdentity);
   if(!groups.has(k))groups.set(k,[]);
   groups.get(k).push(r);
  }
  for(const p of industryRows){
   if(!day(p.SnapshotDate)||!/^[a-f0-9]{64}$/.test(p.RowKey||''))continue;
   const k=p.SnapshotDate+'|'+p.RowKey;
   if(source.has(k)){invalid.add(k);continue}
   source.set(k,p);
  }
  const exactEvidence=new Map(),employerEvidence=new Map();
  let matchedGroups=0,mismatchedGroups=0;
  for(const [k,p] of source){
   const group=groups.get(k);
   if(!group||invalid.has(k)||group.some(r=>r.Kommun!==p.Kommun)||group.length!==Number(p.Registreringar)||group.reduce((a,r)=>a+quantity(r.Arbetstagare),0)!==Number(p.Arbetstagare)){mismatchedGroups++;continue}
   matchedGroups++;
   const validKnown=p.Branschstatus==='verifierad'&&code(p.Branschkod)&&p.Branschkod!=='00';
   const missing=p.Branschstatus==='bransch_saknas_kallan'&&p.Branschkod==='00';
   if(!validKnown&&!missing)continue;
   const item={code:p.Branschkod,name:p.Bransch||p.Branschkod,status:missing?'source_missing':'observed',date:p.SnapshotDate,observedTime:p.BranschObserveradTid||'',reference:p.BranschReferens||''};
   if(!missing)names.set(item.code,item.code+' – '+item.name);
   for(const r of group){
    r.industryObserved=item;
    if(validKnown){
     if(identity(r)[0]!=='invalid')addEvidence(exactEvidence,r.industryIdentity,item,r.SnapshotDate);
     addEvidence(employerEvidence,employerKey(r.Arbetsgivare),item,r.SnapshotDate);
    }
   }
  }
  for(const r of rows){
   if(r.industryObserved)continue; // includes explicit source code 00; never override
   const e=uniqueLater(exactEvidence,r.industryIdentity,r.SnapshotDate);
   if(e){r.industryEstimate={...e,status:'identity_estimate'};continue}
   if((exactEvidence.get(r.industryIdentity)?.size||0)>1)continue;
   const match=uniqueLater(employerEvidence,employerKey(r.Arbetsgivare),r.SnapshotDate);
   if(match)r.industryEstimate={...match,status:'employer_estimate'};
  }
  return {names,matchedGroups,mismatchedGroups};
 }
 function effective(row,includeEstimates=true){
  return row.industryObserved||(includeEstimates&&row.industryEstimate)||{code:UNKNOWN,name:'Ej klassificerad',status:'unknown',date:''};
 }
 function aggregate(rows,includeEstimates=true){
  const result=new Map();
  for(const r of rows){
   const e=effective(r,includeEstimates);
   if(!result.has(e.code))result.set(e.code,{code:e.code,name:e.name,total:0,observed:0,source_missing:0,identity_estimate:0,employer_estimate:0,unknown:0});
   const item=result.get(e.code),n=quantity(r.Arbetstagare);
   item.total+=n;item[e.status]+=n;
  }
  return [...result.values()].sort((a,b)=>b.total-a.total||a.code.localeCompare(b.code));
 }
 const api={UNKNOWN,identity,hash,clean,classify,effective,aggregate,statusLabel};
 root.IndustryData=api;
 if(typeof module!=='undefined'&&module.exports)module.exports=api;
})(globalThis);
