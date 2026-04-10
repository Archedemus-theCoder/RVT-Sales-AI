"""
Module 3-A: Claude API 기반 메일 초안 생성기
- 콜드메일 초안 작성 (B2B 파트너십 제안)
- 답장 초안 작성 (감정 분류 기반)
"""

import logging
import os

import anthropic

logger = logging.getLogger(__name__)

COLD_EMAIL_PROMPT = """\
회사: Roboterior (스마트 모듈러 가구 - Ceily 전동 리프트 침대, Wally 슬라이딩 옷장)
수신자 업체: {company_name} ({category})
규모지표: {scale_indicator}

위 업체에 B2B 파트너십/납품 제안 콜드메일을 작성해줘.
- 분량: 3~4문단
- 톤: 정중하되 간결하게
- 포함 내용: 제품 소개, 협업 제안, CTA (미팅 요청)
- 언어: 한국어
- 제목도 함께 작성

다음 형식으로 응답해줘:
제목: [메일 제목]

[메일 본문]
"""

REPLY_DRAFT_PROMPT = """\
당신은 Roboterior(스마트 모듈러 가구 회사)의 영업 담당자입니다.
아래는 콜드메일에 대한 수신자의 답장입니다.

수신자 업체: {company_name}
감정 분류: {sentiment}
원본 답장:
{body}

위 답장에 대한 적절한 회신을 작성해주세요.
- 톤: 정중하고 프로페셔널
- 분량: 2~3문단
- interested → 미팅 일정 조율 제안
- question → 질문에 성실히 답변 + 추가 자료 제공 제안
- neutral → 관심 유도 + 추가 정보 제안
- not_interested → 정중한 감사 + 향후 기회 열어두기
- 언어: 한국어

다음 형식으로 응답해줘:
제목: [메일 제목]

[메일 본문]
"""

SENTIMENT_PROMPT = """\
아래 이메일 내용의 감정을 분류해줘.
반드시 다음 중 하나만 답해줘: interested / neutral / not_interested / question

이메일 내용:
{body}

감정:"""


def _get_client() -> anthropic.Anthropic:
    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY가 .env에 설정되지 않았습니다.")
    return anthropic.Anthropic(api_key=api_key)


def generate_cold_email(lead: dict) -> dict:
    """
    리드 정보를 기반으로 콜드메일 초안을 생성한다.

    Args:
        lead: company_name, category, scale_indicator 키를 포함하는 dict

    Returns:
        {"subject": str, "body": str}
    """
    client = _get_client()

    prompt = COLD_EMAIL_PROMPT.format(
        company_name=lead.get("company_name", ""),
        category=lead.get("category", ""),
        scale_indicator=lead.get("scale_indicator", ""),
    )

    message = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=1024,
        messages=[{"role": "user", "content": prompt}],
    )

    text = message.content[0].text
    subject, body = _parse_email_response(text)

    logger.info("콜드메일 초안 생성: %s → 제목: %s", lead.get("company_name"), subject)
    return {"subject": subject, "body": body}


def classify_sentiment(body: str) -> str:
    """
    이메일 본문의 감정을 분류한다.

    Returns:
        "interested" | "neutral" | "not_interested" | "question"
    """
    client = _get_client()

    prompt = SENTIMENT_PROMPT.format(body=body)

    message = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=50,
        messages=[{"role": "user", "content": prompt}],
    )

    raw = message.content[0].text.strip().lower()

    # 긴 것부터 매칭 (not_interested가 interested보다 먼저 체크되어야 함)
    valid = ["not_interested", "interested", "question", "neutral"]
    for v in valid:
        if v in raw:
            return v

    logger.warning("감정 분류 실패 (기본값 neutral): %s", raw)
    return "neutral"


def generate_reply_draft(company_name: str, sentiment: str, body: str) -> dict:
    """
    수신 메일에 대한 답장 초안을 생성한다.

    Returns:
        {"subject": str, "body": str}
    """
    client = _get_client()

    prompt = REPLY_DRAFT_PROMPT.format(
        company_name=company_name,
        sentiment=sentiment,
        body=body,
    )

    message = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=1024,
        messages=[{"role": "user", "content": prompt}],
    )

    text = message.content[0].text
    subject, reply_body = _parse_email_response(text)

    logger.info("답장 초안 생성: %s (감정: %s)", company_name, sentiment)
    return {"subject": subject, "body": reply_body}


def _parse_email_response(text: str) -> tuple[str, str]:
    """Claude 응답에서 제목과 본문을 분리한다."""
    lines = text.strip().split("\n")

    subject = ""
    body_start = 0

    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("제목:") or stripped.startswith("Subject:"):
            subject = stripped.split(":", 1)[1].strip()
            body_start = i + 1
            break

    # 본문: 제목 다음 줄부터 (앞 빈줄 제거)
    body_lines = lines[body_start:]
    while body_lines and not body_lines[0].strip():
        body_lines.pop(0)

    body = "\n".join(body_lines).strip()

    if not subject:
        subject = "Roboterior B2B 파트너십 제안"

    return subject, body
