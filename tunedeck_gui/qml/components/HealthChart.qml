// Battery level over time from backend.healthPoints ({t: unix seconds, pct}).
import QtQuick
import QtQuick.Controls

Item {
    id: root
    readonly property var pal: backend.palette
    readonly property var points: backend.healthPoints
    implicitHeight: 220

    Label {
        anchors.centerIn: parent
        width: parent.width - 32
        visible: root.points.length < 2
        horizontalAlignment: Text.AlignHCenter
        wrapMode: Text.WordWrap
        text: "Battery history appears here after TuneDeck has logged a few readings from a connected device."
        color: root.pal.textMuted
        font.pixelSize: 12
    }

    Canvas {
        id: canvas
        anchors.fill: parent
        visible: root.points.length >= 2
        onWidthChanged: requestPaint()
        onHeightChanged: requestPaint()
        Connections {
            target: backend
            function onHealthChanged() { canvas.requestPaint() }
            function onThemeChanged() { canvas.requestPaint() }
        }
        onPaint: {
            const ctx = getContext("2d")
            ctx.reset()
            const pts = root.points
            if (pts.length < 2) return
            const padL = 34, padR = 10, padT = 10, padB = 22
            const w = width - padL - padR, h = height - padT - padB
            const t0 = pts[0].t, t1 = pts[pts.length - 1].t
            const span = Math.max(1, t1 - t0)
            const X = t => padL + w * (t - t0) / span
            const Y = p => padT + h * (1 - p / 100)

            ctx.font = "10px sans-serif"
            ctx.fillStyle = root.pal.textMuted
            ctx.strokeStyle = root.pal.border
            ctx.lineWidth = 1
            for (const g of [0, 25, 50, 75, 100]) {
                ctx.beginPath(); ctx.moveTo(padL, Y(g)); ctx.lineTo(padL + w, Y(g)); ctx.stroke()
                ctx.fillText(g + "%", 2, Y(g) + 3)
            }
            const fmt = t => Qt.formatDateTime(new Date(t * 1000), span > 172800 ? "d MMM" : "hh:mm")
            ctx.fillText(fmt(t0), padL, height - 6)
            const endLabel = fmt(t1)
            ctx.fillText(endLabel, padL + w - ctx.measureText(endLabel).width, height - 6)

            const grad = ctx.createLinearGradient(0, padT, 0, padT + h)
            grad.addColorStop(0, Qt.rgba(Qt.color(root.pal.accent).r, Qt.color(root.pal.accent).g, Qt.color(root.pal.accent).b, 0.30))
            grad.addColorStop(1, "transparent")
            ctx.beginPath()
            ctx.moveTo(X(pts[0].t), Y(pts[0].pct))
            for (let i = 1; i < pts.length; i++) ctx.lineTo(X(pts[i].t), Y(pts[i].pct))
            ctx.strokeStyle = root.pal.accent
            ctx.lineWidth = 2
            ctx.stroke()
            ctx.lineTo(X(t1), padT + h); ctx.lineTo(X(t0), padT + h); ctx.closePath()
            ctx.fillStyle = grad
            ctx.fill()
        }
    }
}
