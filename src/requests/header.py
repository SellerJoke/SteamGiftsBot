import logging
import re
from abc import ABC, abstractmethod

from httpx import Request

from src.config.log import NamedLogger


# 此文件用于给特定请求提供请求头

class _RequestMatcher(ABC):
    """用于判断请求是否匹配"""

    @abstractmethod
    def match(self, request: Request) -> bool:
        """
        判断当前请求是否匹配
        :param request: 待匹配的请求
        :return: 如果匹配则返回True，否则返回False
        """


class _MethodMatcher(_RequestMatcher):
    """用于判断请求的方法是否匹配"""

    def __init__(self, method: str):
        self._method = method.upper()

    def match(self, request: Request) -> bool:
        return request.method.upper() == self._method


class _UrlMatcher(_RequestMatcher):
    """用于判断url是否匹配"""

    def __init__(self, url_pattern: str | re.Pattern[str]):
        self._pattern = url_pattern

    def match(self, request: Request) -> bool:
        url = request.url.host + request.url.path
        if isinstance(self._pattern, str):
            return url.find(self._pattern) != -1
        return bool(self._pattern.search(url))


class _ParamsMatcher(_RequestMatcher):
    """用于判断请求的查询参数是否匹配"""

    def __init__(self, patterns: dict[str, None | str | re.Pattern[str] | list[str | re.Pattern[str]]]):
        self._patterns = patterns

    def match(self, request: Request) -> bool:
        params = request.url.params
        for key, value in self._patterns.items():
            if key not in params:
                return False
            if value is None:
                continue
            for pattern in value if isinstance(value, list) else [value]:
                if isinstance(pattern, str):
                    if params[key] != pattern:
                        return False
                elif isinstance(pattern, re.Pattern):
                    if not pattern.search(params[key]):
                        return False
        return True


class _HeaderMatcher(_RequestMatcher):
    """用于判断请求头是否匹配"""

    def __init__(self, patterns: dict[str, None | str | re.Pattern[str]]):
        self._patterns = patterns

    def match(self, request: Request) -> bool:
        headers = request.headers
        for key, value in self._patterns.items():
            if key not in headers:
                return False
            if value is None:
                continue
            if isinstance(value, str):
                if headers[key] != value:
                    return False
            elif isinstance(value, re.Pattern):
                if not value.search(headers[key]):
                    return False
        return True


class _HeadersPicker:
    """用于根据请求获取对应的请求头"""

    def __init__(self, name: str, headers: dict[str, str], *matchers: _RequestMatcher):
        self.name = name
        self._headers = headers
        self._matchers = matchers

    def match(self, request: Request) -> bool:
        for matcher in self._matchers:
            if not matcher.match(request):
                return False
        return True

    @property
    def headers(self) -> dict[str, str]:
        return self._headers.copy()

    def __str__(self):
        return f"{self.__class__.__name__}[name=({self.name}), headers=({self._headers})]"


class Header:
    """请求头管理类，根据请求获取对应的请求头"""
    _LOGGER: logging.Logger = NamedLogger()

    _COMMON_HEADERS: dict[str, str] = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:147.0) Gecko/20100101 Firefox/147.0",
        "Accept-Language": "zh-CN,zh;q=0.9,zh-TW;q=0.8,zh-HK;q=0.7,en-US;q=0.6,en;q=0.5",
        "Accept-Encoding": "gzip, deflate, br, zstd",
        "Sec-GPC": "1",
        "Connection": "keep-alive",
    }

    _REQUEST_HEADERS_PICKERS = [
        _HeadersPicker(
            "SteamAppDetails",
            {
                # 依据（已核对源码）：AugmentedSteam 的 Background/Modules/Store/SteamStoreApi.ts 中
                #  fetchAppDetails() 用 fetch("https://store.steampowered.com/api/appdetails/",
                #  {credentials:"include"}) 调用本接口，未设置任何自定义请求头，
                #  故 Accept 由浏览器补为 */*，且不带 Referer
                # 说明：该调用发生在扩展后台，浏览器给扩展后台请求生成的 Sec-Fetch-Site 具体值未经抓包确认，
                #  此处按“商店页同源fetch”给出（该接口的ACAO白名单覆盖 store/checkout/community/help 等Steam域）
                # 注意：直接访问接口地址得到的是“文档导航”型请求头（Sec-Fetch-Dest=document、
                #  Sec-Fetch-Mode=navigate、Sec-Fetch-User=?1、Upgrade-Insecure-Requests=1），
                #  程序化调用不会产生文档导航，该组合本身就是机器人特征，故一律不用
                "Accept": "*/*",
                "Sec-Fetch-Dest": "empty",
                "Sec-Fetch-Mode": "cors",
                "Sec-Fetch-Site": "same-origin",
            },
            _MethodMatcher("GET"),
            _UrlMatcher("store.steampowered.com/api/appdetails"),
            _ParamsMatcher({"appids": re.compile(r"^[0-9]{1,30}$")}),
        ),
        _HeadersPicker(
            "SteamRating",
            {
                # 此请求是用浏览器打开Steam App商店页下滑到测评时看到浏览器自己发出的，可靠性100%
                # FIXME 浏览器的实际请求头还带一个Referer，指向app的商店页，但这个网址最后的游戏名拼起来比较困难，
                #  所以暂时不考虑，下面请求类似
                "Accept": "*/*",
                "Priority": "u=4",
                "Sec-Fetch-Dest": "empty",
                "Sec-Fetch-Mode": "cors",
                "Sec-Fetch-Site": "same-origin",
                "Sec-Fetch-User": "?1",
                "Upgrade-Insecure-Requests": "1",
                "TE": "trailers",
            },
            _MethodMatcher("GET"),
            _UrlMatcher(re.compile(r"store\.steampowered\.com/ajaxappreviews/[0-9]{1,30}")),
        ),
        _HeadersPicker(
            "SteamPackageDetails",
            {
                # 此请求是用浏览器打开Steam Package商店页，看到浏览器AugmentedSteam扩展发出的，比较可靠
                # FIXME 省略请求头Referer，Referer的值为https://store.steampowered.com/sub/:packageid/，
                #  可以在访问此接口时传入Referer请求头，但是目前没有代码使用此接口，所以暂时不管了
                "Accept": "*/*",
                "Priority": "u=4",
                "Sec-Fetch-Dest": "empty",
                "Sec-Fetch-Mode": "cors",
                "Sec-Fetch-Site": "same-origin",
                "TE": "trailers",
            },
            _MethodMatcher("GET"),
            _UrlMatcher("store.steampowered.com/api/packagedetails"),
            _ParamsMatcher({"packageids": re.compile(r"^[0-9]{1,30}$")}),
        ),
        _HeadersPicker(
            "SteamPackageDetailsList",
            {
                # AI探测结论：该接口未被商店首页/app页/榜单页/购物车页的JS引用（已全量抓取这些页面的script逐个搜索），
                #  公开代码中唯一的调用方是服务端程序（dukeofsussex/SteamWatch，axios风格），
                #  即目前没有已知的浏览器调用方
                # 因此下面这套“商店页同源fetch”请求头是推断而非抓包实证，仅保证组合自洽：
                #  非文档导航、不带Referer（真实同源fetch通常带Referer）
                # FIXME 若日后抓到真实调用，应以实证为准
                "Accept": "*/*",
                "Sec-Fetch-Dest": "empty",
                "Sec-Fetch-Mode": "cors",
                "Sec-Fetch-Site": "same-origin",
            },
            _MethodMatcher("GET"),
            _UrlMatcher("store.steampowered.com/actions/ajaxresolvepackages"),
            _ParamsMatcher({"packageids": re.compile(r"^[0-9]{1,30}(,[0-9]{1,30})*$")}),
        ),
        _HeadersPicker(
            "SteamCommunity",
            {
                # 此请求头是在浏览器访问Steam 社区页面时真实发出的请求的请求头，可靠性100%
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Priority": "u=0, i",
                "Sec-Fetch-Dest": "document",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Site": "none",
                "Sec-Fetch-User": "?1",
                "Upgrade-Insecure-Requests": "1",
            },
            _MethodMatcher("GET"),
            _UrlMatcher(re.compile(r"steamcommunity\.com/app/[0-9]{1,30}")),
        ),
        _HeadersPicker(
            "SteamAppPlayerCount",
            {
                # 此请求头是用浏览器打开Steam App商店页，看到浏览器AugmentedSteam扩展发出的，比较可靠
                "Accept": "application/json",
                "Origin": "https://store.steampowered.com",
                "Priority": "u=4",
                "Referer": "https://store.steampowered.com/",
                "Sec-Fetch-Dest": "empty",
                "Sec-Fetch-Mode": "cors",
                "Sec-Fetch-Site": "same-site",
            },
            _MethodMatcher("GET"),
            _UrlMatcher("api.steampowered.com/ISteamUserStats/GetNumberOfCurrentPlayers/v1"),
            _ParamsMatcher({"appid": re.compile(r"^[0-9]{1,30}$")}),
        ),
        _HeadersPicker(
            "SteamAppHeaderPic",
            {
                # 此请求头是在浏览器访问商店App页面时真实发出的图片请求的请求头，可靠性100%
                "Accept": "image/avif,image/webp,image/png,image/svg+xml,image/*;q=0.8,*/*;q=0.5",
                "Priority": "u=5, i",
                "Referer": "https://store.steampowered.com/",
                "Sec-Fetch-Dest": "image",
                "Sec-Fetch-Mode": "no-cors",
                "Sec-Fetch-Site": "cross-site",
                "Sec-Fetch-Storage-Access": "none",
                "TE": "trailers",
            },
            _MethodMatcher("HEAD"),
            # 下面的url正则表达式匹配的url示例如下：
            # 1. shared.cdn.queniuqe.com/store_item_assets/steam/apps/440/header.jpg
            # 2. shared.st.dl.eccdnx.com/store_item_assets/steam/apps/440/header.jpg
            # 3. shared.akamai.steamstatic.com/store_item_assets/steam/apps/440/header.jpg
            # 4. shared.cloudflare.steamstatic.com/store_item_assets/steam/apps/440/header.jpg
            # 5. shared.fastly.steamstatic.com/store_item_assets/steam/apps/440/header.jpg
            # 6. cdn.akamai.steamstatic.com/steam/apps/440/header.jpg
            # 7. cdn.cloudflare.steamstatic.com/steam/apps/440/header.jpg
            # 8. cdn.fastly.steamstatic.com/steam/apps/440/header.jpg
            # 9. media.steampowered.com/steam/apps/440/header.jpg
            # 10. steamcdn-a.akamaihd.net/steam/apps/440/header.jpg
            _UrlMatcher(re.compile(r"(shared\.(cdn\.queniuqe|st\.dl\.eccdnx|(akamai|cloudflare|fastly)\.steamstatic)"
                                   r"\.com/store_item_assets/steam/apps/[0-9]{1,30}/header\.jpg)"
                                   r"|(((cdn\.(akamai|cloudflare|fastly)\.steamstatic|media\.steampowered)\.com"
                                   r"|steamcdn-a\.akamaihd\.net)"
                                   r"/steam/apps/[0-9]{1,30}/header\.jpg)")),
        ),
        _HeadersPicker(
            "SteamSubHeaderPic",
            {
                # 此请求头是在浏览器访问商店Package页面时真实发出的图片请求的请求头，可靠性100%
                "Accept": "image/avif,image/webp,image/png,image/svg+xml,image/*;q=0.8,*/*;q=0.5",
                "Priority": "u=5, i",
                "Referer": "https://store.steampowered.com/",
                "Sec-Fetch-Dest": "image",
                "Sec-Fetch-Mode": "no-cors",
                "Sec-Fetch-Site": "cross-site",
                "Sec-Fetch-Storage-Access": "none",
                "TE": "trailers",
            },
            _MethodMatcher("HEAD"),
            # 下面的url正则表达式匹配的url示例如下：
            # 1. shared.cdn.queniuqe.com/store_item_assets/steam/subs/469/header_586x192.jpg
            # 2. shared.st.dl.eccdnx.com/store_item_assets/steam/subs/469/header_586x192.jpg
            # 3. shared.akamai.steamstatic.com/store_item_assets/steam/subs/469/header_586x192.jpg
            # 4. shared.cloudflare.steamstatic.com/store_item_assets/steam/subs/469/header_586x192.jpg
            # 5. shared.fastly.steamstatic.com/store_item_assets/steam/subs/469/header_586x192.jpg
            # 6. cdn.akamai.steamstatic.com/steam/subs/469/header_586x192.jpg
            # 7. cdn.cloudflare.steamstatic.com/steam/subs/469/header_586x192.jpg
            # 8. cdn.fastly.steamstatic.com/steam/subs/469/header_586x192.jpg
            # 9. media.steampowered.com/steam/subs/469/header_586x192.jpg
            # 10. steamcdn-a.akamaihd.net/steam/subs/469/header_586x192.jpg
            _UrlMatcher(re.compile(r"(shared\.(cdn\.queniuqe|st\.dl\.eccdnx|(akamai|cloudflare|fastly)\.steamstatic)"
                                   r"\.com/store_item_assets/steam/subs/[0-9]{1,30}/header_586x192\.jpg)"
                                   r"|(((cdn\.(akamai|cloudflare|fastly)\.steamstatic|media\.steampowered)\.com"
                                   r"|steamcdn-a\.akamaihd\.net)"
                                   r"/steam/subs/[0-9]{1,30}/header_586x192\.jpg)")),
        ),
        _HeadersPicker(
            "SteamGifts-Homepage",
            {
                # 此请求头是在浏览器访问SteamGifts首页时真实发出的请求的请求头，可靠性100%
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Priority": "u=0, i",
                "Sec-Fetch-Dest": "document",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Site": "none",
                "Sec-Fetch-User": "?1",
                "Upgrade-Insecure-Requests": "1",
            },
            _MethodMatcher("GET"),
            _UrlMatcher(re.compile(r"www\.steamgifts\.com/?$")),
        ),
        _HeadersPicker(
            "SteamGifts-Giveaway-JSON-List",
            {
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Priority": "u=0, i",
                "Sec-Fetch-Dest": "document",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Site": "none",
                "Sec-Fetch-User": "?1",
                "Upgrade-Insecure-Requests": "1",
            },
            _MethodMatcher("GET"),
            _UrlMatcher(re.compile(r"www\.steamgifts\.com/(giveaways/search)?")),
            _ParamsMatcher({"format": "json"}),
        ),
        _HeadersPicker(
            "SteamGiftsEntryOperationInHomepage",
            {
                # 此请求头是在浏览器在SteamGifts首页参赠/退赠时真实发出的请求的请求头，可靠性100%
                "Accept": "*/*",
                "Origin": "https://www.steamgifts.com",
                "Priority": "u=0",
                "Referer": "https://www.steamgifts.com/",
                "Sec-Fetch-Dest": "empty",
                "Sec-Fetch-Mode": "cors",
                "Sec-Fetch-Site": "same-origin",
                "TE": "trailers",
            },
            _MethodMatcher("POST"),
            _UrlMatcher("www.steamgifts.com/ajax.php"),
            _HeaderMatcher({"Content-Type": re.compile(r"^multipart/form-data; boundary=")}),
        ),
        _HeadersPicker(
            "SteamGiftsEntryOperationInGiveawayDetail",
            {
                # 此请求头是在浏览器在SteamGifts赠送详情页参赠/退赠时真实发出的请求的请求头，可靠性100%
                "Accept": "application/json, text/javascript, */*; q=0.01",
                "Origin": "https://www.steamgifts.com",
                "Priority": "u=0",
                "Sec-Fetch-Dest": "empty",
                "Sec-Fetch-Mode": "cors",
                "Sec-Fetch-Site": "same-origin",
                "TE": "trailers",
                "X-Requested-With": "XMLHttpRequest",
            },
            _MethodMatcher("POST"),
            _UrlMatcher("www.steamgifts.com/ajax.php"),
            _HeaderMatcher({"Content-Type": re.compile(r"^application/x-www-form-urlencoded")}),
        ),
    ]

    @classmethod
    def universal(cls) -> dict[str, str]:
        """获取适用于所有请求的通用请求头（部分）"""
        return cls._COMMON_HEADERS.copy()

    @classmethod
    def specific_for(cls, request: Request) -> dict[str, str]:
        """获取适用于特定请求的请求头（部分）"""
        for picker in cls._REQUEST_HEADERS_PICKERS:
            if picker.match(request):
                return picker.headers
        cls._LOGGER.warning(f"未找到与{request}匹配的请求头")
        return {}


if __name__ == "__main__":
    pass
