// Offered when backend.checkForUpdates finds a newer TuneDeck.
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: dlg
    readonly property var pal: backend.palette
    property string message: ""
    property string action: ""
    modal: true
    title: "Update available"
    width: Math.min(420, (parent ? parent.width : 420) - 32)
    x: parent ? (parent.width - width) / 2 : 0
    y: parent ? (parent.height - height) / 3 : 0
    padding: 18

    Connections {
        target: backend
        function onUpdateOffered(msg, action) { dlg.message = msg; dlg.action = action; dlg.open() }
    }

    background: Rectangle { radius: 18; color: dlg.pal.surface; border.width: 1; border.color: dlg.pal.border }
    header: Label {
        text: dlg.title
        padding: 18
        bottomPadding: 0
        color: dlg.pal.textPrimary
        font.pixelSize: 16
        font.bold: true
    }
    contentItem: Label {
        text: dlg.message + (dlg.action === "Install" ? "\n\nInstall it and restart TuneDeck now?" : "")
        wrapMode: Text.WordWrap
        color: dlg.pal.textSecondary
    }
    footer: RowLayout {
        spacing: 8
        Item { Layout.fillWidth: true }
        PillButton {
            Layout.rightMargin: dlg.action ? 0 : 18
            Layout.bottomMargin: 18
            text: dlg.action ? "Later" : "Close"
            onClicked: dlg.close()
        }
        PillButton {
            objectName: "updateActionButton"
            visible: dlg.action !== ""
            Layout.rightMargin: 18
            Layout.bottomMargin: 18
            text: dlg.action
            primary: true
            onClicked: { dlg.close(); backend.installUpdate() }
        }
    }
}
