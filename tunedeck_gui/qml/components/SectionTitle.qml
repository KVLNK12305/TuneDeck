// Small upper-case card heading.
import QtQuick
import QtQuick.Controls

Label {
    readonly property var pal: backend.palette
    color: pal.textMuted
    font.pixelSize: 11
    font.bold: true
    font.letterSpacing: 1
    font.capitalization: Font.AllUppercase
    elide: Text.ElideRight
}
