import logging
import re
from typing import Any, Collection

from httpx import Response

from src.config.log import NamedLogger
from src.object.auxiliary import IdName
# noinspection PyUnusedImports
from src.object.persistent.giveaway import Giveaway
from src.object.persistent.steam_app import SteamApp
from src.object.persistent.steam_package import SteamPackage
# noinspection PyUnusedImports
from src.object.persistent.user import User
from src.requests.non_browser_client import get_non_browser_client
from src.util.convertor import data_list2packages
from src.util.exceptions import PauseNeededException


class _SteamClient:
    """与Steam进行请求交互的客户端"""
    _LOGGER: logging.Logger = NamedLogger()
    _APP_HEADER_URLS = [
        "https://shared.cdn.queniuqe.com/store_item_assets/steam/apps/{}/header.jpg",
        "https://shared.st.dl.eccdnx.com/store_item_assets/steam/apps/{}/header.jpg",
        "https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{}/header.jpg",
        "https://shared.cloudflare.steamstatic.com/store_item_assets/steam/apps/{}/header.jpg",
        "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{}/header.jpg",
        "https://cdn.akamai.steamstatic.com/steam/apps/{}/header.jpg",
        "https://cdn.cloudflare.steamstatic.com/steam/apps/{}/header.jpg",
        "https://cdn.fastly.steamstatic.com/steam/apps/{}/header.jpg",
        "https://steamcdn-a.akamaihd.net/steam/apps/{}/header.jpg",
        "https://media.steampowered.com/steam/apps/{}/header.jpg"
    ]   # 获取Steam App封面图片的URL，用于判断Steam App是否存在
    _SUB_HEADER_URLS = [
        "https://shared.cdn.queniuqe.com/store_item_assets/steam/subs/{}/header_586x192.jpg",
        "https://shared.st.dl.eccdnx.com/store_item_assets/steam/subs/{}/header_586x192.jpg",
        "https://shared.akamai.steamstatic.com/store_item_assets/steam/subs/{}/header_586x192.jpg",
        "https://shared.cloudflare.steamstatic.com/store_item_assets/steam/subs/{}/header_586x192.jpg",
        "https://shared.fastly.steamstatic.com/store_item_assets/steam/subs/{}/header_586x192.jpg",
        "https://cdn.akamai.steamstatic.com/steam/subs/{}/header_586x192.jpg",
        "https://cdn.cloudflare.steamstatic.com/steam/subs/{}/header_586x192.jpg",
        "https://cdn.fastly.steamstatic.com/steam/subs/{}/header_586x192.jpg",
        "https://steamcdn-a.akamaihd.net/steam/subs/{}/header_586x192.jpg",
        "https://media.steampowered.com/steam/subs/{}/header_586x192.jpg"
    ]   # 获取Steam Package封面图片的URL，用于判断Steam Package是否存在
    _PLAYER_COUNT_URL = 'https://api.steampowered.com/ISteamUserStats/GetNumberOfCurrentPlayers/v1/'    # 获取Steam App当前玩家数，辅助判断Steam App是否存在
    _COMMUNITY_URL = "https://steamcommunity.com/app/{}/"   # Steam App社区页面，用于获取Steam App的name字段
    _APP_DETAILS_URL = "https://store.steampowered.com/api/appdetails"  # 获取Steam App详情，限流200次/5分钟
    _APP_VIEWS_URL = "https://store.steampowered.com/ajaxappreviews/{}" # 获取Steam App评价
    _PACKAGES_DETAILS_URL = "https://store.steampowered.com/actions/ajaxresolvepackages"    # 批量获取Steam Package详情，一次最多获取200个
    _PACKAGE_CHUNK_SIZE: int = 200
    _COUNTRY_CODES = ("cn", "hk", "mo", "tw", "sg", "us")
    _RESPONSE_LANGUAGE_PARAM = {'l': 'schinese'}
    _APP_VIEWS_PARAMS: dict[str, str] = {
        'day_range': '0',   # 查询最近若干天的评价，0表示不限制时间
        'filter_offtopic_activity': '0',    # 是否过滤离题评价，0表示不过滤，1表示过滤
        'purchase_type': 'all', # 评价者的购买方式，all表示所有，steam表示Steam购买，non_steam_purchase表示非Steam购买
        'use_review_quality': '0',  # 是否将垃圾评论放其他评论后面，0表示按照投票权重排序，1表示将垃圾评论放其他评论后面
        'language': 'all',  # 评价撰写的语言，使用“,”分隔，all表示所有语言
        'num_per_page': '1',    # 每页评价数量，1表示获取1页仅显示1条评价，这里使用1条评价是因为不需要获取具体评价，而1是这个参数的最小值
        'l': 'schinese',    # 响应内容显示的语言，schinese表示简体中文
    }
    _APP_NAME_REGEX: re.Pattern = re.compile(r'<title>.+:: (.*)</title>')

    def __init__(self):
        self._client = get_non_browser_client()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self._client.close()

    def fetch_steam_app(self, id_or_id_name: int | IdName) -> SteamApp | None:
        """
        获取Steam App详情
        :param id_or_id_name: Steam App ID或名字对象
        :return: Steam App详情
        """
        id_, name = id_or_id_name if isinstance(id_or_id_name, IdName) else (id_or_id_name, None)
        app_views = self._fetch_app_views(id_)
        if not app_views:
            if not name:
                name = self._fetch_app_name(id_)
                if name is None:
                    if not self._check_app_exists(id_):
                        _SteamClient._LOGGER.warning(f"未能获取Steam App-{id_}评价：该App不存在或已删除")
                        return None
            steam_app = SteamApp(id=id_, name=name, total_positive=0, total_reviews=0, available=False)
            _SteamClient._LOGGER.warning(f"未能获取Steam App-{id_}评价：该App已从Steam商店删除，将以{steam_app}保存到数据库中")
            return steam_app
        total_positive = app_views["query_summary"]["total_positive"]
        total_reviews = app_views["query_summary"]["total_reviews"]
        app_details = self._fetch_app_details(id_)
        if not app_details:
            if not name:
                name = self._fetch_app_name(id_)
            steam_app = SteamApp(id=id_, name=name, total_positive=total_positive, total_reviews=total_reviews,
                                 available=False)
            _SteamClient._LOGGER.warning(f"未能获取Steam App-{id_}详情：该App已从Steam商店删除，将以{steam_app}保存到数据库中")
            return steam_app
        steam_app = SteamApp(id=id_, name=app_details["name"], type=app_details["type"], total_positive=total_positive,
                             total_reviews=total_reviews)
        _SteamClient._LOGGER.info(f"成功获取{steam_app}")
        return steam_app

    def fetch_steam_apps(self, id_or_id_names: Collection[int | IdName]) -> list[SteamApp]:
        """
        批量获取Steam App详情
        :param id_or_id_names: Steam App ID和名字的集合
        :return: Steam App详情列表
        """
        if not id_or_id_names:
            return []
        steam_apps: list[SteamApp] = [
            app for id_or_id_name in id_or_id_names if (app := self.fetch_steam_app(id_or_id_name)) is not None
        ]
        ids: list[int] = [
            id_or_id_name.id if isinstance(id_or_id_name, IdName) else id_or_id_name for id_or_id_name in id_or_id_names
        ]
        _SteamClient._LOGGER.info(f"批量请求Steam App {ids}，获取到{len(steam_apps)}/{len(id_or_id_names)}个实体类")
        return steam_apps

    def fetch_steam_packages(self, id_or_id_names: Collection[int | IdName]) -> list[SteamPackage]:
        """
        批量获取Steam Package详情
        :param id_or_id_names: Steam Package ID和名字的集合
        :return: Steam Package详情列表
        """
        if not id_or_id_names:
            return []
        ids: list[int] = [
            id_or_id_name.id if isinstance(id_or_id_name, IdName) else id_or_id_name for id_or_id_name in id_or_id_names
        ]
        all_steam_packages: list[SteamPackage] = []
        for i in range(0, len(ids), _SteamClient._PACKAGE_CHUNK_SIZE):
            not_retrieved_ids: list[int] = ids[i: i + _SteamClient._PACKAGE_CHUNK_SIZE]
            params: dict[str, Any] = {"packageids": ','.join(map(str, not_retrieved_ids))} | \
                                     _SteamClient._RESPONSE_LANGUAGE_PARAM
            for cc in _SteamClient._COUNTRY_CODES:
                params['cc'] = cc
                response = self._client.get(_SteamClient._PACKAGES_DETAILS_URL, params=params)
                if response.is_success:
                    data_list: list[dict[str, Any]] = response.json()
                    if not data_list:
                        continue
                    current_packages: list[SteamPackage] = data_list2packages(data_list)
                    all_steam_packages.extend(current_packages)
                    if len(data_list) == len(not_retrieved_ids):
                        break
                    retrieved_ids: set[int] = {p.id for p in current_packages}
                    not_retrieved_ids = [id_ for id_ in not_retrieved_ids if id_ not in retrieved_ids]
                    params["packageids"] = ','.join(map(str, not_retrieved_ids))
        retrieved_ids: set[int] = {p.id for p in all_steam_packages}
        not_retrieved_packages: list[SteamPackage] = []
        for id_or_id_name in id_or_id_names:
            id_, name = id_or_id_name if isinstance(id_or_id_name, IdName) else (id_or_id_name, None)
            if id_ not in retrieved_ids:
                if self._check_package_exists(id_):
                    not_retrieved_packages.append(SteamPackage(id_=id_, name=name, appids=[], available=False))
        all_steam_packages.extend(not_retrieved_packages)
        _SteamClient._LOGGER.info(f"批量请求Steam Package {ids}，获取到{len(all_steam_packages)}/{len(ids)}个详情\n"
                                  f"{'\n'.join(map(str, all_steam_packages))}")
        return all_steam_packages

    def _fetch_app_details(self, id_: int) -> dict[str, Any] | None:
        """
        获取Steam App的详情
        :param id_: Steam App ID
        :return: Steam App详情
        """
        params: dict[str, Any] = {"appids": id_} | _SteamClient._RESPONSE_LANGUAGE_PARAM
        for cc in _SteamClient._COUNTRY_CODES:
            params["cc"] = cc
            response = self._client.get(_SteamClient._APP_DETAILS_URL, params=params)
            if response.is_success:
                data = response.json()
                id_str = str(id_)
                if data[id_str]["success"]:
                    return data[id_str]["data"]
                _SteamClient._LOGGER.warning(f"获取Steam App {id_}@{cc}详情失败：在{cc}地区不允许访问、不存在或已删除")
        return None

    def _fetch_app_views(self, id_: int) -> dict[str, Any] | None:
        """
        获取Steam App的评价数据
        :param id_: Steam App ID
        :return: Steam App评价数据
        """
        url: str = _SteamClient._APP_VIEWS_URL.format(id_)
        response: Response = self._client.get(url, params=_SteamClient._APP_VIEWS_PARAMS)
        if response.status_code == 200 and (data := response.json())['success'] == 1:
            return data
        elif response.status_code == 403 and is_steam_app_reviews_rate_limited(response):
                raise PauseNeededException(PAUSE_MINUTES_STEAM_API_LIMITED * 60,
                                           f"请求频率过高，获取Steam App评价@({id_})被限流")
        return None

    def _check_app_exists(self, id_: int) -> bool:
        """
        检查id对应的Steam App是否存在
        :param id_: Steam App ID
        :return: Steam App是否存在
        """
        for header_url in _SteamClient._APP_HEADER_URLS:
            response: Response = self._client.head(header_url.format(id_))
            if (response.status_code == 200 or response.status_code == 304) and \
                    'image/' in response.headers['Content-Type']:
                return True
        # origin参数模仿真实浏览器调用（见SteamDatabase/BrowserExtension的FetchSteamApiCurrentPlayers）：
        # 该接口只有在带origin=<Steam域>时才返回Access-Control-Allow-Origin，带上可使请求特征与实际调用一致
        params = {'appid': id_, 'origin': 'https://store.steampowered.com'}
        response: Response = self._client.get(_SteamClient._PLAYER_COUNT_URL, params=params)
        return response.status_code == 200 and response.json()['response']['result'] == 1

    def _fetch_app_name(self, id_: int) -> str | None:
        """
        获取Steam App的名字
        :param id_: Steam App ID
        :return: Steam App的名字
        """
        url: str = _SteamClient._COMMUNITY_URL.format(id_)
        response: Response = self._client.get(url)
        if response.is_success:
            data: str = response.text
            match: re.Match | None = _SteamClient._APP_NAME_REGEX.search(data)
            if match:
                return match.group(1)
        return None

    def _check_package_exists(self, id_: int) -> bool:
        """
        检查id对应的Steam Package是否存在
        :param id_: Steam Package ID
        :return: Steam Package是否存在
        """
        for header_url in _SteamClient._SUB_HEADER_URLS:
            response: Response = self._client.head(header_url.format(id_))
            if (response.status_code == 200 or response.status_code == 304) and \
                    'image/' in response.headers['Content-Type']:
                return True
        return False


_STEAM_CLIENT: _SteamClient | None = None

def get_steam_client() -> _SteamClient:
    global _STEAM_CLIENT
    if _STEAM_CLIENT is None:
        _STEAM_CLIENT = _SteamClient()
    # noinspection PyTypeChecker
    return _STEAM_CLIENT

if __name__ == "__main__":
    pass
