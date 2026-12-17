"""Read-only summaries; never change the underlying score, reasons or versions."""

LABELS={'recommended':'Подходит','provisional':'Предварительно подходит','close':'Близкий вариант','clarify':'Требует уточнения','excluded':'Не подходит'}


def concise(card):
    review=card['outcome'];items=[]
    def add(text):
        text=' '.join(str(text or '').split())
        if text and text not in items:items.append(text)
    def describe(row):
        title=str(row.get("requirement", ""))
        reason=str(row.get("reason", ""))
        return reason if not title or title in reason else title+" — "+reason
    # Hard failures and incomplete regular costs always precede positive evidence.
    blockers=card.get('blockers',[])
    if blockers:add((f'Критических ограничений: {len(blockers)}. ' if len(blockers)>1 else '')+describe(blockers[0]))
    monthly=review['monthly']
    if monthly.get('state')=='over':add(monthly['label'])
    if not card['economics']['complete']:
        add('Уточните расходы: '+', '.join(card['economics']['missing']))
    if not monthly.get('confirmed') and card['economics']['complete']:add(monthly.get('evidence'))
    for row in blockers[1:]:add(describe(row))
    for row in card.get('unclear',[]):add(describe(row))
    for item in review.get('primary',[]):add(item.get('title'))
    for row in card.get('matched',[]):add(str(row["requirement"])+(" — "+str(row["value"]) if row.get("value") else ""))
    return {'label':LABELS.get(review['group'],'Требует уточнения'),'group':review['group'],'reasons':items[:3],
        'remaining':max(0,len(items)-3),'all_reasons':items}
