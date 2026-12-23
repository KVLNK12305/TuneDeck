// Small sparkline of an EQ curve (preset lists).
import QtQuick

Canvas {
    id: c
    property var bands: []
    property string tint: "#FFFFFF"
    implicitWidth: 54
    implicitHeight: 22
    onBandsChanged: requestPaint()
    onTintChanged: requestPaint()
    onPaint: {
        const ctx = getContext("2d")
        ctx.reset()
        if (!bands || bands.length < 2) return
        ctx.strokeStyle = tint
        ctx.lineWidth = 2
        ctx.lineCap = "round"
        ctx.beginPath()
        for (let i = 0; i < bands.length; i++) {
            const x = 2 + (width - 4) * i / (bands.length - 1)
            const y = height / 2 - (height / 2 - 3) * Math.max(-12, Math.min(12, bands[i])) / 12
            if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y)
        }
        ctx.stroke()
    }
}
