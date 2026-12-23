// Model picker; each entry shows whether TuneDeck can drive it on hardware.
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ComboBox {
    id: picker
    readonly property var pal: backend.palette
    model: backend.models
    textRole: "name"
    Layout.minimumWidth: 140
    currentIndex: {
        const ms = backend.models
        for (let i = 0; i < ms.length; i++) if (ms[i].name === backend.displayName) return i
        return -1
    }
    displayText: currentIndex >= 0 ? backend.displayName : "Choose model"
    onActivated: (i) => backend.switchModel(backend.models[i].name)
    Accessible.name: "Device model"
    delegate: ItemDelegate {
        required property var modelData
        required property int index
        width: ListView.view ? ListView.view.width : picker.width
        highlighted: picker.highlightedIndex === index
        contentItem: RowLayout {
            spacing: 8
            Label {
                Layout.fillWidth: true
                text: modelData.name
                color: pal.textPrimary
                elide: Text.ElideRight
            }
            Chip {
                text: modelData.support
                tone: modelData.support === "Hardware" ? "success" : "neutral"
            }
        }
        background: Rectangle { color: highlighted ? pal.hover : pal.surface }
    }
    background: Rectangle {
        implicitHeight: 34
        radius: 17
        color: picker.hovered ? pal.hover : pal.surfaceAlt
    }
    contentItem: Label {
        leftPadding: 14
        rightPadding: picker.indicator.width + 6
        text: picker.displayText
        color: pal.textPrimary
        font.pixelSize: 12
        font.bold: true
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
    }
    popup.background: Rectangle { radius: 12; color: pal.surface; border.color: pal.border }
}
