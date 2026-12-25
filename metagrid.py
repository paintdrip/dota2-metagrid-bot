#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dota2-metagrid-bot — ежедневное обновление метовой сетки героев Dota 2.

Скачивает сетку с https://dota2protracker.com/meta-hero-grids (режим D2PT Rating)
и записывает её в <Steam>/userdata/<id>/570/remote/cfg/hero_grid_config.json.
"""

from __future__ import annotations

import argparse
import http.client
import json
import logging
import logging.handlers
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

URL = "https://dota2protracker.com/meta-hero-grids"
DEFAULT_MODE = "d2ptrating"
AUTO_SKIP_HOURS = 20
# Documented Valve v3 public presets, not the interactive Hero Grid Studio page.
PRESETS = {"d2ptrating": "d2pt-classic", "d2pt-classic": "d2pt-classic",
           "role-tier-list": "role-tier-list", "pro-meta": "pro-meta"}
MAX_GRID_BYTES = 2 * 1024 * 1024
REQUEST_TIMEOUT = 30
USER_AGENT = "dota2-metagrid-bot (+https://github.com/paintdrip/dota2-metagrid-bot)"
STATE_DIR_NAME = "dota2-metagrid"
LOG_FILE_NAME = "metagrid.log"
LOG_MAX_BYTES = 1_000_000  # ~1 МБ на файл, всего 2 файла (текущий + 1 архивный)
MIN_TOTAL_HEROES = 50  # суммарно hero_ids во всех категориях — sanity check
TASK_LOGON = "Dota2MetaGrid-Logon"
TASK_DAILY = "Dota2MetaGrid-Daily"
SUPPORT_HINT = ("Если проблема повторяется — пришлите файл metagrid.log разработчикам: "
                "github.com/paintdrip/dota2-metagrid-bot/issues")

log = logging.getLogger("metagrid")


class MetaGridError(Exception):
    """Понятная пользователю ошибка (сообщение на русском)."""


# ---------------------------------------------------------------------------
# Получение готовой сетки из официального публичного JSON-экспорта
# ---------------------------------------------------------------------------

def grid_url(mode: str) -> str:
    try:
        slug = PRESETS[mode]
    except KeyError:
        raise MetaGridError(f"Неизвестный режим: {mode}. Доступны: {', '.join(PRESETS)}.") from None
    return f"{URL}/sync/preset/{slug}.json"


def _invalid_constant(value: str):
    raise ValueError(f"{value} не допускается в JSON")


def fetch_grid(url: str, verbose: bool = False) -> dict:
    """Скачать Valve v3 JSON без браузера, разбора HTML и выполнения JavaScript."""
    request = Request(url, headers={"Accept": "application/json", "User-Agent": USER_AGENT})
    try:
        with urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            if response.status != 200:
                raise MetaGridError(f"Dota2ProTracker: HTTP {response.status}. Конфиг не изменён.")
            body = response.read(MAX_GRID_BYTES + 1)
    except HTTPError as exc:
        exc.close()
        raise MetaGridError(f"Dota2ProTracker: HTTP {exc.code}. Конфиг не изменён.") from exc
    except (URLError, OSError, http.client.HTTPException) as exc:
        raise MetaGridError(f"Не удалось скачать сетку Dota2ProTracker: {exc}") from exc
    if len(body) > MAX_GRID_BYTES:
        raise MetaGridError("Размер ответа Dota2ProTracker превышает допустимый. Конфиг не изменён.")
    try:
        grid = json.loads(body.decode("utf-8-sig"), parse_constant=_invalid_constant)
    except (ValueError, RecursionError) as exc:
        raise MetaGridError("Dota2ProTracker не вернул корректный JSON сетки. "
                            "Конфиг не изменён.") from exc
    if not isinstance(grid, dict):
        raise MetaGridError("Ответ Dota2ProTracker не содержит объекта с configs. Конфиг не изменён.")
    if verbose:
        print(f"[sync] получено {len(body)} байт JSON")
    return grid


def validate_grid(grid: dict) -> None:
    """Проверить структуру сетки перед записью (fail fast, ошибка на русском).

    Клиент Dota 2 молча игнорирует битый hero_grid_config.json, поэтому
    невалидную структуру нельзя писать в файл.
    """
    problems: list[str] = []
    configs = grid.get("configs") if isinstance(grid, dict) else None
    if not isinstance(configs, list) or not configs:
        problems.append("нет непустого списка configs")
    else:
        total_heroes = 0
        non_empty_categories = 0
        for i, config in enumerate(configs):
            if not isinstance(config, dict):
                problems.append(f"configs[{i}] — не объект")
                continue
            if not isinstance(config.get("config_name"), str) or not config["config_name"]:
                problems.append(f"configs[{i}]: нет строкового config_name")
            categories = config.get("categories")
            if not isinstance(categories, list) or not categories:
                problems.append(f"configs[{i}] ({config.get('config_name', '?')}): "
                                "нет непустого списка categories")
                continue
            for j, category in enumerate(categories):
                if not isinstance(category, dict):
                    problems.append(f"configs[{i}].categories[{j}] — не объект")
                    continue
                if not isinstance(category.get("category_name"), str):
                    problems.append(f"configs[{i}].categories[{j}]: нет строкового category_name")
                hero_ids = category.get("hero_ids")
                if not isinstance(hero_ids, list):
                    problems.append(f"configs[{i}].categories[{j}] "
                                    f"({category.get('category_name', '?')}): hero_ids — не список")
                    continue
                bad = [h for h in hero_ids if not isinstance(h, int) or isinstance(h, bool) or h <= 0]
                if bad:
                    problems.append(f"configs[{i}].categories[{j}] "
                                    f"({category.get('category_name', '?')}): "
                                    f"невалидные hero_ids: {bad[:5]}")
                if hero_ids:
                    non_empty_categories += 1
                total_heroes += len(hero_ids)
        if configs and non_empty_categories == 0:
            problems.append("все категории пусты (ни одного hero_id)")
        if not problems and total_heroes < MIN_TOTAL_HEROES:
            problems.append(f"подозрительно мало героев суммарно: {total_heroes} "
                            f"(ожидается не менее {MIN_TOTAL_HEROES}) — похоже на обрезанные данные")
    version = grid.get("version") if isinstance(grid, dict) else None
    if type(version) is not int or version != 3:
        problems.append("ожидается формат Dota 2 (version: 3)")
    if problems:
        details = "; ".join(problems[:10])
        raise MetaGridError(
            f"Извлечённая сетка невалидна и НЕ была записана: {details}. "
            f"Сайт мог изменить формат данных. {SUPPORT_HINT}"
        )


# ---------------------------------------------------------------------------
# Проверка, запущена ли Dota 2
# ---------------------------------------------------------------------------

def _is_dota_running_linux(proc_root: str = "/proc") -> bool:
    """Поиск процесса dota2 по /proc (для разработки и тестов на Linux)."""
    for comm in Path(proc_root).glob("[0-9]*/comm"):
        try:
            if comm.read_text(errors="replace").strip() == "dota2":
                return True
        except OSError:
            continue
    return False


def is_dota_running() -> bool:
    """True, если запущен клиент Dota 2 (dota2.exe / dota2)."""
    if _is_windows():
        try:
            proc = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq dota2.exe", "/NH"],
                capture_output=True, timeout=15,
            )
        except (OSError, subprocess.TimeoutExpired):
            log.warning("Не удалось проверить запущенные процессы (tasklist)")
            return False
        out = proc.stdout or b""
        # Ответ может быть в OEM-кодировке — имя процесса ASCII, ищем по байтам
        return b"dota2.exe" in out.lower()
    if os.name == "posix":
        return _is_dota_running_linux()
    return False


# ---------------------------------------------------------------------------
# Steam / запись конфига
# ---------------------------------------------------------------------------

def find_steam_path(override: str | None = None) -> Path:
    """Определить путь к установленному Steam."""
    if override:
        path = Path(override)
        if not path.is_dir():
            raise MetaGridError(f"Указанный путь Steam не существует: {path}")
        return path
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                return Path(winreg.QueryValueEx(key, "SteamPath")[0])
        except (ImportError, OSError) as exc:
            raise MetaGridError(
                "Не удалось найти Steam в реестре (HKCU\\Software\\Valve\\Steam). "
                "Укажите путь вручную флагом --steam-path."
            ) from exc
    # Linux/macOS — для разработки и тестов
    for candidate in (Path.home() / ".steam/steam", Path.home() / ".local/share/Steam"):
        if candidate.is_dir():
            return candidate
    raise MetaGridError("Steam не найден. Укажите путь вручную флагом --steam-path.")


def find_cfg_dirs(steam_path: Path, user_id: str | None = None) -> list[Path]:
    """Найти директории cfg аккаунтов (userdata/<id>/570/remote/cfg).

    Берём только числовые папки реальных аккаунтов: служебные "0", "ac",
    "anonymous" и прочие нечисловые пропускаем.
    """
    userdata = steam_path / "userdata"
    if not userdata.is_dir():
        raise MetaGridError(
            f"В {steam_path} нет директории userdata — Dota 2 ни разу не запускалась?"
        )
    if user_id:
        ids = [user_id]
    else:
        ids = []
        for d in sorted(userdata.iterdir()):
            if not d.is_dir():
                continue
            if d.name.isdigit() and d.name != "0":
                ids.append(d.name)
            else:
                log.info("userdata: пропускаю служебную папку %s", d.name)
    if not ids:
        raise MetaGridError(f"В {userdata} не найдено ни одного аккаунта (числовых папок).")
    for uid in ids:
        log.info("Найден аккаунт Steam: %s", uid)
    return [userdata / uid / "570" / "remote" / "cfg" for uid in ids]


def verify_written_config(target: Path, grid: dict) -> None:
    """Пост-валидация: перечитать записанный файл и сравнить с тем, что писали."""
    try:
        written = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise MetaGridError(
            f"Записанный файл {target} не читается как JSON: {exc}. {SUPPORT_HINT}"
        ) from exc
    if written.get("configs") != grid.get("configs"):
        raise MetaGridError(
            f"Файл {target} после записи не совпадает с тем, что записывалось "
            f"(кто-то перезаписал файл?). {SUPPORT_HINT}"
        )


def grid_summary(grid: dict) -> list[str]:
    """Строки сводки по конфигам: имя, число категорий и героев."""
    lines = []
    for config in grid.get("configs", []):
        categories = config.get("categories", [])
        heroes = sum(len(c.get("hero_ids", [])) for c in categories)
        lines.append(f'{config.get("config_name", "?")}: '
                     f'{len(categories)} категорий, {heroes} героев')
    return lines


def write_grid_config(cfg_dir: Path, grid: dict, verbose: bool = False) -> Path:
    """Записать hero_grid_config.json: backup при первой перезаписи + атомарная запись."""
    cfg_dir.mkdir(parents=True, exist_ok=True)
    target = cfg_dir / "hero_grid_config.json"
    backup = cfg_dir / "hero_grid_config_backup.json"
    if target.exists() and not backup.exists():
        shutil.copy2(target, backup)
        if verbose:
            print(f"[config] создан backup: {backup}")
    payload = json.dumps(grid, ensure_ascii=False, indent=2)
    fd, tmp_name = tempfile.mkstemp(dir=cfg_dir, prefix=".hero_grid_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target


# ---------------------------------------------------------------------------
# State-файл (дедупликация запусков в режиме --auto)
# ---------------------------------------------------------------------------

def state_file_path() -> Path:
    """Путь к state.json: рядом с exe, в %LOCALAPPDATA% или в ~/.local/state."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / STATE_DIR_NAME / "state.json"
    localappdata = os.environ.get("LOCALAPPDATA")
    if os.name == "nt" and localappdata:
        return Path(localappdata) / STATE_DIR_NAME / "state.json"
    return Path.home() / ".local" / "state" / STATE_DIR_NAME / "state.json"


def setup_logging(log_path: Path | None = None, verbose: bool = False) -> Path:
    """Настроить лог прогона: metagrid.log рядом с state.json, с ротацией.

    Уровень INFO, при --verbose — DEBUG. Ротация: ~1 МБ на файл, 2 файла всего.
    """
    if log_path is None:
        log_path = state_file_path().parent / LOG_FILE_NAME
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log.setLevel(logging.DEBUG if verbose else logging.INFO)
    log.propagate = False
    for handler in list(log.handlers):
        log.removeHandler(handler)
        try:
            handler.close()
        except Exception:
            pass
    handler = logging.handlers.RotatingFileHandler(
        log_path, maxBytes=LOG_MAX_BYTES, backupCount=1, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(handler)
    return log_path


def read_last_success(path: Path) -> float | None:
    """Прочитать timestamp последнего успешного обновления (None, если нет/битый)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        ts = float(data.get("last_success"))
        return ts if ts > 0 else None
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def write_last_success(path: Path, ts: float | None = None) -> None:
    """Записать timestamp успешного обновления."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"last_success": ts if ts is not None else time.time()}),
        encoding="utf-8",
    )


def should_skip(path: Path, hours: float = AUTO_SKIP_HOURS, now: float | None = None) -> bool:
    """True, если последнее успешное обновление было меньше hours часов назад."""
    last = read_last_success(path)
    if last is None:
        return False
    return (now if now is not None else time.time()) - last < hours * 3600


# ---------------------------------------------------------------------------
# Автозагрузка Windows (Планировщик задач)
# ---------------------------------------------------------------------------

# Переменная окружения, через которую повышенной копии передаётся исходный пользователь
ELEVATED_ENV_VAR = "METAGRID_INSTALL_USER"


def _is_windows() -> bool:
    return os.name == "nt"


def _run_command_line() -> str:
    """Команда, которой запускать утилиту из Планировщика."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    return f'"{sys.executable}" "{os.path.abspath(__file__)}"'


def autorun_tasks_exist() -> bool:
    """True, если задачи автозагрузки уже созданы в Планировщике (только Windows)."""
    if not _is_windows():
        return False
    proc = subprocess.run(
        ["schtasks", "/Query", "/TN", TASK_LOGON], capture_output=True
    )
    return proc.returncode == 0


def maybe_offer_autorun(interactive: bool, is_windows: bool | None = None) -> None:
    """Предложить добавить утилиту в автозагрузку.

    Только при интерактивном запуске без аргументов (двойной клик по exe),
    на Windows и если задачи ещё не созданы.
    """
    if not interactive:
        return
    if is_windows is None:
        is_windows = _is_windows()
    if not is_windows:
        return
    if autorun_tasks_exist():
        return
    try:
        answer = input("Добавить в автозагрузку, чтобы сетка обновлялась каждый день? [Y/n]: ")
    except (EOFError, KeyboardInterrupt):
        print()
        return
    if answer.strip().lower() in ("", "y", "yes", "д", "да"):
        try:
            install_autorun()
        except (MetaGridError, subprocess.CalledProcessError) as exc:
            print(f"Не удалось добавить в автозагрузку: {exc}", file=sys.stderr)


def _task_commands(run: str, user: str | None = None) -> list[tuple[str, list[str]]]:
    """Команды schtasks для обеих задач.

    С user — добавляются /RU <user> /RL LIMITED (режим --install-elevated:
    задача привязывается к обычному пользователю, а не к админскому контексту).
    """
    tasks = [
        (TASK_LOGON, ["/SC", "ONLOGON"]),
        (TASK_DAILY, ["/SC", "DAILY", "/ST", "12:00"]),
    ]
    cmds: list[tuple[str, list[str]]] = []
    for name, schedule in tasks:
        cmd = ["schtasks", "/Create", "/TN", name, *schedule, "/TR", f"{run} --auto"]
        if user:
            cmd += ["/RU", user, "/RL", "LIMITED"]
        cmd.append("/F")
        cmds.append((name, cmd))
    return cmds


def _is_access_denied(proc: subprocess.CompletedProcess) -> bool:
    """True, если schtasks упал с ошибкой доступа (ru/en, любая кодировка консоли)."""
    if proc.returncode == 0:
        return False
    out = (proc.stdout or b"") + (proc.stderr or b"")
    if isinstance(out, bytes):
        # Консоль Windows может отвечать в OEM (cp866) или ANSI (cp1251) —
        # декодируем во всех вариантах и ищем без учёта регистра.
        variants = [out.decode(enc, errors="replace") for enc in ("utf-8", "cp866", "cp1251")]
    else:
        variants = [out]
    low = " ".join(variants).lower()
    return "access is denied" in low or "отказано в доступе" in low


def _current_user() -> str:
    """DOMAIN\\user текущего пользователя из переменных окружения."""
    user = os.environ.get("USERNAME", "")
    domain = os.environ.get("USERDOMAIN", "")
    return f"{domain}\\{user}" if domain and user else user


def _relaunch_elevated() -> None:
    """Перезапустить утилиту с правами администратора (UAC) для установки задач.

    Исходный интерактивный пользователь прокидывается через переменную
    окружения ELEVATED_ENV_VAR — дочерний процесс её наследует.
    """
    import ctypes

    os.environ[ELEVATED_ENV_VAR] = _current_user()
    if getattr(sys, "frozen", False):
        params = "--install-elevated"
    else:
        params = f'"{os.path.abspath(__file__)}" --install-elevated'
    # ShellExecuteW с глаголом "runas" показывает окно UAC
    rc = ctypes.windll.shell32.ShellExecuteW(
        None, "runas", sys.executable, params, None, 1
    )
    if rc <= 32:  # SE_ERR_ACCESSDENIED=5 (отказ в UAC) и прочие ошибки запуска
        raise MetaGridError(
            "Права администратора не получены (в окне UAC нажата «Нет»?). "
            "Автозагрузка НЕ установлена — можно повторить позже: "
            "dota2-metagrid.exe --install"
        )
    print("Открыто окно с правами администратора — установка продолжается в нём.")


def install_autorun() -> None:
    """Создать задачи автозагрузки; при нехватке прав — повтор через UAC."""
    if not _is_windows():
        raise MetaGridError("--install поддерживается только на Windows.")
    for name, cmd in _task_commands(_run_command_line()):
        proc = subprocess.run(cmd, capture_output=True)
        if _is_access_denied(proc):
            print("Недостаточно прав — запрашиваю права администратора (окно UAC)...")
            _relaunch_elevated()
            return
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or b"").decode(errors="replace").strip()
            raise MetaGridError(f"schtasks вернул ошибку {proc.returncode}: {detail}")
        print(f"Создана задача Планировщика: {name}")
    print("Готово. Сетка будет обновляться при входе в систему и ежедневно в 12:00.")
    print("(Повторные запуски в течение 20 часов пропускаются автоматически.)")


def install_autorun_elevated() -> None:
    """Режим --install-elevated: создание задач из повышенного процесса.

    Задачи создаются с /RU <исходный пользователь> /RL LIMITED, чтобы они
    работали от обычного юзера, а не от админского контекста.
    """
    if not _is_windows():
        raise MetaGridError("--install-elevated поддерживается только на Windows.")
    user = os.environ.get(ELEVATED_ENV_VAR) or _current_user()
    for name, cmd in _task_commands(_run_command_line(), user=user):
        subprocess.run(cmd, check=True)
        print(f"Создана задача Планировщика: {name} (пользователь: {user})")
    print("Готово. Сетка будет обновляться при входе в систему и ежедневно в 12:00.")
    print("(Повторные запуски в течение 20 часов пропускаются автоматически.)")


def uninstall_autorun() -> None:
    # Удаление задач текущего пользователя прав администратора не требует
    if not _is_windows():
        raise MetaGridError("--uninstall поддерживается только на Windows.")
    for name in (TASK_LOGON, TASK_DAILY):
        proc = subprocess.run(
            ["schtasks", "/Delete", "/TN", name, "/F"], capture_output=True, text=True
        )
        if proc.returncode == 0:
            print(f"Удалена задача Планировщика: {name}")
        else:
            print(f"Задача {name} не найдена (уже удалена?).")


# ---------------------------------------------------------------------------
# Основной сценарий
# ---------------------------------------------------------------------------

def run_update(args: argparse.Namespace) -> None:
    state_path = state_file_path()
    if args.auto and not args.force and should_skip(state_path):
        last = read_last_success(state_path)
        when = time.strftime("%d.%m.%Y %H:%M", time.localtime(last)) if last else "?"
        print(f"Пропуск: сетка уже обновлялась {when} (менее {AUTO_SKIP_HOURS} ч назад).")
        log.info("Пропуск: последнее успешное обновление %s", when)
        return

    url = grid_url(args.mode)
    print(f"Скачиваю метовую сетку с {url} ...")
    log.info("Скачиваю %s (режим: %s)", url, args.mode)
    grid = fetch_grid(url, verbose=args.verbose)
    validate_grid(grid)
    for line in grid_summary(grid):
        print(f"  {line}")
        log.info("Сетка: %s", line)

    if args.dry_run:
        print("Режим --dry-run: конфиг игры НЕ изменялся.")
        log.info("dry-run: запись пропущена")
        return

    # Клиент Dota 2 перезаписывает hero_grid_config.json при выходе из игры —
    # запись при запущенной игре бесполезна (файл затрётся старой версией)
    if is_dota_running():
        message = ("Dota 2 сейчас запущена. Игра перезаписывает hero_grid_config.json "
                   "при выходе — обновлённая сетка затрётся. Закройте Dota 2 полностью "
                   "и запустите утилиту ещё раз (либо используйте --force на свой риск).")
        if not args.force:
            log.error("Dota 2 запущена — запись отменена")
            raise MetaGridError(message)
        print(f"ВНИМАНИЕ: {message}")
        log.warning("Dota 2 запущена, но запись разрешена флагом --force")

    steam_path = find_steam_path(args.steam_path)
    log.info("Путь Steam: %s", steam_path)
    if args.verbose:
        print(f"[steam] путь: {steam_path}")
    cfg_dirs = find_cfg_dirs(steam_path, args.user_id)
    for cfg_dir in cfg_dirs:
        target = write_grid_config(cfg_dir, grid, verbose=args.verbose)
        verify_written_config(target, grid)
        print(f"Записано и проверено: {target}")
        log.info("Записано и проверено: %s", target)

    write_last_success(state_path)
    print("Готово. Если Dota 2 была запущена — перезапустите игру, чтобы увидеть сетку.")
    log.info("Обновление завершено успешно")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dota2-metagrid",
        description="Ежедневное обновление метовой сетки героев Dota 2 "
                    "с dota2protracker.com (режим D2PT Rating).",
    )
    parser.add_argument("--mode", default=DEFAULT_MODE, choices=tuple(PRESETS),
                        help=f"режим выбора героев (по умолчанию: {DEFAULT_MODE})")
    parser.add_argument("--auto", action="store_true",
                        help="тихий режим для автозагрузки: пропуск, если обновлялись "
                             f"менее {AUTO_SKIP_HOURS} ч назад")
    parser.add_argument("--force", action="store_true",
                        help="игнорировать дедупликацию в режиме --auto и "
                             "разрешить запись при запущенной Dota 2")
    parser.add_argument("--install", action="store_true",
                        help="добавить задачи в Планировщик задач Windows (автозагрузка)")
    # Скрытый флаг: служебный режим, вызывается только повышенной копией через UAC
    parser.add_argument("--install-elevated", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--uninstall", action="store_true",
                        help="удалить задачи из Планировщика задач Windows")
    parser.add_argument("--dry-run", action="store_true",
                        help="скачать и распарсить сетку, но не писать в конфиг игры")
    parser.add_argument("--verbose", action="store_true", help="подробный вывод")
    parser.add_argument("--steam-path", help="путь к Steam вручную (переопределяет реестр)")
    parser.add_argument("--user-id", help="обновить только указанный steam account id")
    return parser


def main(argv: list[str] | None = None) -> int:
    raw_args = sys.argv[1:] if argv is None else argv
    # Интерактивный запуск: без аргументов и с живой консолью (двойной клик по exe)
    interactive = not raw_args and sys.stdin.isatty()
    args = build_parser().parse_args(argv)
    try:
        setup_logging(verbose=args.verbose)
        log.info("Запуск: %s", " ".join(raw_args) or "(без аргументов)")
    except OSError as exc:
        # Лог — вспомогательная вещь, без него работаем дальше
        print(f"Предупреждение: не удалось открыть metagrid.log: {exc}", file=sys.stderr)
    # Повышенная копия запущена в новом окне — пауза в конце, чтобы юзер увидел результат
    pause_at_end = interactive or args.install_elevated
    try:
        if args.install_elevated:
            install_autorun_elevated()
            return 0
        if args.install:
            install_autorun()
            return 0
        if args.uninstall:
            uninstall_autorun()
            return 0
        run_update(args)
        if interactive:
            maybe_offer_autorun(interactive)
        return 0
    except MetaGridError as exc:
        log.error("%s", exc)
        print(f"Ошибка: {exc}", file=sys.stderr)
        if SUPPORT_HINT not in str(exc):
            print(SUPPORT_HINT, file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as exc:
        log.error("команда %s: %s", exc.cmd, exc)
        print(f"Ошибка: не удалось выполнить команду {exc.cmd}: {exc}", file=sys.stderr)
        print(SUPPORT_HINT, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Прервано пользователем.", file=sys.stderr)
        return 1
    finally:
        # Пауза, чтобы окно консоли не закрылось мгновенно при двойном клике
        if pause_at_end:
            try:
                input("Нажмите Enter для выхода...")
            except (EOFError, KeyboardInterrupt):
                pass


if __name__ == "__main__":
    # Windows consoles handle Unicode natively, but redirected streams may default
    # to cp1252, which cannot even encode our Russian --help text.
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and not stream.isatty():
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.exit(main())
