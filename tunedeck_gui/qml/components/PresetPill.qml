// Selectable EQ preset row: curve thumbnail, name, headroom trim.
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

AbstractButton {
    id: pill
    property string name: ""
    property var bands: []
    property real headroom: 0
    property bool active: false
    readonly property var pal: backend.palette
    readonly property string fg: active ? pal.accentText : pal.textPrimary

    implicitHeight: 48
    hoverEnabled: true
    Accessible.name: name

    background: Rectangle {
        radius: 16
        color: pill.active ? pill.pal.accent : pill.hovered ? pill.pal.hover : pill.pal.surfaceAlt
        border.width: pill.visualFocus ? 2 : 0
        border.color: pill.pal.accent
    }
    contentItem: RowLayout {
        spacing: 12
        MiniCurve {
            Layout.leftMargin: 6
            bands: pill.bands
            tint: pill.fg
        }
        Label {
            Layout.fillWidth: true
            text: pill.name
            color: pill.fg
            font.pixelSize: 13
            font.bold: true
            elide: Text.ElideRight
        }
        Label {
            Layout.rightMargin: 6
            text: pill.headroom.toFixed(1) + " dB"
            color: pill.active ? pill.pal.accentText : pill.pal.textMuted
            font.pixelSize: 11
        }
    }
}
