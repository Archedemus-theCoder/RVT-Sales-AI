"""
Module 1 테스트 — Google Sheets API를 mock하여 로직 검증
"""

import pytest
from unittest.mock import MagicMock, patch, PropertyMock
from modules.sheets import SheetsClient, SHEET_SCHEMAS


# ── 픽스쳐 ──

@pytest.fixture
def mock_worksheets():
    """시트별 mock worksheet 생성."""
    sheets = {}
    for name, schema in SHEET_SCHEMAS.items():
        ws = MagicMock()
        ws.title = name
        # 초기 상태: 헤더만 있음
        ws.get_all_values.return_value = [schema["columns"]]
        ws.get_all_records.return_value = []
        ws.row_values.return_value = schema["columns"]
        ws.append_row.return_value = None
        ws.append_rows.return_value = None
        sheets[name] = ws
    return sheets


@pytest.fixture
def client(mock_worksheets):
    """mock된 SheetsClient 인스턴스."""
    c = SheetsClient.__new__(SheetsClient)
    c.credentials_path = "credentials.json"
    c.spreadsheet_id = "test-spreadsheet-id"
    c._client = MagicMock()

    # mock spreadsheet
    mock_ss = MagicMock()
    mock_ss.id = "test-spreadsheet-id"
    mock_ss.title = "Test CRM"
    mock_ss.worksheets.return_value = list(mock_worksheets.values())
    mock_ss.worksheet.side_effect = lambda name: mock_worksheets[name]
    c._spreadsheet = mock_ss

    return c


# ── 시트 스키마 검증 ──

class TestSheetSchemas:
    def test_all_four_sheets_defined(self):
        assert set(SHEET_SCHEMAS.keys()) == {"Leads", "Contacts", "Outreach", "Replies"}

    def test_leads_columns(self):
        cols = SHEET_SCHEMAS["Leads"]["columns"]
        assert cols == [
            "company_name", "category", "address", "phone", "website",
            "email", "scale_indicator", "source", "sourced_at", "status",
        ]

    def test_leads_status_values(self):
        assert SHEET_SCHEMAS["Leads"]["status_values"] == ["raw", "reviewed", "approved", "rejected"]

    def test_contacts_columns(self):
        cols = SHEET_SCHEMAS["Contacts"]["columns"]
        assert "company_name" in cols
        assert "name" in cols
        assert "email" in cols

    def test_outreach_columns(self):
        cols = SHEET_SCHEMAS["Outreach"]["columns"]
        assert "thread_id" in cols
        assert "sent_at" in cols
        assert SHEET_SCHEMAS["Outreach"]["status_values"] == ["sent", "opened", "replied", "bounced"]

    def test_replies_columns(self):
        cols = SHEET_SCHEMAS["Replies"]["columns"]
        assert "thread_id" in cols
        assert "sentiment" in cols
        assert "draft" in cols
        assert "approved" in cols
        assert SHEET_SCHEMAS["Replies"]["sentiment_values"] == [
            "interested", "neutral", "not_interested", "question",
        ]


# ── 시트 초기화 ──

class TestInitSheets:
    def test_existing_sheets_skipped(self, client, mock_worksheets):
        """이미 올바른 헤더가 있는 시트는 스킵."""
        result = client.init_sheets()
        assert len(result) == 4
        # add_worksheet가 호출되지 않아야 함 (이미 존재)
        client.spreadsheet.add_worksheet.assert_not_called()

    def test_missing_sheet_created(self, client, mock_worksheets):
        """없는 시트는 새로 생성."""
        # Replies 시트를 목록에서 제거
        del mock_worksheets["Replies"]
        client.spreadsheet.worksheets.return_value = [
            mock_worksheets[n] for n in ["Leads", "Contacts", "Outreach"]
        ]
        client.spreadsheet.worksheet.side_effect = lambda name: mock_worksheets.get(name) or MagicMock()

        new_ws = MagicMock()
        new_ws.title = "Replies"
        client.spreadsheet.add_worksheet.return_value = new_ws

        result = client.init_sheets()
        client.spreadsheet.add_worksheet.assert_called_once()
        call_kwargs = client.spreadsheet.add_worksheet.call_args
        assert call_kwargs[1]["title"] == "Replies"

    def test_header_mismatch_updated(self, client, mock_worksheets):
        """헤더가 틀린 시트는 업데이트."""
        mock_worksheets["Leads"].row_values.return_value = ["wrong", "headers"]
        client.init_sheets()
        mock_worksheets["Leads"].update.assert_called()


# ── Leads CRUD ──

class TestLeadsCRUD:
    def test_add_lead(self, client, mock_worksheets):
        ws = mock_worksheets["Leads"]
        ws.get_all_values.return_value = [SHEET_SCHEMAS["Leads"]["columns"]]  # 헤더만

        result = client.add_lead({
            "company_name": "테스트건설",
            "category": "건설시행사",
            "address": "서울시 강남구",
            "phone": "02-1234-5678",
        })

        ws.append_row.assert_called_once()
        row = ws.append_row.call_args[0][0]
        assert row[0] == "테스트건설"
        assert row[1] == "건설시행사"
        assert row[9] == "raw"  # 기본 status

    def test_add_lead_duplicate_skipped(self, client, mock_worksheets):
        ws = mock_worksheets["Leads"]
        cols = SHEET_SCHEMAS["Leads"]["columns"]
        existing_row = ["테스트건설"] + [""] * (len(cols) - 1)
        ws.get_all_values.return_value = [cols, existing_row]

        result = client.add_lead({"company_name": "테스트건설"})
        assert result == 0
        ws.append_row.assert_not_called()

    def test_add_leads_batch(self, client, mock_worksheets):
        ws = mock_worksheets["Leads"]
        ws.get_all_values.return_value = [SHEET_SCHEMAS["Leads"]["columns"]]

        leads = [
            {"company_name": "업체A", "category": "인테리어"},
            {"company_name": "업체B", "category": "건설"},
            {"company_name": "업체A", "category": "인테리어"},  # 중복
        ]
        result = client.add_leads_batch(leads)

        assert result["added"] == 2
        assert result["skipped"] == 1
        ws.append_rows.assert_called_once()
        rows = ws.append_rows.call_args[0][0]
        assert len(rows) == 2

    def test_get_leads_all(self, client, mock_worksheets):
        ws = mock_worksheets["Leads"]
        ws.get_all_records.return_value = [
            {"company_name": "A", "status": "raw"},
            {"company_name": "B", "status": "approved"},
        ]
        result = client.get_leads()
        assert len(result) == 2

    def test_get_leads_filtered(self, client, mock_worksheets):
        ws = mock_worksheets["Leads"]
        ws.get_all_records.return_value = [
            {"company_name": "A", "status": "raw"},
            {"company_name": "B", "status": "approved"},
            {"company_name": "C", "status": "approved"},
        ]
        result = client.get_leads(status="approved")
        assert len(result) == 2
        assert all(r["status"] == "approved" for r in result)

    def test_update_lead_status(self, client, mock_worksheets):
        ws = mock_worksheets["Leads"]
        cols = SHEET_SCHEMAS["Leads"]["columns"]
        ws.get_all_values.return_value = [
            cols,
            ["테스트건설"] + [""] * (len(cols) - 1),
        ]

        result = client.update_lead_status("테스트건설", "approved")
        assert result is True
        ws.update_cell.assert_called_once()
        # status 컬럼 인덱스 확인 (1-based: 10)
        ws.update_cell.assert_called_with(2, 10, "approved")

    def test_update_lead_status_invalid(self, client):
        with pytest.raises(ValueError, match="잘못된 status"):
            client.update_lead_status("테스트", "invalid_status")

    def test_update_lead_status_not_found(self, client, mock_worksheets):
        ws = mock_worksheets["Leads"]
        ws.get_all_values.return_value = [SHEET_SCHEMAS["Leads"]["columns"]]
        result = client.update_lead_status("없는업체", "approved")
        assert result is False


# ── Contacts CRUD ──

class TestContactsCRUD:
    def test_add_contact(self, client, mock_worksheets):
        ws = mock_worksheets["Contacts"]
        client.add_contact({
            "company_name": "테스트건설",
            "name": "홍길동",
            "title": "대표이사",
            "email": "hong@test.com",
        })
        ws.append_row.assert_called_once()
        row = ws.append_row.call_args[0][0]
        assert row[0] == "테스트건설"
        assert row[1] == "홍길동"

    def test_get_contacts_filtered(self, client, mock_worksheets):
        ws = mock_worksheets["Contacts"]
        ws.get_all_records.return_value = [
            {"company_name": "A", "name": "김"},
            {"company_name": "B", "name": "이"},
            {"company_name": "A", "name": "박"},
        ]
        result = client.get_contacts(company_name="A")
        assert len(result) == 2


# ── Outreach CRUD ──

class TestOutreachCRUD:
    def test_add_outreach(self, client, mock_worksheets):
        ws = mock_worksheets["Outreach"]
        client.add_outreach({
            "company_name": "테스트건설",
            "contact_email": "test@test.com",
            "subject": "협업 제안",
            "thread_id": "thread-001",
        })
        ws.append_row.assert_called_once()
        row = ws.append_row.call_args[0][0]
        assert row[5] == "sent"  # 기본 status

    def test_update_outreach_status(self, client, mock_worksheets):
        ws = mock_worksheets["Outreach"]
        cols = SHEET_SCHEMAS["Outreach"]["columns"]
        ws.get_all_values.return_value = [
            cols,
            ["테스트건설", "t@t.com", "2024-01-01", "제목", "내용", "sent", "thread-001"],
        ]
        result = client.update_outreach_status("thread-001", "replied")
        assert result is True
        ws.update_cell.assert_called_with(2, 6, "replied")


# ── Replies CRUD ──

class TestRepliesCRUD:
    def test_add_reply(self, client, mock_worksheets):
        ws = mock_worksheets["Replies"]
        client.add_reply({
            "thread_id": "thread-001",
            "company_name": "테스트건설",
            "subject": "Re: 협업 제안",
            "body": "관심 있습니다",
            "sentiment": "interested",
        })
        ws.append_row.assert_called_once()
        row = ws.append_row.call_args[0][0]
        assert row[7] == "FALSE"  # 기본 approved

    def test_get_pending_replies(self, client, mock_worksheets):
        ws = mock_worksheets["Replies"]
        ws.get_all_records.return_value = [
            {"thread_id": "t1", "draft": "초안1", "approved": "FALSE"},
            {"thread_id": "t2", "draft": "초안2", "approved": "TRUE"},
            {"thread_id": "t3", "draft": "", "approved": "FALSE"},  # draft 없음
        ]
        result = client.get_pending_replies()
        assert len(result) == 1
        assert result[0]["thread_id"] == "t1"

    def test_approve_reply(self, client, mock_worksheets):
        ws = mock_worksheets["Replies"]
        cols = SHEET_SCHEMAS["Replies"]["columns"]
        ws.get_all_values.return_value = [
            cols,
            ["thread-001", "테스트건설", "2024-01-01", "Re:", "본문", "interested", "초안", "FALSE", ""],
        ]
        result = client.approve_reply("thread-001")
        assert result is True
        ws.update_cell.assert_called_with(2, 8, "TRUE")  # approved 컬럼

    def test_update_reply_draft(self, client, mock_worksheets):
        ws = mock_worksheets["Replies"]
        cols = SHEET_SCHEMAS["Replies"]["columns"]
        ws.get_all_values.return_value = [
            cols,
            ["thread-001", "테스트건설", "", "", "", "", "", "FALSE", ""],
        ]
        result = client.update_reply_draft("thread-001", "새 초안 내용")
        assert result is True
        ws.update_cell.assert_called_with(2, 7, "새 초안 내용")

    def test_mark_reply_sent(self, client, mock_worksheets):
        ws = mock_worksheets["Replies"]
        cols = SHEET_SCHEMAS["Replies"]["columns"]
        ws.get_all_values.return_value = [
            cols,
            ["thread-001", "테스트건설", "", "", "", "", "초안", "TRUE", ""],
        ]
        result = client.mark_reply_sent("thread-001")
        assert result is True
        ws.update_cell.assert_called_once()


# ── main.py import 검증 ──

class TestMainImport:
    def test_main_module_importable(self):
        """main.py가 정상적으로 import 되는지 확인."""
        import main
        assert hasattr(main, "main")
        assert hasattr(main, "MODE_MAP")
        assert set(main.MODE_MAP.keys()) == {"setup", "source", "email", "check"}
