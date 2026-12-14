import logging
import time
from json import JSONDecodeError
from typing import Any

from bs4 import BeautifulSoup, Tag
from httpx import Response

from src.config.log import NamedLogger
from src.object.persistent.giveaway import Giveaway
from src.object.persistent.status import Status
# noinspection PyUnusedImports
from src.object.persistent.steam_app import SteamApp
# noinspection PyUnusedImports
from src.object.persistent.steam_package import SteamPackage
# noinspection PyUnusedImports
from src.object.persistent.user import User
from src.object.value import GiveawayData
from src.persistence.config_io import ConfigIO, PHPSESSID
from src.persistence.status_io import StatusIO
from src.requests.non_browser_client import get_non_browser_client
from src.util.convertor import data2giveaway


class _SteamGiftsClient:
    """与SteamGifts进行请求交互的客户端"""
    _LOGGER: logging.Logger = NamedLogger()
    _STEAMGIFTS_HOMEPAGE_URL = "https://www.steamgifts.com/"
    _GIVEAWAY_LIST_URL = "https://www.steamgifts.com/giveaways/search"
    _INSERT_DELETE_ENTRY_URL = "https://www.steamgifts.com/ajax.php"
    _USERNAME_SELECTOR = "div.nav__button-container.nav__button-container--notification > a.nav__avatar-outer-wrap"
    _POINTS_SELECTOR = "div.nav__right-container > div.nav__button-container > a.nav__button.nav__button--is-dropdown" \
                       " > span.nav__points"
    _XSRF_SELECTOR = "div.popup.popup--hide-games > form > input[name='xsrf_token']"

    def __init__(self):
        """
        初始化SteamGifts客户端流程
        1. 尝试从本地文件读取cookie、_xsrf_token、points、points_update_timestamp
        2. 如果本地文件存在上述值，将cookie应用在_client中，_xsrf_token、points、points_update_timestamp赋值到此类相应字段
        3. 使用_client获取首页soup，更新_index_soup字段，从首页soup中获取登录状态
        4. 如果登录状态为已登录，更新_points、_points_update_timestamp、_index_update_timestamp、_xsrf_token字段
        """
        self._client = get_non_browser_client()
        self._status: Status = StatusIO.load()
        self._index_soup: BeautifulSoup | None = None
        self._load_config_session_id()
        if self.logged_in_steamgifts:
            self._status: Status = _SteamGiftsClient._resolve_status(self._index_soup)
        else:
            self._update_status()
        self.save_status()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.save_status()
        self._client.close()

    def fetch_all_giveaways(self) -> list[Giveaway]:
        """
        从SteamGifts网站获取所有赠送列表
        :return: 赠送列表
        """
        _SteamGiftsClient._LOGGER.info("请求所有赠送列表")
        all_giveaway_data: list[GiveawayData] = []
        params = {"format": "json", "page": 1}
        while True:
            response = self._client.get(_SteamGiftsClient._GIVEAWAY_LIST_URL, params=params)
            if not response.is_success:
                _SteamGiftsClient._LOGGER.error("请求赠送列表失败")
                response.raise_for_status()
                break
            data = response.json()
            if not data["success"]:
                line: str = "-" * 7
                _SteamGiftsClient._LOGGER.error(f"获取赠送列表失败\n{line}响应体开始{line}\n{data}\n{line}响应体结束{line}")
                break
            current_giveaway_data = data["results"]
            all_giveaway_data.extend(current_giveaway_data)
            # 如果当前页数据小于per_page，说明已经到达赠送列表最后一页，应当退出循环
            if len(current_giveaway_data) < data["per_page"]:
                break
            params["page"] += 1
        giveaways: list[Giveaway] = [data2giveaway(data) for data in all_giveaway_data]
        _SteamGiftsClient._LOGGER.info(f"获取到{len(giveaways)}个赠送")
        return giveaways

    def toggle_entered(self, giveaway: Giveaway) -> bool:
        """
        反转赠送的状态：如果已参加，就退出，如果未参加，就参加
        :param giveaway: 赠送对象
        :return: 是否成功
        """
        return self.toggle_entered_in_homepage(giveaway)

    def toggle_entered_in_giveaway_details(self, giveaway: Giveaway) -> bool:
        """
        反转赠送的状态：如果已参加，就退出，如果未参加，就参加
        :param giveaway: 赠送对象
        :return: 是否成功
        """
        inserting: bool = not giveaway.entered    # 是否参加赠送的标识：如果未参加赠送，就参加，如果已参加赠送，就退出
        form_data = {"xsrf_token": self._status['xsrf_token'], "do": "entry_insert" if inserting else "entry_delete",
                     "code": giveaway.code}
        response = self._client.post(_SteamGiftsClient._INSERT_DELETE_ENTRY_URL, data=form_data,
                                     headers={"Referer": giveaway.link})
        return self._handle_response(inserting, giveaway, response)

    def toggle_entered_in_homepage(self, giveaway: Giveaway) -> bool:
        """
        反转赠送的状态：如果已参加，就退出，如果未参加，就参加
        :param giveaway: 赠送对象
        :return: 是否成功
        """
        inserting = not giveaway.entered    # 是否参加赠送的标识：如果未参加赠送，就参加，如果已参加赠送，就退出
        form_data = {"xsrf_token": self._status['xsrf_token'], "do": "entry_insert" if inserting else "entry_delete",
                     "code": giveaway.code}
        response = self._client.post(_SteamGiftsClient._INSERT_DELETE_ENTRY_URL, data=form_data, multipart=True)
        return self._handle_response(inserting, giveaway, response)

    def _handle_response(self, inserting: bool, giveaway: Giveaway, response: Response) -> bool:
        """
        解析参赠响应，更新赠送状态，打印日志
        :param inserting: 是否参加
        :param giveaway: 赠送对象
        :param response: 响应对象
        :return: 是否成功
        """
        # 参加赠送的响应分类
        # 1. 参加成功
        #    {"type":"success","entry_count":"387","points":"128"}
        # 2. 参加失败（已参加）（比参加成功少了entry_count字段）
        #    {"type":"success","points":"128"}
        # 3. 参加失败: 点数不足
        #    {"type":"error","msg":"Not Enough Points","points":"154"}
        # 4. 参加失败: 已赢得相同游戏
        #    {"type":"error","msg":"Previously Won","points":"154"}
        # 5. 参加失败: 游戏已存在于账户中
        #    {"type":"error","msg":"Exists in Account","points":"154"}
        # 6. 参加失败: 创建者不能参加赠送或赠送过期/删除？
        #    {"type":"error","msg":"Error","points":"154"}
        # 退出赠送的响应分类
        # 1. 退出成功
        #    {"type":"success","entry_count":"385","points":"148"}
        # 2. 退出失败（已退出）（比退出成功少了entry_count字段）
        #    {"type":"success","points":"148"}
        # 3. 退出失败: 赠送过期/删除？
        #    {"type":"error","msg":"Error","points":"134"}
        line: str = "-" * 7
        name_url = f"<{giveaway.name}> [{giveaway.link}]"
        operate_giveaway: str = ("参加" if inserting else "退出") + name_url
        if not response.content:
            _SteamGiftsClient._LOGGER.warning(f"未能{operate_giveaway} - csrf_token错误")
            self._update_status()
            return False
        if response.status_code == 520:
            _SteamGiftsClient._LOGGER.error(f"未能{operate_giveaway} - 网站服务暂时不可用")
            return False
        try:
            data = response.json()
        except JSONDecodeError:
            _SteamGiftsClient._LOGGER.error(f"未能{operate_giveaway} - 响应体解析失败"
                         f"\n{line}响应体开始{line}\n{response.text}\n{line}响应体结束{line}")
            return False
        formated_response: str = f"{line}响应体开始{line}\n{data}\n{line}响应体结束{line}"
        operate_giveaway_and_response: str = f"{operate_giveaway}\n{formated_response}"
        if data["type"] == "success":
            giveaway.update_timestamp = int(time.time())
            giveaway.entered = inserting
            self.points = int(data["points"])
            if "entry_count" in data:
                giveaway.entry_count = int(str(data["entry_count"]).replace(",", ""))
                _SteamGiftsClient._LOGGER.info(f"成功{operate_giveaway}\n剩余点数{self.points:>4d}  "
                                               f"Wilson评分{giveaway.wilson_score:>6.3f}  "
                                               f"中奖概率{giveaway.winning_probability * 1000:>7.2f}‰  "
                                               f"评级{giveaway.rank * 1000:>7.1f}")
            else:
                _SteamGiftsClient._LOGGER.warning(f"未能{operate_giveaway} - {'已参加' if inserting else '未参加'}\n"
                                                  f"剩余点数{self.points:>4d}  "
                                                  f"Wilson评分{giveaway.wilson_score:>6.3f}  "
                                                  f"中奖概率{giveaway.winning_probability * 1000:>7.2f}‰  "
                                                  f"评级{giveaway.rank * 1000:>7.1f}")
            return True
        elif data["type"] == "error":
            self.points = int(data["points"])
            if inserting:
                if (msg := data.get("msg")) == "Not Enough Points":
                    # FIXME 当请求成功发出，服务端记录成功参赠并扣除点数，
                    #  但如果超时没收到响应就会再次发出相同请求，本次请求参赠可能会点数会不足，
                    #  导致返回msg: "Not Enough Points"。此时服务端赠送状态为已参赠，而本地记录的giveaway.entered为False。
                    _SteamGiftsClient._LOGGER.warning(f"未能{operate_giveaway} - 点数不足，当前点数{self.points}，"
                                                      f"需要{giveaway.points}点数")
                elif msg == "Previously Won":
                    _SteamGiftsClient._LOGGER.info(f"未能{operate_giveaway} - 之前已赢得此游戏")
                    giveaway.won_or_owned = True
                elif msg == "Exists in Account":
                    _SteamGiftsClient._LOGGER.info(f"未能{operate_giveaway} - 已拥有此游戏")
                    giveaway.won_or_owned = True
                elif msg == "Error":
                    _SteamGiftsClient._LOGGER.warning(f"未能{operate_giveaway} - 创建者不能参加赠送或赠送过期/删除\n"
                                                      f"{formated_response}")
                    giveaway.available = False
                else:
                    _SteamGiftsClient._LOGGER.error(f"未预期的未能{operate_giveaway_and_response}")
            else:
                _SteamGiftsClient._LOGGER.warning(f"未能{operate_giveaway} - 赠送过期或删除\n{formated_response}")
        else:
            _SteamGiftsClient._LOGGER.error(f"未预期的未能{operate_giveaway_and_response}")
        return False

    def _load_config_session_id(self):
        """
        1. 从配置文件中读取PHPSESSID到self._client
        2. 如果配置文件中的PHPSESSID无效，则使用之前使用过的PHPSESSID
        """
        config: dict[str, Any] = ConfigIO.load()
        config_phpsessid: str | None = config.get(PHPSESSID)
        cookie_file_phpsessid = self._client.get_cookie(PHPSESSID, domain=".www.steamgifts.com", path="/")
        if config_phpsessid and cookie_file_phpsessid != config_phpsessid:
            self._client.set_cookie(PHPSESSID, config_phpsessid, domain=".www.steamgifts.com", path="/")
            if not self._fetch_login_status():
                _SteamGiftsClient._LOGGER.error(f'{ConfigIO.CONFIG_PATH}中配置的PHPSESSID: "{config_phpsessid}"无效')
                self._index_soup = None
                if cookie_file_phpsessid:
                    self._client.set_cookie(PHPSESSID, cookie_file_phpsessid, domain=".www.steamgifts.com", path="/")
                else:
                    self._client.delete_cookie(PHPSESSID, domain=".www.steamgifts.com", path="/")

    def update_points(self):
        if time.time() - self._status['points_update_timestamp'] > 10 * 60:
            self._update_status()

    def save_status(self):
        """保存用户状态，包括用户名、积分和xsrf token"""
        StatusIO.save(self._status)

    def _update_status(self):
        """更新用户状态，包括积分和xsrf token"""
        self._ensure_login()
        self._status: Status = _SteamGiftsClient._resolve_status(self._index_soup)

    def _ensure_login(self):
        while not self._fetch_login_status():
            _SteamGiftsClient._LOGGER.warning("尚未登录SteamGifts，请求用户登录")
            self.input_session_cookie()

    def input_session_cookie(self):
        """更新SessionCookie，用于登录SteamGifts网站"""
        session_id = input("请按以下步骤获取并输入PHPSESSID\n"
                           "1. 在浏览器登录SteamGifts网站[https://www.steamgifts.com]\n"
                           "2. 按[F12]键打开浏览器开发者工具\n"
                           "3. 点击[存储]切换到存储页面\n"
                           "4. 点击[Cookie]左侧的三角形以显示网址[https://www.steamgifts.com]\n"
                           "5. 点击网址[https://www.steamgifts.com]将会显示Cookie\n"
                           "6. 复制PHPSESSID右侧的Cookie值并在此处粘贴：")
        while not ConfigIO.validate_phpsessid(session_id):
            session_id = input("SessionId格式不正确，应为48位小写字母、数字的组合，请检查后重新输入：")
        self._client.set_cookie(PHPSESSID, session_id, domain=".www.steamgifts.com", path="/")

    @property
    def logged_in_steamgifts(self) -> bool:
        return self._index_soup is not None and self._index_soup.select_one(_SteamGiftsClient._USERNAME_SELECTOR) is not None

    def _fetch_login_status(self):
        self._index_soup = self._fetch_index_soup()
        return self.logged_in_steamgifts

    @property
    def points(self) -> int:
        """
        返回SteamGifts点数
        用户点数每15分钟增长6点，当用户点数大于或等于400时不再增长
        """
        return min(self._status['points'] + (int(time.time()) - self._status['points_update_timestamp']) // (15 * 60) * 6, 400)

    @points.setter
    def points(self, points: int):
        self._status['points'] = points
        self._status['points_update_timestamp'] = int(time.time())

    def _fetch_index_soup(self):
        response = self._client.get(_SteamGiftsClient._STEAMGIFTS_HOMEPAGE_URL)
        return BeautifulSoup(response.text, "html.parser")

    @classmethod
    def _resolve_status(cls, index_soup: BeautifulSoup | None) -> Status:
        """从首页提取用户状态，包括用户名、xsrf token和积分"""
        if index_soup is None:
            raise Exception("无法解析空的首页")
        status: Status = {
            'username': None,
            'xsrf_token': None,
            'points': -1,
            'points_update_timestamp': int(time.time())
        }
        username_tag: Tag | None = index_soup.select_one(cls._USERNAME_SELECTOR)
        if username_tag is None or not username_tag.has_attr("href"):
            raise Exception("未在网页中找到用户名")
        href: str = str(username_tag.get("href"))
        if not href.startswith("/user/"):
            raise Exception(f"href属性值\"{href}\"不符合/user/[username]格式")
        status['username'] = href.removeprefix("/user/")
        xsrf_token_tag: Tag | None = index_soup.select_one(cls._XSRF_SELECTOR)
        if xsrf_token_tag is None:
            raise Exception("未在网页中找到xsrf token")
        status['xsrf_token'] = str(xsrf_token_tag.get("value"))
        points_tag: Tag | None = index_soup.select_one(cls._POINTS_SELECTOR)
        if points_tag is None:
            raise Exception("未在网页中找到积分")
        status['points'] = int(points_tag.text)
        status['points_update_timestamp'] = int(time.time())
        return status

_STEAMGIFTS_CLIENT: _SteamGiftsClient | None = None

def get_steamgifts_client() -> _SteamGiftsClient:
    global _STEAMGIFTS_CLIENT
    if _STEAMGIFTS_CLIENT is None:
        _STEAMGIFTS_CLIENT = _SteamGiftsClient()
    # noinspection PyTypeChecker
    return _STEAMGIFTS_CLIENT

if __name__ == "__main__":
    pass
