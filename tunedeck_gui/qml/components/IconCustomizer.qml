// Edit one Lua deck control: label, subtitle, icon, visibility.
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: editor
    readonly property var pal: backend.palette
    property string actionId: ""
    property string iconKey: "sparkles"
    property bool hiddenFlag: false
    signal finished()

    function openFor(action) {
        actionId = action.id
        labelField.text = action.label
        subtitleField.text = action.subtitle
        iconKey = action.icon || "sparkles"
        hiddenFlag = action.hidden
    }

    spacing: 10

    RowLayout {
        Layout.fillWidth: true
        IconButton { iconName: "arrow_left"; tip: "Back"; onClicked: editor.finished() }
        Label {
            Layout.fillWidth: true
            text: "Customize control"
            color: editor.pal.textPrimary
            font.pixelSize: 14
            font.bold: true
            elide: Text.ElideRight
        }
        PillButton {
            text: editor.hiddenFlag ? "Hidden" : "Visible"
            iconName: editor.hiddenFlag ? "eye_off" : "eye"
            checked: !editor.hiddenFlag
            onClicked: editor.hiddenFlag = !editor.hiddenFlag
        }
    }
    TextField {
        id: labelField
        Layout.fillWidth: true
        placeholderText: "Label"
        color: editor.pal.textPrimary
        placeholderTextColor: editor.pal.textMuted
        Accessible.name: "Label"
        background: Rectangle { radius: 12; color: editor.pal.surfaceAlt }
    }
    TextField {
        id: subtitleField
        Layout.fillWidth: true
        placeholderText: "Subtitle"
        color: editor.pal.textPrimary
        placeholderTextColor: editor.pal.textMuted
        Accessible.name: "Subtitle"
        background: Rectangle { radius: 12; color: editor.pal.surfaceAlt }
    }
    GridLayout {
        id: iconGrid
        Layout.fillWidth: true
        columns: Math.max(4, Math.floor(width / 40))
        rowSpacing: 6
        columnSpacing: 6
        Repeater {
            model: backend.iconCatalog
            delegate: IconButton {
                required property var modelData
                Layout.alignment: Qt.AlignHCenter
                iconName: modelData.key
                tip: modelData.label
                checkable: true
                checked: editor.iconKey === modelData.key
                onClicked: editor.iconKey = modelData.key
            }
        }
    }
    RowLayout {
        Layout.fillWidth: true
        spacing: 8
        PillButton { Layout.fillWidth: true; text: "Cancel"; onClicked: editor.finished() }
        PillButton {
            Layout.fillWidth: true
            text: "Save"
            primary: true
            enabled: labelField.text.trim().length > 0
            onClicked: {
                backend.saveActionCustomization(editor.actionId, editor.iconKey, labelField.text.trim(),
                                                subtitleField.text.trim(), editor.hiddenFlag)
                editor.finished()
            }
        }
    }
}
