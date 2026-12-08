from src.config.log import NamedLogger, setup

# 应用入口，程序应该从这里开始执行
if __name__ == "__main__":
    setup()
    logger = NamedLogger()
    from src.bot import Bot
    try:
        with Bot() as bot:
            bot.work()
    except Exception as e:
        logger.exception("运行流程中抛出未处理的异常")
        raise e
