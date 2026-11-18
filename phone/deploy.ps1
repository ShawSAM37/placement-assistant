# Push the current code to the phone (Termux) over USB and restart the bot there.
# Your .env, profile.yaml and database on the phone are NOT touched.
# Needs: adb on this PC, USB debugging allowed, Termux installed (debug build: run-as must work).
$adb  = if ($env:ADB) { $env:ADB } else { 'adb' }   # set $env:ADB if adb is not on PATH
$root = Split-Path -Parent $PSScriptRoot
$TP   = '/data/data/com.termux/files'
$tgz  = Join-Path $env:TEMP 'pa-code.tgz'

function Tx([string]$script) {
  $b64  = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($script))
  $envs = "HOME=$TP/home PREFIX=$TP/usr PATH=$TP/usr/bin LD_LIBRARY_PATH=$TP/usr/lib TMPDIR=$TP/usr/tmp " +
          "LANG=en_US.UTF-8 TZ=Asia/Kolkata PYTHONIOENCODING=utf-8"
  & $adb shell "run-as com.termux env $envs $TP/usr/bin/bash -c 'echo $b64 | base64 -d | bash'" 2>&1
}

if ((& $adb devices | Select-String '\sdevice$').Count -eq 0) { throw 'No authorised phone found (adb devices).' }

# code only: no .env, profile, data/ or caches
& tar.exe -czf $tgz --exclude='__pycache__' --exclude='.pytest_cache' -C $root pa tests demo phone README.md requirements.txt .env.example profile.example.yaml
& $adb push $tgz /data/local/tmp/pa-code.tgz | Select-Object -Last 1
& $adb shell 'chmod 644 /data/local/tmp/pa-code.tgz'
Tx 'cd $HOME && cp /data/local/tmp/pa-code.tgz . && tar xzf pa-code.tgz -C $HOME/placement-assistant && rm -f pa-code.tgz && cp $HOME/placement-assistant/phone/*.sh $HOME/placement-assistant/ && chmod +x $HOME/placement-assistant/*.sh && echo code-updated'
& $adb shell 'rm -f /data/local/tmp/pa-code.tgz'
Remove-Item $tgz -Force -ErrorAction SilentlyContinue

# restart the bot
Tx 'cd $HOME/placement-assistant && ./stop_bot.sh; sleep 2; (setsid nohup ./run_bot.sh >/dev/null 2>&1 &); sleep 6; pgrep -af "run_bot|pa run"'
