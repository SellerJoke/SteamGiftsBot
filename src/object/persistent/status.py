from typing import TypedDict


class Status(TypedDict):
    """定义应用状态字典结构"""
    username: str | None
    points: int
    points_update_timestamp: int
    xsrf_token: str | None