#!/bin/sh
# Keep codebase-memory's runtime files out of macOS's tmp_cleaner (Issue #1477).
#
# /usr/libexec/tmp_cleaner (launchd com.apple.tmp_cleaner, every day at 0:00) deletes the
# regular files under /tmp whose atime, mtime and ctime are all more than 3 days old.
# codebase-memory keeps its daemon's flock files in ${CBM_RUNTIME_DIR:-/private/tmp}/
# cbm-daemon-<uid>/ and never updates their times; a cohort lock deleted under a running
# daemon leaves that daemon "pre-cohort/unknown" and every CLI refused until it exits (#1469,
# docs/ops/platform/macos.md). This script `touch -c`es the regular files already there:
#   - no file is created (-c) or deleted, the inode stays: the engine re-validates a lock by
#     device, inode, owner, mode 0600, one link and no ACL, never by its times;
#   - sockets are skipped: the engine compares a socket's ctime with the one it recorded;
#   - symlinks are skipped: their target is not the engine's file.
#
# Usage:
#   cbm_lock_touch.sh              touch once (launchd runs this)
#   cbm_lock_touch.sh --print-dir  print the runtime dir it would touch
#   cbm_lock_touch.sh install      copy this script to ~/.local/share/<github_repo>/ and
#                                  load the launchd agent (RunAtLoad, 12:00 and 23:45 daily)
#   cbm_lock_touch.sh uninstall    unload the agent and remove the plist and the copy
# install and uninstall run from a checkout: the agent's label com.<github_repo>.cbm-lock-touch,
# the copy's directory and the log's ~/Library/Logs/<github_repo>/ are named after
# github_repo of the tools/ops/workflow.json beside this script (#1514, read through
# workflow_config.py as monitor_runner.sh names its own); settings that cannot be read stop
# them before anything is written. The copy launchd runs only touches and reads no settings.
# POSIX sh on purpose: launchd starts it with /bin/sh and its own short PATH, and the
# MacPorts bash that coordinator_lib.sh needs is not on it.

usage() {
    echo "usage: cbm_lock_touch.sh [--print-dir | install | uninstall]" >&2
    exit 2
}

runtime_dir() {
    parent=${CBM_RUNTIME_DIR:-/private/tmp}
    parent=${parent%/}
    printf '%s/cbm-daemon-%s\n' "$parent" "$(id -u)"
}

inode_of() {
    ls -di -- "$1" 2>/dev/null | awk '{print $1}'
}

touch_all() {
    dir=$(runtime_dir)
    stamp=$(date '+%Y-%m-%dT%H:%M:%S%z')
    if [ ! -d "$dir" ] || [ -L "$dir" ]; then
        echo "$stamp no runtime dir $dir"
        return 0
    fi
    touched=0
    skipped=0
    failed=0
    for path in "$dir"/cbm-*; do
        [ -e "$path" ] || [ -L "$path" ] || continue
        name=${path##*/}
        if [ -L "$path" ] || [ ! -f "$path" ]; then
            echo "skipped $name (not a regular file)"
            skipped=$((skipped + 1))
            continue
        fi
        if [ ! -O "$path" ]; then
            echo "skipped $name (not owned)"
            skipped=$((skipped + 1))
            continue
        fi
        before=$(inode_of "$path")
        if ! touch -c -- "$path"; then
            echo "failed $name (touch)"
            failed=$((failed + 1))
            continue
        fi
        after=$(inode_of "$path")
        if [ -z "$after" ]; then
            # Gone between the listing and the touch: the engine removed it; -c made nothing.
            echo "gone $name"
        elif [ "$before" != "$after" ]; then
            echo "failed $name (inode $before -> $after)"
            failed=$((failed + 1))
        else
            echo "touched $name inode=$after"
            touched=$((touched + 1))
        fi
    done
    echo "$stamp done dir=$dir touched=$touched skipped=$skipped failed=$failed"
    [ "$failed" -eq 0 ]
}

xml_escape() {
    printf '%s' "$1" | sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g'
}

# repo_name: github_repo of the workflow settings beside this script, into $repo; exit 2
# with the reason when no Python (3.8 or later) reads them.
repo_name() {
    here=$(cd "$(dirname "$0")" && pwd) || exit 2
    reason="找不到 3.8 以上的 Python（用 STOCK_PYTHON 指定）"
    for py in "${STOCK_PYTHON:-}" python3.12 python3 python; do
        [ -n "$py" ] && command -v "$py" >/dev/null 2>&1 || continue
        if out=$("$py" -X utf8 "$here/workflow_config.py" shell 2>&1); then
            repo=$(printf '%s\n' "$out" | sed -n "s/^wf_github_repo=//p")
            repo=${repo#\'}
            repo=${repo%\'}
            [ -n "$repo" ] && return 0
            reason="workflow_config.py 沒有給 github_repo"
        else
            reason=$out
        fi
        break
    done
    echo "cbm_lock_touch: 流程設定讀不到（$here/workflow.json）：$reason; refusing to $1" >&2
    exit 2
}

paths() {
    # An empty HOME would point the plist, the copy and uninstall's rm at /Library and /.local.
    if [ -z "${HOME:-}" ]; then
        echo "HOME is empty; refusing to $1" >&2
        exit 2
    fi
    repo_name "$1"
    label="com.$repo.cbm-lock-touch"
    copy_dir="$HOME/.local/share/$repo"
    copy="$copy_dir/cbm_lock_touch.sh"
    plist="$HOME/Library/LaunchAgents/$label.plist"
    log_dir="$HOME/Library/Logs/$repo"
    log="$log_dir/cbm-lock-touch.log"
    domain="gui/$(id -u)"
}

write_plist() {
    cat >"$1" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$label</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/sh</string>
    <string>$(xml_escape "$copy")</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>StartCalendarInterval</key>
  <array>
    <dict>
      <key>Hour</key>
      <integer>12</integer>
      <key>Minute</key>
      <integer>0</integer>
    </dict>
    <dict>
      <key>Hour</key>
      <integer>23</integer>
      <key>Minute</key>
      <integer>45</integer>
    </dict>
  </array>
  <key>StandardOutPath</key>
  <string>$(xml_escape "$log")</string>
  <key>StandardErrorPath</key>
  <string>$(xml_escape "$log")</string>
</dict>
</plist>
EOF
}

install_agent() {
    paths install
    mkdir -p "$copy_dir" "$log_dir" "$HOME/Library/LaunchAgents" || exit 1
    cp -- "$0" "$copy.tmp" && chmod 755 "$copy.tmp" && mv -f "$copy.tmp" "$copy" || exit 1
    write_plist "$plist.tmp" && mv -f "$plist.tmp" "$plist" || exit 1
    # Not loaded yet is fine; a loaded one is replaced so the new plist takes effect.
    launchctl bootout "$domain/$label" 2>/dev/null
    if ! launchctl bootstrap "$domain" "$plist"; then
        # Right after bootout launchd may not have let go yet (5: Input/output error).
        echo "launchctl bootstrap $domain $plist failed; run install again" >&2
        exit 1
    fi
    echo "installed $label: $plist -> $copy (log $log)"
    echo "check: launchctl print $domain/$label | grep -E 'state|last exit code'; tail $log"
}

uninstall_agent() {
    paths uninstall
    launchctl bootout "$domain/$label" 2>/dev/null
    rm -f -- "$plist" "$copy"
    echo "uninstalled $label (log kept: $log)"
}

case "$#:${1:-}" in
    0:) touch_all ;;
    1:--print-dir) runtime_dir ;;
    1:install) install_agent ;;
    1:uninstall) uninstall_agent ;;
    *) usage ;;
esac
