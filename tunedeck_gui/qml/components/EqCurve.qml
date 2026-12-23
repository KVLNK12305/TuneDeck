// Interactive EQ response curve.
// Drag a node to set its gain, scroll over it for ±1 dB, double-click to zero.
import QtQuick
import QtQuick.Controls

Item {
    id: root
    readonly property var pal: backend.palette
    readonly property var bands: backend.eqBands
    readonly property var labels: backend.eqLabels
    readonly property int count: bands.length
    readonly property real maxDb: 12
    readonly property real padL: 30
    readonly property real padR: 14
    readonly property real padT: 14
    readonly property real padB: 24
    property int hoverIndex: -1
    property int dragIndex: -1

    function xFor(i) {
        const w = width - padL - padR
        return count <= 1 ? padL + w / 2 : padL + w * i / (count - 1)
    }
    function yFor(db) {
        const h = height - padT - padB
        return padT + h * (1 - (db + maxDb) / (2 * maxDb))
    }
    function dbAt(y) {
        const h = height - padT - padB
        const v = (1 - (y - padT) / h) * 2 * maxDb - maxDb
        return Math.max(-maxDb, Math.min(maxDb, Math.round(v)))
    }
    function nearest(x, y, radius) {
        let best = -1, bestD = radius
        for (let i = 0; i < count; i++) {
            const d = Math.hypot(xFor(i) - x, yFor(bands[i]) - y)
            const dx = Math.abs(xFor(i) - x)
            if (d < bestD || (radius > 1000 && dx < bestD)) { best = i; bestD = radius > 1000 ? dx : d }
        }
        return best
    }

    onBandsChanged: canvas.requestPaint()
    onWidthChanged: canvas.requestPaint()
    onHeightChanged: canvas.requestPaint()
    onHoverIndexChanged: canvas.requestPaint()
    Connections {
        target: backend
        function onThemeChanged() { canvas.requestPaint() }
    }

    Rectangle {
        anchors.fill: parent
        radius: 14
        color: root.pal.background
        border.width: 1
        border.color: root.pal.border
    }

    Canvas {
        id: canvas
        anchors.fill: parent
        onPaint: {
            const ctx = getContext("2d")
            ctx.reset()
            if (root.count === 0) return
            ctx.font = "10px sans-serif"
            // Grid: 0 dB and ±6 dB guides.
            for (const db of [6, 0, -6]) {
                const y = root.yFor(db)
                ctx.strokeStyle = db === 0 ? root.pal.border : Qt.rgba(1, 1, 1, 0.06)
                ctx.lineWidth = 1
                ctx.setLineDash(db === 0 ? [] : [4, 4])
                ctx.beginPath(); ctx.moveTo(root.padL, y); ctx.lineTo(width - root.padR, y); ctx.stroke()
                ctx.fillStyle = root.pal.textMuted
                ctx.fillText((db > 0 ? "+" : "") + db, 6, y + 3)
            }
            ctx.setLineDash([])
            // Smooth curve through the nodes (Catmull-Rom as cubic Béziers).
            const pts = []
            for (let i = 0; i < root.count; i++) pts.push([root.xFor(i), root.yFor(root.bands[i])])
            const path = function () {
                ctx.moveTo(pts[0][0], pts[0][1])
                for (let i = 0; i < pts.length - 1; i++) {
                    const p0 = pts[Math.max(0, i - 1)], p1 = pts[i], p2 = pts[i + 1], p3 = pts[Math.min(pts.length - 1, i + 2)]
                    ctx.bezierCurveTo(p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6,
                                      p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6, p2[0], p2[1])
                }
            }
            const grad = ctx.createLinearGradient(0, root.padT, 0, height - root.padB)
            grad.addColorStop(0, Qt.rgba(Qt.color(root.pal.accent).r, Qt.color(root.pal.accent).g, Qt.color(root.pal.accent).b, 0.28))
            grad.addColorStop(1, "transparent")
            ctx.beginPath(); path()
            ctx.lineTo(pts[pts.length - 1][0], height - root.padB); ctx.lineTo(pts[0][0], height - root.padB); ctx.closePath()
            ctx.fillStyle = grad; ctx.fill()
            ctx.beginPath(); path()
            ctx.strokeStyle = root.pal.accent; ctx.lineWidth = 2.5; ctx.stroke()
            // Nodes and frequency labels.
            for (let i = 0; i < pts.length; i++) {
                const hot = i === root.hoverIndex || i === root.dragIndex
                ctx.beginPath(); ctx.arc(pts[i][0], pts[i][1], hot ? 7 : 5, 0, Math.PI * 2)
                ctx.fillStyle = "#FFFFFF"; ctx.fill()
                ctx.lineWidth = 2; ctx.strokeStyle = root.pal.accent; ctx.stroke()
                ctx.fillStyle = hot ? root.pal.textPrimary : root.pal.textMuted
                const lab = String(root.labels[i] || "").replace("Hz", "")
                ctx.fillText(lab, pts[i][0] - ctx.measureText(lab).width / 2, height - 8)
            }
        }
    }

    // Value bubble over the active node.
    Rectangle {
        readonly property int idx: root.dragIndex >= 0 ? root.dragIndex : root.hoverIndex
        visible: idx >= 0 && idx < root.count
        x: visible ? Math.max(0, Math.min(root.width - width, root.xFor(idx) - width / 2)) : 0
        y: visible ? Math.max(0, root.yFor(root.bands[idx]) - height - 12) : 0
        width: bubble.implicitWidth + 16
        height: 22
        radius: 11
        color: root.pal.accent
        Label {
            id: bubble
            anchors.centerIn: parent
            text: parent.visible ? String(root.labels[parent.idx]).replace("Hz", "") + ": " + (root.bands[parent.idx] > 0 ? "+" : "") + root.bands[parent.idx] + " dB" : ""
            color: root.pal.accentText
            font.pixelSize: 11
            font.bold: true
        }
    }

    MouseArea {
        anchors.fill: parent
        hoverEnabled: true
        enabled: backend.supportsEq
        cursorShape: root.hoverIndex >= 0 ? Qt.PointingHandCursor : Qt.ArrowCursor
        onPositionChanged: (mouse) => {
            if (root.dragIndex >= 0) {
                const db = root.dbAt(mouse.y)
                if (db !== root.bands[root.dragIndex]) backend.setEqBand(root.dragIndex, db)
            } else {
                root.hoverIndex = root.nearest(mouse.x, mouse.y, 18)
            }
        }
        onPressed: (mouse) => { root.dragIndex = root.nearest(mouse.x, mouse.y, 22) }
        onReleased: root.dragIndex = -1
        onExited: { if (root.dragIndex < 0) root.hoverIndex = -1 }
        onDoubleClicked: (mouse) => {
            const i = root.nearest(mouse.x, mouse.y, 1e9)
            if (i >= 0) backend.setEqBand(i, 0)
        }
        onWheel: (wheel) => {
            const i = root.nearest(wheel.x, wheel.y, 1e9)
            if (i < 0) return
            const step = wheel.angleDelta.y > 0 ? 1 : wheel.angleDelta.y < 0 ? -1 : 0
            if (step !== 0) backend.setEqBand(i, Math.max(-12, Math.min(12, root.bands[i] + step)))
        }
    }
}
