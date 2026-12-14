# SteamGiftsBot

使用 Python 编写的 SteamGifts 自动化脚本：抓取 SteamGifts 的全部赠送，按游戏评价与中奖概率计算评级，
自动参加高评级赠送；当点数不足时，自动退出低评级赠送以换取点数，把点数投向更有价值的赠送。

![Python](https://img.shields.io/badge/Python-3.12%20~%203.14-blue)
![Platform](https://img.shields.io/badge/Platform-Windows-lightgrey)

---

## 一、功能特性

1. 抓取 SteamGifts 网站上的全部赠送。
2. 抓取 Steam 游戏的评价数据缓存到本地，缓存有效期 7 天。
3. 用「Wilson 评分」和「中奖概率」计算评级，优先参加高评级赠送；点数不足时自动退出低评级赠送以换取点数。
4. 在本地保存赠送的参与状态、点数、用户状态等，重启后无需重新同步。
5. 请求伪装（模拟 Firefox TLS 指纹与浏览器请求头）与主动限流，降低被反爬机制拦截的概率。
6. 遇到限流、网站维护、网络中断等情况时自动暂停并按策略重试，日志文件输出运行情况。

## 二、运行环境

| 项目     | 要求                                                                             |
|--------|--------------------------------------------------------------------------------|
| 操作系统   | Windows（`SteamGiftsBot.bat` 与部分控制台设置仅支持 Windows；其他系统可手动运行）                     |
| Python | `>=3.12, <3.15`（以 `pyproject.toml` 为准）                                         |
| 网络     | 能够访问 `www.steamgifts.com`、`store.steampowered.com`、`steamcommunity.com`        |
| 账号     | 一个已登录的 SteamGifts 账号                                                           |
| 依赖     | httpx-curl-cffi、h2、brotli、zstandard、beautifulsoup4、SQLAlchemy、dill、pyyaml、rich |

## 三、快速开始

### 方式一：双击 `SteamGiftsBot.bat`（推荐）

脚本会自动选择运行方式，**首次运行需要联网下载依赖，耗时较长，请耐心等待**：

| 本机情况                                 | 脚本行为                                               |
|--------------------------------------|----------------------------------------------------|
| 已安装 [uv](https://docs.astral.sh/uv/) | 执行 `uv sync` 同步环境，再执行 `uv run python -m src.main`  |
| 没有 uv，但有符合版本要求的 Python               | 创建 `.venv`、生成 `requirements.txt`、`pip install` 后运行 |
| 两者都没有                                | 询问是否安装 uv（输 `Y` 后自动下载安装），再走 uv 分支                  |
| 有 Python 但版本不符                       | 提示版本要求并转入安装 uv 的分支                                 |

### 方式二：手动运行

推荐使用 uv：

```bash
uv sync
uv run python -m src.main
```

或使用虚拟环境（Windows）：

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt        # requirements.txt 可由 bat 自动生成，或按 pyproject.toml 手动安装
python -m src.main
```

**停止程序**：在控制台按 `Ctrl+C` 或直接关闭窗口。程序每轮参赠结束都会保存数据库与状态。

## 四、配置 PHPSESSID

程序需要 SteamGifts 的登录 Cookie（`PHPSESSID`）才能工作，有两种提供方式：

1. **写入配置文件**：编辑 `resources/config.yml` 中的 `PHPSESSID` 字段（见[第五节](#五配置文件说明)）。
2. **运行时输入**（未配置或配置无效时）：按控制台提示操作——
   1. 在浏览器登录 [https://www.steamgifts.com](https://www.steamgifts.com)；
   2. 按 `F12` 打开开发者工具；
   3. 切换到「存储 / Application」页签；
   4. 展开「Cookie」下的 `https://www.steamgifts.com`；
   5. 复制 `PHPSESSID` 的值；
   6. 粘贴到控制台并回车。

`PHPSESSID` 必须是 **48 位小写字母与数字的组合**，格式不符会被要求重新输入。

> 输入的 Cookie 会被保存到 `resources/persistence/cookies.dill`，下次启动自动复用；
> 只有当登录失效时才会再次要求输入。删除该文件将会重新登录。

## 五、配置文件说明

配置文件位置：`resources/config.yml`（文件不存在时程序使用内置默认值）。

| 配置项                    | 默认值        | 说明                                                       |
|------------------------|------------|----------------------------------------------------------|
| `logging.level`        | `INFO`     | 日志级别：`DEBUG` / `INFO` / `WARNING` / `ERROR` / `CRITICAL` |
| `logging.show-sql`     | `true`     | 是否输出 SQLAlchemy 生成的 SQL 语句（调试用）                          |
| `logging.debug`        | `true`     | 是否输出项目代码中的 DEBUG 级日志                                     |
| `PHPSESSID`            | `null`     | SteamGifts 登录 Cookie，48 位小写字母与数字                         |

修改配置后需**重启程序**生效。

## 六、工作流程与评级算法

### 每轮工作流程

1. 更新 SteamGifts 点数。
2. 抓取 SteamGifts 全部赠送列表，与数据库中尚未结束的赠送合并。
3. 对缺少信息或评价已过期的游戏，按需从 Steam 抓取评价与详情（`SteamApp` / `SteamPackage`）。
4. 计算每个赠送的评级并降序排序，逐个参加；点数不足时从列表尾部寻找已参加的低评级赠送退出以换取点数；
   点数需求为 0 的赠送直接参加。
5. 保存赠送、参与状态、点数与 Cookie 到本地。
6. 休眠约 **50 分钟**（上下浮动 20%，即 40~60 分钟）后进入下一轮。

程序是**常驻循环**，关闭窗口或 `Ctrl+C` 才会停止。

### 缓存有效期

| 数据               | 有效期                |
|------------------|--------------------|
| Steam App 评价     | 7 天（已删除则延长到 70 天）  |
| Steam Package 信息 | 30 天（已删除则延长到 90 天） |

### 评级公式

- **Wilson 评分**：以好评数、总评价数按 95% 置信水平（z = 1.96）计算的威尔逊置信区间下限；
  游戏包（Package）取包内“game”类型或未知类型的App评分的平均值。
- **中奖概率**：`份数 / 参与人数 × (已过时间 / 赠送总时长)`，上限为 1。
- **评级**：`rank = 1.26 ^ (Wilson 评分 × 10) × 中奖概率 ^ 0.3`，数值越高越优先参加。

## 七、反爬与限流策略

- 使用 `curl_cffi` 模拟 **Firefox 147** 的 TLS 指纹，并补充真实浏览器请求头。
- 每次请求前随机延迟 0~2 秒。
- 主动限流配额：

| 目标                                            | 限制                           |
|-----------------------------------------------|------------------------------|
| `www.steamgifts.com`                          | 120 次/分钟，2400 次/小时，14400 次/天 |
| `store.steampowered.com`、`steamcommunity.com` | 100 次/分钟，10000 次/小时          |
| `store.steampowered.com/api/appdetails`       | 200 次/5 分钟                   |

- 响应状态处理：

| 状态                   | 行为                |
|----------------------|-------------------|
| `403` / `429`        | 暂停 10 分钟          |
| `521`（网站维护）          | 暂停 6 小时           |
| `502` / `503`        | 等待 5 秒后重试         |
| `520`                | 提示源站异常并等待 60 秒    |
| 连接异常 / 超时            | 指数退避重试（最长间隔 1 小时） |

- HTTPS 证书使用系统证书校验，证书包会自动生成到 `resources/temp/system_ca.pem`。

## 八、数据与日志文件

| 路径                                            | 内容                    | 备注                         |
|-----------------------------------------------|-----------------------|----------------------------|
| `resources/persistence/steamgifts_bot.sqlite` | 赠送、游戏、用户、参与状态等业务数据    | 可备份；不建议删除，删除后参与状态需重新从网站同步  |
| `resources/persistence/cookies.dill`          | 已登录的 Cookie           | 删除后需要重新输入 PHPSESSID        |
| `resources/persistence/status.dill`           | 用户名、点数快照、`xsrf_token` | 删除后会在下次启动时重新获取             |
| `resources/temp/system_ca.pem`                | 由系统证书合成的 CA 包         | 自动生成，可删除                   |
| `log/YYYYMMDD_HHMMSS.log`                     | 运行日志                  | 单文件满 16 MB 后新建文件，最多保留 50 个 |

以上目录与文件均已在 `.gitignore` 中排除：**不要将它们提交到仓库**（其中包含账号 Cookie）。

## 九、常见问题

1. **为什么运行过程中有些赠送没有按照评级排序？**  
   答：评级与参与人数相关，而参与人数在参赠前后会发生变化。参赠前按当时的参与人数等数据计算评级并排序；
   参赠后又抓取到了新的参与人数，导致评级发生变化，而此时列表仍按旧数据排序，于是看起来「乱序」。
   新旧数据抓取间隔通常在 2 分钟以内，大多数情况下排序大体一致。

2. **首次运行卡住/很久没有输出**  
   首次运行在创建虚拟环境、下载并安装依赖（甚至下载 uv 与 Python），属于正常现象。
   之后启动会明显变快。

3. **控制台中文乱码或输出错乱**  
   请通过 `SteamGiftsBot.bat` 启动（它会切换代码页到 UTF-8）。程序还会禁用控制台快速编辑模式，
   避免鼠标选中文字导致程序暂停。

4. **为什么有些赠送看不到/不参加？**  
   自己创建、已拥有或曾经赢得的游戏、被创建者拉黑、已过期的赠送都不会参加；
   部分赠送（如屏蔽的游戏、已赢得的游戏）也不会出现在站点返回的列表里。

5. **能同时运行多个账号吗？**  
   将程序复制一份，在resources/config.yml填写新的PHPSESSID，就可以登录第二个账号。要再登录其他账号也可以以此类推。

6. **程序被站点限流/拒绝访问怎么办？**  
   让程序自行暂停即可（会按状态码等待 10 分钟到 6 小时不等）。频繁重启或手动重试会加重风险。

## 十、项目结构

```
SteamGiftsBot/
├── SteamGiftsBot.bat          # Windows 启动脚本（自动准备环境并运行）
├── pyproject.toml             # 项目元信息与依赖，requires-python 为版本唯一来源
├── README.md                  # 项目说明文件
├── resources/
│   ├── config.yml             # 用户配置（日志、PHPSESSID）
│   ├── persistence/           # 数据库、Cookie、状态（自动生成，已 gitignore）
│   └── temp/                  # 临时文件（CA 证书包）
├── log/                       # 运行日志（自动生成，已 gitignore）
└── src/
    ├── main.py                # 程序入口
    ├── bot.py                 # 业务主流程：抓取、合并、评级、参赠、持久化
    ├── config/                # 日志与控制台初始化
    ├── const/                 # 路径等常量
    ├── object/                # 数据模型（SQLAlchemy 实体）与值对象
    ├── persistence/           # 数据库读写、配置/Cookie/状态读写
    ├── requests/              # HTTP 客户端、请求头伪装、Steam 与 SteamGifts 接口
    └── util/                  # 限流、时间、异常、转换等工具
```

## 十一、计划

- [ ] 添加一个使用代码操控真实浏览器（例如Patchright） 的请求模块，在被限流时自动切换到真实浏览器
- [ ] 支持圣诞节活动
- [ ] 数据版本管理

## 十二、免责声明

- 本项目仅供学习与个人研究之用，作者不对使用本项目造成的任何后果负责。
- 自动化操作可能违反 SteamGifts 的服务条款，账号可能被限制或封禁，请自行评估风险。
- 程序需要你的登录 Cookie，该 Cookie 会以明文形式保存在本地 `resources/persistence/cookies.dill` 中，
  请勿分享该文件、请勿提交到版本库、请勿在公共电脑上运行。
- 本项目未声明开源许可证；如需转载、分发或用于商业用途，请先联系作者。
