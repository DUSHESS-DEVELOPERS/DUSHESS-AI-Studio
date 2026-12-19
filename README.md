<div align="center">

Автор DUSHESS-AI Studio и собственной модели DUSHESS-AI: DUSHESS-DEV. Сторонние модели и библиотеки сохраняют своё авторство.
  <img src="frontend/public/mark.svg" width="72" alt="">

# DUSHESS-AI Studio

**Локальный чат с ИИ, работа с документами и обучение моделей на своём компьютере**

[Скачать для Windows x64](https://github.com/DUSHESS-DEVELOPERS/DUSHESS-AI-Studio/releases/tag/v1.0.0-beta) · [Видео и справочник](https://dushess-dev.vercel.app/studio) · [Руководство](docs/guide.md) · [Сообщить об ошибке](https://github.com/DUSHESS-DEVELOPERS/DUSHESS-AI-Studio/issues/new/choose)

![Версия](https://img.shields.io/badge/1.0.0-beta-ffbd63?style=flat-square)
![Python 3.14](https://img.shields.io/badge/Python-3.14-509bee?style=flat-square)
![React](https://img.shields.io/badge/React-19-9464fa?style=flat-square)

</div>

![Окно чата DUSHESS-AI Studio](docs/chat.png)

Задайте вопрос, сравните ответы в разных ветках и сохраните лучшие пары в датасет. В студии можно отредактировать примеры, проверить их с помощью модели-учителя и обучить небольшую сеть DUSHESS-AI или адаптер LoRA для Qwen.

## Первый запуск на Windows

1. Установите [Python 3.14 для Windows x64](https://www.python.org/downloads/windows/) с pip.
2. Скачайте [DUSHESS-AI-Studio-1.0.0-beta.zip](https://github.com/DUSHESS-DEVELOPERS/DUSHESS-AI-Studio/releases/download/v1.0.0-beta/DUSHESS-AI-Studio-1.0.0-beta-DUSHESS-DEV.zip) из раздела **Releases** и распакуйте в отдельную папку. В этом архиве уже собран интерфейс.
3. Для локального диалога запустите `Qwen.cmd`. Сценарий загрузит около 1 ГБ с Hugging Face и сверит SHA-256. Для подключения собственного сервера или API этот шаг можно пропустить.
4. Откройте `Start.cmd`. При первом запуске нужны интернет и место для библиотек, включая PyTorch. Откроется [127.0.0.1:8501](http://127.0.0.1:8501).
5. Отправьте `/calc (2 + 3) * 4`. Ожидаемый результат **20**. Для этого примера модель и ключи не нужны. Для свободного диалога выберите установленную модель или настройте подключение в разделе **Модели**.

Для остановки нажмите **Ctrl+C** в терминале. Перед обновлением остановите сервер и сохраните копию каталога `data`. В нём находятся история, настройки, вложения, датасеты и веса.

## Что можно сделать

| Задача | С чего начать |
| --- | --- |
| Сравнить ответы | Переключите модель и повторите вопрос в новой ветке. Поиск по истории открывается по Ctrl+K. |
| Найти фрагмент документа | Прикрепите текст, PDF или DOCX и введите `/find` со словами для поиска. Для постоянного поиска используйте базу знаний. |
| Вызвать агента | Наберите `@`, выберите навык или агента. Например, `@programming @Coder Проверь этот код`. |
| Подготовить данные | В разделе «Студия → ИИ-чат» сохраните выбранную ветку в датасет. Проверьте пары и сохраните исправленную копию. |
| Обучить модель | В «Обучении» выберите подготовленный файл. Для Qwen создаётся отдельный адаптер. Для внешнего API доступен профиль с примерами. |

<details>
<summary>Посмотреть окно обучения и журнал задания</summary>

![Обучение на демонстрационном датасете](docs/studio.png)

</details>

## Запуск из исходников

Для разработки нужны Python 3.14 x64 и Node.js с npm. Сборка проверялась с Node.js 22.16.0. В PowerShell из корня репозитория выполните

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
.\.venv\Scripts\python.exe Chat.py --no-browser
```

Другой порт задаётся через `--port 8510`. Для отдельной базы укажите переменную `DUSHESS_DATA` до запуска. Модели в репозиторий не входят.

### Проверки и сборка ZIP

```powershell
.\.venv\Scripts\python.exe -m ruff check backend tests Chat.py
.\.venv\Scripts\python.exe -B -m unittest discover -s tests
.\.venv\Scripts\python.exe -B -m tests.ui_regression
.\.venv\Scripts\python.exe tools/package.py
```

Браузерные проверки требуют Microsoft Edge. [Полный список проверок и форматы данных](docs/guide.md#проверки-разработчика) приведены в руководстве.

## Приватность

Сервер рассчитан на одного пользователя и слушает локальный адрес. Не открывайте его порт в интернет. Переписки и вложения хранятся на диске без шифрования со стороны приложения. При работе через API выбранные сообщения, документы и результаты инструментов могут передаваться провайдеру. Запросы могут тарифицироваться. Подключайте только доверенные MCP-серверы.

[Изменения версии](CHANGELOG.md) · [Участие в разработке](CONTRIBUTING.md) · [Безопасность](SECURITY.md)
