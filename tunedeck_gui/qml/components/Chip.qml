// Compact rounded tag.
import QtQuick
import QtQuick.Controls

Rectangle {
    id: chip
    property string text: ""
    property string tone: "neutral"   // neutral | accent | success | warning | error
    readonly property var pal: backend.palette
    readonly property string fg: tone === "accent" ? pal.accent
                               : tone === "success" ? pal.success
                               : tone === "warning" ? pal.warning
                               : tone === "error" ? pal.error : pal.textSecondary

    implicitHeight: 22
    implicitWidth: label.implicitWidth + 18
    radius: 11
    color: tone === "neutral" ? pal.surfaceAlt : Qt.rgba(Qt.color(fg).r, Qt.color(fg).g, Qt.color(fg).b, 0.14)

    Label {
        id: label
        anchors.centerIn: parent
        width: Math.min(implicitWidth, chip.width - 12)
        text: chip.text
        color: chip.fg
        font.pixelSize: 10
        font.bold: true
        elide: Text.ElideRight
    }
}
