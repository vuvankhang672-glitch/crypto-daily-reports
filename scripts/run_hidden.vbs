' CryptoForecast Hidden Launcher
' Task Scheduler goi file nay moi 30 phut

Dim WshShell, ScriptPath
Set WshShell = CreateObject("WScript.Shell")

ScriptPath = "E:\crypto\scripts\run_forecast.bat"

ExitCode = WshShell.Run("cmd.exe /c """ & ScriptPath & """", 0, True)

WScript.Quit ExitCode
