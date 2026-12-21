# SYMBIONT — QUICKSTART

Как установить, запустить и проверить Symbiont.

## 1. Установка

Нужны Python 3.10 или новее, `git` и `openssl`.

Termux (Android):

```bash
pkg install python git openssl-tool
```

Ubuntu:

```bash
sudo apt install -y git python3 python3-pip python3-venv openssl
```

Затем:

```bash
git clone https://github.com/raiingeo-1991/Symbiont-os.git
cd Symbiont-os
```

Необязательно, но полезно — словарь форм слов, чтобы «ребёнок» находил «дети»:

```bash
python3 -m pip install pymorphy3
```

Если Ubuntu отвечает `externally-managed-environment`, сначала создай окружение:

```bash
python3 -m venv ~/venv
source ~/venv/bin/activate
```

## 2. Запуск

```bash
python3 symbiont_core.py
```

При первом запуске один раз показывается **recovery-фраза**. Запиши её на бумагу и никому не
показывай. Память и ключи лежат в `symbiont_data/` внутри папки, из которой ты запускаешь
Symbiont: запускай его всегда из одной и той же папки, делай копии и никогда не публикуй их.

Попробуй:

```text
Дети поехали к бабушке
где был ребёнок?
help
exit
```

---

## 3. Языковая модель

Без модели Symbiont запоминает, находит и следует правилам. Для свободного разговора нужна модель.

Ollama:

```bash
ollama run <модель>
```

или llama.cpp в отдельной сессии:

```bash
cd ~/llama.cpp
./build/bin/llama-server -m ~/models/<model>.gguf --port 11434
```

Затем в самом Symbiont:

```text
llm on http://127.0.0.1:11434 <модель>
llm status
```

Удалённая модель заблокирована, пока владелец не разрешит её: `permission allow external_ai`.

---

## 4. Проверка интеграций

### SCP-1 + P2P

Опциональная интеграция включается:

```bash
export SYMBIONT_SCP1_P2P=1
```

Для SCP-1 должны быть настроены trusted nodes. Discovery и trust остаются разными понятиями.

В Stage 1B взаимный TCP handshake выполняется до обработки P2P-операций. Для TSK-derived trust требуется owner-confirmed Core-to-Node binding и совпадение fingerprints. Явно заданные через `SYMBIONT_SCP1_TRUSTED_NODES` узлы остаются отдельным источником доверия. SCP-1 P2P не следует считать шифрованием TCP-трафика.

### SCA-1 Continuity Shadow

```bash
export SYMBIONT_SCA1_SHADOW=1
```

SCA-1 работает как дополнительный continuity-контур вокруг существующего Core.

Основной поток:

`Core → EventJournal → SCA-1 Shadow`

SCA-1 не заменяет Core и не должен изменять его состояние.

### SMSA

```bash
export SYMBIONT_SMSA=1
```

SMSA добавляет security/authorization boundary для поддерживаемых возможностей и settlement-операций.

---

## 5. Тесты

Запускай их в отдельной копии проекта, а не рядом с живым Symbiont: некоторые тесты пишут в
`symbiont_data/`.

```bash
python3 -m pip install pytest pytest-xdist
python3 -m pytest -q -n 4 -m "not slow" tests   # быстрый набор, на каждый день
python3 -m pytest -q tests                      # полный, перед публикацией
```

---

## 6. Диагностика

Если что-то не работает, сначала определить границу отказа, а не менять архитектуру.

Рекомендуемый порядок:

`Core`

↓

`EventJournal`

↓

`Quest / P2P / Economy`

↓

`Security`

↓

`SCA-1`

↓

`Body / Bridge`

Проверять следует существующие соединения и взаимодействия компонентов.

Новые архитектурные слои не добавляются только для устранения локальной ошибки.

---

## 7. Текущий принцип разработки

Symbiont остаётся экспериментальным проектом, находящимся в активной разработке.

Текущий приоритет:

- интеграционные тесты;
- регрессионные тесты;
- исправление ошибок;
- проверка границ компонентов;
- проверка взаимодействия существующих механизмов;
- сохранение стабильности Core.

Новые крупные архитектурные слои не должны добавляться без необходимости.

Для архитектуры используйте `MANIFEST.md`.

Для направления развития используйте `ROADMAP.md`.

Для концепции проекта используйте `PHILOSOPHY.md`.

---

## 8. Важно

Не публикуйте секреты, приватные ключи, recovery-фразы или другие чувствительные данные.

---

## End of Quickstart

