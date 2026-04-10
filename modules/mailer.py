"""
Module 3-B: Gmail API 기반 메일 발송
- OAuth2 인증으로 Gmail 연동
- 콜드메일 발송 (하루 50통 제한, 30초~1분 딜레이)
- Outreach 시트 기록
"""

import base64
import logging
import os
import random
import time
from datetime import datetime
from email.mime.text import MIMEText

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

logger = logging.getLogger(__name__)

GMAIL_SCOPES = [
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.modify",
]

DAILY_SEND_LIMIT = 50
SEND_DELAY_MIN = 30  # 초
SEND_DELAY_MAX = 60  # 초

SENDER_NAME = "Roboterior"


class GmailClient:
    """Gmail API 클라이언트."""

    def __init__(
        self,
        credentials_path: str = "credentials.json",
        token_path: str = "token.json",
    ):
        self.credentials_path = credentials_path
        self.token_path = token_path
        self._service = None

    def authenticate(self):
        """OAuth2 인증을 수행하고 Gmail 서비스를 초기화한다."""
        creds = None

        if os.path.exists(self.token_path):
            creds = Credentials.from_authorized_user_file(self.token_path, GMAIL_SCOPES)

        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                flow = InstalledAppFlow.from_client_secrets_file(
                    self.credentials_path, GMAIL_SCOPES,
                )
                creds = flow.run_local_server(port=0)

            with open(self.token_path, "w") as f:
                f.write(creds.to_json())

        self._service = build("gmail", "v1", credentials=creds)
        logger.info("Gmail 인증 완료")
        return self._service

    @property
    def service(self):
        if self._service is None:
            raise RuntimeError("authenticate()를 먼저 호출하세요.")
        return self._service

    def send_email(self, to: str, subject: str, body: str) -> dict:
        """
        이메일을 발송하고 결과를 반환한다.

        Returns:
            {"id": str, "threadId": str, "labelIds": list}
        """
        message = MIMEText(body, "plain", "utf-8")
        message["to"] = to
        message["subject"] = subject

        # 발신자 프로필에서 이메일 가져오기
        profile = self.service.users().getProfile(userId="me").execute()
        sender_email = profile.get("emailAddress", "")
        message["from"] = f"{SENDER_NAME} <{sender_email}>"

        raw = base64.urlsafe_b64encode(message.as_bytes()).decode("utf-8")

        result = self.service.users().messages().send(
            userId="me", body={"raw": raw},
        ).execute()

        logger.info("메일 발송: %s → %s (thread: %s)", subject, to, result.get("threadId"))
        return result

    def send_reply(self, thread_id: str, to: str, subject: str, body: str) -> dict:
        """기존 스레드에 답장을 발송한다."""
        message = MIMEText(body, "plain", "utf-8")
        message["to"] = to
        message["subject"] = subject if subject.startswith("Re:") else f"Re: {subject}"
        message["In-Reply-To"] = thread_id
        message["References"] = thread_id

        raw = base64.urlsafe_b64encode(message.as_bytes()).decode("utf-8")

        result = self.service.users().messages().send(
            userId="me", body={"raw": raw, "threadId": thread_id},
        ).execute()

        logger.info("답장 발송: %s (thread: %s)", to, thread_id)
        return result

    def get_thread_replies(self, thread_id: str) -> list[dict]:
        """스레드의 모든 메시지를 반환한다."""
        thread = self.service.users().threads().get(
            userId="me", id=thread_id, format="full",
        ).execute()
        return thread.get("messages", [])

    def search_messages(self, query: str, max_results: int = 50) -> list[dict]:
        """Gmail 검색 쿼리로 메시지를 검색한다."""
        results = self.service.users().messages().list(
            userId="me", q=query, maxResults=max_results,
        ).execute()
        return results.get("messages", [])

    def get_message(self, message_id: str) -> dict:
        """메시지 상세 정보를 반환한다."""
        return self.service.users().messages().get(
            userId="me", id=message_id, format="full",
        ).execute()


def _extract_body(message: dict) -> str:
    """Gmail 메시지에서 본문 텍스트를 추출한다."""
    payload = message.get("payload", {})

    # 단순 텍스트
    if payload.get("mimeType") == "text/plain":
        data = payload.get("body", {}).get("data", "")
        return base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")

    # multipart
    for part in payload.get("parts", []):
        if part.get("mimeType") == "text/plain":
            data = part.get("body", {}).get("data", "")
            return base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")

    return ""


def _extract_header(message: dict, header_name: str) -> str:
    """메시지 헤더에서 특정 값을 추출한다."""
    headers = message.get("payload", {}).get("headers", [])
    for h in headers:
        if h.get("name", "").lower() == header_name.lower():
            return h.get("value", "")
    return ""


# ══════════════════════════════════════════════
# 콜드메일 발송 파이프라인
# ══════════════════════════════════════════════

def run_cold_emails(sheets_client, gmail_client: GmailClient) -> dict:
    """
    approved 상태의 리드에게 콜드메일을 발송한다.

    Returns:
        {"sent": int, "skipped": int, "errors": int}
    """
    from modules.drafter import generate_cold_email

    leads = sheets_client.get_leads(status="approved")
    outreach_records = sheets_client.get_outreach()
    already_sent = {r["contact_email"] for r in outreach_records if r.get("contact_email")}

    # 이메일 있고 아직 발송 안 한 리드만 필터
    targets = [
        l for l in leads
        if l.get("email") and l["email"] not in already_sent
    ]

    if not targets:
        logger.info("발송 대상이 없습니다.")
        print("\n발송 대상이 없습니다. (approved + 이메일 있는 미발송 리드 0건)\n")
        return {"sent": 0, "skipped": 0, "errors": 0}

    # 하루 최대 제한
    targets = targets[:DAILY_SEND_LIMIT]
    logger.info("발송 대상: %d건 (일일 최대 %d건)", len(targets), DAILY_SEND_LIMIT)

    sent = 0
    skipped = 0
    errors = 0

    for i, lead in enumerate(targets, 1):
        company = lead["company_name"]
        email = lead["email"]

        try:
            # Claude로 초안 생성
            draft = generate_cold_email(lead)
            subject = draft["subject"]
            body = draft["body"]

            # Gmail로 발송
            result = gmail_client.send_email(to=email, subject=subject, body=body)
            thread_id = result.get("threadId", "")

            # Outreach 시트 기록
            sheets_client.add_outreach({
                "company_name": company,
                "contact_email": email,
                "subject": subject,
                "body_preview": body[:200],
                "thread_id": thread_id,
            })

            sent += 1
            logger.info("[%d/%d] 발송 완료: %s → %s", i, len(targets), company, email)

        except Exception as e:
            errors += 1
            logger.error("[%d/%d] 발송 실패: %s — %s", i, len(targets), company, e)

        # 스팸 방지 딜레이 (마지막 건 제외)
        if i < len(targets):
            delay = random.uniform(SEND_DELAY_MIN, SEND_DELAY_MAX)
            logger.debug("다음 발송까지 %.0f초 대기", delay)
            time.sleep(delay)

    summary = {"sent": sent, "skipped": skipped, "errors": errors}

    print(f"\n=== 콜드메일 발송 결과 ===")
    print(f"  발송 성공: {sent}건")
    print(f"  발송 실패: {errors}건")
    print(f"  대상 총: {len(targets)}건\n")

    return summary
