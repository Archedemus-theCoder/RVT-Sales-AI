"""
Module 4: 수신 감지 + 반자동 응답
- Outreach thread_id 기반으로 새 답장 감지
- Claude API로 감정 분류 + 답장 초안 생성
- Replies 시트에 기록, approved=TRUE 시 자동 발송
"""

import logging
from datetime import datetime

from modules.mailer import GmailClient, _extract_body, _extract_header

logger = logging.getLogger(__name__)


def run_reply_check(sheets_client, gmail_client: GmailClient) -> dict:
    """
    발송된 메일의 스레드를 확인하여 새 답장을 감지하고 처리한다.

    Returns:
        {"new_replies": int, "drafts_generated": int, "auto_sent": int}
    """
    from modules.drafter import classify_sentiment, generate_reply_draft

    summary = {"new_replies": 0, "drafts_generated": 0, "auto_sent": 0}

    # 발송 이력에서 thread_id 가져오기
    outreach_records = sheets_client.get_outreach()
    threads = {
        r["thread_id"]: r
        for r in outreach_records
        if r.get("thread_id")
    }

    if not threads:
        logger.info("확인할 스레드가 없습니다.")
        return summary

    # 이미 기록된 답장의 thread_id
    existing_replies = sheets_client.get_replies()
    existing_thread_ids = {r["thread_id"] for r in existing_replies if r.get("thread_id")}

    logger.info("스레드 %d개 확인 중...", len(threads))

    for thread_id, outreach in threads.items():
        try:
            messages = gmail_client.get_thread_replies(thread_id)
        except Exception as e:
            logger.warning("스레드 조회 실패 (%s): %s", thread_id, e)
            continue

        # 첫 번째 메시지(내가 보낸 것) 이후의 답장만 확인
        if len(messages) <= 1:
            continue

        # 마지막 메시지가 답장인지 확인
        last_msg = messages[-1]
        from_header = _extract_header(last_msg, "From")

        # 내가 보낸 메시지면 스킵 (답장이 아님)
        profile_email = _get_my_email(gmail_client)
        if profile_email and profile_email in from_header:
            continue

        # 이미 기록된 스레드면 스킵
        if thread_id in existing_thread_ids:
            continue

        # 새 답장 발견
        body = _extract_body(last_msg)
        subject = _extract_header(last_msg, "Subject")
        company_name = outreach.get("company_name", "")

        logger.info("새 답장 감지: %s (thread: %s)", company_name, thread_id)
        summary["new_replies"] += 1

        # 감정 분류
        sentiment = classify_sentiment(body)
        logger.info("감정 분류: %s → %s", company_name, sentiment)

        # Outreach 상태 업데이트
        sheets_client.update_outreach_status(thread_id, "replied")

        # 답장 초안 생성
        draft_result = generate_reply_draft(company_name, sentiment, body)
        draft_text = f"제목: {draft_result['subject']}\n\n{draft_result['body']}"
        summary["drafts_generated"] += 1

        # Replies 시트에 기록
        sheets_client.add_reply({
            "thread_id": thread_id,
            "company_name": company_name,
            "subject": subject,
            "body": body[:500],  # 본문 미리보기 (500자)
            "sentiment": sentiment,
            "draft": draft_text,
        })

        logger.info("초안 저장 완료: %s", company_name)

    # 승인된 답장 자동 발송
    auto_sent = _send_approved_replies(sheets_client, gmail_client)
    summary["auto_sent"] = auto_sent

    print(f"\n=== 수신 메일 체크 결과 ===")
    print(f"  새 답장 감지: {summary['new_replies']}건")
    print(f"  초안 생성:    {summary['drafts_generated']}건")
    print(f"  자동 발송:    {summary['auto_sent']}건\n")

    return summary


def _send_approved_replies(sheets_client, gmail_client: GmailClient) -> int:
    """approved=TRUE인 답장을 자동 발송한다."""
    from modules.drafter import _parse_email_response

    replies = sheets_client.get_replies(approved_only=True)
    sent_count = 0

    for reply in replies:
        # 이미 발송된 건은 스킵
        if reply.get("replied_at"):
            continue

        thread_id = reply.get("thread_id", "")
        draft = reply.get("draft", "")
        if not thread_id or not draft:
            continue

        # Outreach에서 수신자 이메일 찾기
        outreach_records = sheets_client.get_outreach()
        target_outreach = None
        for o in outreach_records:
            if o.get("thread_id") == thread_id:
                target_outreach = o
                break

        if not target_outreach or not target_outreach.get("contact_email"):
            logger.warning("답장 대상 이메일을 찾을 수 없음: thread %s", thread_id)
            continue

        to_email = target_outreach["contact_email"]
        subject, body = _parse_email_response(draft)

        try:
            gmail_client.send_reply(
                thread_id=thread_id,
                to=to_email,
                subject=subject,
                body=body,
            )

            sheets_client.mark_reply_sent(thread_id)
            sent_count += 1
            logger.info("승인 답장 발송 완료: %s → %s", reply.get("company_name"), to_email)

        except Exception as e:
            logger.error("답장 발송 실패: %s — %s", reply.get("company_name"), e)

    return sent_count


def _get_my_email(gmail_client: GmailClient) -> str:
    """현재 인증된 Gmail 계정의 이메일을 반환한다."""
    try:
        profile = gmail_client.service.users().getProfile(userId="me").execute()
        return profile.get("emailAddress", "")
    except Exception:
        return ""
