// Battery gauge: a 270° arc for single-battery devices, or three bars
// (left / right / case) for earbuds when per-bud levels are known.
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: root
    readonly property var pal: backend.palette
    readonly property int level: backend.battery
    readonly property bool known: level >= 0

    function levelColor(v) {
        if (v < 0) return pal.textMuted
        if (v <= 20) return pal.error
        if (v <= 50) return pal.warning
        return pal.success
    }

    implicitWidth: 200
    implicitHeight: backend.showsTrio ? trio.implicitHeight : 170

    Canvas {
        id: arc
        visible: !backend.showsTrio
        anchors.horizontalCenter: parent.horizontalCenter
        width: Math.min(parent.width, 150)
        height: width
        property real shown: root.known ? root.level : 0
        Behavior on shown { NumberAnimation { duration: animationsEnabled ? 400 : 0; easing.type: Easing.OutCubic } }
        onShownChanged: requestPaint()
        Connections {
            target: backend
            function onThemeChanged() { arc.requestPaint() }
        }
        onPaint: {
            const ctx = getContext("2d")
            ctx.reset()
            const r = width / 2 - 10, cx = width / 2, cy = height / 2
            const start = Math.PI * 0.75, sweep = Math.PI * 1.5
            ctx.lineCap = "round"
            ctx.lineWidth = 12
            ctx.strokeStyle = root.pal.surfaceAlt
            ctx.beginPath(); ctx.arc(cx, cy, r, start, start + sweep); ctx.stroke()
            if (shown > 0) {
                ctx.strokeStyle = root.levelColor(root.level)
                ctx.beginPath(); ctx.arc(cx, cy, r, start, start + sweep * shown / 100); ctx.stroke()
            }
        }
        Label {
            anchors.centerIn: parent
            text: root.known ? root.level + "%" : "--"
            color: root.pal.textPrimary
            font.pixelSize: 28
            font.bold: true
        }
        Accessible.role: Accessible.ProgressBar
        Accessible.name: root.known ? "Battery " + root.level + " percent" : "Battery level unknown"
    }

    RowLayout {
        id: trio
        visible: backend.showsTrio
        anchors.fill: parent
        spacing: 12
        Repeater {
            model: [
                { label: "Left", value: backend.batteryLeft },
                { label: "Right", value: backend.batteryRight },
                { label: "Case", value: backend.batteryCase }
            ]
            delegate: ColumnLayout {
                required property var modelData
                Layout.fillWidth: true
                spacing: 6
                Label {
                    Layout.alignment: Qt.AlignHCenter
                    text: modelData.value >= 0 ? modelData.value + "%" : "--"
                    color: root.pal.textPrimary
                    font.pixelSize: 18
                    font.bold: true
                }
                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 8
                    radius: 4
                    color: root.pal.surfaceAlt
                    Rectangle {
                        width: parent.width * Math.max(0, modelData.value) / 100
                        height: parent.height
                        radius: 4
                        color: root.levelColor(modelData.value)
                    }
                }
                Label {
                    Layout.alignment: Qt.AlignHCenter
                    text: modelData.label
                    color: root.pal.textMuted
                    font.pixelSize: 11
                }
            }
        }
    }
}
