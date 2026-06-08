@echo off
chcp 65001 > nul
set PYTHONUTF8=1
cd /d "D:\Cluade Code\Altcoin-news-briefing"
set LOGNAME=logs\run_%DATE:~0,4%%DATE:~5,2%%DATE:~8,2%_%TIME:~0,2%%TIME:~3,2%.log
set LOGNAME=%LOGNAME: =0%
python main.py >> "%LOGNAME%" 2>&1