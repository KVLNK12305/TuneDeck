# Research Notes: Equalizer (PEQ) Command Format

> **Status**: Open research. Nothing in this document is confirmed on hardware.
> **Applies to**: Airoha-based JBL headphones and earbuds (e.g. Tune 770NC, Tune 230NC, Tune 130NC).

## 1. Problem

TuneDeck does not write EQ to the headset. It used to send opcode `0x0A01` with
a guessed payload `[band_count, gain0, gain1, ...]`; that opcode turned out to
write the headset's persistent settings, so the command was removed. See
[jbl_protocol_families.md](jbl_protocol_families.md#race-opcodes-tunedeck-must-not-send).

These notes describe how to find the real format **clean-room**, using only
traffic between hardware you own and software you are licensed to run.

## 2. Ground rules (read before contributing)

TuneDeck is an independent interoperability project. To keep it free of
third-party copyrighted material:

- **Do not** decompile, disassemble, or otherwise reverse-engineer vendor apps
  or SDKs (APK/IPA files, native libraries, firmware images), and do not
  submit code, constants, class names, or strings copied from them. App and
  SDK licenses usually forbid this, and copied code would taint the project.
- **Do** observe the bytes your own device sends and receives over Bluetooth
  during normal use. Protocol facts (opcodes, field layouts) learned this way
  are not copyrightable expression, and recording your own device's traffic
  is ordinary interoperability work.
- Contributions must describe the observed bytes and how you captured them,
  never where else they came from.

## 3. Capture methodology

### Android (Bluetooth HCI snoop log)

1. Enable *Developer options* → *Enable Bluetooth HCI snoop log*, then toggle
   Bluetooth off and on.
2. Connect the headset and use the vendor app normally: select each EQ
   preset once, then move one custom band at a time to a known value
   (e.g. band 1 to +6 dB, back to 0, then band 2), pausing between changes.
3. Collect the log with `adb bugreport` and open `btsnoop_hci.log` in
   Wireshark.
4. Filter for the RFCOMM channel the device uses for RACE (usually 21; see
   `tunedeck cli diagnose --probe`): `btrfcomm.channel == 21`.

### Linux (btmon)

`sudo btmon -w capture.snoop` records all HCI traffic while TuneDeck or any
other client talks to the device; open the file in Wireshark.

### What to record

For each action, note the wall-clock time and the exact change made, so
frames can be matched to actions. Frames start with `0x05`, then the type
byte (`0x5A` request, `0x5B` response, `0x5C`/`0x5D` notification), a
2-byte little-endian length, and a 2-byte little-endian opcode.

## 4. Hypotheses to test

Airoha DSPs commonly implement parametric EQ as a cascade of biquad IIR
filters (the standard filter described in the public *Audio EQ Cookbook*):

$$H(z) = \frac{b_0 + b_1 z^{-1} + b_2 z^{-2}}{a_0 + a_1 z^{-1} + a_2 z^{-2}}$$

A captured EQ command may therefore carry per-band fields such as:

| Field | Plausible encoding |
|---|---|
| Band index | `0 … N-1` (10 bands on Tune 770NC, 5 on Tune 230NC) |
| Filter type | peaking / low shelf / high shelf / pass |
| Center frequency | 16- or 32-bit integer, Hz |
| Q | 16-bit fixed point (e.g. Q × 1000) |
| Gain | 16-bit signed fixed point (e.g. dB × 100) |
| Pre-gain | master attenuation to avoid clipping |

Changing one band by a known amount and diffing consecutive frames is the
quickest way to locate each field. Treat every row above as a guess until a
capture confirms it.

## 5. Until a format is confirmed

TuneDeck keeps:

1. No EQ writes to hardware, and the `TUNEDECK_EXPERIMENTAL=1` gate for power-off.
2. Headroom estimation via `jblpc.dsp.calculate_preamp_headroom()`.
3. An equalizer on the computer instead (`jblpc/host_eq.py`, Linux with PipeWire).
