"""Scripted battery histories for exercising BatteryHealthTracker in tests.

Test-only: production code must never write these into a user's database
(the GUI used to offer an "Inject Test Data" button that did, under the real
device's address, permanently skewing its cycle and retention figures).
"""

import time

from jblpc.health import BatteryHealthTracker


def generate_synthetic_history(
    tracker: BatteryHealthTracker,
    device_id: str,
    scenario: str = "healthy",
    days: int = 14,
):
    """
    Populates synthetic battery readings for testing and simulation.
    Scenarios:
      - 'healthy': steady normal discharge (5%/hr), regular charging cycles
      - 'degraded': accelerated discharge (15%/hr) in recent days, showing wear
      - 'gaps': multi-day gaps in tracking
      - 'clock_jumps': includes out-of-order timestamps
      - 'duplicate_rows': contains duplicate sensor reports
    """
    now = time.time()
    start_time = now - (days * 86400)
    current_time = start_time

    # Determine baseline vs degraded rates
    initial_discharge_rate = 5.0  # 5% per hour

    percent = 100
    charging = False

    while current_time < now:
        # Determine current discharge rate
        if scenario == "degraded" and current_time > (start_time + (days * 86400 * 0.5)):
            current_rate = 10.0  # Degraded: double discharge speed
        else:
            current_rate = initial_discharge_rate

        # Gap scenario: simulate 3-day absence
        if scenario == "gaps" and (start_time + 4 * 86400) <= current_time <= (start_time + 7 * 86400):
            current_time += 3 * 86400
            continue

        tracker.log_reading(device_id, "single", percent, 1 if charging else 0, current_time)

        if scenario == "duplicate_rows" and (int(current_time) % 5 == 0):
            # Attempt duplicate
            tracker.log_reading(device_id, "single", percent, 1 if charging else 0, current_time + 0.1)

        if scenario == "clock_jumps" and (int(current_time) % 7 == 0):
            # Clock anomaly
            tracker.log_reading(device_id, "single", max(0, percent - 5), 0, current_time - 300)

        # State transition: discharge or charge
        if not charging:
            # Drop over 30 minutes
            step_hours = 0.5
            drop = int(current_rate * step_hours)
            percent = max(10, percent - max(1, drop))
            current_time += 1800
            if percent <= 15:
                charging = True
        else:
            # Charge up in 1.5 hours
            percent = min(100, percent + 30)
            current_time += 1800
            if percent >= 100:
                charging = False
