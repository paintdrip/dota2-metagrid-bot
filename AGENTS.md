# dota2-metagrid-bot

Консольная утилита для Windows. Берёт публичную сетку героев Dota2ProTracker и обновляет штатный JSON Dota 2 в Steam. Пользовательские команды и особые случаи описаны в [README.md](README.md).

## Структура и инварианты

- `metagrid.py`: CLI, загрузка, проверка, поиск Steam через реестр, проверка процесса Dota 2, запись и задачи Windows. Обычный путь: `main → run_update → grid_url / fetch_grid → validate_grid → write_grid_config / verify_written_config → write_last_success`.
- Источник: [контракт Sync URL](https://github.com/dota2protracker/d2pt-hero-grid-syncer#sync-url-contract) и [официальный список пресетов](https://github.com/dota2protracker/d2pt-hero-grid-syncer/blob/main/presets.json). Использовать публичные .json по HTTPS. Не извлекать данные из HTML или JavaScript и не запускать браузер. Не подменять неизвестный режим другим.
- При отказе скачивания или проверки не трогать Steam и время последнего удачного обновления. Проверять Valve `version: 3`, структуру конфигов и ID героев. Сохранять первый backup, записывать через временный файл и `os.replace`, затем проверять файл чтением. Игра должна быть закрыта, если пользователь явно не задал `--force`. Действующая семантика программы: **замена** сетки, не слияние пользовательских вкладок.
- `tests/test_sync.py`: локальный HTTP-сервер для сценариев CLI; `tests/test_reliability.py`, `test_config_write.py`, `test_state.py`: защита файлов и поведение обновления. `test_cli_streams.py` проверяет русский вывод в перенаправленные потоки cp1252 (в файле или pipe используем UTF-8). Остальные тесты проверяют диалоги и Планировщик без изменения реальных задач.
- `build.bat`: локальная Windows-сборка. `remove-autostart.bat`: вызов удаления задач. `scripts/smoke_release.py`: полная проверка **собранного** бинарника на актуальном пресете и двух временных аккаунтах Steam. `.github/workflows/build.yml`: Windows CI и публикация проверенных файлов.

## Разработка и проверка

Из корня репозитория (Python 3.10+, CI на 3.12):

```text
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q
python metagrid.py --dry-run --verbose
build.bat
python scripts/smoke_release.py dist/dota2-metagrid.exe
```

На Linux активируйте окружение через `source .venv/bin/activate`; PyInstaller собирает бинарник для текущей ОС, а не для Windows. Основные тесты не обращаются к внешней сети. Для live-проверки нужен доступ к Dota2ProTracker. Не тестировать запись, `--install` или `--uninstall` на настоящем профиле пользователя без отдельного запроса. Live-smoke сам копирует exe во временную папку, поэтому не меняет ни настоящий Steam, ни state рядом с исходным файлом.

## Релиз

Обновите README при изменении поведения, добавьте `docs/releases/vX.Y.Z.md` и измените `VERSION` на `X.Y.Z` в релизном PR. Слияние изменения VERSION в main запускает Windows-тесты, сборку, live-smoke, затем создаёт тег на проверенном коммите и публикует exe, bat и SHA256SUMS.txt. Обычный PR и ручной workflow_dispatch релиз не публикуют. Также поддержан явный push тега `vX.Y.Z`. Существующие теги/релизы не переносить и не перезаписывать.

Ссылки: [Python urllib.request](https://docs.python.org/3/library/urllib.request.html), [JSON](https://docs.python.org/3/library/json.html), [запуск pytest](https://docs.pytest.org/en/stable/how-to/usage.html), [PyInstaller](https://pyinstaller.org/en/stable/usage.html), [фильтры и права GitHub Actions](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax), [gh release create](https://cli.github.com/manual/gh_release_create).
