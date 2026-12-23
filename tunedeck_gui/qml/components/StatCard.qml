// One health statistic: label, big value, short explanation.
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Card {
    id: stat
    property string label: ""
    property string value: "--"
    property string detail: ""
    property string tone: "neutral"
    // Equal preferred widths keep every stat card the same size.
    Layout.fillWidth: true
    Layout.preferredWidth: 100
    Layout.minimumWidth: 0
    padding: 14
    spacing: 4

    SectionTitle { Layout.fillWidth: true; text: stat.label }
    Label {
        Layout.fillWidth: true
        text: stat.value
        color: stat.tone === "warning" ? stat.pal.warning : stat.tone === "error" ? stat.pal.error : stat.pal.textPrimary
        font.pixelSize: 24
        font.bold: true
        elide: Text.ElideRight
    }
    Label {
        Layout.fillWidth: true
        visible: text.length > 0
        text: stat.detail
        color: stat.pal.textMuted
        font.pixelSize: 11
        wrapMode: Text.WordWrap
        maximumLineCount: 2
        elide: Text.ElideRight
    }
}
