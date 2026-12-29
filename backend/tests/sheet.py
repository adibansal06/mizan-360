"""The spreadsheet of the pretend Google (tests/google.py), kept in memory."""

import json
import re
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

import httpx2

FILE = "1fakeSpreadsheetId_0123456789"
HEADERS = [
    "Vendor", "Invoice No.", "PO No.", "Discrepancy", "Responsible", "Status", "Last follow-up",
    "Awaiting",
]  # fmt: skip
ADDED = ["Resolution", "Decided by", "Decided at", "mizan_case_id"]


class Tab:
    """One worksheet. `grid` holds what a person sees in each cell."""

    def __init__(self, sheet_id: int, title: str, *rows: list[str]) -> None:
        self.sheet_id, self.title = sheet_id, title
        self.grid = [list(row) for row in rows]
        self.columns = 8
        self.hidden: set[int] = set()

    def set(self, row: int, column: int, value: str) -> None:
        """Counted from 0."""
        while len(self.grid) <= row:
            self.grid.append([])
        cells = self.grid[row]
        cells.extend([""] * (column + 1 - len(cells)))
        cells[column] = value

    def values(self) -> list[list[str]]:
        """As Google gives them: without empty cells at the end of a row, or empty rows below."""
        rows = [list(row) for row in self.grid]
        for row in rows:
            while row and row[-1] == "":
                row.pop()
        while rows and not rows[-1]:
            rows.pop()
        return rows

    def cell(self, row: int, header: str) -> str:
        """`row`: as in the sheet, so the first one under the headers is 2."""
        cells, column = self.grid[row - 1], self.grid[0].index(header)
        return cells[column] if column < len(cells) else ""

    def person_types(self, row: int, header: str, value: str) -> None:
        self.set(row - 1, self.grid[0].index(header), value)


OPERATIONS = (
    ("sheets.open", "GET", r""),
    ("sheets.read", "GET", r"/values/[^:]+"),
    ("sheets.write", "POST", r"/values:batchUpdate"),
    ("sheets.append", "POST", r"/values/[^:]+:append"),
    ("sheets.prepare", "POST", r":batchUpdate"),
)


class FakeSheets:
    def __init__(self) -> None:
        self.tabs = [Tab(7, "Pending 'AP'", HEADERS)]

    def what(self, request: httpx2.Request) -> tuple[str, dict[str, Any]]:
        url = urlsplit(str(request.url))
        path = url.path.removeprefix("/v4/spreadsheets/").removeprefix(FILE)
        body = json.loads(request.content) if request.content else {}
        for operation, method, pattern in OPERATIONS:
            if request.method == method and re.fullmatch(pattern, path):
                return operation, {"path": path, "query": parse_qs(url.query), **body}
        raise AssertionError(f"Not expected: {request.method} {url.path}")

    def do(self, operation: str, sent: dict[str, Any]) -> Any:
        return getattr(self, "_" + operation.removeprefix("sheets."))(sent)

    def _open(self, sent: dict[str, Any]) -> Any:
        return {
            "properties": {"title": "AP tracker"},
            "sheets": [
                {"properties": {"sheetId": tab.sheet_id, "title": tab.title, "sheetType": "GRID",
                                "gridProperties": {"columnCount": tab.columns}}}
                for tab in self.tabs
            ],
        }  # fmt: skip

    def _named(self, a1: str) -> tuple[Tab, str]:
        """The tab, and the cell if there is one."""
        found = re.fullmatch(r"'((?:[^']|'')*)'(?:!(.+))?", a1)
        assert found, a1
        title = found[1].replace("''", "'")
        return next(tab for tab in self.tabs if tab.title == title), found[2] or ""

    def _read(self, sent: dict[str, Any]) -> Any:
        tab, _ = self._named(unquote(sent["path"].removeprefix("/values/")))
        return {"range": "x", "majorDimension": "ROWS", "values": tab.values()}

    @staticmethod
    def _typed(value: str, option: str) -> str:
        """Google runs a formula unless it is told to take the value RAW."""
        return value if option == "RAW" or value[:1] not in tuple("=+-@") else "#FORMULA WAS RUN"

    def _write(self, sent: dict[str, Any]) -> Any:
        for one in sent["data"]:
            tab, cell = self._named(one["range"])
            found = re.fullmatch(r"([A-Z]+)([0-9]+)", cell)
            assert found
            column = 0
            for letter in found[1]:
                column = column * 26 + ord(letter) - 64
            [[value]] = one["values"]
            tab.set(int(found[2]) - 1, column - 1, self._typed(value, sent["valueInputOption"]))
        return {}

    def _append(self, sent: dict[str, Any]) -> Any:
        assert sent["query"]["insertDataOption"] == ["INSERT_ROWS"]
        where = unquote(sent["path"].removeprefix("/values/").removesuffix(":append"))
        tab, cells = self._named(where)
        assert cells.startswith("A1:"), "Google would choose a table, and its first column"
        filled = [any(row) for row in tab.grid]  # the table ends at the first empty row
        row = filled.index(False) if False in filled else len(filled)
        tab.grid.insert(row, [])
        for column, value in enumerate(sent["values"][0]):
            if value is not None:
                typed = self._typed(value, sent["query"]["valueInputOption"][0])
                tab.set(row, column, typed)
        return {}

    def _prepare(self, sent: dict[str, Any]) -> Any:
        for one in sent["requests"]:
            [(kind, what)] = one.items()
            if kind == "appendDimension":
                assert what["dimension"] == "COLUMNS"
                self._by_id(what["sheetId"]).columns += what["length"]
            elif kind == "updateCells":
                assert what["fields"] == "userEnteredValue"
                start = what["start"]
                tab = self._by_id(start["sheetId"])
                for n, cell in enumerate(what["rows"][0]["values"]):
                    column = start["columnIndex"] + n
                    assert column < tab.columns, "outside the sheet"
                    value = cell["userEnteredValue"]["stringValue"]
                    tab.set(start["rowIndex"], column, value)
            else:
                assert kind == "updateDimensionProperties"
                assert what["fields"] == "hiddenByUser"
                assert what["properties"] == {"hiddenByUser": True}
                span = what["range"]
                assert span["dimension"] == "COLUMNS"
                hidden = range(span["startIndex"], span["endIndex"])
                self._by_id(span["sheetId"]).hidden |= set(hidden)
        return {}

    def _by_id(self, sheet_id: int) -> Tab:
        return next(tab for tab in self.tabs if tab.sheet_id == sheet_id)
