Option Explicit
Dim fso, sh, root, py, script, q
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
root = fso.GetParentFolderName(WScript.ScriptFullName)
py = fso.BuildPath(root, "venv\Scripts\pythonw.exe")
script = fso.BuildPath(root, "app\server.py")
If Not fso.FileExists(fso.BuildPath(root, "runtime_version.txt")) Then WScript.Quit 5
q = Chr(34)
sh.CurrentDirectory = root
sh.Run q & py & q & " " & q & script & q, 0, False
