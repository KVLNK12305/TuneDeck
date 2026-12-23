// Deck track slider: tappable icon (e.g. mute) + filled track + value.
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

RowLayout {
    id: root
    property string label: ""
    property string iconName: "volume"
    property real from: 0
    property real to: 100
    property real value: 0
    property string unit: "%"
    property bool muted: false
    property bool available: true
    readonly property var pal: backend.palette
    signal moved(int value)
    signal committed(int value)
    signal iconClicked()

    spacing: 10
    Accessible.name: label

    IconButton {
        iconName: root.muted ? "mute" : root.iconName
        tip: root.label
        diameter: 36
        onClicked: root.iconClicked()
    }
    Slider {
        id: s
        Layout.fillWidth: true
        from: root.from
        to: root.to
        stepSize: 1
        value: root.value
        enabled: root.available
        Accessible.name: root.label
        onMoved: root.moved(Math.round(value))
        onPressedChanged: if (!pressed) root.committed(Math.round(value))
        background: Rectangle {
            x: s.leftPadding
            y: s.topPadding + s.availableHeight / 2 - height / 2
            width: s.availableWidth
            height: 14
            radius: 7
            color: root.pal.surfaceAlt
            Rectangle {
                width: s.visualPosition * parent.width
                height: parent.height
                radius: 7
                color: root.muted ? root.pal.textMuted : root.pal.accent
            }
        }
        handle: Rectangle {
            x: s.leftPadding + s.visualPosition * (s.availableWidth - width)
            y: s.topPadding + s.availableHeight / 2 - height / 2
            width: 20
            height: 20
            radius: 10
            color: "#FFFFFF"
            border.width: s.visualFocus ? 3 : 0
            border.color: root.pal.accent
        }
    }
    Label {
        Layout.preferredWidth: 42
        horizontalAlignment: Text.AlignRight
        text: root.available ? Math.round(s.value) + root.unit : "--"
        color: root.pal.textSecondary
        font.pixelSize: 12
        font.bold: true
    }
}
