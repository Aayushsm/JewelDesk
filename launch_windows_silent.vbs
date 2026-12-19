' JewelDesk Silent Windows Launcher (no black Command Prompt window)
Option Explicit

Dim fso, shell, scriptDir, venvPyw, appFile, url, http, i, ready

Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
venvPyw = scriptDir & "\.venv\Scripts\pythonw.exe"
appFile = scriptDir & "\app.py"
url = "http://127.0.0.1:5001"

If Not fso.FileExists(venvPyw) Then
    MsgBox "Python virtual environment (.venv) was not found inside:" & vbCrLf & scriptDir & vbCrLf & vbCrLf & _
           "Please complete the one-time installation steps in README.md first.", vbCritical, "JewelDesk"
    WScript.Quit 1
End If

If Not fso.FileExists(appFile) Then
    MsgBox "Could not find app.py inside:" & vbCrLf & scriptDir, vbCritical, "JewelDesk"
    WScript.Quit 1
End If

Function IsRunning()
    On Error Resume Next
    Set http = CreateObject("MSXML2.ServerXMLHTTP.6.0")
    http.setTimeouts 1000, 1000, 1000, 1000
    http.Open "GET", url & "/health", False
    http.Send
    If Err.Number = 0 And http.Status = 200 Then
        IsRunning = True
    Else
        IsRunning = False
    End If
    Err.Clear
    On Error GoTo 0
End Function

' If already running, just open the browser right away.
If IsRunning() Then
    shell.Run url, 1, False
    WScript.Quit 0
End If

' Start JewelDesk silently in the background (window style 0 = hidden).
shell.CurrentDirectory = scriptDir
shell.Run """" & venvPyw & """ """ & appFile & """", 0, False

ready = False
For i = 1 To 40
    WScript.Sleep 250
    If IsRunning() Then
        ready = True
        Exit For
    End If
Next

If ready Then
    shell.Run url, 1, False
Else
    MsgBox "JewelDesk could not start. Please check logs\jeweldesk.log inside:" & vbCrLf & scriptDir, vbCritical, "JewelDesk"
    WScript.Quit 1
End If
