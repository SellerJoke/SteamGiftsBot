from src.config.log import setup_logging, setup_console, NamedLogger

# 应用入口，程序应该从这里开始执行
if __name__ == "__main__":
    setup_console()
    setup_logging()
    logger = NamedLogger()
    from src.bot import Bot
    try:
        with Bot() as bot:
            bot.work()
    except Exception as e:
        logger.exception("运行流程中抛出未处理的异常")
        raise e
