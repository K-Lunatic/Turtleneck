"""KKU TLS-only routing and document policy.

Keep observed KKU paths here so the generic Moodle provider never guesses them
for another school.
"""
from __future__ import annotations

import re
from urllib.parse import parse_qs, urlencode, urlsplit

from providers.moodle_session import check_download_origin


HOST = "tls.kku.ac.kr"
COURSE_PATHS = ("/local/ubion/user/", "/my/", "/course/index.php")
AUTONOMOUS_COURSE_PATH = "/local/ubeclass/my.php"


def is_kku(base_url: str) -> bool:
    return (urlsplit(base_url).hostname or "").casefold() == HOST


def permitted_download_url(viewer_url: str) -> str:
    """Map only an observed KKU ubdoc viewer to its download endpoint."""
    check_download_origin(viewer_url, HOST)
    parts = urlsplit(viewer_url)
    query = parse_qs(parts.query, keep_blank_values=True)
    if (parts.path != "/local/ubdoc/" or parts.fragment or
        set(query) != {"id", "tp", "pg"} or query["tp"] != ["m"] or
        query["pg"] != ["ubfile"] or len(query["id"]) != 1 or
        not re.fullmatch(r"[1-9][0-9]*", query["id"][0])):
        raise ValueError("자료의 원래 주소를 확인하지 못해 가져오지 않았어요.")
    return "https://tls.kku.ac.kr/local/ubdoc/download.php?" + urlencode({
        "id": query["id"][0], "tp": "m", "pg": "ubfile"})


SEMESTERS = {"10": "1학기", "11": "여름학기", "20": "2학기", "21": "겨울학기", "30": "특별학기"}


def selected_term(html: str) -> tuple[str | None, str | None]:
    def selected(name):
        menu = re.search(rf'<select\b[^>]*\bname=["\']{name}["\'][^>]*>(.*?)</select>', html, re.I | re.S)
        if menu:
            for option in re.findall(r'<option\b[^>]*>', menu[1], re.I):
                value = re.search(r'\bvalue=["\'](\d+)["\']', option, re.I)
                if value and re.search(r'\sselected(?:\s|=|>)', option, re.I):
                    return value[1]
        return None

    return selected("year"), selected("semester")


def term_path(year: str, semester: str) -> str:
    if not re.fullmatch(r"[0-9]{4}", year) or semester not in SEMESTERS:
        raise ValueError("연도와 학기를 확인해 주세요.")
    return f"/local/ubion/user/?year={year}&semester={semester}"


def regular_term_if_empty(html: str) -> str | None:
    """KKU defaults to the short term even for students with no seasonal classes."""
    if "참여중인 강좌가 없습니다" not in html:
        return None
    year, season = selected_term(html)
    term = {"11": "10", "21": "20"}.get(season)
    if year and term:
        return term_path(year, term)
    return None
