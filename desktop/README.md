# NANOPlasty desktop app (macOS and Windows)

A small window for running NANOPlasty without the command line. You fill in a form, click
**Run assembly**, and the log appears in the window. The app writes the configuration file for
you (saved in the output folder as `config_<project>.txt`), so you can rerun it later from the
command line if you need to.

Download the latest version from the
[Releases page](https://github.com/ndierckx/NANOPlasty/releases/latest):

| Computer | File |
|---|---|
| Mac with Apple Silicon (M1/M2/M3/M4…) | `NANOPlasty-<version>-macOS-arm64.zip` |
| Mac with an Intel processor | `NANOPlasty-<version>-macOS-x86_64.zip` |
| Windows 10/11 (64-bit) | `NANOPlasty-<version>-windows-x64.zip` |

Not sure which Mac you have? Apple menu → **About This Mac**: "Chip: Apple M…" means Apple Silicon,
"Processor: Intel…" means Intel.

Both apps are **portable**. Unzip them and run them; nothing else needs installing (on Windows you
need WSL2, which is a one-time Windows feature, see below).

---

## macOS

1. Unzip the download. You get `NANOPlasty.app`. You can move it anywhere, e.g. to *Applications*
   or a USB drive.
2. The app is not signed by Apple, so the first time you open it macOS will say it "cannot be
   opened" or "cannot verify the developer". To allow it:
   - **macOS 15 (Sequoia) and later:** double-click the app and click **Done**. Then open
     **System Settings → Privacy & Security**, scroll down to the message about NANOPlasty, click
     **Open Anyway** and confirm with your password.
   - **macOS 14 and earlier:** right-click (or Control-click) the app, choose **Open**, then
     click **Open** again.
   - Or, in Terminal: `xattr -dr com.apple.quarantine /path/to/NANOPlasty.app`

   You only need to do this once per downloaded version.
3. Fill in the form and click **Run assembly**.

Everything NANOPlasty needs (Perl and its modules, BLAST+, kalign, GNU coreutils) is inside the app.

---

## Windows

On Windows, NANOPlasty runs inside **WSL2** (Windows Subsystem for Linux). WSL2 is a free part of
Windows. You turn it on once, and the app sets up its own private Linux engine in it. You do
**not** have to install Ubuntu or use Linux yourself.

### Step 1: Check your Windows version

You need **Windows 11**, or **Windows 10 version 2004 (build 19041) or later**.
Press <kbd>Win</kbd>+<kbd>R</kbd>, type `winver` and press Enter to check.

### Step 2: Install WSL2 (one time, needs administrator rights)

1. Click **Start**, type **PowerShell**, right-click **Windows PowerShell** and choose
   **Run as administrator**.
2. Run:

   ```powershell
   wsl --install --no-distribution
   ```

3. **Restart your computer** when it finishes.

If WSL is already installed, run `wsl --update` instead, to make sure it is recent.

> **No administrator rights?** Ask your IT department to "enable WSL2 (Windows Subsystem for
> Linux) and the Virtual Machine Platform". After that, everything else works without admin
> rights.

### Step 3: Run NANOPlasty

1. Unzip `NANOPlasty-<version>-windows-x64.zip` (right-click → **Extract All…**). Keep the
   whole `NANOPlasty` folder together. The `engine` folder inside it is required.
2. Open the folder and double-click **NANOPlasty.exe**. If Windows SmartScreen warns you, click
   **More info → Run anyway**.
3. Click **Set up engine** at the top. This imports the NANOPlasty Linux engine into WSL2 and
   takes a minute or two. You only do this once, and again after each NANOPlasty update.
4. When the top line says *Engine: WSL2 engine ready*, fill in the form and click
   **Run assembly**.

### Troubleshooting on Windows

| Problem | What to do |
|---|---|
| *"WSL2 is not installed or not enabled"* | Do step 2 and restart. Then run `wsl --status` in PowerShell; it should show "Default Version: 2". |
| Error `0x80370102` or a message about **virtualisation** | Virtualisation is off in your BIOS/UEFI. Check Task Manager → Performance → CPU → "Virtualization: Enabled". If it says Disabled, enable *Intel VT-x* / *AMD-V (SVM)* in the BIOS, or ask IT. |
| *"Engine … is installed, but this app is …"* | You updated the app. Click **Set up engine** once to update the engine too. |
| The assembly is slow or runs out of memory | By default WSL2 can use at most half of your RAM. Create a text file `%UserProfile%\.wslconfig` containing the two lines `[wsl2]` and `memory=16GB` (adjust to your computer), run `wsl --shutdown` in PowerShell, then run again. |
| *"Only files on a local drive letter … can be used"* | Copy the reads to a local disk (C:, D:, …). Network paths (`\\server\share`) are not supported. |

To remove the engine completely: `wsl --unregister NANOPlasty` in PowerShell, then delete
`%LOCALAPPDATA%\NANOPlasty`.

---

## Tips for both systems

- **Use paths without spaces or special characters**, for both the reads and the output folder,
  e.g. `/Users/me/nanoplasty/run1` or `C:\nanoplasty\run1`. NANOPlasty cannot handle spaces in
  paths, and the app warns you if a path has them.
- **Reads** can be a single file (`.fastq`, `.fasta`, `.fastq.gz`, …) or a folder of read files.
- **Reuse database**: when you run the same dataset again, choose the previous output folder here
  instead of the reads. NANOPlasty then skips building the read database.
- **Load config… / Save config…** read and write normal NANOPlasty configuration files, so you
  can share settings or switch between the app and the command line.
- Every option is explained in the [main README](../README.md#configuration-file).

---

## For maintainers: how the apps are built

The workflow [`.github/workflows/desktop-app.yml`](../.github/workflows/desktop-app.yml) rebuilds
both apps automatically:

- **When a release is published** on GitHub (Releases → *Draft a new release* → choose a tag such as
  `v0.5` → *Publish*), it builds the three zips and attaches them to that release. This takes about
  15 minutes.
- On pull requests that touch the app, the script or the resources, and when started by hand
  (Actions → *Desktop apps* → *Run workflow*), it builds the zips and keeps them as downloadable
  workflow artifacts. Nothing is attached to a release.

What it does:

| Part | How it is made |
|---|---|
| GUI | [`nanoplasty_gui.py`](nanoplasty_gui.py), Python/Tkinter, frozen with PyInstaller. The same code runs on both systems. |
| macOS engine | [`build_engine.sh`](build_engine.sh) creates a conda environment (conda-forge + bioconda: perl, blast ≥ 2.16, kalign3, coreutils, pigz), installs MCE and Parallel::ForkManager from CPAN with cpanm (bioconda's perl-mce has no Apple Silicon build), trims it, and copies it into `NANOPlasty.app/Contents/Resources/engine`. Separate builds run on Apple Silicon and Intel runners. |
| Windows engine | [`windows/wsl.Dockerfile`](windows/wsl.Dockerfile) builds on the main [`Dockerfile`](../Dockerfile), trims it and exports the result as `engine/nanoplasty-wsl.tar.gz`. The app imports that file into WSL2 as the `NANOPlasty` distribution and runs `perl /opt/nanoplasty/NANOPlasty0.4.pl` there. |

Notes:

- A release made by another workflow with the default `GITHUB_TOKEN` does not trigger this
  workflow. Publish releases by hand, or with a personal token.
- When the script is renamed (e.g. `NANOPlasty0.5.pl`), update `SCRIPT_NAME` in
  `nanoplasty_gui.py`, the last line of `windows/wsl.Dockerfile`, and the `ENTRYPOINT` of the
  main `Dockerfile`. `build_engine.sh` picks up the newest script by itself.
- The macOS app is only ad-hoc signed. To remove the Gatekeeper warning you need an Apple
  Developer ID ($99/year), and you would add `codesign --options runtime` with that identity plus
  `xcrun notarytool submit` to the macOS job.
- To try the GUI from a source checkout (Linux or macOS, with perl, BLAST+ and kalign on `PATH`):
  `python3 desktop/nanoplasty_gui.py`.
