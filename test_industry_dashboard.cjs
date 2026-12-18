const test=require('node:test');
const assert=require('node:assert/strict');
const I=require('./docs/industry.js');
const row=(date,id,name='Exempel AB',n=3)=>({SnapshotDate:date,Kommun:'Luleå',DetailURL:'https://www.av.se/?id=00000000-0000-0000-0000-'+String(id).padStart(12,'0'),Arbetsgivare:name,Plats:'Testadress 1',Arbetstagare:String(n)});
async function pack(r,code='43',status='verifierad',n=r.Arbetstagare){return {SnapshotDate:r.SnapshotDate,RowKey:await I.hash(JSON.stringify(I.identity(r))),Kommun:r.Kommun,Registreringar:'1',Arbetstagare:n,Branschkod:code,Bransch:'Testbransch',Branschstatus:status}}
test('direct, historical registration, historical employer, 00 and unknown; conservation',async()=>{
 const direct=row('2026-12-18',1), exact=row('2026-09-28',1), employer=row('2026-09-28',2), missing=row('2026-12-18',3,'Exempel AB'), unknown=row('2026-09-28',4,'Annan AB'), later=row('2026-12-19',9);
 const rows=[direct,exact,employer,missing,unknown,later];
 const summary=await I.classify(rows,[await pack(direct),await pack(missing,'00','bransch_saknas_kallan')]);
 assert.equal(summary.matchedGroups,2);
 assert.deepEqual(rows.map(r=>I.effective(r).status),['observed','identity_estimate','employer_estimate','source_missing','unknown','unknown']);
 assert.equal(I.effective(exact,false).code,I.UNKNOWN);
 assert.equal(I.aggregate(rows).reduce((a,r)=>a+r.total,0),18);
});
test('ambiguous name, conflicting identity and mismatched counts are withheld',async()=>{
 const old=row('2026-09-28',1), name=row('2026-09-28',2), a=row('2026-12-17',1), b=row('2026-12-18',1), bad=row('2026-12-18',7,'Fel AB');
 const summary=await I.classify([old,name,a,b,bad],[await pack(a,'41'),await pack(b,'43'),await pack(bad,'43','verifierad','888')]);
 assert.equal(summary.mismatchedGroups,1);
 for(const r of [old,name,bad])assert.equal(I.effective(r).code,I.UNKNOWN);
});
test('duplicate source rows are withheld',async()=>{const r=row('2026-12-18',1),p=await pack(r);const s=await I.classify([r],[p,p]);assert.equal(s.mismatchedGroups,1);assert.equal(I.effective(r).code,I.UNKNOWN)});
