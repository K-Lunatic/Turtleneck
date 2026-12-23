"""Read historical KKU TLS enrollments independently of the current sync."""
import argparse
from datetime import date
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from providers.moodle_kku import HOST, SEMESTERS
from providers.moodle_provider import MoodleTLSProvider
from providers.tls_auth import authenticated_session


def main():
    parser = argparse.ArgumentParser(description="TLS 연도별 수강 목록 조회")
    parser.add_argument("--year", type=int, required=True, help="조회 시작 연도")
    parser.add_argument("--through", type=int, help="마지막 연도 (포함)")
    parser.add_argument("--semester", choices=SEMESTERS, action="append", help=str(SEMESTERS))
    parser.add_argument("--account-alias")
    args = parser.parse_args()
    end = args.year if args.through is None else args.through
    if not 2006 <= args.year <= end <= date.today().year:
        parser.error("2006년 이후의 연도를 오름차순으로 지정해 주세요.")
    _, session = authenticated_session("https://" + HOST, stored_only=True, profile_alias=args.account_alias)
    provider = MoodleTLSProvider(session)
    terms = []
    for y in range(end, args.year - 1, -1):
        for code in dict.fromkeys(args.semester or SEMESTERS):
            courses = provider.get_term_courses(str(y), code)
            terms.append({"year": y, "semester": SEMESTERS[code], "courses": courses})
    print(json.dumps({"terms": terms}, ensure_ascii=False))


if __name__ == "__main__":
    main()
