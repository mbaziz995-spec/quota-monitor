Set fso = CreateObject("Scripting.FileSystemObject")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
Set ws = CreateObject("WScript.Shell")
ws.CurrentDirectory = dir

args = ""
For Each a In WScript.Arguments
    args = args & " """ & Replace(a, """", """""") & """"
Next

scriptPath = """" & dir & "\main.py""" & args
exe = "pythonw.exe"
On Error Resume Next
rc = ws.Run("cmd /c where pythonw.exe >nul 2>&1", 0, True)
If Err.Number <> 0 Or rc <> 0 Then
    exe = "python.exe"
End If
On Error GoTo 0

ws.Run exe & " " & scriptPath, 0, False
