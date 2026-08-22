Option Explicit
' Silent launcher for app_gui.py.
' Prefers a local .venv (created by setup_env.bat) if present,
' otherwise falls back to whatever Python is on the system PATH.

Dim WshShell, fso, scriptDir, targetScript, venvPyw
Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
targetScript = scriptDir & "\app_gui.py"
venvPyw = scriptDir & "\.venv\Scripts\pythonw.exe"

WshShell.CurrentDirectory = scriptDir

On Error Resume Next
Err.Clear

If fso.FileExists(venvPyw) Then
    WshShell.Run """" & venvPyw & """ """ & targetScript & """", 0, False
Else
    WshShell.Run "pythonw.exe """ & targetScript & """", 0, False
End If

If Err.Number <> 0 Then
    Err.Clear
    ' Something's wrong with pythonw on PATH (not installed / not found).
    ' Open a visible window running plain "python" so any error is visible.
    WshShell.Run "cmd /k python """ & targetScript & """", 1, False
    If Err.Number <> 0 Then
        MsgBox "Could not start Python." & vbCrLf & vbCrLf & _
               "Make sure Python is installed and on PATH, or run setup_env.bat " & _
               "in this folder once to create a dedicated environment.", _
               vbExclamation, "Compensator Design"
    End If
End If
