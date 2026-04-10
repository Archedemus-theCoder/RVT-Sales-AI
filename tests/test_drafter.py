"""
Module 3-A 테스트 — Claude API 드래프터 로직 검증
"""

import pytest
from unittest.mock import MagicMock, patch
from modules.drafter import (
    _parse_email_response,
    generate_cold_email,
    classify_sentiment,
    generate_reply_draft,
    COLD_EMAIL_PROMPT,
    REPLY_DRAFT_PROMPT,
    SENTIMENT_PROMPT,
)


# ══════════════════════════════════════════════
# _parse_email_response
# ══════════════════════════════════════════════

class TestParseEmailResponse:
    def test_normal_format(self):
        text = "제목: 테스트 제목\n\n안녕하세요.\n본문입니다."
        subject, body = _parse_email_response(text)
        assert subject == "테스트 제목"
        assert body == "안녕하세요.\n본문입니다."

    def test_subject_with_extra_spaces(self):
        text = "제목:   공백 많은 제목   \n\n본문"
        subject, body = _parse_email_response(text)
        assert subject == "공백 많은 제목"

    def test_english_subject_format(self):
        text = "Subject: English Title\n\nBody here."
        subject, body = _parse_email_response(text)
        assert subject == "English Title"
        assert body == "Body here."

    def test_no_subject_line(self):
        text = "이건 제목이 없는 응답입니다.\n두 번째 줄."
        subject, body = _parse_email_response(text)
        assert subject == "Roboterior B2B 파트너십 제안"  # 기본값
        assert "이건 제목이 없는 응답입니다" in body

    def test_multiple_newlines_after_subject(self):
        text = "제목: 제목\n\n\n\n본문 시작"
        subject, body = _parse_email_response(text)
        assert subject == "제목"
        assert body == "본문 시작"


# ══════════════════════════════════════════════
# 프롬프트 템플릿 검증
# ══════════════════════════════════════════════

class TestPromptTemplates:
    def test_cold_email_prompt_has_placeholders(self):
        assert "{company_name}" in COLD_EMAIL_PROMPT
        assert "{category}" in COLD_EMAIL_PROMPT
        assert "{scale_indicator}" in COLD_EMAIL_PROMPT

    def test_cold_email_prompt_format(self):
        result = COLD_EMAIL_PROMPT.format(
            company_name="테스트건설",
            category="건설시행사",
            scale_indicator="1,000,000",
        )
        assert "테스트건설" in result
        assert "Roboterior" in result
        assert "Ceily" in result
        assert "Wally" in result

    def test_reply_draft_prompt_has_placeholders(self):
        assert "{company_name}" in REPLY_DRAFT_PROMPT
        assert "{sentiment}" in REPLY_DRAFT_PROMPT
        assert "{body}" in REPLY_DRAFT_PROMPT

    def test_sentiment_prompt_has_placeholder(self):
        assert "{body}" in SENTIMENT_PROMPT
        assert "interested" in SENTIMENT_PROMPT
        assert "not_interested" in SENTIMENT_PROMPT


# ══════════════════════════════════════════════
# Claude API 호출 (mock)
# ══════════════════════════════════════════════

class TestGenerateColdEmail:
    @patch("modules.drafter._get_client")
    def test_returns_subject_and_body(self, mock_get_client):
        mock_msg = MagicMock()
        mock_msg.content = [MagicMock(text="제목: B2B 제안\n\n안녕하세요. 본문입니다.")]

        mock_client = MagicMock()
        mock_client.messages.create.return_value = mock_msg
        mock_get_client.return_value = mock_client

        result = generate_cold_email({
            "company_name": "테스트건설",
            "category": "건설시행사",
            "scale_indicator": "1,000,000",
        })

        assert result["subject"] == "B2B 제안"
        assert "안녕하세요" in result["body"]
        mock_client.messages.create.assert_called_once()

    @patch("modules.drafter._get_client")
    def test_uses_correct_model(self, mock_get_client):
        mock_msg = MagicMock()
        mock_msg.content = [MagicMock(text="제목: 제목\n\n본문")]

        mock_client = MagicMock()
        mock_client.messages.create.return_value = mock_msg
        mock_get_client.return_value = mock_client

        generate_cold_email({"company_name": "A"})

        call_kwargs = mock_client.messages.create.call_args[1]
        assert "claude" in call_kwargs["model"]


class TestClassifySentiment:
    @patch("modules.drafter._get_client")
    def test_interested(self, mock_get_client):
        mock_msg = MagicMock()
        mock_msg.content = [MagicMock(text="interested")]
        mock_client = MagicMock()
        mock_client.messages.create.return_value = mock_msg
        mock_get_client.return_value = mock_client

        result = classify_sentiment("관심 있습니다")
        assert result == "interested"

    @patch("modules.drafter._get_client")
    def test_not_interested(self, mock_get_client):
        mock_msg = MagicMock()
        mock_msg.content = [MagicMock(text="not_interested")]
        mock_client = MagicMock()
        mock_client.messages.create.return_value = mock_msg
        mock_get_client.return_value = mock_client

        result = classify_sentiment("관심 없습니다")
        assert result == "not_interested"

    @patch("modules.drafter._get_client")
    def test_question(self, mock_get_client):
        mock_msg = MagicMock()
        mock_msg.content = [MagicMock(text="question")]
        mock_client = MagicMock()
        mock_client.messages.create.return_value = mock_msg
        mock_get_client.return_value = mock_client

        result = classify_sentiment("가격이 궁금합니다")
        assert result == "question"

    @patch("modules.drafter._get_client")
    def test_fallback_to_neutral(self, mock_get_client):
        mock_msg = MagicMock()
        mock_msg.content = [MagicMock(text="알 수 없는 답변")]
        mock_client = MagicMock()
        mock_client.messages.create.return_value = mock_msg
        mock_get_client.return_value = mock_client

        result = classify_sentiment("모호한 답장")
        assert result == "neutral"


class TestGenerateReplyDraft:
    @patch("modules.drafter._get_client")
    def test_returns_subject_and_body(self, mock_get_client):
        mock_msg = MagicMock()
        mock_msg.content = [MagicMock(text="제목: Re: 답장\n\n감사합니다.")]

        mock_client = MagicMock()
        mock_client.messages.create.return_value = mock_msg
        mock_get_client.return_value = mock_client

        result = generate_reply_draft("테스트건설", "interested", "관심 있습니다")

        assert result["subject"] == "Re: 답장"
        assert "감사합니다" in result["body"]
