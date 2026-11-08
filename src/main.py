import logging
import random

from src.bot import Bot
from src.config.log import setup_logging, setup_console
from src.util.shared_objects import CONSOLE
from src.util.time_util import wall_clock_sleep

# 应用入口，程序应该从这里开始执行
if __name__ == "__main__":
    setup_console()
    setup_logging()
    SLEEP_INTERVAL: int = 50	# 每轮休眠的分钟数
    with Bot() as bot:
        while True:
            try:
                bot.work()
            except Exception as e:
                raise e
            sleep_minutes = round(SLEEP_INTERVAL * (1 + random.uniform(-0.2, 0.2)))
            CONSOLE.log(f"休眠{sleep_minutes}分钟", end="\n\n")
            # 随机休眠40分钟到60分钟（基于挂钟时间，系统休眠期间不计入）
            wall_clock_sleep(sleep_minutes * 60)
    logger = NamedLogger()
        logger.exception("运行流程中抛出未处理的异常")