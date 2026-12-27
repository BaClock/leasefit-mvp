// Audit offline JSONL from accuracy_funnel.py without publishing individual records.
const fs=require('node:fs')
const path=require('node:path')
function load(prefix){
 const rows=[0,1,2].flatMap(i=>fs.readFileSync(path.join(process.argv[2],prefix+i+'.jsonl'),'utf8')
   .trim().split(/\r?\n/).map(row=>JSON.parse(row.trim())))
 if (rows.length!==76||new Set(rows.map(r=>r.pk)).size!==76)throw Error('Expected 76 original profiles')
 return rows.sort((a,b)=>a.pk-b.pk)
}
const before=load("audit32-"), after=load("audit34-")
// Pass only identifiers and saved numbers to source_top.py via the local shell.
if(process.argv[3]==="top" || process.argv[3]==="scores"){
 const top=process.argv[3]==="top"
 const values=after.map(r=>[r.pk,top?r.top:Object.entries(r.data)
    .filter(([,v])=>v[1]!==null).map(([k,v])=>[Number(k),v[1],v[5],v[6]])])
 console.log(JSON.stringify(Object.fromEntries(values)))
 return
}
const keys=['recommended','provisional','prospect','close','clarify','excluded']
function totals(list){
 const add=f=>list.reduce((n,r)=>n+f(r),0)
 return [add(r=>r.evaluated),...keys.map(k=>add(r=>r.groups[k]||0))]
}
const lines=['# Проверка условий аренды для 76 профилей · 28.12.2026','','Слева p0-5.7 (86c0148), справа p0-5.8 (fdc8fce). Одиночное число означает отсутствие изменений. Перспективные вынесены из уточнений. Выборка включает учебные профили и прежние браузерные проверки. Последний столбец показывает изменение состава или порядка первой пятёрки.','','| Запрос | Формат | Пар | Подходят | Предв. | Перспект. | Близкие | Уточнить | Исключены | ТОП |','|---|---|---:|---:|---:|---:|---:|---:|---:|---|']
const diff=(x,y)=>x===y?x:x+' → '+y
const transitions={},real=r=>r.agency===1&&!r.demo
const changes=JSON.parse(fs.readFileSync(path.join(process.argv[2],"audit34-reasons.json"),"utf8").replace(/^\uFEFF/,""))
const reasons={}, unexplained=new Set()
let amount=0,score=0,changed=0
for (let i=0;i<76;i++){
 const x=before[i],y=after[i]
 if (x.pk!==y.pk||x.evaluated!==y.evaluated||x.version!=='p0-5.7'||y.version!=='p0-5.8')throw Error('Input drift '+y.pk)
 if (Object.values(y.groups).reduce((a,b)=>a+b,0)!==y.evaluated||new Set(y.top).size!==y.top.length)throw Error('Count mismatch')
 for(let id of y.top)if(!['recommended','provisional'].includes(y.data[id][0]))throw Error('Ineligible top')
 for(let [id,a] of Object.entries(x.data)){
    let b=y.data[id]
    if(!b)throw Error('Missing pair')
    const u=a[4]?'prospect':a[0],v=b[4]?'prospect':b[0]
    if(u!==v||a[3]!==b[3]||a[1]!==b[1]){
       if(!changes[id]) unexplained.add(id)
       const label=changes[id]?.join(', ')||'Без изменения публикации'
       reasons[label]=(reasons[label]||0)+1
    }
    if(u!==v)transitions[u+' → '+v]=(transitions[u+' → '+v]||0)+1
    if(a[3]!==b[3])amount++
    if(a[1]!==b[1])score++
 }
 const same=x.top.join(',')===y.top.join(',')
 if(!same)changed++
 lines.push('|'+[x.pk,x.format||'архив',x.evaluated,...keys.map(k=>diff(x.groups[k]||0,y.groups[k]||0)),same?'без изменений':'изменён'].join('|')+'|')
}
for(const [title,subset] of [['Без демо, агентство 1',real],['Все',()=>true]]){
 const a=totals(before.filter(subset)),b=totals(after.filter(subset))
 lines.push('|'+[title,'',...a.map((n,i)=>diff(n,b[i])),''].join('|')+'|')
 console.log(title,a,b)
}
lines.push('','Изменились известные суммы в '+amount+' парах, баллы в '+score+', ТОП у '+changed+' профилей. Цифры включают изменения с балла на отсутствие оценки и обратно. Для оценки точности нужна внешняя разметка.','','| Переход | Пар |','|---|---:|',...Object.entries(transitions).sort().map(([k,n])=>'|'+k+'|'+n+'|'))
console.log({amount,score,changed,transitions,unexplained:unexplained.size})
lines.push('','Для пар с изменением группы, суммы или балла указано, какие данные изменились при повторном разборе. В строке могут быть несколько признаков.','','| Изменённые данные | Пар |','|---|---:|',...Object.entries(reasons).sort((a,b)=>b[1]-a[1]).map(([k,n])=>'|'+k+'|'+n+'|'))
for(let id of [34,35,39,40,41,43,45,46])console.log(lines.find(l=>l.startsWith('|'+id+'|')))
fs.writeFileSync('docs/INTERPRETATION_PROFILES_1228.md',lines.join('\n')+'\n')
