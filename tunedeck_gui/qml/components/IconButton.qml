// Circular icon-only button (deck toolbar, header overflow, back buttons).
import QtQuick
import QtQuick.Controls

AbstractButton {
    id: control
    property string iconName: ""
    property string tip: ""
    property int diameter: 34
    readonly property var pal: backend.palette

    implicitWidth: diameter
    implicitHeight: diameter
    hoverEnabled: true
    focusPolicy: Qt.TabFocus
    Accessible.name: tip

    background: Rectangle {
        radius: width / 2
        color: control.checked ? control.pal.accent
             : control.down ? control.pal.border
             : control.hovered ? control.pal.hover : control.pal.surfaceAlt
        border.width: control.visualFocus ? 2 : 0
        border.color: control.pal.accent
        Behavior on color { ColorAnimation { duration: animationsEnabled ? 120 : 0 } }
    }
    contentItem: Item {
        Icon {
            anchors.centerIn: parent
            name: control.iconName
            size: Math.round(control.diameter * 0.44)
            tint: control.checked ? control.pal.accentText : control.pal.textPrimary
        }
    }
    ToolTip.visible: hovered && tip.length > 0
    ToolTip.text: tip
    ToolTip.delay: 500
}
