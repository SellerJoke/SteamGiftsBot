@echo off
if /i not "%~1"=="utf8" (
    chcp 65001 >nul
    cmd /c ""%~f0" utf8"
    exit /b
)
:: 上面6行：禁用命令回显，把控制台代码页切换到UTF-8并重启控制台，重启的目的是为了避免切换代码页导致的中文错误截断、命令错误问题
:: 下面1行解决在不是真控制台情况下打印GBK不支持的字符时崩溃的问题
set "PYTHONUTF8=1"
:: cols=101: 设置窗口宽度为101列
:: lines=9999: 将控制台缓冲区行数设为最大值9999，减小由于最小化窗口后输出缓冲区满导致应用卡住的可能性
mode con: cols=101 lines=9999

:: 切换到脚本所在目录，保证双击运行或从其他目录调用时都能正确定位项目文件
cd /d "%~dp0"

:: uv 官方安装脚本默认安装到 %USERPROFILE%\.local\bin，该目录未必已进入当前窗口的 PATH，先行补充以保证能检测到此前安装过的 uv
set "PATH=%USERPROFILE%\.local\bin;%PATH%"

:: Python 版本要求以 pyproject.toml 的 requires-python 为唯一来源，本文件不再硬编码版本号
:: 下面仅读取该表达式用作错误提示；真正的版本判定由 Python 按同一份表达式完成（见分支二）
set "PY_REQ="
where python >nul 2>&1
if errorlevel 1 goto :py_req_done
for /f "usebackq delims=" %%r in (`python -c "import tomllib;print(tomllib.load(open('pyproject.toml','rb'))['project']['requires-python'])"`) do set "PY_REQ=%%r"
:py_req_done

:: ===== 分支一：本机已安装 uv =====
where uv >nul 2>&1
if not errorlevel 1 goto :use_uv

:: ===== 分支二：没有 uv，检查本机 Python 是否可用且版本符合要求 =====
python --version >nul 2>&1
if errorlevel 1 goto :need_uv

:: 用同一份 requires-python 判定本机 Python 是否可用，支持 >= > < <= == != 及逗号分隔的多条件
:: 表达式无法解析时（如使用 ~= ）Python 会以非零码退出，从而落到安装 uv 的保守路径
python -c "import sys,tomllib,re;K=lambda s:tuple(([int(x) for x in re.findall(r'\d+',s)]+[0,0,0])[:3]);v=sys.version_info[:3];req=tomllib.load(open('pyproject.toml','rb'))['project']['requires-python'];ops={'<':lambda a,b:a<b,'<=':lambda a,b:a<=b,'>':lambda a,b:a>b,'>=':lambda a,b:a>=b,'==':lambda a,b:a==b,'!=':lambda a,b:a!=b};sys.exit(0 if all(ops[m.group(1)](v,K(m.group(2))) for m in [re.match(r'(>=|<=|==|!=|>|<)\s*(\S+)',p.strip()) for p in req.split(',')]) else 1)"
if errorlevel 1 goto :python_mismatch

:: 本机未安装 uv ，但 Python 可用且版本符合要求，使用本机 Python 创建运行环境
echo 使用本机 Python ...
:: uv 创建的虚拟环境不含 pip，需要重建为带 pip 的环境
if exist ".venv\Scripts\python.exe" if not exist ".venv\Scripts\pip.exe" (
    echo 检测到不含 pip 的虚拟环境，正在重建...
    python -m venv --clear .venv
)
if not exist ".venv\Scripts\activate" (
    echo 首次运行，创建运行环境中，请稍等...
    python -m venv .venv
)
call ".venv\Scripts\activate"
python -m pip install --upgrade pip >nul 2>&1

:: 未找到 requirements.txt 时，按 pyproject.toml 中的依赖项生成一份
if exist "requirements.txt" goto :pip_install
echo 未找到 requirements.txt，根据 pyproject.toml 生成...
python -c "import tomllib,pathlib;d=tomllib.load(open('pyproject.toml','rb'))['project']['dependencies'];pathlib.Path('requirements.txt').write_text(chr(10).join(['# generated from pyproject.toml']+d)+chr(10),encoding='utf-8')"
if not exist "requirements.txt" (
    echo 错误：根据 pyproject.toml 生成 requirements.txt 失败，请检查该文件是否格式正确
    pause
    exit /b 1
)

:pip_install
pip install -q -r requirements.txt
python -m src.main
pause
exit /b 0

:python_mismatch
if defined PY_REQ echo 检测到的 Python 版本不满足项目要求（需要 %PY_REQ%）。
if not defined PY_REQ echo 检测到的 Python 版本不满足项目要求（详见 pyproject.toml 的 requires-python）。
goto :need_uv

:: ===== 分支三：既没有 uv，也没有可用的 Python =====
:need_uv
echo.
echo 未检测到可用的 uv 与 Python 环境。
echo 安装 uv 后将由 uv 自动选择或下载符合要求的 Python 并创建运行环境。
set "ANSWER="
set /p "ANSWER=是否安装 uv？输入 Y 继续，输入其他内容退出："
if /i not "%ANSWER%"=="Y" (
    echo 已取消。
    pause
    exit /b 1
)
echo 下载并安装 uv，请稍等...
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
where uv >nul 2>&1
if errorlevel 1 (
    echo 错误：uv 安装失败，请参考 https://docs.astral.sh/uv/getting-started/installation/ 手动安装后重试
    pause
    exit /b 1
)

:: ===== uv 流程：下载 Python（如缺失）、同步依赖、运行 =====
:use_uv
:: .venv 与 uv 缓存不在同一磁盘时无法硬链接，会退化为完整复制并打印警告，此时改用复制模式避免干扰
set "UV_CACHE="
for /f "delims=" %%c in ('uv cache dir 2^>nul') do set "UV_CACHE=%%c"
if defined UV_CACHE if /i not "%UV_CACHE:~0,2%"=="%~d0" set "UV_LINK_MODE=copy"

:: 解释器选择完全交给 uv：按 pyproject.toml 的 requires-python 复用本机已装 Python，缺失时才自动下载

:uv_sync
echo 同步运行环境...
uv sync
if errorlevel 1 goto :uv_fail

cls
:: 运行主程序
uv run python -m src.main
pause
exit /b 0

:uv_fail
echo.
echo 错误：uv 环境初始化失败，请检查网络连接后重试
echo 如需手动排查，可在项目目录执行：uv sync
pause
exit /b 1
