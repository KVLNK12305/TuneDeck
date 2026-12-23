// Quick Deck: the compact tray / Super+J deck.
//
// The window is transparent and frameless (flags come from qml_app.py); the
// visible panel is the rounded `panel` rectangle. Height always follows the
// content's implicit height, so reloads, the customize bar and toasts can
// never leave it clipped or with a stale gap.
//
// The host drives `shown`; `busy` and `hovered` tell it not to auto-hide.
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window
import "components"

Window {
    id: deck
    readonly property var pal: backend.palette
    property bool shown: false
    readonly property bool busy: palettePopup.opened || page === "customize"
    readonly property bool hovered: hover.hovered
    property string page: "main"                 // main | noise | eq | customize
    readonly property bool singleColumn: panel.width < 300
    readonly property int margin: 0   // no outer shadow gutter: every pixel goes to content

    title: "TuneDeck Sidebar"
    color: "transparent"
    width: Math.max(260, Math.min(backend.deckWidth, Screen.desktopAvailableWidth - 24))
    height: Math.min(panel.implicitHeight + 2 * margin, Screen.desktopAvailableHeight - 28)
    visible: false

    onShownChanged: {
        if (shown) {
            page = "main"
            visible = true
            if (animationsEnabled) showAnim.restart()
            else { panel.opacity = 1; panel.slide = 0 }
        } else if (animationsEnabled && visible) {
            hideAnim.restart()
        } else {
            visible = false
            backend.setCustomizeMode(false)
        }
    }

    ParallelAnimation {
        id: showAnim
        NumberAnimation { target: panel; property: "opacity"; from: 0; to: 1; duration: 150; easing.type: Easing.OutCubic }
        NumberAnimation { target: panel; property: "slide"; from: 14; to: 0; duration: 180; easing.type: Easing.OutCubic }
    }
    SequentialAnimation {
        id: hideAnim
        ParallelAnimation {
            NumberAnimation { target: panel; property: "opacity"; to: 0; duration: 110 }
            NumberAnimation { target: panel; property: "slide"; to: 10; duration: 110 }
        }
        ScriptAction { script: { deck.visible = false; backend.setCustomizeMode(false) } }
    }

    function editAction(actionId) {
        const acts = backend.actions
        for (let i = 0; i < acts.length; i++) {
            if (acts[i].id === actionId) {
                customizer.openFor(acts[i])
                page = "customize"
                return
            }
        }
    }

    // ── Keyboard ───────────────────────────────────────────────────────────
    Shortcut { sequence: "Esc"; onActivated: deck.page !== "main" ? deck.page = "main" : backend.hideDeck() }
    Shortcut { sequence: "N"; onActivated: backend.cycleNoise() }
    Shortcut { sequence: "E"; onActivated: backend.cyclePreset() }
    Shortcut { sequence: "M"; onActivated: backend.toggleMute() }
    Shortcut { sequences: ["+", "="]; onActivated: backend.nudgeVolume(5) }
    Shortcut { sequence: "-"; onActivated: backend.nudgeVolume(-5) }
    Shortcut { sequence: "Ctrl+E"; onActivated: backend.openStudio("eq") }
    Shortcut { sequences: ["Ctrl+R", "F5"]; onActivated: backend.reloadLua() }
    Shortcut { sequence: "Ctrl+K"; onActivated: palettePopup.open() }
    Repeater {
        model: backend.noiseModes
        delegate: Item {
            required property var modelData
            Shortcut { sequence: modelData.shortcut; onActivated: backend.setNoiseMode(modelData.key) }
        }
    }

    HoverHandler { id: hover }

    Rectangle {
        id: panel
        objectName: "deckPanel"
        property real slide: 0
        x: deck.margin
        y: deck.margin + slide
        width: deck.width - 2 * deck.margin
        implicitHeight: body.implicitHeight + 28
        height: deck.height - 2 * deck.margin
        radius: 22
        color: Qt.rgba(Qt.color(deck.pal.background).r, Qt.color(deck.pal.background).g,
                       Qt.color(deck.pal.background).b, backend.deckOpacity)
        border.width: 1
        border.color: deck.pal.border
        clip: true

        ColumnLayout {
            id: body
            anchors.fill: parent
            anchors.margins: 14
            spacing: 12

            // ── Top row ───────────────────────────────────────────────────
            RowLayout {
                Layout.fillWidth: true
                spacing: 6
                Rectangle {
                    Layout.preferredHeight: 34
                    Layout.preferredWidth: battRow.implicitWidth + 24
                    Layout.maximumWidth: body.width * 0.45
                    radius: 17
                    color: deck.pal.surfaceAlt
                    RowLayout {
                        id: battRow
                        anchors.centerIn: parent
                        width: Math.min(implicitWidth, parent.width - 16)
                        spacing: 6
                        Icon {
                            name: "battery"
                            size: 14
                            tint: !backend.connected || backend.battery < 0 ? deck.pal.textMuted
                                  : backend.battery <= 20 ? deck.pal.error : deck.pal.success
                        }
                        Label {
                            Layout.fillWidth: true
                            text: !backend.connected ? "Offline" : backend.battery >= 0 ? backend.battery + "%" : "--%"
                            color: deck.pal.textPrimary
                            font.pixelSize: 12
                            font.bold: true
                            elide: Text.ElideRight
                        }
                    }
                    ToolTip.visible: battHover.hovered
                    ToolTip.text: backend.connected ? backend.deviceName : backend.connectionMessage
                    HoverHandler { id: battHover }
                }
                Chip { visible: backend.badge.length > 0; text: backend.badge; tone: "accent" }
                Item { Layout.fillWidth: true }
                IconButton {
                    iconName: "customize"
                    tip: "Customize deck: drag tiles to reorder, tap to edit"
                    checkable: true
                    checked: backend.customizeMode
                    onClicked: {
                        backend.setCustomizeMode(!backend.customizeMode)
                        deck.page = "main"
                    }
                }
                IconButton { iconName: "sliders"; tip: "Open Studio EQ (Ctrl+E)"; onClicked: backend.openStudio("eq") }
                IconButton { iconName: "lua"; tip: "Edit init.lua"; onClicked: backend.openLuaConfig() }
                IconButton { iconName: "refresh"; tip: "Reload init.lua and theme (Ctrl+R)"; onClicked: backend.reloadLua() }
            }

            ToastStack { Layout.fillWidth: true; visible: backend.toasts.length > 0 }

            // ── Customize bar ─────────────────────────────────────────────
            RowLayout {
                visible: backend.customizeMode && deck.page === "main"
                Layout.fillWidth: true
                spacing: 6
                Label {
                    Layout.fillWidth: true
                    text: "Drag tiles · tap to edit"
                    color: deck.pal.textSecondary
                    font.pixelSize: 11
                    font.bold: true
                    elide: Text.ElideRight
                }
                PillButton { visible: backend.mixerAvailable; text: "Mixer"; fontSize: 11; onClicked: backend.openMixer() }
                PillButton { id: logToggle; text: "Log"; fontSize: 11; checkable: true }
                PillButton { text: "Reset"; fontSize: 11; onClicked: backend.resetCustomizations() }
            }

            // ── Main page ─────────────────────────────────────────────────
            ColumnLayout {
                visible: deck.page === "main"
                Layout.fillWidth: true
                spacing: 10

                DeckSlider {
                    objectName: "volumeSlider"
                    Layout.fillWidth: true
                    label: "System volume"
                    iconName: "volume"
                    value: backend.volume
                    muted: backend.muted
                    available: backend.volumeAvailable
                    onMoved: (v) => backend.setVolume(v)
                    onCommitted: (v) => backend.commitVolume(v)
                    onIconClicked: backend.toggleMute()
                }

                Repeater {
                    model: backend.actions.filter(a => a.kind === "slider")
                    delegate: DeckSlider {
                        required property var modelData
                        objectName: "slider_" + modelData.id
                        Layout.fillWidth: true
                        opacity: modelData.hidden ? 0.45 : 1
                        label: modelData.label
                        iconName: modelData.icon
                        from: modelData.min
                        to: modelData.max
                        value: modelData.value
                        unit: modelData.unit
                        onCommitted: (v) => backend.triggerAction(modelData.id, v)
                        onIconClicked: if (backend.customizeMode) deck.editAction(modelData.id)
                        ToolTip.visible: sliderHover.hovered && !backend.customizeMode
                        ToolTip.text: modelData.description
                        ToolTip.delay: 700
                        HoverHandler { id: sliderHover }
                    }
                }

                Label {
                    Layout.fillWidth: true
                    visible: !backend.luaOk
                    text: "Lua error: " + backend.luaError
                    color: deck.pal.error
                    font.pixelSize: 11
                    wrapMode: Text.WordWrap
                }

                GridLayout {
                    Layout.fillWidth: true
                    columns: deck.singleColumn ? 1 : 2
                    rowSpacing: 10
                    columnSpacing: 10

                    DeckTile {
                        visible: backend.noiseModes.length > 0
                        Layout.fillWidth: true
                        Layout.preferredWidth: 1
                        objectName: "tile___core_noise"
                        tileId: "__core_noise"
                        label: "Noise Mode"
                        subtitle: {
                            if (!backend.connected) return "Offline"
                            const m = backend.noiseModes.find(x => x.key === backend.noiseMode)
                            return m ? m.label : "Off"
                        }
                        iconName: backend.noiseMode
                        checked: backend.connected && backend.noiseMode !== "off"
                        expandable: true
                        onClicked: backend.cycleNoise()
                        onArrowClicked: deck.page = "noise"
                    }
                    DeckTile {
                        visible: backend.supportsEq
                        Layout.fillWidth: true
                        Layout.preferredWidth: 1
                        objectName: "tile___core_eq"
                        tileId: "__core_eq"
                        label: "EQ Curve"
                        subtitle: backend.activePresetName
                        iconName: "sliders"
                        checked: backend.connected && backend.activePresetId !== ""
                        expandable: true
                        onClicked: backend.cyclePreset()
                        onArrowClicked: deck.page = "eq"
                    }
                    Repeater {
                        model: backend.luaOk ? backend.actions.filter(a => a.kind !== "slider") : []
                        delegate: DeckTile {
                            required property var modelData
                            Layout.fillWidth: true
                            Layout.preferredWidth: 1
                            objectName: "tile_" + modelData.id
                            tileId: modelData.id
                            label: modelData.label
                            subtitle: modelData.subtitle
                            iconName: modelData.icon
                            description: modelData.description
                            checked: modelData.checked
                            customizable: true
                            customizing: backend.customizeMode
                            hiddenTile: modelData.hidden
                            onClicked: backend.triggerAction(modelData.id, undefined)
                            onEditRequested: deck.editAction(modelData.id)
                            onDropped: (draggedId) => backend.moveAction(draggedId, modelData.id)
                        }
                    }
                }

                Rectangle {
                    visible: logToggle.checked && backend.customizeMode
                    Layout.fillWidth: true
                    Layout.preferredHeight: 110
                    radius: 12
                    color: deck.pal.surface
                    ListView {
                        id: logView
                        anchors.fill: parent
                        anchors.margins: 8
                        clip: true
                        model: backend.log
                        onCountChanged: positionViewAtEnd()
                        delegate: Label {
                            required property var modelData
                            width: ListView.view.width
                            text: modelData
                            color: deck.pal.textSecondary
                            font.pixelSize: 10
                            font.family: "monospace"
                            elide: Text.ElideRight
                        }
                    }
                }
            }

            // ── Noise drawer ──────────────────────────────────────────────
            ColumnLayout {
                visible: deck.page === "noise"
                Layout.fillWidth: true
                spacing: 10
                DrawerHeader { title: "Noise control"; onBack: deck.page = "main" }
                NoiseSelector { Layout.fillWidth: true; compact: true }
            }

            // ── EQ drawer ─────────────────────────────────────────────────
            ColumnLayout {
                visible: deck.page === "eq"
                Layout.fillWidth: true
                spacing: 8
                DrawerHeader { title: "EQ curves"; onBack: deck.page = "main" }
                Repeater {
                    model: backend.presets
                    delegate: PresetPill {
                        required property var modelData
                        Layout.fillWidth: true
                        name: modelData.name
                        bands: modelData.bands
                        headroom: modelData.headroom
                        active: backend.activePresetId === modelData.id
                        onClicked: backend.applyLuaPreset(modelData.id)
                    }
                }
                Repeater {
                    model: backend.builtinPresets
                    delegate: PresetPill {
                        required property var modelData
                        Layout.fillWidth: true
                        name: modelData.name
                        bands: modelData.bands
                        headroom: modelData.headroom
                        active: backend.activePresetId === "" && backend.eqPreset === modelData.name
                        onClicked: backend.applyBuiltinPreset(modelData.name)
                    }
                }
                PillButton {
                    Layout.fillWidth: true
                    text: "Open the 10-band Studio EQ"
                    iconName: "sliders"
                    onClicked: backend.openStudio("eq")
                }
            }

            // ── Customize editor ──────────────────────────────────────────
            IconCustomizer {
                id: customizer
                visible: deck.page === "customize"
                Layout.fillWidth: true
                onFinished: deck.page = "main"
            }
        }
    }

    component DrawerHeader: RowLayout {
        id: drawerHeader
        property string title: ""
        signal back()
        Layout.fillWidth: true
        spacing: 8
        IconButton { iconName: "arrow_left"; tip: "Back (Esc)"; onClicked: drawerHeader.back() }
        Label {
            Layout.fillWidth: true
            text: drawerHeader.title
            color: backend.palette.textPrimary
            font.pixelSize: 14
            font.bold: true
            elide: Text.ElideRight
        }
    }

    CommandPalette { id: palettePopup; parent: panel }
}
