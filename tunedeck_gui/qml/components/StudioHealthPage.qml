// Studio "Battery Health" page: level history and wear statistics.
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ScrollView {
    id: hpage
    // Breakpoints come from the Studio window (see Studio.qml).
    property bool narrow: false
    property bool compact: false
    property int gutter: 20
    readonly property var pal: backend.palette
    contentWidth: availableWidth
    clip: true
    readonly property var h: backend.health
    readonly property bool has: h.available === true

    ColumnLayout {
        width: hpage.availableWidth
        spacing: gutter

        Card {
            Layout.fillWidth: true
            Layout.leftMargin: gutter
            Layout.rightMargin: gutter
            Layout.topMargin: gutter
            RowLayout {
                Layout.fillWidth: true
                SectionTitle { Layout.fillWidth: true; text: "Battery level history" }
                Chip {
                    visible: hpage.has
                    text: hpage.has ? hpage.h.samples + (hpage.h.samples === 1 ? " reading · " : " readings · ") + hpage.h.spanDays.toFixed(1) + " days" : ""
                }
            }
            HealthChart { Layout.fillWidth: true; Layout.preferredHeight: narrow ? 180 : 240 }
        }

        GridLayout {
            Layout.fillWidth: true
            Layout.leftMargin: gutter
            Layout.rightMargin: gutter
            columns: narrow ? 1 : (compact ? 2 : 4)
            rowSpacing: gutter
            columnSpacing: gutter

            StatCard {
                label: "Current level"
                value: backend.battery >= 0 ? backend.battery + "%" : "--"
                detail: backend.connected ? "Live from the device" : "Not connected"
            }
            StatCard {
                label: "Estimated cycles"
                value: hpage.has ? hpage.h.cycles.toFixed(1) : "--"
                detail: "Full-charge equivalents since tracking began"
            }
            StatCard {
                label: "Discharge rate"
                value: hpage.has && hpage.h.dischargeRate >= 0 ? hpage.h.dischargeRate.toFixed(1) + " %/h" : "--"
                detail: "Average while in use"
            }
            StatCard {
                label: "Capacity trend"
                value: hpage.has && hpage.h.retention >= 0 ? hpage.h.retention.toFixed(0) + "%" : "--"
                tone: hpage.has && hpage.h.retention >= 0 && hpage.h.retention < 80 ? "warning" : "neutral"
                detail: hpage.has ? "Confidence: " + hpage.h.confidence : "Needs more readings"
            }
        }

        Label {
            Layout.fillWidth: true
            Layout.leftMargin: gutter
            Layout.rightMargin: gutter
            Layout.bottomMargin: gutter
            visible: hpage.has && hpage.h.note.length > 0
            text: hpage.has ? hpage.h.note : ""
            color: pal.textMuted
            font.pixelSize: 12
            wrapMode: Text.WordWrap
        }
    }
}
