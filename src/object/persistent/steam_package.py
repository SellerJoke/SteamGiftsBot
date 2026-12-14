import time
from typing import TYPE_CHECKING

from sqlalchemy.orm import Mapped, relationship

from src.object.persistent.base_entity import Base, IntPKMixin, UpdateTimestampMixin, AvailableMixin, \
    WonOrOwnedMixin, NameMixin
from src.object.persistent.package_app import PACKAGE_APP

if TYPE_CHECKING:
    from src.object.persistent.steam_app import SteamApp
    from src.object.persistent.giveaway import Giveaway


class SteamPackage(IntPKMixin, NameMixin, WonOrOwnedMixin, AvailableMixin, UpdateTimestampMixin, Base):
    """Steam Package实体类"""

    _UPDATE_INTERVAL = 30 * 24 * 60 * 60 # Steam包信息更新间隔：30天
    _UPDATE_INTERVAL_WHEN_UNAVAILABLE = 3 * _UPDATE_INTERVAL   # Steam包信息不可获得时的更新时间：3 * UPDATE_INTERVAL

    __tablename__ = "steam_package"
    __table_args__ = {'extend_existing': True}

    apps: Mapped[list[SteamApp]] = \
        relationship(secondary=PACKAGE_APP, primaryjoin="SteamPackage.id == package_app.c.package_id",
                     secondaryjoin="package_app.c.app_id == SteamApp.id", back_populates="packages", lazy="selectin")
    giveaways: Mapped[list[Giveaway]] = \
        relationship(primaryjoin="Giveaway.package_id == SteamPackage.id", cascade="all, delete-orphan",
                     back_populates="package", lazy="noload")

    def __init__(self, *, id_: int, name: str | None, appids: list[int], won_or_owned: bool = False,
                 available: bool = True, update_timestamp: int = None):
        super().__init__(id=id_, won_or_owned=won_or_owned, available=available, update_timestamp=update_timestamp)
        self.name = name
        self._appids: list[int] = appids

    def __repr__(self):
        return f"<{self.__class__.__name__}>(id={self.id}, name={self.name}, won_or_owned={self.won_or_owned}, "\
                f"available={self.available}, appids={self.appids}, update_timestamp={self.update_timestamp})>"

    @property
    def appids(self) -> list[int]:
        """关联的Steam App的id列表"""
        return self._appids if hasattr(self, "_appids") else \
            [app.id for app in self.apps] if hasattr(self, "apps") else []

    @appids.setter
    def appids(self, appids: list[int]):
        self._appids = appids

    @property
    def wilson_score(self) -> float:
        """
        :return: 关联的游戏的平均威尔逊评分
        """
        # 计算package类型的游戏包的威尔逊评分时只计入游戏的评分
        # 问：为什么这里把类型为None的也计入？
        # 答：因为可能未能从Steam获取到某些app的信息，此时它的类型不确定，只能填None，为了不错过可能是游戏的app，只能把它也计入
        game_wilson_scores = [app.wilson_score for app in self.apps if app.type == "game" or app.type is None]
        if len(game_wilson_scores) == 0:
            return 0
        return sum(game_wilson_scores) / len(game_wilson_scores)

    @property
    def fresh(self) -> bool:
        """
        :return: 包内的应用评价信息是否在有效期内
        """
        passed_time: int = int(time.time()) - self.update_timestamp
        return passed_time <= SteamPackage._UPDATE_INTERVAL if self.available else \
            passed_time <= SteamPackage._UPDATE_INTERVAL_WHEN_UNAVAILABLE

    @property
    def review_fresh(self) -> bool:
        """
        :return: Package内的应用评价信息是否在有效期内
        """
        if getattr(self, "apps", None):
            return all(app.fresh for app in self.apps)
        return False


if __name__ == "__main__":
    pass