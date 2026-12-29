#!/usr/bin/env python3
"""Temporary reviewed application-specific updater definitions.

Compatibility only while generic mechanisms replace the existing adapters.
Do not add further application-specific bodies or identities here.
"""
import re


# Reviewed executable bodies from official Community Scripts.
# Exact structural recognition is deliberate: a new migration or update command
# must not be silently skipped. Comments and surrounding whitespace do not
# affect matching. These strings are compared as data, never executed.
REVIEWED_BODIES = {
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
    "pihole": False,
}
