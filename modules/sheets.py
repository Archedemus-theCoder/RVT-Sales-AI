"""
Module 1: Google Sheets CRM 연동
- Google Sheets API 연동 (gspread)
- Leads / Contacts / Outreach / Replies 시트 자동 생성
- 각 시트별 CRUD 헬퍼 함수 제공
"""

import os
import logging
from datetime import datetime

import gspread
from google.oauth2.service_account import Credentials

logger = logging.getLogger(__name__)

# --- 시트 스키마 정의 ---

SHEET_SCHEMAS = {
    "Leads": {
        "columns": [
            "company_name", "category", "address", "phone", "website",
            "email", "scale_indicator", "source", "sourced_at", "status",
        ],
        "status_values": ["raw", "reviewed", "approved", "rejected"],
    },
    "Contacts": {
        "columns": [
            "company_name", "name", "title", "email", "phone",
            "linkedin", "notes",
        ],
    },
    "Outreach": {
        "columns": [
            "company_name", "contact_email", "sent_at", "subject",
            "body_preview", "status", "thread_id",
        ],
        "status_values": ["sent", "opened", "replied", "bounced"],
    },
    "Replies": {
        "columns": [
            "thread_id", "company_name", "received_at", "subject",
            "body", "sentiment", "draft", "approved", "replied_at",
        ],
        "sentiment_values": ["interested", "neutral", "not_interested", "question"],
    },
}

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]


class SheetsClient:
    """Google Sheets CRM 클라이언트."""

    def __init__(self, credentials_path: str = "credentials.json", spreadsheet_id: str | None = None):
        self.credentials_path = credentials_path
        self.spreadsheet_id = spreadsheet_id or os.getenv("GOOGLE_SHEETS_ID")
        self._client: gspread.Client | None = None
        self._spreadsheet: gspread.Spreadsheet | None = None

    # ── 인증 / 연결 ──

    def connect(self) -> gspread.Spreadsheet:
        """Google Sheets에 연결하고 스프레드시트 객체를 반환한다."""
        creds = Credentials.from_service_account_file(self.credentials_path, scopes=SCOPES)
        self._client = gspread.authorize(creds)

        if self.spreadsheet_id:
            self._spreadsheet = self._client.open_by_key(self.spreadsheet_id)
            logger.info("기존 스프레드시트 연결: %s", self._spreadsheet.title)
        else:
            self._spreadsheet = self._client.create("Roboterior Sales CRM")
            self.spreadsheet_id = self._spreadsheet.id
            logger.info("새 스프레드시트 생성: %s (ID: %s)", self._spreadsheet.title, self.spreadsheet_id)
            print(f"\n[INFO] 새 스프레드시트가 생성되었습니다.")
            print(f"  ID: {self.spreadsheet_id}")
            print(f"  .env 파일의 GOOGLE_SHEETS_ID에 위 ID를 설정하세요.\n")

        return self._spreadsheet

    @property
    def spreadsheet(self) -> gspread.Spreadsheet:
        if self._spreadsheet is None:
            raise RuntimeError("connect()를 먼저 호출하세요.")
        return self._spreadsheet

    # ── 시트 초기화 ──

    def init_sheets(self) -> dict[str, gspread.Worksheet]:
        """SHEET_SCHEMAS에 정의된 모든 시트를 생성하고 헤더를 설정한다."""
        existing = {ws.title: ws for ws in self.spreadsheet.worksheets()}
        worksheets: dict[str, gspread.Worksheet] = {}

        for sheet_name, schema in SHEET_SCHEMAS.items():
            columns = schema["columns"]

            if sheet_name in existing:
                ws = existing[sheet_name]
                header = ws.row_values(1)
                if header != columns:
                    ws.update([columns], "A1")
                    logger.info("[%s] 헤더 업데이트 완료", sheet_name)
                else:
                    logger.info("[%s] 이미 존재 — 스킵", sheet_name)
            else:
                ws = self.spreadsheet.add_worksheet(
                    title=sheet_name, rows=1000, cols=len(columns),
                )
                ws.update([columns], "A1")
                # 헤더 행 서식: 볼드 + 고정
                ws.format("1:1", {"textFormat": {"bold": True}})
                ws.freeze(rows=1)
                logger.info("[%s] 시트 생성 완료 (컬럼 %d개)", sheet_name, len(columns))

            worksheets[sheet_name] = ws

        # 기본 Sheet1 제거 (빈 시트가 남아있는 경우)
        for ws in self.spreadsheet.worksheets():
            if ws.title == "Sheet1" and ws.title not in SHEET_SCHEMAS:
                try:
                    self.spreadsheet.del_worksheet(ws)
                    logger.info("기본 Sheet1 제거")
                except gspread.exceptions.APIError:
                    pass

        return worksheets

    # ── 공통 헬퍼 ──

    def _get_worksheet(self, sheet_name: str) -> gspread.Worksheet:
        try:
            return self.spreadsheet.worksheet(sheet_name)
        except gspread.WorksheetNotFound:
            raise ValueError(f"시트 '{sheet_name}'이 존재하지 않습니다. init_sheets()를 먼저 실행하세요.")

    def _get_columns(self, sheet_name: str) -> list[str]:
        return SHEET_SCHEMAS[sheet_name]["columns"]

    # ── Leads CRUD ──

    def add_lead(self, data: dict) -> int:
        """Leads 시트에 새 항목을 추가한다. 중복 company_name은 스킵. 추가된 행 번호를 반환."""
        ws = self._get_worksheet("Leads")
        columns = self._get_columns("Leads")

        company = data.get("company_name", "")
        if company and self._find_row_by_value(ws, "company_name", company, columns):
            logger.debug("중복 리드 스킵: %s", company)
            return 0

        data.setdefault("sourced_at", datetime.now().strftime("%Y-%m-%d %H:%M"))
        data.setdefault("status", "raw")
        row = [str(data.get(col, "")) for col in columns]
        ws.append_row(row, value_input_option="USER_ENTERED")
        logger.info("리드 추가: %s", company)
        return len(ws.get_all_values())

    def add_leads_batch(self, leads: list[dict]) -> dict:
        """여러 리드를 일괄 추가한다. 중복은 스킵."""
        ws = self._get_worksheet("Leads")
        columns = self._get_columns("Leads")

        existing_names = set()
        all_values = ws.get_all_values()
        if len(all_values) > 1:
            name_idx = columns.index("company_name")
            existing_names = {row[name_idx] for row in all_values[1:] if row[name_idx]}

        added = 0
        skipped = 0
        rows_to_add = []

        for data in leads:
            company = data.get("company_name", "")
            if not company or company in existing_names:
                skipped += 1
                continue

            data.setdefault("sourced_at", datetime.now().strftime("%Y-%m-%d %H:%M"))
            data.setdefault("status", "raw")
            row = [str(data.get(col, "")) for col in columns]
            rows_to_add.append(row)
            existing_names.add(company)
            added += 1

        if rows_to_add:
            ws.append_rows(rows_to_add, value_input_option="USER_ENTERED")

        result = {"added": added, "skipped": skipped, "total": len(all_values) - 1 + added}
        logger.info("리드 일괄 추가: %d건 추가, %d건 스킵", added, skipped)
        return result

    def get_leads(self, status: str | None = None) -> list[dict]:
        """Leads 시트의 모든 항목을 딕셔너리 리스트로 반환한다."""
        ws = self._get_worksheet("Leads")
        records = ws.get_all_records()
        if status:
            records = [r for r in records if r.get("status") == status]
        return records

    def update_lead_status(self, company_name: str, new_status: str) -> bool:
        """리드의 status를 업데이트한다."""
        valid = SHEET_SCHEMAS["Leads"]["status_values"]
        if new_status not in valid:
            raise ValueError(f"잘못된 status: {new_status}. 허용값: {valid}")

        ws = self._get_worksheet("Leads")
        columns = self._get_columns("Leads")
        row_num = self._find_row_by_value(ws, "company_name", company_name, columns)
        if not row_num:
            return False

        status_col = columns.index("status") + 1
        ws.update_cell(row_num, status_col, new_status)
        logger.info("리드 상태 변경: %s → %s", company_name, new_status)
        return True

    # ── Contacts CRUD ──

    def add_contact(self, data: dict) -> int:
        ws = self._get_worksheet("Contacts")
        columns = self._get_columns("Contacts")
        row = [str(data.get(col, "")) for col in columns]
        ws.append_row(row, value_input_option="USER_ENTERED")
        logger.info("연락처 추가: %s (%s)", data.get("name"), data.get("company_name"))
        return len(ws.get_all_values())

    def get_contacts(self, company_name: str | None = None) -> list[dict]:
        ws = self._get_worksheet("Contacts")
        records = ws.get_all_records()
        if company_name:
            records = [r for r in records if r.get("company_name") == company_name]
        return records

    # ── Outreach CRUD ──

    def add_outreach(self, data: dict) -> int:
        ws = self._get_worksheet("Outreach")
        columns = self._get_columns("Outreach")
        data.setdefault("sent_at", datetime.now().strftime("%Y-%m-%d %H:%M"))
        data.setdefault("status", "sent")
        row = [str(data.get(col, "")) for col in columns]
        ws.append_row(row, value_input_option="USER_ENTERED")
        logger.info("발송 기록: %s → %s", data.get("company_name"), data.get("contact_email"))
        return len(ws.get_all_values())

    def get_outreach(self, status: str | None = None) -> list[dict]:
        ws = self._get_worksheet("Outreach")
        records = ws.get_all_records()
        if status:
            records = [r for r in records if r.get("status") == status]
        return records

    def update_outreach_status(self, thread_id: str, new_status: str) -> bool:
        valid = SHEET_SCHEMAS["Outreach"]["status_values"]
        if new_status not in valid:
            raise ValueError(f"잘못된 status: {new_status}. 허용값: {valid}")

        ws = self._get_worksheet("Outreach")
        columns = self._get_columns("Outreach")
        row_num = self._find_row_by_value(ws, "thread_id", thread_id, columns)
        if not row_num:
            return False

        status_col = columns.index("status") + 1
        ws.update_cell(row_num, status_col, new_status)
        return True

    # ── Replies CRUD ──

    def add_reply(self, data: dict) -> int:
        ws = self._get_worksheet("Replies")
        columns = self._get_columns("Replies")
        data.setdefault("received_at", datetime.now().strftime("%Y-%m-%d %H:%M"))
        data.setdefault("approved", "FALSE")
        row = [str(data.get(col, "")) for col in columns]
        ws.append_row(row, value_input_option="USER_ENTERED")
        logger.info("수신 메일 기록: %s (thread: %s)", data.get("company_name"), data.get("thread_id"))
        return len(ws.get_all_values())

    def get_replies(self, approved_only: bool = False) -> list[dict]:
        ws = self._get_worksheet("Replies")
        records = ws.get_all_records()
        if approved_only:
            records = [r for r in records if str(r.get("approved")).upper() == "TRUE"]
        return records

    def get_pending_replies(self) -> list[dict]:
        """approved=FALSE이고 draft가 있는 항목 (승인 대기 중)."""
        ws = self._get_worksheet("Replies")
        records = ws.get_all_records()
        return [
            r for r in records
            if str(r.get("approved")).upper() != "TRUE" and r.get("draft")
        ]

    def approve_reply(self, thread_id: str) -> bool:
        ws = self._get_worksheet("Replies")
        columns = self._get_columns("Replies")
        row_num = self._find_row_by_value(ws, "thread_id", thread_id, columns)
        if not row_num:
            return False

        approved_col = columns.index("approved") + 1
        ws.update_cell(row_num, approved_col, "TRUE")
        logger.info("답장 승인: thread %s", thread_id)
        return True

    def update_reply_draft(self, thread_id: str, draft: str) -> bool:
        ws = self._get_worksheet("Replies")
        columns = self._get_columns("Replies")
        row_num = self._find_row_by_value(ws, "thread_id", thread_id, columns)
        if not row_num:
            return False

        draft_col = columns.index("draft") + 1
        ws.update_cell(row_num, draft_col, draft)
        return True

    def mark_reply_sent(self, thread_id: str) -> bool:
        ws = self._get_worksheet("Replies")
        columns = self._get_columns("Replies")
        row_num = self._find_row_by_value(ws, "thread_id", thread_id, columns)
        if not row_num:
            return False

        replied_at_col = columns.index("replied_at") + 1
        ws.update_cell(row_num, replied_at_col, datetime.now().strftime("%Y-%m-%d %H:%M"))
        return True

    # ── 내부 유틸 ──

    def _find_row_by_value(
        self, ws: gspread.Worksheet, col_name: str, value: str, columns: list[str],
    ) -> int | None:
        """특정 컬럼에서 값을 찾아 행 번호(1-based)를 반환한다."""
        col_idx = columns.index(col_name)
        all_values = ws.get_all_values()
        for i, row in enumerate(all_values[1:], start=2):  # 헤더 스킵
            if len(row) > col_idx and row[col_idx] == value:
                return i
        return None


# ── CLI 진입점 ──

def setup_sheets():
    """시트 초기화를 실행하고 결과를 출력한다."""
    from dotenv import load_dotenv
    load_dotenv()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

    client = SheetsClient()
    client.connect()
    worksheets = client.init_sheets()

    print("\n=== Roboterior Sales CRM 시트 초기화 완료 ===")
    print(f"스프레드시트 ID: {client.spreadsheet_id}")
    print(f"생성된 시트:")
    for name, ws in worksheets.items():
        cols = SHEET_SCHEMAS[name]["columns"]
        print(f"  [{name}] 컬럼 {len(cols)}개: {', '.join(cols)}")
    print()

    return client


if __name__ == "__main__":
    setup_sheets()
