@echo off
chcp 65001 > nul
title 话到嘴边 · Tip of the Tongue

echo.
echo   话到嘴边 · 说不清名字，也该得到一个像样的答案
echo   ================================================
echo.

cd /d "%~dp0"

REM ---- 检查密钥 ----
if "%ZHIHU_ACCESS_SECRET%"=="" (
    echo   [警告] 环境变量 ZHIHU_ACCESS_SECRET 未设置
    echo.
    echo   请先设置密钥再启动：
    echo       set ZHIHU_ACCESS_SECRET=你的密钥
    echo.
    echo   密钥申请地址： https://developer.zhihu.com/profile
    echo.
    pause
    exit /b 1
)
echo   [1/4] 密钥已配置

REM ---- 检查依赖 ----
python -c "import fastapi, uvicorn, httpx" 2>nul
if errorlevel 1 (
    echo   [2/4] 缺少依赖，正在安装...
    python -m pip install -q fastapi uvicorn httpx
    if errorlevel 1 (
        echo   [错误] 依赖安装失败，请手动执行： pip install fastapi uvicorn httpx
        pause
        exit /b 1
    )
)
echo   [2/4] 依赖就绪

REM ---- 缓存自检（不打接口）----
echo   [3/4] 缓存自检...
python prewarm.py --check
if errorlevel 1 (
    echo.
    echo   [提示] 存在未预热的品类。演示前建议执行： python prewarm.py --live
    echo          现在仍可启动，但未预热的输入会走实时检索（约 18 秒）。
    echo.
)

REM ---- 启动服务 ----
echo   [4/4] 启动服务 http://127.0.0.1:8000
echo.
echo   关闭此窗口即停止服务。
echo.

start "" http://127.0.0.1:8000
python -m uvicorn server:app --port 8000 --log-level warning

pause
