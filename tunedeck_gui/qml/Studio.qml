// TuneDeck Studio: the full window.
//
// Responsive by construction: three breakpoints drive every layout decision.
//   wide    >= 1060 px  header shows all actions; cards in 3 columns
//   compact  760-1059  header actions fold into an overflow menu; 2 columns
//   narrow   < 760     model picker drops to a second header row; 1 column
// Nothing has a fixed width; text elides instead of clipping.
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "components"

ApplicationWindow {
    id: win
    readonly property var pal: backend.palette
    property string currentTab: "sound"          // sound | eq | health (set by the host)
    readonly property bool narrow: width < 760
    readonly property bool compact: width < 1060
    readonly property int gutter: narrow ? 12 : 20

    title: "TuneDeck"
    width: 1180
    height: 820
    minimumWidth: 420
    minimumHeight: 560
    color: pal.background

    onCurrentTabChanged: {
        tabs.currentIndex = currentTab === "health" ? 1 : 0
        if (currentTab === "eq") Qt.callLater(soundPage.revealEq)
    }

    Shortcut { sequence: "Ctrl+K"; onActivated: palettePopup.open() }
    Shortcut { sequence: "Ctrl+S"; enabled: backend.supportsEq; onActivated: backend.saveEq() }
    Shortcut { sequences: ["Ctrl+R", "F5"]; onActivated: backend.reloadLua() }
    Shortcut { sequence: "Ctrl+1"; onActivated: win.currentTab = "sound" }
    Shortcut { sequence: "Ctrl+2"; onActivated: win.currentTab = "health" }
    Shortcut { sequence: "Ctrl+N"; onActivated: backend.cycleNoise() }

    // ── Header ─────────────────────────────────────────────────────────────
    header: Rectangle {
        color: win.pal.surface
        implicitHeight: headerCol.implicitHeight + 20
        Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: win.pal.border }

        ColumnLayout {
            id: headerCol
            anchors.fill: parent
            anchors.leftMargin: win.gutter
            anchors.rightMargin: win.gutter
            anchors.topMargin: 10
            anchors.bottomMargin: 10
            spacing: 8

            RowLayout {
                Layout.fillWidth: true
                spacing: 10

                Rectangle {
                    Layout.preferredWidth: 10
                    Layout.preferredHeight: 10
                    radius: 5
                    color: backend.connected ? win.pal.success : win.pal.textMuted
                    Accessible.name: backend.connected ? "Connected" : "Disconnected"
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.minimumWidth: 80
                    spacing: 0
                    Label {
                        Layout.fillWidth: true
                        text: backend.connected ? backend.deviceName : "TuneDeck"
                        color: win.pal.textPrimary
                        font.pixelSize: 16
                        font.bold: true
                        elide: Text.ElideRight
                    }
                    Label {
                        Layout.fillWidth: true
                        text: backend.connectionMessage
                        color: win.pal.textMuted
                        font.pixelSize: 11
                        elide: Text.ElideRight
                    }
                }

                ModelPicker {
                    objectName: "modelPickerInline"
                    visible: !win.narrow
                    Layout.preferredWidth: win.compact ? 220 : 280
                }
                SimSwitch { visible: !win.narrow }

                // Wide: every action inline.
                PillButton {
                    objectName: "connectButton"
                    visible: !win.compact
                    text: backend.connected ? "Disconnect" : "Connect"
                    iconName: "bluetooth"
                    primary: !backend.connected
                    onClicked: backend.connected ? backend.disconnectDevice() : backend.connectDevice()
                }
                PillButton {
                    visible: !win.compact && backend.canPowerOff
                    text: "Power off"
                    iconName: "power"
                    danger: true
                    enabled: backend.connected
                    onClicked: confirmPowerOff.open()
                }
                PillButton {
                    visible: !win.compact
                    text: "Quick Deck"
                    iconName: "sparkles"
                    onClicked: backend.toggleDeck()
                }
                PillButton {
                    visible: !win.compact
                    text: "Theme"
                    iconName: "sparkles"
                    onClicked: themeMenu.popup()
                }
                IconButton {
                    objectName: "overflowButton"
                    iconName: "settings"
                    tip: "More (Ctrl+K for all commands)"
                    onClicked: overflow.popup()
                }
            }

            // Narrow: model picker gets a full-width row of its own.
            RowLayout {
                visible: win.narrow
                Layout.fillWidth: true
                spacing: 10
                ModelPicker { objectName: "modelPickerRow"; Layout.fillWidth: true }
                SimSwitch {}
            }
        }
    }





    Menu {
        id: overflow
        MenuItem {
            visible: win.compact
            height: visible ? implicitHeight : 0
            text: backend.connected ? "Disconnect" : "Connect"
            onTriggered: backend.connected ? backend.disconnectDevice() : backend.connectDevice()
        }
        MenuItem {
            visible: win.compact && backend.canPowerOff
            height: visible ? implicitHeight : 0
            enabled: backend.connected
            text: "Power off…"
            onTriggered: confirmPowerOff.open()
        }
        MenuItem {
            visible: win.compact
            height: visible ? implicitHeight : 0
            text: "Quick Deck"
            onTriggered: backend.toggleDeck()
        }
        MenuItem {
            visible: win.compact
            height: visible ? implicitHeight : 0
            text: "Theme…"
            onTriggered: themeMenu.popup()
        }
        MenuItem { text: "Command palette  (Ctrl+K)"; onTriggered: palettePopup.open() }
        MenuItem { text: "Reload init.lua  (Ctrl+R)"; onTriggered: backend.reloadLua() }
        MenuItem { text: "Edit init.lua"; onTriggered: backend.openLuaConfig() }
        MenuItem { text: "Check for updates"; onTriggered: backend.checkForUpdates() }
    }

    Menu {
        id: themeMenu
        MenuItem {
            text: "Follow system / Caelestia"
            checkable: true
            checked: backend.themePreset === ""
            onTriggered: backend.setThemePreset("")
        }
        Repeater {
            model: backend.themes
            delegate: MenuItem {
                required property var modelData
                text: modelData.label
                checkable: true
                checked: backend.themePreset === modelData.id
                onTriggered: backend.setThemePreset(modelData.id)
            }
        }
    }

    Dialog {
        id: confirmPowerOff
        anchors.centerIn: parent
        modal: true
        title: "Power off " + backend.deviceName + "?"
        standardButtons: Dialog.Ok | Dialog.Cancel
        onAccepted: backend.powerOff()
        Label {
            width: Math.min(360, win.width - 80)
            wrapMode: Text.WordWrap
            text: "The device turns off and disconnects. Turn it back on with its power button."
        }
    }

    // ── Body ───────────────────────────────────────────────────────────────
    ColumnLayout {
        anchors.fill: parent
        spacing: 0

        TabBar {
            id: tabs
            objectName: "studioTabs"
            Layout.fillWidth: true
            Layout.leftMargin: win.gutter
            Layout.rightMargin: win.gutter
            Layout.topMargin: 8
            onCurrentIndexChanged: {
                const t = currentIndex === 1 ? "health" : (win.currentTab === "eq" ? "eq" : "sound")
                if (t !== win.currentTab) win.currentTab = t
            }
            background: Item {}
            Repeater {
                model: [
                    { full: "Sound & EQ", short: "Sound", icon: "sliders" },
                    { full: "Battery Health", short: "Health", icon: "health" },
                ]
                delegate: TabButton {
                    id: tb
                    required property var modelData
                    text: win.narrow ? modelData.short : modelData.full
                    width: implicitWidth
                    contentItem: RowLayout {
                        spacing: 6
                        Icon { name: tb.modelData.icon; size: 14; tint: tb.checked ? win.pal.accent : win.pal.textMuted }
                        Label {
                            text: tb.text
                            color: tb.checked ? win.pal.textPrimary : win.pal.textMuted
                            font.pixelSize: 13
                            font.bold: tb.checked
                        }
                    }
                    background: Rectangle {
                        anchors.bottom: parent.bottom
                        width: parent.width
                        height: 2
                        color: tb.checked ? win.pal.accent : "transparent"
                    }
                }
            }
        }

        // Banners: connection problems, protocol warnings, simulator-only models.
        Repeater {
            model: [
                { show: backend.protocolWarning.length > 0, tone: "warning", text: backend.protocolWarning },
                { show: !backend.hardwareSupported, tone: "neutral",
                  text: backend.displayName + " is simulator only: TuneDeck has no verified protocol for it yet, so it can only be explored in Sim mode." },
            ]
            delegate: Rectangle {
                required property var modelData
                visible: modelData.show
                Layout.fillWidth: true
                Layout.leftMargin: win.gutter
                Layout.rightMargin: win.gutter
                Layout.topMargin: 8
                implicitHeight: bannerText.implicitHeight + 16
                radius: 12
                color: modelData.tone === "warning"
                       ? Qt.rgba(Qt.color(win.pal.warning).r, Qt.color(win.pal.warning).g, Qt.color(win.pal.warning).b, 0.14)
                       : win.pal.surfaceAlt
                Label {
                    id: bannerText
                    anchors.fill: parent
                    anchors.margins: 8
                    anchors.leftMargin: 14
                    text: parent.modelData.text
                    wrapMode: Text.WordWrap
                    color: parent.modelData.tone === "warning" ? win.pal.warning : win.pal.textSecondary
                    font.pixelSize: 12
                }
            }
        }

        StackLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            currentIndex: tabs.currentIndex

            StudioSoundPage { id: soundPage; narrow: win.narrow; compact: win.compact; gutter: win.gutter }
            StudioHealthPage { narrow: win.narrow; compact: win.compact; gutter: win.gutter }
        }

        // Status footer
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: 28
            color: win.pal.surface
            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: win.gutter
                anchors.rightMargin: win.gutter
                Label {
                    Layout.fillWidth: true
                    text: backend.log.length ? backend.log[backend.log.length - 1] : backend.connectionMessage
                    color: win.pal.textMuted
                    font.pixelSize: 11
                    elide: Text.ElideRight
                }
                Label {
                    visible: !win.narrow
                    text: backend.schemeName + (backend.experimental ? "  ·  experimental writes on" : "")
                    color: win.pal.textMuted
                    font.pixelSize: 11
                }
            }
        }
    }

    ToastStack {
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        anchors.margins: win.gutter
        anchors.bottomMargin: 40
        width: Math.min(360, win.width - 2 * win.gutter)
        z: 10
    }

    CommandPalette { id: palettePopup; parent: Overlay.overlay }
    UpdateDialog { parent: Overlay.overlay }
}
