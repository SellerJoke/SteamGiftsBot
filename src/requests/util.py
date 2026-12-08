from httpx import Response

# 访问Steam API被限流时的暂停时间（分钟）
PAUSE_MINUTES_STEAM_API_LIMITED: int = 5


def is_steam_app_reviews_rate_limited(response: Response) -> bool:
    """
    根据响应url和响应内容检查是否是Steam App评价API频率过高被限流
    :param response: 要检查的响应对象
    :return: 是否被限流
    """
    return 'store.steampowered.com/ajaxappreviews/' in response.url and " on this server." in response.text \
        and "You don't have permission to access " in response.text
