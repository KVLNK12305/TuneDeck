// Deck pill tile. Optional arrow segment opens a drawer; in customize mode
// the tile can be dragged onto another tile to reorder, or tapped to edit.
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: tile
    property string tileId: ""
    property string label: ""
    property string subtitle: ""
    property string iconName: "sparkles"
    property string description: ""
    property bool checked: false
    property bool expandable: false
    property bool customizable: false
    property bool customizing: false
    property bool hiddenTile: false
    readonly property var pal: backend.palette
    readonly property string fg: checked ? pal.accentText : pal.textPrimary
    signal clicked()
    signal arrowClicked()
    signal editRequested()
    signal dropped(string draggedId)

    implicitHeight: 58
    opacity: hiddenTile ? 0.5 : 1
    Accessible.role: Accessible.Button
    Accessible.name: label

    Rectangle {
        id: body
        width: tile.width
        height: tile.height
        radius: height / 2
        color: tile.checked ? tile.pal.accent : mainArea.containsMouse ? tile.pal.hover : tile.pal.surfaceAlt
        border.width: tile.customizing && tile.customizable ? 1 : 0
        border.color: tile.pal.accent
        Drag.active: dragArea.drag.active
        Drag.keys: ["deck-tile"]
        Drag.source: tile
        Drag.hotSpot.x: width / 2
        Drag.hotSpot.y: height / 2
        states: State {
            when: dragArea.drag.active
            ParentChange { target: body; parent: tile.Window.contentItem }
            PropertyChanges { target: body; z: 100; opacity: 0.85 }
        }
        Behavior on color { ColorAnimation { duration: animationsEnabled ? 120 : 0 } }

        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 8
            anchors.rightMargin: tile.expandable ? 4 : 12
            spacing: 8
            Rectangle {
                Layout.preferredWidth: 32
                Layout.preferredHeight: 32
                radius: 16
                color: tile.checked ? Qt.rgba(1, 1, 1, 0.18) : tile.pal.surface
                Icon { anchors.centerIn: parent; name: tile.iconName; size: 16; tint: tile.fg }
            }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 0
                Label {
                    Layout.fillWidth: true
                    text: tile.label
                    color: tile.fg
                    font.pixelSize: 12
                    font.bold: true
                    elide: Text.ElideRight
                }
                Label {
                    Layout.fillWidth: true
                    visible: text.length > 0
                    text: tile.customizing && tile.customizable ? "Edit · drag" : tile.subtitle
                    color: tile.checked ? tile.pal.accentText : tile.pal.textMuted
                    opacity: tile.checked ? 0.85 : 1
                    font.pixelSize: 11
                    elide: Text.ElideRight
                }
            }
            Rectangle {
                visible: tile.expandable
                Layout.preferredWidth: 24
                Layout.preferredHeight: 44
                radius: 12
                color: arrowArea.containsMouse ? Qt.rgba(1, 1, 1, 0.12) : "transparent"
                Icon { anchors.centerIn: parent; name: "arrow_right"; size: 14; tint: tile.fg }
                MouseArea {
                    id: arrowArea
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: tile.arrowClicked()
                }
                Accessible.role: Accessible.Button
                Accessible.name: tile.label + " options"
            }
        }

        MouseArea {
            id: mainArea
            anchors.fill: parent
            anchors.rightMargin: tile.expandable ? 30 : 0
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            enabled: !(tile.customizing && tile.customizable)
            onClicked: tile.clicked()
            ToolTip.visible: containsMouse && tile.description.length > 0
            ToolTip.text: tile.description
            ToolTip.delay: 700
        }
        MouseArea {
            id: dragArea
            anchors.fill: parent
            enabled: tile.customizing && tile.customizable
            visible: enabled
            cursorShape: drag.active ? Qt.ClosedHandCursor : Qt.OpenHandCursor
            drag.target: body
            drag.threshold: 6
            onClicked: tile.editRequested()
            onReleased: {
                if (drag.active || body.Drag.active) body.Drag.drop()
                body.x = 0
                body.y = 0
            }
        }
    }

    DropArea {
        anchors.fill: parent
        keys: ["deck-tile"]
        enabled: tile.customizing && tile.customizable
        onDropped: (drop) => {
            const src = drop.source
            if (src && src.tileId && src.tileId !== tile.tileId) tile.dropped(src.tileId)
        }
        Rectangle {
            anchors.fill: parent
            radius: height / 2
            color: "transparent"
            border.width: parent.containsDrag ? 2 : 0
            border.color: tile.pal.accent
        }
    }
}
