// Surface container. Children go into an inner ColumnLayout.
import QtQuick
import QtQuick.Layouts

Rectangle {
    id: card
    default property alias contentData: column.data
    property alias spacing: column.spacing
    property int padding: 16
    readonly property var pal: backend.palette

    implicitWidth: column.implicitWidth + padding * 2
    implicitHeight: column.implicitHeight + padding * 2
    radius: 18
    color: pal.surface
    border.width: 1
    border.color: pal.border

    ColumnLayout {
        id: column
        anchors.fill: parent
        anchors.margins: card.padding
        spacing: 10
    }
}
