"""The timing sets: ten case sets outside the 70, for the before/after measurement.

SPOILER: the project owner is the person being timed and shouldn't read this file. The correct
results are written by hand in eval/datasets/timing/answers.json, and only there.
"""

from datetime import date

from .labels import EARLIER, GRN_1, LATER
from .model import Billed, Case, Invoice, Item, Order, Receipt

TIMING_CASES = (
    Case(
        id="set-a/1",
        split="dev",
        layout="L02",
        edge_cases=(),
        vendor="V06",
        rate=18,
        order=Order(
            "NIS-PO-2371",
            date(2026, 8, 17),
            (
                Item("SG-HL-R", "Safety helmet with ratchet", "65061010", "NOS", "178.00", "80"),
                Item("SG-GG-AF", "Safety goggles, anti-fog", "90049090", "NOS", "96.50", "120"),
                Item("SG-EM-F", "Ear muff, foldable", "39269099", "NOS", "142.00", "60"),
            ),
        ),
        invoice=Invoice(
            "KSP-D-0718", date(2026, 8, 27), date(2026, 9, 26), (Billed(1), Billed(2), Billed(3))
        ),
        steps=(),
    ),
    Case(
        id="set-a/2",
        split="dev",
        layout="L01",
        edge_cases=(),
        vendor="V05",
        rate=18,
        order=Order(
            "NIS-PO-2372",
            date(2026, 10, 13),
            (
                Item("AB-CW-100", "Cutting wheel 100 mm", "68042210", "NOS", "28.50", "400"),
                Item("AB-GW-150", "Grinding wheel 150 mm", "68042210", "NOS", "215.00", "60"),
                Item(
                    "AB-PS-120", "Abrasive paper sheet, grit 120", "68052010", "NOS", "14.00", "500"
                ),
            ),
        ),
        receipts=(
            Receipt(
                GRN_1,
                "GRN-5182",
                date(2026, 10, 22),
                ((1, "400", "0"), (2, "60", "0"), (3, "500", "0")),
            ),
        ),
        invoice=Invoice(
            "CA/G/2143",
            date(2026, 10, 22),
            date(2026, 11, 21),
            (Billed(1), Billed(2), Billed(3)),
            grand_total="37294.00",
        ),
        steps=(),
    ),
    Case(
        id="set-a/3",
        split="dev",
        layout="L03",
        edge_cases=(),
        vendor="V12",
        rate=18,
        order=Order(
            "NIS-PO-2373",
            date(2026, 9, 14),
            (
                Item("PN-PU-08", "PU tube 8 mm, blue", "39173990", "MTR", "26.00", "400"),
                Item(
                    "PN-PF-08", "Push-in fitting 8 mm, straight", "73072900", "NOS", "58.00", "160"
                ),
                Item("PN-SL-14", "Brass silencer 1/4 inch", "84219900", "NOS", "74.50", "60"),
            ),
        ),
        receipts=(
            Receipt(
                GRN_1,
                "GRN-5183",
                date(2026, 9, 24),
                ((1, "400", "0"), (2, "160", "0"), (3, "60", "0")),
            ),
        ),
        earlier=Invoice(
            "JP-1246",
            date(2026, 9, 25),
            date(2026, 10, 25),
            (Billed(1, qty="200"), Billed(2, qty="80"), Billed(3, qty="30")),
            file=EARLIER,
        ),
        invoice=Invoice(
            "JP 1246",
            date(2026, 9, 25),
            date(2026, 10, 25),
            (Billed(1, qty="200"), Billed(2, qty="80"), Billed(3, qty="30")),
            file=LATER,
        ),
        steps=(),
    ),
    Case(
        id="set-a/4",
        split="dev",
        layout="L01",
        edge_cases=(),
        vendor="V01",
        rate=18,
        order=Order(
            "NIS-PO-2374",
            date(2026, 11, 16),
            (
                Item("FA-M12-100", "Anchor bolt M12 x 100 mm", "73181500", "NOS", "32.00", "300"),
                Item(
                    "FF-M20-300", "Foundation bolt M20 x 300 mm", "73181500", "NOS", "186.00", "150"
                ),
                Item("FR-M10-1000", "Threaded rod M10, 1 m", "73181500", "NOS", "74.00", "100"),
            ),
        ),
        receipts=(
            Receipt(
                GRN_1,
                "GRN-5184",
                date(2026, 11, 25),
                ((1, "300", "0"), (2, "150", "0"), (3, "100", "0")),
            ),
        ),
        invoice=Invoice(
            "KF/2627/0714",
            date(2026, 11, 26),
            date(2026, 12, 26),
            (Billed(1), Billed(2, price="198.00"), Billed(3)),
        ),
        steps=(),
    ),
    Case(
        id="set-a/5",
        split="dev",
        layout="L02",
        edge_cases=(),
        vendor="V10",
        rate=18,
        order=Order(
            "NIS-PO-2375",
            date(2026, 7, 13),
            (
                Item("PK-ST-12", "Strapping roll 12 mm", "39201019", "ROL", "585.00", "20"),
                Item(
                    "PK-SC-12",
                    "Strapping clip 12 mm, box of 1000",
                    "73269099",
                    "BOX",
                    "240.00",
                    "30",
                ),
                Item("PK-EP-1M", "Edge protector, 1 m", "48239090", "NOS", "64.00", "250"),
            ),
        ),
        receipts=(
            Receipt(
                GRN_1,
                "GRN-5185",
                date(2026, 7, 23),
                ((1, "20", "0"), (2, "30", "0"), (3, "230", "0")),
            ),
        ),
        invoice=Invoice(
            "KPL-3402", date(2026, 7, 24), date(2026, 8, 23), (Billed(1), Billed(2), Billed(3))
        ),
        steps=(),
    ),
    Case(
        id="set-b/1",
        split="dev",
        layout="L01",
        edge_cases=(),
        vendor="V04",
        rate=18,
        order=Order(
            "NIS-PO-2381",
            date(2026, 11, 9),
            (
                Item("BR-6204-ZZ", "Ball bearing 6204-ZZ", "84821010", "NOS", "142.00", "100"),
                Item("BR-OS-35", "Oil seal 35 x 52 x 7 mm", "40169330", "NOS", "48.50", "80"),
                Item("BR-CR-52", "Internal circlip 52 mm", "73182990", "NOS", "18.00", "300"),
            ),
        ),
        receipts=(
            Receipt(
                GRN_1,
                "GRN-5187",
                date(2026, 11, 19),
                ((1, "100", "0"), (2, "80", "0"), (3, "300", "0")),
            ),
        ),
        earlier=Invoice(
            "UB-7853",
            date(2026, 11, 20),
            date(2026, 12, 20),
            (Billed(1, qty="50"), Billed(2, qty="40"), Billed(3, qty="150")),
            file=EARLIER,
        ),
        invoice=Invoice(
            "UB 7853",
            date(2026, 11, 20),
            date(2026, 12, 20),
            (Billed(1, qty="50"), Billed(2, qty="40"), Billed(3, qty="150")),
            file=LATER,
        ),
        steps=(),
    ),
    Case(
        id="set-b/2",
        split="dev",
        layout="L03",
        edge_cases=(),
        vendor="V02",
        rate=18,
        order=Order(
            "NIS-PO-2382",
            date(2026, 12, 1),
            (
                Item("CD-315", "Centre drill 3.15 mm", "82075000", "NOS", "88.00", "100"),
                Item("SS-100", "Slitting saw 100 mm", "82023900", "NOS", "465.00", "24"),
                Item("CL-ER32", "Collet ER32, 10 mm", "84661010", "NOS", "268.00", "52"),
            ),
        ),
        invoice=Invoice(
            "NCT-20964", date(2026, 12, 14), date(2027, 1, 13), (Billed(1), Billed(2), Billed(3))
        ),
        steps=(),
    ),
    Case(
        id="set-b/3",
        split="dev",
        layout="L02",
        edge_cases=(),
        vendor="V09",
        rate=18,
        order=Order(
            "NIS-PO-2383",
            date(2026, 8, 10),
            (
                Item("EL-WR-15", "PVC insulated wire 1.5 sq mm", "85444999", "MTR", "21.50", "600"),
                Item("EL-CG-20", "Brass cable gland 20 mm", "74198090", "NOS", "46.00", "150"),
                Item("EL-CN-25", "Contactor 25 A, 3 pole", "85364900", "NOS", "780.00", "14"),
            ),
        ),
        receipts=(
            Receipt(
                GRN_1,
                "GRN-5188",
                date(2026, 8, 20),
                ((1, "600", "0"), (2, "150", "0"), (3, "14", "0")),
            ),
        ),
        invoice=Invoice(
            "DE/P/2217",
            date(2026, 8, 21),
            date(2026, 9, 20),
            (Billed(1), Billed(2), Billed(3)),
            grand_total="36599.60",
        ),
        steps=(),
    ),
    Case(
        id="set-b/4",
        split="dev",
        layout="L01",
        edge_cases=(),
        vendor="V08",
        rate=18,
        order=Order(
            "NIS-PO-2384",
            date(2026, 7, 15),
            (
                Item("MC-VB-52", "V-belt B-52", "40103190", "NOS", "168.00", "40"),
                Item("MC-CI-90", "Coupling insert, 90 mm", "40169990", "NOS", "112.00", "150"),
                Item("MC-AF-20", "Compressor air filter", "84213990", "NOS", "395.00", "28"),
            ),
        ),
        receipts=(
            Receipt(
                GRN_1,
                "GRN-5189",
                date(2026, 7, 27),
                ((1, "40", "0"), (2, "138", "0"), (3, "28", "0")),
            ),
        ),
        invoice=Invoice(
            "PMC/00152", date(2026, 7, 28), date(2026, 8, 27), (Billed(1), Billed(2), Billed(3))
        ),
        steps=(),
    ),
    Case(
        id="set-b/5",
        split="dev",
        layout="L02",
        edge_cases=(),
        vendor="V07",
        rate=18,
        order=Order(
            "NIS-PO-2385",
            date(2026, 10, 14),
            (
                Item(
                    "HY-FE-10",
                    "Hydraulic filter element, 10 micron",
                    "84219900",
                    "NOS",
                    "640.00",
                    "20",
                ),
                Item("HY-PG-250", "Pressure gauge 0 to 250 bar", "90262000", "NOS", "485.00", "16"),
                Item(
                    "HY-CV-M",
                    "Directional control valve, manual",
                    "84812000",
                    "NOS",
                    "1250.00",
                    "22",
                ),
            ),
        ),
        receipts=(
            Receipt(
                GRN_1,
                "GRN-5190",
                date(2026, 10, 22),
                ((1, "20", "0"), (2, "16", "0"), (3, "22", "0")),
            ),
        ),
        invoice=Invoice(
            "SH-G-3096",
            date(2026, 10, 23),
            date(2026, 11, 22),
            (Billed(1), Billed(2), Billed(3, price="1330.00")),
        ),
        steps=(),
    ),
)
