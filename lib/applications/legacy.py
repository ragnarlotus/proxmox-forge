#!/usr/bin/env python3
"""Temporary reviewed application-specific updater definitions.

Compatibility only while generic mechanisms replace the existing adapters.
Do not add further application-specific bodies or identities here.
"""
import re


# Reviewed executable bodies from official Community Scripts and WGDashboard.
# Exact structural recognition is deliberate: a new migration or update command
# must not be silently skipped. Comments and surrounding whitespace do not
# affect matching. These strings are compared as data, never executed.
REVIEWED_BODIES = {
    "wireguard": r'''header_info
check_container_storage
check_container_resources
run_os_update''',
    "pihole": r'''header_info
check_container_storage
check_container_resources
if [[ ! -d /etc/pihole ]]; then
msg_error "No ${APP} Installation Found!"
exit
fi
msg_info "Updating PiHole"
set +e
apt_update_safe
$STD apt upgrade -y
/usr/local/bin/pihole -up
msg_ok "Updated PiHole"
msg_ok "Updated successfully!"
exit''',
    "wireguard_deb": r'''if [[ ! -d /etc/wireguard ]]; then
msg_error "No ${APP} Installation Found!"
exit
fi
ensure_dependencies git
msg_info "Updating LXC"
apt_update_safe
$STD apt upgrade -y
if [[ -d /etc/wgdashboard ]]; then
sleep 2
cd /etc/wgdashboard/src
$STD ./wgd.sh update -y
$STD ./wgd.sh start
fi
msg_ok "Updated LXC"
msg_ok "Updated successfully!"''',
    "wgdashboard": r'''_determineOS
if ! python3 --version > /dev/null 2>&1
then
printf "[WGDashboard] Python is not installed, trying to install now\n"
_installPython
else
printf "[WGDashboard] %s Python is installed\n" "$heavy_checkmark"
fi
_checkPythonVersion
_installPythonVenv
_installPythonPip
new_ver=$($venv_python -c "import json; import urllib.request; data = urllib.request.urlopen('https://api.github.com/repos/WGDashboard/WGDashboard/releases/latest').read(); output = json.loads(data);print(output['tag_name'])")
if [ "$commandConfirmed" = "true" ]; then
printf "[WGDashboard] Confirmation granted.\n"
up="Y"
else
printf "[WGDashboard] Are you sure you want to update to the %s? (Y/N): " "$new_ver"
read up
fi
if [ "$up" = "Y" ] || [ "$up" = "y" ]; then
printf "[WGDashboard] Shutting down WGDashboard\n"
if check_wgd_status; then
stop_wgd
fi
mv wgd.sh wgd.sh.old
printf "[WGDashboard] Downloading %s from GitHub..." "$new_ver"
{ date; git stash; git pull https://github.com/WGDashboard/WGDashboard.git $new_ver --force; } >> ./log/update.txt
chmod +x ./wgd.sh
sudo ./wgd.sh install
printf "[WGDashboard] Update completed!\n"
rm wgd.sh.old
else
printf "[WGDashboard] Update Canceled.\n"
fi''',
}


def function_body(script, name):
    matches = re.findall(r"^(?:function )?" + re.escape(name) +
                         r"\(\) \{\n(.*?)^\}", script, re.M | re.S)
    if len(matches) != 1:
        return None
    return "\n".join(line.strip() for line in matches[0].splitlines()
                     if line.strip() and not line.lstrip().startswith("#"))


# Temporary APT prerequisites of existing availability adapters. Preserve
# index evidence even when the reviewed definition is unavailable or changed;
# only an exact reviewed body can establish legacy availability.
LEGACY_APT_REQUIRED = {
    "wireguard": True,
    "pihole": False,
}
