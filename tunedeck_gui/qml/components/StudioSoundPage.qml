// Studio "Sound & EQ" page: device hero, battery, noise control, equalizer.
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ScrollView {
    id: page
    // Breakpoints come from the Studio window (see Studio.qml).
    property bool narrow: false
    property bool compact: false
    property int gutter: 20
    readonly property var pal: backend.palette
    contentWidth: availableWidth
    clip: true

    function revealEq() {
        const flick = page.contentItem
        flick.contentY = Math.max(0, Math.min(eqCard.y, flick.contentHeight - flick.height))
    }

    ColumnLayout {
        width: page.availableWidth
        spacing: gutter

        GridLayout {
            id: topGrid
            objectName: "soundTopGrid"
            readonly property int cols: compact ? (narrow ? 1 : 2) : 3
            Layout.fillWidth: true
            Layout.leftMargin: gutter
            Layout.rightMargin: gutter
            Layout.topMargin: gutter
            columns: cols
            rowSpacing: gutter
            columnSpacing: gutter

            // Device hero
            Card {
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.columnSpan: topGrid.cols === 2 ? 2 : 1
                Layout.preferredWidth: 2
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 16
                    Image {
                        Layout.preferredWidth: narrow ? 96 : 150
                        Layout.preferredHeight: Layout.preferredWidth * 0.62
                        source: backend.deviceImage
                        fillMode: Image.PreserveAspectCrop
                        smooth: true
                        asynchronous: true
                        Accessible.name: backend.category + " illustration"
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 6
                        Label {
                            Layout.fillWidth: true
                            text: backend.displayName
                            color: pal.textPrimary
                            font.pixelSize: 18
                            font.bold: true
                            wrapMode: Text.WordWrap
                        }
                        Flow {
                            Layout.fillWidth: true
                            spacing: 6
                            Chip {
                                text: backend.supportLabel
                                tone: backend.hardwareSupported ? "success" : "neutral"
                            }
                            Chip {
                                // Only meaningful on a real link: the simulator always "verifies".
                                visible: backend.connected && !backend.simulate
                                text: backend.protocolVerified ? "Protocol verified" : "Protocol unverified"
                                tone: backend.protocolVerified ? "success" : "warning"
                            }
                            Repeater {
                                model: backend.chips
                                delegate: Chip { required property var modelData; text: modelData }
                            }
                        }
                    }
                }
            }

            Card {
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.preferredWidth: 1
                SectionTitle { text: "Battery" }
                BatteryDial { Layout.fillWidth: true; Layout.alignment: Qt.AlignHCenter }
            }

            Card {
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.preferredWidth: 1
                SectionTitle { text: "Noise control" }
                NoiseSelector {
                    Layout.fillWidth: true
                    visible: backend.noiseModes.length > 0
                    compact: narrow
                }
                Label {
                    Layout.fillWidth: true
                    visible: backend.noiseModes.length === 0
                    text: backend.displayName + " has no noise control."
                    color: pal.textMuted
                    wrapMode: Text.WordWrap
                }
                Label {
                    Layout.fillWidth: true
                    visible: backend.noiseModes.length > 0 && !backend.connected
                    text: "Connect to change the noise mode."
                    color: pal.textMuted
                    font.pixelSize: 11
                }
            }
        }

        Card {
            id: eqCard
            Layout.fillWidth: true
            Layout.leftMargin: gutter
            Layout.rightMargin: gutter
            Layout.bottomMargin: gutter

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                SectionTitle { Layout.fillWidth: true; text: "Equalizer · " + backend.activePresetName }
                Chip {
                    visible: backend.supportsEq && !backend.eqOnDevice
                    text: "Trim " + backend.headroomDb.toFixed(1) + " dB"
                    tone: backend.headroomDb < -6 ? "warning" : "accent"
                    ToolTip.visible: trimHover.hovered
                    ToolTip.text: "Digital pre-gain applied so boosted bands never clip"
                    HoverHandler { id: trimHover }
                }
            }

            Label {
                Layout.fillWidth: true
                visible: !backend.supportsEq
                text: backend.displayName + " has no adjustable equalizer."
                color: pal.textMuted
                wrapMode: Text.WordWrap
            }
            Label {
                Layout.fillWidth: true
                visible: backend.supportsEq && !backend.simulate
                text: backend.eqNote || (backend.eqOnDevice ? "Stored on the speaker, so it applies to everything you play on it. Up to 6 dB per band."
                                                   : "Applied to sound from this computer while TuneDeck is running.")
                color: pal.textMuted
                font.pixelSize: 11
                wrapMode: Text.WordWrap
            }

            EqCurve {
                visible: backend.supportsEq
                Layout.fillWidth: true
                Layout.preferredHeight: narrow ? 170 : 230
            }
            EqSliders {
                visible: backend.supportsEq
                Layout.fillWidth: true
            }

            SectionTitle { visible: backend.supportsEq; text: "Presets" }
            GridLayout {
                visible: backend.supportsEq
                Layout.fillWidth: true
                columns: Math.max(1, Math.floor(width / 240))
                rowSpacing: 8
                columnSpacing: 8
                Repeater {
                    model: backend.builtinPresets
                    delegate: PresetPill {
                        required property var modelData
                        Layout.fillWidth: true
                        name: modelData.name
                        bands: modelData.bands
                        headroom: modelData.headroom
                        active: backend.activePresetId === "" && backend.eqPreset === modelData.name
                        onClicked: backend.applyBuiltinPreset(modelData.name)
                    }
                }
                Repeater {
                    model: backend.presets
                    delegate: PresetPill {
                        required property var modelData
                        Layout.fillWidth: true
                        name: modelData.name
                        bands: modelData.bands
                        headroom: modelData.headroom
                        active: backend.activePresetId === modelData.id
                        onClicked: backend.applyLuaPreset(modelData.id)
                    }
                }
            }
            RowLayout {
                visible: backend.supportsEq
                Layout.fillWidth: true
                spacing: 8
                Label {
                    Layout.fillWidth: true
                    text: "Drag a point, scroll to fine-tune, double-click to reset a band."
                    color: pal.textMuted
                    font.pixelSize: 11
                    elide: Text.ElideRight
                }
                PillButton { text: "Flatten"; iconName: "off"; onClicked: backend.flattenEq() }
                PillButton { text: "Save"; iconName: "check"; primary: true; tip: "Ctrl+S"; onClicked: backend.saveEq() }
            }
        }
    }
}
