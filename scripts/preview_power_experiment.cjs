// Diagnostic only. Leave one entire example out, including every power mention.
// No examples, annotations or learned parameters are exported.
const fs = require('node:fs');
const path = require('node:path');
const cases = JSON.parse(fs.readFileSync(path.join(__dirname, '../tests/description_benchmark.json'), 'utf8'));
const rows = [];
for (const c of cases) {
  const text = c.text.toLowerCase();
  for (const mention of text.matchAll(/(\d+(?:[.,]\d+)?)\s*квт/gu)) {
    const number = Number(mention[1].replace(',', '.'));
    const target = Number(c.expected.power_kw);
    const left = text.slice(0, mention.index).split(/[.;]/u).at(-1).slice(-35);
    const right = text.slice(mention.index + mention[0].length).split(/[.;]/u)[0].slice(0, 25);
    const tokens = (s,prefix) => s.replace(/\d+/gu, '#').match(/[а-яёa-z#]+/gu)?.map(w => prefix+w.slice(0,5)) || [];
    const features = new Set([...tokens(left,'l:'), ...tokens(right,'r:')]);
    rows.push({group:c.id, label:Number(Number.isFinite(target) && number === target), features});
  }
}
const groups = [...new Set(rows.map(r => r.group))];
const result = {groups:groups.length, mentions:rows.length, tp:0,tn:0,fp:0,fn:0};
for (const group of groups) {
  const train=rows.filter(r=>r.group!==group);
  const test=rows.filter(r=>r.group===group);
  const weights=new Map();
  let bias=0;
  function probability(r) {
    let v=bias;
    for(const f of r.features) v+=weights.get(f)||0;
    return 1/(1+Math.exp(-v));
  }
  for(let i=0;i<100;i++){
    const gradient=new Map();
    let db=0;
    for(const row of train){
      const error=row.label-probability(row);
      db+=error;
      for(const f of row.features) gradient.set(f,(gradient.get(f)||0)+error);
    }
    bias+=0.08*db;
    for(const [f,v] of gradient) weights.set(f,0.985*(weights.get(f)||0)+0.08*v);
  }
  for(const row of test){
    const predicted=probability(row)>=0.5;
    result[predicted ? (row.label?'tp':'fp') : (row.label?'fn':'tn')]++;
  }
}
console.log(JSON.stringify(result));
