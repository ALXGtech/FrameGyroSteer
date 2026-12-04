# FrameGyroSteer F91 RC5p2 | Steam Frame

**First installation only. Leave Steam and SteamVR running.** Install Lepton in the default library and use SteamVR once before installing. Extract the whole ZIP into a new folder. In that folder, as the normal desktop user, run:

```sh
sh Install.sh
sh Install.sh status
```

`pending: install` means the request has been saved, not that the dashboard is installed. The extracted folder is not needed at startup. Continue your session. On the **next normal device boot**, the helper checks writer ordering, applies the transaction and requests the dashboard with SteamVR. Signing out, restarting Steam or putting the headset to sleep does not substitute for a new boot. PC streaming is not enabled at login.

After boot, `sh Install.sh status` should show `effective: installed (verified)` without a pending request. This verifies installed files and registrations, not a running overlay. Keep the ZIP for status and recovery if the installed launcher is unavailable.

## Remove

Select **Remove FrameGyroSteer** in the applications menu, or run:

```sh
sh "$HOME/.local/share/FrameGyroSteer/Remove.sh"
```

Type `REMOVE`. `pending: uninstall` keeps the current installation usable until the next normal boot. After that boot, `sh Install.sh status` should show `effective: no RC5 receipt` without a pending request. Personal profiles and unrelated registrations are kept.

## Recovery

If a request remains pending after boot, read `journalctl --user -b -u fgs-rc5-apply.service`. Do not manually delete a journal or overwrite changed files. To withdraw a pending request or settle an interrupted transaction, extract the same RC5 ZIP and run `sh Install.sh recover` (or installed `Remove.sh recover`). Recovery is also pending until the next boot. It rolls back uncommitted changes or finishes cleanup of a committed transaction. Check status before retrying. A foreign installation, modified managed file or changed registry during recovery can require manual review.

Requires ARM64 SteamOS VR, system CPython 3.14, stock SteamVR loader, system Noto Sans Regular/Bold, standard desktop paths and one writable HOME filesystem. No sudo. Native notices: `maintenance.zip` > `payload/fgs-native-release-notices.zip`.

## Кратко по-русски

Steam и SteamVR закрывать не нужно. Для первой установки распакуйте весь RC5 и выполните `sh Install.sh`. Для удаления выберите **Remove FrameGyroSteer** и введите `REMOVE`. `pending` означает, что запрос сохранён до следующей обычной загрузки шлема. После неё запустите `sh Install.sh status` из распакованной папки. Профили сохраняются. При прерывании используйте `sh Install.sh recover` из того же архива; восстановление тоже выполняется при следующей загрузке.
