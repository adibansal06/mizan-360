"""The GST rates and state codes that count as valid. The only place they are written down.

They are law, not a limit of one client, so they aren't in the client's policy. Every snapshot holds
the lists it was checked with, so a later change here never changes an old result.

ASSUMPTION, to confirm with a real accounts payable person before real use.
Rates: Notification 9/2025-Central Tax (Rate) of 17 September 2025, in force since 22 September,
lists CGST of 2.5, 9, 20, 1.5, 0.125 and 0.75%, and SGST is the same again. Its 14% schedule (28% in
all) ended on 1 February 2026 (Notification 19/2025). 01/2026 and 02/2026 move goods between the
rates and add none. Checked on 28 December 2026 in summaries by others; the official text couldn't
be opened. 0 is for exempt supplies. Anything else, also an older rate on an older invoice or a
special rate for a service, goes to a person. It is never a mismatch.
State codes: 01 to 38, 97 (other territory) and 99 (centre). No official list could be opened.
"""

from decimal import Decimal

RATES = tuple(Decimal(rate) for rate in ("0", "0.25", "1.5", "3", "5", "18", "40"))
STATE_CODES = (*(f"{code:02}" for code in range(1, 39)), "97", "99")
