// Rounded text button with optional leading icon. `primary` fills with the accent.
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

AbstractButton {
    id: control
    property string iconName: ""
    property bool primary: false
    property bool danger: false
    property string tip: ""
    property int fontSize: 12
    readonly property var pal: backend.palette
    readonly property string fg: primary || checked ? pal.accentText : danger ? pal.error : pal.textPrimary

    implicitHeight: 34
    implicitWidth: row.implicitWidth + 28
    hoverEnabled: true
    focusPolicy: Qt.TabFocus
    Accessible.name: text

    background: Rectangle {
        radius: height / 2
        color: control.primary || control.checked ? control.pal.accent
             : control.down ? control.pal.border
             : control.hovered ? control.pal.hover : control.pal.surfaceAlt
        opacity: control.enabled ? 1 : 0.45
        border.width: control.danger ? 1 : (control.visualFocus ? 2 : 0)
        border.color: control.danger ? control.pal.error : control.pal.accent
        Behavior on color { ColorAnimation { duration: animationsEnabled ? 120 : 0 } }
    }
    contentItem: Item {
        implicitWidth: row.implicitWidth
        implicitHeight: row.implicitHeight
        RowLayout {
            id: row
            anchors.centerIn: parent
            width: Math.min(implicitWidth, control.availableWidth)
            spacing: 6
            Icon {
                visible: control.iconName.length > 0
                name: control.iconName
                size: 14
                tint: control.fg
            }
            Label {
                Layout.fillWidth: true
                text: control.text
                visible: text.length > 0
                color: control.fg
                font.pixelSize: control.fontSize
                font.bold: true
                elide: Text.ElideRight
                horizontalAlignment: Text.AlignHCenter
            }
        }
    }
    ToolTip.visible: hovered && tip.length > 0
    ToolTip.text: tip
    ToolTip.delay: 500
}
