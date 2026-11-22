#!/usr/bin/env python3
"""Find new PhD vacancies relevant to theatre, performance, media, and sociology.

The monitor deliberately combines stable feeds/APIs with small, source-specific
HTML adapters.  A failure in one source is reported but does not suppress the
remaining daily Slack report.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable, Iterable


LOG = logging.getLogger("phd-monitor")
USER_AGENT = "phd-luca-monitor/1.0 (+private vacancy notification service)"


@dataclass
class Job:
    source: str
    source_id: str
    title: str
    url: str
    organisation: str = ""
    location: str = ""
    country: str = ""
    description: str = ""
    published: date | None = None
    deadline: date | None = None
    start_date: date | None = None
    doctoral: bool = False

    @property
    def key(self) -> str:
        return f"{self.source}:{self.source_id or self.url}"


@dataclass
class Match:
    job: Job
    score: int
    reasons: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Config:
    webhook: str
    state_file: Path
    earliest_start: date
    minimum_score: int
    maximum_results: int
    initial_lookback_days: int
    countries: tuple[str, ...]
    preferred_locations: dict[str, int]
    topic_groups: dict[str, tuple[str, ...]]
    doctoral_terms: tuple[str, ...]
    excluded_title_terms: tuple[str, ...]

    @classmethod
    def load(cls, *, require_slack: bool) -> "Config":
        config_path = Path(
            os.getenv("PHD_MONITOR_CONFIG_FILE", "/etc/phd-monitor.json")
        )
        try:
            raw = json.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"cannot read {config_path}: {exc}") from exc
        if not isinstance(raw, dict):
            raise ValueError(f"{config_path} must contain a JSON object")

        webhook = os.getenv("PHD_LUCA_SLACK_WEBHOOK_URL", "").strip()
        if require_slack and not webhook:
            raise ValueError("PHD_LUCA_SLACK_WEBHOOK_URL is not configured")

        try:
            topics = {
                str(group): tuple(str(term) for term in terms)
                for group, terms in raw["topic_groups"].items()
            }
            locations = {
                str(place): int(weight)
                for place, weight in raw["preferred_locations"].items()
            }
            return cls(
                webhook=webhook,
                state_file=Path(
                    os.getenv(
                        "PHD_MONITOR_STATE_FILE", "/var/lib/phd-monitor/state.json"
                    )
                ),
                earliest_start=date.fromisoformat(raw["earliest_start_date"]),
                minimum_score=int(raw.get("minimum_score", 7)),
                maximum_results=max(1, min(int(raw.get("maximum_results", 12)), 20)),
                initial_lookback_days=max(
                    1, min(int(raw.get("initial_lookback_days", 45)), 180)
                ),
                countries=tuple(str(item) for item in raw["countries"]),
                preferred_locations=locations,
                topic_groups=topics,
                doctoral_terms=tuple(str(item) for item in raw["doctoral_terms"]),
                excluded_title_terms=tuple(
                    str(item) for item in raw["excluded_title_terms"]
                ),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"invalid matching configuration in {config_path}: {exc}") from exc


def normalized(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or "")).casefold()
    return "".join(char for char in text if not unicodedata.combining(char))


class TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        value = data.strip()
        if value:
            self.parts.append(value)


def strip_html(value: Any) -> str:
    parser = TextExtractor()
    parser.feed(str(value or ""))
    return re.sub(r"\s+", " ", " ".join(parser.parts)).strip()


def main_text(page: str) -> str:
    """Prefer the vacancy's main content over menus, sharing links and footers."""
    for pattern in (
        r"<main\b[^>]*>(.*?)</main>",
        r"<div\b[^>]*id=[\"']content-core[\"'][^>]*>(.*?)(?:<footer\b|</main>)",
    ):
        match = re.search(pattern, page, re.IGNORECASE | re.DOTALL)
        if match:
            return strip_html(match.group(1))
    return strip_html(page)


class LinkExtractor(HTMLParser):
    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.links: list[tuple[str, str]] = []
        self._href = ""
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self._href = dict(attrs).get("href") or ""
            self._text = []

    def handle_data(self, data: str) -> None:
        if self._href:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._href:
            text = re.sub(r"\s+", " ", " ".join(self._text)).strip()
            self.links.append((urllib.parse.urljoin(self.base_url, self._href), text))
            self._href = ""
            self._text = []


class HeadingSections(HTMLParser):
    """Collect each h2/h3 and the text/first link until the next heading."""

    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.sections: list[dict[str, str]] = []
        self._in_heading = False
        self._heading_parts: list[str] = []
        self._section: dict[str, str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"h2", "h3"}:
            self._in_heading = True
            self._heading_parts = []
        elif tag == "a" and self._section is not None and not self._section.get("url"):
            href = dict(attrs).get("href") or ""
            if href:
                self._section["url"] = urllib.parse.urljoin(self.base_url, href)

    def handle_data(self, data: str) -> None:
        value = data.strip()
        if not value:
            return
        if self._in_heading:
            self._heading_parts.append(value)
        elif self._section is not None:
            self._section["body"] += " " + value

    def handle_endtag(self, tag: str) -> None:
        if tag in {"h2", "h3"} and self._in_heading:
            title = re.sub(r"\s+", " ", " ".join(self._heading_parts)).strip()
            self._section = {"title": title, "body": "", "url": ""}
            self.sections.append(self._section)
            self._in_heading = False


def fetch_bytes(
    url: str,
    *,
    json_body: dict[str, Any] | None = None,
    timeout: int = 60,
) -> bytes:
    # urllib requires an ASCII request target; some university pages put curly
    # quotes or accented vacancy titles directly into query strings.
    url = urllib.parse.quote(url, safe=":/?&=%#@+,$;[]!()*'")
    data = None if json_body is None else json.dumps(json_body).encode("utf-8")
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json, application/xml, text/xml, text/html;q=0.9, */*;q=0.5",
    }
    if data is not None:
        headers.update(
            {"Content-Type": "application/json", "X-Requested-With": "XMLHttpRequest"}
        )
    request = urllib.request.Request(
        url, data=data, headers=headers, method="POST" if data is not None else "GET"
    )
    last_error: Exception | None = None
    for delay in (0, 2, 6):
        if delay:
            time.sleep(delay)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = exc
            LOG.warning("request failed (%s): %s", url, exc)
    assert last_error is not None
    raise last_error


def fetch_text(url: str) -> str:
    return fetch_bytes(url).decode("utf-8", errors="replace")


def fetch_json(url: str, body: dict[str, Any] | None = None) -> Any:
    return json.loads(fetch_bytes(url, json_body=body))


def parse_date(value: Any) -> date | None:
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in (
        "%Y-%m-%d",
        "%Y%m%d",
        "%d.%m.%Y",
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S",
    ):
        try:
            return datetime.strptime(text[:25], fmt).date()
        except ValueError:
            pass
    month_names = {
        1: ("january", "jan", "januar", "janvier", "januari"),
        2: ("february", "feb", "februar", "fevrier", "februari"),
        3: ("march", "mar", "marz", "mars", "maart"),
        4: ("april", "apr", "avril"),
        5: ("may", "mai", "mei"),
        6: ("june", "jun", "juni", "juin"),
        7: ("july", "jul", "juli", "juillet"),
        8: ("august", "aug", "aout", "augustus"),
        9: ("september", "sep", "sept", "septembre"),
        10: ("october", "oct", "oktober", "octobre"),
        11: ("november", "nov", "novembre"),
        12: ("december", "dec", "dezember", "decembre"),
    }
    plain = normalized(text)
    year_match = re.search(r"\b(20\d{2})\b", plain)
    if year_match:
        for month, names in month_names.items():
            if any(re.search(rf"(?<!\w){re.escape(name)}(?!\w)", plain) for name in names):
                prefix = plain[: year_match.start()]
                day_match = re.search(r"\b([0-3]?\d)\s*$", prefix)
                day = int(day_match.group(1)) if day_match else 1
                try:
                    return date(int(year_match.group(1)), month, day)
                except ValueError:
                    return None
    try:
        return parsedate_to_datetime(text).date()
    except (TypeError, ValueError, OverflowError):
        return None


MONTH_WORDS = (
    "january|jan|januar|janvier|januari|february|feb|februar|fevrier|februari|"
    "march|mar|marz|mars|maart|april|apr|avril|may|mai|mei|june|jun|juni|juin|"
    "july|jul|juli|juillet|august|aug|aout|augustus|september|sep|sept|septembre|"
    "october|oct|oktober|octobre|november|nov|novembre|december|dec|dezember|decembre"
)
DATE_PATTERN = re.compile(
    rf"(?<!\w)(20\d{{2}}-\d{{1,2}}-\d{{1,2}}|\d{{1,2}}[./-]\d{{1,2}}[./-]20\d{{2}}|(?:\d{{1,2}}\s+)?(?:{MONTH_WORDS})\s+20\d{{2}})(?!\w)"
)


def date_near_labels(text: str, labels: Iterable[str]) -> date | None:
    plain = normalized(text)
    for label in labels:
        position = plain.find(normalized(label))
        if position < 0:
            continue
        window = plain[position : position + 180]
        match = DATE_PATTERN.search(window)
        if match:
            parsed = parse_date(match.group(1))
            if parsed:
                return parsed
    return None


def extract_start_date(text: str) -> date | None:
    return date_near_labels(
        text,
        (
            "start date",
            "starting date",
            "expected start",
            "commencement",
            "position starts",
            "planned start",
            "beginn",
            "eintritt",
            "ab dem",
            "startdatum",
            "aanvang",
            "date de debut",
            "prise de fonction",
            "tiltredelse",
        ),
    )


def extract_deadline(text: str) -> date | None:
    return date_near_labels(
        text,
        (
            "application deadline",
            "apply before",
            "apply up to",
            "closing date",
            "deadline",
            "bewerbungsfrist",
            "date limite",
            "last application date",
            "sollicitatie",
        ),
    )


def xml_value(element: ET.Element, names: Iterable[str]) -> str:
    wanted = set(names)
    for child in element.iter():
        local = child.tag.rsplit("}", 1)[-1]
        if local in wanted and child.text:
            return child.text.strip()
    return ""


def rss_items(url: str) -> list[dict[str, str]]:
    root = ET.fromstring(fetch_bytes(url))
    items: list[dict[str, str]] = []
    for element in root.iter():
        if element.tag.rsplit("}", 1)[-1] != "item":
            continue
        values: dict[str, str] = {}
        categories: list[str] = []
        for child in element:
            local = child.tag.rsplit("}", 1)[-1]
            value = "".join(child.itertext()).strip()
            if local == "category":
                categories.append(value)
            elif value and local not in values:
                values[local] = value
        values["categories"] = " ".join(categories)
        items.append(values)
    return items


def stable_id(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:20]


def fetch_jobbnorge() -> list[Job]:
    jobs: dict[int, dict[str, Any]] = {}
    for term in ("phd", "stipendiat"):
        query = urllib.parse.urlencode(
            {"OrderBy": "Published", "Period": "All", "term": term, "language": 1}
        )
        for item in fetch_json(f"https://publicapi.jobbnorge.no/v3/jobs?{query}")["jobs"]:
            jobs[int(item["id"])] = item
    result: list[Job] = []
    for item in jobs.values():
        locations = item.get("locations") or []
        location = ", ".join(
            dict.fromkeys(
                part
                for place in locations
                for part in (place.get("area"), place.get("municipality"))
                if part
            )
        )
        result.append(
            Job(
                source="Jobbnorge",
                source_id=str(item["id"]),
                title=item.get("title", ""),
                url=item.get("link", ""),
                organisation=item.get("employer", ""),
                location=location,
                country="Norway",
                description=" ".join(
                    filter(None, (item.get("summary"), item.get("department")))
                ),
                published=parse_date(item.get("publicationDate")),
                deadline=parse_date(item.get("deadline")),
                doctoral=True,
            )
        )
    return result


def fetch_jobbnorge_detail(job_id: str) -> str:
    base = "https://id.jobbnorge.no/api/joblisting"
    languages = fetch_json(
        f"{base}/languages?{urllib.parse.urlencode({'jobId': job_id, 'templateId': 0})}"
    ).get("activeLanguages", [])
    if not languages:
        return ""
    language = 2 if 2 in languages else languages[0]
    query = urllib.parse.urlencode({"jobId": job_id, "languageId": language})
    data = fetch_json(f"{base}?{query}")
    parts: list[str] = []
    for component in data.get("components", []):
        parts.extend((component.get("heading", ""), component.get("text", "")))
    return strip_html(" ".join(parts))


def infer_country(text: str) -> str:
    aliases = {
        "norway": ("norway", "norge", "trondheim", "bergen", "oslo"),
        "sweden": ("sweden", "sverige", "stockholm", "lund", "uppsala", "gothenburg"),
        "denmark": ("denmark", "danmark", "copenhagen", "aarhus", "aalborg"),
        "finland": ("finland", "helsinki", "turku", "tampere"),
        "iceland": ("iceland", "reykjavik"),
        "germany": ("germany", "deutschland"),
        "belgium": ("belgium", "belgie", "belgique", "brussels", "leuven", "ghent"),
        "luxembourg": ("luxembourg",),
    }
    haystack = normalized(text)
    for country, names in aliases.items():
        if any(normalized(name) in haystack for name in names):
            return country.title()
    return ""


def fetch_university_positions() -> list[Job]:
    result: list[Job] = []
    for item in rss_items("https://universitypositions.eu/rss/jobs?order=published_at"):
        title = strip_html(item.get("title"))
        description = strip_html(item.get("description") or item.get("content"))
        location = strip_html(item.get("location"))
        company = strip_html(item.get("company") or item.get("author"))
        context = " ".join((title, description, location, item.get("categories", "")))
        result.append(
            Job(
                source="University Positions",
                source_id=item.get("guid") or stable_id(item.get("link", title)),
                title=title,
                url=item.get("link", ""),
                organisation=company,
                location=location,
                country=infer_country(context),
                description=description,
                published=parse_date(item.get("pubDate")),
                deadline=extract_deadline(description),
                start_date=extract_start_date(description),
            )
        )
    return result


def fetch_hsozkult() -> list[Job]:
    root = ET.fromstring(fetch_bytes("https://www.hsozkult.de/job/rss"))
    result: list[Job] = []
    for entry in root.iter():
        if entry.tag.rsplit("}", 1)[-1] != "entry":
            continue
        url = ""
        for child in entry:
            if child.tag.rsplit("}", 1)[-1] == "link":
                url = child.attrib.get("href", "")
                if url:
                    break
        title = xml_value(entry, ("title",))
        description = strip_html(xml_value(entry, ("summary", "content")))
        result.append(
            Job(
                source="H-Soz-Kult",
                source_id=xml_value(entry, ("id",)) or stable_id(url or title),
                title=title,
                url=url,
                location="Germany",
                country="Germany",
                description=description,
                published=parse_date(xml_value(entry, ("updated", "published"))),
                deadline=extract_deadline(description),
                start_date=extract_start_date(description),
            )
        )
    return result


def fetch_luxembourg() -> list[Job]:
    endpoint = "https://www.uni.lu/en/wp-json/ulux-elastic-customizations/v1/filter-aggregations"
    payload = {
        "siteId": 9,
        "post_type": "jobs",
        "field_value": {},
        "tax": {"jobs-profile": ["doctoral-candidate"]},
        "must_not": {},
        "tax_enforced": {},
        "from": 0,
        "size": 100,
    }
    data = fetch_json(endpoint, payload)
    result: list[Job] = []
    for item in data.get("items", []):
        source = item.get("_source", {})
        title = source.get("title", {}).get("filtered", "")
        description = strip_html(source.get("content", {}).get("filtered", ""))
        result.append(
            Job(
                source="University of Luxembourg",
                source_id=str(source.get("objectId") or item.get("_id")),
                title=title,
                url=source.get("permalink", ""),
                organisation="University of Luxembourg",
                location="Luxembourg",
                country="Luxembourg",
                description=description,
                deadline=extract_deadline(description),
                start_date=extract_start_date(description),
                doctoral=True,
            )
        )
    return result


def fetch_vub() -> list[Job]:
    result: list[Job] = []
    for item in rss_items("https://jobs.vub.be/services/rss/category/?catid=3776201"):
        description = strip_html(item.get("description"))
        url = item.get("link", "")
        result.append(
            Job(
                source="VUB",
                source_id=item.get("guid") or stable_id(url),
                title=strip_html(item.get("title")),
                url=url,
                organisation="Vrije Universiteit Brussel",
                location="Brussels",
                country="Belgium",
                description=description,
                published=parse_date(item.get("pubDate")),
                deadline=extract_deadline(description),
                start_date=extract_start_date(description),
                doctoral=True,
            )
        )
    return result


def fetch_uclouvain() -> list[Job]:
    result: list[Job] = []
    feed = "https://jobs.uclouvain.be/services/rss/category/?catid=3745401"
    for item in rss_items(feed):
        description = strip_html(item.get("description"))
        title = strip_html(item.get("title"))
        combined = normalized(title + " " + description)
        if not any(term in combined for term in ("phd", "doctorant", "doctoral")):
            continue
        url = item.get("link", "")
        result.append(
            Job(
                source="UCLouvain",
                source_id=item.get("guid") or stable_id(url),
                title=title,
                url=url,
                organisation="UCLouvain",
                location="Louvain-la-Neuve / Brussels",
                country="Belgium",
                description=description,
                published=parse_date(item.get("pubDate")),
                deadline=extract_deadline(description),
                start_date=extract_start_date(description),
                doctoral="postdoc" not in normalized(title),
            )
        )
    return result


def meta_from_html(page: str, label: str) -> str:
    pattern = re.compile(
        rf"<dt[^>]*>\s*{re.escape(label)}\s*</dt>\s*<dd[^>]*>(.*?)</dd>",
        re.IGNORECASE | re.DOTALL,
    )
    match = pattern.search(page)
    return strip_html(match.group(1)) if match else ""


def fetch_ghent() -> list[Job]:
    listing_url = "https://www.ugent.be/en/work/scientific"
    listing = fetch_text(listing_url)
    links = LinkExtractor(listing_url)
    links.feed(listing)
    urls = sorted(
        {
            url.split("#", 1)[0]
            for url, _ in links.links
            if re.search(r"/en/work/scientific/doctoral-fellow", url)
        }
    )
    result: list[Job] = []
    for url in urls:
        page = fetch_text(url)
        description = main_text(page)
        department = meta_from_html(page, "Department")
        deadline_text = meta_from_html(page, "Last application date")
        h1 = re.search(r"<h1[^>]*>(.*?)</h1>", page, re.IGNORECASE | re.DOTALL)
        title = strip_html(h1.group(1)) if h1 else "Doctoral fellow"
        if department:
            title = f"{title} — {department}"
        result.append(
            Job(
                source="Ghent University",
                source_id=url.rstrip("/").rsplit("/", 1)[-1],
                title=title,
                url=url,
                organisation="Ghent University",
                location="Ghent",
                country="Belgium",
                description=description,
                deadline=parse_date(deadline_text) or extract_deadline(description),
                start_date=extract_start_date(description),
                doctoral=True,
            )
        )
    return result


def fetch_kuleuven() -> list[Job]:
    endpoint = "https://icts-p-fii-toep-component-filter2.cloud.icts.kuleuven.be/api/projects/Jobsite_phd/search"
    body = {"_locale": "en", "environment": "production", "release": ""}
    result: list[Job] = []
    page = 0
    while page < 20:
        data = fetch_json(endpoint + (f"?page={page}" if page else ""), body)
        hits = data.get("hits", [])
        for hit in hits:
            source = hit.get("_source", {})
            posting = source.get("posting", {})
            job_id = str(source.get("id") or hit.get("_id"))
            teaser = strip_html(posting.get("teaser", ""))
            title = strip_html(posting.get("title", ""))
            result.append(
                Job(
                    source="KU Leuven",
                    source_id=job_id,
                    title=title,
                    url=f"https://www.kuleuven.be/personeel/jobsite/jobs/{job_id}",
                    organisation=source.get("orgUnitDescription", "KU Leuven"),
                    location=source.get("city", "Leuven"),
                    country="Belgium",
                    description=teaser,
                    deadline=parse_date(source.get("applyBefore")),
                    start_date=extract_start_date(teaser),
                    doctoral=True,
                )
            )
        total = int(data.get("total_nb_hits", len(result)))
        if not hits or len(result) >= total:
            break
        page += 1
    return result


def fetch_ulb() -> list[Job]:
    url = "https://www.ulb.be/fr/vacances-d-emplois-academiques-et-scientifiques/liste-complete-des-vacances-academiques-et-scientifiques"
    page = fetch_text(url)
    parser = HeadingSections(url)
    parser.feed(page)
    result: list[Job] = []
    for section in parser.sections:
        title = section["title"]
        description = re.sub(r"\s+", " ", section["body"]).strip()
        combined = normalized(title)
        doctoral = any(
            term in combined
            for term in ("phd", "doctorant", "doctoral", "assistant temps plein")
        )
        if not doctoral or "postdoc" in normalized(title):
            continue
        job_url = section["url"] or url
        reference = re.search(r"\b\d{2}-[A-Z]\d{3}\b", title)
        result.append(
            Job(
                source="ULB",
                source_id=reference.group(0) if reference else stable_id(title + job_url),
                title=title,
                url=job_url,
                organisation="Université libre de Bruxelles",
                location="Brussels",
                country="Belgium",
                description=description,
                deadline=extract_deadline(description),
                start_date=extract_start_date(description),
                doctoral=True,
            )
        )
    return result


def fetch_uhasselt() -> list[Job]:
    url = "https://www.uhasselt.be/Vacancies"
    page = fetch_text(url)
    parser = HeadingSections(url)
    parser.feed(page)
    result: list[Job] = []
    for section in parser.sections:
        title = section["title"]
        if not any(term in normalized(title) for term in ("phd", "doctoral")):
            continue
        job_url = section["url"] or url
        description = re.sub(r"\s+", " ", section["body"]).strip()
        if job_url != url:
            try:
                description = main_text(fetch_text(job_url))
            except Exception as exc:
                LOG.warning("cannot enrich UHasselt vacancy %s: %s", job_url, exc)
        result.append(
            Job(
                source="UHasselt",
                source_id=job_url.rstrip("/").rsplit("/", 1)[-1],
                title=title,
                url=job_url,
                organisation="Hasselt University",
                location="Hasselt",
                country="Belgium",
                description=description,
                deadline=extract_deadline(description),
                start_date=extract_start_date(description),
                doctoral=True,
            )
        )
    return result


def fetch_antwerp() -> list[Job]:
    url = "https://www.uantwerpen.be/en/jobs/vacancies/academic-staff/"
    page = fetch_text(url)
    parser = LinkExtractor(url)
    parser.feed(page)
    result: list[Job] = []
    seen: set[str] = set()
    for job_url, anchor in parser.links:
        title_norm = normalized(anchor)
        if not any(term in title_norm for term in ("phd", "doctoral", "predoctoral")):
            continue
        if job_url in seen or not job_url.startswith("http"):
            continue
        seen.add(job_url)
        description = ""
        # Detail pages contain the start date and the useful project description.
        try:
            description = main_text(fetch_text(job_url))
        except Exception as exc:  # a single PeopleSoft detail must not lose the listing
            LOG.warning("cannot enrich Antwerp vacancy %s: %s", job_url, exc)
        result.append(
            Job(
                source="University of Antwerp",
                source_id=stable_id(job_url),
                title=anchor,
                url=job_url,
                organisation="University of Antwerp",
                location="Antwerp",
                country="Belgium",
                description=description,
                deadline=extract_deadline(description),
                start_date=extract_start_date(description),
                doctoral=True,
            )
        )
    return result


SOURCES: dict[str, Callable[[], list[Job]]] = {
    "jobbnorge": fetch_jobbnorge,
    "university-positions": fetch_university_positions,
    "hsozkult": fetch_hsozkult,
    "luxembourg": fetch_luxembourg,
    "vub": fetch_vub,
    "uclouvain": fetch_uclouvain,
    "ghent": fetch_ghent,
    "kuleuven": fetch_kuleuven,
    "ulb": fetch_ulb,
    "uhasselt": fetch_uhasselt,
    "antwerp": fetch_antwerp,
}


def contains_term(text: str, term: str) -> bool:
    haystack = normalized(text)
    needle = normalized(term)
    if len(needle) <= 4 and needle.isalpha():
        return re.search(rf"(?<!\w){re.escape(needle)}(?!\w)", haystack) is not None
    return needle in haystack


def assess(job: Job, config: Config, today: date) -> Match | None:
    title = normalized(job.title)
    body = normalized(" ".join((job.description, job.organisation, job.location)))
    all_text = f"{title} {body}"
    if any(contains_term(title, term) for term in config.excluded_title_terms):
        return None
    if not job.doctoral and not any(
        contains_term(all_text, term) for term in config.doctoral_terms
    ):
        return None
    if job.deadline and job.deadline < today:
        return None
    if job.start_date and job.start_date < config.earliest_start:
        return None
    allowed = {normalized(country) for country in config.countries}
    if normalized(job.country) not in allowed:
        return None

    score = 1
    reasons: list[str] = []
    for group, terms in config.topic_groups.items():
        title_hits = [term for term in terms if contains_term(title, term)]
        body_hits = [term for term in terms if contains_term(body, term)]
        if title_hits:
            score += 6
            reasons.append(f"{group}: {title_hits[0]}")
        elif body_hits:
            score += 3
            reasons.append(f"{group}: {body_hits[0]}")

    if not reasons:
        return None
    place_text = normalized(f"{job.location} {job.country} {job.organisation}")
    best_place: tuple[str, int] | None = None
    for place, weight in config.preferred_locations.items():
        if contains_term(place_text, place) and (
            best_place is None or weight > best_place[1]
        ):
            best_place = (place, weight)
    if best_place:
        score += best_place[1]
        reasons.append(f"Ort: {best_place[0]}")
    if job.start_date and job.start_date >= config.earliest_start:
        score += 2
        reasons.append(f"Start: {job.start_date.strftime('%m/%Y')}")
    if score < config.minimum_score:
        return None
    return Match(job=job, score=score, reasons=reasons)


def load_state(path: Path) -> tuple[bool, set[str]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return True, set(data.get("seen", []))
    except FileNotFoundError:
        return False, set()
    except (OSError, json.JSONDecodeError, TypeError) as exc:
        raise ValueError(f"cannot read state {path}: {exc}") from exc


def save_state(path: Path, seen: set[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "seen": sorted(seen)[-25000:],
    }
    temporary.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def deduplicate(matches: list[Match]) -> list[Match]:
    # Direct university sources win over aggregators when both carry the same ad.
    priority = {"University Positions": 0, "H-Soz-Kult": 1, "Jobbnorge": 2}
    chosen: dict[str, Match] = {}
    for match in sorted(matches, key=lambda item: priority.get(item.job.source, 3)):
        title = re.sub(r"\W+", " ", normalized(match.job.title))
        title = re.sub(r"\b(at|bei|an der|aan de)\b.*$", "", title).strip()
        key = " ".join(title.split()[:14]) or match.job.key
        previous = chosen.get(key)
        if previous is None or priority.get(match.job.source, 3) > priority.get(
            previous.job.source, 3
        ):
            chosen[key] = match
    return list(chosen.values())


def slack_date(value: date | None) -> str:
    return value.strftime("%d.%m.%Y") if value else "nicht angegeben"


def slack_payload(
    matches: list[Match], failures: dict[str, str], checked_sources: int
) -> dict[str, Any]:
    count = len(matches)
    fallback = f"PhD-Radar Luca: {count} neue passende Ausschreibung(en)"
    blocks: list[dict[str, Any]] = [
        {"type": "header", "text": {"type": "plain_text", "text": fallback}},
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": (
                        f"{checked_sources} Quellen geprüft · Zielstart ab August 2027 · "
                        "Skandinavien, Deutschland, Belgien, Luxemburg"
                    ),
                }
            ],
        },
    ]
    if not matches:
        blocks.append(
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "Heute gibt es keine neuen passenden Treffer.",
                },
            }
        )
    for match in matches:
        job = match.job
        title = job.title.replace("<", "‹").replace(">", "›")[:220]
        organisation = job.organisation or "Organisation nicht angegeben"
        location = ", ".join(filter(None, (job.location, job.country)))
        meta = " · ".join(filter(None, (organisation, location, job.source)))
        reasons = ", ".join(match.reasons[:4])
        text = (
            f"*<{job.url}|{title}>*  — *{match.score} Punkte*\n"
            f"{meta}\n"
            f"Bewerbungsfrist: {slack_date(job.deadline)} · "
            f"Start: {slack_date(job.start_date)}\n"
            f"_Warum passend: {reasons}_"
        )
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": text}})
    if failures:
        details = ", ".join(sorted(failures))
        blocks.append(
            {
                "type": "context",
                "elements": [
                    {
                        "type": "mrkdwn",
                        "text": f":warning: Nicht erreichbar: {details}. Die übrigen Quellen wurden ausgewertet.",
                    }
                ],
            }
        )
    return {"text": fallback, "blocks": blocks}


def post_to_slack(webhook: str, payload: dict[str, Any]) -> None:
    response = fetch_bytes(webhook, json_body=payload).decode("utf-8", errors="replace")
    if response.strip() != "ok":
        raise RuntimeError(f"Slack webhook returned {response[:200]!r}")


def run(args: argparse.Namespace) -> int:
    config = Config.load(require_slack=not args.dry_run)
    selected = args.source or list(SOURCES)
    jobs: list[Job] = []
    failures: dict[str, str] = {}
    for name in selected:
        try:
            source_jobs = SOURCES[name]()
            jobs.extend(source_jobs)
            LOG.info("%s: fetched %d vacancies", name, len(source_jobs))
        except Exception as exc:
            LOG.exception("source %s failed", name)
            failures[name] = str(exc)

    if not jobs and failures:
        raise RuntimeError("all vacancy sources failed")

    state_exists, seen = load_state(config.state_file)
    today = date.today()
    cutoff = today - timedelta(days=config.initial_lookback_days)
    candidate_keys = {job.key for job in jobs}
    matches: list[Match] = []
    for job in jobs:
        if not args.all_current and job.key in seen:
            continue
        if (
            not args.all_current
            and not state_exists
            and job.published is not None
            and job.published < cutoff
        ):
            continue
        match = assess(job, config, today)
        if match and job.source in {"Jobbnorge", "KU Leuven"} and job.url:
            # Their list APIs expose only a teaser. Enrich the small set of
            # preliminary topic matches so an explicit too-early start date is
            # not accidentally advertised.
            try:
                detail = (
                    fetch_jobbnorge_detail(job.source_id)
                    if job.source == "Jobbnorge"
                    else main_text(fetch_text(job.url))
                )
                job.description = f"{job.description} {detail}"
                job.start_date = job.start_date or extract_start_date(detail)
                job.deadline = job.deadline or extract_deadline(detail)
                match = assess(job, config, today)
            except Exception as exc:
                LOG.warning("cannot enrich matched vacancy %s: %s", job.url, exc)
        if match:
            matches.append(match)

    matches = deduplicate(matches)
    matches.sort(
        key=lambda item: (
            item.score,
            item.job.published or date.min,
            item.job.deadline or date.max,
        ),
        reverse=True,
    )
    matches = matches[: config.maximum_results]
    payload = slack_payload(matches, failures, len(selected))
    if args.dry_run:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0

    post_to_slack(config.webhook, payload)
    seen.update(candidate_keys)
    save_state(config.state_file, seen)
    LOG.info("posted %d matches; remembered %d current vacancies", len(matches), len(candidate_keys))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dry-run", action="store_true", help="print Slack JSON without posting or changing state"
    )
    parser.add_argument(
        "--all-current", action="store_true", help="ignore state and initial lookback"
    )
    parser.add_argument(
        "--source",
        action="append",
        choices=sorted(SOURCES),
        help="only query this source (repeatable)",
    )
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        return run(args)
    except (ValueError, RuntimeError, OSError) as exc:
        LOG.error("%s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
