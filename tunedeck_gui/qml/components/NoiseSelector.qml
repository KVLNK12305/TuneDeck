// Noise-mode buttons for the modes the current model supports.
// `columns` lets the parent reflow (4 across when wide, 2x2 when narrow).
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

GridLayout {
    id: grid
    property bool compact: false
    readonly property var pal: backend.palette

    columns: Math.max(1, Math.min(backend.noiseModes.length, width >= 420 ? 4 : 2))
    rowSpacing: 8
    columnSpacing: 8

    Repeater {
        model: backend.noiseModes
        delegate: AbstractButton {
            id: btn
            required property var modelData
            readonly property bool active: backend.noiseMode === modelData.key
            // Equal preferred widths make every mode button the same size,
            // whatever its label length.
            Layout.fillWidth: true
            Layout.preferredWidth: 100
            Layout.minimumWidth: 0
            Layout.preferredHeight: grid.compact ? 52 : 68
            hoverEnabled: true
            enabled: backend.connected
            checkable: false
            Accessible.name: modelData.label
            Accessible.description: modelData.description
            onClicked: backend.setNoiseMode(modelData.key)

            background: Rectangle {
                radius: 14
                color: btn.active ? grid.pal.accent : btn.hovered ? grid.pal.hover : grid.pal.surfaceAlt
                opacity: btn.enabled ? 1 : 0.5
                border.width: btn.visualFocus ? 2 : 0
                border.color: grid.pal.accent
                Behavior on color { ColorAnimation { duration: animationsEnabled ? 140 : 0 } }
            }
            contentItem: ColumnLayout {
                spacing: 4
                Icon {
                    Layout.alignment: Qt.AlignHCenter
                    name: btn.modelData.icon
                    size: grid.compact ? 16 : 20
                    tint: btn.active ? grid.pal.accentText : grid.pal.textPrimary
                }
                Label {
                    Layout.fillWidth: true
                    horizontalAlignment: Text.AlignHCenter
                    text: btn.modelData.label
                    color: btn.active ? grid.pal.accentText : grid.pal.textPrimary
                    font.pixelSize: 11
                    font.bold: true
                    elide: Text.ElideRight
                }
            }
            ToolTip.visible: hovered
            ToolTip.text: modelData.description + "  (" + modelData.shortcut + ")"
            ToolTip.delay: 600
        }
    }
}
