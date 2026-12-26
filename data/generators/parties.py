"""The buyer and the vendor master. All invented: see data/SOURCES.md."""

from dataclasses import dataclass

from .gstin import make_gstin

STATES = {"03": "Punjab", "06": "Haryana", "07": "Delhi", "24": "Gujarat"}


@dataclass(frozen=True)
class Party:
    id: str
    name: str
    address: str
    state_code: str
    pan: str  # the digits are always 0000, to stay away from real taxpayers
    printed_gstin: str | None = None  # only when a document prints a wrong one, or none ("")

    @property
    def gstin(self) -> str:
        if self.printed_gstin is not None:
            return self.printed_gstin
        return make_gstin(self.state_code, self.pan)

    @property
    def state(self) -> str:
        return f"{STATES[self.state_code]} ({self.state_code})"

    @property
    def email(self) -> str:
        return f"accounts@{self.name.split()[0].lower()}.example"


BUYER = Party(
    "BUYER",
    "Northline Industrial Supplies Pvt. Ltd.",
    "Warehouse 7, Example Focal Point, Ludhiana, Punjab",
    "03",
    "ZQXCN0000K",
)

# The names are Hindi and Urdu words such as "imaginary", "sample", "example" and "fairy tale".
# V01 to V12 supply the dev sets, V13 to V27 the eval sets.
VENDORS = {
    party.id: party
    for party in (
        Party(
            "V01",
            "Kalpanik Fasteners Pvt. Ltd.",
            "Plot 14, Example Industrial Area, Ludhiana, Punjab",
            "03",
            "ZQACK0000A",
        ),
        Party(
            "V02",
            "Namoona Cutting Tools Pvt. Ltd.",
            "Shed 9, Sample Estate, Jalandhar, Punjab",
            "03",
            "ZQBCN0000B",
        ),
        Party(
            "V03",
            "Misaal Calibration Services LLP",
            "Unit 21, Specimen Tower, Mohali, Punjab",
            "03",
            "ZQCFM0000C",
        ),
        Party(
            "V04",
            "Udaharan Bearings Pvt. Ltd.",
            "Plot 88, Sample Sector, Faridabad, Haryana",
            "06",
            "ZQDCU0000D",
        ),
        Party(
            "V05",
            "Chitrakatha Abrasives Pvt. Ltd.",
            "Gala 5, Example Udyog Vihar, Gurugram, Haryana",
            "06",
            "ZQECC0000E",
        ),
        Party(
            "V06",
            "Kahani Safety Products LLP",
            "Block C, Specimen Industrial Area, New Delhi, Delhi",
            "07",
            "ZQFFK0000F",
        ),
        Party(
            "V07",
            "Swapnalok Hydraulics Pvt. Ltd.",
            "Plot 301, Example GIDC, Ahmedabad, Gujarat",
            "24",
            "ZQGCS0000G",
        ),
        Party(
            "V08",
            "Paheli Machine Care LLP",
            "Shop 3, Sample Market, Amritsar, Punjab",
            "03",
            "ZQHFP0000H",
        ),
        Party(
            "V09",
            "Dastaan Electricals Pvt. Ltd.",
            "Plot 46, Specimen Sector, Panipat, Haryana",
            "06",
            "ZQJCD0000J",
        ),
        Party(
            "V10",
            "Kissa Packaging Pvt. Ltd.",
            "Shed 17, Sample GIDC, Rajkot, Gujarat",
            "24",
            "ZQKCK0000L",
        ),
        Party(
            "V11",
            "Tilism Lubricants Pvt. Ltd.",
            "Khasra 12, Example Extension, New Delhi, Delhi",
            "07",
            "ZQLCT0000M",
        ),
        Party(
            "V12",
            "Jadui Pneumatics Pvt. Ltd.",
            "Plot 62, Specimen Focal Point, Patiala, Punjab",
            "03",
            "ZQMCJ0000N",
        ),
        Party(
            "V13",
            "Khayali Tools Pvt. Ltd.",
            "Shed 31, Example Industrial Area, Ludhiana, Punjab",
            "03",
            "ZQNCK0000P",
        ),
        Party(
            "V14",
            "Mithak Pipe Fittings Pvt. Ltd.",
            "Plot 27, Sample Focal Point, Jalandhar, Punjab",
            "03",
            "ZQPCM0000Q",
        ),
        Party(
            "V15",
            "Afsana Engineering Services LLP",
            "Unit 8, Example Tower, Mohali, Punjab",
            "03",
            "ZQRFA0000R",
        ),
        Party(
            "V16",
            "Parikatha Bearings Pvt. Ltd.",
            "Plot 112, Specimen Sector, Faridabad, Haryana",
            "06",
            "ZQSCP0000S",
        ),
        Party(
            "V17",
            "Riwayat Chemicals Pvt. Ltd.",
            "Plot 5, Specimen GIDC, Vadodara, Gujarat",
            "24",
            "ZQTCR0000T",
        ),
        Party(
            "V18",
            "Natakiya Electric Stores LLP",
            "Shop 40, Sample Bazaar, New Delhi, Delhi",
            "07",
            "ZQUFN0000U",
        ),
        Party(
            "V19",
            "Swaang Machine Spares Pvt. Ltd.",
            "Gala 19, Example Sector, Gurugram, Haryana",
            "06",
            "ZQVCS0000V",
        ),
        Party(
            "V20",
            "Drishtant Facility Services LLP",
            "Floor 2, Specimen House, New Delhi, Delhi",
            "07",
            "ZQWFD0000W",
        ),
        Party(
            "V21",
            "Upanyas Packaging Pvt. Ltd.",
            "Shed 54, Example GIDC, Surat, Gujarat",
            "24",
            "ZQXCU0000X",
        ),
        Party(
            "V22",
            "Kathanak Safety Wear Pvt. Ltd.",
            "Plot 73, Sample Industrial Area, Amritsar, Punjab",
            "03",
            "ZQYCK0000Y",
        ),
        Party(
            "V23",
            "Roopkatha Hose and Seals LLP",
            "Plot 208, Sample GIDC, Ahmedabad, Gujarat",
            "24",
            "ZQZFR0000Z",
        ),
        Party(
            "V24",
            "Pratirup Instruments Pvt. Ltd.",
            "Unit 16, Example Estate, Panchkula, Haryana",
            "06",
            "ZQACP0000B",
        ),
        Party(
            "V25",
            "Paribhasha Testing Services Pvt. Ltd.",
            "Shed 2, Specimen Estate, Patiala, Punjab",
            "03",
            "ZQBCP0000C",
        ),
        Party(
            "V26",
            "Vrittant Machining Services Pvt. Ltd.",
            "Plot 95, Sample Sector, Panipat, Haryana",
            "06",
            "ZQCCV0000D",
        ),
        Party(
            "V27",
            "Kathakaar Maintenance Services LLP",
            "Shop 11, Example Market, Rajkot, Gujarat",
            "24",
            "ZQDFK0000E",
        ),
    )
}

# Suppliers that Mizan doesn't know yet: a new one, and another state's registration of V16.
OUTSIDE_MASTER = {
    party.id: party
    for party in (
        Party(
            "N01",
            "Ajnabi Lubrication Systems Pvt. Ltd.",
            "Plot 6, Sample Extension, Ludhiana, Punjab",
            "03",
            "ZQECA0000F",
        ),
        Party(
            "N02",
            "Parikatha Bearings Pvt. Ltd.",
            "Khasra 30, Sample Extension, New Delhi, Delhi",
            "07",
            "ZQSCP0000S",
        ),
    )
}
PARTIES = VENDORS | OUTSIDE_MASTER
