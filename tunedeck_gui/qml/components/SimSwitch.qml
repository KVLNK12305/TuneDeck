// Simulation-mode switch.
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Switch {
    id: sim
    readonly property var pal: backend.palette
    text: "Sim"
    checked: backend.simulate
    onToggled: backend.setSimulation(checked)
    ToolTip.visible: hovered
    ToolTip.text: "Simulation mode: explore every model without hardware"
    Accessible.name: "Simulation mode"
    contentItem: Label {
        leftPadding: sim.indicator.width + 6
        text: sim.text
        color: pal.textSecondary
        font.pixelSize: 12
        verticalAlignment: Text.AlignVCenter
    }
}
