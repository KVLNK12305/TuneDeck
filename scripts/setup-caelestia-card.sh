#!/usr/bin/env bash
# Add (or with --remove, take out) the TuneDeck headset status in the Caelestia dashboard's Media tab.
# Changes only your own shell copy; run it again after a Caelestia update replaces Media.qml.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SHELL_DIR="${XDG_CONFIG_HOME:-${HOME}/.config}/quickshell/caelestia"
DASHBOARD="${SHELL_DIR}/modules/dashboard"
MEDIA="${DASHBOARD}/Media.qml"
CARD="${DASHBOARD}/media/TuneDeckCard.qml"
ART="${DASHBOARD}/media/tunedeck"

if [[ ! -f "${MEDIA}" ]]; then
    echo "✗ No personal Caelestia shell at ${SHELL_DIR}." >&2
    echo "  Copy yours there first, e.g.: cp -r /etc/xdg/quickshell/caelestia ${SHELL_DIR}" >&2
    exit 1
fi

# The page without anything this script added before.
CLEAN="$(sed -e '/\/\/ >>> tunedeck/,/\/\/ <<< tunedeck/d' -e 's/ + tunedeckCard\.space$//' "${MEDIA}")"

HEIGHT='    implicitHeight: Tokens.sizes.dashboard.mediaTabHeight'
MARGINS='        anchors.margins: Tokens.padding.large'
CONTENT='    RowLayout {'
if [[ "${1:-}" != "--remove" ]]; then
    for ANCHOR in "${HEIGHT}" "${MARGINS}" "${CONTENT}"; do
        if [[ "$(grep -cxF "${ANCHOR}" <<< "${CLEAN}")" != 1 ]]; then
            echo "✗ This Caelestia version's Media.qml has a different layout; nothing was changed." >&2
            exit 1
        fi
    done
fi

# Earlier versions of this script put the card on the Dashboard tab.
if grep -q '// >>> tunedeck' "${DASHBOARD}/Dash.qml"; then
    sed -i '/\/\/ >>> tunedeck/,/\/\/ <<< tunedeck/d' "${DASHBOARD}/Dash.qml"
    rm -f "${DASHBOARD}/dash/TuneDeckCard.qml"
fi

if [[ "${1:-}" == "--remove" ]]; then
    printf '%s\n' "${CLEAN}" > "${MEDIA}"
    rm -f "${CARD}" "${ART}"/{nord,stem,bean}-{bud,case}.svg "${ART}"/{bud,case}.svg
    rmdir "${ART}" 2>/dev/null || true
    echo "✓ Removed the TuneDeck headset status."
else
    if ! grep -q '// >>> tunedeck' "${MEDIA}"; then
        cp "${MEDIA}" "${MEDIA}.before-tunedeck"
    fi
    cp "${REPO_DIR}/integrations/caelestia/TuneDeckCard.qml" "${CARD}"
    mkdir -p "${ART}"
    cp "${REPO_DIR}/integrations/caelestia/tunedeck/"*.svg "${ART}/"
    awk -v height="${HEIGHT}" -v margins="${MARGINS}" -v content="${CONTENT}" '
        $0 == height { print $0 " + tunedeckCard.space"; next }
        $0 == content {
            print "    // >>> tunedeck"
            print "    TuneDeckCard {"
            print "        id: tunedeckCard"
            print ""
            print "        readonly property real space: available ? implicitHeight + Tokens.padding.large : 0"
            print ""
            print "        anchors.horizontalCenter: parent.horizontalCenter"
            print "        anchors.bottom: parent.bottom"
            print "        anchors.bottomMargin: Tokens.padding.large"
            print "        screenState: root.screenState"
            print "    }"
            print "    // <<< tunedeck"
        }
        { print }
        $0 == margins {
            print "        // >>> tunedeck"
            print "        anchors.bottomMargin: Tokens.padding.large + tunedeckCard.space"
            print "        // <<< tunedeck"
        }
    ' <<< "${CLEAN}" > "${MEDIA}"
    echo "✓ The headset status is in the Media tab (original kept at ${MEDIA}.before-tunedeck)."
fi
echo "  Restart the shell to see it: caelestia shell -r -d"
