import time
from pathlib import Path

import dill
from httpx import Cookies

from src.const.path import ROOT_DIR
from src.util.file import create_file_if_not_exists


class CookieIO:
    """读取和保存Cookie的类"""
    # cookie文件保存在项目下的路径
    _COOKIE_PATH: Path = ROOT_DIR / "resources/persistence/cookies.dill"
    # Cookie保存时间间隔：30分钟（暂定）
    _COOKIE_SAVE_INTERVAL: int = 30 * 60
    _DEFAULT_COOKIES: Cookies = Cookies()
    # 上次保存Cookie的时间
    _save_time: float = 0
    # 从文件加载的Cookie，每次保存新Cookie到本地文件时，也会更新此属性
    _cookies: Cookies

    @classmethod
    def save(cls, cookies: Cookies) -> None:
        """
        满足以下任意条件，保存Cookies到本地文件
        1. 要保存的Cookies和现存的Cookies至少有1个字段不相同
        2. 上次保存时间超过30分钟（暂定）
        """
        if not hasattr(cls, "_cookies"):
            cls._load()
        if time.time() - cls._save_time > cls._COOKIE_SAVE_INTERVAL or not cls._cookie_equal(cls._cookies, cookies):
            cls._cookies = Cookies(cookies)
            cls._save_time = time.time()
            create_file_if_not_exists(cls._COOKIE_PATH)
            with open(cls._COOKIE_PATH, "wb") as file:
                dill.dump(cls._cookies, file)

    @classmethod
    def load(cls) -> Cookies:
        """从本地文件中加载Cookies"""
        if not hasattr(cls, "_cookies"):
            cls._load()
        return Cookies(cls._cookies)

    @classmethod
    def _load(cls):
        cls._save_time = time.time()
        if not cls._COOKIE_PATH.is_file():
            cls._cookies = Cookies(cls._DEFAULT_COOKIES)
        else:
            with open(cls._COOKIE_PATH, "rb") as file:
                cls._cookies = Cookies(dill.load(file))

    @staticmethod
    def _cookie_equal(cookies1: Cookies, cookies2: Cookies) -> bool:
        """判断两个Cookies是否相等"""
        # noinspection PyPep8Naming,PyTypeChecker,PyUnresolvedReferences
        cookieMap1 = {(c.domain, c.path, c.name): c.value for c in cookies1.jar}
        # noinspection PyPep8Naming,PyTypeChecker,PyUnresolvedReferences
        cookieMap2 = {(c.domain, c.path, c.name): c.value for c in cookies2.jar}
        return cookieMap1 == cookieMap2


if __name__ == '__main__':
    pass
