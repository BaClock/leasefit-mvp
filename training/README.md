# Первое локальное дообучение смыслового извлекателя

Это отдельный кандидат Qwen3-0.6B с LoRA, не замена рабочего Qwen3-4B GGUF.
Исходные веса и токенизатор закреплены ревизией `c1899de289a04d12100db370d81485cdf75e47ca`.
Лицензия Apache-2.0; SHA256 официальных весов:
`f47f71177f32bcd101b7573ec9171e6a57f4f4d31148d38e382306f42996874b`.
Использованы [карточка Qwen](https://huggingface.co/Qwen/Qwen3-0.6B),
[официальное руководство PEFT](https://huggingface.co/docs/peft/quicktour) и
[дистрибутив PyTorch CUDA 12.4](https://pytorch.org/get-started/previous-versions/).

## Границы эксперимента

- Берутся только подтверждённые целые train-описания из `semantic_corpus --export-train`.
- Проверяются манифест, хеш записей, версии разметки и исходные цитаты. Подсказки не становятся gold.
- Validation выделяется по группам **внутри train**, когда доступно хотя бы пять групп; holdout не используется.
- На первых трёх объявлениях validation отсутствует. Это техническая проверка обновления параметров,
  а не измерение независимого качества. Не-smoke запуск требует >=20 train-записей и validation.
- Полные описания и ответы не обрезаются; превышение контекста останавливает запуск.
- Loss считается только по ответу ассистента, с правильным причинным сдвигом на один токен.
- Базовые параметры заморожены; обновляются только LoRA q_proj/v_proj. Сохраняются адаптер,
  оптимизатор, случайное состояние, конфигурация и хеш данных. Чекпойнт заменяется атомарно.
- Каталог эксперимента и GPU защищены файловыми блокировками; повторный параллельный запуск
  отклоняется. После завершения/аварии блокировку снимает ядро, удалять PID-файлы не нужно.
- После сохранения адаптер загружается заново: сравниваются хеш его параметров и loss.
- Обучающий контейнер без сети, портов, базы и ключей парсера. Только подготовка весов использует сеть.
- Исходные данные, веса и чекипойнты находятся в игнорируемых каталогах. Их не публикуют в Git.

## Подготовка

Команды выполняются из корня этой рабочей копии. Нужны Docker Desktop и CUDA GPU.
Перед запуском проверьте свободную видеопамять. Основное приложение и сторонние контейнеры не останавливайте.

```powershell
docker compose -f compose.training.yaml build prepare
docker compose -f compose.training.yaml run --rm prepare download
```

Свежий экспорт, если ML-лаборатория запущена:

```powershell
docker compose --env-file .env.semantic -f compose.semantic.yaml exec -T web python manage.py semantic_corpus --export-train /app/semantic-artifacts/sft-train-reviewed.jsonl
```

Зафиксировать экспорт в отдельном разбиении:

```powershell
docker compose -f compose.training.yaml run --rm prepare prepare --input /workspace/semantic-artifacts/sft-train-reviewed.jsonl --dataset /runs/dataset
```

После начала эксперимента не изменяйте его dataset. Для новых подтверждённых записей создавайте новый каталог.

## Запуск и продолжение

Если изолированный сервер `leasefit-semantic-model` занимает видеокарту, остановите только его на время
эксперимента и восстановите, только если он работал перед вашим запуском. Скрипт ниже делает это через `finally`:

```powershell
.\scripts\train_semantic.ps1 -RunName smoke-001 -Steps 1
.\scripts\train_semantic.ps1 -RunName smoke-001 -Steps 3 -Resume
```

Скрипт также выполняет экспорт, подготовку данных и загрузку модели; он ожидает работающий web ML-лаборатории.
Не меняйте ExecutionPolicy, если запуск ps1 запрещён: используйте прямые Docker-команды.
Для уже подготовленного dataset запуск не требует работающей базы/веб-приложения:

```powershell
docker compose -f compose.training.yaml run --rm train train --dataset /runs/dataset --output /runs/smoke-001 --steps 1
docker compose -f compose.training.yaml run --rm train train --dataset /runs/dataset --output /runs/smoke-001 --steps 3 --resume
```

`--steps` — общее число шагов, включая сохранённые. Другой dataset/конфигурация/ревизия отклоняют resume.
Существующий эксперимент не перезаписывается без явного `--resume`. Поддерживаются только собственные
локальные checkpoint.pt, не скачанные pickle-файлы.

## Диагностика, не производственный допуск

```powershell
docker compose -f compose.training.yaml run --rm train evaluate --dataset /runs/dataset --split train --output /runs/smoke-001/baseline-train.json
docker compose -f compose.training.yaml run --rm train evaluate --dataset /runs/dataset --split train --adapter /runs/smoke-001/adapter --output /runs/smoke-001/adapter-train.json
```

Эти два отчёта проверяют воспроизведение **обучающих** примеров до/после; они не оценивают обобщение.
Невалидный/обрезанный ответ учитывается как отказ и пропуск эталонных фактов. Ноль извлечений не означает
100% precision. Выбор лучшего кандидата и гиперпараметров нужно делать по validation; окончательный holdout
проверяется после фиксации кандидата через действующую методику, пороги не снижаются.

Результаты: `semantic-artifacts/training/<run>/run.json`, `adapter/`, `checkpoint.pt` и отчёты диагностики.
`production_eligible=false`, независимое качество не заявляется. Ни текущая 4B-модель, ни карточки не заменяются.

Фактически выполненный контрольный запуск: `smoke-20261202-locked`, шаг 1 и отдельное продолжение до
шага 3. После этого оба варианта 0.6B дали 0/3 валидных ответов в train-диагностике свободной генерации.
Подтверждена работоспособность обучения, но не улучшение извлечения. Публичный отчёт:
[`SEMANTIC_TRAINING_SMOKE_RESULTS.json`](../docs/SEMANTIC_TRAINING_SMOKE_RESULTS.json).

## Проверки и следующая разметка

```powershell
docker compose -f compose.training.yaml run --rm --entrypoint python prepare scripts/test_semantic_optimizer.py
docker compose --env-file .env.semantic -f compose.semantic.yaml exec -T web python manage.py test leasefit.test_semantic_training --noinput
docker compose --env-file .env.semantic -f compose.semantic.yaml exec -T web python manage.py semantic_review_batch --output /app/semantic-artifacts/review-batch-next.json --count 3
```

Последняя команда создаёт JSON/Markdown с полными train-описаниями и черновыми подсказками, не меняя gold.
Существующий пакет не перезаписывается. Подтверждение пользователя сохраняйте через существующий
`semantic_review --human-confirmed` со ссылкой на конкретный ответ и проверкой версии.

Для дальнейшего пилота: собрать 50–100 проверенных описаний, отделить групповую validation, выполнять
оценку по характеристикам/состояниям/областям и сравнение с v5 и 4B. Для рабочего допуска остаются исходные
требования >=1000 проверенных описаний, >=200 holdout и независимых групп, precision/recall и прогон на копии.
