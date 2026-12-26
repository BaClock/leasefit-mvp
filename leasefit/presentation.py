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
    def distinct_area(rows):
        # The format gate already summarizes mandatory bounds. Keep individual
        # readings and their sources in the expanded assessment.
        if not any(row.get("code") == "business_area" for row in rows):
            return rows
        return [row for row in rows if row.get("code") != "area_sqm" or row.get("priority") == "desired"]

    # Hard failures and incomplete regular costs always precede positive evidence.
    blockers=distinct_area(card.get('blockers',[]))
    if blockers:add((f'Критических ограничений: {len(blockers)}. ' if len(blockers)>1 else '')+describe(blockers[0]))
    monthly=review['monthly']
    rating=card.get('rating',{})
    costs=card['economics']
    if monthly.get('state')=='over':
        add(monthly['label'])
    elif rating.get('budget_excluded'):
        add(next((s for s in rating['reasons'] if 'Лимит' in s or 'Превышение' in s or 'выше бюджета' in s),monthly['label']))
    elif costs.get('budget_risk'):
        add("Высокий риск превышения бюджета с учётом дополнительных расходов.")
    if not costs['complete']:
        add('Ежемесячные расходы. ' + ' '.join(dict.fromkeys(costs.get('missing_questions') or costs['missing'])))
    if not monthly.get('confirmed') and card['economics']['complete']:add(monthly.get('evidence'))
    for row in blockers[1:]:add(describe(row))
    for row in distinct_area(card.get('unclear',[])):add(describe(row))
    # The outcome also contains abbreviated copies of these same questions.
    # Only add independent policy decisions not already explained above.
    for reason in rating.get('reasons',[]):
        if reason in costs.get('missing_questions',[]) or reason in (monthly.get('evidence'), monthly.get('label')):
            continue
        if reason.startswith(("Превышение бюджета", "Высокий риск", "Лимит исчерпан")) and (
                rating.get("budget_excluded") or monthly.get("state")=="over" or costs.get("budget_risk")):
            continue
        if reason.startswith("Площадь ") and any(r["code"] in ("area_sqm","business_area") for r in blockers):
            continue
        if any(reason in current for current in items):
            continue
        add(reason)
    for row in distinct_area(card.get("matched", [])):
        # The expanded evidence retains dates and sources of every observation.
        value = str(row.get("value") or "").split(" (Помещение / блок,")[0]
        add(str(row["requirement"]) + (" — " + value if value else ""))
    return {'label':LABELS.get(review['group'],'Требует уточнения'),'group':review['group'],'reasons':items[:3],
        'remaining':max(0,len(items)-3),'all_reasons':items}
