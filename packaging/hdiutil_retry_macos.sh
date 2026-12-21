# shellcheck shell=bash
# Sourced by the macOS packaging scripts; not run on its own.
#
# hdiutil fails now and then with "Resource busy" on the GitHub macOS runners (XProtect
# scanning the image at the wrong moment, https://gitlab.kitware.com/cmake/cmake/-/issues/25671).
# `hdiutil_retry <command...>` runs the command (a function or a program that calls hdiutil)
# up to five times, pausing between the attempts. Only "Resource busy" is retried: any other
# failure ends at once with the command's own exit code. Every failure is printed with the
# text of the error. The pauses (seconds, one per retry) can be shortened for a test:
#   AILURUS_HDIUTIL_PAUSES="0 0 0 0"
hdiutil_retry() {
    local pauses attempt=1 max out rc
    read -r -a pauses <<< "${AILURUS_HDIUTIL_PAUSES:-5 10 20 30}"
    max=$(( ${#pauses[@]} + 1 ))
    while :; do
        rc=0
        out="$("$@" 2>&1)" || rc=$?
        [ "$rc" -ne 0 ] || return 0
        echo "hdiutil failed (attempt $attempt of $max, exit $rc): $out" >&2
        case "$out" in *"Resource busy"*) ;; *) return "$rc" ;; esac
        [ "$attempt" -lt "$max" ] || return "$rc"
        echo "Resource busy: trying again in ${pauses[$((attempt - 1))]} s" >&2
        sleep "${pauses[$((attempt - 1))]}"
        attempt=$((attempt + 1))
    done
}
