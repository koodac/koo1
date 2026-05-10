' 검은 CMD 없이 GUI만 (더블클릭용). 안 되면 실행.bat 사용.
Option Explicit
Dim sh, fso, dir
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = dir

On Error Resume Next
sh.Run "pythonw.exe """ & dir & "\main_gui.py""", 0, False
If Err.Number <> 0 Then
  Err.Clear
  sh.Run "pyw """ & dir & "\main_gui.py""", 0, False
End If
If Err.Number <> 0 Then
  MsgBox "pythonw / pyw 를 실행하지 못했습니다." & vbCrLf & vbCrLf & "실행.bat 을 사용하거나 PATH 에 Python 을 추가하세요.", vbExclamation, "실행 오류"
End If
