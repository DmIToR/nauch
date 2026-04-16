#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Парсер данных с statbase.ru для категорий:
- Интернет и технологии (/datasets/internet-and-technology/)
- Социальные сети и медиа (/datasets/social-media/)

Исключаются показатели, связанные с рекламой, кино, музыкой и книжным рынком.
Результат сохраняется в CSV-файл(ы).
"""

import csv
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urljoin

import requests

# ---------------------------------------------------------------------------
# Настройки
# ---------------------------------------------------------------------------
BASE_URL = "https://statbase.ru"
API_BASE = "https://topic.ws/include/confcountrynew"
CATEGORIES = [
    "internet-and-technology",
    "social-media",
]

# Слуги (english slugs или фрагменты), которые нужно пропустить
EXCLUDED_SLUG_FRAGMENTS = {
    "advertising",
    "advrertising",  # опечатка в slug на сайте (instagram-advrertising-audience и др.)
    "creativity",
    "cinema",
    "film",
    "movie",
    "music",
    "book",
    "box-office",
    "tv-advertising",
    "mobile-advertising",
    "social-media-advertising",
    "digital-advertising",
    "digital-music",
    "digital-book",
}

REQUEST_TIMEOUT = 30
POLITE_DELAY = 0.25  # секунд между запросами к API

SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
})


def should_exclude(slug: str) -> bool:
    """Проверяем, не входит ли slug в запрещённые тематики."""
    slug_lower = slug.lower()
    for fragment in EXCLUDED_SLUG_FRAGMENTS:
        if fragment in slug_lower:
            return True
    return False


def fetch_text(url: str, method: str = "GET", data=None) -> str:
    """Получаем текстовое содержимое страницы/API с повторными попытками."""
    for attempt in range(1, 4):
        try:
            if method.upper() == "POST":
                resp = SESSION.post(url, data=data, timeout=REQUEST_TIMEOUT)
            else:
                resp = SESSION.get(url, timeout=REQUEST_TIMEOUT)
            resp.raise_for_status()
            return resp.text
        except requests.RequestException as exc:
            print(f"  [!] Ошибка запроса {url} (попытка {attempt}/3): {exc}")
            time.sleep(1.5 * attempt)
    raise RuntimeError(f"Не удалось получить данные: {url}")


def fetch_json(url: str, method: str = "GET", data=None):
    """Получаем и парсим JSON."""
    text = fetch_text(url, method, data)
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Невалидный JSON от {url}: {exc}")


def get_indicators_for_category(category_slug: str):
    """
    Собираем список показателей из категории.
    Возвращает список словарей: [{"slug": ..., "name": ..., "url": ...}, ...]
    """
    url = f"{BASE_URL}/datasets/{category_slug}/"
    html = fetch_text(url)

    # Ссылки вида /datasets/<category>/<slug>/
    pattern = re.compile(
        rf'href="/datasets/{re.escape(category_slug)}/([^/]+)/"'
    )
    slugs = []
    for m in pattern.finditer(html):
        slug = m.group(1)
        if slug in (category_slug, ""):
            continue
        if slug not in slugs:
            slugs.append(slug)

    # Попробуем вытащить человекочитаемые названия из title ссылок
    indicators = []
    for slug in slugs:
        if should_exclude(slug):
            continue
        # Ищем ближайший <a> со ссылкой на этот slug
        link_pattern = re.compile(
            rf'<a[^>]*href="/datasets/{re.escape(category_slug)}/{re.escape(slug)}/"[^>]*'
            r'(?:title="([^"]*)")?[^>]*>(.*?)</a>',
            re.IGNORECASE | re.DOTALL,
        )
        name = slug.replace("-", " ").title()
        m = link_pattern.search(html)
        if m:
            title_attr = (m.group(1) or "").strip()
            inner = re.sub(r"<[^>]+>", "", m.group(2)).strip()
            name = title_attr or inner or name
        indicators.append({
            "slug": slug,
            "name": name,
            "url": f"{BASE_URL}/datasets/{category_slug}/{slug}/",
        })

    return indicators


def get_indicator_meta(indicator_slug: str, category_slug: str):
    """
    Заходим на страницу показателя и достаём:
    - bitrix ID (data-item или AI_PAGE.elementId)
    - единицы измерения (из exportData или заголовка таблицы)
    - русское название (из <title> или <h1>)
    """
    url = f"{BASE_URL}/datasets/{category_slug}/{indicator_slug}/"
    html = fetch_text(url)

    # 1. ID показателя
    indicator_id = None
    m = re.search(r'data-item="(\d+)"', html)
    if m:
        indicator_id = m.group(1)
    if not indicator_id:
        m = re.search(r'window\.AI_PAGE\s*=\s*\{[^}]*elementId\s*:\s*(\d+)', html)
        if m:
            indicator_id = m.group(1)
    if not indicator_id:
        m = re.search(r'data-selind="(\d+)"', html)
        if m:
            indicator_id = m.group(1)

    # 2. Название показателя
    name = indicator_slug.replace("-", " ").title()
    m = re.search(r'<title>([^<|]+)', html)
    if m:
        raw_title = m.group(1).strip()
        # title выглядит как: "Количество интернет-пользователей. Страны - статистика ..."
        name = raw_title.split(".")[0].strip()

    # 3. Единица измерения
    unit = ""
    # Пробуем достать из exportData
    m = re.search(r'var\s+exportData\s*=\s*(\[.*?\]);', html, re.DOTALL)
    if m:
        raw = m.group(1)
        raw = re.sub(r',(\s*[}\]])', r'\1', raw)
        # Ключи без кавычек — быстро заменим через регулярку
        raw = re.sub(r'([{,])\s*([a-zA-Z_]+)\s*:', r'\1"\2":', raw)
        try:
            export_data = json.loads(raw)
            if export_data and isinstance(export_data, list):
                unit = export_data[0].get("unit", "")
        except Exception:
            pass

    # Если не получилось — пробуем заголовок колонки таблицы
    if not unit:
        m = re.search(r'<div[^>]*class="[^"]*col_cell_c[^"]*"[^>]*>(.*?)</div>', html)
        if m:
            unit = re.sub(r"<[^>]+>", "", m.group(1)).strip()

    return {
        "id": indicator_id,
        "name": name,
        "unit": unit,
        "url": url,
    }


def get_countries_for_indicator(indicator_id: str):
    """
    Получаем список стран, для которых есть данные по показателю.
    Возвращает список словарей с ключами bitrixID, code, name.
    """
    url = f"{API_BASE}/get_countries_by_indicator.php?indicator={indicator_id}&lang=ru"
    data = fetch_json(url)
    return [
        {
            "bitrix_id": str(item["bitrixID"]),
            "code": item.get("code", ""),
            "name": item.get("name", ""),
        }
        for item in data
        if item.get("bitrixID")
    ]


def get_historical_data(indicator_id: str, country_id: str):
    """
    Получаем временной ряд для конкретной страны и показателя.
    Возвращает список словарей [{"year": ..., "value": ...}, ...].
    """
    url = (
        f"{API_BASE}/get_ax_graph_country.php"
        f"?indicator={indicator_id}&country={country_id}"
    )
    data = fetch_json(url)
    return [
        {"year": str(item.get("year", "")), "value": item.get("value")}
        for item in data
        if item.get("year") is not None
    ]


def run(test_mode: bool = False, max_indicators: int = None):
    """Основной конвейер сбора данных."""
    all_rows = []
    output_dir = Path("output")
    output_dir.mkdir(exist_ok=True)

    for category in CATEGORIES:
        print(f"\n=== Категория: {category} ===")
        indicators = get_indicators_for_category(category)
        print(f"Найдено показателей (после фильтра): {len(indicators)}")

        if max_indicators:
            indicators = indicators[:max_indicators]

        for idx, ind in enumerate(indicators, 1):
            slug = ind["slug"]
            print(f"\n[{idx}/{len(indicators)}] Обработка: {slug}")

            try:
                meta = get_indicator_meta(slug, category)
            except Exception as exc:
                print(f"  [!] Не удалось получить мета-данные: {exc}")
                continue

            indicator_id = meta.get("id")
            if not indicator_id:
                print("  [!] Не найден ID показателя, пропускаем")
                continue

            print(f"  ID={indicator_id}, Название={meta['name']}, Ед.изм.={meta['unit']}")

            try:
                countries = get_countries_for_indicator(indicator_id)
            except Exception as exc:
                print(f"  [!] Не удалось получить список стран: {exc}")
                continue

            print(f"  Стран с данными: {len(countries)}")

            if test_mode:
                countries = countries[:3]
                print(f"  [ТЕСТ] Ограничено до {len(countries)} стран")

            for c_idx, country in enumerate(countries, 1):
                cid = country["bitrix_id"]
                cname = country["name"]
                ccode = country["code"]
                try:
                    series = get_historical_data(indicator_id, cid)
                except Exception as exc:
                    print(f"    [!] Ошибка для {cname} ({cid}): {exc}")
                    continue

                for point in series:
                    all_rows.append({
                        "category": category,
                        "indicator_slug": slug,
                        "indicator_name": meta["name"],
                        "indicator_id": indicator_id,
                        "unit": meta["unit"],
                        "country_code": ccode,
                        "country_name": cname,
                        "year": point["year"],
                        "value": point["value"],
                    })

                time.sleep(POLITE_DELAY)

                if c_idx % 50 == 0:
                    print(f"    ...обработано {c_idx}/{len(countries)} стран")

            # Периодически сохраняем прогресс, чтобы не потерять данные
            if idx % 5 == 0 and all_rows:
                _write_csv(output_dir / f"statbase_partial_{category}.csv", all_rows)
                print(f"  [~] Промежуточное сохранение: {len(all_rows)} строк")

    if not all_rows:
        print("\nНет данных для сохранения.")
        return

    final_path = output_dir / "statbase_data.csv"
    _write_csv(final_path, all_rows)
    print(f"\n✅ Готово! Сохранено {len(all_rows)} строк в {final_path}")


def _write_csv(path: Path, rows: list):
    """Записываем список словарей в CSV."""
    if not rows:
        return
    fieldnames = [
        "category",
        "indicator_slug",
        "indicator_name",
        "indicator_id",
        "unit",
        "country_code",
        "country_name",
        "year",
        "value",
    ]
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Парсер statbase.ru")
    parser.add_argument(
        "--test",
        action="store_true",
        help="Тестовый режим: только 3 страны на показатель",
    )
    parser.add_argument(
        "--max-indicators",
        type=int,
        default=None,
        help="Ограничить количество обрабатываемых показателей",
    )
    args = parser.parse_args()
    run(test_mode=args.test, max_indicators=args.max_indicators)


if __name__ == "__main__":
    main()
