#!/usr/bin/env python3
"""Collect "Equivalent with" notes from the Mines catalog course pages.

Reads every department page linked from https://catalog.mines.edu/coursesaz/ and writes
catalog_equivalences.json.

Usage: python3 export_equivalences.py
Standard library only.
"""
import html
import json
import re
import time
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "catalog_equivalences.json"
BASE = "https://catalog.mines.edu/coursesaz/"
DELAY = 0.5  # seconds between requests, to be polite

CODE = r"[A-Z]{3,4}\d{3}[A-Z]?"
TITLE_RE = re.compile(rf"^\s*({CODE})\.\s+(.*?)\.\s+[\d.\- ]+Semester Hrs?", re.I)
EQUIVALENT_RE = re.compile(rf"Equivalent with\s+((?:{CODE}\s*,\s*)*{CODE})")


def text_of(fragment: str) -> str:
    plain = html.unescape(re.sub(r"<[^>]+>", " ", fragment))
    return re.sub(r"\s+", " ", plain.replace("\xa0", " ")).strip()


def parse(page: str) -> dict:
    """code -> {"title", "equivalent": [...]} for every course block on a page."""
    out = {}
    for block in page.split('<div class="courseblock">')[1:]:
        title = re.search(r'<p class="courseblocktitle">(.*?)</p>', block, re.S)
        found = TITLE_RE.match(text_of(title[1])) if title else None
        if not found:
            continue
        # only the description: stop before the learning outcomes
        body = text_of(block[title.end():].split('class="notinpdf')[0])
        note = EQUIVALENT_RE.search(body)
        out[found[1]] = {"title": found[2],
                         "equivalent": re.findall(CODE, note[1]) if note else []}
    return out


def fetch(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "course-catalog-reader"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8", "replace")


def main():
    pages = sorted(set(re.findall(r'href="/coursesaz/([a-z0-9_-]+)/"', fetch(BASE))))
    sources, courses = {}, {}
    for page in pages:
        url = f"{BASE}{page}/"
        try:
            found = parse(fetch(url))
        except urllib.error.URLError as error:
            found = {}
            print(f"{page}: failed ({error})")
        for code in found:
            sources.setdefault(re.match(r"[A-Z]+", code)[0], url)
        courses.update(found)
        print(f"{page}: {len(found)} courses, "
              f"{sum(bool(c['equivalent']) for c in found.values())} with equivalents")
        time.sleep(DELAY)
    OUT.write_text(json.dumps({"accessed": date.today().isoformat(), "sources": sources,
                               "courses": dict(sorted(courses.items()))}, indent=1),
                   encoding="utf-8")
    print(f"Wrote {len(courses)} courses to {OUT.name}")


if __name__ == "__main__":
    main()
