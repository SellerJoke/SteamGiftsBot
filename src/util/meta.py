import logging
import random
import re
import time
from functools import wraps

from src.config.log import NamedLogger

_MODULE_LOGGER = NamedLogger()


class _FrequencyLimit:
    """用于限制操作频率"""

    def __init__(self, interval: float, max_times: int):
        """
        初始化一个频率限制器
        :param interval: 操作间隔（秒）
        :param max_times: 在此时间间隔内最大操作次数
        """
        self._INTERVAL: float = interval
        self._MAX_TIMES: int = max_times
        self._records: list[float] = []

    def add_record(self, timestamp: float):
        """
        记录一个操作时间
        :param timestamp: 操作时间戳（秒级精度）
        :raise Exception: 如果在当前时间间隔内执行的操作数已经达到允许的最大值
        """
        self._remove_outdated()
        if len(self._records) >= self._MAX_TIMES:
            raise Exception(f"在{self._INTERVAL}秒内只能执行{self._MAX_TIMES}次操作。时限内最早一次操作的时间是"
                            f"{time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(self._records[0]))}，下一次允许操作的时间"
                            f"是{time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(self._records[0] + self._INTERVAL))}，"
                            f"当前无法添加操作时间")
        self._records.append(timestamp)

    @property
    def permit_time(self) -> float:
        """
        获取下一个允许操作的时间戳（秒级精度）
        :return: 如果在最近一段_INTERVAL时间内操作次数大于或等于允许的最大次数，则返回下一个允许操作的时间戳（秒级精度），否则返回0
        """
        self._remove_outdated()
        return self._records[0] + self._INTERVAL if len(self._records) >= self._MAX_TIMES else 0

    def _remove_outdated(self):
        """移除过期的操作记录"""
        current = time.time()
        while self._records and current - self._records[0] > self._INTERVAL:
            self._records.pop(0)


class ApiThrottle:
    """用于限制访问特定API的节流器"""
    _LOGGER: logging.Logger = NamedLogger()

    def __init__(self):
        """
		初始化一个API节流器
		"""
        self._limits: list[tuple[str | re.Pattern, list[_FrequencyLimit]]] = []

    def pattern(self, pattern: str | re.Pattern) -> ApiThrottle:
        """
		创建一个新的API节流器，用于限制其他API的访问
		:param pattern: 要限制访问的API路径模式（也可以是域名）
		:return: 新的API节流器
		"""
        self._limits.append((pattern, []))
        return self

    def limit(self, interval: float, count: int) -> ApiThrottle:
        """
		给最后一个API匹配模式添加一个频率限制
		:param interval: 时间间隔，单位秒
		:param count: 在此时间间隔内最多能执行的次数
		:return: self
		"""
        self._limits[-1][1].append(_FrequencyLimit(interval, count))
        return self

    def wait_and_record(self, url: str):
        """
		等待直到请求被允许执行
		:param url: 要检查的URL
		"""
        matched_limits: list[_FrequencyLimit] = []
        for pattern, limits in self._limits:
            if pattern in url if isinstance(pattern, str) else pattern.search(url):
                matched_limits.extend(limits)
        if not matched_limits:
            return
        max_permit_time: float = max(limit.permit_time for limit in matched_limits)
        if (sleep_interval := max_permit_time - time.time()) > 0:
            ApiThrottle._LOGGER.warning(f"请求达到频率限制，等待{sleep_interval:.2f}秒")
            time.sleep(sleep_interval)
        current_time = time.time()
        for limit in matched_limits:
            limit.add_record(current_time)


_MAX_SLEEP_INTERVAL: int = 60 * 60

def retry_on_exception(exceptions: type[Exception] | tuple[type[Exception], ...], max_time: int = None,
                       sleep_interval: float = 0.0, backoff_factor: int | float = 2):
    """
	装饰器：在指定异常发生时重试
	:param exceptions: 要重试的异常类型列表
	:param max_time: 最大重试次数
	:param sleep_interval: 重试时间间隔，单位秒。如果为0，则表示重试不等待
    :param backoff_factor: 重试时间间隔增长的倍率，默认值为2
	"""
    logger: logging.Logger = _MODULE_LOGGER.getChild(retry_on_exception.__name__)

    def decorator(func):
        def log_retry(i: int, e: Exception, current_sleep_interval: float):
            logger.error(f"第{i + 1}次执行{func.__name__}方法发生异常：{type(e).__name__}({e})")
            if current_sleep_interval != 0.0:
                logger.error(f"休眠{current_sleep_interval:.1f}秒重试")
                time.sleep(current_sleep_interval)

        @wraps(func)
        def wrapper(*args, **kwargs):
            current_sleep_interval: float = min(sleep_interval, _MAX_SLEEP_INTERVAL)
            if max_time is None:
                i: int = 0
                while True:
                    try:
                        return func(*args, **kwargs)
                    except exceptions as e:
                            log_retry(i, e, current_sleep_interval)
                            i += 1
                            if sleep_interval is not None:
                                current_sleep_interval = min(current_sleep_interval * backoff_factor, _MAX_SLEEP_INTERVAL)
            else:
                last_exception: Exception | None = None
                for i in range(max_time):
                    try:
                        return func(*args, **kwargs)
                    except exceptions as e:
                        last_exception = e
                        if i != max_time - 1:
                            log_retry(i, e, current_sleep_interval)
                            if sleep_interval is not None:
                                current_sleep_interval = min(current_sleep_interval * backoff_factor, _MAX_SLEEP_INTERVAL)
                raise Exception(f"执行{func.__name__}方法失败{max_time}次") from last_exception

        return wrapper

    return decorator


def retry_on_502_503(func):
    """装饰器：在收到502或503响应后再次请求，此装饰器仅能应用于返回httpx.Response的函数"""
    @wraps(func)
    def wrapper(*args, **kwargs):
        while True:
            response = func(*args, **kwargs)
            if response.status_code != 502 and response.status_code != 503:
                return response

    return wrapper


def delay_random(interval: float | callable = 1):
    """装饰器：让执行的函数在[0, interval]秒内随机休眠"""
    if callable(interval):
        func1 = interval

        @wraps(func1)
        def wrapper1(*args, **kwargs):
            time.sleep(random.uniform(0, 1))
            return func1(*args, **kwargs)

        return wrapper1
    else:
        def decorator(func2):
            @wraps(func2)
            def wrapper2(*args, **kwargs):
                time.sleep(random.uniform(0, interval))
                return func2(*args, **kwargs)

            return wrapper2

        return decorator