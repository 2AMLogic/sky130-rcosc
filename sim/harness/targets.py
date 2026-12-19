"""Draft target-specification numbers the oscillator extractors default to.

BLOCK-SPECIFIC (sky130-rcosc). These mirror the DRAFT target table in the
repository README while the specification in ``spec/`` awaits ratification.
Every extractor takes them as overridable keyword arguments, so a ratified
change is a one-line edit here and a test fixture can supply its own window.
Nothing in the harness may widen them to make a result pass.

``TARGET_FREQUENCY_HZ`` is the calibrated output frequency;
``CALIBRATION_TEMP_C`` / ``CALIBRATION_VDD_V`` is the one point the digital
trim is calibrated at; ``STARTUP_BAND`` is the frequency window a cycle must
hold to count as settled; ``STARTUP_MAX_S`` bounds the startup time from the
EN rising edge; ``DUTY_MIN`` / ``DUTY_MAX`` bound the duty cycle measured at
50 % VDD; ``POST_TRIM_DRIFT_LIMIT_PCT`` bounds the signed frequency error of
the voltage/temperature sweep taken at the nominal trim code.
"""

from __future__ import annotations

TARGET_FREQUENCY_HZ = 16.0e6
CALIBRATION_TEMP_C = 25.0
CALIBRATION_VDD_V = 1.8
STARTUP_BAND = 0.05
STARTUP_MAX_S = 2.0e-6
DUTY_MIN = 0.48
DUTY_MAX = 0.52
POST_TRIM_DRIFT_LIMIT_PCT = 2.5
