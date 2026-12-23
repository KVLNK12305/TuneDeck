// Transient notifications from backend.toasts. Click to dismiss.
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: stack
    readonly property var pal: backend.palette
    spacing: 8

    Repeater {
        model: backend.toasts
        delegate: Rectangle {
            id: toast
            required property var modelData
            readonly property string tone: modelData.kind === "error" ? stack.pal.error
                                         : modelData.kind === "warning" ? stack.pal.warning
                                         : modelData.kind === "success" ? stack.pal.success : stack.pal.accent
            Layout.fillWidth: true
            implicitHeight: row.implicitHeight + 16
            radius: 14
            color: stack.pal.surfaceAlt
            border.width: 1
            border.color: stack.pal.border
            Accessible.role: Accessible.AlertMessage
            Accessible.name: modelData.title + ". " + modelData.body

            RowLayout {
                id: row
                anchors.fill: parent
                anchors.margins: 8
                anchors.leftMargin: 12
                spacing: 10
                Rectangle { Layout.preferredWidth: 8; Layout.preferredHeight: 8; radius: 4; color: toast.tone }
                Label {
                    Layout.fillWidth: true
                    text: "<b>" + toast.modelData.title + "</b>" + (toast.modelData.body ? " · " + toast.modelData.body : "")
                    textFormat: Text.StyledText
                    color: stack.pal.textPrimary
                    font.pixelSize: 12
                    wrapMode: Text.WordWrap
                    maximumLineCount: 3
                    elide: Text.ElideRight
                }
                Icon { name: "close"; size: 10; tint: stack.pal.textMuted }
            }
            MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: backend.dismissToast(toast.modelData.id)
            }
        }
    }
}
