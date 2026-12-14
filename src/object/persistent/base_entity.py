import time
from typing import TypeVar

from sqlalchemy import INTEGER, BIGINT, text, BOOLEAN, VARCHAR
from sqlalchemy.orm import DeclarativeBase, mapped_column, Mapped


class Base(DeclarativeBase):
    __abstract__ = True


# 下面是SQLAlchemy实体类的常用父类
class IntPKMixin:
    """SQLAlchemy实体类继承此类，可以自动生成主键，主键类型为INTEGER"""
    id: Mapped[int] = mapped_column(INTEGER, primary_key=True, autoincrement=False)

    def __eq__(self, other):
        return isinstance(other, self.__class__) and self.id == other.id

    def __hash__(self):
        return hash(self.id)


class NameMixin:
    """SQLAlchemy实体类继承此类，添加了name属性，用于表示实体类的名称"""
    name: Mapped[str | None] = mapped_column(VARCHAR(255), index=True)


class WonOrOwnedMixin:
    """SQLAlchemy实体类继承此类，添加了won_or_owned属性，用于表示Steam游戏（包）是否被用户赢得或已拥有，默认为False"""
    won_or_owned: Mapped[bool] = mapped_column(BOOLEAN, default=False, server_default=text("FALSE"), nullable=False)

    def __init__(self, won_or_owned: bool = False, **kwargs):
        super().__init__(**kwargs)
        self.won_or_owned = won_or_owned if won_or_owned is not None else False


class AvailableMixin:
    """SQLAlchemy实体类继承此类，添加了available属性，用于表示实体类是否能正常从服务器获取，默认为True"""
    available: Mapped[bool] = mapped_column(BOOLEAN, default=True, server_default=text("TRUE"), nullable=False)

    def __init__(self, available: bool = True, **kwargs):
        super().__init__(**kwargs)
        self.available = available if available is not None else True


class UpdateTimestampMixin:
    """SQLAlchemy实体类继承此类，添加了update_timestamp属性，用于表示实体类的更新时间，默认值为当前时间戳"""
    update_timestamp: Mapped[int] = \
        mapped_column(BIGINT, index=True, nullable=False, default=lambda: int(time.time()),
                      onupdate=lambda: int(time.time()), server_default=text("strftime('%s', 'now')"),
                      server_onupdate=text("strftime('%s', 'now')"))

    def __init__(self, update_timestamp: int = None, **kwargs):
        super().__init__(**kwargs)
        # update_timestamp的实体类属性定义保证了即使update_timestamp值为None，保存进数据库的值也不为NULL。
        # 但这里给update_timestamp属性赋非None值是必须的。因为在计算赠送评级时用到了此属性，若此属性为None，程序将出错。
        self.update_timestamp = update_timestamp if update_timestamp is not None else int(time.time())


T = TypeVar("T", bound=Base)
IntPK = TypeVar("IntPK", bound=IntPKMixin)

if __name__ == '__main__':
    pass
