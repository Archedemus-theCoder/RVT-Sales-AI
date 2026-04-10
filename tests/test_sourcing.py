"""
Module 2 테스트 — 소싱 크롤러 로직 검증 (네트워크 mock)
"""

import pytest
from unittest.mock import MagicMock, patch
from modules.sourcing import (
    _parse_kiscon_row,
    _find_ranking_table,
    _parse_naver_place,
    _extract_emails_from_html,
    _pick_best_email,
    parse_emails_from_websites,
    scrape_kiscon,
    scrape_naver_place,
    run_sourcing,
    EMAIL_REGEX,
    IGNORE_DOMAINS,
)


# ══════════════════════════════════════════════
# 이메일 정규식 / 필터링
# ══════════════════════════════════════════════

class TestEmailRegex:
    def test_basic_email(self):
        assert EMAIL_REGEX.findall("hello@example.com") == ["hello@example.com"]

    def test_email_in_text(self):
        text = "문의: contact@roboterior.com 으로 연락주세요"
        assert "contact@roboterior.com" in EMAIL_REGEX.findall(text)

    def test_multiple_emails(self):
        text = "info@abc.kr / sales@abc.kr"
        result = EMAIL_REGEX.findall(text)
        assert len(result) == 2

    def test_no_email(self):
        assert EMAIL_REGEX.findall("이메일 없음") == []


class TestExtractEmailsFromHtml:
    def test_extracts_from_html(self):
        html = '<p>이메일: <a href="mailto:info@company.kr">info@company.kr</a></p>'
        result = _extract_emails_from_html(html)
        assert "info@company.kr" in result

    def test_filters_ignore_domains(self):
        html = "contact@example.com admin@real-company.kr"
        result = _extract_emails_from_html(html)
        assert "contact@example.com" not in result  # example.com은 무시
        assert "admin@real-company.kr" in result

    def test_filters_image_extensions(self):
        html = "logo@site.png info@company.kr"
        result = _extract_emails_from_html(html)
        assert "info@company.kr" in result
        assert not any(e.endswith(".png") for e in result)

    def test_empty_html(self):
        assert _extract_emails_from_html("") == set()


class TestPickBestEmail:
    def test_single_email(self):
        assert _pick_best_email({"only@one.com"}) == "only@one.com"

    def test_prefers_contact(self):
        emails = {"random@co.kr", "contact@co.kr", "dev@co.kr"}
        assert _pick_best_email(emails) == "contact@co.kr"

    def test_prefers_info(self):
        emails = {"random@co.kr", "info@co.kr"}
        assert _pick_best_email(emails) == "info@co.kr"

    def test_prefers_admin(self):
        emails = {"dev@co.kr", "admin@co.kr"}
        assert _pick_best_email(emails) == "admin@co.kr"

    def test_fallback_shortest(self):
        emails = {"verylong-address@company.co.kr", "hi@co.kr"}
        assert _pick_best_email(emails) == "hi@co.kr"


# ══════════════════════════════════════════════
# KISCON 파서
# ══════════════════════════════════════════════

class TestKisconParser:
    def _make_cells(self, texts: list[str]) -> list:
        """mock td 셀 리스트 생성."""
        cells = []
        for t in texts:
            cell = MagicMock()
            cell.get_text.return_value = t
            cells.append(cell)
        return cells

    def test_parse_normal_row(self):
        cells = self._make_cells(["1", "한양건설", "홍길동", "서울시 강남구", "1,234,567"])
        result = _parse_kiscon_row(cells, "실내건축공사업")
        assert result is not None
        assert result["company_name"] == "한양건설"
        assert result["address"] == "서울시 강남구"
        assert result["scale_indicator"] == "1,234,567"
        assert result["source"] == "KISCON"
        assert "건설시행사" in result["category"]

    def test_parse_row_with_gyeonggi_address(self):
        cells = self._make_cells(["3", "경기건설", "대표", "경기도 수원시", "500,000"])
        result = _parse_kiscon_row(cells, "건축공사업")
        assert result["address"] == "경기도 수원시"

    def test_parse_row_no_company_name(self):
        cells = self._make_cells(["1", "", "", ""])
        result = _parse_kiscon_row(cells, "실내건축공사업")
        assert result is None

    def test_find_ranking_table_by_keyword(self):
        from bs4 import BeautifulSoup
        html = '<table><tr><th>순위</th><th>업체명</th><th>시공능력평가액</th></tr></table>'
        soup = BeautifulSoup(html, "html.parser")
        tables = soup.find_all("table")
        result = _find_ranking_table(tables)
        assert result is not None

    def test_find_ranking_table_no_match(self):
        from bs4 import BeautifulSoup
        html = '<table><tr><th>날짜</th><th>제목</th></tr></table>'
        soup = BeautifulSoup(html, "html.parser")
        tables = soup.find_all("table")
        result = _find_ranking_table(tables)
        assert result is None


class TestScrapeKiscon:
    @patch("modules.sourcing._random_delay")
    @patch("modules.sourcing._get_session")
    def test_scrape_returns_leads(self, mock_session_fn, mock_delay):
        """KISCON 크롤링이 올바른 HTML에서 리드를 추출하는지 확인."""
        mock_delay.return_value = None

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.raise_for_status.return_value = None
        mock_resp.text = """
        <html><body>
        <table class="tbl_list">
            <tr><th>순위</th><th>업체명</th><th>대표자</th><th>주소</th><th>평가액</th></tr>
            <tr><td>1</td><td>ABC건설</td><td>김대표</td><td>서울시 강남구</td><td>9,999,999</td></tr>
            <tr><td>2</td><td>XYZ인테리어</td><td>이대표</td><td>경기도 성남시</td><td>5,555,555</td></tr>
        </table>
        </body></html>
        """

        mock_session = MagicMock()
        mock_session.get.return_value = mock_resp
        mock_session_fn.return_value = mock_session

        leads = scrape_kiscon(max_pages=1)

        assert len(leads) == 2
        assert leads[0]["company_name"] == "ABC건설"
        assert leads[0]["scale_indicator"] == "9,999,999"
        assert leads[1]["company_name"] == "XYZ인테리어"

    @patch("modules.sourcing._random_delay")
    @patch("modules.sourcing._get_session")
    def test_scrape_handles_request_error(self, mock_session_fn, mock_delay):
        """네트워크 오류 시에도 크래시하지 않음."""
        mock_delay.return_value = None

        import requests
        mock_session = MagicMock()
        mock_session.get.side_effect = requests.RequestException("Connection error")
        mock_session_fn.return_value = mock_session

        leads = scrape_kiscon(max_pages=1)
        assert leads == []


# ══════════════════════════════════════════════
# 네이버 플레이스 파서
# ══════════════════════════════════════════════

class TestNaverPlaceParser:
    def test_parse_basic_item(self):
        item = {
            "name": "모던인테리어",
            "roadAddress": "서울시 강남구 역삼동 123",
            "tel": "02-1234-5678",
            "homePage": "https://modern-interior.kr",
            "reviewCount": 150,
            "category": "인테리어",
        }
        result = _parse_naver_place(item)
        assert result is not None
        assert result["company_name"] == "모던인테리어"
        assert result["address"] == "서울시 강남구 역삼동 123"
        assert result["phone"] == "02-1234-5678"
        assert result["website"] == "https://modern-interior.kr"
        assert "150" in result["scale_indicator"]
        assert result["source"] == "네이버플레이스"

    def test_parse_html_tags_removed(self):
        item = {"name": "<b>모던</b>인테리어", "category": "인테리어"}
        result = _parse_naver_place(item)
        assert result["company_name"] == "모던인테리어"

    def test_parse_empty_name(self):
        result = _parse_naver_place({"name": ""})
        assert result is None

    def test_parse_category_list(self):
        item = {"name": "테스트업체", "category": ["인테리어", "시공"]}
        result = _parse_naver_place(item)
        assert "인테리어" in result["category"]

    def test_parse_alternative_fields(self):
        """대체 필드명으로도 파싱 가능."""
        item = {
            "title": "대체필드업체",
            "address": "부산시 해운대구",
            "phone": "051-999-8888",
            "website": "https://alt.kr",
        }
        result = _parse_naver_place(item)
        assert result["company_name"] == "대체필드업체"
        assert result["address"] == "부산시 해운대구"


class TestScrapeNaverPlace:
    @patch("modules.sourcing._random_delay")
    @patch("modules.sourcing._get_session")
    def test_scrape_deduplicates(self, mock_session_fn, mock_delay):
        """같은 업체가 여러 검색에서 나와도 중복 제거."""
        mock_delay.return_value = None

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "result": {
                "place": {
                    "list": [
                        {"name": "동일업체", "category": "인테리어"},
                        {"name": "다른업체", "category": "인테리어"},
                    ]
                }
            }
        }

        mock_session = MagicMock()
        mock_session.get.return_value = mock_resp
        mock_session_fn.return_value = mock_session

        # 2개 지역 x 1개 쿼리 = 2번 호출, 동일업체는 1건만
        leads = scrape_naver_place(queries=["인테리어"], regions=["서울", "경기"])

        names = [l["company_name"] for l in leads]
        assert names.count("동일업체") == 1
        assert "다른업체" in names


# ══════════════════════════════════════════════
# 홈페이지 이메일 파서
# ══════════════════════════════════════════════

class TestEmailParser:
    @patch("modules.sourcing._random_delay")
    @patch("modules.sourcing._get_session")
    def test_parse_emails_from_websites(self, mock_session_fn, mock_delay):
        mock_delay.return_value = None

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.headers = {"Content-Type": "text/html; charset=utf-8"}
        mock_resp.text = "<html><body>문의: info@testcompany.kr</body></html>"

        mock_session = MagicMock()
        mock_session.get.return_value = mock_resp
        mock_session_fn.return_value = mock_session

        leads = [
            {"company_name": "테스트컴퍼니", "website": "https://testcompany.kr", "email": ""},
        ]
        result = parse_emails_from_websites(leads)

        assert len(result) == 1
        assert result[0]["email"] == "info@testcompany.kr"

    @patch("modules.sourcing._random_delay")
    @patch("modules.sourcing._get_session")
    def test_skips_leads_with_email(self, mock_session_fn, mock_delay):
        """이미 이메일이 있는 리드는 스킵."""
        mock_delay.return_value = None
        mock_session = MagicMock()
        mock_session_fn.return_value = mock_session

        leads = [
            {"company_name": "이미있는", "website": "https://a.kr", "email": "already@a.kr"},
        ]
        result = parse_emails_from_websites(leads)

        assert len(result) == 0  # 대상에서 제외됨
        mock_session.get.assert_not_called()

    @patch("modules.sourcing._random_delay")
    @patch("modules.sourcing._get_session")
    def test_no_website(self, mock_session_fn, mock_delay):
        """website 없는 리드는 스킵."""
        mock_delay.return_value = None
        mock_session = MagicMock()
        mock_session_fn.return_value = mock_session

        leads = [{"company_name": "웹없음", "website": "", "email": ""}]
        result = parse_emails_from_websites(leads)
        assert len(result) == 0


# ══════════════════════════════════════════════
# 통합 실행 (run_sourcing)
# ══════════════════════════════════════════════

class TestRunSourcing:
    @patch("modules.sourcing.parse_emails_from_websites")
    @patch("modules.sourcing.scrape_naver_place")
    @patch("modules.sourcing.scrape_kiscon")
    def test_run_without_sheets(self, mock_kiscon, mock_naver, mock_email):
        """시트 없이 실행해도 요약을 반환."""
        # scrape_kiscon은 2번 호출됨 (실내건축 + 건축)
        mock_kiscon.side_effect = [
            [{"company_name": "건설A", "website": ""}, {"company_name": "건설B", "website": ""}],
            [],  # 두 번째 호출은 빈 결과
        ]
        mock_naver.return_value = [
            {"company_name": "인테리어C", "website": "https://c.kr"},
            {"company_name": "건설A", "website": ""},  # 중복
        ]
        mock_email.return_value = [
            {"company_name": "인테리어C", "website": "https://c.kr", "email": "info@c.kr"},
        ]

        summary = run_sourcing(sheets_client=None)

        assert summary["kiscon"] == 2
        assert summary["naver"] == 2
        assert summary["total_added"] == 3  # A, B, C
        assert summary["total_skipped"] == 1  # 중복 A

    @patch("modules.sourcing.parse_emails_from_websites")
    @patch("modules.sourcing.scrape_naver_place")
    @patch("modules.sourcing.scrape_kiscon")
    def test_run_with_sheets(self, mock_kiscon, mock_naver, mock_email):
        """시트 클라이언트가 있으면 add_leads_batch 호출."""
        mock_kiscon.side_effect = [[{"company_name": "A", "website": ""}], []]
        mock_naver.return_value = [{"company_name": "B", "website": ""}]
        mock_email.return_value = []

        mock_client = MagicMock()
        mock_client.add_leads_batch.return_value = {"added": 2, "skipped": 0, "total": 2}

        summary = run_sourcing(sheets_client=mock_client)

        mock_client.add_leads_batch.assert_called_once()
        assert summary["total_added"] == 2

    @patch("modules.sourcing.parse_emails_from_websites")
    @patch("modules.sourcing.scrape_naver_place")
    @patch("modules.sourcing.scrape_kiscon")
    def test_run_empty_results(self, mock_kiscon, mock_naver, mock_email):
        """크롤링 결과가 비어도 정상 종료."""
        mock_kiscon.side_effect = [[], []]
        mock_naver.return_value = []
        mock_email.return_value = []

        summary = run_sourcing(sheets_client=None)

        assert summary["total_added"] == 0
        assert summary["total_skipped"] == 0
