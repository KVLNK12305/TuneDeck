// One vertical slider per EQ band; widths share the available space.
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

RowLayout {
    id: row
    readonly property var pal: backend.palette
    spacing: 4

    Repeater {
        model: backend.eqLabels.length
        delegate: ColumnLayout {
            id: col
            required property int index
            readonly property int gain: backend.eqBands[index] !== undefined ? backend.eqBands[index] : 0
            Layout.fillWidth: true
            Layout.minimumWidth: 24
            spacing: 4
            Label {
                Layout.alignment: Qt.AlignHCenter
                text: (col.gain > 0 ? "+" : "") + col.gain
                color: row.pal.textPrimary
                font.pixelSize: 11
                font.bold: true
            }
            Slider {
                id: slider
                // fillWidth lets the column (and so the band) take its share
                // of the row; a ColumnLayout is only as wide as a child allows.
                Layout.fillWidth: true
                Layout.preferredHeight: 120
                orientation: Qt.Vertical
                from: -12
                to: 12
                stepSize: 1
                snapMode: Slider.SnapAlways
                value: col.gain
                enabled: backend.supportsEq
                Accessible.name: backend.eqLabels[col.index] + " gain"
                onMoved: backend.setEqBand(col.index, Math.round(value))
                background: Rectangle {
                    x: slider.leftPadding + slider.availableWidth / 2 - width / 2
                    y: slider.topPadding
                    width: 6
                    height: slider.availableHeight
                    radius: 3
                    color: row.pal.surfaceAlt
                    // Bipolar fill: from the 0 dB centre line to the handle.
                    Rectangle {
                        width: parent.width
                        y: Math.min(slider.visualPosition, 0.5) * parent.height
                        height: Math.abs(slider.visualPosition - 0.5) * parent.height
                        radius: 3
                        color: row.pal.accent
                    }
                }
                handle: Rectangle {
                    x: slider.leftPadding + slider.availableWidth / 2 - width / 2
                    y: slider.topPadding + slider.visualPosition * (slider.availableHeight - height)
                    width: 18
                    height: 18
                    radius: 9
                    color: "#FFFFFF"
                    border.width: slider.pressed || slider.visualFocus ? 3 : 2
                    border.color: row.pal.accent
                }
            }
            Label {
                Layout.alignment: Qt.AlignHCenter
                Layout.maximumWidth: col.width
                text: String(backend.eqLabels[col.index]).replace("Hz", "")
                color: row.pal.textMuted
                font.pixelSize: 10
                elide: Text.ElideRight
            }
        }
    }
}
