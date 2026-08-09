' CryptoTrader — zero-console Windows launcher (parity with double-click .app on macOS).
' Uses pythonw.exe so no black terminal windows flash for the shell or child desk/ctl.
Option Explicit

Dim sh, fso, root, pyw, py, script, exe, cmd
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

' this file = desktop\windows\ → project root = ..\..
root = fso.GetParentFolderName(fso.GetParentFolderName(fso.GetParentFolderName(WScript.ScriptFullName)))
sh.CurrentDirectory = root

exe = root & "\desktop\windows\dist\CryptoTrader.exe"
pyw = root & "\.venv-win\Scripts\pythonw.exe"
py = root & "\.venv-win\Scripts\python.exe"
script = root & "\desktop\windows\crypto_trader.py"

If fso.FileExists(exe) Then
  cmd = """" & exe & """"
ElseIf fso.FileExists(pyw) Then
  cmd = """" & pyw & """ """ & script & """"
ElseIf fso.FileExists(py) Then
  cmd = """" & py & """ """ & script & """"
Else
  cmd = "pythonw """ & script & """"
End If

' 0 = hidden window, False = do not wait
sh.Run cmd, 0, False
