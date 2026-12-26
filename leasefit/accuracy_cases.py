"""Fixed authored cases, independent of the parser, score and recommendation code.

A group of ten offers shares one brief. The last fifth of each segment is
reserved for blind evaluation. This is a benchmark of textual evidence,
not certification of the actual buildings.
"""
import random

# format, intended use, count, minimum area, minimum power, budget, required process, source
BRIEFS = {
    "pickup": ("pickup.standard","retail",80,35,8,80000,"visitor_entry","Доступ посетителей без пропусков"),
    "food": ("food.coffee_to_go","catering",80,18,15,110000,"water_supply","Вода заведена в помещение"),
    "bakery": ("food.bakery_retail","catering",80,40,40,160000,"separate_exhaust","Отдельная технологическая вытяжка"),
    "shop": ("retail.nonfood","retail",70,35,8,125000,"visitor_entry","Вход клиентов через общий торговый зал"),
    "services": ("services.hair","service",60,40,10,110000,"water_supply","Подведено водоснабжение"),
    "office": ("office.internal","office",50,15,5,80000,"heating","Есть отопление"),
    "warehouse": ("other.individual","warehouse",50,100,15,340000,"loading_access","Разгрузка со двора"),
    "individual": ("other.individual","free_purpose",30,25,12,90000,"ventilation","Вытяжная вентиляция"),
}


def cases():
    rng=random.Random(210012)
    for segment, (fmt,use,count,low,power,budget,feature,text) in BRIEFS.items():
        for i in range(count):
            batch,kind=divmod(i,10)
            size=low+rng.randint(1,18)
            price=budget-rng.randint(10,35)*1000
            kw=power+rng.randint(0,8)
            reading=f"Выделено {kw} кВт"
            process=text
            charges="КУ и эксплуатация включены"
            expected="recommended"
            question=""
            if kind==0:
                size=low
                reading=f"На каждый из трёх блоков по {kw} кВт"
            if kind==1:
                price=budget
                charges+=". Интернет отдельно 1500 ₽"
            if kind==2:
                charges="Эксплуатация включена. Коммунальные отдельно"
                expected="provisional"
            if kind==3:
                price=budget-500
                charges+=". Арендатор оплачивает вывоз снега 1 000 ₽ в месяц"
                expected="excluded"
            if kind==4:
                size=low-1
                expected="excluded"
            if kind==5:
                reading=f"Сейчас {power-1} кВт, можно увеличить до {kw+10} кВт"
                expected="excluded"
            if kind==6:
                reading=rng.choice([f"Для всех арендаторов выделено {kw} кВт",f"Для всего комплекса выделено {kw} кВт"])
                expected,question="prospect","power_kw"
            if kind==7:
                process="Отдельный вход"
                expected,question="prospect",feature
            if kind==8:
                reading+=f". Мощность помещения {power-2} кВт"
                expected,question="clarify","conflict"
            if kind==9:
                charges+=". Уборка снега 1 000 ₽ за выезд"
                expected="provisional"
            yield dict(segment=segment,index=i,holdout=batch>=count//10-max(1,(count//10+4)//5),
                       expected=expected,question=question,price=price,size=size,
                       text=f"{reading}. {process}. {charges}.")
