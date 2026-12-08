import logging
import re
import time
from bisect import bisect_right

from src.config.log import NamedLogger


class _FrequencyLimit:
    """用于限制操作频率"""

    def __init__(self, interval: float, max_times: int):
        """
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
        if not self._records:
            return
        # 小于cutoff的记录都是过期的，都需要移除
        cutoff: float = time.time() - self._INTERVAL
        self._records = self._records[bisect_right(self._records, cutoff): ]


class ApiThrottle:
    """用于限制访问特定API的节流器"""
    _LOGGER: logging.Logger = NamedLogger()

    def __init__(self):
        self._limits: list[tuple[str | re.Pattern, list[_FrequencyLimit]]] = []

    def pattern(self, pattern: str | re.Pattern) -> ApiThrottle:
        """
        创建一个新的API节流器，用于限制API的访问
        :param pattern: 要限制访问的API路径模式（也可以是域名）
        :return: self，用于链式调用
        """
        self._limits.append((pattern, []))
        return self

    def limit(self, interval: float, count: int) -> ApiThrottle:
        """
        给最后一个API匹配模式添加一个频率限制
        :param interval: 时间间隔，单位秒
        :param count: 在此时间间隔内最多能执行的次数
        :return: self，用于链式调用
        """
        self._limits[-1][1].append(_FrequencyLimit(interval, count))
        return self

    def wait_and_record(self, url: str):
        """
        等待直到请求被允许执行，并记录请求的时间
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
