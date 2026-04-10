"""
Module 2: 소싱 크롤러
- 소스 1: KISCON (건설산업지식정보시스템) — 시공능력평가액 순위
- 소스 2: 네이버 플레이스 — 인테리어 업체 (리뷰 많은 순)
- 소스 3: 홈페이지 이메일 파서 — Leads의 website에서 이메일 추출
"""

import logging
import random
import re
import time
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

# ── User-Agent 로테이션 ──

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_4) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:125.0) Gecko/20100101 Firefox/125.0",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_4) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
]


def _random_delay(min_sec: float = 1.0, max_sec: float = 3.0):
    """요청 간 랜덤 딜레이."""
    delay = random.uniform(min_sec, max_sec)
    time.sleep(delay)


def _get_session() -> requests.Session:
    """User-Agent를 설정한 세션을 반환."""
    session = requests.Session()
    session.headers.update({
        "User-Agent": random.choice(USER_AGENTS),
        "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    })
    return session


def _rotate_ua(session: requests.Session):
    """세션의 User-Agent를 교체."""
    session.headers["User-Agent"] = random.choice(USER_AGENTS)


# ══════════════════════════════════════════════
# 소스 1: KISCON (건설산업지식정보시스템)
# ══════════════════════════════════════════════

KISCON_RANKING_URL = "https://www.kiscon.net/ranking/rankingList.do"

# 면허종류 코드 (실내건축공사업 등)
KISCON_LICENSE_CODES = {
    "실내건축공사업": "Z",
    "건축공사업": "A",
}


def scrape_kiscon(license_type: str = "실내건축공사업", max_pages: int = 5) -> list[dict]:
    """
    KISCON 시공능력평가액 순위에서 업체 목록을 수집한다.

    Returns:
        list[dict]: 수집된 업체 리스트
            keys: company_name, category, address, phone, scale_indicator, source
    """
    license_code = KISCON_LICENSE_CODES.get(license_type, "Z")
    session = _get_session()
    leads = []

    logger.info("[KISCON] 크롤링 시작 — 면허: %s, 최대 %d페이지", license_type, max_pages)

    for page in range(1, max_pages + 1):
        _rotate_ua(session)

        params = {
            "lcnsKndCd": license_code,
            "pageIndex": page,
            "sortOrder": "EVAL_AMT",  # 시공능력평가액 순
        }

        try:
            resp = session.get(KISCON_RANKING_URL, params=params, timeout=15)
            resp.raise_for_status()
        except requests.RequestException as e:
            logger.warning("[KISCON] 페이지 %d 요청 실패: %s", page, e)
            _random_delay()
            continue

        soup = BeautifulSoup(resp.text, "html.parser")

        # KISCON 랭킹 테이블 파싱
        table = soup.select_one("table.tbl_list, table.table_list, table.ranking-table")
        if not table:
            # 대체: 모든 테이블에서 찾기
            tables = soup.find_all("table")
            table = _find_ranking_table(tables)

        if not table:
            logger.warning("[KISCON] 페이지 %d — 테이블을 찾을 수 없음", page)
            _random_delay()
            continue

        rows = table.find_all("tr")[1:]  # 헤더 제외
        if not rows:
            logger.info("[KISCON] 페이지 %d — 더 이상 데이터 없음", page)
            break

        for row in rows:
            cells = row.find_all("td")
            if len(cells) < 4:
                continue

            lead = _parse_kiscon_row(cells, license_type)
            if lead:
                leads.append(lead)

        logger.info("[KISCON] 페이지 %d — %d건 파싱", page, len(rows))
        _random_delay()

    logger.info("[KISCON] 총 %d건 수집 완료", len(leads))
    return leads


def _find_ranking_table(tables: list) -> "BeautifulSoup | None":
    """여러 테이블 중 랭킹 테이블을 찾는다."""
    for t in tables:
        headers = [th.get_text(strip=True) for th in t.find_all("th")]
        header_text = " ".join(headers)
        if any(kw in header_text for kw in ["업체명", "상호", "시공능력", "평가액", "순위"]):
            return t
    return None


def _parse_kiscon_row(cells: list, license_type: str) -> dict | None:
    """KISCON 테이블 행을 파싱하여 lead dict를 반환."""
    texts = [c.get_text(strip=True) for c in cells]

    # 일반적인 컬럼 순서: 순위 / 업체명 / 대표자 / 주소 / 시공능력평가액
    company_name = ""
    address = ""
    scale_indicator = ""

    for i, text in enumerate(texts):
        # 업체명: 보통 2번째 컬럼 (순위 다음)
        if i == 1 and text and not text.isdigit():
            company_name = text
        elif i == 0 and not text.isdigit() and len(texts) >= 3:
            # 순위 컬럼 없이 바로 업체명일 수도 있음
            company_name = text

    # 주소 찾기 — 업체명 컬럼(company_name)은 제외하고,
    # 시/도 이름 뒤에 공백+후속 지명이 있는 패턴만 매칭
    addr_pattern = re.compile(
        r"^(서울|경기|인천|부산|대구|대전|광주|울산|세종|강원|충북|충남|전북|전남|경북|경남|제주)"
        r"(특별시|광역시|도|시|특별자치시|특별자치도)?\s"
    )
    for text in texts:
        if text == company_name:
            continue
        if addr_pattern.match(text):
            address = text
            break

    # 시공능력평가액 찾기 (숫자+콤마 패턴)
    for text in texts:
        if re.match(r"^[\d,]+$", text) and len(text) > 3:
            scale_indicator = text
            break

    if not company_name:
        return None

    return {
        "company_name": company_name,
        "category": f"건설시행사({license_type})",
        "address": address,
        "phone": "",
        "website": "",
        "email": "",
        "scale_indicator": scale_indicator,
        "source": "KISCON",
    }


# ══════════════════════════════════════════════
# 소스 2: 네이버 플레이스
# ══════════════════════════════════════════════

NAVER_SEARCH_URL = "https://map.naver.com/p/api/search/allSearch"

SEARCH_QUERIES = [
    "인테리어",
    "인테리어 시공",
    "실내건축",
]

REGIONS = ["서울", "경기", "전국"]


def scrape_naver_place(
    queries: list[str] | None = None,
    regions: list[str] | None = None,
    max_results_per_query: int = 50,
) -> list[dict]:
    """
    네이버 플레이스에서 인테리어 업체를 수집한다.

    Returns:
        list[dict]: 수집된 업체 리스트
    """
    queries = queries or SEARCH_QUERIES
    regions = regions or REGIONS
    session = _get_session()
    leads = []
    seen_names: set[str] = set()

    for region in regions:
        for query in queries:
            search_term = f"{region} {query}" if region != "전국" else query
            logger.info("[네이버] 검색: '%s'", search_term)

            page_leads = _search_naver_place(session, search_term, max_results_per_query)

            for lead in page_leads:
                if lead["company_name"] not in seen_names:
                    leads.append(lead)
                    seen_names.add(lead["company_name"])

            _random_delay(1.5, 3.0)

    logger.info("[네이버] 총 %d건 수집 완료", len(leads))
    return leads


def _search_naver_place(session: requests.Session, query: str, max_results: int) -> list[dict]:
    """네이버 플레이스 검색 API를 호출하여 업체 목록을 반환."""
    _rotate_ua(session)

    leads = []
    page = 1
    per_page = 50

    while len(leads) < max_results:
        params = {
            "query": query,
            "type": "all",
            "page": page,
            "displayCount": per_page,
            "lang": "ko",
        }

        try:
            resp = session.get(NAVER_SEARCH_URL, params=params, timeout=15)
            if resp.status_code != 200:
                logger.warning("[네이버] 검색 실패 (HTTP %d): %s", resp.status_code, query)
                break

            data = resp.json()
        except (requests.RequestException, ValueError) as e:
            logger.warning("[네이버] 요청/파싱 오류: %s", e)
            break

        # 네이버 플레이스 API 응답 파싱
        place_list = (
            data.get("result", {}).get("place", {}).get("list", [])
            or data.get("result", {}).get("place", {}).get("businessCategory", {}).get("list", [])
            or []
        )

        if not place_list:
            # 대체 구조 탐색
            place_list = _extract_place_list(data)

        if not place_list:
            break

        for item in place_list:
            lead = _parse_naver_place(item)
            if lead:
                leads.append(lead)

        if len(place_list) < per_page:
            break

        page += 1
        _random_delay()

    return leads[:max_results]


def _extract_place_list(data: dict) -> list[dict]:
    """네이버 API 응답에서 place 리스트를 추출 (다양한 응답 구조 대응)."""
    # 최상위 result 탐색
    result = data.get("result", data)
    if isinstance(result, dict):
        for key in ["place", "list", "items", "data"]:
            val = result.get(key)
            if isinstance(val, list):
                return val
            if isinstance(val, dict):
                for sub_key in ["list", "items"]:
                    sub_val = val.get(sub_key)
                    if isinstance(sub_val, list):
                        return sub_val
    return []


def _parse_naver_place(item: dict) -> dict | None:
    """네이버 플레이스 API 아이템을 lead dict로 변환."""
    name = item.get("name") or item.get("title") or item.get("businessName", "")
    # HTML 태그 제거
    name = re.sub(r"<[^>]+>", "", name).strip()

    if not name:
        return None

    address = (
        item.get("roadAddress")
        or item.get("address")
        or item.get("fullRoadAddress", "")
    )
    phone = item.get("tel") or item.get("phone", "")
    website = item.get("homePage") or item.get("website") or item.get("url", "")
    review_count = item.get("reviewCount") or item.get("totalReviewCount", "")
    category = item.get("category") or item.get("businessCategory", "인테리어")

    # category가 리스트인 경우
    if isinstance(category, list):
        category = ", ".join(category)

    return {
        "company_name": name,
        "category": f"인테리어({category})" if "인테리어" not in str(category) else str(category),
        "address": address,
        "phone": phone,
        "website": website,
        "email": "",
        "scale_indicator": f"리뷰 {review_count}건" if review_count else "",
        "source": "네이버플레이스",
    }


# ══════════════════════════════════════════════
# 소스 3: 홈페이지 이메일 파서
# ══════════════════════════════════════════════

EMAIL_REGEX = re.compile(
    r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}",
)

# 우선순위 높은 이메일 패턴
PRIORITY_PREFIXES = ["contact", "info", "admin", "sales", "business", "대표", "문의"]

# 무시할 이메일 도메인 (일반적인 예시/이미지 이메일)
IGNORE_DOMAINS = {
    "example.com", "test.com", "email.com", "your-email.com",
    "yourdomain.com", "domain.com", "sentry.io", "wixpress.com",
}

# 탐색할 하위 경로
CONTACT_PATHS = ["", "/contact", "/about", "/company", "/intro"]


def parse_emails_from_websites(leads: list[dict]) -> list[dict]:
    """
    website가 있는 리드의 홈페이지를 방문하여 이메일을 추출한다.

    Args:
        leads: website 필드가 있는 리드 목록

    Returns:
        업데이트된 리드 목록 (email 필드 추가)
    """
    session = _get_session()
    updated = []
    found_count = 0

    targets = [l for l in leads if l.get("website") and not l.get("email")]
    logger.info("[이메일파서] 대상 %d개 사이트 탐색 시작", len(targets))

    for i, lead in enumerate(targets, 1):
        website = lead["website"]
        # URL 정규화
        if not website.startswith(("http://", "https://")):
            website = "https://" + website

        emails = _extract_emails_from_site(session, website)

        if emails:
            best_email = _pick_best_email(emails)
            lead["email"] = best_email
            found_count += 1
            logger.info(
                "[이메일파서] [%d/%d] %s → %s",
                i, len(targets), lead["company_name"], best_email,
            )
        else:
            logger.debug(
                "[이메일파서] [%d/%d] %s — 이메일 없음",
                i, len(targets), lead["company_name"],
            )

        updated.append(lead)
        _rotate_ua(session)
        _random_delay()

    logger.info("[이메일파서] %d/%d개 사이트에서 이메일 발견", found_count, len(targets))
    return updated


def _extract_emails_from_site(session: requests.Session, base_url: str) -> set[str]:
    """사이트의 메인 + 하위 페이지에서 이메일을 수집."""
    emails: set[str] = set()

    for path in CONTACT_PATHS:
        url = urljoin(base_url.rstrip("/") + "/", path.lstrip("/"))

        try:
            resp = session.get(url, timeout=10, allow_redirects=True)
            if resp.status_code != 200:
                continue

            content_type = resp.headers.get("Content-Type", "")
            if "text/html" not in content_type:
                continue

            page_emails = _extract_emails_from_html(resp.text)
            emails.update(page_emails)

        except requests.RequestException:
            continue

        if emails:
            break  # 이메일을 찾으면 더 이상 탐색 안 함

        _random_delay(0.5, 1.5)

    return emails


def _extract_emails_from_html(html: str) -> set[str]:
    """HTML에서 이메일 주소를 추출하고 필터링."""
    raw_emails = EMAIL_REGEX.findall(html)

    filtered = set()
    for email in raw_emails:
        email = email.lower().strip()
        domain = email.split("@")[1] if "@" in email else ""

        # 무시 대상 필터링
        if domain in IGNORE_DOMAINS:
            continue
        # 이미지 파일 확장자 제외
        if email.endswith((".png", ".jpg", ".gif", ".svg", ".webp")):
            continue
        # 너무 긴 이메일 제외
        if len(email) > 80:
            continue

        filtered.add(email)

    return filtered


def _pick_best_email(emails: set[str]) -> str:
    """여러 이메일 중 가장 적합한 것을 선택."""
    if len(emails) == 1:
        return emails.pop()

    # 우선순위 패턴 매칭
    for prefix in PRIORITY_PREFIXES:
        for email in emails:
            local = email.split("@")[0]
            if prefix in local:
                return email

    # 없으면 가장 짧은 이메일 (보통 대표 이메일)
    return min(emails, key=len)


# ══════════════════════════════════════════════
# 통합 실행
# ══════════════════════════════════════════════

def run_sourcing(sheets_client=None) -> dict:
    """
    전체 소싱 파이프라인을 실행한다.

    Args:
        sheets_client: SheetsClient 인스턴스 (None이면 시트 저장 스킵)

    Returns:
        dict: 수집 요약 {kiscon, naver, email_parsed, total_added, total_skipped}
    """
    summary = {
        "kiscon": 0,
        "naver": 0,
        "email_parsed": 0,
        "total_added": 0,
        "total_skipped": 0,
    }

    # 1. KISCON 크롤링
    logger.info("=" * 50)
    logger.info("소스 1: KISCON 크롤링")
    logger.info("=" * 50)
    kiscon_leads = scrape_kiscon(license_type="실내건축공사업", max_pages=3)
    kiscon_leads += scrape_kiscon(license_type="건축공사업", max_pages=3)
    summary["kiscon"] = len(kiscon_leads)

    # 2. 네이버 플레이스
    logger.info("=" * 50)
    logger.info("소스 2: 네이버 플레이스 크롤링")
    logger.info("=" * 50)
    naver_leads = scrape_naver_place()
    summary["naver"] = len(naver_leads)

    # 3. 전체 리드 합치기
    all_leads = kiscon_leads + naver_leads

    # 4. 홈페이지 이메일 파싱
    logger.info("=" * 50)
    logger.info("소스 3: 홈페이지 이메일 파싱")
    logger.info("=" * 50)
    leads_with_website = [l for l in all_leads if l.get("website")]
    if leads_with_website:
        updated = parse_emails_from_websites(leads_with_website)
        # 이메일 파싱 결과를 원래 리드에 반영
        website_map = {l["company_name"]: l for l in updated}
        for lead in all_leads:
            if lead["company_name"] in website_map:
                lead["email"] = website_map[lead["company_name"]].get("email", "")
        summary["email_parsed"] = sum(1 for l in updated if l.get("email"))

    # 5. 시트 저장
    if sheets_client:
        result = sheets_client.add_leads_batch(all_leads)
        summary["total_added"] = result["added"]
        summary["total_skipped"] = result["skipped"]
    else:
        # 시트 없이 중복 제거 카운트만
        seen = set()
        for l in all_leads:
            name = l.get("company_name", "")
            if name in seen:
                summary["total_skipped"] += 1
            else:
                summary["total_added"] += 1
                seen.add(name)

    # 6. 요약 출력
    print("\n" + "=" * 50)
    print("  소싱 결과 요약")
    print("=" * 50)
    print(f"  KISCON 수집:       {summary['kiscon']}건")
    print(f"  네이버 플레이스:   {summary['naver']}건")
    print(f"  이메일 파싱:       {summary['email_parsed']}건")
    print(f"  시트 추가:         {summary['total_added']}건")
    print(f"  중복 스킵:         {summary['total_skipped']}건")
    print("=" * 50 + "\n")

    return summary


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    run_sourcing()
