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

    @property
    def gstin(self) -> str:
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
    )
}
