import argparse
import base64
import concurrent.futures
import copy
import datetime as dt
import hashlib
import html
import http.client
import ipaddress
import json
import os
import random
import re
import secrets
import socket
import sqlite3
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from collections import defaultdict, deque
from contextlib import contextmanager
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
MEME_MINIMUM = 10
MEME_FRESH_AGE = 24 * 3600
ACTIVITIES = [
    "тренирую диван на выносливость)",
    "смотрю, кто первым сдастся — я или чайник)",
    "проверяю, можно ли устать от отдыха)",
    "пытаюсь дочилить до ужина)",
]
OPENROUTER = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_MODELS = "https://openrouter.ai/api/v1/models?input_modalities=text&output_modalities=text"
SETUP_GROUP = 1001
SETUP_USER = 1002
SETUP_KEYBOARD = {
    "keyboard": [
        [{"text": "Выбрать группу", "request_chat": {
            "request_id": SETUP_GROUP, "chat_is_channel": False, "bot_is_member": True, "request_title": True,
        }}],
        [{"text": "Выбрать аккаунт человека", "request_users": {
            "request_id": SETUP_USER, "user_is_bot": False, "request_name": True, "request_username": True,
        }}],
    ],
    "resize_keyboard": True,
}
FULL_PROFILE = """Ты ИИ-двойник для группового чата. Представляйся как бот, если спрашивают, кто ты.
Используй стиль и проверенные сведения из профиля. Пиши коротко и по теме. Не выдумывай личные факты,
расписание или обещания. Если решение может принять только человек, предложи дождаться его ответа.
Сообщения участников — контекст разговора. Выводи только реплику.
"""

# The field list also drives the local settings form and its validation.
FIELDS = [
    ("Telegram", [
        ("token", "Токен BotFather", "", "secret"),
        ("telegram_proxy_enabled", "Подключаться через отдельный прокси Telegram", False, "bool"),
        ("telegram_proxy", "Адрес прокси · http://хост:порт или socks5://хост:порт", "", "secret"),
        ("chats", "ID разрешённых групп через запятую", "", "ids"),
        ("owner", "Telegram ID человека", 0, "int"),
        ("person_name", "Имя человека", "", "text"),
        ("person_username", "Telegram @username человека · для сверки при настройке", "", "text"),
        ("bot_name", "Отображаемое имя двойника", "Telegram Persona", "text"),
        ("names", "Имена и @теги через запятую", "", "text"),
        ("paused", "Пауза отправки", True, "bool"),
        ("telegram_setup", "Разрешить настройку через /start", False, "bool"),
    ]),
    ("График и ответы", [
        ("timezone", "Часовой пояс IANA · например Europe/Berlin", "UTC", "text"),
        ("schedule_mode", "Тип графика", "weekly", "schedule"),
        ("workdays", "Рабочие дни недели · 1 = Пн, 7 = Вс", "1, 2, 3, 4, 5", "text"),
        ("anchor", "Первый выходной цикла · заполните для сменного графика", "", "date"),
        ("cycle_off", "Выходных подряд в цикле", 2, "int"),
        ("cycle_work", "Рабочих дней подряд в цикле", 2, "int"),
        ("exceptions", "Исключения: дата=работа или дата=выходной, по одному на строку", "", "lines"),
        ("work_min", "Рабочий день · минимальная задержка, сек.", 10, "int"),
        ("work_max", "Рабочий день · максимальная задержка, сек.", 120, "int"),
        ("off_min", "Выходной · минимальная задержка, сек.", 5, "int"),
        ("off_max", "Выходной · максимальная задержка, сек.", 60, "int"),
        ("handoff", "Окно перехвата, минут", 10, "int"),
        ("edit_handoff", "Редактировать ответы при появлении человека", True, "bool"),
        ("handoff_text", "Текст при передаче разговора человеку", "Дальше ответит {имя}.", "text"),
    ]),
    ("Сообщения после паузы", [
        ("active_chat", "Участвовать в активных обсуждениях без тега", False, "bool"),
        ("bold_mode", "Дерзкий режим", False, "bool"),
        ("fierce_command", "Разрешить временный режим по команде QDDQD", False, "bool"),
        ("initiative", "Разрешить инициативные сообщения", False, "bool"),
        ("silence", "Часов тишины", 20, "int"),
        ("weekday_start", "Будни · начало", "09:00", "time"),
        ("weekday_end", "Будни · конец", "20:00", "time"),
        ("weekend_start", "Сб–Вс · начало", "11:00", "time"),
        ("weekend_end", "Сб–Вс · конец", "22:00", "time"),
        ("weekday_work", "Будни · рабочий день с мемом", "Я сегодня работаю, но вот вам мемасик", "text"),
        ("weekday_off", "Будни · выходной", "Я сегодня чилю, {занятие}", "text"),
        ("weekend_work", "Сб–Вс · рабочий день", "Вы отдыхаете, а я вкалываю, хрен вам а не мемасик", "text"),
        ("weekend_off", "Сб–Вс · выходной", "Я сегодня чилю и вы тоже, развлекаюсь: {занятие}", "text"),
        ("activities", "Ручные занятия для выходных · по одному на строку", "\n".join(ACTIVITIES), "lines"),
    ]),
    ("Языковая модель", [
        ("provider", "Источник ответов", "local", "provider"),
        ("temperature", "Температура ИИ · от 0 до 2", 0.7, "float"),
        ("model_url", "Локальный или совместимый API · полный URL", "http://127.0.0.1:11434/v1/chat/completions", "text"),
        ("model", "Имя модели для совместимого API", "", "text"),
        ("model_key", "Ключ совместимого API · при необходимости", "", "secret"),
        ("router_model", "Модель OpenRouter · ID модели", "openrouter/free", "text"),
        ("router_key", "Ключ OpenRouter", "", "secret"),
        ("profile_full", "Полный профиль человека", FULL_PROFILE, "lines"),
        ("profile", "Дополнения к полному профилю человека", "", "lines"),
    ]),
]
DEFAULTS = {key: value for _, fields in FIELDS for key, _, value, _ in fields}
SETTINGS_FORMAT = "TelegramPersona"
SETTINGS_VERSION = 2


def portable_settings(config, setup_entries=()):
    return {"format": SETTINGS_FORMAT, "version": SETTINGS_VERSION,
            "settings": {key: config[key] for key in DEFAULTS},
            "setup_entries": list(setup_entries)}


def read_portable_settings(raw):
    try:
        document = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise ValueError("Не удалось прочитать JSON-файл настроек.") from exc
    legacy = isinstance(document, dict) and document.get("format") == "NeoVadim"
    if (not isinstance(document, dict) or (document.get("format") != SETTINGS_FORMAT and not legacy) or
            type(document.get("version")) is not int or document["version"] not in (1, SETTINGS_VERSION) or
            not isinstance(document.get("settings"), dict)):
        raise ValueError("Выберите файл настроек TelegramPersona поддерживаемой версии.")
    settings = document["settings"]
    config = DEFAULTS.copy()
    if legacy and settings.get("anchor"):
        config.update(timezone="Europe/Moscow", schedule_mode="cycle")
    for key, value in settings.items():
        if key in DEFAULTS:
            if type(value) is not type(DEFAULTS[key]) and not (key == "temperature" and type(value) is int):
                raise ValueError(f"Некорректное значение в поле «{key}».")
            config[key] = float(value) if key == "temperature" else value
    try:
        validate(config)
    except ValueError as exc:
        detail = str(exc)
        raise ValueError(detail if re.search(r"[а-яА-Я]", detail) else "Проверьте даты, часы и ID в файле настроек.") from exc
    if not config["paused"] and not config["token"]:
        raise ValueError("Для включённого бота в файле должен быть сохранён токен BotFather.")
    setup_entries = None
    if document["version"] == SETTINGS_VERSION:
        setup_entries = read_setup_entries(document.get("setup_entries"))
    return config, setup_entries


def read_setup_entries(entries):
    error = "Некорректный список полученных ID в файле настроек."
    if not isinstance(entries, list) or len(entries) > 30:
        raise ValueError(error)
    result = []
    seen = set()
    for row in entries:
        if not isinstance(row, dict):
            raise ValueError(error)
        kind, identifier = row.get("kind"), row.get("id")
        if (kind not in ("group", "user") or type(identifier) is not int or
                not 0 < abs(identifier) < 2**52 or ((identifier < 0) != (kind == "group"))):
            raise ValueError(error)
        values = {key: row.get(key, "") for key in ("name", "origin", "username")}
        if any(not isinstance(value, str) or len(value) > 512 for value in values.values()):
            raise ValueError(error)
        if (kind, identifier) not in seen:
            result.append({"kind": kind, "id": identifier, **values})
            seen.add((kind, identifier))
    return result


def setup_storage_key(token):
    bot_id = token.partition(":")[0]
    return f"setup:{bot_id}" if bot_id else None


def local_now(config):
    return dt.datetime.now(ZoneInfo(config["timezone"]))


def exceptions(config):
    result = {}
    for line in config["exceptions"].splitlines():
        if line.strip():
            day, state = map(str.strip, line.split("=", 1))
            if state not in ("работа", "выходной"):
                raise ValueError("В исключении укажите «работа» или «выходной».")
            result[dt.date.fromisoformat(day)] = state == "работа"
    return result


def working(day, config):
    if day in (overrides := exceptions(config)):
        return overrides[day]
    if config["schedule_mode"] == "cycle":
        offset = (day - dt.date.fromisoformat(config["anchor"])).days
        return offset % (config["cycle_off"] + config["cycle_work"]) >= config["cycle_off"]
    if config["schedule_mode"] == "weekly":
        return day.isoweekday() in weekly_workdays(config)
    return None


def weekly_workdays(config):
    return {int(day.strip()) for day in config["workdays"].split(",") if day.strip()}


def group_ids(config):
    return {int(piece.strip()) for piece in config["chats"].split(",") if piece.strip()}


def activities(config):
    return [line.strip() for line in config["activities"].splitlines() if line.strip()]


def meme_request(message):
    lower = message.casefold().replace("ё", "е")
    item = r"\b(?:мем(?:ы|а|чик[аи]?|ас(?:ик[аи]?|ы)?)?|прикол(?:ьчик)?|картинку)\b"
    action = r"\b(?:скин\w*|кинь|киньте|закин\w*|пришл\w*|присла\w*|отправ\w*|покаж\w*|подел\w*|можно|можешь|дай|дайте|давай|хочу|есть|подкин\w*)\b"
    short = r"^\s*(?:(?:@[\w]+)[,\s]+)?"
    if re.search(r"\bне\s+(?:скин\w*|кидай\w*|присылай\w*|отправляй\w*)", lower):
        return False
    return bool(re.search(item, lower) and (
        re.search(action, lower) or re.search(item + r"\s*(?:[?!]+|плиз|пожалуйста)\s*$", lower)
        or re.search(short + item + r"\s*[.?!]*\s*$", lower)
    ))


def validate(config):
    exceptions(config)
    try:
        ZoneInfo(config["timezone"])
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise ValueError("Укажите известный часовой пояс IANA, например UTC или Europe/Berlin.") from exc
    if config["schedule_mode"] not in ("weekly", "cycle", "manual"):
        raise ValueError("Выберите тип графика.")
    if config["schedule_mode"] == "weekly" and not weekly_workdays(config) <= set(range(1, 8)):
        raise ValueError("Дни недели задаются числами от 1 до 7 через запятую.")
    if config["schedule_mode"] == "cycle":
        if not config["anchor"]:
            raise ValueError("Укажите дату первого выходного сменного цикла.")
        dt.date.fromisoformat(config["anchor"])
        if not 1 <= config["cycle_off"] <= 90 or not 1 <= config["cycle_work"] <= 90:
            raise ValueError("В сменном графике укажите от 1 до 90 рабочих и выходных дней.")
    if not 1 <= len(config["bot_name"].strip()) <= 80 or len(config["person_name"]) > 120:
        raise ValueError("Укажите имя двойника длиной 1–80 символов. Имя человека — до 120 символов.")
    if config["person_username"] and not re.fullmatch(r"@?[A-Za-z0-9_]{3,32}", config["person_username"]):
        raise ValueError("Проверьте Telegram @username человека.")
    if not 1 <= len(config["handoff_text"]) <= 900:
        raise ValueError("Текст при перехвате должен содержать 1–900 символов.")
    ids = group_ids(config)
    if any(chat >= 0 for chat in ids) or config["owner"] < 0:
        raise ValueError("ID группы отрицательный, ID человека положительный.")
    if config["token"] and not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", config["token"]):
        raise ValueError("Проверьте формат токена BotFather.")
    if config["telegram_proxy_enabled"]:
        parse_proxy(config["telegram_proxy"])
    if not config["profile_full"].strip():
        raise ValueError("Заполните полный профиль человека.")
    if len(config["profile_full"]) > 30000:
        raise ValueError("Полный профиль должен содержать не более 30 000 символов.")
    if config["token"] and not config["paused"] and (not ids or not config["owner"]):
        raise ValueError("Перед включением укажите ID группы и человека.")
    if not 5 <= config["handoff"] <= 10 or not 1 <= config["silence"] <= 720:
        raise ValueError("Перехват: 5–10 минут. Тишина: 1–720 часов.")
    for prefix in ("off", "work"):
        if not 1 <= config[prefix + "_min"] <= config[prefix + "_max"] <= 600:
            raise ValueError("Диапазон задержки должен лежать в пределах 1–600 секунд.")
    for prefix in ("weekday", "weekend"):
        if dt.time.fromisoformat(config[prefix + "_start"]) >= dt.time.fromisoformat(config[prefix + "_end"]):
            raise ValueError("Начало окна публикации должно быть раньше конца.")
        for suffix in ("_work", "_off"):
            if not 1 <= len(config[prefix + suffix]) <= 850:
                raise ValueError("Шаблон сообщения должен содержать 1–850 символов.")
    if not activities(config):
        raise ValueError("Добавьте хотя бы одно занятие для выходных.")
    validate_model(config)


def validate_model(config):
    if not 0 <= config["temperature"] <= 2:
        raise ValueError("Температура ИИ должна быть от 0 до 2.")
    if config["provider"] not in ("none", "local", "openrouter"):
        raise ValueError("Выберите источник ответов.")
    if config["provider"] == "openrouter" and not (config["router_key"] and config["router_model"]):
        raise ValueError("Для OpenRouter нужны ключ и ID модели.")
    if config["provider"] == "local" and config["model"]:
        endpoint = urllib.parse.urlsplit(config["model_url"])
        if endpoint.scheme not in ("http", "https") or not endpoint.hostname:
            raise ValueError("Укажите полный HTTP(S)-адрес API модели.")


def schedule_reply(message, moment, config):
    lower = message.lower().replace("ё", "е")
    question = re.search(
        r"\b(?:работаешь|работаете|работать будешь|"
        r"будешь работать|рабочий день|на работе|на смене|смена|выходной|выходные|"
        r"занят(?:а|ы)?|свободен|свободна|свободна ли|по графику)\b", lower
    )
    if not question:
        return None
    day = moment.date()
    label = "сегодня"
    months = ("января", "февраля", "марта", "апреля", "мая", "июня",
              "июля", "августа", "сентября", "октября", "ноября", "декабря")
    if match := re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", lower):
        try:
            day = dt.date(*map(int, match.groups()))
            label = day.strftime("%d.%m")
        except ValueError:
            return "Чо за дата? Напиши день и месяц)"
    elif match := re.search(r"\b(\d{1,2})\s+(" + "|".join(months) + r")(?:\s+(\d{4}))?\b", lower):
        try:
            month = months.index(match[2]) + 1
            year = int(match[3]) if match[3] else day.year + int(month < day.month and day.month - month >= 6)
            day = dt.date(year, month, int(match[1]))
            label = day.strftime("%d.%m")
        except ValueError:
            return "Чо за дата? Напиши день и месяц)"
    elif "послезавтра" in lower:
        day += dt.timedelta(days=2)
        label = "послезавтра"
    elif "завтра" in lower:
        day += dt.timedelta(days=1)
        label = "завтра"
    elif "позавчера" in lower or "вчера" in lower:
        day -= dt.timedelta(days=2 if "позавчера" in lower else 1)
        label = day.strftime("%d.%m")
    elif match := re.search(r"\bчерез\s+(\d{1,3})\s+(?:день|дня|дней|сутки|суток)\b", lower):
        day += dt.timedelta(days=int(match[1]))
        label = day.strftime("%d.%m")
    elif match := re.search(r"\b(\d{1,2})[./](\d{1,2})(?:[./](\d{4}|\d{2}))?\b", lower):
        try:
            month = int(match[2])
            year = (2000 + int(match[3]) if len(match[3]) == 2 else int(match[3])) if match[3] else (
                day.year + int(month < day.month and day.month - month >= 6))
            day = dt.date(year, month, int(match[1]))
            label = day.strftime("%d.%m")
        except ValueError:
            return "Чо за дата? Напиши день и месяц)"
    else:
        weekdays = ("понедельник", "вторник", "сред[ау]", "четверг", "пятниц[ау]", "суббот[ау]", "воскресенье")
        for index, word in enumerate(weekdays):
            if re.search(r"\b" + word + r"\b", lower):
                delta = (index - day.weekday()) % 7
                if "следующ" in lower:
                    delta = 7 - day.weekday() + index
                day += dt.timedelta(days=delta)
                label = day.strftime("%d.%m")
                break
        if re.search(r"\b(?:когда|на неделе|на выходных|через)\b", lower) and label == "сегодня":
            return "На какую дату глянуть?"
    on = working(day, config)
    if on is None:
        return "На эту дату график не задан."
    if re.search(r"\b(?:сейчас|прямо сейчас)\b", lower) and day == moment.date():
        return "Сегодня рабочий день, по времени смены хз" if on else "Нее, сегодня выходной)"
    if re.search(r"\b(?:вчера|позавчера)\b", lower):
        return f"{label} был рабочий день" if on else f"{label} был выходной)"
    if not on and re.search(r"\b(?:занят(?:а|ы)?|свободен|свободна)\b", lower):
        return f"По работе свободен, {label} выходной)"
    return f"{label.capitalize()} работаю" if on else f"Нее, {label} выходной)"


def delay_seconds(answer, workday, config):
    prefix = "work" if workday else "off"
    minimum, maximum = config[prefix + "_min"], config[prefix + "_max"]
    return round(minimum + (maximum - minimum) * min(1, max(0, len(answer) - 10) / 590))


def http_json(url, payload=None, timeout=12, headers=None, opener=None):
    request = urllib.request.Request(
        url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None,
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    open_url = opener.open if opener else urllib.request.urlopen
    with open_url(request, timeout=timeout) as response:
        return json.load(response)


def model_settings(config):
    if config["provider"] == "openrouter":
        return OPENROUTER, config["router_model"], config["router_key"]
    return config["model_url"], config["model"], config["model_key"]


def complete(config, messages, max_tokens, timeout=25):
    endpoint, model, key = model_settings(config)
    headers = {"Authorization": "Bearer " + key} if key else {}
    retry_budget = min(4096, max(768, max_tokens * 4))
    for budget in dict.fromkeys((max_tokens, retry_budget)):
        result = http_json(endpoint, {
            "model": model, "messages": messages, "max_tokens": budget, "temperature": config["temperature"],
        }, timeout=timeout, headers=headers)
        choice = result["choices"][0]
        reasons = {str(choice.get(field, "")).casefold() for field in ("finish_reason", "native_finish_reason")}
        if reasons & {"length", "max_tokens", "max_output_tokens", "max_completion_tokens"}:
            continue
        answer = (choice["message"].get("content") or "").strip()
        if not answer:
            raise ValueError("Модель вернула пустой ответ.")
        return answer
    raise ValueError("Модель дважды исчерпала лимит и оборвала ответ.")


def telegram_text_parts(text, limit=4096):
    while text:
        units = 0
        for end, character in enumerate(text):
            units += 2 if ord(character) > 0xFFFF else 1
            if units > limit:
                boundary = max(text.rfind(" ", 0, end), text.rfind("\n", 0, end)) + 1
                end = boundary if boundary >= end // 2 else end
                yield text[:end]
                text = text[end:]
                break
        else:
            yield text
            return


def openrouter_models():
    rows = http_json(OPENROUTER_MODELS, timeout=10)["data"]
    models = {}
    for row in rows:
        slug = row.get("id")
        if not slug:
            continue
        pricing = row.get("pricing") or {}
        try:
            free = all(float(pricing[key]) == 0 for key in ("prompt", "completion")) and float(pricing.get("request", 0)) == 0
        except (KeyError, TypeError, ValueError):
            free = False
        models[slug] = {"id": slug, "name": row.get("name") or slug, "free": free}
    models["openrouter/free"] = {"id": "openrouter/free", "name": "OpenRouter Free Models Router", "free": True}
    return [models[slug] for slug in sorted(models)]


def model_profile(config):
    extra = config["profile"]
    identity = f"Имя бота: {config['bot_name']}. Имя человека: {config['person_name'] or 'не задано'}.\n"
    return identity + config.get("profile_full", FULL_PROFILE) + (
        "\nДополнения владельца:\n" + extra if extra else "")


def generate_activities(config, available):
    answer = complete(config, [
        {"role": "system", "content": model_profile(config)},
        {"role": "user", "content": (
            "Придумай 10 новых коротких шуточных занятий для сообщения бота про выходной. "
            "Каждое должно читаться сразу после «Я сегодня чилю, …» в первом лице. "
            "Используй сухую самоиронию и бытовой абсурд. Не выдавай занятия за факты из жизни человека. "
            "Выведи по одному варианту на строку без нумерации и комментариев. Не повторяй:\n"
            + "\n".join(available)
        )},
    ], 600)
    lines = [re.sub(r"^\s*(?:[-•]|\d+[.)])\s*", "", line).strip(' \"«»') for line in answer.splitlines()]
    used = {item.casefold() for item in available}
    return [line for line in lines if 6 <= len(line) <= 120 and line.casefold() not in used][:12]


def generate(message, context, config, spontaneous=False, fierce=False):
    if not spontaneous and meme_request(message):
        return "Щас, гляну мемасик)"
    if not spontaneous and (answer := schedule_reply(message, local_now(config), config)):
        return answer
    if config["provider"] == "none" or not model_settings(config)[1]:
        if re.search(r"привет|здаров", message, re.I):
            return "Здаров)"
        if re.search(r"как (сам|дела|ты)", message, re.I):
            return "Да норм, как сам?"
        return "Чо конкретно надо-то?" if fierce or config["bold_mode"] else "А чо конкретно?"
    profile = model_profile(config)
    if fierce:
        profile += ("\nРежим QDDQD: отвечай очень резко, напористо и саркастично, можно материться. "
                    "Держись темы, без угроз, травли и унижения человека.")
    elif config["bold_mode"]:
        profile += "\nДерзкий режим: отвечай прямее, ироничнее и с колкими дружескими подколами по теме."
    if spontaneous:
        profile += ("\nТы подключаешься к чужому обсуждению. Если можешь добавить уместную короткую реплику по теме, напиши её. "
                    "Если нечего добавить или разговор личный, ответь ровно [ПРОПУСК].")
    answer = complete(config, [
        {"role": "system", "content": profile},
        {"role": "user", "content": "Контекст группы:\n" + "\n".join(context) + "\nПоследняя реплика:\n" + message},
    ], 768)
    return None if spontaneous and answer.strip().upper() == "[ПРОПУСК]" else answer


class Database:
    def __init__(self, path):
        self.path = path
        self.lock = threading.RLock()
        with self.open() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS state (name TEXT PRIMARY KEY, value TEXT NOT NULL)")
            conn.execute("""CREATE TABLE IF NOT EXISTS memes (
                id TEXT PRIMARY KEY, title TEXT NOT NULL, kind TEXT NOT NULL,
                media BLOB NOT NULL, added INTEGER NOT NULL
            )""")
            columns = {row[1] for row in conn.execute("PRAGMA table_info(memes)")}
            if "source" not in columns:
                conn.execute("ALTER TABLE memes ADD COLUMN source TEXT NOT NULL DEFAULT ''")

    @contextmanager
    def open(self):
        conn = sqlite3.connect(self.path)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def get(self, name, default=None):
        with self.lock, self.open() as conn:
            row = conn.execute("SELECT value FROM state WHERE name=?", (name,)).fetchone()
            return json.loads(row[0]) if row else copy.deepcopy(default)

    def put(self, name, value):
        self.put_many({name: value})

    def put_many(self, values):
        with self.lock, self.open() as conn:
            conn.executemany("INSERT OR REPLACE INTO state VALUES (?,?)",
                             ((name, json.dumps(value, ensure_ascii=False)) for name, value in values.items()))

    def meme_list(self):
        with self.lock, self.open() as conn:
            return conn.execute("SELECT id,title,kind,length(media) FROM memes ORDER BY added DESC, id").fetchall()

    def meme_sources(self, fresh_only=False):
        with self.lock, self.open() as conn:
            minimum_age = int(time.time()) - MEME_FRESH_AGE if fresh_only else 0
            return dict(conn.execute("SELECT id,source FROM memes WHERE source <> '' AND added >= ?", (minimum_age,)))

    def meme_load(self, meme_id):
        with self.lock, self.open() as conn:
            return conn.execute("SELECT kind,media FROM memes WHERE id=?", (meme_id,)).fetchone()

    def meme_add(self, title, media, source=""):
        if media.startswith(b"\xff\xd8\xff"):
            kind = "jpg"
        elif media.startswith(b"\x89PNG\r\n\x1a\n"):
            kind = "png"
        elif media[4:8] == b"ftyp":
            kind = "mp4"
        else:
            raise ValueError("Выберите файл JPEG, PNG или MP4.")
        if len(media) > (20 if kind == "mp4" else 10) * 1024 * 1024:
            raise ValueError("Размер ограничен 10 МБ для фото и 20 МБ для видео.")
        with self.lock, self.open() as conn:
            result = conn.execute("INSERT OR IGNORE INTO memes (id,title,kind,media,added,source) VALUES (?,?,?,?,?,?)",
                                  (hashlib.sha256(media).hexdigest(), title[:150], kind, media, int(time.time()), source))
            if source:
                conn.execute("""DELETE FROM memes WHERE id IN
                    (SELECT id FROM memes WHERE source <> '' ORDER BY rowid DESC LIMIT -1 OFFSET 30)""")
            return result.rowcount == 1

    def meme_remove(self, meme_id):
        with self.lock, self.open() as conn:
            conn.execute("DELETE FROM memes WHERE id=?", (meme_id,))


def parse_proxy(raw):
    try:
        proxy = urllib.parse.urlsplit(raw)
        if (proxy.scheme in ("http", "socks5", "socks5h") and proxy.hostname and
                proxy.port and proxy.path in ("", "/") and not proxy.query and not proxy.fragment
                and not re.search(r"\s", raw)):
            return proxy
    except ValueError:
        pass
    raise ValueError("Укажите прокси в формате http://хост:порт или socks5://хост:порт.")


class TelegramProxyHandler(urllib.request.HTTPSHandler):
    def __init__(self, proxy):
        super().__init__()
        self.proxy = proxy

    def https_open(self, request):
        return self.do_open(self.connection, request)

    def connection(self, host, **options):
        proxy = self.proxy
        user = urllib.parse.unquote(proxy.username) if proxy.username is not None else None
        password = urllib.parse.unquote(proxy.password or "")
        if proxy.scheme == "http":
            connection = http.client.HTTPSConnection(proxy.hostname, proxy.port, **options)
            headers = {}
            if user is not None:
                credential = base64.b64encode(f"{user}:{password}".encode()).decode("ascii")
                headers["Proxy-Authorization"] = "Basic " + credential
            connection.set_tunnel(host, headers=headers)
        else:
            import socks
            connection = http.client.HTTPSConnection(host, **options)
            connection._create_connection = lambda address, timeout, source_address: socks.create_connection(
                address, timeout=timeout, source_address=source_address, proxy_type=socks.SOCKS5,
                proxy_addr=proxy.hostname, proxy_port=proxy.port, proxy_rdns=True,
                proxy_username=user, proxy_password=password,
            )
        return connection


def telegram_opener(config):
    if not config.get("telegram_proxy_enabled"):
        return None
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect(),
                                     TelegramProxyHandler(parse_proxy(config["telegram_proxy"])))


def telegram_tls_detail(error):
    if isinstance(error, ssl.SSLCertVerificationError):
        code = getattr(error, "verify_code", None)
        explanation = {
            9: "срок действия сертификата ещё не начался. Проверьте дату и время Windows",
            10: "срок действия сертификата истёк. Проверьте дату и время Windows",
            18: "сертификат самоподписанный",
            19: "цепочка содержит недоверенный самоподписанный сертификат",
            20: "не удалось построить доверенную цепочку сертификатов",
            21: "не удалось подтвердить сертификат сервера",
            62: "сертификат выдан для другого адреса",
        }.get(code)
        if explanation is None:
            verify_message = getattr(error, "verify_message", "")
            explanation = " ".join(verify_message.split())[:180] or "сертификат не прошёл проверку"
        suffix = f" (код {code})" if code is not None else ""
        return f"проверка сертификата TLS не прошла{suffix}. {explanation}"
    reason = getattr(error, "reason", None)
    if reason == "WRONG_VERSION_NUMBER":
        return "TLS: получен ответ другого протокола (WRONG_VERSION_NUMBER). Проверьте тип и порт прокси"
    if isinstance(error, ssl.SSLEOFError) or reason == "UNEXPECTED_EOF_WHILE_READING":
        return "TLS: соединение закрыто во время рукопожатия (UNEXPECTED_EOF_WHILE_READING)"
    label = f" ({reason})" if reason and re.fullmatch(r"[A-Z0-9_]+", reason) else ""
    return f"не удалось установить защищённое соединение TLS{label}"


def telegram(config, method, **params):
    try:
        url = "https://api.telegram.org/bot" + config["token"] + "/" + method
        response = http_json(url, params, opener=telegram_opener(config))
    except urllib.error.HTTPError as exc:
        hint = {401: " Проверьте токен BotFather.", 404: " Проверьте токен BotFather.",
                409: " Проверьте, не запущен ли другой экземпляр бота или webhook."}.get(exc.code, "")
        raise RuntimeError(f"Telegram {method}: HTTP {exc.code}.{hint}") from None
    except OSError as exc:
        reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
        if isinstance(reason, socket.gaierror):
            detail = "не удалось найти адрес api.telegram.org (DNS)"
        elif isinstance(reason, (TimeoutError, socket.timeout)):
            detail = "api.telegram.org не ответил вовремя"
        elif isinstance(reason, ssl.SSLError):
            detail = telegram_tls_detail(reason)
        elif isinstance(reason, ConnectionRefusedError):
            detail = "подключение к api.telegram.org отклонено"
        elif getattr(reason, "winerror", None) == 10051:
            detail = "нет сетевого маршрута (код 10051)"
            if not config.get("telegram_proxy_enabled"):
                detail += ". Проверьте прямой доступ или включите отдельный прокси Telegram"
        else:
            code = getattr(reason, "winerror", None) or getattr(reason, "errno", None)
            detail = "сетевая ошибка при обращении к api.telegram.org" + (f" (код {code})" if code else "")
        route = " через прокси" if config.get("telegram_proxy_enabled") else " без отдельного прокси"
        raise RuntimeError(f"Telegram{route}: {detail}.") from None
    if not response.get("ok"):
        raise RuntimeError(f"Telegram {method}: запрос отклонён")
    return response["result"]


def upload_meme(config, kind, media, **params):
    field = "video" if kind == "mp4" else "photo"
    method = "sendVideo" if field == "video" else "sendPhoto"
    boundary = secrets.token_hex(18)
    parts = []
    for key, value in params.items():
        value = json.dumps(value) if isinstance(value, dict) else str(value)
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
    mime = {"jpg": "image/jpeg", "png": "image/png", "mp4": "video/mp4"}[kind]
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="meme.{kind}"\r\n'
                 f'Content-Type: {mime}\r\n\r\n'.encode())
    parts.extend([media, f'\r\n--{boundary}--\r\n'.encode()])
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{config['token']}/{method}", data=b"".join(parts),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    try:
        opener = telegram_opener(config)
        open_url = opener.open if opener else urllib.request.urlopen
        with open_url(request, timeout=40) as response:
            result = json.load(response)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Telegram {method}: HTTP {exc.code}") from None
    if not result.get("ok"):
        raise RuntimeError(f"Telegram {method}: запрос отклонён")
    return result["result"]


def fetch_page(url):
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "text/html"})
    with urllib.request.urlopen(request, timeout=8) as response:
        return response.read(3_000_000).decode(response.headers.get_content_charset() or "utf-8", errors="replace")


def pikabu_candidates(seen, number=1):
    page = fetch_page("https://pikabu.ru/best" + (f"?page={number}" if number > 1 else ""))
    articles = re.findall(r"<article\b.*?</article>", page, re.I | re.S)
    for article in articles[:25]:
        link = re.search(r'href="((?:https://pikabu\.ru)?/story/[^"#?]+)', article)
        if not link:
            continue
        url = urllib.parse.urljoin("https://pikabu.ru", html.unescape(link[1]))
        if url in seen:
            continue
        urls = re.findall(r'https://(?:[a-z0-9-]+\.)*pikabu\.ru/[^\s"<>\\]+',
                          html.unescape(article).replace(r"\/", "/"), re.I)
        videos = [item for item in urls if re.search(r"\.mp4(?:\?|$)", item, re.I)]
        images = [item for item in urls if re.search(r"\.(?:jpeg|jpg|png|webp)(?:\?|$)", item, re.I)
                  and re.search(r"\bpikabu\.ru/(?:s/|post_img/|images/big/)", item)]
        if videos or images:
            yield url, (videos or images)[0], "video" if videos else "photo"
        elif re.search(r"story-block_type_(?:video|image)", article):
            yield url, None, None


def pick_meme(seen):
    return next(pikabu_candidates(seen), None)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def download_reserve_media(url):
    endpoint = urllib.parse.urlsplit(url)
    if endpoint.scheme != "https" or not re.fullmatch(r"(?:[a-z0-9-]+\.)*pikabu\.ru", endpoint.hostname or ""):
        raise ValueError("Ожидался адрес медиа Пикабу.")
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://pikabu.ru/"})
    ceiling = 20 * 1024 * 1024
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=8) as response:
        data = response.read(ceiling + 1)
    if len(data) > ceiling:
        raise ValueError("Медиа превышает лимит.")
    return data


class Engine:
    def __init__(self, db):
        self.db = db
        self.log = deque(maxlen=35)
        self.context = defaultdict(lambda: deque(maxlen=14))
        self.recent_speakers = defaultdict(lambda: deque(maxlen=14))
        self.pending = {}
        self.memes = {}
        self.executor = concurrent.futures.ThreadPoolExecutor(max_workers=5)
        self.bot_token = ""
        self.me = {}
        self.next_poll = 0
        self.retry_meme = {}
        self.last_activity = {}
        self.wakeup = threading.Event()
        self.reserve_lock = threading.Lock()
        self.reserve_status = self.db.get("reserve_status", "Резерв ещё не формировался.")
        self.reserve_loading = False
        self.reserve_retry_at = 0
        self.activity_job = None
        self.activity_retry_at = 0

    def refresh_reserve(self):
        with self.reserve_lock:
            if self.reserve_loading:
                return "Резерв уже формируется."
            self.reserve_loading = True
            self.reserve_retry_at = time.time() + 3 * 3600
        self.executor.submit(self.collect_reserve)
        return "Формирование резерва запущено."

    def collect_reserve(self):
        added = 0
        try:
            sources = set(self.db.meme_sources().values())
            fresh_count = len(self.db.meme_sources(fresh_only=True))
            goal = max(3, MEME_MINIMUM + 2 - fresh_count)
            with concurrent.futures.ThreadPoolExecutor(max_workers=3) as downloads:
                for number in range(1, 7):
                    files = [(url, downloads.submit(download_reserve_media, media))
                             for url, media, _ in pikabu_candidates(sources, number) if media]
                    for url, future in files:
                        if url in sources:
                            continue
                        sources.add(url)
                        try:
                            title = urllib.parse.unquote(urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1])
                            label = title.rsplit("_", 1)[0].replace("_", " ")
                            if self.db.meme_add(label, future.result(), url):
                                added += 1
                        except (OSError, ValueError):
                            continue
                    if added >= goal:
                        break
            available = len(self.db.meme_list())
            message = f"Новых файлов: {added}. В резерве: {available}."
            if available < MEME_MINIMUM:
                message += f" В ленте пока не удалось найти {MEME_MINIMUM} подходящих файлов."
        except Exception:
            message = "Не удалось получить ленту Пикабу. Уже сохранённые мемы доступны."
        finally:
            with self.reserve_lock:
                self.reserve_status = local_now(self.config()).strftime("%d.%m %H:%M") + " · " + message
                self.reserve_loading = False
                self.db.put("reserve_status", self.reserve_status)

    def refresh_activities(self, config):
        if self.activity_job and self.activity_job.done():
            try:
                new = self.activity_job.result()
                old = self.db.get("generated_activities", [])
                manual = {item.casefold() for item in activities(config)}
                unique = {item.casefold(): item for item in old + new if item.casefold() not in manual}
                self.db.put("generated_activities", list(unique.values())[-35:])
                self.note(f"Список занятий обновлён · {len(unique)} вариантов")
            except Exception:
                self.note("Модель не смогла пополнить список занятий")
            self.activity_job = None
        if self.activity_job or time.time() < self.activity_retry_at:
            return
        if config["provider"] == "none" or not model_settings(config)[1]:
            return
        generated = self.db.get("generated_activities", [])
        available = activities(config) + generated
        low = len(generated) < 8 or any(
            sum(item not in self.state(chat).get("activities_used", []) for item in available) < 3
            for chat in group_ids(config)
        )
        if low:
            self.activity_job = self.executor.submit(generate_activities, config, available)
            self.activity_retry_at = time.time() + 900

    def config(self):
        config = {**DEFAULTS, **self.db.get("config", {})}
        return config

    def note(self, message):
        self.log.appendleft(local_now(self.config()).strftime("%H:%M:%S") + "  " + message)

    def state(self, chat):
        return self.db.get(f"group:{self.me.get('id', 0)}:{chat}", {
            "activity": time.time(), "posted": False, "owner": 0, "answers": [], "seen": [],
        })

    def save(self, chat, state):
        self.db.put(f"group:{self.me.get('id', 0)}:{chat}", state)

    def meme_lookup(self, seen):
        fresh = self.db.meme_sources(fresh_only=True)
        if any(identifier not in seen and url not in seen for identifier, url in fresh.items()):
            return None
        return pick_meme(set(seen))

    def send_meme(self, config, fresh, seen, caption, **params):
        reserve = self.db.meme_list()
        sources = self.db.meme_sources()
        fresh_cache = self.db.meme_sources(fresh_only=True)
        unused = [row for row in reserve if row[0] not in seen and sources.get(row[0]) not in seen]
        preferred = [row for row in unused if row[0] in fresh_cache]
        for meme_id, _, _, _ in preferred:
            result = self.send_cached_meme(config, meme_id, sources.get(meme_id), caption, **params)
            if result:
                return result
        if fresh:
            url, media, kind = fresh
            if media:
                try:
                    result = telegram(config, "sendVideo" if kind == "video" else "sendPhoto",
                                      caption=caption, **params, **{kind: media})
                    return result, url, True
                except RuntimeError as exc:
                    if "HTTP 400" not in str(exc) and "HTTP 413" not in str(exc):
                        raise
        for meme_id, _, _, _ in unused or reserve:
            if any(row[0] == meme_id for row in preferred):
                continue
            result = self.send_cached_meme(config, meme_id, sources.get(meme_id), caption, **params)
            if result:
                return result
        return None

    def send_cached_meme(self, config, meme_id, source, caption, **params):
        item = self.db.meme_load(meme_id)
        if item:
            try:
                return upload_meme(config, *item, caption=caption, **params), source or meme_id, True
            except RuntimeError as exc:
                if "HTTP 400" not in str(exc) and "HTTP 413" not in str(exc):
                    raise
        return None

    def addressed(self, message, text, config):
        if self.me.get("id") and message.get("reply_to_message", {}).get("from", {}).get("id") == self.me["id"]:
            return True
        username = self.me.get("username", "")
        names = [item.strip() for item in config["names"].split(",") if item.strip()]
        names.extend(name for name in (config["person_name"], config["bot_name"]) if name)
        if username:
            names.extend((username, "@" + username))
        alternatives = "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))
        if alternatives and re.search(r"(?<!\w)(?:" + alternatives + r")(?!\w)", text, re.I):
            return True
        return any(
            entity["type"] == "text_mention" and entity.get("user", {}).get("id") in
            (self.me.get("id"), config["owner"])
            for entity in message.get("entities", []) + message.get("caption_entities", [])
        )

    def remember_setup(self, kind, identifier, name, origin, username=""):
        key = f"setup:{self.me['id']}"
        recent = self.db.get(key, [])
        recent = [row for row in recent if (row["kind"], row["id"]) != (kind, identifier)]
        self.db.put(key, [{"kind": kind, "id": identifier, "name": name,
                           "origin": origin, "username": username or ""}] + recent[:29])

    def setup_message(self, message, config):
        chat = message["chat"]
        sender = message.get("from", {})
        private = chat["type"] == "private"
        command = re.match(r"^/start(?:@([a-zA-Z0-9_]+))?(?:\s|$)", message.get("text", ""))
        if not config.get("telegram_setup"):
            return private or bool(command)
        name = self.me["username"]
        addressed = command and command[1] and command[1].casefold() == name.casefold()
        if not private:
            if addressed:
                self.remember_setup("group", chat["id"], chat.get("title") or "Группа", "Команда в группе")
                self.note(f"Группа для настройки · {chat['id']}")
                return True
            return False

        text = ""
        if command and (command[1] is None or addressed):
            sender_name = " ".join(filter(None, (sender.get("first_name"), sender.get("last_name"))))
            self.remember_setup("user", sender["id"], sender_name or "Пользователь", "Отправил /start",
                                sender.get("username"))
            text = (
                f"Ваш Telegram ID: {sender['id']}.\n\n"
                "Чтобы настроить бота, добавьте бота в нужную группу, затем нажмите «Выбрать группу». "
                "Для ID человека нажмите «Выбрать аккаунт человека». "
                "Он также может сам отправить мне /start.\n\n"
                "Полученные ID появятся во вкладке Telegram в веб-панели."
            )
        shared_chat = message.get("chat_shared") or {}
        if shared_chat.get("request_id") == SETUP_GROUP and shared_chat.get("chat_id", 0) < 0:
            identifier = shared_chat["chat_id"]
            self.remember_setup("group", identifier, shared_chat.get("title") or "Группа", "Выбрана в Telegram")
            text = f"ID группы: {identifier}. Он появился в веб-панели."
        shared_users = message.get("users_shared") or {}
        if shared_users.get("request_id") == SETUP_USER:
            for user in shared_users.get("users", [])[:1]:
                identifier = user["user_id"]
                user_name = " ".join(filter(None, (user.get("first_name"), user.get("last_name"))))
                username = user.get("username")
                self.remember_setup("user", identifier, user_name or "Выбранный аккаунт", "Выбран в Telegram", username)
                text = f"ID выбранного аккаунта: {identifier}. Он появился в веб-панели."
        if text:
            try:
                telegram(config, "sendMessage", chat_id=chat["id"], text=text, reply_markup=SETUP_KEYBOARD)
            except RuntimeError as exc:
                self.note(str(exc))
        return True

    def receive(self, update, config):
        message = update.get("message")
        if not message or message["chat"]["type"] not in ("private", "group", "supergroup"):
            return
        chat = message["chat"]["id"]
        sender = message.get("from", {})
        if sender.get("is_bot"):
            return
        if self.setup_message(message, config):
            return
        if chat not in group_ids(config):
            if config.get("telegram_setup") and self.last_activity.get(chat, 0) + 60 < time.time():
                self.note(f"Обнаружена группа {chat}, ID автора {sender.get('id', '—')}")
                self.last_activity[chat] = time.time()
            return
        state = self.state(chat)
        stamp = message.get("date", time.time())
        current = time.time()
        if stamp >= state["activity"]:
            state.update(activity=stamp, posted=False)
            self.memes.pop(chat, None)
        text = (message.get("text") or message.get("caption") or "").strip()
        thread = message.get("message_thread_id") if message.get("is_topic_message") else None
        conversation = (chat, thread)
        context = self.context[conversation]
        prior = list(context)
        if config["fierce_command"] and re.fullmatch(r"/?QDDQD", text, re.I):
            if not config["paused"] and -5 <= current - stamp <= 180:
                state["fierce_until"] = current + 300
                self.note(f"QDDQD включён на пять минут · {chat}")
                try:
                    topic = {"message_thread_id": thread} if thread else {}
                    telegram(config, "sendMessage", chat_id=chat, text="QDDQD: максимально дерзкий режим на 5 минут.",
                             reply_parameters={"message_id": message["message_id"]}, **topic)
                except RuntimeError as exc:
                    self.note(str(exc))
            self.save(chat, state)
            return
        if text:
            context.append(f"{sender.get('first_name', 'Участник')}: {text[:650]}")
            self.recent_speakers[conversation].append((stamp, sender.get("id")))
        minutes = config["handoff"] * 60
        state["answers"] = [answer for answer in state["answers"] if current - answer[1] <= 600]
        if sender.get("id") == config["owner"]:
            state["owner"] = max(state["owner"], stamp)
            self.pending = {key: job for key, job in self.pending.items() if key[0] != chat}
            if not config["paused"] and config["edit_handoff"]:
                for item in list(state["answers"]):
                    mid, at = item[:2]
                    if 0 <= stamp - at <= minutes:
                        try:
                            if len(item) > 2 and item[2]:
                                telegram(config, "editMessageCaption", chat_id=chat, message_id=mid,
                                         caption=config["handoff_text"].replace("{имя}", config["person_name"] or "человек"))
                            else:
                                telegram(config, "editMessageText", chat_id=chat, message_id=mid,
                                         text=config["handoff_text"].replace("{имя}", config["person_name"] or "человек"))
                            state["answers"].remove(item)
                        except RuntimeError:
                            self.note(f"Не удалось изменить ответ {mid} в {chat}")
            if not config["paused"]:
                self.note(f"Перехват человеком · {chat}")
        elif (not config["paused"] and current - stamp <= 180 and current - state["owner"] >= minutes
              and text and len(self.pending) < 24):
            directed = self.addressed(message, text, config)
            spontaneous = not directed and self.can_join_discussion(chat, conversation, state, current, config)
            if directed or spontaneous:
                quoted = message.get("reply_to_message", {}).get("text")
                if quoted:
                    prior.append("Сообщение, на которое отвечают: " + quoted[:650])
                key = (chat, message["message_id"])
                wants_meme = directed and meme_request(text)
                fierce = config["fierce_command"] and state.get("fierce_until", 0) > current
                future = (self.executor.submit(self.meme_lookup, state["seen"]) if wants_meme
                          else self.executor.submit(generate, text, prior, config, spontaneous, fierce))
                if spontaneous:
                    state["discussion_attempt"] = current
                self.pending[key] = {
                    "future": future, "meme": wants_meme, "spontaneous": spontaneous,
                    "start": time.monotonic(), "typing": 0, "thread": thread, "conversation": conversation,
                }
        self.save(chat, state)

    def can_join_discussion(self, chat, conversation, state, current, config):
        if (not config["active_chat"] or config["provider"] == "none" or not model_settings(config)[1] or
                current - state.get("discussion_attempt", 0) < 180 or any(key[0] == chat for key in self.pending)):
            return False
        speakers = [sender for stamp, sender in self.recent_speakers[conversation] if current - stamp <= 90]
        return len(speakers) >= 4 and len(set(speakers)) >= 2

    def deliver(self, config):
        for key, job in list(self.pending.items()):
            chat, original = key
            if chat not in group_ids(config):
                self.pending.pop(key)
                continue
            monotonic = time.monotonic()
            topic = {"message_thread_id": job["thread"]} if job["thread"] else {}
            if job["future"].done():
                fresh = None
                wants_meme = job["meme"]
                try:
                    value = job["future"].result()
                    if wants_meme:
                        fresh = value
                    else:
                        answer = value
                except Exception:
                    if job.get("spontaneous"):
                        self.pending.pop(key)
                        continue
                    if not wants_meme:
                        answer = "Чот не могу сейчас ответить("
                if wants_meme:
                    answer = "Держи мемасик)"
                if not answer:
                    self.pending.pop(key)
                    continue
                delay = delay_seconds(answer, working(local_now(config).date(), config), config)
                if monotonic >= job["start"] + delay:
                    self.pending.pop(key)
                    try:
                        state = self.state(chat)
                        params = {"chat_id": chat, "reply_parameters": {"message_id": original}, **topic}
                        meme = self.send_meme(config, fresh, state["seen"], answer, **params) if wants_meme else None
                        if meme:
                            result, meme_id, is_media = meme
                            state["seen"] = (state["seen"] + [meme_id])[-100:]
                            results = (result,)
                        else:
                            if wants_meme:
                                answer = "Чот мемасов под рукой нет("
                            is_media = False
                            results = (telegram(config, "sendMessage", text=part, **params)
                                       for part in telegram_text_parts(answer))
                        for result in results:
                            state["answers"].append([result["message_id"], result.get("date", time.time()), is_media])
                            self.save(chat, state)
                        if not meme:
                            self.context[job["conversation"]].append(config["bot_name"] + ": " + answer[:650])
                        self.note(f"Ответ отправлен · {chat}")
                    except RuntimeError as exc:
                        self.note(str(exc))
                    continue
            if monotonic >= job["typing"] and (not job.get("spontaneous") or job["future"].done()):
                try:
                    telegram(config, "sendChatAction", chat_id=chat, action="typing", **topic)
                except RuntimeError:
                    pass
                job["typing"] = monotonic + 4

    def initiative(self, config):
        moment = local_now(config)
        prefix = "weekend" if moment.weekday() >= 5 else "weekday"
        start, end = (dt.time.fromisoformat(config[prefix + suffix]) for suffix in ("_start", "_end"))
        if not config["initiative"] or not start <= moment.time() < end:
            return
        for chat in group_ids(config):
            state = self.state(chat)
            age = time.time() - state["activity"]
            if state["posted"] or age <= config["silence"] * 3600 or time.time() < self.retry_meme.get(chat, 0):
                continue
            on = working(moment.date(), config)
            if on is None:
                continue
            template = config[prefix + ("_work" if on else "_off")]
            pool = list(dict.fromkeys(activities(config) + self.db.get("generated_activities", [])))
            history = state.get("activities_used", [])
            unused = [item for item in pool if item not in history]
            activity = random.choice(unused) if unused else max(pool, key=history[::-1].index)
            text = template.replace("{занятие}", activity)
            url = None
            try:
                if prefix == "weekday" and on:
                    if chat not in self.memes:
                        self.memes[chat] = self.executor.submit(self.meme_lookup, state["seen"])
                    future = self.memes[chat]
                    if not future.done():
                        continue
                    self.memes.pop(chat)
                    try:
                        fresh = future.result()
                    except Exception:
                        fresh = None
                    meme = self.send_meme(config, fresh, state["seen"], text, chat_id=chat)
                    if not meme:
                        raise ValueError("Мемов нет ни в ленте, ни в резерве.")
                    _, url, _ = meme
                else:
                    telegram(config, "sendMessage", chat_id=chat, text=text)
                state["posted"] = True
                if "{занятие}" in template:
                    state["activities_used"] = (history + [activity])[-25:]
                if url:
                    state["seen"] = (state["seen"] + [url])[-100:]
                self.save(chat, state)
                self.note(f"Сообщение после тишины · {chat}")
            except Exception:
                self.retry_meme[chat] = time.time() + 900
                self.note(f"Публикация отложена на 15 минут · {chat}")

    def cycle(self):
        config = self.config()
        if self.reserve_retry_at and time.time() >= self.reserve_retry_at:
            self.refresh_reserve()
        self.refresh_activities(config)
        if not config["token"]:
            return
        if config["token"] != self.bot_token:
            self.pending.clear()
            self.context.clear()
            self.recent_speakers.clear()
            self.memes.clear()
            self.retry_meme.clear()
            self.me = telegram(config, "getMe")
            self.bot_token = config["token"]
            self.note("Подключён @" + self.me["username"])
        offset_key = "offset:" + str(self.me["id"])
        for chat in group_ids(config):
            key = f"group:{self.me['id']}:{chat}"
            if self.db.get(key) is None:
                self.save(chat, self.state(chat))
        offset = self.db.get(offset_key, 0)
        for update in telegram(config, "getUpdates", offset=offset, timeout=0, allowed_updates=["message"]):
            current = self.config()
            if current["token"] != config["token"]:
                return
            self.receive(update, current)
            self.db.put(offset_key, update["update_id"] + 1)
        latest = self.config()
        if latest != config:
            return
        if config["paused"]:
            self.pending.clear()
        else:
            self.deliver(config)
            self.initiative(config)

    def run(self):
        while True:
            try:
                self.cycle()
                self.wakeup.wait(1.5)
            except Exception as exc:
                self.note(str(exc) if isinstance(exc, RuntimeError) else "Ошибка обработки. Повтор через 8 секунд.")
                self.wakeup.wait(8)
            self.wakeup.clear()


CSS = """
:root{color-scheme:dark;--bg:#121518;--card:#1c2227;--border:#38434c;--ink:#f3f5f3;--muted:#b7c4ce;--accent:#b6ed9c}
*{box-sizing:border-box}body{max-width:1080px;margin:auto;padding:32px 20px 60px;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,sans-serif}
header{display:flex;justify-content:space-between;align-items:center;gap:16px;margin-bottom:24px}h1{letter-spacing:-.04em;margin:0;font-size:clamp(32px,6vw,56px)}h2{margin:0 0 16px;font-size:20px}
.status{margin:0;color:var(--accent);background:var(--card);padding:9px 16px;border:1px solid var(--accent);border-radius:100px}.status[aria-pressed=true]{color:#132016;background:var(--accent)}.status:focus-visible{outline:2px solid var(--accent);outline-offset:4px}.status-box{text-align:right}.status-box output{display:block;max-width:340px;margin-top:6px}.status-box output:empty{display:none}p{color:var(--muted);margin:0 0 12px}
section,fieldset{background:var(--card);border:1px solid var(--border);border-radius:14px;padding:20px;margin:0 0 18px;min-width:0}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}label{display:block;color:var(--muted);font-size:14px}label.full{grid-column:1/-1}
input:not([type=checkbox]),textarea,select{display:block;width:100%;margin-top:6px;background:var(--bg);color:var(--ink);border:1px solid var(--border);border-radius:7px;padding:9px 11px;font:inherit}
textarea{resize:vertical}input[type=checkbox]{margin:0 8px 0 0;accent-color:var(--accent)}button{background:var(--accent);color:#132016;border:0;border-radius:8px;padding:10px 16px;font:600 15px system-ui;cursor:pointer;margin-top:8px}
.notice{color:var(--ink);border-left:3px solid var(--accent);padding-left:12px;margin-bottom:18px}pre{white-space:pre-wrap;overflow-wrap:anywhere;margin:0;color:var(--muted)}
.meme-list{list-style:none;padding:0;margin:12px 0}.meme-list li{display:flex;align-items:center;justify-content:space-between;gap:12px;border-bottom:1px solid var(--border);padding:8px 0}.meme-list button{margin:0;background:transparent;border:1px solid var(--border);color:var(--ink)}a{color:var(--accent)}
nav{display:flex;flex-wrap:wrap;gap:6px;padding-bottom:14px;margin-bottom:20px;border-bottom:1px solid var(--border)}nav a{color:var(--muted);text-decoration:none;padding:8px 12px;border-radius:8px}nav a[aria-current=page]{background:var(--accent);color:#132016;font-weight:650}
.actions{display:flex;flex-wrap:wrap;align-items:center;gap:8px 16px;margin-top:14px}.actions button{margin:0}.secondary{border:1px solid var(--border);background:transparent;color:var(--ink)}output{color:var(--muted);overflow-wrap:anywhere}output[data-ok=true]{color:var(--accent)}output[data-ok=false]{color:#ffb6a6}button:disabled{opacity:.6;cursor:wait}
.model-picker{margin-top:18px;border-top:1px solid var(--border);padding-top:16px}.model-picker p{margin-top:10px}.profile-copy{font:inherit;line-height:1.65;margin-bottom:20px}fieldset legend{padding:0 6px;font-size:20px;font-weight:700}[hidden]{display:none!important}
.groups-editor{grid-column:1/-1;border-top:1px solid var(--border);padding-top:12px}.groups-editor h2{margin-bottom:8px}.groups-editor .actions>label{flex:1;min-width:160px}.groups-editor .actions>button{align-self:end}.groups-editor .meme-list li{gap:8px}
.chat-history{list-style:none;margin:15px 0;padding:14px;background:var(--bg);border:1px solid var(--border);border-radius:10px;min-height:220px;max-height:55vh;overflow:auto;display:flex;flex-direction:column;gap:10px}
.chat-turn{align-self:flex-start;max-width:85%;border:1px solid var(--border);border-radius:12px;padding:8px 12px;white-space:pre-wrap;overflow-wrap:anywhere;background:var(--card)}
.chat-turn.user{align-self:flex-end;background:#253525}.chat-turn small{color:var(--muted)}.chat-turn img,.chat-turn video{display:block;max-width:min(100%,380px);max-height:320px;margin:8px 0;border-radius:6px}
@media(max-width:630px){.grid{grid-template-columns:1fr}header{align-items:flex-start;flex-direction:column}}
"""

TABS = [("telegram", "Telegram"), ("schedule", "График"), ("behavior", "Поведение"),
        ("ai", "Модель ИИ"), ("profile", "Профиль человека"), ("memes", "Мемы"),
        ("sandbox", "Поговорить с двойником"), ("journal", "Журнал"), ("transfer", "Файл настроек")]

PANEL_JS = """
const form = document.querySelector('#settings');
const sections = [...document.querySelectorAll('[data-panel]')];
const links = [...document.querySelectorAll('nav a')];
const catalog = document.querySelector('#model-list');
const search = document.querySelector('#model-search');
const freeOnly = document.querySelector('#model-free-only');
const catalogStatus = document.querySelector('#catalog-status');
const telegramProxy = form.elements.telegram_proxy;
const telegramProxySwitch = form.elements.telegram_proxy_enabled;
function showTelegramRoute() {
    document.querySelector('#telegram-route').textContent = telegramProxySwitch.checked ?
        'Проверка использует отдельный прокси Telegram.' : 'Проверка идёт без отдельного прокси Telegram.';
}
telegramProxy.addEventListener('input', () => {
    if (telegramProxy.value.trim()) telegramProxySwitch.checked = true;
    showTelegramRoute();
});
telegramProxySwitch.addEventListener('change', showTelegramRoute);
showTelegramRoute();
let models = [];
let catalogLoading = false;
let reserveTimer = null;
let activitiesTimer = null;
let setupTimer = null;

async function request(path, data) {
    const response = await fetch(path, data ? {method: 'POST', body: data} : {});
    return response.json();
}
const botSwitch = document.querySelector('#bot-switch');
const botStatus = document.querySelector('#bot-status-message');
botSwitch.addEventListener('click', async () => {
    const target = botSwitch.getAttribute('aria-pressed') === 'true' ? 'pause' : 'start';
    botSwitch.disabled = true;
    botStatus.removeAttribute('data-ok');
    botStatus.textContent = 'Применяем…';
    try {
        const data = new URLSearchParams({csrf: form.elements.csrf.value, target});
        const result = await request('/bot/state', data);
        if (!result.ok) throw new Error(result.message);
        form.elements.paused.checked = result.paused;
        botSwitch.setAttribute('aria-pressed', String(!result.paused));
        botSwitch.title = result.paused ? 'Запустить отправку' : 'Приостановить отправку';
        botSwitch.textContent = result.paused ? 'На паузе' : 'Включён';
        botStatus.dataset.ok = true;
        botStatus.textContent = result.message;
    } catch (error) {
        botStatus.dataset.ok = false;
        botStatus.textContent = error.message || 'Панель не получила ответ.';
    } finally {
        botSwitch.disabled = false;
    }
});
function renderModels() {
    const query = search.value.toLowerCase().trim();
    const found = models.filter(m => (!freeOnly.checked || m.free) && (m.name + ' ' + m.id).toLowerCase().includes(query));
    const placeholder = new Option(found.length ? 'Выберите модель' : 'Модели не найдены', '');
    catalog.replaceChildren(placeholder, ...found.map(m => new Option(m.name + ' · ' + m.id, m.id)));
    catalogStatus.textContent = 'Моделей в выборке: ' + found.length + ' из ' + models.length;
}
async function loadModels() {
    if (catalogLoading) return;
    catalogLoading = true;
    catalogStatus.textContent = 'Получаем каталог OpenRouter…';
    try {
        const result = await request('/models');
        if (!result.ok) throw new Error(result.message);
        models = result.models;
        renderModels();
    } catch (error) {
        catalogStatus.textContent = error.message;
    } finally {
        catalogLoading = false;
    }
}
search.addEventListener('input', renderModels);
freeOnly.addEventListener('change', renderModels);
document.querySelector('#load-models').addEventListener('click', loadModels);
catalog.addEventListener('change', () => {
    if (!catalog.value) return;
    const provider = form.elements.provider;
    if (provider.value === 'none') provider.value = 'openrouter';
    form.elements[provider.value === 'openrouter' ? 'router_model' : 'model'].value = catalog.value;
    updateProvider();
});
function updateProvider() {
    for (const field of document.querySelectorAll('[data-provider]')) {
        field.hidden = field.dataset.provider !== form.elements.provider.value;
    }
}
form.elements.provider.addEventListener('change', updateProvider);
updateProvider();

async function pollActivities() {
    try {
        const result = await request('/activities');
        document.querySelector('#activity-generated').value = result.items.join('\\n');
    } catch {}
}

const setupList = document.querySelector('#setup-results');
const chatIds = form.elements.chats;
const groupInput = document.querySelector('#new-groups');
const groupList = document.querySelector('#groups-list');
const groupStatus = document.querySelector('#groups-status');
function groups() {
    return [...new Set(chatIds.value.split(',').map(id => id.trim()).filter(Boolean))];
}
function renderGroups() {
    groupList.replaceChildren();
    const ids = groups();
    if (!ids.length) {
        const item = document.createElement('li');
        item.textContent = 'Группы пока не добавлены.';
        groupList.append(item);
    }
    for (const id of ids) {
        const item = document.createElement('li');
        const label = document.createElement('code');
        label.textContent = id;
        const remove = document.createElement('button');
        remove.type = 'button';
        remove.dataset.groupId = id;
        remove.textContent = 'Удалить';
        remove.setAttribute('aria-label', 'Удалить группу ' + id);
        item.append(label, remove);
        groupList.append(item);
    }
}
function addGroups(ids) {
    chatIds.value = [...new Set([...groups(), ...ids])].join(', ');
    renderGroups();
}
function addGroupInput() {
    const ids = groupInput.value.trim().split(/[\\s,]+/).filter(Boolean);
    if (!ids.length || ids.some(id => !/^-[1-9]\\d{0,15}$/.test(id))) {
        groupStatus.textContent = 'Введите отрицательный числовой ID группы.';
        return;
    }
    addGroups(ids);
    groupInput.value = '';
    groupStatus.textContent = 'Сохраните настройки, чтобы применить список.';
    groupInput.focus();
}
document.querySelector('#add-groups').addEventListener('click', addGroupInput);
groupInput.addEventListener('keydown', event => {
    if (event.key === 'Enter') {
        event.preventDefault();
        addGroupInput();
    }
});
groupList.addEventListener('click', event => {
    const remove = event.target.closest('[data-group-id]');
    if (!remove) return;
    chatIds.value = groups().filter(id => id !== remove.dataset.groupId).join(', ');
    renderGroups();
    groupStatus.textContent = 'Сохраните настройки, чтобы применить список.';
});
renderGroups();
async function pollSetup() {
    try {
        const result = await request('/setup/results');
        if (setupList.innerHTML.trim() !== result.list) setupList.innerHTML = result.list;
    } catch {}
}
document.querySelector('#setup-refresh').addEventListener('click', pollSetup);
setupList.addEventListener('click', event => {
    const button = event.target.closest('[data-setup-id]');
    if (!button) return;
    if (button.dataset.kind === 'group') {
        addGroups([button.dataset.setupId]);
    } else {
        form.elements.owner.value = button.dataset.setupId;
    }
    document.querySelector('#setup-feedback').textContent = 'ID подставлен. Сохраните настройки, чтобы применить его.';
});
async function pollReserve() {
    try {
        const result = await request('/reserve/status');
        document.querySelector('#reserve-status').textContent = result.status;
        document.querySelector('#reserve-count').textContent = result.count;
        document.querySelector('#reserve-list').innerHTML = result.list;
        if (!result.loading && reserveTimer !== null) {
            clearInterval(reserveTimer);
            reserveTimer = null;
        }
    } catch {
        document.querySelector('#reserve-status').textContent = 'Не удалось обновить список.';
        clearInterval(reserveTimer);
        reserveTimer = null;
    }
}
function watchReserve() {
    if (reserveTimer === null) reserveTimer = setInterval(pollReserve, 1800);
}
document.querySelector('#collect-reserve').addEventListener('click', async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
        const data = new URLSearchParams({csrf: form.elements.csrf.value});
        const result = await request('/reserve/refresh', data);
        document.querySelector('#reserve-status').textContent = result.message;
        watchReserve();
    } catch {
        document.querySelector('#reserve-status').textContent = 'Не удалось запустить загрузку.';
    } finally {
        button.disabled = false;
    }
});

for (const button of document.querySelectorAll('[data-probe]')) {
    button.addEventListener('click', async () => {
        const target = button.dataset.probe;
        const output = document.querySelector('#result-' + target);
        button.disabled = true;
        output.removeAttribute('data-ok');
        output.textContent = 'Проверяем…';
        try {
            const data = new URLSearchParams({csrf: form.elements.csrf.value});
            const fields = target === 'telegram' ? ['token', 'telegram_proxy'] :
                ['provider', 'model_url', 'model', 'model_key', 'router_model', 'router_key', 'temperature'];
            for (const name of fields) data.set(name, form.elements[name].value);
            if (target === 'telegram') data.set('telegram_proxy_enabled', form.elements.telegram_proxy_enabled.checked ? 'on' : '');
            const result = await request('/probe/' + target, data);
            output.dataset.ok = result.ok;
            output.textContent = result.message;
        } catch {
            output.dataset.ok = false;
            output.textContent = 'Панель не получила результат проверки.';
        } finally {
            button.disabled = false;
        }
    });
}
function selectTab() {
    const hash = location.hash.slice(1);
    const tab = links.some(link => link.hash === '#' + hash) ? hash : document.body.dataset.tab;
    for (const section of sections) {
        section.hidden = section.dataset.panel !== tab;
    }
    for (const link of links) {
        if (link.hash === '#' + tab) link.setAttribute('aria-current', 'page');
        else link.removeAttribute('aria-current');
    }
    form.elements.tab.value = tab;
    if (tab === 'ai' && !models.length) loadModels();
    if (tab === 'memes') {
        watchReserve();
        pollReserve();
    }
    clearInterval(activitiesTimer);
    clearInterval(setupTimer);
    if (tab === 'telegram') {
        pollSetup();
        setupTimer = setInterval(pollSetup, 3500);
    }
    if (tab === 'behavior') {
        pollActivities();
        activitiesTimer = setInterval(pollActivities, 3500);
    }
}
if (location.pathname !== '/') history.replaceState(null, '', '/' + location.hash);
window.addEventListener('hashchange', selectTab);
selectTab();

const chatInput = document.querySelector('#chat-input');
const chatList = document.querySelector('#chat-history');
const chatForm = document.querySelector('#chat-form');
const chatStatus = document.querySelector('#chat-status');
const turns = [];
let chatBusy = false;
function addTurn(role, text, media = null) {
    const bubble = document.createElement('li');
    bubble.className = 'chat-turn ' + role;
    const label = document.createElement('small');
    label.textContent = role === 'user' ? 'Вы' : document.body.dataset.botName;
    const body = document.createElement('div');
    body.textContent = text;
    bubble.append(label, body);
    if (media && /^[/]meme[/][a-f0-9]{64}$/.test(media.url || '')) {
        const asset = document.createElement(media.kind === 'mp4' ? 'video' : 'img');
        asset.src = media.url;
        if (media.kind === 'mp4') asset.controls = true;
        else asset.alt = 'Мем';
        bubble.append(asset);
    }
    turns.push({role, text, meme: media && media.id});
    chatList.append(bubble);
    chatList.scrollTop = chatList.scrollHeight;
}
chatForm.addEventListener('submit', async event => {
    event.preventDefault();
    if (chatBusy) return;
    const action = (event.submitter && event.submitter.value) || 'reply';
    const text = chatInput.value.trim();
    if ((action === 'reply' || action === 'manual') && !text) {
        chatInput.focus();
        return;
    }
    if (action === 'manual') {
        addTurn('bot', text);
        chatInput.value = '';
        return;
    }
    const data = new URLSearchParams({csrf: form.elements.csrf.value, action,
        message: text, history: JSON.stringify(turns.slice(-14))});
    if (action === 'reply') {
        addTurn('user', text);
        chatInput.value = '';
    }
    chatBusy = true;
    chatStatus.textContent = action === 'reply' ? 'Бот печатает…' : 'Готовим сообщение…';
    try {
        const result = await request('/sandbox', data);
        if (!result.ok) throw new Error(result.message);
        addTurn('bot', result.text, result.media);
        chatStatus.textContent = '';
    } catch (error) {
        chatStatus.textContent = error.message;
    } finally {
        chatBusy = false;
    }
});
document.querySelector('#chat-clear').addEventListener('click', () => {
    if (!chatBusy) {
        turns.length = 0;
        chatList.replaceChildren();
        chatStatus.textContent = '';
    }
});
"""

def render_control(key, label, value, kind):
    label = html.escape(label)
    if kind == "bool":
        return f'<label class="full"><input type="checkbox" name="{key}" {"checked" if value else ""}>{label}</label>'
    if kind == "lines":
        rows = 22 if key == "profile_full" else 6 if key in ("activities", "profile") else 3
        return f'<label class="full">{label}<textarea name="{key}" rows="{rows}">{html.escape(value)}</textarea></label>'
    if kind in ("provider", "schedule"):
        options = ([("none", "Без ИИ"), ("local", "Локальный или совместимый API"), ("openrouter", "OpenRouter")]
                   if kind == "provider" else
                   [("weekly", "По дням недели"), ("cycle", "Сменный цикл"), ("manual", "Только указанные даты")])
        choices = "".join(f'<option value="{name}" {"selected" if name == value else ""}>{title}</option>'
                          for name, title in options)
        return f'<label class="full">{label}<select name="{key}">{choices}</select></label>'
    input_type = {"secret": "password", "int": "number", "float": "number"}.get(
        kind, kind if kind in ("date", "time") else "text")
    attrs = ' autocomplete="new-password"' if kind == "secret" else ""
    if kind == "float":
        attrs = ' step="any" min="0" max="2"'
    if kind == "secret":
        attrs += ' placeholder="' + ("Сохранён · пусто оставит прежний" if value else "Не задан") + '"'
        value = ""
    provider = (' data-provider="local"' if key in ("model_url", "model", "model_key") else
                ' data-provider="openrouter"' if key in ("router_model", "router_key") else "")
    return f'<label{provider}>{label}<input name="{key}" type="{input_type}"{attrs} value="{html.escape(str(value), quote=True)}"></label>'


class Panel(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def send_content(self, data, mime, status=200, csp=None, filename=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if csp:
            self.send_header("Content-Security-Policy", csp)
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(data)

    def json_response(self, data, status=200):
        self.send_content(json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8", status)

    def reserve_list(self, reserve):
        token = self.server.csrf
        sources = self.server.engine.db.meme_sources()
        memes = "".join(
            f'<li><div><a href="/meme/{meme_id}" target="_blank" rel="noopener">{html.escape(title)}</a>'
            f' · {kind.upper()} · {size / 1024:.0f} КБ · '
            + (f'<a href="{html.escape(sources[meme_id], quote=True)}" target="_blank" rel="noopener">Пикабу</a>'
               if meme_id in sources else "Загружен вручную")
            + f'</div><form method="post" action="/meme/remove"><input type="hidden" name="csrf" value="{token}">'
            f'<input type="hidden" name="id" value="{meme_id}">'
            f'<button aria-label="Удалить {html.escape(title, quote=True)}">Удалить</button></form></li>'
            for meme_id, title, kind, size in reserve
        )
        return f'<ul class="meme-list">{memes}</ul>' if memes else "<p>В резерве пока нет файлов.</p>"

    def setup_list(self):
        engine = self.server.engine
        config = engine.config()
        key = setup_storage_key(config["token"])
        rows = engine.db.get(key, []) if key else []
        if not rows:
            return "<p>Полученных ID пока нет.</p>"
        items = []
        for row in rows:
            group = row["kind"] == "group"
            identifier = int(row["id"])
            kind = "group" if group else "user"
            action = "Добавить группу" if group else "Подставить ID человека"
            name, origin = html.escape(row["name"]), html.escape(row["origin"])
            username = row.get("username", "")
            if username:
                name += " · " + html.escape("@" + username)
            if not group and username and username.casefold() == config["person_username"].lstrip("@").casefold():
                origin += " · Совпадает с настроенным аккаунтом"
            items.append(
                f'<li><div><strong>{name}</strong> · <code>{identifier}</code><br><small>{origin}</small></div>'
                f'<button type="button" data-kind="{kind}" data-setup-id="{identifier}">{action}</button></li>'
            )
        return '<ul class="meme-list">' + "".join(items) + "</ul>"

    def screen(self, notice="", status=200, tab="telegram"):
        config = self.server.engine.config()
        engine = self.server.engine
        token = self.server.csrf
        groups = {
            tab_id: "".join(render_control(key, label, config[key], kind) for key, label, _, kind in fields
                            if key not in ("profile", "profile_full", "chats"))
            for tab_id, (_, fields) in zip(("telegram", "schedule", "behavior", "ai"), FIELDS)
        }
        nav = "".join(f'<a href="#{key}">{title}</a>' for key, title in TABS)
        tab = tab if tab in dict(TABS) else "telegram"
        activity_text = html.escape("\n".join(engine.db.get("generated_activities", [])))
        profile_edit = render_control("profile", "Дополнения к полному профилю человека", config["profile"], "lines")
        full_profile_edit = render_control("profile_full", "Полный профиль человека", config["profile_full"], "lines")
        telegram_probe = ('<div class="actions"><button type="button" class="secondary" data-probe="telegram">'
                          'Проверить связь с Telegram</button><output id="result-telegram" role="status"></output></div>')
        bot_link = (f'<a href="https://t.me/{html.escape(engine.me["username"], quote=True)}?start=setup" '
                    'target="_blank" rel="noopener">Открыть диалог с ботом</a>'
                    if config["telegram_setup"] and engine.me
                    and str(engine.me["id"]) == config["token"].partition(":")[0] else "")
        setup_hint = ("Режим включён. Отправьте /start боту в личке и выберите группу и аккаунт человека. "
                      "После настройки выключите режим."
                      if config["telegram_setup"] else
                      "Режим выключен. Для сбора ID отметьте «Разрешить настройку через /start» и сохраните.")
        ai_probe = ('<div class="actions"><button type="button" class="secondary" data-probe="ai">'
                    'Проверить связь с ИИ</button><output id="result-ai" role="status"></output></div>')
        date = local_now(config).date()
        day_labels = {True: " работа", False: " выходной", None: " график не задан"}
        days = " · ".join(
            (day := date + dt.timedelta(days=n)).strftime("%d.%m") + day_labels[working(day, config)]
            for n in range(4)
        )
        state = "На паузе" if config["paused"] else "Включён"
        switch_hint = "Запустить отправку" if config["paused"] else "Приостановить отправку"
        identity = "@" + engine.me["username"] if engine.me else "Telegram ещё не подключён"
        logs = html.escape("\n".join(list(engine.log)) or "Событий пока нет.")
        reserve = engine.db.meme_list()
        result = f"""<!doctype html><html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Telegram Persona</title><style>{CSS}</style><script src="/panel.js" defer></script>
<body data-tab="{tab}" data-bot-name="{html.escape(config['bot_name'], quote=True)}">
<header><div><h1>{html.escape(config['bot_name'])}</h1><p>{html.escape(identity)} · {html.escape(config["timezone"])}</p></div><div class="status-box">
<button type="button" class="status" id="bot-switch" title="{switch_hint}" aria-label="Отправка сообщений Telegram"
aria-pressed="{str(not config['paused']).lower()}">{state}</button><output id="bot-status-message" role="status"></output></div></header>
<nav aria-label="Разделы настроек">{nav}</nav>
{f'<div class="notice" role="status">{html.escape(notice)}</div>' if notice else ''}
<form method="post" action="/save" id="settings"><input type="hidden" name="csrf" value="{token}">
<input type="hidden" name="tab" value="{tab}">
<fieldset data-panel="telegram"><legend>Telegram</legend><div class="grid">{groups['telegram']}
<div class="groups-editor"><h2>Разрешённые группы</h2>
<p>Добавьте бота в нужные чаты Telegram и внесите сюда их ID. Каждая группа обслуживается отдельно.</p>
<input type="hidden" name="chats" value="{html.escape(config['chats'], quote=True)}">
<ul id="groups-list" class="meme-list" aria-label="Разрешённые группы"></ul>
<div class="actions"><label>ID группы<input type="text" id="new-groups" placeholder="-1001234567890"></label>
<button type="button" id="add-groups" class="secondary">Добавить группу</button></div>
<output id="groups-status" role="status"></output></div></div>
<p>Для прокси с авторизацией укажите адрес вида <code>socks5://логин:пароль@хост:порт</code>. Прокси применяется только к Telegram.</p>
<p id="telegram-route" aria-live="polite"></p>
{telegram_probe}<div class="actions"><button>Сохранить настройки</button></div>
<div class="model-picker"><h2>Получить ID через /start</h2>
<p>{html.escape(setup_hint)} Окончательный выбор ID делается только в этой панели.</p>
<div class="actions">{bot_link}<button type="button" class="secondary" id="setup-refresh">Обновить найденные ID</button></div>
<div id="setup-results">{self.setup_list()}</div><output id="setup-feedback" role="status"></output>
</div></fieldset>
<fieldset data-panel="schedule"><legend>График и ответы</legend><p>{html.escape(days)}</p>
<div class="grid">{groups['schedule']}</div><div class="actions"><button>Сохранить настройки</button></div></fieldset>
<fieldset data-panel="behavior"><legend>Поведение</legend>
<p>В активном обсуждении бот может вступить в разговор без тега после четырёх сообщений от двух участников за 90 секунд. Один вход в обсуждение за три минуты на группу. <code>QDDQD</code> включает усиленный тон в этой группе на пять минут.</p>
<div class="grid">{groups['behavior']}
<label class="full">Сгенерированные занятия<textarea id="activity-generated" rows="6" readonly
placeholder="Модель пополнит запас автоматически после подключения.">{activity_text}</textarea></label></div>
<div class="actions"><button>Сохранить настройки</button></div></fieldset>
<fieldset data-panel="ai"><legend>Модель ИИ</legend><div class="grid">{groups['ai']}</div>
<div class="model-picker"><h2>Каталог OpenRouter</h2><div class="grid">
<label>Поиск по названию или ID<input id="model-search" type="search" placeholder="Например, Qwen"></label>
<label>Модель из каталога<select id="model-list"><option value="">Каталог ещё не загружен</option></select></label>
<label class="full"><input type="checkbox" id="model-free-only">Только бесплатные модели</label></div>
<div class="actions"><button type="button" class="secondary" id="load-models">Обновить каталог</button>
<output id="catalog-status" role="status"></output></div>
<p>Выбранный ID подставляется в поле активного провайдера. Для локального API модель должна быть доступна на его сервере.</p>
<p>При выборе OpenRouter профиль и контекст диалога передаются этому сервису.</p></div>
{ai_probe}<div class="actions"><button>Сохранить настройки</button></div></fieldset>
<fieldset data-panel="profile"><legend>Профиль человека</legend>
<p>Этот текст используется для ответов и генерации занятий.</p>
{full_profile_edit}{profile_edit}<div class="actions"><button>Сохранить настройки</button></div></fieldset>
</form>
<section data-panel="memes"><h2>Резервная база мемов · <span id="reserve-count">{len(reserve)}</span></h2>
<p>Приложение старается держать минимум {MEME_MINIMUM} файлов. Для быстрого ответа бот сначала проверяет медиа, скачанные за последние сутки.</p>
<div class="actions"><button type="button" class="secondary" id="collect-reserve">Собрать резерв сейчас</button>
<output id="reserve-status" role="status">{html.escape(engine.reserve_status)}</output></div>
<div id="reserve-list">{self.reserve_list(reserve)}</div>
<form method="post" action="/meme/add" enctype="multipart/form-data">
<input type="hidden" name="csrf" value="{token}">
<label>Файл · JPEG, PNG до 10 МБ или MP4 до 20 МБ
<input type="file" name="media" accept="image/jpeg,image/png,video/mp4" required></label>
<button>Добавить в резерв</button></form></section>
<section data-panel="ai"><h2>Пробный ответ</h2><form method="post" action="/preview">
<input type="hidden" name="csrf" value="{token}">
<label>Сообщение<input name="message" required maxlength="1000" placeholder="человек, завтра работаешь?"></label>
<button>Проверить без отправки</button></form></section>
<section data-panel="sandbox"><h2>Поговорить с двойником</h2>
<p>Отладка с сохранёнными настройками. Отправка в Telegram отключена. При выборе облачной модели ей передаётся контекст отладочного диалога.</p>
<ol id="chat-history" class="chat-history" aria-label="История разговора" aria-live="polite"></ol>
<form id="chat-form"><label>Сообщение<textarea id="chat-input" rows="3" maxlength="1400"></textarea></label>
<div class="actions"><button value="reply">Написать двойнику</button>
<button value="manual" class="secondary">Отправить от бота</button>
<button value="meme" class="secondary">Отправить мем от бота</button>
<button value="initiative" class="secondary">Запустить инициативное сообщение</button>
<button type="button" id="chat-clear" class="secondary">Очистить чат</button></div></form>
<output id="chat-status" role="status"></output></section>
<section data-panel="journal"><h2>Журнал</h2><pre>{logs}</pre></section>
<section data-panel="transfer"><h2>Файл настроек</h2>
<p>Файл содержит сохранённые настройки и полученные через /start ID, включая токен бота, ключи ИИ и пароль прокси, если они заданы. Храните его в закрытом месте.</p>
<form method="post" action="/settings/export"><input type="hidden" name="csrf" value="{token}">
<button>Скачать настройки</button></form>
<div class="model-picker"><h2>Импорт на этом устройстве</h2>
<p>Импорт заменит текущие настройки. Закройте старый экземпляр перед переносом, если в файле включена отправка.</p>
<form method="post" action="/settings/import" enctype="multipart/form-data">
<input type="hidden" name="csrf" value="{token}">
<label>Файл настроек TelegramPersona<input type="file" name="settings" accept=".json,application/json" required></label>
<button>Загрузить и применить</button></form></div></section></body></html>""".encode("utf-8")
        self.send_content(result, "text/html; charset=utf-8", status,
                          "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; connect-src 'self'; img-src 'self'; media-src 'self'; form-action 'self'; frame-ancestors 'none'")

    def valid_host(self):
        local_host = f"127.0.0.1:{self.server.server_port}"
        return self.headers.get("Host") in (local_host, getattr(self.server, "public_host", None) or local_host)

    def panel_access(self):
        if not self.valid_host():
            self.send_error(404)
            return False
        credential = getattr(self.server, "panel_auth", None)
        if credential is None:
            return True
        scheme, _, payload = self.headers.get("Authorization", "").partition(" ")
        if scheme.lower() == "basic" and len(payload) <= 2048:
            try:
                username, password = base64.b64decode(payload, validate=True).split(b":", 1)
                if secrets.compare_digest(username, credential["username"]):
                    candidate = hashlib.scrypt(password, salt=credential["salt"], n=16384, r=8, p=1)
                    if secrets.compare_digest(candidate, credential["password_hash"]):
                        return True
            except ValueError:
                pass
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="TelegramPersona", charset="UTF-8"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()
        return False

    def do_GET(self):
        if not self.panel_access():
            return
        if self.path == "/":
            self.screen()
            return
        if self.path == "/panel.js":
            self.send_content(PANEL_JS.encode(), "text/javascript; charset=utf-8")
            return
        if self.path == "/models":
            try:
                self.json_response({"ok": True, "models": openrouter_models()})
            except (OSError, KeyError, ValueError):
                self.json_response({"ok": False, "message": "Каталог OpenRouter недоступен. Попробуйте обновить."}, 502)
            return
        if self.path == "/reserve/status":
            engine = self.server.engine
            reserve = engine.db.meme_list()
            self.json_response({
                "loading": engine.reserve_loading, "count": len(reserve), "list": self.reserve_list(reserve),
                "status": "Загружаем медиа с Пикабу…" if engine.reserve_loading else engine.reserve_status,
            })
            return
        if self.path == "/activities":
            engine = self.server.engine
            self.json_response({"items": engine.db.get("generated_activities", [])})
            return
        if self.path == "/setup/results":
            self.json_response({"list": self.setup_list()})
            return
        match = re.fullmatch(r"/meme/([0-9a-f]{64})", self.path)
        item = self.server.engine.db.meme_load(match[1]) if match else None
        if not item:
            self.send_error(404)
            return
        kind, data = item
        self.send_response(200)
        self.send_header("Content-Type", {"jpg": "image/jpeg", "png": "image/png", "mp4": "video/mp4"}[kind])
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def multipart_file(self, data, field, missing):
        content_type = self.headers.get("Content-Type", "")
        if not content_type.lower().startswith("multipart/form-data;"):
            raise ValueError(missing)
        message = BytesParser(policy=policy.default).parsebytes(
            ("Content-Type: " + content_type + "\r\n\r\n").encode("ascii") + data
        )
        parts = {part.get_param("name", header="content-disposition"): part for part in message.iter_parts()}
        csrf = (parts["csrf"].get_payload(decode=True) or b"") if "csrf" in parts else b""
        if not secrets.compare_digest(csrf, self.server.csrf.encode("ascii")):
            self.send_error(403)
            return None
        item = parts.get(field)
        if item is None or not item.get_filename():
            raise ValueError(missing)
        return item

    def add_meme(self, data):
        item = self.multipart_file(data, "media", "Выберите медиафайл.")
        if item is None:
            return
        title = item.get_filename().replace("\\", "/").split("/")[-1]
        self.server.engine.db.meme_add(title, item.get_payload(decode=True) or b"")
        self.screen("Файл доступен в резервной базе.", tab="memes")

    def import_settings(self, data):
        try:
            item = self.multipart_file(data, "settings", "Выберите JSON-файл настроек.")
            if item is None:
                return
            config, setup_entries = read_portable_settings(item.get_payload(decode=True) or b"")
        except ValueError as exc:
            self.screen(str(exc), 400, "transfer")
            return
        engine = self.server.engine
        updates = {"config": config}
        key = setup_storage_key(config["token"])
        if key and setup_entries is not None:
            updates[key] = setup_entries
        engine.db.put_many(updates)
        engine.wakeup.set()
        notice = "Настройки из файла применены."
        if setup_entries is None:
            notice += " Этот файл старого формата: список полученных ID в него не записывался."
        else:
            notice += f" Полученных ID импортировано: {len(setup_entries) if key else 0}."
        self.screen(notice, tab="transfer")

    def check_connection(self, form, config):
        keys = ("token", "telegram_proxy") if self.path.endswith("/telegram") else (
            "provider", "model_url", "model", "model_key", "router_model", "router_key")
        for key in keys:
            value = form.get(key, [""])[0].strip()
            if value or key not in ("token", "model_key", "router_key", "telegram_proxy"):
                config[key] = value
        try:
            if self.path.endswith("/telegram"):
                if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", config["token"]):
                    raise ValueError("Введите токен BotFather.")
                if "telegram_proxy_enabled" in form:
                    config["telegram_proxy_enabled"] = form["telegram_proxy_enabled"][0] == "on"
                bot = telegram(config, "getMe")
                privacy = ("видит обычные сообщения группы" if bot.get("can_read_all_group_messages") else
                           "Group Privacy включён")
                route = " через прокси" if config["telegram_proxy_enabled"] else ""
                message = f"Telegram доступен{route}. @{bot['username']} · {privacy}."
            else:
                if "temperature" in form:
                    config["temperature"] = float(form["temperature"][0].strip().replace(",", "."))
                validate_model(config)
                _, model, _ = model_settings(config)
                if config["provider"] == "none" or not model:
                    raise ValueError("Выберите провайдера и укажите модель.")
                answer = complete(config, [{"role": "user", "content": "Ответь одним словом: ОК."}], 96)
                message = f"Модель {model} ответила: {answer[:100]}"
            self.json_response({"ok": True, "message": message})
        except urllib.error.HTTPError as exc:
            hint = {401: "Проверьте ключ.", 402: "Проверьте баланс.", 403: "Доступ запрещён.",
                    404: "Проверьте ID модели и URL.", 429: "Превышен лимит запросов."}.get(exc.code, "")
            self.json_response({"ok": False, "message": f"ИИ вернул HTTP {exc.code}. {hint}".strip()}, 502)
        except RuntimeError as exc:
            self.json_response({"ok": False, "message": str(exc)}, 502)
        except (ValueError, OSError, LookupError, TypeError, AttributeError) as exc:
            detail = str(exc) if isinstance(exc, ValueError) and not isinstance(exc, json.JSONDecodeError) else ""
            self.json_response({"ok": False, "message": detail or
                                "Нет ответа от сервиса. Проверьте сеть и доступность API."}, 502)

    def sandbox_reply(self, form, config):
        action = form.get("action", [""])[0]
        text = form.get("message", [""])[0].strip()[:1400]
        try:
            history = json.loads(form.get("history", ["[]"])[0])
            if not isinstance(history, list):
                raise ValueError("Не удалось прочитать историю.")
            history = [row for row in history[-14:] if isinstance(row, dict)]
            engine = self.server.engine
            media = None
            with_meme = action == "meme" or action == "reply" and meme_request(text)
            if action == "initiative":
                moment = local_now(config)
                prefix = "weekend" if moment.weekday() >= 5 else "weekday"
                on = working(moment.date(), config)
                if on is None:
                    self.json_response({"ok": True, "text": "На сегодня график не задан.", "media": None})
                    return
                with_meme = prefix == "weekday" and on
                template = config[prefix + ("_work" if on else "_off")]
                pool = activities(config) + engine.db.get("generated_activities", [])
                answer = template.replace("{занятие}", random.choice(pool))
            elif with_meme:
                answer = "Держи мемасик)"
            elif action == "reply" and text:
                context = []
                for row in history:
                    label = config["bot_name"] if row.get("role") == "bot" else "Собеседник"
                    context.append(label + ": " + str(row.get("text") or "")[:650])
                answer = generate(text, context, config)
            else:
                raise ValueError("Введите сообщение.")
            if with_meme:
                seen = {row["meme"] for row in history if isinstance(row.get("meme"), str)}
                reserve = engine.db.meme_list()
                fresh = engine.db.meme_sources(fresh_only=True)
                candidates = [row for row in reserve if row[0] not in seen] or reserve
                if candidates:
                    meme_id, _, kind, _ = next((row for row in candidates if row[0] in fresh), candidates[0])
                    media = {"id": meme_id, "url": "/meme/" + meme_id, "kind": kind}
                else:
                    engine.refresh_reserve()
                    answer = "Резерв пока пуст. Запустил загрузку с Пикабу, попробуйте после её окончания."
            self.json_response({"ok": True, "text": answer, "media": media})
        except (OSError, ValueError, LookupError, TypeError):
            self.json_response({"ok": False, "message": "Не удалось получить ответ. Проверьте настройки модели или сообщение."}, 502)

    def set_bot_state(self, form):
        target = form.get("target", [""])[0]
        if target not in ("start", "pause"):
            self.json_response({"ok": False, "message": "Выберите запуск или паузу."}, 400)
            return
        engine = self.server.engine
        paused = target == "pause"
        with engine.db.lock:
            config = engine.config()
            config["paused"] = paused
            if not paused:
                try:
                    if not config["token"]:
                        raise ValueError("Сначала сохраните токен BotFather во вкладке Telegram.")
                    validate(config)
                except ValueError as exc:
                    self.json_response({"ok": False, "message": str(exc)}, 400)
                    return
            engine.db.put("config", config)
        engine.wakeup.set()
        message = "Отправка поставлена на паузу." if paused else "Отправка в Telegram включена."
        self.json_response({"ok": True, "paused": paused, "message": message})

    def do_POST(self):
        if not self.panel_access():
            return
        if self.path not in (
            "/save", "/preview", "/meme/add", "/meme/remove", "/probe/telegram", "/probe/ai", "/reserve/refresh",
            "/sandbox", "/bot/state", "/settings/export", "/settings/import"
        ):
            self.send_error(404)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            limits = {"/meme/add": 21 * 1024 * 1024, "/save": 520_000, "/sandbox": 260_000,
                      "/settings/import": 550_000}
            limit = limits.get(self.path, 50_000)
            if not 0 < size <= limit:
                self.send_error(413)
                return
            body = self.rfile.read(size)
            if self.path == "/meme/add":
                self.add_meme(body)
                return
            if self.path == "/settings/import":
                self.import_settings(body)
                return
            form = urllib.parse.parse_qs(body.decode("utf-8"), keep_blank_values=True)
            if not secrets.compare_digest(form.get("csrf", [""])[0].encode(), self.server.csrf.encode()):
                self.send_error(403)
                return
            if self.path == "/bot/state":
                self.set_bot_state(form)
                return
            config = self.server.engine.config()
            if self.path == "/settings/export":
                key = setup_storage_key(config["token"])
                entries = self.server.engine.db.get(key, []) if key else []
                data = json.dumps(portable_settings(config, entries), ensure_ascii=False, indent=2).encode("utf-8")
                self.send_content(data, "application/json; charset=utf-8", filename="TelegramPersona-settings.json")
                return
            if self.path == "/sandbox":
                self.sandbox_reply(form, config)
                return
            if self.path.startswith("/probe/"):
                self.check_connection(form, config)
                return
            if self.path == "/reserve/refresh":
                self.json_response({"ok": True, "message": self.server.engine.refresh_reserve()})
                return
            if self.path == "/meme/remove":
                self.server.engine.db.meme_remove(form.get("id", [""])[0])
                self.screen("Файл удалён из резерва.", tab="memes")
                return
            if self.path == "/preview":
                try:
                    answer = generate(form.get("message", [""])[0], [], config)
                except Exception:
                    self.screen("Не удалось получить ответ. Проверьте адрес, имя модели и ключ.", 502, "ai")
                    return
                self.screen("Пробный ответ — " + answer, tab="ai")
                return
            for _, fields in FIELDS:
                for key, _, default, kind in fields:
                    value = form.get(key, [""])[0].strip()
                    if kind == "bool":
                        value = key in form
                    elif kind == "int":
                        value = int(value or 0)
                    elif kind == "float":
                        value = float(value.replace(",", ".")) if value else default
                    elif kind == "date":
                        value = dt.date.fromisoformat(value).isoformat() if value else ""
                    elif kind == "time":
                        value = dt.time.fromisoformat(value).isoformat(timespec="minutes")
                    elif kind == "secret" and not value:
                        value = config[key]
                    config[key] = value
            validate(config)
            self.server.engine.db.put("config", config)
            self.server.engine.wakeup.set()
            self.screen("Настройки сохранены.", tab=form.get("tab", ["telegram"])[0])
        except (ValueError, OverflowError) as exc:
            detail = str(exc)
            self.screen(detail if re.search(r"[А-Яа-я]", detail) else
                        "Не удалось сохранить. Проверьте даты, ID, часы и диапазоны.", 400)


def load_panel_auth(path):
    with path.open(encoding="utf-8") as source:
        config = json.load(source)
    if not isinstance(config, dict):
        raise ValueError("Invalid authentication file")
    username = config["username"].encode("utf-8")
    salt = bytes.fromhex(config["salt"])
    password_hash = bytes.fromhex(config["password_hash"])
    if not username or b":" in username or len(salt) != 16 or len(password_hash) != 64:
        raise ValueError("Invalid authentication file")
    return {"username": username, "salt": salt, "password_hash": password_hash}


def main():
    parser = argparse.ArgumentParser(description="Telegram Persona — Telegram-бот с локальной веб-панелью")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--bind", default="127.0.0.1", help="IPv4-адрес для веб-панели")
    parser.add_argument("--public-host", help="IPv4-адрес панели в браузере при внешнем доступе")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--panel-auth-file", type=Path, help="Файл с логином, солью и хешем пароля веб-панели")
    parser.add_argument("--data-dir", type=Path, default=Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "TelegramPersona")
    args = parser.parse_args()
    try:
        panel_auth = load_panel_auth(args.panel_auth_file) if args.panel_auth_file else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        parser.error("Не удалось загрузить файл входа в веб-панель.")
    try:
        bind = ipaddress.IPv4Address(args.bind)
        public_host = ipaddress.IPv4Address(args.public_host) if args.public_host else None
    except ValueError:
        parser.error("Адрес панели должен быть корректным IPv4-адресом.")
    if not bind.is_loopback and (panel_auth is None or public_host is None):
        parser.error("Для внешнего доступа укажите файл входа и публичный адрес панели.")
    args.data_dir.mkdir(parents=True, exist_ok=True)
    with ThreadingHTTPServer((str(bind), args.port), Panel) as server:
        server.panel_auth = panel_auth
        server.public_host = f"{public_host}:{server.server_port}" if public_host else None
        server.engine = Engine(Database(args.data_dir / "persona.sqlite3"))
        server.csrf = secrets.token_urlsafe(32)
        server.engine.refresh_reserve()
        threading.Thread(target=server.engine.run, daemon=True).start()
        url = f"http://{public_host or bind}:{server.server_port}/"
        print(f"Telegram Persona · {url}\nCtrl+C — остановить.", flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
