import time
from pathlib import Path

import dill

from src.const.path import ROOT_DIR
from src.object.persistent.status import Status
from src.util.file import create_file_if_not_exists


class StatusIO:
    """读写应用状态的类"""
    _STATUS_PATH: Path = ROOT_DIR / "resources/persistence/status.dill"
    _DEFAULT_STATUS: Status = Status(username=None, points=0, points_update_timestamp=int(time.time()), xsrf_token=None)
    _status: Status = None

    @classmethod
    def load(cls) -> Status:
        """读取状态"""
        if cls._status is None:
            cls._load()
        assert cls._status is not None
        return cls._status.copy()

    @classmethod
    def save(cls, status: Status):
        """保存状态"""
        if cls._status is None:
            cls._load()
        assert cls._status is not None
        for key, value in status.items():
            # noinspection PyTypedDict
            if cls._status.get(key) != value:
                cls._status = status.copy()
                cls._save()
                return

    @classmethod
    def _load(cls):
        """加载状态到内存"""
        if not cls._STATUS_PATH.is_file():
            cls._status = cls._DEFAULT_STATUS
        else:
            with open(cls._STATUS_PATH, "rb") as f:
                cls._status = dill.load(f)

    @classmethod
    def _save(cls):
        """保存内存中的状态到文件"""
        if cls._status is None:
            raise Exception("保存状态前必须先加载状态")
        create_file_if_not_exists(cls._STATUS_PATH)
        with open(cls._STATUS_PATH, "wb") as f:
            dill.dump(cls._status, f)


if __name__ == "__main__":
    pass
