Set WshShell = CreateObject("WScript.Shell")
Set FSO = CreateObject("Scripting.FileSystemObject")
ScriptDir = FSO.GetParentFolderName(WScript.ScriptFullName)
BatPath = FSO.BuildPath(ScriptDir, "run_silent.bat")
WshShell.Run """" & BatPath & """", 0, False
