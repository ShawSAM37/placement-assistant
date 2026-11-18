# Running 24/7 on an Android phone (Termux)

The bot is plain Python, so it runs in [Termux](https://github.com/termux/termux-app) on Android. Your phone is
already the remote control (Telegram); this makes it the host as well, with no PC or server.

**What works on the phone:** mail scanning, rule sorting, AI extraction, eligibility, Neo ID checks, notifications,
approvals, remembered answers, email applications.
**What doesn't:** Google-Form filling. Playwright / Chromium don't run on Android. When you tap Apply on a form,
the bot sends you the form link to open yourself.

Tested on Android 16 (ColorOS) with Termux v0.118.3. iOS can't run this.

## 1. Install Termux (and Termux:Boot)

Use the **GitHub / F-Droid** builds, not the outdated Play Store one:

- Termux: <https://github.com/termux/termux-app/releases> (`…github-debug_arm64-v8a.apk`)
- Termux:Boot: <https://github.com/termux/termux-boot/releases>

Verify each file's SHA-256 against the checksum file in the same release. Install both APKs (Files app → tap the
APK → allow "install unknown apps"). Some vendors (OPPO) refuse `adb install`; installing by tapping works.
**Open Termux:Boot once** — Android only delivers the boot signal to an app that has been opened.

## 2. Install Python and the libraries (in Termux)

```bash
pkg update -y
pkg install -y python git
pip install httpx pyyaml python-dotenv openpyxl pytest
```

(Do **not** install `playwright`; it has no Android build.)

## 3. Get the code and your private files onto the phone

```bash
git clone https://github.com/ShawSAM37/placement-assistant.git ~/placement-assistant
cd ~/placement-assistant
cp profile.example.yaml profile.yaml && cp .env.example .env     # then edit both (nano .env)
```

Set `resume_path` in `profile.yaml` to a path on the phone (e.g. `/data/data/com.termux/files/home/resume.pdf`).
Keep `.env` private: `chmod 600 .env`.

To **move an existing installation** (including its database) from a PC instead, use `adb push` of an archive and
extract it in Termux; stop the PC copy first. One copy per bot token.

## 4. Start it and keep it alive

```bash
cp phone/*.sh ~/placement-assistant/ && chmod +x ~/placement-assistant/*.sh
cd ~/placement-assistant && ./run_bot.sh &        # restarts the bot 15 s after any crash
```

`run_bot.sh` also takes a wake lock so the phone doesn't sleep the CPU. Stop it with `./stop_bot.sh`.

**Start after a reboot:** create `~/.termux/boot/start-placement-bot.sh`:

```bash
#!/data/data/com.termux/files/usr/bin/bash
termux-wake-lock
cd "$HOME/placement-assistant" || exit 1
pgrep -f run_bot.sh >/dev/null || setsid nohup ./run_bot.sh >/dev/null 2>&1 &
```

```bash
mkdir -p ~/.termux/boot && chmod +x ~/.termux/boot/start-placement-bot.sh
```

After a reboot, unlock the phone once, wait a minute or two, then send `/providers` to the bot.

## 5. Android settings you must change yourself

Without these Android will eventually kill the bot (menus differ by brand):

1. **Battery:** Settings → Battery → Termux → *Unrestricted* / *Allow background activity*. Same for **Termux:Boot**.
2. **Auto-launch / auto-start:** allow it for Termux and Termux:Boot (OPPO / Xiaomi / Huawei hide this setting).
3. **Lock Termux** in the recent-apps screen and **don't swipe it away**; keep its notification (it is the background
   service). The bot also holds a wake lock.
4. Optional: Developer options → *Disable child process restrictions* if you run many processes (this bot runs two).

## Updating from a PC over USB

With USB debugging on and the **debug** Termux build installed (so `adb shell run-as com.termux` works),
`phone/deploy.ps1` pushes the code and restarts the bot, leaving your `.env`, profile and database untouched:

```powershell
# set $env:ADB to your adb.exe if it is not on PATH
.\phone\deploy.ps1
```

Alternatively `git pull` inside Termux and `./stop_bot.sh; ./run_bot.sh &`.

## Checking on it

- `/providers` in Telegram answers only if the bot is alive.
- In Termux: `tail data/bot.log`, `pgrep -af "run_bot|pa run"`.
- Time zone: set `TZ` in `run_bot.sh` (default `Asia/Kolkata`); deadlines are compared in local time.

## Security

`.env` holds your mail app password and Telegram token in Termux's private app folder. Anyone with root, ADB access to
a debuggable Termux, or your unlocked phone can read it. Use a screen lock, and revoke the app password if the phone
is lost. See [../SECURITY.md](../SECURITY.md).
