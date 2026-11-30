#!/bin/bash
# Explicit advanced pmxcfs database recovery, executed after standard subjects.

no_running_guests() {
  local r=""; command -v pct >/dev/null 2>&1 && r+="$(pct list 2>/dev/null | awk 'NR>1 && $2=="running" {print "LXC " $1}')"
  if command -v qm >/dev/null 2>&1; then [[ -z "$r" ]] || r+=$'\n'; r+="$(qm list 2>/dev/null | awk 'NR>1 && $3=="running" {print "VM " $1}')"; fi
  [[ -z "$r" ]] || fail "cluster-state recovery refused while guests are running:\n$r"
}

restore_cluster_state() {
  local db="$workspace/var/lib/pve-cluster/config.db" status nodes newdb; printf '\n== Proxmox cluster state (ADVANCED) ==\n'; [[ -f "$db" ]] || fail "backup contains no config.db"
  no_running_guests
  if command -v pvecm >/dev/null 2>&1; then status="$(pvecm status 2>/dev/null)" || status=""; nodes="$(printf '%s\n' "$status" | awk -F: '/^Nodes:/ {gsub(/[[:space:]]/,"",$2); print $2; exit}')"; [[ "$nodes" =~ ^[0-9]+$ ]] && (( nodes > 1 )) && fail "cluster-state recovery refused on multi-node cluster (nodes: $nodes)"; fi
  printf 'This replaces the complete pmxcfs database and requires reboot. Type RESTORE to continue: '; IFS= read -r answer
  [[ "$answer" == RESTORE ]] || { SKIPPED+=("Proxmox cluster state (confirmation not provided)"); return; }
  if [[ "$dry_run" == true ]]; then printf '  would stop pve-cluster and install config.db mode 0600\n'; else
    systemctl stop pve-cluster || fail "could not stop pve-cluster"; systemctl is-active --quiet pve-cluster && fail "pve-cluster is still active"
    newdb="/var/lib/pve-cluster/.config.db.forge-new.$$"; install -o root -g root -m 0600 "$db" "$newdb" || { systemctl start pve-cluster >/dev/null 2>&1 || true; fail "could not stage config.db"; }
    mv -f "$newdb" /var/lib/pve-cluster/config.db || { rm -f "$newdb"; systemctl start pve-cluster >/dev/null 2>&1 || true; fail "could not replace config.db"; }
  fi
  RESTORED+=("Proxmox cluster state"); cluster_state_restored=true; reboot_required=true; warn "pve-cluster left stopped after config.db recovery; verify hostname/hosts and reboot"
}
