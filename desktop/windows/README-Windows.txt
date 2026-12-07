NANOPlasty for Windows
======================

NANOPlasty runs inside WSL2 (Windows Subsystem for Linux), a free part of Windows.

FIRST TIME ONLY
---------------
1. Install WSL2 (needs administrator rights):
   - Start menu -> type PowerShell -> right-click "Windows PowerShell" -> Run as administrator
   - Run:   wsl --install --no-distribution
   - Restart the computer.
   (Already have WSL? Run  wsl --update  instead.)

2. Double-click NANOPlasty.exe in this folder.
   If SmartScreen warns you: click "More info" -> "Run anyway".

3. Click "Set up engine" at the top of the window and wait a minute or two.

EVERY TIME
----------
Open NANOPlasty.exe, fill in the form, click "Run assembly".

Keep this whole folder together: the "engine" folder is needed.
Use folders without spaces, e.g. C:\nanoplasty\run1
After updating NANOPlasty, click "Set up engine" once more.

Full instructions and troubleshooting:
https://github.com/ndierckx/NANOPlasty/blob/main/desktop/README.md#windows
