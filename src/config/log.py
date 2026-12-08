import ctypes
import inspect
import logging.handlers
import os
import sys
from datetime import datetime
from logging import Logger
from pathlib import Path
from time import strftime
from typing import Any

from src.const.path import ROOT_DIR
from src.persistence.config_io import ConfigIO
from src.util.file import create_dir_if_not_exists


class _DateTimeRotatingFileHandler(logging.handlers.RotatingFileHandler):
    def __init__(self, base_dir: Path | str, mode: str = 'a', max_bytes: int = 0, backup_count: int = 0,
                 encoding: str | None = None,
                 delay: bool = False, errors: str | None = None):
        """
        自定义滚动日志处理器：
        - 每个日志文件都使用"被创建时的时间"作为文件名
        - 达到 max_bytes时自动滚动，新建一个以当前时间命名的文件
        - backup_count=0时永久保留所有历史文件
        """
        self.base_dir: Path = Path(base_dir)
        create_dir_if_not_exists(base_dir)
        current_time = datetime.now().strftime("%Y%m%d_%H%M%S")
        init_file = self.base_dir / f"{current_time}.log"
        super().__init__(init_file, mode=mode, maxBytes=max_bytes, backupCount=backup_count, encoding=encoding,
                         delay=delay, errors=errors)

    def doRollover(self):
        if self.stream:
            self.stream.close()
            self.stream = None

        # 关键：滚动时用"当前时间"作为新日志文件的文件名
        self.baseFilename = str(self.base_dir / f"{strftime('%Y%m%d_%H%M%S')}.log")

        # 不做旧文件的重命名/删除，每个滚动文件都保留自己的时间戳文件名
        # 如果设置了 backupCount > 0，则按创建时间删除最旧的文件
        if self.backupCount > 0:
            files = sorted(
                [f for f in os.listdir(self.base_dir) if f.endswith(".log")],
                reverse=True,
            )
            for old_file in files[self.backupCount:]:
                try:
                    os.remove(os.path.join(self.base_dir, old_file))
                except OSError:
                    pass

        if not self.delay:
            self.stream = self._open()


class NamedLogger:
    """
    当作为模块级变量时，初始化为以[模块名]命名的Logger；\n
    当作为类字段时，自动初始化为以[模块名].[类名]命名的Logger。
    """

    def __init__(self):
        frame = inspect.currentframe()
        try:
            # noinspection PyUnresolvedReferences
            caller_frame = frame.f_back
            # noinspection PyUnresolvedReferences
            self._logger = logging.getLogger(caller_frame.f_globals.get('__name__', ''))
        finally:
            del frame

    def __set_name__(self, owner: type, name: str):
        self._logger = logging.getLogger(owner.__module__).getChild(owner.__name__)

    # noinspection SpellCheckingInspection
    def __get__(self, obj, objtype=None) -> Logger:
        return self._logger

    def __getattr__(self, name: str):
        return getattr(self._logger, name)


def _setup_logging():
    """配置日志"""
    config: dict[str, Any] = ConfigIO.load()
    log_config: dict[str, Any] = config.get("logging", {})
    destinations: list[str] = log_config.get("destinations", [])
    handlers = {
        "console": logging.StreamHandler(sys.stdout),
        "file": _DateTimeRotatingFileHandler(base_dir=os.path.join(ROOT_DIR, "log"), max_bytes=16 * 1024 * 1024,
                                             backup_count=49, encoding="utf-8"),
    }
    handlers = [handlers[dest] for dest in destinations]
    # noinspection SpellCheckingInspection
    logging.basicConfig(level=log_config.get("level", "INFO"), handlers=handlers, datefmt="%Y-%m-%d %H:%M:%S",
                        format="%(asctime)s.%(msecs)03d %(levelname)-8s [%(filename)s:%(lineno)d] %(name)s: %(message)s")
    if log_config.get("show-sql", False):
        logging.getLogger("sqlalchemy.engine").setLevel(logging.INFO)
    if log_config.get("debug", False):
        logging.getLogger("src").setLevel(logging.DEBUG)


def _setup_console():
    """配置控制台行为：禁用命令行的快速编辑（QuickEdit）模式和插入（Insert）模式，以免鼠标选中控制台内容导致应用暂停"""
    if sys.platform == "win32":
        kernel32 = ctypes.windll.kernel32
        # noinspection PyUnresolvedReferences
        if kernel32.GetConsoleOutputCP() != 65001:  # 返回 0 表示当前进程没有附加控制台
            # noinspection PyUnresolvedReferences
            kernel32.SetConsoleOutputCP(65001)  # CP_UTF8：输出代码页
            # noinspection PyUnresolvedReferences
            kernel32.SetConsoleCP(65001)  # 输入代码页（影响 input() 等读取）
        # noinspection PyUnresolvedReferences
        handle = kernel32.GetStdHandle(-10)  # STD_INPUT_HANDLE
        mode = ctypes.c_ulong()
        # noinspection PyUnresolvedReferences
        kernel32.GetConsoleMode(handle, ctypes.byref(mode))
        # 清除 ENABLE_QUICK_EDIT_MODE (0x0040) 和 ENABLE_INSERT_MODE (0x0020)
        # noinspection PyUnresolvedReferences
        kernel32.SetConsoleMode(handle, mode.value & ~0x0040 & ~0x0020)


def setup():
    """应用初始化配置"""
    # noinspection PyUnresolvedReferences
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    # noinspection PyUnresolvedReferences
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    _setup_console()
    _setup_logging()


if __name__ == "__main__":
    logging.basicConfig(level="INFO", datefmt="%Y-%m-%d %H:%M:%S",
                        format="%(asctime)s.%(msecs)03d %(levelname)-8s [%(filename)s:%(lineno)d] %(name)s: %(message)s")
    logger = NamedLogger()
    logger.warning("这是一条warning日志")
