class PauseNeededException(Exception):
    """抛出此异常后，程序需要暂停一段时间才能再继续运行"""
    def __init__(self, pause_seconds: int, reason: str = ""):
        self.pause_seconds = pause_seconds
        self.reason = reason
        super().__init__(f"{reason}，暂停{pause_seconds}秒")
