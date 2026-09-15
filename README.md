# dota2-metagrid-bot

[![Release](https://img.shields.io/github/v/release/paintdrip/dota2-metagrid-bot?style=flat&color=58A6FF&label=release)](https://github.com/paintdrip/dota2-metagrid-bot/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/paintdrip/dota2-metagrid-bot/total?style=flat&color=brightgreen&label=downloads)](https://github.com/paintdrip/dota2-metagrid-bot/releases)
[![License](https://img.shields.io/github/license/paintdrip/dota2-metagrid-bot?style=flat)](LICENSE)

Терминальная утилита для Windows, которая ежедневно скачивает прямо в доту метовую сетку
героев Dota 2 с [dota2protracker.com/meta-hero-grids](https://dota2protracker.com/meta-hero-grids)
(режим **D2PT Rating**) и записывает её в конфиг игры:

```
<Steam>/userdata/<steam_account_id>/570/remote/cfg/hero_grid_config.json
```

## Установка

1. Скачайте `dota2-metagrid.exe` из раздела
   [Releases](https://github.com/paintdrip/dota2-metagrid-bot/releases).
2. Положите его в любую папку, например `C:\Tools\dota2-metagrid\`.
3. Запустите один раз, чтобы проверить работу:
   ```
   dota2-metagrid.exe
   ```
   При первом запуске без флагов программа после обновления сама спросит,
   добавить ли её в автозагрузку — достаточно нажать Enter.
4. Либо добавьте в автозагрузку явно (Планировщик задач Windows):
   ```
   dota2-metagrid.exe --install
   ```

## Как это работает

Утилита живёт в автозагрузке Windows и раз в день автоматически:

- заходит на Dota2ProTracker и забирает свежую сетку (рейтинг D2PT)
- находит на компьютере Steam и папку с конфигами доты
- записывает сетку в `hero_grid_config.json` — для всех аккаунтов сразу

Дальше просто заходишь в доту, а в драфте уже актуальная мета: общая сетка «All Roles» и отдельные сетки на Carry, Mid, Offlane, Support и Hard Support.

![preview-1](https://i.ibb.co/JjwqNcVz/Screenshot-1.png) 
![preview-2](https://i.ibb.co/SXFrFX3X/Screenshot-2-1.png) 
![preview-3](https://i.ibb.co/fYTR3Xkv/Screenshot-3-1.png)

## Автозагрузка

`--install` создаёт две задачи Планировщика задач Windows:

- **Dota2MetaGrid-Logon** — запуск при входе в систему (`--auto`);
- **Dota2MetaGrid-Daily** — запуск ежедневно в 12:00 (`--auto`).

Обе задачи запускают утилиту с флагом `--auto`: если с момента последнего
успешного обновления прошло меньше 20 часов, прогон пропускается. Момент
последнего успеха хранится в `state.json` рядом с exe (либо в
`%LOCALAPPDATA%\dota2-metagrid\state.json`).

Если при установке задач не хватит прав, программа сама попросит права
администратора (окно UAC) — они нужны только для записи задач в Планировщик.
Обычная работа и обновление сетки идут без прав администратора.

## Удаление из автозагрузки

Два способа на выбор:

1. Запустите в терминале:
   ```
   dota2-metagrid.exe --uninstall
   ```
2. Или просто запустите двойным кликом `remove-autostart.bat` из папки с exe —
   он сделает то же самое и покажет результат.

Оба способа удаляют задачи **Dota2MetaGrid-Logon** и **Dota2MetaGrid-Daily** из
Планировщика задач (если задач нет — ничего страшного, ошибки не будет). После
этого `dota2-metagrid.exe` можно просто удалить.

## Что именно записывается

Файл `hero_grid_config.json` — это родной формат сетки героев Dota 2:

```json
{
  "configs": [
    {
      "config_name": "Dota2ProTracker 7.xx - All Roles",
      "categories": [
        {
          "category_name": "Carry",
          "x_position": 0,
          "y_position": 0,
          "width": 240,
          "height": 120,
          "hero_ids": [74, 11, 50]
        }
      ]
    }
  ],
  "version": 3
}
```

Утилита не конструирует эту структуру сама — она извлекает готовый объект
из данных страницы и записывает его как есть. Обновляются **все** аккаунты,
найденные в `<Steam>/userdata` (если папки `570/remote/cfg` нет — она
создаётся). Перед первой перезаписью существующего конфига делается backup:
`hero_grid_config_backup.json` (существующий backup не затирается). Запись
атомарная: временный файл + `os.replace`, повредить конфиг обрывом записи
нельзя.

Steam ищется через реестр (`HKCU\Software\Valve\Steam`, значение `SteamPath`);
при необходимости путь задаётся флагом `--steam-path`.

## Сетки не появились в игре?

Самая частая причина — **Dota 2 была запущена во время обновления**. Игра
читает `hero_grid_config.json` только при старте и перезаписывает его старой
версией из памяти при выходе. Поэтому:

1. Полностью закройте Dota 2 и запустите утилиту ещё раз — обновлять сетку
   нужно при закрытой игре (утилита сама предупредит, если дота запущена).
2. Проверьте, что в игре выбран тот же аккаунт Steam, для которого обновлялась
   сетка (утилита обновляет все найденные аккаунты и пишет каждый путь в консоль).
3. Если для Dota 2 включён Steam Cloud — после обновления дождитесь
   синхронизации или перезапустите Steam.
4. Не помогло — пришлите файл `metagrid.log` (лежит рядом с exe) разработчикам:
   [github.com/paintdrip/dota2-metagrid-bot/issues](https://github.com/paintdrip/dota2-metagrid-bot/issues).

## Лицензия

[MIT](LICENSE)
