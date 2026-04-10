"""
Module 3-B + Module 4 테스트 — Gmail 발송 / 수신 감지 로직 검증
"""

import pytest
from unittest.mock import MagicMock, patch, mock_open
import base64
from modules.mailer import (
    GmailClient,
    _extract_body,
    _extract_header,
    run_cold_emails,
    DAILY_SEND_LIMIT,
)
from modules.listener import (
    run_reply_check,
    _send_approved_replies,
    _get_my_email,
)


# ══════════════════════════════════════════════
# Gmail 헬퍼 함수
# ══════════════════════════════════════════════

class TestExtractBody:
    def test_plain_text(self):
        body_text = "안녕하세요"
        encoded = base64.urlsafe_b64encode(body_text.encode("utf-8")).decode("utf-8")
        msg = {"payload": {"mimeType": "text/plain", "body": {"data": encoded}}}
        assert _extract_body(msg) == "안녕하세요"

    def test_multipart(self):
        body_text = "멀티파트 본문"
        encoded = base64.urlsafe_b64encode(body_text.encode("utf-8")).decode("utf-8")
        msg = {
            "payload": {
                "mimeType": "multipart/alternative",
                "parts": [
                    {"mimeType": "text/plain", "body": {"data": encoded}},
                    {"mimeType": "text/html", "body": {"data": "html_data"}},
                ],
            }
        }
        assert _extract_body(msg) == "멀티파트 본문"

    def test_no_body(self):
        msg = {"payload": {"mimeType": "text/html", "body": {}}}
        assert _extract_body(msg) == ""


class TestExtractHeader:
    def test_get_subject(self):
        msg = {"payload": {"headers": [
            {"name": "Subject", "value": "테스트 제목"},
            {"name": "From", "value": "sender@test.com"},
        ]}}
        assert _extract_header(msg, "Subject") == "테스트 제목"

    def test_case_insensitive(self):
        msg = {"payload": {"headers": [{"name": "from", "value": "a@b.com"}]}}
        assert _extract_header(msg, "From") == "a@b.com"

    def test_missing_header(self):
        msg = {"payload": {"headers": []}}
        assert _extract_header(msg, "Subject") == ""


# ══════════════════════════════════════════════
# 콜드메일 발송 파이프라인
# ══════════════════════════════════════════════

class TestRunColdEmails:
    def _make_sheets_client(self, leads, outreach=None):
        client = MagicMock()
        client.get_leads.return_value = leads
        client.get_outreach.return_value = outreach or []
        return client

    def _make_gmail_client(self):
        gmail = MagicMock(spec=GmailClient)
        gmail.send_email.return_value = {"id": "msg-1", "threadId": "thread-1"}
        return gmail

    @patch("modules.mailer.time.sleep")
    @patch("modules.drafter.generate_cold_email")
    def test_sends_emails(self, mock_draft, mock_sleep):
        mock_draft.return_value = {"subject": "제안", "body": "본문"}

        sheets = self._make_sheets_client([
            {"company_name": "A", "email": "a@test.com", "category": "", "scale_indicator": ""},
            {"company_name": "B", "email": "b@test.com", "category": "", "scale_indicator": ""},
        ])
        gmail = self._make_gmail_client()

        result = run_cold_emails(sheets, gmail)

        assert result["sent"] == 2
        assert gmail.send_email.call_count == 2
        assert sheets.add_outreach.call_count == 2

    @patch("modules.mailer.time.sleep")
    @patch("modules.drafter.generate_cold_email")
    def test_skips_already_sent(self, mock_draft, mock_sleep):
        mock_draft.return_value = {"subject": "제안", "body": "본문"}

        sheets = self._make_sheets_client(
            leads=[
                {"company_name": "A", "email": "a@test.com", "category": "", "scale_indicator": ""},
                {"company_name": "B", "email": "b@test.com", "category": "", "scale_indicator": ""},
            ],
            outreach=[{"contact_email": "a@test.com", "thread_id": "t1"}],
        )
        gmail = self._make_gmail_client()

        result = run_cold_emails(sheets, gmail)

        assert result["sent"] == 1  # A는 이미 발송됨
        assert gmail.send_email.call_count == 1

    @patch("modules.mailer.time.sleep")
    @patch("modules.drafter.generate_cold_email")
    def test_no_targets(self, mock_draft, mock_sleep):
        sheets = self._make_sheets_client([])
        gmail = self._make_gmail_client()

        result = run_cold_emails(sheets, gmail)

        assert result["sent"] == 0
        gmail.send_email.assert_not_called()
        mock_draft.assert_not_called()

    @patch("modules.mailer.time.sleep")
    @patch("modules.drafter.generate_cold_email")
    def test_skips_leads_without_email(self, mock_draft, mock_sleep):
        mock_draft.return_value = {"subject": "제안", "body": "본문"}

        sheets = self._make_sheets_client([
            {"company_name": "NoEmail", "email": "", "category": "", "scale_indicator": ""},
            {"company_name": "HasEmail", "email": "has@test.com", "category": "", "scale_indicator": ""},
        ])
        gmail = self._make_gmail_client()

        result = run_cold_emails(sheets, gmail)
        assert result["sent"] == 1

    @patch("modules.mailer.time.sleep")
    @patch("modules.drafter.generate_cold_email")
    def test_daily_limit(self, mock_draft, mock_sleep):
        mock_draft.return_value = {"subject": "제안", "body": "본문"}

        # 60개 리드 생성 (제한: 50)
        leads = [
            {"company_name": f"Co{i}", "email": f"co{i}@test.com", "category": "", "scale_indicator": ""}
            for i in range(60)
        ]
        sheets = self._make_sheets_client(leads)
        gmail = self._make_gmail_client()

        result = run_cold_emails(sheets, gmail)
        assert result["sent"] == DAILY_SEND_LIMIT

    @patch("modules.mailer.time.sleep")
    @patch("modules.drafter.generate_cold_email")
    def test_handles_send_error(self, mock_draft, mock_sleep):
        mock_draft.return_value = {"subject": "제안", "body": "본문"}

        sheets = self._make_sheets_client([
            {"company_name": "A", "email": "a@test.com", "category": "", "scale_indicator": ""},
        ])
        gmail = self._make_gmail_client()
        gmail.send_email.side_effect = Exception("SMTP error")

        result = run_cold_emails(sheets, gmail)
        assert result["errors"] == 1
        assert result["sent"] == 0

    @patch("modules.mailer.time.sleep")
    @patch("modules.drafter.generate_cold_email")
    def test_records_outreach(self, mock_draft, mock_sleep):
        mock_draft.return_value = {"subject": "협업 제안", "body": "안녕하세요 본문입니다 " * 50}

        sheets = self._make_sheets_client([
            {"company_name": "TestCo", "email": "test@co.kr", "category": "인테리어", "scale_indicator": ""},
        ])
        gmail = self._make_gmail_client()
        gmail.send_email.return_value = {"threadId": "thread-abc"}

        run_cold_emails(sheets, gmail)

        sheets.add_outreach.assert_called_once()
        call_data = sheets.add_outreach.call_args[0][0]
        assert call_data["company_name"] == "TestCo"
        assert call_data["contact_email"] == "test@co.kr"
        assert call_data["thread_id"] == "thread-abc"
        assert len(call_data["body_preview"]) <= 200


# ══════════════════════════════════════════════
# 수신 감지 (listener)
# ══════════════════════════════════════════════

class TestRunReplyCheck:
    def _make_sheets_client(self, outreach, replies=None):
        client = MagicMock()
        client.get_outreach.return_value = outreach
        client.get_replies.return_value = replies or []
        return client

    def _make_gmail_client(self, my_email="me@robot.com"):
        gmail = MagicMock(spec=GmailClient)
        gmail.service.users.return_value.getProfile.return_value.execute.return_value = {
            "emailAddress": my_email,
        }
        return gmail

    @patch("modules.listener._send_approved_replies", return_value=0)
    @patch("modules.drafter.generate_reply_draft")
    @patch("modules.drafter.classify_sentiment")
    def test_detects_new_reply(self, mock_sentiment, mock_draft, mock_auto_send):
        mock_sentiment.return_value = "interested"
        mock_draft.return_value = {"subject": "Re: 답장", "body": "감사합니다"}

        body_encoded = "관심 있습니다"
        import base64
        encoded = base64.urlsafe_b64encode(body_encoded.encode("utf-8")).decode("utf-8")

        sheets = self._make_sheets_client([
            {"thread_id": "t1", "company_name": "TestCo", "contact_email": "test@co.kr"},
        ])
        gmail = self._make_gmail_client()
        gmail.get_thread_replies.return_value = [
            # 내가 보낸 메시지
            {"payload": {"headers": [{"name": "From", "value": "me@robot.com"}]}},
            # 상대방 답장
            {
                "payload": {
                    "mimeType": "text/plain",
                    "body": {"data": encoded},
                    "headers": [
                        {"name": "From", "value": "test@co.kr"},
                        {"name": "Subject", "value": "Re: 협업 제안"},
                    ],
                }
            },
        ]

        result = run_reply_check(sheets, gmail)

        assert result["new_replies"] == 1
        assert result["drafts_generated"] == 1
        sheets.add_reply.assert_called_once()
        sheets.update_outreach_status.assert_called_with("t1", "replied")

    @patch("modules.listener._send_approved_replies", return_value=0)
    def test_no_replies(self, mock_auto_send):
        sheets = self._make_sheets_client([
            {"thread_id": "t1", "company_name": "A", "contact_email": "a@co.kr"},
        ])
        gmail = self._make_gmail_client()
        gmail.get_thread_replies.return_value = [
            {"payload": {"headers": [{"name": "From", "value": "me@robot.com"}]}},
        ]

        result = run_reply_check(sheets, gmail)
        assert result["new_replies"] == 0

    @patch("modules.listener._send_approved_replies", return_value=0)
    def test_skips_already_recorded(self, mock_auto_send):
        """이미 기록된 thread_id는 스킵."""
        import base64
        encoded = base64.urlsafe_b64encode("답장".encode("utf-8")).decode("utf-8")

        sheets = self._make_sheets_client(
            outreach=[{"thread_id": "t1", "company_name": "A"}],
            replies=[{"thread_id": "t1"}],  # 이미 기록됨
        )
        gmail = self._make_gmail_client()
        gmail.get_thread_replies.return_value = [
            {"payload": {"headers": [{"name": "From", "value": "me@robot.com"}]}},
            {"payload": {
                "mimeType": "text/plain",
                "body": {"data": encoded},
                "headers": [{"name": "From", "value": "other@co.kr"}],
            }},
        ]

        result = run_reply_check(sheets, gmail)
        assert result["new_replies"] == 0

    @patch("modules.listener._send_approved_replies", return_value=0)
    def test_no_outreach_threads(self, mock_auto_send):
        sheets = self._make_sheets_client([])
        gmail = self._make_gmail_client()

        result = run_reply_check(sheets, gmail)
        assert result["new_replies"] == 0
        gmail.get_thread_replies.assert_not_called()


class TestSendApprovedReplies:
    def test_sends_approved_reply(self):
        sheets = MagicMock()
        sheets.get_replies.return_value = [
            {"thread_id": "t1", "company_name": "A", "draft": "제목: Re: test\n\n답장 본문", "approved": "TRUE", "replied_at": ""},
        ]
        sheets.get_outreach.return_value = [
            {"thread_id": "t1", "contact_email": "a@co.kr"},
        ]

        gmail = MagicMock(spec=GmailClient)
        gmail.send_reply.return_value = {"id": "m1"}

        count = _send_approved_replies(sheets, gmail)
        assert count == 1
        gmail.send_reply.assert_called_once()
        sheets.mark_reply_sent.assert_called_with("t1")

    def test_skips_already_sent(self):
        sheets = MagicMock()
        sheets.get_replies.return_value = [
            {"thread_id": "t1", "draft": "초안", "approved": "TRUE", "replied_at": "2024-01-01 10:00"},
        ]

        gmail = MagicMock(spec=GmailClient)
        count = _send_approved_replies(sheets, gmail)
        assert count == 0
        gmail.send_reply.assert_not_called()


class TestGetMyEmail:
    def test_returns_email(self):
        gmail = MagicMock(spec=GmailClient)
        gmail.service.users.return_value.getProfile.return_value.execute.return_value = {
            "emailAddress": "test@gmail.com",
        }
        assert _get_my_email(gmail) == "test@gmail.com"

    def test_returns_empty_on_error(self):
        gmail = MagicMock(spec=GmailClient)
        gmail.service.users.return_value.getProfile.side_effect = Exception("error")
        assert _get_my_email(gmail) == ""
