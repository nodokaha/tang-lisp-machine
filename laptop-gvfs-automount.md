# laptop gvfs自動マウント設定メモ（2026-12-22）

前提: laptopはGuix System（/etc/config.scm、ck統合版）+ Guix Home（Gen 5）、
sway + ckセッション、polkit-gnome-ck入り。desktopは自動マウント済み。
こちらからlaptopへSSHできないため、適用は清涼の手元作業。

## 1. システム側（/etc/config.scm）

servicesにudisksを追加（polkitはck版が既に入っている前提）:

```scheme
(use-modules (gnu services desktop))  ; 既にあれば不要

;; (services ...) の中へ
(service udisks-service-type)
```

既に %desktop-services を使っている場合はudisks入りなので不要。
その場合は下のセッション側だけが不足している。

## 2. セッション側（Guix Home）

home manifestに gvfs を追加:

```scheme
(specifications->packages '("gvfs" ...))
```

gvfsのudisks2ボリュームモニタはdbus activationで起動するが、
swayではXDG autostartが自動では走らない。~/.config/sway/config に:

```
exec dbus-update-activation-environment --systemd DISPLAY WAYLAND_DISPLAY XDG_CURRENT_DESKTOP
exec /home/nodokaha/.guix-home/profile/libexec/gvfs-udisks2-volume-monitor
```

（dbus-update-activation-environment の行は既にある場合は重複させない。
XDG_SESSION_COOKIE の既存行と統合してよい）

## 3. ファイルマネージャ側

- Thunar: 設定 → 詳細 → ボリューム管理 → 「リムーバブルドライブを自動マウント」等を有効化
  （thunar-volman が必要。manifestに "thunar-volman" を追加）
- Nautilus/PCManFM等はgvfsモニタが動けば概ね自動

## 4. 適用手順

1. /etc/config.scm へ udisks-service-type を追加（必要な場合）
2. `sudo guix system reconfigure /etc/config.scm`
3. home manifestへ gvfs（+thunar-volman）追加、`guix home reconfigure`
4. sway configへexec行追加、再ログイン
5. カードを挿して /run/media/nodokaha/ 以下に自動マウントされるか確認

## 確認コマンド（laptop手元）

- `pgrep -a gvfs` … モニタが動いているか
- `udisksctl status` … udisksデーモン応答
- `gio mount -l` … ボリューム認識
