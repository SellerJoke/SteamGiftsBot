import time
from pathlib import Path

import dill
from httpx import Cookies

from src.const.path import ROOT_DIR
from src.util.file import create_file_if_not_exists


class CookieIO:
    """读取和保存Cookie的类"""
    # cookie文件保存在项目下的路径
    __COOKIE_PATH: Path = ROOT_DIR / "resources/persistence/cookies.dill"
    # Cookie保存时间间隔：30分钟（暂定）
    __COOKIE_SAVE_INTERVAL: int = 30 * 60
    # 上次保存Cookie的时间
    __save_time: float = 0
    # 从文件加载的Cookie，每次保存新Cookie到本地文件时，也会更新此字段
    __cookies: Cookies

    @classmethod
    def save(cls, cookies: Cookies) -> None:
        """
        满足以下任意条件，保存Cookies到本地文件
        1. 要保存的Cookies和现存的Cookies至少有1个字段不相同
        2. 上次保存时间超过10分钟（暂定）
        """
        if not hasattr(cls, "__cookies"):
            cls.load()
            cls.__cookies = cookies
            cls.__save_time = time.time()
            create_file_if_not_exists(cls.__COOKIE_PATH)
            with open(cls.__COOKIE_PATH, "wb") as file:
                dill.dump(cls.__cookies, file)
        if time.time() - cls._save_time > cls._COOKIE_SAVE_INTERVAL or not cls._cookie_equal(cls._cookies, cookies):

    @classmethod
    def load(cls) -> Cookies:
        """从本地文件中加载Cookies"""
        cls.__save_time = 0
        with open(cls.__COOKIE_PATH, "rb") as file:
            cls.__cookies = Cookies(dill.load(file))
            return Cookies(cls.__cookies)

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
