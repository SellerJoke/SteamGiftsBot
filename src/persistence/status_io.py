import time
from pathlib import Path

import dill

from src.const.path import ROOT_DIR
from src.object.persistent.status import Status
from src.util.file import create_file_if_not_exists


class StatusIO:
    """读写应用状态的类"""
    __STATUS_PATH: Path = ROOT_DIR / "resources/persistence/status.dill"
    _DEFAULT_STATUS: Status = Status(username=None, points=0, points_update_timestamp=int(time.time()), xsrf_token=None)
    __status: Status = None

    @classmethod
    def load(cls) -> Status:
        """读取状态"""
        if cls.__status is None:
            cls.__load()
        assert cls.__status is not None
        return cls.__status

    @classmethod
    def save(cls, status: Status):
        """保存状态"""
        if cls.__status is None:
            cls.__load()
        assert cls.__status is not None
        for key, value in status.items():
            # noinspection PyTypedDict
            if cls.__status.get(key) != value:
                cls.__status = status
                cls.__save()
                return

    @classmethod
    def __load(cls):
        """加载状态到内存"""
        if not cls.__STATUS_PATH.is_file():
            cls.__status = cls._DEFAULT_STATUS
        else:
            with open(cls.__STATUS_PATH, "rb") as f:
                cls.__status = dill.load(f)

    @classmethod
    def __save(cls):
        """保存内存中的状态到文件"""
        if cls.__status is None:
            raise Exception("保存状态前必须先加载状态")
        create_file_if_not_exists(cls.__STATUS_PATH)
        with open(cls.__STATUS_PATH, "wb") as f:
            dill.dump(cls.__status, f)


if __name__ == "__main__":
    print(StatusIO.load())
