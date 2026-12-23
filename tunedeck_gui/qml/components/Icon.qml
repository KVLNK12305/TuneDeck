// Painted vector icon from tunedeck_gui.icons, tinted and sized on request.
import QtQuick

Image {
    id: root
    property string name: ""
    property string tint: "#FFFFFF"
    property int size: 16

    width: size
    height: size
    sourceSize: Qt.size(size, size)
    fillMode: Image.PreserveAspectFit
    smooth: true
    asynchronous: false
    source: name.length > 0 ? "image://icon/" + name + "/" + String(tint).replace("#", "") : ""
}
