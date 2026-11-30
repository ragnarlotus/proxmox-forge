#!/bin/bash
# Standard restore subjects and their execution order.

restore_proxmox() {
  local src="$workspace/etc/pve" current backup_node; printf '\n== Proxmox configuration ==\n'
  [[ -d "$src" ]] || { SKIPPED+=("Proxmox configuration (missing)"); return; }
  mountpoint -q /etc/pve || fail "/etc/pve is not mounted; granular Proxmox restore requires pmxcfs"
  for p in datacenter.cfg jobs.cfg replication.cfg storage.cfg user.cfg vzdump.cron; do copy_file "$src/$p" "/etc/pve/$p"; done
  for p in mapping firewall sdn virtual-guest; do copy_dir "$src/$p" "/etc/pve/$p"; done
  copy_file "$src/ha/resources.cfg" /etc/pve/ha/resources.cfg; copy_file "$src/ha/rules.cfg" /etc/pve/ha/rules.cfg
  mapfile -t nodes < <(find "$src/nodes" -mindepth 1 -maxdepth 1 -type d -printf '%f\n' 2>/dev/null | sort)
  if (( ${#nodes[@]} == 1 )); then
    backup_node="${nodes[0]}"; current="$(hostname -s)"
    copy_dir "$src/nodes/$backup_node/lxc" "/etc/pve/nodes/$current/lxc"; copy_dir "$src/nodes/$backup_node/qemu-server" "/etc/pve/nodes/$current/qemu-server"; copy_file "$src/nodes/$backup_node/host.fw" "/etc/pve/nodes/$current/host.fw"
    [[ "$backup_node" == "$current" ]] || warn "guest configuration mapped from backup node '$backup_node' to '$current'"
  elif (( ${#nodes[@]} > 1 )); then warn "multiple backup nodes found; node-specific guest configuration skipped"; fi
  RESTORED+=("Proxmox configuration")
}

restore_network() {
  printf '\n== Network ==\nNetwork restore can change connectivity/interface naming. Restore it? [yes/no]: '; IFS= read -r answer
  [[ "$answer" == yes ]] || { SKIPPED+=("Network (declined)"); return; }
  for p in etc/network/interfaces etc/network/interfaces.d etc/hostname etc/hosts etc/resolv.conf; do copy_path "$p"; done
  RESTORED+=("Network"); reboot_required=true
}

restore_apt() {
  local f b; printf '\n== APT repositories & custom configuration ==\n'
  copy_path etc/apt/sources.list; for p in sources.list.d preferences.d auth.conf.d keyrings; do copy_path "etc/apt/$p"; done
  if [[ -d "$workspace/etc/apt/apt.conf.d" ]]; then while IFS= read -r -d '' f; do b="$(basename "$f")"; case "$b" in 99-*|no-*) copy_file "$f" "/etc/apt/apt.conf.d/$b";; esac; done < <(find "$workspace/etc/apt/apt.conf.d" -maxdepth 1 -type f -print0); fi
  RESTORED+=("APT repositories & custom configuration")
}

restore_custom_services() {
  local f rel dst; printf '\n== Custom services & schedules ==\n'
  for root in etc/systemd/system etc/cron.d etc/cron.hourly etc/cron.daily etc/cron.weekly etc/cron.monthly etc/cron.yearly; do
    [[ -d "$workspace/$root" ]] || continue
    while IFS= read -r -d '' f; do rel="${f#"$workspace/$root"/}"; dst="/$root/$rel"; if command -v dpkg-query >/dev/null 2>&1 && dpkg-query -S "$dst" >/dev/null 2>&1; then continue; fi; copy_file "$f" "$dst"; done < <(find "$workspace/$root" -type f -print0)
  done
  copy_path etc/crontab; RESTORED+=("Custom services & schedules"); warn "custom systemd units restored without package-generated *.wants symlinks; review enablement"
}

restore_users() {
  printf '\n== Local users & authentication ==\nThis replaces passwd/shadow/group/gshadow/subuid/subgid. Continue? [yes/no]: '; IFS= read -r answer
  [[ "$answer" == yes ]] || { SKIPPED+=("Local users & authentication (declined)"); return; }
  for p in passwd shadow group gshadow subuid subgid shells; do copy_file "$workspace/etc/$p" "/etc/$p"; done; RESTORED+=("Local users & authentication")
}

restore_root_credentials() {
  local f; printf '\n== Root SSH & credentials ==\n'; copy_path root/.ssh; copy_path root/.forward
  while IFS= read -r -d '' f; do copy_file "$f" "/root/$(basename "$f")"; done < <(find "$workspace/root" -maxdepth 1 -type f -name '.smbcredentials-*' -print0 2>/dev/null)
  RESTORED+=("Root SSH & credentials")
}

restore_standard_subjects() {
  for n in $(printf '%s\n' "${!SELECTED[@]}" | sort -n); do
    case "$n" in
      1) restore_proxmox;; 2) restore_network;;
      3) restore_paths 'Storage & mounts' etc/fstab etc/nfs.conf etc/nfs.conf.d etc/idmapd.conf etc/iscsi etc/lvm etc/zfs;;
      4) restore_apt;; 5) restore_paths 'Forge configuration and custom scripts' opt/proxmox-forge/forge.conf opt/proxmox-forge/hooks.d opt/proxmox-forge/scripts.d opt/proxmox-forge/health.d;; 6) restore_custom_services;;
      7) restore_paths 'Host security' etc/ssh etc/fail2ban etc/nftables.conf etc/ufw etc/hosts.allow etc/hosts.deny;;
      8) restore_paths 'System tuning' etc/sysctl.conf etc/sysctl.d etc/modprobe.d etc/modules etc/modules-load.d etc/hdparm.conf etc/default/grub; warn "review restored kernel/module/GRUB tuning before reboot";;
      9) restore_users;; 10) restore_root_credentials;;
      11) restore_paths 'Root shell & editor configuration' root/.bashrc root/.bash_profile root/.profile root/.selected_editor;;
      12) restore_paths 'Root application configuration & state' root/.config root/.joe_state;;
      13) ;; 14) restore_paths 'Local executables (/usr/local/bin)' usr/local/bin;;
    esac
  done
}
