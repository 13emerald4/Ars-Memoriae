# One-time setup: registers arsmemoriae://start so a Chrome bookmark can launch the app.
# Writes only to HKCU (current user). Undo: Remove-Item -Recurse HKCU:\Software\Classes\arsmemoriae
$bat = Join-Path $PSScriptRoot 'quick_start.bat'
$key = 'HKCU:\Software\Classes\arsmemoriae'
New-Item -Path "$key\shell\open\command" -Force | Out-Null
Set-ItemProperty -Path $key -Name '(Default)' -Value 'URL:Ars Memoriae'
Set-ItemProperty -Path $key -Name 'URL Protocol' -Value ''
Set-ItemProperty -Path "$key\shell\open\command" -Name '(Default)' -Value "cmd.exe /c `"`"$bat`"`""
Write-Host 'Registered. Bookmark this URL in Chrome: arsmemoriae://start'
