import base64
import logging
import random
import re
import ssl
import time
import typing
from pathlib import Path
from typing import override, Mapping, Sequence

from bs4 import BeautifulSoup, Tag
from curl_cffi import CurlOpt
from curl_cffi.requests.exceptions import RequestException
from httpx import Client, Request, Response, URL, ConnectError, USE_CLIENT_DEFAULT, BaseTransport, TimeoutException, \
    RequestError
# noinspection PyProtectedMember
from httpx._client import UseClientDefault, EventHook
# noinspection PyProtectedMember
from httpx._config import DEFAULT_TIMEOUT_CONFIG, Limits, DEFAULT_LIMITS, DEFAULT_MAX_REDIRECTS
# noinspection PyProtectedMember
from httpx._types import QueryParamTypes, HeaderTypes, CookieTypes, AuthTypes, TimeoutTypes, RequestExtensions, \
    RequestContent, RequestData, RequestFiles, CertTypes, ProxyTypes
from httpx_curl_cffi import CurlTransport

from src.config.log import NamedLogger
from src.const.path import ROOT_DIR
from src.persistence.cookie_io import CookieIO
from src.requests.header import Header
from src.requests.util import is_steam_app_reviews_rate_limited
from src.util.exceptions import PauseNeededException
from src.util.file import create_file_if_not_exists
from src.util.meta import ApiThrottle


class _NonBrowserClient(Client):
    """遭遇特定异常或响应码时，自动重试请求的HTTP Client"""
    _LOGGER: logging.Logger = NamedLogger()
    _PEM_PATH: Path = ROOT_DIR / "resources/temp/system_ca.pem"
    _CERTIFICATION_EXPIRATION: int = 24 * 60 * 60
    _PAUSE_MINUTES_429: int = 10
    _PAUSE_SECONDS_502_503: int = 5
    _PAUSE_SECONDS_520: int = 60
    _PAUSE_HOURS_521: int = 6  # 网站维护时暂停访问6小时
    _REQUEST_DELAY: int = 2
    _MAX_SLEEP_INTERVAL: int = 60 * 60
    _OCCASIONAL_EXCEPTION_PAUSE_SECONDS: int = 1
    _CONNECTION_EXCEPTION_PAUSE_SECONDS: int = 30
    _SSL_ERROR_MESSAGE = "Failed to perform, curl: (60) SSL certificate problem: unable to get local issuer certificate"

    def __init__(self, *, auth: AuthTypes | None = None, params: QueryParamTypes | None = None,
                 headers: HeaderTypes | None = None, cookies: CookieTypes | None = None,
                 verify: ssl.SSLContext | str | bool = True, cert: CertTypes | None = None, trust_env: bool = True,
                 http1: bool = True, http2: bool = False, proxy: ProxyTypes | None = None,
                 mounts: None | (typing.Mapping[str, BaseTransport | None]) = None,
                 timeout: TimeoutTypes = DEFAULT_TIMEOUT_CONFIG, follow_redirects: bool = False,
                 limits: Limits = DEFAULT_LIMITS, max_redirects: int = DEFAULT_MAX_REDIRECTS,
                 event_hooks: None | (typing.Mapping[str, list[EventHook]]) = None, base_url: URL | str = "",
                 transport: BaseTransport | None = None,
                 default_encoding: str | typing.Callable[[bytes], str] = "utf-8"):
        # 下面的操作是将一些默认值合并到参数里
        headers_tmp: dict[str, str] = Header.universal()
        if headers:
            if isinstance(headers, Sequence):
                headers_tmp.update({key: value for key, value in headers})
            elif isinstance(headers, Mapping):
                headers_tmp.update({key: value for key, value in headers.items()})
        headers = headers_tmp

        cookies_tmp = CookieIO.load()
        if cookies:
            cookies_tmp.update(cookies)
        cookies = cookies_tmp

        self._api_throttle: ApiThrottle = (ApiThrottle().pattern("www.steamgifts.com")
                                           .limit(60, 120)
                                           .limit(60 * 60, 2400)
                                           .limit(60 * 60 * 24, 14400)
                                           .pattern(re.compile(r"(store\.steampowered\.com|steamcommunity\.com)"))
                                           .limit(60, 100)
                                           .limit(60 * 60, 10000)
                                           .pattern("store.steampowered.com/api/appdetails")
                                           .limit(5 * 60, 200))
        event_hooks_tmp = {
            "request": [self._throttle, _NonBrowserClient._add_headers],
            "response": [self._log_status_and_save_cookie],
        }
        if event_hooks:
            event_hooks_tmp = {
                "request": event_hooks_tmp["request"] + event_hooks["request"],
                "response": event_hooks_tmp["response"] + event_hooks["response"],
            }
        event_hooks = event_hooks_tmp

        # impersonate="firefox147"：模拟Firefox浏览器147版本的TLS指纹
        if not transport:
            _NonBrowserClient._refresh_ca()
            transport = CurlTransport(impersonate="firefox147", # 模拟Firefox浏览器147版本的TLS指纹
                                      curl_options={
                                          CurlOpt.CAINFO: str(_NonBrowserClient._PEM_PATH), # 使用系统证书验证网站身份
                                          CurlOpt.CA_CACHE_TIMEOUT: 0,  # 禁用证书缓存，每次SSL握手都从本地读取证书
                                          # curl_cffi 的 firefox147 指纹默认要求 ECH，
                                          # libcurl 会先查 DNS 的 HTTPS(TYPE65) 记录取 ECHConfig，
                                          # 本机 DNS 不响应此类查询，约 11 秒后才回退，
                                          # 远超 httpx 默认 5 秒超时，导致所有请求超时
                                          CurlOpt.ECH: "false",
                                      }
                                      )

        super().__init__(auth=auth, params=params, headers=headers, cookies=cookies, verify=verify, cert=cert,
                         trust_env=trust_env, http1=http1, http2=http2, proxy=proxy, mounts=mounts, timeout=timeout,
                         follow_redirects=follow_redirects, limits=limits, max_redirects=max_redirects,
                         event_hooks=event_hooks, base_url=base_url, transport=transport,
                         default_encoding=default_encoding)

    @override
    def close(self) -> None:
        CookieIO.save(super().cookies)
        super().close()

    @override
    def request(self, method: str, url: URL | str, *, content: RequestContent | None = None,
                data: RequestData | None = None, files: RequestFiles | None = None, json: typing.Any | None = None,
                params: QueryParamTypes | None = None,
                headers: HeaderTypes | None = None, cookies: CookieTypes | None = None,
                auth: AuthTypes | UseClientDefault | None = USE_CLIENT_DEFAULT,
                follow_redirects: bool | UseClientDefault = USE_CLIENT_DEFAULT,
                timeout: TimeoutTypes | UseClientDefault = USE_CLIENT_DEFAULT,
                extensions: RequestExtensions | None = None,
                ) -> Response:
        """给request方法加上延迟和异常重试"""
        i: int = 0
        unconnected_interval = _NonBrowserClient._CONNECTION_EXCEPTION_PAUSE_SECONDS
        slow_interval = _NonBrowserClient._OCCASIONAL_EXCEPTION_PAUSE_SECONDS
        while True:
            try:
                i += 1
                time.sleep(random.uniform(0, _NonBrowserClient._REQUEST_DELAY))
                response = super().request(method, url, content=content, data=data, files=files, json=json,
                                           params=params, headers=headers, cookies=cookies, auth=auth,
                                           follow_redirects=follow_redirects, timeout=timeout, extensions=extensions)
                if response.status_code in (502, 503):
                    continue
                return response
            except ConnectError as e:
                unconnected_interval = min(unconnected_interval * 2, _NonBrowserClient._MAX_SLEEP_INTERVAL)
                _NonBrowserClient._LOGGER.error(f"第{i}次请求无法连接网络："
                                                f"{type(e).__name__}({e})。休眠{unconnected_interval}秒重试。")
                time.sleep(unconnected_interval)
            except (TimeoutException, RequestException) as e:
                slow_interval = min(slow_interval * 2, _NonBrowserClient._MAX_SLEEP_INTERVAL)
                _NonBrowserClient._LOGGER.error(f"第{i}次请求超时：{type(e).__name__}({e})。休眠{slow_interval}秒重试。")
                time.sleep(slow_interval)
            except RequestError as e:
                code = getattr(getattr(e, "__cause__", None), "code", None)
                if code == 60 and e.args and _NonBrowserClient._SSL_ERROR_MESSAGE in e.args[0]:
                    _NonBrowserClient._LOGGER.warning(f"证书不受信任，尝试重建 CA 包 | 异常：{type(e).__name__} {e}")
                    if _NonBrowserClient._refresh_ca():
                        continue
                raise
        raise "避免PyCharm警告返回None"

    @override
    def post(self, url: URL | str, *, content: RequestContent | None = None, data: RequestData | None = None,
             multipart: bool = False, files: RequestFiles | None = None, json: typing.Any | None = None,
             params: QueryParamTypes | None = None, headers: HeaderTypes | None = None,
             cookies: CookieTypes | None = None, auth: AuthTypes | UseClientDefault = USE_CLIENT_DEFAULT,
             follow_redirects: bool | UseClientDefault = USE_CLIENT_DEFAULT,
             timeout: TimeoutTypes | UseClientDefault = USE_CLIENT_DEFAULT, extensions: RequestExtensions | None = None
             ) -> Response:
        """
        :param url:目标url
        :param content:
        :param data:
        :param multipart: 是否将data参数编码为供files参数使用的multipart/form-data格式数据
        :param files:
        :param json:
        :param params: url查询参数
        :param headers: 请求头
        :param cookies: cookies
        :param auth: 认证
        :param follow_redirects: 是否跟随重定向
        :param timeout: 超时时间
        :param extensions: 扩展参数
        :return: 响应对象
        """
        # 如果要将data参数编码为multipart/form-data格式，则将data参数转换为files参数
        if multipart and data is not None and files is None:
            files = _NonBrowserClient._to_multipart_files(data)
            data = None
        return super().post(url, content=content, data=data, files=files, json=json, params=params, headers=headers,
                            cookies=cookies, auth=auth, follow_redirects=follow_redirects, timeout=timeout,
                            extensions=extensions)

    def get_cookie(self, name: str, domain: str | None = None, path: str | None = None) -> str | None:
        """获取cookie"""
        return super().cookies.get(name, domain, path)

    def set_cookie(self, name: str, value: str, domain: str = "", path: str = "/"):
        """设置cookie并将Client的Cookies保存到本地"""
        cookies = super().cookies
        cookies.set(name, value, domain=domain, path=path)
        CookieIO.save(cookies)

    def delete_cookie(self, name: str, domain: str | None = None, path: str | None = None):
        """删除cookie并将Client的Cookies保存到本地"""
        cookies = super().cookies
        cookies.delete(name, domain=domain, path=path)
        CookieIO.save(cookies)

    @staticmethod
    def _to_multipart_files(data: Mapping[str, typing.Any]) -> dict[str, tuple[None, typing.Any]]:
        """
        将字典转换为供file参数使用的multipart/form-data格式
        :param data: 输入字典
        :return: 转换后的字典，每个键值对为键: (None, 值)，用于构建multipart/form-data格式
        """
        return {k: (None, v) for k, v in data.items()}

    def _throttle(self, request: Request):
        self._api_throttle.wait_and_record(str(request.url))

    @staticmethod
    def _add_headers(request: Request):
        request.headers.update(Header.specific_for(request))

    def _log_status_and_save_cookie(self, response: Response):
        status_code = response.status_code
        url = response.url
        host = url.host
        method_url_code: str = f"{response.request.method} {url} - {response.status_code}"
        response.read()
        response_text = f"\n{'-' * 7}响应体开始{'-' * 7}\n{response.text}\n{'-' * 7}响应体结束{'-' * 7}" \
            if response.content else ""
        if response.is_success:
            CookieIO.save(super().cookies)
        elif status_code == 302:
            _NonBrowserClient._LOGGER.info(f"{method_url_code} 重定向到{response.headers['location']}")
        elif status_code == 403:
            if '<title>Just a moment...</title>' in response.text:
                _NonBrowserClient._LOGGER.warning(f"{method_url_code} 访问被禁止，触发网站代理反爬机制{response_text}")
            elif is_steam_app_reviews_rate_limited(response):
                # 这里被网站限流但是不打印日志，因为将会在_SteamClient的请求方法中抛出异常并在Bot.work方法的异常捕获处打印日志
                pass
            else:
                _NonBrowserClient._LOGGER.error(f"{method_url_code} 访问被禁止{response_text}")
        elif status_code == 429:
            _NonBrowserClient._LOGGER.error(f"{method_url_code} 访问频率过高，已被网站禁止访问")
            raise PauseNeededException(_NonBrowserClient._PAUSE_MINUTES_429 * 60,
                                       f'访问{host}频率过高，已被网站禁止访问')
        elif status_code == 502:
            _NonBrowserClient._LOGGER \
                .warning(f"{method_url_code} 休眠{_NonBrowserClient._PAUSE_SECONDS_502_503}秒{response_text}")
            time.sleep(_NonBrowserClient._PAUSE_SECONDS_502_503)
        elif status_code == 503:
            _NonBrowserClient._LOGGER \
                .warning(f"{method_url_code} 休眠{_NonBrowserClient._PAUSE_SECONDS_502_503}秒{response_text}")
            time.sleep(_NonBrowserClient._PAUSE_SECONDS_502_503)
        elif status_code == 520:
            soup = BeautifulSoup(response.content, "html.parser")
            message: Tag | None = soup.select_one("div.description")
            if message:
                _NonBrowserClient._LOGGER.warning(f'{method_url_code} {message.text}')
                time.sleep(_NonBrowserClient._PAUSE_SECONDS_520)
            else:
                _NonBrowserClient._LOGGER.error(
                    f"{method_url_code} 源站给Cloudflare返回了空的、未知或意外响应{response_text}")
        elif status_code == 521:
            soup = BeautifulSoup(response.content, "html.parser")
            message: Tag | None = soup.select_one("div.description")
            if message:
                _NonBrowserClient._LOGGER.warning(f'{method_url_code} {message.text}')
            else:
                _NonBrowserClient._LOGGER.error(
                    f"{method_url_code} 源站给Cloudflare返回了空的、未知或意外响应{response_text}")
            raise PauseNeededException(_NonBrowserClient._PAUSE_HOURS_521 * 60 * 60, f'{host}网站维护中')
        else:
            _NonBrowserClient._LOGGER.error(f"{method_url_code}{response_text}")

    @classmethod
    def _refresh_ca(cls) -> bool:
        """
        重建此应用使用证书
        :return: 如果本地缓存的证书与系统证书相同，则返回True，否则返回False
        """
        create_file_if_not_exists(cls._PEM_PATH)
        system_certs = ssl.create_default_context().get_ca_certs(binary_form=True)
        pem_parts = []
        for der in system_certs:
            b64 = base64.b64encode(der).decode("ascii")
            lines = [b64[i:i + 64] for i in range(0, len(b64), 64)]
            pem_parts.append(f"-----BEGIN CERTIFICATE-----\n{'\n'.join(lines)}\n-----END CERTIFICATE-----")
        ca_content = "\n\n".join(pem_parts)
        if cls._PEM_PATH.read_text(encoding="ascii") != ca_content:
            cls._PEM_PATH.write_text(ca_content, encoding="ascii")
            return True
        return False


_NON_BROWSER_CLIENT: _NonBrowserClient | None = None

def get_non_browser_client() -> _NonBrowserClient:
    global _NON_BROWSER_CLIENT
    if _NON_BROWSER_CLIENT is None:
        _NON_BROWSER_CLIENT = _NonBrowserClient()
    # noinspection PyTypeChecker
    return _NON_BROWSER_CLIENT

if __name__ == '__main__':
    pass
