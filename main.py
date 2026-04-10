"""
Roboterior 영업 자동화 시스템
실행: python main.py --mode <source|email|check|all>

cron 등록 예시:
  # 매일 오전 9시 소싱 실행
  0 9 * * * cd /path/to/roboterior-sales && python main.py --mode source >> logs/cron.log 2>&1
  # 매일 오전 10시 콜드메일 발송
  0 10 * * * cd /path/to/roboterior-sales && python main.py --mode email >> logs/cron.log 2>&1
  # 매 3시간마다 수신 메일 체크
  0 */3 * * * cd /path/to/roboterior-sales && python main.py --mode check >> logs/cron.log 2>&1
"""

import argparse
import logging
import os
import sys
from datetime import datetime

from dotenv import load_dotenv

load_dotenv()

# ── 로깅 설정 ──

LOG_DIR = os.path.join(os.path.dirname(__file__), "logs")
os.makedirs(LOG_DIR, exist_ok=True)

log_filename = os.path.join(LOG_DIR, f"{datetime.now().strftime('%Y%m%d')}.log")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
    handlers=[
        logging.FileHandler(log_filename, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)

logger = logging.getLogger("main")


def run_source():
    """Module 2: 소싱 크롤러 실행."""
    from modules.sheets import SheetsClient
    from modules.sourcing import run_sourcing

    logger.info("=== 소싱 시작 ===")
    try:
        client = SheetsClient()
        client.connect()
        client.init_sheets()
        run_sourcing(sheets_client=client)
    except Exception:
        logger.warning("Sheets 연결 실패 — 시트 저장 없이 소싱만 실행합니다.")
        run_sourcing(sheets_client=None)


def run_email():
    """Module 3: 콜드메일 발송."""
    from modules.sheets import SheetsClient
    from modules.mailer import GmailClient, run_cold_emails

    logger.info("=== 콜드메일 발송 시작 ===")
    client = SheetsClient()
    client.connect()
    client.init_sheets()

    gmail = GmailClient()
    gmail.authenticate()

    run_cold_emails(sheets_client=client, gmail_client=gmail)


def run_check():
    """Module 4: 수신 감지 + 반자동 응답."""
    from modules.sheets import SheetsClient
    from modules.mailer import GmailClient
    from modules.listener import run_reply_check

    logger.info("=== 수신 메일 체크 시작 ===")
    client = SheetsClient()
    client.connect()
    client.init_sheets()

    gmail = GmailClient()
    gmail.authenticate()

    run_reply_check(sheets_client=client, gmail_client=gmail)


def run_setup():
    """Module 1: Google Sheets 초기화."""
    from modules.sheets import setup_sheets
    logger.info("=== Google Sheets 초기화 ===")
    setup_sheets()


MODE_MAP = {
    "setup": run_setup,
    "source": run_source,
    "email": run_email,
    "check": run_check,
}


def main():
    parser = argparse.ArgumentParser(description="Roboterior 영업 자동화")
    parser.add_argument(
        "--mode",
        choices=["setup", "source", "email", "check", "all"],
        required=True,
        help="실행 모드: setup(시트 초기화) | source(소싱) | email(발송) | check(수신 체크) | all(전체)",
    )
    args = parser.parse_args()

    logger.info("실행 모드: %s", args.mode)

    if args.mode == "all":
        for mode_name, func in MODE_MAP.items():
            func()
    else:
        MODE_MAP[args.mode]()

    logger.info("완료.")


if __name__ == "__main__":
    main()
