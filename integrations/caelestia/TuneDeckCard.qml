// TuneDeck headset status for the Caelestia dashboard's Media tab.
// Installed by TuneDeck's scripts/setup-caelestia-card.sh; edit it there, not here.
import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Bluetooth
import Quickshell.Io
import Caelestia.Config
import qs.components
import qs.components.controls
import qs.services

Item {
    id: root

    required property ScreenState screenState

    // Written by a running TuneDeck while it is connected to a headset; null otherwise.
    property var status: null
    // Bluetooth is the authority on "connected", so a status file left by a crash is harmless.
    readonly property BluetoothDevice device: {
        const headsets = Bluetooth.devices.values.filter(d => d.connected && d.icon.startsWith("audio-head"));
        return headsets.find(d => d.address === status?.address) ?? headsets[0] ?? null;
    }
    readonly property var live: device && status?.address === device.address ? status : null
    readonly property bool available: device !== null
    readonly property var art: live?.art ?? ({ style: "bean", color: "#4a4d55" })
    readonly property int battery: live?.battery >= 0 ? live.battery : device?.batteryAvailable ? Math.round(device.battery * 100) : -1
    // One entry per part the headset reports, else one level for the whole headset.
    readonly property var parts: {
        const charging = live?.charging ?? [];
        const all = [
            { key: "left", label: "L", art: "bud", level: live?.battery_left ?? -1, wear: live?.wear_left ?? "" },
            { key: "right", label: "R", art: "bud", level: live?.battery_right ?? -1, wear: live?.wear_right ?? "" },
            { key: "case", label: "", art: "case", level: live?.battery_case ?? -1 }
        ].filter(p => p.level >= 0);
        const shown = all.some(p => p.art === "bud") ? all : [{ key: "single", label: "", art: "", level: battery }];
        return shown.map(p => Object.assign(p, { charging: charging.includes(p.key) }));
    }

    function deck(option: string): void {
        Quickshell.execDetached(["sh", "-c", 'PATH="$HOME/.local/bin:$PATH" exec tunedeck-sidebar "$@"', "sh", ...option.split(" ")]);
    }

    function modeIcon(mode: string): string {
        return {
            anc: "noise_control_on",
            ambient: "noise_aware",
            talkthru: "record_voice_over"
        }[mode] ?? "noise_control_off";
    }

    visible: available
    implicitWidth: layout.implicitWidth + Tokens.padding.large * 2
    implicitHeight: layout.implicitHeight + Tokens.padding.medium * 2

    FileView {
        path: `${Quickshell.env("XDG_RUNTIME_DIR")}/tunedeck-status.json`
        watchChanges: true
        printErrors: false
        onFileChanged: reload()
        onLoadFailed: root.status = null
        onLoaded: {
            try {
                root.status = JSON.parse(text());
            } catch (e) {
                root.status = null;
            }
        }
    }

    RowLayout {
        id: layout

        anchors.centerIn: parent
        spacing: Tokens.spacing.extraLarge

        Repeater {
            model: root.parts

            Part {}
        }

        ColumnLayout {
            Layout.leftMargin: Tokens.spacing.large
            spacing: Tokens.spacing.medium

            // Only the name opens the Quick Deck, so a near miss on a mode button does nothing.
            StyledText {
                Layout.maximumWidth: 320
                text: root.live?.name || root.device?.name || ""
                font: Tokens.font.title.large
                elide: Text.ElideRight

                StateLayer {
                    anchors.margins: -Tokens.padding.small
                    radius: Tokens.rounding.small
                    onClicked: {
                        root.screenState.dashboard = false;
                        root.deck("--toggle");
                    }
                }
            }

            RowLayout {
                visible: buttons.count > 0
                spacing: Tokens.spacing.small

                Repeater {
                    id: buttons

                    model: root.live?.noise_modes ?? []

                    IconTextButton {
                        required property var modelData

                        type: IconTextButton.Tonal
                        isRound: true
                        icon: root.modeIcon(modelData.key)
                        text: modelData.label
                        checked: root.live?.noise_mode === modelData.key
                        onClicked: root.deck(`--noise ${modelData.key}`)
                    }
                }
            }

            // Read-only: the mode is known but can't be changed from here.
            RowLayout {
                visible: buttons.count === 0 && !!root.live?.noise_label
                spacing: Tokens.spacing.small

                MaterialIcon {
                    text: root.modeIcon(root.live?.noise_mode ?? "")
                    color: Colours.palette.m3primary
                    fontStyle: Tokens.font.icon.medium
                }

                StyledText {
                    text: root.live?.noise_mode === "off" ? "ANC off" : root.live?.noise_label ?? ""
                    color: Colours.palette.m3onSurfaceVariant
                    font: Tokens.font.title.medium
                }
            }
        }
    }

    component Part: ColumnLayout {
        id: part

        required property var modelData
        readonly property bool low: modelData.level >= 0 && modelData.level <= 15 && !modelData.charging
        readonly property color accent: low ? Colours.palette.m3error : Colours.palette.m3success

        Layout.alignment: Qt.AlignTop
        spacing: Tokens.spacing.small

        Item {
            Layout.alignment: Qt.AlignHCenter
            implicitWidth: part.modelData.art === "case" ? 105 : 70
            implicitHeight: 84

            FileView {
                id: drawing

                path: part.modelData.art !== "" ? Quickshell.shellPath(`modules/dashboard/media/tunedeck/${root.art.style}-${part.modelData.art}.svg`) : ""
                blockLoading: true
            }

            Image {
                readonly property string picture: root.art[part.modelData.key] ?? ""

                anchors.fill: parent
                visible: part.modelData.art !== ""
                source: picture || (visible ? "data:image/svg+xml;utf8," + encodeURIComponent(drawing.text().replace(/#BODY/g, root.art.color)) : "")
                sourceSize: Qt.size(width * 2, height * 2)
                fillMode: Image.PreserveAspectFit
                mirror: part.modelData.key === "right" && picture === ""
            }

            MaterialIcon {
                anchors.centerIn: parent
                visible: part.modelData.art === ""
                text: "headphones"
                color: Colours.palette.m3primary
                fontStyle: Tokens.font.icon.builders.large.scale(2).build()
            }
        }

        CircularProgress {
            Layout.alignment: Qt.AlignHCenter
            implicitSize: 44
            strokeWidth: 4
            value: part.modelData.level / 100
            fgColour: part.accent

            MaterialIcon {
                anchors.centerIn: parent
                visible: part.modelData.charging
                text: "bolt"
                color: part.accent
                fontStyle: Tokens.font.icon.small
            }

            StyledText {
                anchors.centerIn: parent
                visible: !part.modelData.charging
                text: part.modelData.label
                color: Colours.palette.m3onSurfaceVariant
                font: Tokens.font.label.medium
            }
        }

        StyledText {
            Layout.alignment: Qt.AlignHCenter
            text: part.modelData.level >= 0 ? `${part.modelData.level}%` : "–"
            color: part.low ? Colours.palette.m3error : Colours.palette.m3onSurface
        }

        StyledText {
            Layout.alignment: Qt.AlignHCenter
            visible: text !== ""
            text: ({
                    ear: "In ear",
                    out: "Not worn",
                    case: "In case"
                })[part.modelData.wear] ?? ""
            color: part.modelData.wear === "ear" ? Colours.palette.m3primary : Colours.palette.m3outline
            font: Tokens.font.label.medium
        }
    }
}
