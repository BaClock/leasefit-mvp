// Run from the repository root with local, unpublished exports only.
const fs = require("node:fs")
const path = require("node:path")
function read(name) {
 const content=fs.readFileSync(path.join(process.argv[2],name),"utf8").trim()
 return content.split(/\r?\n/).map(line=>JSON.parse(line.trim()))
}
const all=which=>[0,1,2].flatMap(i=>read('accuracy-'+which+'-'+i+'.jsonl')).sort((a,b)=>a.pk-b.pk)
const old=all("before"),fresh=all("proof"),real=read('accuracy_real.jsonl')
if(old.length!==76||fresh.length!==old.length)throw Error('incomplete '+fresh.length)
if(real.length!==500||new Set(real.map(r=>r.pk)).size!==500) throw Error('Unexpected control sample')
const groupKeys=['recommended','provisional','prospect','close','clarify','excluded']
const total=arr=>arr.reduce((a,b)=>a+b,0)
let lines=['# Результаты по профилям · 8010 · p0-5.3.2','','Во всех 76 срезах слева исходная 5.2, справа 5.3.2. Последние 12 профилей №69–80 оставлены предыдущей проверкой Chrome. Перспективные вынесены из уточнений и не повторяются в других столбцах. Пустые группы обозначены нулём. Суммы относятся к парам, один объект может проверяться для разных запросов. Последний столбец показывает число перемен основной группы без выделения перспективных, затем число изменений списка непрошедших условий.','', '| № | Формат | Оценено | Подходят | Предварительные | Перспективные | Близкие | Проверка | Отказ | ТОП до → после | Группа / условия |','|---|---|---:|---:|---:|---:|---:|---:|---:|---|---|']
const stages=['исходно','активны','без объединённых','после предварительных фильтров','география','назначение','площадь','бюджет','этаж','доступ','инженерия','процессы','допуск','ТОП-5']
const flow=['версия,профиль,этап,осталось,выбыло'],ind=['версия,профиль,условие,прошли,нарушено,неизвестно,конфликт,один_пробел,из_двух_пробелов,ошибочные_отказы']
let sample=[]
for(let i=0;i<76;i++){
 const x=old[i],y=fresh[i];if(x.version!=='p0-5.2'||x.pk!==y.pk||x.evaluated!==y.evaluated)throw Error("mismatch "+y.pk)
 for(let r of [x,y]){
  if(total(Object.values(r.groups))!==r.evaluated||new Set(r.top).size!==r.top.length)throw Error('count')
  const values=[...r.initial,r.evaluated,...r.seq,r.top.length]
  values.forEach((n,j)=>flow.push([r.version,r.pk,stages[j],n,j?values[j-1]-n:0].join(',')))
  for(let [k,v] of Object.entries(r.ind))ind.push([r.version,r.pk,k,v.pass||0,v.blocker||0,v.clarify||0,v.conflict||0,r.one[k]||0,r.two[k]||0,'н/д'].join(','))
 }
 let changed=0,questions=0
 for(let [key,a] of Object.entries(x.data)){
  let b=y.data[key];if(!b)throw Error(key)
  if(a[0]!==b[0]) changed++
  if(a[2].join()!=b[2].join())questions++
 }
 const pair=(a,b)=>a===b?a:a+' → '+b
 lines.push('|'+[x.pk,x.format||'архивный',x.evaluated,...groupKeys.map(k=>pair(x.groups[k]||0,y.groups[k]||0)),pair(x.top.join(', ')||'—',y.top.join(', ')||'—'),changed+' / '+questions].join('|')+'|')
 if(x.agency===1&&!x.demo)sample.push(y)
}
console.log('18',sample.length,groupKeys.map(k=>[k,total(sample.map(x=>x.groups[k]||0))]))
let deltaRows=["профиль,объект,было,стало,сумма_изменилась,балл_изменился,группа_изменилась"];
let hits={},byProfile={},jobs=0;
for(let [i,x] of old.entries()){
 let y=fresh[i]; if(y.version!=="p0-5.3.2")throw Error(y.version);
 for(let [pk,a] of Object.entries(x.data)){
  let b=y.data[pk];if(a[2].join()!=b[2].join())jobs++;
  if(a[0]!==b[0]||a[3]!==b[3]||a[1]!==b[1]){
   deltaRows.push([x.pk,pk,a[0],b[0],+(a[3]!==b[3]),+(a[1]!==b[1]),+(a[0]!==b[0])].join(','))
   if(a[0]!==b[0])hits[pk]=(hits[pk]||0)+1
   if(a[0]!==b[0])byProfile[x.pk]=(byProfile[x.pk]||0)+1
  }
 }
}
console.log({jobs,hits,byProfile,count:deltaRows.length-1})
fs.writeFileSync('docs/ACCURACY_CHANGES.csv',deltaRows.join("\n")+"\n")
for(let pk of [39,40,41,45,34,35,43,46])console.log(lines.find(x=>x.startsWith('|'+pk+'|')))
lines.push('','[Воронка](ACCURACY_FLOW.csv) · [Независимые ограничения](ACCURACY_CHECKS.csv) · [Объяснения и ограничения](ACCURACY_1221.md)','','Столбец «выбыло» означает остановку на этапе, в том числе из-за отсутствия данных. В столбце допуска учтены как полностью, так и предварительно подходящие. На этапе ТОП остаётся не более пяти. Исходная выборка задана агентством и режимом демо. Окончательная группа учитывает в том числе конфликты коммерческих условий и контроль качества. В статистике отдельных условий пересечения не суммируются. Незаявленные условия не учитываются. Конфликт выделен по явной причине противоречия или финансовому состоянию, неоднозначные формулировки могут остаться среди неизвестных. Колонки одного и двух пробелов считают, сколько раз условие было единственным или одним из двух вопросов без самостоятельного отказа. Оценка ложных отказов по каждому реальному профилю требует отдельной внешней разметки, пробелы не приравниваются к ошибкам.')
for(let [path,data] of Object.entries({"ACCURACY_FLOW.csv":flow,"ACCURACY_CHECKS.csv":ind,"ACCURACY_PROFILES.md":lines}))fs.writeFileSync("docs/"+path,data.join("\n")+"\n")
let controls=['пара,профиль,отложена,контроль,до,после,обнаружено_до,обнаружено_после']
for(let [i,r] of real.entries()){
 let records=[old,fresh].map(v=>v.find(x=>x.pk===r.request).data[r.pk])
 let k=r.expected==='outside'?'business_area':r.request===40?'heating':'power_kw'
 controls.push([i+1,r.request,Number(r.holdout),k,...records.map(a=>a[4]?'prospect':a[0]),...records.map(a=>+a[2].includes(k))].join(','))
}
fs.writeFileSync('docs/ACCURACY_REAL.csv',controls.join('\n')+'\n')
for(let filter of ['outside','missing'])for(let v of [old,fresh]){
 let counts={};for(let r of real.filter(x=>x.expected===filter)){
  let a=v.find(x=>x.pk==r.request).data[r.pk],k=filter==='outside'?'business_area':r.request===40?'heating':'power_kw'
  let u=(a[4]?'prospect':a[0])+'-'+a[2].includes(k)
  counts[u]=(counts[u]||0)+1
 }console.log(filter,counts)
}
