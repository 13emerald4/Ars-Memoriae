' Launches Ars Memoriae background services silently, then opens Chrome to http://localhost:8000
Option Explicit

Dim WshShell, FSO, strScriptDir, strRepoRoot, strBackendDir, strPython, strLogFile, strBackendCmd
Dim iAttempts, strChrome, strLocalAppData

Set WshShell = CreateObject("WScript.Shell")
Set FSO = CreateObject("Scripting.FileSystemObject")

strScriptDir = FSO.GetParentFolderName(WScript.ScriptFullName)
strRepoRoot = FSO.GetParentFolderName(strScriptDir)
strBackendDir = strRepoRoot & "\backend"
strPython = strBackendDir & "\.venv\Scripts\python.exe"
strLogFile = WshShell.ExpandEnvironmentStrings("%TEMP%") & "\ars_memoriae_autostart.log"

' 1. Start Ollama (:11434) if installed and not already listening
If HasCommand("ollama") And Not IsPortListening(11434) Then
    WshShell.Run "cmd.exe /d /s /c ""ollama serve""", 0, False
End If

' 2. Start FastAPI Backend (:8000) which also serves the built frontend/dist
If FSO.FileExists(strPython) And Not IsPortListening(8000) Then
    strBackendCmd = "cmd.exe /d /s /c ""cd /d " & Q(strBackendDir) & " && " & Q(strPython) & " -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload --reload-dir app > " & Q(strLogFile) & " 2>&1"""
    WshShell.Run strBackendCmd, 0, False
End If

' 3. Wait for backend listener to open (up to 15 seconds)
iAttempts = 0
Do While Not IsPortListening(8000) And iAttempts < 30
    WScript.Sleep 500
    iAttempts = iAttempts + 1
Loop

' 4. Detect Chrome and open http://localhost:8000
strChrome = ""
strLocalAppData = WshShell.ExpandEnvironmentStrings("%LOCALAPPDATA%")
If FSO.FileExists("C:\Program Files\Google\Chrome\Application\chrome.exe") Then
    strChrome = "C:\Program Files\Google\Chrome\Application\chrome.exe"
ElseIf FSO.FileExists("C:\Program Files (x86)\Google\Chrome\Application\chrome.exe") Then
    strChrome = "C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"
ElseIf FSO.FileExists(strLocalAppData & "\Google\Chrome\Application\chrome.exe") Then
    strChrome = strLocalAppData & "\Google\Chrome\Application\chrome.exe"
End If

If strChrome <> "" Then
    WshShell.Run Q(strChrome) & " http://localhost:8000", 1, False
Else
    WshShell.Run "http://localhost:8000", 1, False
End If

Function Q(s)
    Q = Chr(34) & s & Chr(34)
End Function

Function HasCommand(cmdName)
    Dim rc
    rc = WshShell.Run("cmd.exe /d /s /c ""where " & cmdName & " >nul 2>&1""", 0, True)
    HasCommand = (rc = 0)
End Function

Function IsPortListening(port)
    Dim rc
    rc = WshShell.Run("cmd.exe /d /s /c ""netstat -ano | findstr /R /C:"":" & port & " .*LISTENING"" >nul 2>&1""", 0, True)
    IsPortListening = (rc = 0)
End Function
