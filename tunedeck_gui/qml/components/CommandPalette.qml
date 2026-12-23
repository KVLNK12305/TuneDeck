// Ctrl+K command palette: fuzzy-ish filter over backend.commands().
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Popup {
    id: palettePopup
    readonly property var pal: backend.palette
    property var allItems: []
    property var shown: []

    modal: true
    focus: true
    padding: 10
    width: Math.min(560, (parent ? parent.width : 560) - 24)
    height: Math.min(440, (parent ? parent.height : 440) - 24)
    x: parent ? (parent.width - width) / 2 : 0
    y: parent ? Math.max(12, (parent.height - height) / 4) : 0

    function score(item, q) {
        if (!q) return 1
        const hay = (item.title + " " + item.group + " " + item.hint).toLowerCase()
        if (hay.indexOf(q) >= 0) return 2 + (item.title.toLowerCase().indexOf(q) === 0 ? 1 : 0)
        let i = 0
        for (const ch of hay) { if (ch === q[i]) i++; if (i === q.length) return 1 }
        return 0
    }
    function refilter() {
        const q = field.text.trim().toLowerCase()
        shown = allItems.map(it => ({ it: it, s: score(it, q) }))
                        .filter(x => x.s > 0)
                        .sort((a, b) => b.s - a.s)
                        .map(x => x.it)
        list.currentIndex = shown.length ? 0 : -1
    }
    function run(index) {
        if (index < 0 || index >= shown.length) return
        const id = shown[index].id
        close()
        backend.runCommand(id)
    }

    onAboutToShow: {
        allItems = backend.commands()
        field.text = ""
        refilter()
        field.forceActiveFocus()
    }

    background: Rectangle {
        radius: 18
        color: palettePopup.pal.surface
        border.width: 1
        border.color: palettePopup.pal.border
    }

    contentItem: ColumnLayout {
        spacing: 8
        TextField {
            id: field
            Layout.fillWidth: true
            placeholderText: "Type a command…"
            color: palettePopup.pal.textPrimary
            placeholderTextColor: palettePopup.pal.textMuted
            font.pixelSize: 14
            Accessible.name: "Command search"
            background: Rectangle { radius: 12; color: palettePopup.pal.surfaceAlt }
            onTextChanged: palettePopup.refilter()
            Keys.onDownPressed: list.incrementCurrentIndex()
            Keys.onUpPressed: list.decrementCurrentIndex()
            Keys.onReturnPressed: palettePopup.run(list.currentIndex)
            Keys.onEnterPressed: palettePopup.run(list.currentIndex)
        }
        ListView {
            id: list
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            model: palettePopup.shown
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar {}
            delegate: ItemDelegate {
                id: row
                required property var modelData
                required property int index
                width: ListView.view.width
                height: 40
                highlighted: ListView.isCurrentItem
                onClicked: palettePopup.run(index)
                background: Rectangle {
                    radius: 10
                    color: row.highlighted ? palettePopup.pal.hover : "transparent"
                }
                contentItem: RowLayout {
                    spacing: 10
                    Icon { name: row.modelData.icon; size: 15; tint: palettePopup.pal.textSecondary }
                    Label {
                        Layout.fillWidth: true
                        text: row.modelData.title
                        color: palettePopup.pal.textPrimary
                        font.pixelSize: 13
                        elide: Text.ElideRight
                    }
                    Label {
                        Layout.maximumWidth: row.width * 0.45
                        text: row.modelData.hint ? row.modelData.hint : row.modelData.group
                        color: palettePopup.pal.textMuted
                        font.pixelSize: 11
                        elide: Text.ElideRight
                    }
                }
            }
            Label {
                anchors.centerIn: parent
                visible: palettePopup.shown.length === 0
                text: "No matching commands"
                color: palettePopup.pal.textMuted
            }
        }
    }
}
