"""
TuneDeck hardware device driver package.

Exposes pluggable drivers for different silicon and protocol families:
- AirohaRaceDriver: Airoha AB156x / AB158x headphones and TWS over RFCOMM 21
- HarmanBleDriver: most JBL headsets since 2021, over a Harman BLE GATT service
- JblPortableDriver: Flip, Charge, Xtreme, Boombox, PartyBox over SPP/BLE (stub)
- GenericBtDriver: Standard OS Bluetooth devices without vendor extensions
"""

from typing import Optional

from .base import BaseDeviceDriver, DriverCapability, DriverEvent
from .airoha_race import AirohaRaceDriver
from .harman_ble import HarmanBleDriver
from .jbl_portable import JblPortableDriver
from .generic_bt import GenericBtDriver
from ..models import HARMAN_BLE_FAMILIES, ProtocolFamily, DeviceProfile


def get_driver_for_profile(
    address: str,
    profile: Optional[DeviceProfile] = None,
    connection=None,
) -> BaseDeviceDriver:
    """Factory function: select the appropriate driver for a device profile."""
    family = profile.protocol_family if profile else ProtocolFamily.AIROHA_RACE

    if family == ProtocolFamily.AIROHA_RACE:
        return AirohaRaceDriver(address, profile=profile, connection=connection)
    elif family in HARMAN_BLE_FAMILIES:
        return HarmanBleDriver(address, profile=profile)
    elif family in (ProtocolFamily.JBL_PORTABLE, ProtocolFamily.PARTYBOX):
        return JblPortableDriver(address, profile=profile)
    elif family in (ProtocolFamily.GENERIC_BT, ProtocolFamily.OS_ONLY):
        return GenericBtDriver(address, profile=profile)
    else:
        # Default fallback
        return AirohaRaceDriver(address, profile=profile, connection=connection)


__all__ = [
    "BaseDeviceDriver",
    "DriverCapability",
    "DriverEvent",
    "AirohaRaceDriver",
    "HarmanBleDriver",
    "JblPortableDriver",
    "GenericBtDriver",
    "get_driver_for_profile",
]

