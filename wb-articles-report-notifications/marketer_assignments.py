"""Resolve marketer assignments for the separate WB Articles report."""

import csv
import io
import os
from urllib.request import Request, urlopen


STRICT_SOURCE_LOADING = os.getenv("STRICT_SOURCE_LOADING", "1") != "0"

MARKETER_CSV_URL = (
    "https://docs.google.com/spreadsheets/d/"
    "1STPnPgj8xSrvN-F3K96bDj_pmunCICHTjaj358pRaB4"
    "/gviz/tq?tqx=out:csv&gid=1574673852&range=D1:H430"
)

MARKETER_BY_ARTICLE = {
    # Source: Google Sheets "ОП > ОВР переводчик", tab "ОВР (настройка)", D:H.
    "139710220": "@a.beaver",
    "160798202": "@a.manokhin",
    "224652683": "@a.beaver",
    "228705953": "@a.manokhin",
    "240176958": "@a.manokhin",
    "240176959": "@a.manokhin",
    "240176960": "@a.manokhin",
    "253488182": "@a.nekrasov",
    "261023141": "@a.nekrasov",
    "262513832": "@a.manokhin",
    "262513833": "@a.manokhin",
    "263077943": "@a.manokhin",
    "263077944": "@a.manokhin",
    "263077945": "@a.manokhin",
    "263077946": "@a.manokhin",
    "263077947": "@a.manokhin",
    "263077948": "@a.manokhin",
    "263077949": "@a.manokhin",
    "365479721": "@a.beaver",
    "366314867": "@a.manokhin",
    "390628787": "@a.nekrasov",
    "697925600": "@a.beaver",
    "699854628": "@a.manokhin",
    "699854629": "@a.manokhin",
    "837402498": "@a.nekrasov",
    "837573827": "@a.beaver",
    "837579658": "@a.beaver",
}

def load_marketer_by_article():
    marketers = dict(MARKETER_BY_ARTICLE)
    request = Request(MARKETER_CSV_URL, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urlopen(request, timeout=30) as response:
            raw = response.read().decode("utf-8-sig")
    except Exception as exc:
        if STRICT_SOURCE_LOADING:
            raise RuntimeError("Не удалось загрузить таблицу маркетологов") from exc
        return marketers
    for row in csv.reader(io.StringIO(raw)):
        if len(row) < 5:
            continue
        article = str(row[0]).strip()
        tag = str(row[4]).strip()
        if article.isdigit() and tag.startswith("@"):
            marketers[article] = tag
    return marketers
