# Which JBL headset uses which control protocol

> **Researched**: 2026-12-27. **Scope**: headphones and earbuds, plus two speakers (Go 4 and Clip 5).

JBL headsets do not share one control protocol. Audio, calls and volume are
standard Bluetooth on all of them, but noise control and settings use one of
the protocols below, depending on the chip and the year. The model name is a
poor guide: the Tune 770NC and the Live 770NC use different protocols.

## The protocols

| Family | Transport | Frame | How to recognise it |
|---|---|---|---|
| **Airoha RACE** | Classic Bluetooth, RFCOMM (channel 21 on the Tune 770NC) | `05 5A`, length u16, opcode u16, payload | Service `5052494d-2dab-0341-6972-6f6861424c45` or `00000000-0000-0000-0099-aabbccddeeff` |
| **Harman BLE, "AA"** | Bluetooth LE, GATT | `AA`, command, length, payload | Service `65786365-6c70-6f69-6e74-2e636f6d0000`, answers `aa 91 01 11` |
| **Harman BLE, "Protocol 4"** | The same GATT service | `00 DD`, command u16, count, index, length u16, tagged values | The same service, answers only `00 DD` frames |
| **No known control protocol** | – | – | No vendor service; use the buttons on the headset |

**Google Fast Pair** (`df21fe2c-2515-4fdb-8886-f12c4d67927c`) is also present on
many models of every family. It reports battery and firmware but cannot change
the noise mode.

## Models

**Bold** = someone has published a test or capture from real hardware of that
model. Everything else comes from published catalogs (see [Sources](#sources))
and has not been checked on a device. A dagger (†) marks models the catalogs
disagree on.

### Airoha RACE

- Tune: **670NC**, **770NC**, 775NC, 777NC
- Earbuds: Live Buds 3, Live Free 2, Live Free NC+, Tour Pro 3†, Reflect Aero,
  Reflect Mini NC, Club Pro+, Wave Beam 2, Vibe Beam 2, Endurance Race 2
- Quantum: TWS, TWS Air, 910, 910P, 910X

### Harman BLE, "AA" (about 2021 to 2024)

- Tune over-ear: 520BT, 525BT, 527BT, 720BT
- Tune earbuds: 130NC, 230NC, 235NC, 245NC, **255NC**, Beam, Beam 2, Buds,
  **Buds 2**, Flex, **Flex 2**
- Live over-ear: 460NC, 660NC, 670NC, 675NC, **770NC**, 775NC
- Live earbuds: Pro+, **Pro 2**, Flex, Beam 3, Flex 3
- Tour: One, **One M2**, Pro+, Pro 2†
- Wave and Vibe: Beam, Buds, Flex, **Wave Buds 2**, Vibe Buds 2, Flex 2
- Others: Endurance Peak 3, Endurance Race, Reflect Flow Pro, Soundgear Sense†,
  Soundgear Frames†, Junior 320BT and 470NC, Quantum 360, 360P, 360X and Stream
- Older (some use earlier noise commands that TuneDeck does not send): Club One,
  700BT, 950NC, Live 220BT, 300TWS, 400BT, 500BT, 650BTNC

### Harman BLE, "Protocol 4" (2025 onwards)

- Tune over-ear: 520BT2, 530BT, 535BT, 680NC, 730BT, 735BT, **780NC**, 785NC
- Tune neckband and earbuds: 135BT, 235BT, Beam 3, Buds 3, Flex 3
- Live: 680NC, 780NC, Beam 4, Buds 4, Flex 4
- Tour: One M3, One M4†, Pro 4†
- Wave and Vibe: Beam 3, Buds 3, Flex 3
- Others: Endurance Pace, Peak 4, Run 3 Wireless and Zone, Sense Lite, Sense
  Pro, Soundgear Clips, Junior Free

### No known control protocol

Tune 510BT, 660NC, 710BT and 760NC appear in none of the catalogs. That suggests
they have no app-controlled settings, but it is not proof.

The pre-2020 Everest Elite and Reflect Aware models use an older Avnera protocol
that nobody has published.

## What TuneDeck does with this

The catalog entry only decides where to look first. The device has the last word:

1. If the headset advertises an Airoha service, use RACE on that channel.
2. Otherwise, for models listed as Harman BLE, find the GATT service, ask in
   both framings and keep the one that answers. No RFCOMM channel is probed.
3. For models listed as RACE and for unknown models, probe the advertised RFCOMM
   channels, then try Harman BLE.
4. If nothing answers, fall back to Fast Pair for battery and firmware.

So a wrong entry above costs time when connecting, not control.

| | Airoha RACE | Harman BLE (both) |
|---|---|---|
| Noise control | Yes | Yes |
| Battery | From the OS | From the OS, else from the headset |
| EQ | No | No |
| Power off | Experimental | No |

### Harman BLE commands in use

| Action | AA | Protocol 4 |
|---|---|---|
| ANC | `aa 91 07 10 01 01 02 00 03 00` | `00dd 0200 01 00 0500 1800 0100 ff` |
| Ambient Aware | `aa 91 07 10 01 00 02 01 03 00` | `00dd 0200 01 00 0500 1900 0100 ff` |
| TalkThru | `aa 91 07 10 01 00 02 00 03 01` | `00dd 0200 01 00 0500 1a00 0100 ff` |
| Off | `aa 91 01 13` | `00dd 0200 01 00 0500 1800 0100 7f` |
| Read mode | `aa 91 01 11` | `00dd 0100 …` with tags `18 19 1a` |
| Read battery | `aa 25 01 00` | `00dd 0100 …` with tags `0d 0e` |

### The Go 4 and Clip 5 speakers

The Go 4 has the same GATT service and "AA" framing, but only reports when asked.
`aa 11 00` returns one frame per setting, `aa 12 | length | 00 | token | value`.
TuneDeck reads token `44`, the battery (`aa 12 03 00 44 4b` is 75 %), and `4d`,
the firmware version in ASCII. It never gets the headset queries.

The speaker has its own equalizer, which it stores:

| Action | Bytes |
|---|---|
| Read | `aa 98 00 00` |
| Reply | `aa 99`, 2-byte length, active category, `c1 06 05`, five pairs of band and signed dB, 100 bytes of filters |
| Set custom levels | `aa 97 00 0e c1 c1 06 05`, five pairs of band and signed dB |
| Select a preset | `aa 97 00 65`, category, 100 bytes of filters |

Categories: `c1` custom, `06` Signature, `22` Chill, `03` Vocal, `08` Energetic.
The 100 bytes are five filters of five little-endian Q29 numbers (b0, b1, b2,
-a1, -a2). Decoded at 48 kHz, Signature is exactly flat, and its filters sit at
100 Hz, 1, 2, 7 and 10 kHz. A speaker that never stored a custom curve reports
zeros in place of `c1 06 05` and the pairs. TuneDeck reads every change back
before reporting it as applied, and stays within 6 dB, the range other
projects use.

One owner confirmed the custom levels and all four presets on a Go 4. Another
reported that EQ stopped working after switching to Custom. The likely cause is
that app's older preset frame, which the speaker ignores.

Auracast, left/right channel and Playtime Boost commands are only known from
JBL's decompiled app, so TuneDeck does not use them.

Some units advertise without a name, so it is also matched by Harman's company
ID `0x0057` followed by product ID `20e4` (`e4 20` on air). A TuneDeck user
confirmed the battery level on a real Go 4 ([#6](https://github.com/KVLNK12305/TuneDeck/issues/6)).

The Clip 5 advertises the same way with product ID `20f5`, seen in an owner's
report. That it answers the same queries is an assumption until someone
tests it ([#7](https://github.com/KVLNK12305/TuneDeck/issues/7)).

### Practical limits

- A headset accepts one control connection. Close the JBL app on the phone.
- The LE side has its own, changing address, so TuneDeck finds it by name.
- The Tune 255NC tester found the earbuds may stop advertising while they are
  connected for audio. If they are not found, disconnect and connect again.

## RACE opcodes TuneDeck must not send

Earlier versions sent these when `TUNEDECK_EXPERIMENTAL=1` was set:

| Opcode | Was used as | What it is |
|---|---|---|
| `0x0A01` | "Set EQ" | Writes a persistent settings key. The guessed payload would have been read as a key number and its new value. |
| `0x0402`, `0x0403` | "Battery" | In the flash storage range |

## Sources

Hardware tests and captures:

- Tune 255NC: [issue #2](https://github.com/KVLNK12305/TuneDeck/issues/2)
- Tune 770NC: the maintainer's headset, and [JBL-Headphones-Linux](https://github.com/Wayn-Git/JBL-Headphones-Linux)
- Tune 670NC: [Hush](https://github.com/davedumto/Hush)
- Live 770NC: [jblcli](https://github.com/Limplom/jblcli)
- Tour One M2, Live Pro 2: [volume](https://github.com/xinutec/volume)
- Wave Buds 2: [jbl-control](https://github.com/AhmadRun/jbl-control)
- Tune Buds 2: [JBL-Headphones](https://github.com/gijogadds/JBL-Headphones)
- Tune Flex 2: [JblTray](https://github.com/emperorbug46/JblTray)
- Go 4: owners' traffic logs in JBLControl issues [4](https://github.com/ffrafat/JBLControl/issues/4), [22](https://github.com/ffrafat/JBLControl/issues/22) and [37](https://github.com/ffrafat/JBLControl/issues/37); captured preset frames in [pull request 19](https://github.com/ffrafat/JBLControl/pull/19) (MIT); the same query on a [Charge 5](https://github.com/hudsonbrendon/jbl-charge5/blob/main/docs/PROTOCOL.md)
- Clip 5: advertisement only, JBLControl issue [17](https://github.com/ffrafat/JBLControl/issues/17)
- Tune 780NC: [JBLProtocol4](https://github.com/NeoHBz/JBLProtocol4)

Catalogs compared for the remaining models: jblcli, JBL-Headphones, JBLProtocol4
and [Earshot](https://github.com/HellzYeahh/earshot).

**Provenance.** The [ground rules](peq_protocol_research.md#2-ground-rules-read-before-contributing)
forbid taking material from vendor apps. The commands above are ones observed on
real devices, and no third-party code was copied. The catalogs were compiled by
their authors largely from JBL's app; this page uses them only for the fact of
which model belongs to which family.
