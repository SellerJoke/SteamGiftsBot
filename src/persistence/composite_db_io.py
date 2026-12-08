from typing import Collection, cast

from sqlalchemy import delete, update, Table as SaTable, bindparam
from sqlalchemy.orm import Session

from src.persistence.base_db_io import db_session
from src.object.persistent.package_app import PACKAGE_APP
from src.object.persistent.steam_app import SteamApp
from src.object.persistent.steam_package import SteamPackage
from src.persistence import base_db_io


# 复合数据库操作函数，在此文件中会操作两个或多个表

def merge_packages_by_sqlite(packages: list[SteamPackage], session: Session):
    """
    保存所有SteamPackage到数据库（不存在则新增，存在则更新），且级联保存它关联的SteamApp对象，但是不级联保存它关联的Giveaway对象
    :param packages: SteamPackage可迭代对象
    :param session: 数据库会话
    """
    from sqlalchemy.dialects.sqlite import insert

    if not packages:
        return
    apps: set[SteamApp] = {app for package in packages for app in package.apps}
    relationship_rows = [{"package_id": pkg.id, "app_id": app.id} for pkg in packages for app in pkg.apps]
    package_ids = [pkg.id for pkg in packages]
    base_db_io.merge_all_without_relationship_by_sqlite(apps, session)
    base_db_io.merge_all_without_relationship_by_sqlite(packages, session)
    session.execute(delete(PACKAGE_APP).where(PACKAGE_APP.c.package_id.in_(package_ids)))
    if relationship_rows:
        session.execute(insert(PACKAGE_APP), relationship_rows)


def save_won_or_owned(won_or_owned_changed: Collection[SteamApp | SteamPackage]):
    """只保存SteamApp或SteamPackage的won_or_owned列到数据库，不保存其他字段。"""
    if not won_or_owned_changed:
        return
    app_columns = [
        {"id_": app.id, "won_or_owned": app.won_or_owned}
        for app in won_or_owned_changed if isinstance(app, SteamApp)
    ]
    package_columns = [
        {"id_": package.id, "won_or_owned": package.won_or_owned}
        for package in won_or_owned_changed if isinstance(package, SteamPackage)
    ]
    with db_session() as session, session.begin():
        if app_columns:
            # 列统一用ORM映射类的属性（SteamApp.id、SteamApp.update_timestamp）引用，不用Table.c，
            # 因为SQLAlchemy 2.1的Table.c是ro_memoized_property，PyCharm无法将其识别为property。
            # 表达式中的update_timestamp=SteamApp.update_timestamp是用原本的update_timestamp列的值
            # 来设置update_timestamp，确保update_timestamp列的值不会改变
            stmt = update(cast(SaTable, SteamApp.__table__)).where(SteamApp.id == bindparam('id_')) \
                .values(won_or_owned=bindparam('won_or_owned'), update_timestamp=SteamApp.update_timestamp)
            session.execute(stmt, app_columns)
        if package_columns:
            stmt = update(cast(SaTable, SteamPackage.__table__)).where(SteamPackage.id == bindparam('id_')) \
                .values(won_or_owned=bindparam('won_or_owned'), update_timestamp=SteamPackage.update_timestamp)
            session.execute(stmt, package_columns)
