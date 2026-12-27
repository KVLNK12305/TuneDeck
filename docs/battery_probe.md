# Battery Data: What TuneDeck Can and Cannot Read

This note covers which battery data TuneDeck reads, where it comes from, and
why the battery health numbers are estimates. It is not a protocol
specification. Nothing here comes from a vendor document, and anything not
listed as **confirmed** has not been checked on real hardware.

---

## 1. Sources TuneDeck Reads

| Source | Used for | Status |
|---|---|---|
| OS Bluetooth stack: BlueZ `bluetoothctl info` "Battery Percentage", UPower | Single charge level (0–100 %) | **Confirmed** on Linux with a physical headset (commit 494638e) |
| Windows PnP property `{104EA319-6EE2-4701-BD47-8DDBF425BBE5} 2` | Single charge level | Untested |
| macOS `system_profiler SPBluetoothDataType` | Single charge level | Untested |
| Harman BLE report (`aa 25`, or Protocol 4 tags `0d`/`0e`) | Fallback level when the OS reports nothing; the lower bud on earbuds | From published captures; not yet confirmed with TuneDeck |
| Google Fast Pair message stream | Left/right/case levels when the headset answers no control protocol | Decoded from a Tune 255NC capture |

The Airoha RACE opcodes `0x0403` and `0x0402` are no longer sent: they access
flash storage and never returned a battery percentage.

TuneDeck queries the OS first because that value is reliable.

## 2. What Is Not Read

- **TWS per-bud and case levels over a control protocol.** They are read only
  over Fast Pair; otherwise TWS devices show a single level on hardware.
- **Charging state.** It is not decoded from any source.
- **Cycle count, full-charge or design capacity, voltage, temperature.** No
  known JBL control protocol exposes these, and TuneDeck does not try to read
  them.
- **Speakers / PartyBox.** These use a different protocol from Airoha RACE,
  and TuneDeck does not implement it.

## 3. Why Health Is Estimated

With only a charge percentage to work from, any wear or health figure has to
be **estimated from history**, never presented as a hardware value.
`jblpc/health.py` (`BatteryHealthTracker`) does this:

1. **Periodic sampling**: stores timestamped charge readings in a local SQLite
   database (`health.db` in the platform data directory).
2. **Equivalent full cycles (EFC)**: `sum(upward charge deltas) / 100`.
3. **Discharge rate (%/hr)**: rate of drop across non-charging intervals.
4. **Retention trend**: compares the recent discharge rate with the baseline
   window.
5. **Confidence**: `low` / `medium` / `high` based on data span and sample
   count, with plain-language notes when data is insufficient.
