import logging
import random
from typing import Iterable, Any, TypeVar, cast
from datetime import datetime, timedelta

from rich import box
from rich.cells import cell_len, set_cell_size
from rich.style import Style
from rich.table import Table
from rich.text import Text
from sqlalchemy import update, insert, bindparam, Table as SaTable

from src.config.log import NamedLogger
from src.object.auxiliary import IdName
from src.object.persistent.giveaway import Giveaway
from src.object.persistent.steam_app import SteamApp
from src.object.persistent.steam_package import SteamPackage
from src.object.persistent.user import User
from src.persistence import giveaway_io, composite_db_io, base_db_io
from src.persistence.base_db_io import db_session
from src.requests.steam_client import STEAM_CLIENT
from src.requests.steamgifts_client import STEAMGIFTS_CLIENT
from src.util.convertor import entities2dict, to_id_name
from src.util.exceptions import PauseNeededException
from src.util.shared_objects import CONSOLE
from src.util.time_util import wall_clock_sleep

E = TypeVar("E", SteamApp, SteamPackage)
_GAME_NAME_WIDTH: int = 30


class Bot:
    """SteamGiftsBot业务实体，此类负责参加/退出赠送的工作流程，包括从Steam获取App信息、从SteamGifts获取赠送信息、参加/退出赠送、更新数据库信息等操作"""
    _LOGGER: logging.Logger =  NamedLogger()
    _WORK_INTERVAL_MINUTES: int = 50    # 每轮休眠的分钟数

    def __init__(self):
        self._steam_client = STEAM_CLIENT
        self._steamgifts_client = STEAMGIFTS_CLIENT

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self._steam_client.__exit__(exc_type, exc_val, exc_tb)
        self._steamgifts_client.__exit__(exc_type, exc_val, exc_tb)

    def work(self):
        """参加/退出赠送的循环工作流程"""
        while True:
            Bot._LOGGER.info(f"工作流程开始，SteamGifts点数: {self._steamgifts_client.points}")
            CONSOLE.log(f"开始参加/退出赠送，SteamGifts点数：{self._steamgifts_client.points}")
            # 从数据库获取未结束的赠送列表
            queried_giveaways: list[Giveaway] = giveaway_io.list_open_giveaways()
            try:
                # 从SteamGifts网站获取所有赠送列表
                fetched_giveaways: list[Giveaway] = self._steamgifts_client.fetch_all_giveaways()
                # 合并数据库中查询到的赠送列表和从SteamGifts网站获取到的赠送列表
                all_giveaways = self._merge_and_update_giveaways(queried_giveaways, fetched_giveaways)
                # 根据赠送的评价和中奖概率，参与或退出赠送
                insert_count, delete_count, won_or_owned_changed_entities, e = self.insert_delete_entries(all_giveaways)
                # 把所有赠送和其creator保存到数据库，不保存它关联的SteamApp和SteamPackage，因为在获取新SteamApp和SteamPackage时已经保存过了
                Bot._save_giveaways(queried_giveaways, fetched_giveaways)
                Bot._save_won_or_owned(won_or_owned_changed_entities)
                self._steamgifts_client.save_status()
                Bot._LOGGER.info(f"工作流程结束，参加{insert_count}个赠送，退出{delete_count}个赠送")
                if insert_count > 0:
                    if delete_count > 0:
                        message: str = f"本轮参加{insert_count}个赠送，退出{delete_count}个赠送"
                    else:
                        message = f"本轮参加{insert_count}个赠送"
                elif delete_count > 0:
                    message = f"本轮退出{delete_count}个赠送"
                else:
                    message = "本轮未参加/退出任何赠送"
                if e:
                    raise e
                sleep_minutes = round(Bot._WORK_INTERVAL_MINUTES * (1 + random.uniform(-0.2, 0.2)))
            except PauseNeededException as e:
                sleep_minutes = e.pause_seconds // 60
                message = e.reason
                Bot._LOGGER.warning(message)
            Bot._LOGGER.info(f"休眠{sleep_minutes}分钟")
            CONSOLE.log(f"{message}，休眠{sleep_minutes}分钟，下轮开始时间："
                        f"{(datetime.now() + timedelta(minutes=sleep_minutes)).strftime('%Y-%m-%d %H:%M')}",
                        end="\n\n")
            wall_clock_sleep(sleep_minutes * 60)

    def _merge_and_update_giveaways(self, local_giveaways: Iterable[Giveaway], fetched_giveaways: list[Giveaway]) -> \
            list[Giveaway]:
        """
        把从数据库中查询到的仍然开放的赠送列表和从SteamGifts网站获取到赠送列表合并\n
        如果一个赠送只存在于local_giveaways，不在fetched_giveaways，把此赠送放入最终列表中\n
        如果一个赠送只存在于fetched_giveaways，不在local_giveaways，从数据库或Steam网站获取该赠送的app、package，把此赠送放入最终列表中\n
        如果一个赠送同时存在于local_giveaways和fetched_giveaways，使用local_giveaway的entered、app、package字段更新fetched_giveaways，
          丢弃local_giveaway，使用更新后的fetched_giveaway\n
        :param local_giveaways: 本地收集的赠送列表，包含所有关联对象，但是数据可能过期
        :param fetched_giveaways: 从SteamGifts网站获取到的赠送列表，不包含关联对象
        :return: 合并的更新后的赠送列表
        """
        local_giveaways: dict[int, Giveaway] = {giveaway.id: giveaway for giveaway in local_giveaways}
        fetched_giveaways = fetched_giveaways.copy()
        updated_giveaways: list[Giveaway] = []
        updating_giveaways: list[Giveaway] = []
        while fetched_giveaways:
            fetched_giveaway: Giveaway = fetched_giveaways.pop()
            id_: int = fetched_giveaway.id
            local_giveaway: Giveaway | None = local_giveaways.pop(id_, None)
            if local_giveaway:
                combined_giveaway: Giveaway = Bot._combine_giveaway(local_giveaway, fetched_giveaway)
                if combined_giveaway.rank_fresh:
                    updated_giveaways.append(combined_giveaway)
                else:
                    updating_giveaways.append(combined_giveaway)
            else:
                updating_giveaways.append(fetched_giveaway)
        updated_giveaways.extend(filter(lambda giveaway: giveaway.rank_fresh, local_giveaways.values()))
        updating_giveaways.extend(filter(lambda giveaway: not giveaway.rank_fresh, local_giveaways.values()))
        updated_giveaways.extend(self._update_giveaways(updating_giveaways))
        return updated_giveaways

    @staticmethod
    def _combine_giveaway(local_giveaway: Giveaway, fetched_giveaway: Giveaway) -> Giveaway:
        """合并local_giveaway和fetched_giveaway，返回合并后的giveaway"""
        fetched_giveaway.entered = local_giveaway.entered
        fetched_giveaway.app = local_giveaway.app
        fetched_giveaway.package = local_giveaway.package
        return fetched_giveaway

    def _update_giveaways(self, giveaways: list[Giveaway]) -> list[Giveaway]:
        """
        更新过期的giveaway的app和package，返回更新后的giveaway列表
        工作流程
        1. 从giveaways中找到package_id为None且package为None的赠送，收集package_id，从数据库查询package信息
        2. 从giveaways和数据库查询到的package中找到过期的package的id，从Steam网站获取package信息
        3. 从giveaways中找到app_id不为None且app为None的赠送，以及上面从Steam网站获取的package，收集它们的app的id，从数据库查询app信息
        4. 寻找 giveaways中app_id不为None且app为None或过期的app、Steam网站获取的package和数据库中查询到的过期的package的app，
           去掉未过期的app，剩下的就是未查询到或过期的app，收集这些app的id，从Steam网站获取app信息
        5. 合并从数据库中查询到的在有效期内的app和从Steam网站获取到的app
        6. 合并从数据库中查询到的package和从Steam网站获取到的package
        7. 使用合并后的package和app信息更新giveaways
        """
        # 从giveaways中查找要从数据库或Steam API获取的package_infos
        # noinspection PyTypeChecker
        querying_package_infos: set[IdName] = {
            IdName(id_, giveaway.name) for giveaway in giveaways
            if (id_ := giveaway.package_id) is not None and giveaway.package is None
        }
        # 用上述package_ids从数据库查询package信息
        querying_package_ids: set[int] = {id_ for id_, _ in querying_package_infos}
        queried_packages: list[SteamPackage] = base_db_io.list_by_ids(SteamPackage, querying_package_ids)
        queried_fresh_package_infos: set[IdName] = {to_id_name(pkg) for pkg in queried_packages if pkg.fresh}
        # 获取giveaways中过期的package_infos
        # noinspection PyTypeChecker
        outdated_giveaway_package_infos: set[IdName] = {
            to_id_name(pkg) for giveaway in giveaways
            if (pkg := giveaway.package) is not None and not pkg.fresh
        }
        # 用待查询package加上过期的package减去已从数据库中查询到的package，得到需要从Steam网站获取的package_info
        fetching_package_infos: set[IdName] = (querying_package_infos | outdated_giveaway_package_infos) - \
                                              queried_fresh_package_infos
        # 从Steam网站获取package信息
        fetched_packages: list[SteamPackage] = self._steam_client.fetch_steam_packages(fetching_package_infos)
        all_fresh_packages: list[SteamPackage] = Bot._merge_entities(queried_packages, fetched_packages)
        # 从fetched_packages中提取要查询的appids
        querying_pkg_app_ids: set[int] = {app_id for pkg in fetched_packages for app_id in pkg.appids}
        # 从giveaways中提取要查询的app信息
        # noinspection PyTypeChecker
        querying_giveaway_app_infos: set[IdName] = {
            IdName(id_, giveaway.name) for giveaway in giveaways
            if (id_ := giveaway.app_id) is not None and not giveaway.app
        }
        querying_giveaway_app_ids: set[int] = {id_ for id_, _ in querying_giveaway_app_infos}
        # 合并querying_pkg_app_infos和querying_giveaway_app_infos，得到需要从数据库或Steam网站获取的app信息
        querying_app_ids: set[int] = querying_pkg_app_ids | querying_giveaway_app_ids
        # 用上述app_ids从数据库查询app信息
        queried_apps: list[SteamApp] = base_db_io.list_by_ids(SteamApp, querying_app_ids)
        # 从giveaways中提取过期的app_infos
        # noinspection PyTypeChecker
        outdated_giveaway_app_infos: set[IdName] = {
            to_id_name(app) for giveaway in giveaways
            if (app := giveaway.app) is not None and not app.fresh
        }
        # 从giveaways的packages中提取过期的app
        outdated_giveaway_pkg_app_ids: set[IdName] = {
            to_id_name(app) for giveaway in giveaways if (pkg := giveaway.package) is not None
            for app in pkg.apps if not app.fresh
        }
        # 从queried_packages提取过期的app
        outdated_pkg_app_infos: set[IdName] = {
            to_id_name(app) for pkg in queried_packages for app in pkg.apps if not app.fresh
        }
        queried_fresh_app_infos: set[IdName] = {to_id_name(app) for app in queried_apps if app.fresh}
        queried_fresh_app_ids: set[int] = {id_ for id_, _ in queried_fresh_app_infos}
        # 合并querying_app_infos、outdated_giveaway_app_infos、outdated_giveaway_pkg_app_infos、outdated_pkg_app_infos，
        # 移除未过期的，剩下的就是过期的或未查询到的app_info
        fetching_app_infos: set[int | IdName] = (querying_giveaway_app_infos | outdated_giveaway_app_infos |
                                                 outdated_pkg_app_infos | querying_pkg_app_ids |
                                                 outdated_giveaway_pkg_app_ids) - \
                                                (queried_fresh_app_infos | queried_fresh_app_ids)
        # 从Steam网站获取app信息
        if len(fetching_app_infos) > 5:
            CONSOLE.log(f"正在获取游戏评价信息{'，请稍等' if len(fetching_app_infos) > 30 else ''}...")
        fetched_apps: list[SteamApp] = self._steam_client.fetch_steam_apps(fetching_app_infos)
        all_fresh_apps: list[SteamApp] = Bot._merge_entities(queried_apps, fetched_apps)
        # 合并从数据库和Steam网站获取的package和app，使用合并后的package和app信息组装giveaways
        Bot._assemble(giveaways, all_fresh_packages, all_fresh_apps)
        Bot._save_fetched_packages_and_apps(fetched_packages, fetched_apps)
        return giveaways

    @staticmethod
    def _merge_entities(queried_entities: list[E], fetched_entities: list[E]) -> list[E]:
        """把从本地数据库中查询到的实体中的won_or_owned字段填充到fetched_entities中，返回fetched_entities和queried_entities的合并列表"""
        # noinspection PyTypeChecker
        queried_entities: dict[int, E] = {entity.id: entity for entity in queried_entities}
        fetched_entities = fetched_entities.copy()
        all_fresh_entities: list[E] = []
        while fetched_entities:
            fetched_entity = fetched_entities.pop()
            if fetched_entity.id in queried_entities:
                # noinspection PyTypeChecker
                fetched_entity.won_or_owned = queried_entities.pop(fetched_entity.id).won_or_owned
            all_fresh_entities.append(fetched_entity)
        all_fresh_entities.extend(filter(lambda entity: entity.fresh, queried_entities.values()))
        return all_fresh_entities

    @staticmethod
    def _assemble(giveaways: Iterable[Giveaway], packages: Iterable[SteamPackage], apps: Iterable[SteamApp]):
        """把SteamApp正确装配到SteamPackage和Giveaway中，把SteamPackage正确装配到Giveaway中"""
        packages: dict[int, SteamPackage] = {package.id: package for package in packages}
        apps: dict[int, SteamApp] = {app.id: app for app in apps}
        for giveaway in giveaways:
            if giveaway.package_id is not None and (giveaway.package is None or not giveaway.package.fresh):
                package: SteamPackage | None = packages.get(giveaway.package_id) or giveaway.package
                if package is None:
                    Bot._LOGGER.error(f"未能装配Giveaway，找不到id为{giveaway.package_id}的package")
                    continue
                original_apps: dict[int, SteamApp] = {app.id: app for app in package.apps}
                package.apps = [app for app_id in package.appids
                                if (app := (apps.get(app_id) or original_apps.get(app_id))) is not None]
                giveaway.package = package
            elif giveaway.app_id is not None and (giveaway.app is None or not giveaway.app.fresh):
                app: SteamApp | None = apps.get(giveaway.app_id)
                if app is None:
                    Bot._LOGGER.error(f"未能装配Giveaway，找不到id为{giveaway.app_id}的app")
                    continue
                giveaway.app = app

    @staticmethod
    def _save_fetched_packages_and_apps(packages: list[SteamPackage], apps: list[SteamApp]):
        """保存从Steam网站获取的package和app到数据库"""
        # Steam网站获取的Steam App要减去SteamPackage中的app，避免重复保存
        saving_apps: set[SteamApp] = set(apps) - {app for pkg in packages for app in pkg.apps}
        with db_session() as session, session.begin():
            base_db_io.merge_all_without_relationship_by_sqlite(saving_apps, session)
            composite_db_io.merge_packages_by_sqlite(packages, session)

    def insert_delete_entries(self, giveaways: list[Giveaway]) \
            -> tuple[int, int, set[SteamApp | SteamPackage], PauseNeededException | None]:
        """根据赠送的评级，参加或退出列表中的赠送"""
        # 将赠送按照评级逆序排列，评级越高越值得参加，评级越低越不值得参加
        giveaways.sort(key=lambda giveaway: giveaway.rank, reverse=True)
        # 正数下标：下一个将要参加的赠送的下标
        positive_index: int = 0
        # 负数下标：下一个将要退出的赠送的下标
        negative_index: int = -1
        insert_count: int = 0
        delete_count: int = 0
        won_or_owned_changed: set[SteamApp | SteamPackage] = set()
        table = Bot._create_table()
        try:
            while positive_index - negative_index <= len(giveaways):
                # 从前往后找到第一个未参加且能参加的高评级赠送a
                while positive_index - negative_index < len(giveaways) and not giveaways[positive_index].enterable:
                    positive_index += 1
                # 如果正数下标与负数下标重合还没找到未参加的赠送，说明高价值的赠送已参加完，退出循环
                if not (entering_giveaway := giveaways[positive_index]).enterable:
                    break
                # 如果账户内点数不足以参加赠送，从后往前依次寻找已参加的低评级赠送，退出这些赠送，直到点数足够参加赠送a或负数下标与正数下标重合，退出循环
                # 这里有2层嵌套循环，内层循环寻找要退出的赠送，但是退出赠送可能不成功，所以退出赠送后还要在外层循环检查点数是否足够参加赠送a，
                #  如果点数不足还要再次进入循环寻找低评级赠送来退出
                while self._steamgifts_client.points < entering_giveaway.points and \
                        positive_index - negative_index < len(giveaways):
                    removing_giveaways: list[Giveaway] = []  # 计划退出的赠送
                    gaining_points: int = 0  # 退出removing_giveaways后点数增加的量
                    while self._steamgifts_client.points + gaining_points < entering_giveaway.points and \
                            positive_index - negative_index < len(giveaways):
                        # 从后往前扫描，找到所有已参加的低评级赠送，如果退出这些赠送后总点数足够参加赠送a，
                        # 那就把这些赠送添加到removing_giveaways，以备后续退出这些赠送
                        if (removing_giveaway := giveaways[negative_index]).points > 0 and removing_giveaway.removable:
                            removing_giveaways.append(removing_giveaway)
                            gaining_points += removing_giveaway.points
                        elif (point_0_giveaway := giveaways[negative_index]).points == 0 and point_0_giveaway.enterable:
                            # 如果扫描到评级低但是点数需求为0且能参加的赠送，直接参加（因为参加这样的赠送不需要成本）
                            result, entity = self._toggle_entered(point_0_giveaway)
                            if result:
                                Bot._add_row(table, point_0_giveaway, self._steamgifts_client.points)
                                insert_count += 1
                            elif entity:
                                won_or_owned_changed.add(entity)
                        negative_index -= 1
                    # 如果退出低评级赠送后总点数仍不足以参加赠送a，那就不值得为参加高评级赠送而退出低评级赠送，退出循环
                    if self._steamgifts_client.points + gaining_points < entering_giveaway.points:
                        break
                    # 执行退出赠送操作
                    for removing_giveaway in removing_giveaways:
                        result, _ = self._toggle_entered(removing_giveaway)
                        if result:
                            Bot._add_row(table, removing_giveaway, self._steamgifts_client.points)
                            delete_count += 1
                # 如果退出低评级赠送后点数仍不足以参加赠送a，说明所有已参加的赠送的评级均大于未参加的赠送的评级，不用再参赠，退出循环
                if self._steamgifts_client.points < entering_giveaway.points:
                    break
                # 如果点数足够，则参加赠送a
                result, entity = self._toggle_entered(entering_giveaway)
                if result:
                    Bot._add_row(table, entering_giveaway, self._steamgifts_client.points)
                    insert_count += 1
                elif entity:
                    won_or_owned_changed.add(entity)
                # 参加赠送a后，正数下标加1
                positive_index += 1
        except PauseNeededException as e:
            return insert_count, delete_count, won_or_owned_changed, e
        finally:
            if insert_count > 0 or delete_count > 0:
                CONSOLE.print(table)
        return insert_count, delete_count, won_or_owned_changed, None

    def _toggle_entered(self, giveaway: Giveaway) -> tuple[bool, SteamApp | SteamPackage | None]:
        original_won_or_owned: bool = giveaway.won_or_owned
        result: bool = self._steamgifts_client.toggle_entered(giveaway)
        entity: SteamApp | SteamPackage | None = giveaway.app or giveaway.package \
            if original_won_or_owned != giveaway.won_or_owned else None
        return result, entity

    @staticmethod
    def _save_giveaways(queried_giveaways: list[Giveaway], fetched_giveaways: list[Giveaway]):
        """
        保存赠送列表到数据库。
        这里第一个参数queried_giveaways，是之前从数据库中查询到的旧数据，用于和从网站获取到数据做对比，只保存新增和改变的赠送。
        """
        fetched_giveaways: set[Giveaway] = set(fetched_giveaways)
        queried_giveaways: set[Giveaway] = set(queried_giveaways)
        queried_giveaway_dict: dict[int, Giveaway] = {giveaway.id: giveaway for giveaway in queried_giveaways}
        old_users: dict[int, User] = {giveaway.creator.id: giveaway.creator for giveaway in queried_giveaways}
        # 新增或改变的用户
        new_or_changed_users: set[User] = {
            new for new in {giveaway.creator for giveaway in fetched_giveaways}
            if new.id not in old_users or (old := old_users[new.id]).username != new.username or
               old.steam_id != new.steam_id
        }
        # 新增赠送
        new_giveaways: set[Giveaway] = fetched_giveaways - queried_giveaways
        # 改变的赠送，因为赠送的字段只有comment_count、entry_count、entered、available、update_timestamp会改变，所以只更新这几个字段
        updating_giveaway_fields: list[dict[str, Any]] = [
            {"id": new.id, "comment_count": new.comment_count, "entry_count": new.entry_count, "entered": new.entered,
             "available": new.available, "update_timestamp": new.update_timestamp}
            for new in fetched_giveaways
            if (old := queried_giveaway_dict.get(new.id)) and
               (new.comment_count != old.comment_count or new.entry_count != old.entry_count or
                new.entered != old.entered or new.available != old.available or
                new.update_timestamp != old.update_timestamp)
        ]
        # 只存在于数据库而不存在于SteamGifts返回的赠送，下列赠送不会出现在SteamGifts返回的赠送列表里：
        # 1. 用户屏蔽的游戏
        # 2. 用户曾经赢得的游戏
        # 3. 用户最近一次同步之前才拥有的游戏
        # 4. 被删除的赠送
        # 5. 将用户加入黑名单的创建者创建的赠送
        old_giveaway_fields: list[dict[str, Any]] = [
            {"id": g.id, "entry_count": g.entry_count, "entered": g.entered, "available": g.available}
            for g in queried_giveaways - fetched_giveaways
        ]
        with db_session() as session, session.begin():
            base_db_io.merge_all_without_relationship_by_sqlite(new_or_changed_users, session)
            if new_giveaways:
                session.execute(insert(Giveaway), entities2dict(new_giveaways))
            if updating_giveaway_fields:
                session.execute(update(Giveaway), updating_giveaway_fields)
            if old_giveaway_fields:
                session.execute(update(Giveaway), old_giveaway_fields)

    @staticmethod
    def _save_won_or_owned(won_or_owned_changed: set[SteamApp | SteamPackage]):
        """只保存SteamApp或SteamPackage的won_or_owned（改变的）列到数据库，不保存其他字段。"""
        if not won_or_owned_changed:
            return
        app_fields = [
            {"id_": app.id, "won_or_owned": app.won_or_owned}
            for app in won_or_owned_changed if isinstance(app, SteamApp)
        ]
        package_fields = [
            {"id_": package.id, "won_or_owned": package.won_or_owned}
            for package in won_or_owned_changed if isinstance(package, SteamPackage)
        ]
        with db_session() as session, session.begin():
            if app_fields:
                app_table = cast(SaTable, SteamApp.__table__)
                # stmt表达式中的update_timestamp=app_table.c.update_timestamp是用原本的update_timestamp列的值
                # 来设置update_timestamp，确保update_timestamp列的值不会改变
                stmt = update(app_table).where(app_table.c.id == bindparam('id_'))\
                    .values(won_or_owned=bindparam('won_or_owned'),
                            update_timestamp=app_table.c.update_timestamp)
                session.execute(stmt, app_fields)
            if package_fields:
                pkg_table = cast(SaTable, SteamPackage.__table__)
                stmt = update(pkg_table).where(pkg_table.c.id == bindparam('id_'))\
                    .values(won_or_owned=bindparam('won_or_owned'),
                            update_timestamp=pkg_table.c.update_timestamp)
                session.execute(stmt, package_fields)

    @staticmethod
    def _create_table() -> Table:
        """初始化要打印的赠送表。"""
        table = Table(box=box.SIMPLE)
        table.add_column("ID", width=8)
        # max_width=30，overflow="crop"，no_wrap=True，这3个参数组合在一起，可以让游戏名称超出30个字符时，
        # 只显示前30个字符，overflow="crop"表示超出长度截断，这里我们手动添加省略号，并且不换行。
        table.add_column("游戏名称", max_width=_GAME_NAME_WIDTH, justify="left", overflow="crop", no_wrap=True)
        table.add_column("Wilson score", width=12, justify="right")
        table.add_column("获奖概率", width=9, justify="right")
        table.add_column("评级", max_width=8, justify="right")
        table.add_column("操作", width=4, justify="left")
        table.add_column("剩余点数", max_width=8, justify="right")
        return table

    @staticmethod
    def _add_row(table: Table, giveaway: Giveaway, points: int):
    def _ellipsize(text: str | None, width: int) -> str | None:
        """如果text的长度超过width，则截断text，并在末尾添加省略号。"""
        if not text or cell_len(text) <= width:
            return text
        return set_cell_size(text, width - 3) + "..."

        """添加赠送行到表格。"""
        if giveaway.wilson_score > 0.9:
            score_color = "bright_cyan"
        elif giveaway.wilson_score > 0.8:
            score_color = "bright_green"
        elif giveaway.wilson_score > 0.6:
            score_color = "green"
        elif giveaway.wilson_score > 0.4:
            score_color = "bright_yellow"
        else:
            score_color = "bright_red"
        score_text = f"{0:>5d}" if giveaway.wilson_score == 0.0 else f"{giveaway.wilson_score:>5.3f}"
        rank_text = f"{0:>6d}" if giveaway.rank == 0.0 else f"{giveaway.rank * 1000:>6.1f}"
        table.add_row(
            str(giveaway.id),
            Bot._ellipsize(giveaway.name, _GAME_NAME_WIDTH),
            Text(text=score_text, style=Style(color=score_color)),
            f"{giveaway.winning_probability * 1000:>7.2f}‰",
            rank_text,
            "[bright_white]参加[/]" if giveaway.entered else "退出",
            f"{points:>3d}"
        )


if __name__ == '__main__':
    pass
